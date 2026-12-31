import hashlib
import math
import os
import time
from bisect import bisect
import numpy as np
import subprocess
import threading

from PySide6.QtWidgets import QWidget, QScrollArea, QSizePolicy
from PySide6.QtGui import QPainter, QPen, QColor, QFont, QPainterPath, QLinearGradient, QRadialGradient, QFontMetrics, QPixmap, QCursor, QBrush
from PySide6.QtCore import Qt, QRect, QRectF, QPointF, QLineF, QThread, Signal, QMarginsF, QTimer, QMargins

from subtitld.interface import theme
from subtitld.modules import cue_kinds
from subtitld.modules import video_layer_builtin
from subtitld.modules import video_layer_render
from subtitld.modules import themes
from subtitld.modules import config
from subtitld.modules import session
from subtitld.modules import markup
from subtitld.modules import utils
from subtitld.modules import waveform_cache
from subtitld.modules import subtitles
from subtitld.modules import quality_check
from subtitld.modules import timeline_frames
from subtitld.modules import timeline_style
from subtitld.modules import timeline_svg
from subtitld.modules import segment as segment_text
from subtitld.modules.segment import text_of, timed_pieces

from subtitld.interface import left_panel
from subtitld.interface import playercontrols
from subtitld.interface import keyframe_widgets
from subtitld.interface import motion_tracking
from subtitld.interface import review_marks
from subtitld.interface import timeline_cascade
from subtitld.interface import timeline_edges
from subtitld.interface import timeline_pieces
from subtitld.interface import timeline_shapes
from subtitld.interface.translation import _


class TimelineScroll(QScrollArea):
    """Class for timeline scroll area"""
    def __init__(widget, parent=None):
        super().__init__(parent)
        # widget.setWidgetResizable(True)
        widget.setObjectName('timeline_scroll')
        widget.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        widget.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        widget.setSizePolicy(QSizePolicy(QSizePolicy.Minimum, QSizePolicy.Minimum))
        widget.setMinimumHeight(70)

    def enterEvent(widget, event):
        event.accept()

    def leaveEvent(widget, event):
        event.accept()

    def wheelEvent(widget, event):
        if event.modifiers() & Qt.ControlModifier:
            delta = event.angleDelta().y()
            if delta != 0:
                # Pivot the zoom on the MOUSE cursor: the timeline point under
                # the pointer stays fixed on screen while everything scales
                # around it. `event.position().x()` is in TimelineScroll
                # viewport coords — the same space _apply_zoom_geometry works
                # in. Captured now (before the zoom applies) and consumed
                # there; cleared by the zoom buttons so those keep pivoting
                # on the playhead.
                try:
                    widget.window()._zoom_mouse_pivot_x = float(event.position().x())
                except Exception:
                    widget.window()._zoom_mouse_pivot_x = None
                # Multiplicative step: each notch (≈120 units) scales zoom by
                # ~12%. Feels linear across the 10 → 490 range, where a fixed
                # additive step is too coarse at low zoom and too fine at high.
                notches = delta / 120.0
                current = session.CONFIG.get('timeline_zoom', 100.0)
                new_zoom = current * (1.12 ** notches)
                new_zoom = max(config.TIMELINE_ZOOM_MIN, min(config.TIMELINE_ZOOM_MAX, new_zoom))
                if abs(new_zoom - current) >= 0.5:
                    session.CONFIG['timeline_zoom'] = new_zoom
                    playercontrols.zoom_buttons_update(widget.window())
            event.accept()
            return
        widget.horizontalScrollBar().setValue(widget.horizontalScrollBar().value() + event.angleDelta().y())
        event.accept()
    
    def resizeEvent(widget, event):
        widget.window().timeline_widget.update_size()
        super().resizeEvent(event)      # the scroll bars' range, and the timeline's place, for the new width
        event.accept()


# How much of ffmpeg's raw output is read at a time: 4 MB, about 44 seconds of mono int16 at 48 kHz.
_PCM_READ_BYTES = 4 * 1024 * 1024

# One waveform cache written at a time (WaveformManager._save_to_cache): they are each as big as the samples.
_CACHE_WRITES = threading.Lock()


def _read_waveform_cache(cache_path):
    """(samples as int16, levels) from a waveform cache, or None. Slow for a long video (its samples are
    about 1 GB for three hours), so it is read in AudioLoaderThread, not where the timeline paints."""
    if not cache_path or not os.path.exists(cache_path):
        return None
    try:
        # Not pickled: the file can come from a .usfx or a collaborator (modules/waveform_cache.py).
        cached = waveform_cache.load_waveform(cache_path)
    except Exception:
        return None
    if cached is None:
        return None
    samples, levels = cached
    # Migrate legacy float32 caches to int16 on read so we don't
    # pay double the RAM forever just because the cache was
    # written before the dtype change. Rewritten in the new form
    # with the next level saved.
    if samples is not None and samples.dtype != np.int16:
        samples_f = samples.astype(np.float32, copy=False)
        np.clip(samples_f, -1.0, 1.0, out=samples_f)
        samples = (samples_f * 32767.0).astype(np.int16)
    return samples, levels


class AudioLoaderThread(QThread):
    """
    Thread that loads a waveform's samples: from its cache (`cache_path`) when there is one, else from
    `filepath` through ffmpeg. Emits (samples, samplerate, levels) when done; levels is None when the
    samples were decoded, and their levels are still to be worked out.
    """
    finished = Signal(object, int, object)

    def __init__(self, samplerate=48000, parent=None):
        super().__init__(parent)
        self.filepath = None
        self.cache_path = None
        self.target_samplerate = samplerate
        self.proc = None
        self._cancelled = False

    def run(self):
        try:
            cached = _read_waveform_cache(self.cache_path)
            if cached is not None:
                if not self._cancelled:
                    self.finished.emit(cached[0], self.target_samplerate, cached[1])
                return
            if self.filepath:
                samples, samplerate = self._load_audio(self.filepath, self.target_samplerate)
                if not self._cancelled:
                    self.finished.emit(samples, samplerate, None)
        except Exception:
            # You might emit a signal for error if needed
            pass


    def _load_audio(self, filepath, samplerate=48000):
        """The file's sound as int16, its loudest sample at full scale: what WaveformManager keeps.

        Read from ffmpeg a piece at a time and turned into int16 a piece at a time. Taking the whole
        float32 decode at once (communicate, then a copy, then a scaled copy, then the int16) held
        four full-length copies: 1.8 GB at the peak for a 40-minute video, enough to have the app
        killed on an 8 GB machine (issue #59).

        ffmpeg hands over int16 too, not float32: the pieces held until the loudest sample is known
        are then half the size, about 1 GB for three hours, where float32 pieces were 2 GB, and the
        float32 decode and its int16 copy together had a three-hour video swap the computer until it
        stopped answering. Quiet sound brought up to full scale loses the lowest bits of its detail
        that way, which a waveform drawn in pixels never shows."""
        cmd = [
            session.FFMPEG_EXECUTABLE,
            "-v", "error",
            "-i", filepath,
            "-ac", "1",
            "-ar", str(samplerate),
            "-f", "s16le", "-",
        ]

        # Use Popen to allow termination
        self.proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            startupinfo=session.STARTUPINFO
        )

        pieces, peak = [], 0
        try:
            while not self._cancelled:
                data = self.proc.stdout.read(_PCM_READ_BYTES)
                if not data:
                    break
                piece = np.frombuffer(data[:len(data) - len(data) % 2], dtype=np.int16)
                if piece.size:
                    # As ints: np.abs of -32768 in int16 is -32768.
                    peak = max(peak, int(piece.max()), -int(piece.min()))
                    pieces.append(piece)
            self.proc.wait()
        except Exception:
            if self.proc:
                self.proc.kill()
            raise

        if self._cancelled or self.proc.returncode not in (0, None):
            return np.array([], dtype=np.int16), samplerate

        samples = np.empty(sum(piece.size for piece in pieces), dtype=np.int16)
        scale = np.float32(32767.0 / peak) if peak > 0 else np.float32(0.0)
        start = 0
        pieces.reverse()
        while pieces:
            piece = pieces.pop() * scale  # each int16 piece is let go as soon as it's written
            np.clip(piece, -32767.0, 32767.0, out=piece)
            np.rint(piece, out=piece)
            samples[start:start + piece.size] = piece
            start += piece.size
        return samples, samplerate

    def cancel(self):
        """Terminate ffmpeg process if running and mark as cancelled."""
        self._cancelled = True
        if self.proc and self.proc.poll() is None:  # still running
            self.proc.terminate()
            try:
                self.proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self.proc.kill()


def _release_worker(workers, key, results):
    """Slot for a worker's own QThread.finished: drop `workers[key]` now
    that its thread has really returned. Dropping it any earlier, e.g.
    in the slot for the result it emits as the last thing run() does,
    can destroy the QThread while its thread is still unwinding, and Qt
    aborts the process ("QThread: Destroyed while thread is still
    running").

    A worker that ended without putting anything in `results` (ffmpeg
    failed, say) stays registered, so the paint that asked for it
    doesn't start it again on every frame."""
    if key not in results:
        return
    worker = workers.pop(key, None)
    if worker is not None:
        worker.wait()  # past run(), at most still unwinding: returns at once
        worker.deleteLater()


class WaveformWorker(QThread):
    """
    Background worker to compute min/max buckets for a zoom level.
    Emits level_ready(zoom_key, (mins, maxs, samples_per_bucket)) when done.
    """
    level_ready = Signal(object, object)

    def __init__(self, samples, zoom_key, samples_per_bucket, parent=None):
        super().__init__(parent)
        self.samples = samples
        self.zoom_key = zoom_key
        self.samples_per_bucket = int(samples_per_bucket)

    def run(self):
        # Accept either int16 (the new compact storage) or float32 (legacy,
        # for caches saved before the dtype change). For int16 we compute
        # min/max in-place and normalize to float32 [-1, 1] just before
        # emit — that's all the display code expects. For ~172 M samples
        # (1 hour @ 48 kHz), the int16 path uses half the RAM of float32
        # during the bucket reshape.
        src = self.samples
        is_int16 = getattr(src, 'dtype', None) == np.int16
        if is_int16:
            arr = src  # no copy; min/max work on int16 directly
        else:
            arr = np.asarray(src, dtype=np.float32)
        length = (len(arr) // self.samples_per_bucket) * self.samples_per_bucket
        if length == 0:
            mins = np.array([], dtype=np.float32)
            maxs = np.array([], dtype=np.float32)
        else:
            arr = arr[:length]
            buckets = arr.reshape(-1, self.samples_per_bucket)
            mins = buckets.min(axis=1)
            maxs = buckets.max(axis=1)
            if is_int16:
                # Convert to float32 [-1, 1] for the display code. Scale
                # by 32768 (the int16 range) — anything that was clipped
                # at +/-1.0 before conversion stays at +/-1.0 after.
                mins = (mins.astype(np.float32) / 32768.0)
                maxs = (maxs.astype(np.float32) / 32768.0)
        self.level_ready.emit(self.zoom_key, (mins, maxs, self.samples_per_bucket))
    

class WaveformManager:
    def __init__(self, samples=None, filepath=None):
        self.samples = None
        self.filepath = filepath  # Store filepath for cache key
        self.cache_file = None    # where it is cached, settled when it was loaded (a stem's: see stem_waveforms)
        self.levels = {}  # zoom_key -> (mins, maxs, samples_per_bucket)
        self.workers = {}  # zoom_key -> worker thread
        self.cache_dir = os.path.join(session.PATH_SUBTITLD_USER_CACHE, 'waveform')
        self._cache_save_timer = None
        self.on_change = None  # called when a level is ready (the separated stems' managers repaint by it)
        if not os.path.exists(self.cache_dir):
            os.makedirs(self.cache_dir)
        if samples is not None:
            self.set_samples(samples)


    def _cache_path(self):
        """Get the unified cache file path."""
        if self.cache_file:
            return self.cache_file
        if not self.cache_dir or not self.filepath:
            return None
        cache_key = utils.get_cache_key(self.filepath)
        if not cache_key:
            return None
        return os.path.join(self.cache_dir, f"{cache_key}_waveform.npy")


    def _load_from_cache(self):
        """Load all cached data (samples + levels) from a single file, here and now. The timeline
        has AudioLoaderThread read it instead (_read_waveform_cache), off the thread that paints."""
        cached = _read_waveform_cache(self._cache_path())
        if cached is None:
            return False
        self.samples, self.levels = cached
        return True

    def adopt(self, samples, levels):
        """What AudioLoaderThread loaded: the cache's samples with their levels, or decoded samples
        (levels None) whose levels are still to be worked out."""
        if levels is None:
            self.set_samples(samples)
        else:
            self.samples, self.levels = samples, levels
            self._start_worker_if_missing(512)

    def _save_to_cache(self):
        """Save all data (samples + levels) to a single cache file, in a thread of its own: the
        samples are about 1 GB for a three-hour video, and writing them where the timeline paints
        had the app stop answering. Returns that thread (None when there is nothing to save)."""
        cache_path = self._cache_path()
        if not cache_path or self.samples is None:
            return None
        samples, levels = self.samples, dict(self.levels)  # the arrays themselves never change

        def write():
            with _CACHE_WRITES:
                try:
                    os.makedirs(self.cache_dir, exist_ok=True)
                    waveform_cache.save_waveform(cache_path, samples, levels)
                except Exception:
                    pass  # Silently fail if cache write fails

        # Not a daemon: quitting waits for the file rather than leaving its .part behind.
        thread = threading.Thread(target=write, name='waveform-cache')
        thread.start()
        return thread

    def set_samples(self, samples):
        # Compact storage: int16 instead of float32 cuts the RAM cost of
        # the raw waveform in half. For a 1-hour project at 48 kHz mono
        # that's 691 MB → 345 MB. AudioLoaderThread hands it over as int16
        # already; float32 in [-1.0, 1.0] is packed here by multiplying by
        # 32767 and clipping before cast. The worker handles both dtypes
        # for backwards compatibility with cached float32 samples on disk.
        arr = np.asarray(samples)
        if arr.dtype == np.int16:
            self.samples = arr
        else:
            arr_f = arr.astype(np.float32, copy=False)
            np.clip(arr_f, -1.0, 1.0, out=arr_f)
            self.samples = (arr_f * 32767.0).astype(np.int16)
        self._start_worker_if_missing(512)

    def _start_worker_if_missing(self, zoom_key):
        if zoom_key in self.levels or zoom_key in self.workers:
            return
        # No longer load individual levels from disk - all loaded at once via _load_from_cache
        samples_per_bucket = zoom_key
        worker = WaveformWorker(self.samples, zoom_key, samples_per_bucket)
        worker.level_ready.connect(self._on_level_ready)
        worker.finished.connect(lambda: _release_worker(self.workers, zoom_key, self.levels))
        self.workers[zoom_key] = worker
        worker.start()

    def _on_level_ready(self, zoom_key, payload):
        mins, maxs, samples_per_bucket = payload
        mins = np.asarray(mins, dtype=np.float32)
        maxs = np.asarray(maxs, dtype=np.float32)
        self.levels[zoom_key] = (mins, maxs, samples_per_bucket)
        if self.on_change is not None:
            self.on_change()
        # Schedule a coalesced cache write rather than saving on every worker
        # finish — at high zoom many workers complete in quick succession and
        # each np.save() blocks the main thread with a large disk write,
        # which is what made Ctrl+wheel feel stuck.
        self._schedule_cache_save()

    def _schedule_cache_save(self):
        if self._cache_save_timer is None:
            self._cache_save_timer = QTimer()
            self._cache_save_timer.setSingleShot(True)
            self._cache_save_timer.timeout.connect(self._save_to_cache)
        self._cache_save_timer.start(2000)
            
    def get_level(self, samples_per_pixel, start_sample=0, end_sample=None):
        """
        Get the best available level for a target samples_per_pixel (int).
        - returns (mins_slice, maxs_slice, samples_per_bucket, available_zoom_key)
        If level is not yet ready, returns the best coarser level slice (fallback).
        Also triggers worker creation for exact level.
        """
        if self.samples is None:
            return ([], [], 1, None)

        target = max(1, int(samples_per_pixel))
        # choose a zoom_key that we store = samples_per_bucket
        # heuristic: pick power-of-two multiples
        candidate = target
        # normalize candidate to a reasonable bucket (power of two * base)
        # simple normalization: round to nearest 1,2,4,8,16... * 128
        base = 128
        factor = max(1, int(candidate // base) or 1)
        # find bucket as base * (lowest power of two >= factor)
        p = 1
        while p < factor:
            p <<= 1
        zoom_key = base * p

        # ensure at least base baseline
        if zoom_key < base:
            zoom_key = base

        # Trigger generation only for the normalised zoom_key. Earlier we
        # also spawned one for the exact `target`, but during a wheel-zoom
        # the target shifts every frame and the cost of starting a fresh
        # worker (plus the corresponding cache write) per frame stalls the
        # main thread. The normalised key is close enough visually.
        self._start_worker_if_missing(zoom_key)

        # choose best available level: prefer exact target, else nearest coarser (bigger samples_per_bucket)
        available_keys = sorted(self.levels.keys())
        if not available_keys:
            # nothing ready yet — return empty fallback
            return ([], [], 1, None)

        # find smallest key >= target (coarser or equal)
        chosen = None
        for k in available_keys:
            if k >= target:
                chosen = k
                break
        if not chosen:
            chosen = available_keys[-1]

        mins, maxs, spb = self.levels[chosen]
        # compute slices for start_sample:end_sample mapped to buckets
        if end_sample is None:
            end_sample = len(self.samples)
        start_bucket = start_sample // spb
        end_bucket = (end_sample // spb) + 1
        # clamp
        start_bucket = max(0, int(start_bucket))
        end_bucket = min(len(mins), int(end_bucket))
        mins_slice = mins[start_bucket:end_bucket]
        maxs_slice = maxs[start_bucket:end_bucket]
        return (mins_slice, maxs_slice, spb, chosen)

    def ensure_level(self, samples_per_pixel):
        self._start_worker_if_missing(int(max(1, samples_per_pixel)))


DUB_PEAKS_SAMPLERATE = 8000

# Onset detection runs at a lower rate than the waveform-display
# pipeline — 16 kHz is plenty for the spectral-flux bands that fire on
# plosives/sibilants, and halves the FFT work vs. 48 kHz. Used by both
# the main-audio onset thread and the per-dub worker.
ONSET_DETECTION_SAMPLERATE = 16000


class OnsetDetectionThread(QThread):
    """Runs the spectral-flux onset detector on an already-decoded
    sample buffer (the main video's mono audio that the waveform pass
    just produced). Emits a numpy array of onset times in seconds."""
    finished = Signal(object)  # np.ndarray[float32]

    def __init__(self, samples, samplerate, parent=None):
        super().__init__(parent)
        self.samples = samples
        self.samplerate = int(samplerate)
        self._cancelled = False

    def run(self):
        try:
            from subtitld.modules.onset_detection import detect_onsets
            samples = self.samples
            # Downsample to ONSET_DETECTION_SAMPLERATE if needed — cheap
            # decimation (no anti-alias filter) is fine for the
            # broadband-burst detector; we don't care about precise
            # spectral content above the new Nyquist.
            if (samples is not None and self.samplerate > ONSET_DETECTION_SAMPLERATE
                    and self.samplerate % ONSET_DETECTION_SAMPLERATE == 0):
                step = self.samplerate // ONSET_DETECTION_SAMPLERATE
                samples = samples[::step]
                sr = ONSET_DETECTION_SAMPLERATE
            else:
                sr = self.samplerate
            # The waveform's int16, turned to float only once it's a third
            # of the length: not the whole 48 kHz track as float32 on top.
            if getattr(samples, 'dtype', None) == np.int16:
                samples = samples.astype(np.float32) / np.float32(32768.0)
            onsets = detect_onsets(samples, sr)
            if not self._cancelled:
                self.finished.emit(onsets)
        except Exception:
            pass

    def cancel(self):
        self._cancelled = True


def _detect_onsets_via_ffmpeg(path):
    """Decode `path` to mono float32 PCM at ONSET_DETECTION_SAMPLERATE
    via ffmpeg, then run the detector. Returns onset times (seconds) or
    None on any failure. Shared by DubOnsetsWorker (per-dub) and
    BackgroundOnsetsFromFileWorker (vocals track)."""
    cmd = [
        session.FFMPEG_EXECUTABLE,
        "-v", "error",
        "-i", path,
        "-ac", "1",
        "-ar", str(ONSET_DETECTION_SAMPLERATE),
        "-f", "f32le", "-",
    ]
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        startupinfo=session.STARTUPINFO,
    )
    stdout, _ = proc.communicate()
    if proc.returncode not in (0, None):
        return None
    # Read-only over ffmpeg's output, not a copy of it: detect_onsets only reads.
    samples = np.frombuffer(stdout[:len(stdout) - len(stdout) % 4], dtype=np.float32)
    if samples.size == 0:
        return None
    from subtitld.modules.onset_detection import detect_onsets
    return detect_onsets(samples, ONSET_DETECTION_SAMPLERATE)


class DubOnsetsWorker(QThread):
    """Per-dub-file onset extractor. Decodes the dub WAV via ffmpeg at
    ONSET_DETECTION_SAMPLERATE, runs the detector, emits onset times in
    seconds (relative to the dub file)."""
    onsets_ready = Signal(str, object)  # path, np.ndarray[float32]

    def __init__(self, path, parent=None):
        super().__init__(parent)
        self.path = path

    def run(self):
        try:
            onsets = _detect_onsets_via_ffmpeg(self.path)
            if onsets is not None:
                self.onsets_ready.emit(self.path, onsets)
        except Exception:
            pass


class BackgroundOnsetsFromFileWorker(QThread):
    """Background-pass onset extractor that reads from a file path —
    used when the vocals-separated track is available (preferred over
    the full mix, since music transients otherwise crowd out speech
    plosives in the spectral-flux output)."""
    finished = Signal(object)  # np.ndarray[float32]

    def __init__(self, path, parent=None):
        super().__init__(parent)
        self.path = path

    def run(self):
        try:
            onsets = _detect_onsets_via_ffmpeg(self.path)
            if onsets is not None:
                self.finished.emit(onsets)
        except Exception:
            pass


class DubPeaksWorker(QThread):
    """Loads a small dub WAV via ffmpeg and computes min/max peaks + duration."""
    peaks_ready = Signal(str, object, object, float)  # path, mins, maxs, duration_sec

    def __init__(self, path, target_buckets=400, parent=None):
        super().__init__(parent)
        self.path = path
        self.target_buckets = int(target_buckets)
        self.proc = None

    def run(self):
        try:
            cmd = [
                session.FFMPEG_EXECUTABLE,
                "-v", "error",
                "-i", self.path,
                "-ac", "1",
                "-ar", str(DUB_PEAKS_SAMPLERATE),
                "-f", "f32le", "-",
            ]
            self.proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                startupinfo=session.STARTUPINFO,
            )
            stdout, _ = self.proc.communicate()
            if self.proc.returncode not in (0, None):
                return

            samples = np.frombuffer(stdout, dtype=np.float32).copy()
            if samples.size == 0:
                return

            duration = samples.size / float(DUB_PEAKS_SAMPLERATE)

            peak = float(np.max(np.abs(samples)))
            if peak > 0:
                samples /= peak

            spb = max(1, samples.size // self.target_buckets)
            length = (samples.size // spb) * spb
            buckets = samples[:length].reshape(-1, spb)
            mins = buckets.min(axis=1).astype(np.float32)
            maxs = buckets.max(axis=1).astype(np.float32)
            self.peaks_ready.emit(self.path, mins, maxs, duration)
        except Exception:
            pass


def _make_arrow_cursor(direction):
    """Build a QCursor with a single-direction arrow glyph. `direction` is
    'left' or 'right'."""
    size = 32
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QPen(QColor(0, 0, 0, 220), 2))
    painter.setBrush(QColor(255, 255, 255, 240))
    path = QPainterPath()
    mid_y = size / 2
    if direction == 'left':
        # ◁—— : arrowhead on the left, shaft to the right
        path.moveTo(4, mid_y)
        path.lineTo(14, mid_y - 6)
        path.lineTo(14, mid_y - 2)
        path.lineTo(26, mid_y - 2)
        path.lineTo(26, mid_y + 2)
        path.lineTo(14, mid_y + 2)
        path.lineTo(14, mid_y + 6)
        path.closeSubpath()
    else:
        # ——▷ : arrowhead on the right, shaft to the left
        path.moveTo(size - 4, mid_y)
        path.lineTo(size - 14, mid_y - 6)
        path.lineTo(size - 14, mid_y - 2)
        path.lineTo(size - 26, mid_y - 2)
        path.lineTo(size - 26, mid_y + 2)
        path.lineTo(size - 14, mid_y + 2)
        path.lineTo(size - 14, mid_y + 6)
        path.closeSubpath()
    painter.drawPath(path)
    painter.end()
    hotspot_x = 4 if direction == 'left' else (size - 4)
    return QCursor(pixmap, hotspot_x, int(mid_y))


class Timeline(QWidget):
    seek = Signal(float)
    subtitle_clicked = Signal()    

    def __init__(widget, parent=None):
        super().__init__(parent)
        widget.setSizePolicy(QSizePolicy(QSizePolicy.Minimum, QSizePolicy.Minimum))
        widget.setMouseTracking(True)
        widget.setObjectName('timeline_widget')
        widget.setAutoFillBackground(False)
        widget.setFocusPolicy(Qt.ClickFocus)
        widget.subtitle_is_clicked = False
        widget.subtitle_start_is_clicked = False
        widget.subtitle_end_is_clicked = False
        # Whether the current subtitle drag has pushed its undo step: a drag
        # is one step, not one per mouse move.
        widget.subtitle_drag_recorded = False
        widget._snap_points = None
        widget._drag_overlapped = frozenset()   # ids of the subtitles the pressed one overlapped then
        widget.subtitle_height = 50
        widget.subtitle_y = 55
        widget.offset = 0.0
        widget.show_limiters = False
        widget.show_tug_of_war = False
        widget.tug_of_war_pressed = False
        widget.is_cursor_pressing = False
        widget.pan_x = None      # the pointer's screen x while the middle button drags the view
        # Wall-clock timestamp (perf_counter seconds) of the last
        # drag-induced seek + full-widget repaint emitted from
        # mouseMoveEvent. While playback is running we throttle that
        # work to ~30 Hz: each mouse move would otherwise emit a
        # QMediaPlayer setPosition() + a SoundDeviceAudioEngine.seek()
        # AND schedule a full-widget paint, all on the main thread.
        # Mouse moves fire at the display refresh rate (60-120 Hz on
        # most Linux setups), so during a drag-while-playing the GIL
        # stays held long enough for the audio callback to miss its
        # window — playback hangs/stutters. Throttling halves the
        # work; the 60 Hz playhead-strip timer in playercontrols still
        # provides the smooth cursor animation, so the user doesn't
        # perceive the drag itself as laggy.
        widget._drag_throttle_last_t = 0.0
        # Same rationale as the drag throttle, but for bare hover: the
        # per-move hover pipeline (subtitle-under-cursor scan, adjacent
        # lookup, several per-subclip/handle hit-tests) is O(number of
        # subtitles) and runs on EVERY raw mouse-move. Capped to ~60 Hz
        # while playing so it can't pin the GIL and starve the mixer.
        widget._hover_throttle_last_t = 0.0
        widget.is_smart_splicing = False
        widget.subtitle_under_the_cursor = False
        widget.show_speaker_color = session.CONFIG['timeline'].get('show_speaker_color', False)
        widget.show_speaker_tracks = session.CONFIG['timeline'].get('show_speaker_tracks', False)
        widget.width_proportion = widget.width() / session.VIDEO.get('duration', 0.01)
        widget.subtitle_alignment = {'left' : Qt.AlignLeft, 'center' : Qt.AlignCenter, 'right' : Qt.AlignRight}[session.CONFIG.get('default_values', {}).get('subtitle_alignment', 'left')]

        widget.audio_thread = AudioLoaderThread()
        widget.audio_thread.finished.connect(widget.on_waveform_loaded)

        widget.waveform_manager = WaveformManager(filepath=session.VIDEO.get("filepath"))
        # The separated background's and voice's waveforms (stem_waveforms), and their loaders, the
        # replaced ones kept until they end.
        widget.stem_managers = {}
        widget.stem_threads = []
        # The waveform drawn, a tile at a time (_waveform_tile).
        widget._waveform_tiles = timeline_shapes.TileCache(WAVEFORM_TILES_BYTES)
        widget.waveform_height = widget.height() - widget.subtitle_y - 10
        widget.waveform_y = 45
        widget._apply_geometry()

        widget.dub_peaks = {}     # path -> (mins, maxs, duration)
        # In-progress record take, owned by RecordController and painted as an
        # overlay. None whenever no take is running. See modules/live_peaks.
        widget.live_take = None
        # Keys (subtitle['_rec']) of recorder placeholders still waiting for
        # their transcript. Shared set, owned by RecordController.
        widget.record_pending = set()
        widget.dub_workers = {}   # path -> DubPeaksWorker

        # Onset markers (visual aid for dub sync — see
        # `subtitld.modules.onset_detection`). `background_onsets` is
        # the array of onset times (seconds) detected in the main video
        # audio; `dub_onsets` mirrors `dub_peaks` per-file. Both can be
        # None / missing while their workers run — paint just skips.
        widget.background_onsets = None  # np.ndarray[float32] | None
        widget.background_onset_thread = None
        # Fills `session.VIDEO['shot_changes']` for the shot changes grid — see
        # `subtitld.modules.shot_changes`.
        widget.shot_change_thread = None
        widget.dub_onsets = {}    # path -> np.ndarray[float32]
        widget.dub_onset_workers = {}  # path -> DubOnsetsWorker
        # A single selected dub-clip onset mark (plosive). Clicking a mark
        # selects it (replacing any prior selection — only one at a time).
        # When a mark is selected and the user stretches that clip, the
        # stretch pivots around the mark's timeline position instead of
        # anchoring at the clip's left edge (see _apply_subclip_stretch).
        #   {'subtitle', 'seg_path', 'source_time'} | None
        # `source_time` is the onset time in the dub file's own seconds,
        # which survives re-render (it scales with the file, tracked in
        # _apply_subclip_stretch), unlike a timeline x that shifts on any
        # edit. The subtitle ref lets us find the clip on redraw.
        widget.selected_onset = None
        # Cache the constructed waveform QPainterPath per
        # (dub_path, rounded_width, rounded_height). Building one path is
        # ~800 Python→Qt lineTo() calls per dub; rebuilding 30 visible
        # dubs per paint at 10Hz dominates the audio thread (each paint
        # holds the GIL ~60ms). The path is geometry-only (relative to
        # 0,0), so we translate at draw time. Invalidated lazily — old
        # entries simply get evicted as the cache grows past _DUB_PATH_CACHE_MAX.
        widget._dub_waveform_path_cache = {}
        widget._DUB_PATH_CACHE_MAX = 512
        widget.dub_hovered_handle = None  # (subtitle_id, 'start' | 'end') or None
        widget.subtitle_edge_hovered = None  # (subtitle_id, 'start' | 'end') or None
        widget.dub_lock_hovered = None  # subtitle_id or None — clip-lock badge hover
        widget.dub_stretching = None  # dict {subtitle, dub, start_x, original_width, current_width}
        widget.dub_stretch_active = False  # True only during the initial drag
        widget.dub_start_is_clicked = False
        widget.empty_state_hover_x = None  # x in widget coords when hovering near waveform center, no segments
        widget.dragging_dub = None
        widget.dragging_dub_offset = 0.0

        # Per-subclip dub editing state.
        #   dub_subclip_hovered = {dub, segment_index} | None
        #     — set by mouseMoveEvent when over a subclip body, so paint
        #       can brighten it as a drag affordance.
        #   dub_subclip_edge_hovered = {dub, segment_index, side} | None
        #     — set when over a subclip's left/right edge. `side` is
        #       'left' or 'right'.
        #   dub_subclip_stretch_hovered = {dub, segment_index} | None
        #     — set when over a subclip's stretch handle (bars icon at
        #       top-right). Drives the brighter bar color in paint and
        #       the SizeHorCursor shape so the user can tell stretch
        #       from trim.
        #   dub_subclip_drag = {dub, segment_index, mode, ...} | None
        #     — set on mousePress when starting an action, cleared on
        #       release. `mode` is 'move' / 'trim_left' / 'trim_right' /
        #       'stretch'.
        widget.dub_subclip_hovered = None
        widget.dub_subclip_edge_hovered = None
        widget.dub_subclip_stretch_hovered = None
        widget.dub_subclip_drag = None

        widget._left_arrow_cursor = _make_arrow_cursor('left')
        widget._right_arrow_cursor = _make_arrow_cursor('right')

        # When the USFX Phase 2 extractor lands a dub WAV, swap our
        # hatched placeholder for the real waveform. `update()` re-runs
        # paintEvent, which re-calls `_request_dub_peaks(path)` for each
        # visible dub — the file is now on disk, so the peaks worker
        # spawns and the dub band fills in once it's done. Explicit
        # QueuedConnection because the signal fires from the extractor
        # worker thread; widgets must mutate from the main thread.
        try:
            from subtitld.modules.signals import SIGNALS as _SESSION_SIGNALS
            _SESSION_SIGNALS.usfx_member_ready.connect(
                widget._on_usfx_member_ready, Qt.QueuedConnection,
            )
        except Exception:
            pass

    def _on_usfx_member_ready(widget, arcname, _target_path):
        """Slot: a deferred USFX member finished extracting. For dub
        WAVs, request a repaint so the matching subtitle's hatched
        placeholder is replaced by the real waveform. For non-dub
        members (waveform.npy, FLAC stems), no-op — those are handled
        elsewhere (waveform manager / audio-separation paths)."""
        if arcname.startswith('assets/dubs/'):
            widget.update()

    def paintEvent(widget, event):
        # Guarantee painter.end() even if the (large) paint body raises. A
        # QPainter left un-ended stays bound to the widget — the traceback that
        # carries the failed frame keeps the painter alive — so the NEXT
        # paintEvent's QPainter(widget) fails with "A paint device can only be
        # painted by one painter at a time" and the console floods with
        # "Painter not active". try/finally makes a single bad frame
        # recoverable instead of permanently breaking the timeline, and the
        # except surfaces the real cause (de-duplicated so it can't flood).
        if not widget.isVisible() or widget.width() <= 0 or widget.height() <= 0:
            return
        painter = QPainter(widget)
        try:
            widget._paint_body(painter, event)
        except Exception as _paint_exc:
            msg = repr(_paint_exc)
            if getattr(widget, '_last_paint_error', None) != msg:
                widget._last_paint_error = msg
                import traceback, sys
                traceback.print_exc(file=sys.stderr)
        finally:
            painter.end()
        event.accept()

    def _waveform_tile(widget, look, index, manager=None, kind='mix'):
        """The waveform over timeline pixels [index, index + 1) × WAVEFORM_TILE
        as an image the timeline's height, made once for everything it is
        drawn from: the zoom, the waveform level used (a finer one when it is
        ready) and its data, where the waveform is, its look, the screen's
        scale. `manager` and `kind` for a separated stem's ('background',
        'vocals'); the whole sound's otherwise. None while there is no level
        to draw."""
        manager = manager or widget.waveform_manager
        wpp = widget.width_proportion
        sr = session.VIDEO.get('samplerate', 48000)
        left = index * WAVEFORM_TILE
        style, _opacity = timeline_shapes.waveform_setting()
        scale = widget.devicePixelRatioF()
        if style == 'spectral':
            key = ('spectral', kind, index, wpp, sr, id(manager.samples), widget.waveform_y, widget.waveform_height,
                   widget.height(), scale)
            tile = widget._waveform_tiles.get(key)
            if tile is not None:
                return tile
            if widget.waveform_height < 1:
                return None
            image = timeline_shapes.spectrogram_image(manager.samples, sr, left / wpp, 1.0 / wpp, WAVEFORM_TILE,
                                                      int(math.ceil(widget.waveform_height * scale)))
            rect = QRectF(0.0, widget.waveform_y, WAVEFORM_TILE, widget.waveform_height)
            return widget._waveform_tiles.put(
                key, timeline_shapes.spectrogram_tile(WAVEFORM_TILE, widget.height(), scale, image, rect))
        samples_per_pixel = max(1, int(sr / wpp))
        _mins, _maxs, spb, chosen = manager.get_level(samples_per_pixel, int(left / wpp * sr),
                                                      int((left + WAVEFORM_TILE) / wpp * sr))
        if chosen is None:
            return None
        # Its buckets, and two more past either end: the shape's ends, closed,
        # fall outside the tile, and no seam shows where two tiles meet.
        all_mins, all_maxs, spb = manager.levels[chosen]
        first = max(0, int(left / wpp * sr) // spb - 2)
        last = min(len(all_mins), int((left + WAVEFORM_TILE) / wpp * sr) // spb + 3)
        if last - first < 2:
            return None
        border = look['waveform_border_width']
        key = (style, kind, index, wpp, sr, chosen, id(all_mins), widget.waveform_y, widget.waveform_height,
               widget.height(), look['waveform_scale'], look['waveform_fill_color'], look['waveform_border_color'],
               border, scale)
        tile = widget._waveform_tiles.get(key)
        if tile is not None:
            return tile
        if style == 'bottom':
            polygon = timeline_shapes.waveform_bottom_polygon(
                manager.levels[chosen], first, last, spb / sr * wpp, left, widget.waveform_y + widget.waveform_height,
                widget.waveform_height * (look['waveform_scale'] / 100.0))
        else:
            center = widget.waveform_y + widget.waveform_height * 0.5
            amplitude = widget.waveform_height * (look['waveform_scale'] / 100.0) / 2.0
            polygon = timeline_shapes.waveform_polygon(manager.levels[chosen], first, last, spb / sr * wpp, left,
                                                       center, amplitude)
        return widget._waveform_tiles.put(
            key, timeline_shapes.waveform_tile(WAVEFORM_TILE, widget.height(), scale, polygon, look))

    def waveform_layers(widget):
        """What the waveform is drawn as, bottom first: [(manager, kind, how
        opaque)]: the separated background and voice, each as loud as it
        plays, once both are loaded; the whole sound's until then."""
        stems = widget.stem_waveforms()
        if stems is not None and all(manager.samples is not None for manager in stems):
            background, voice = timeline_shapes.stem_gains()
            return [(stems[0], 'background', background), (stems[1], 'vocals', voice)]
        return [(widget.waveform_manager, 'mix', 1.0)]

    def stem_waveforms(widget):
        """The separated (background, vocals) waveforms, loading from their
        files the first time they are asked for (from the cache when it has
        them); None while the sound isn't separated."""
        separation = session.VIDEO.get('music_voice_separation') or {}
        paths = {kind: separation.get(kind) for kind in ('background', 'vocals')}
        if not all(paths.values()):
            return None
        for kind, path in paths.items():
            manager = widget.stem_managers.get(kind)
            if manager is not None and manager.filepath == path:
                continue
            manager = WaveformManager(filepath=path)
            manager.on_change = widget._waveforms_changed
            widget.stem_managers[kind] = manager
            # The cache too is read by the loader: this runs while the timeline paints. Its name is
            # the file's as it is now: a stem separated again takes the same place, and the old one's
            # waveform, saved a moment later, went under the new one's name. (Those saved so by 26.12
            # are left behind by the "stem" in it.)
            cache_path = manager._cache_path()
            if cache_path:
                cache_path = manager.cache_file = cache_path.replace('_waveform.npy', '_stem_waveform.npy')
            if not os.path.isfile(path) and not (cache_path and os.path.exists(cache_path)):
                continue
            thread = AudioLoaderThread(parent=widget)
            thread.filepath = path
            thread.cache_path = cache_path
            thread.finished.connect(lambda samples, _rate, levels, manager=manager: widget._on_stem_loaded(manager, samples, levels))
            thread.finished.connect(lambda _samples, _rate, _levels, thread=thread: widget._forget_stem_thread(thread))
            widget.stem_threads.append(thread)
            thread.start()
        return widget.stem_managers['background'], widget.stem_managers['vocals']

    def _on_stem_loaded(widget, manager, samples, levels):
        if manager not in widget.stem_managers.values():
            return
        # Decoded samples are saved with their first level, a moment later (_on_level_ready).
        manager.adopt(samples, levels)
        widget._waveforms_changed()

    def forget_stems(widget):
        """The sound was separated again, into the same files: their
        waveforms go, and are loaded anew the next time they are drawn."""
        for manager in widget.stem_managers.values():
            if manager._cache_save_timer is not None:
                manager._cache_save_timer.stop()
        # Kept until the levels still being worked out for them end (see close_project).
        widget._retired_waveforms = [manager for manager in getattr(widget, '_retired_waveforms', [])
                                     + list(widget.stem_managers.values()) if manager.workers]
        widget.stem_managers = {}
        # The tiles are known by their levels' ids, which new ones may take.
        widget._waveform_tiles.clear()
        vtimeline = getattr(widget.window(), 'vtimeline_panel', None)
        if vtimeline is not None:
            vtimeline.canvas._waveform_tiles.clear()
        widget._waveforms_changed()

    def _forget_stem_thread(widget, thread):
        # its run() is all but over: dropped after it returns (see _release_worker)
        QTimer.singleShot(0, lambda: thread in widget.stem_threads and widget.stem_threads.remove(thread))

    def _waveforms_changed(widget):
        """Both timelines painted again: a waveform has more to draw."""
        widget.update()
        vtimeline = getattr(widget.window(), 'vtimeline_panel', None)
        if vtimeline is not None:
            vtimeline.canvas.update()

    def _ruler_geometry(widget, look):
        """The labels' top and height: `ruler_offset` from the top or the
        bottom of the timeline."""
        height = QFontMetrics(look.ruler_font).height()
        if look['ruler_position'] == 'bottom':
            return widget.height() - look['ruler_offset'] - height, height
        return look['ruler_offset'], height

    def _paint_ruler(widget, painter, look, ev_rect, iter_left, iter_right, duration, wpp):
        """The time ruler: its band, its labels a step apart and its ticks."""
        show_labels, show_ticks = look['show_ruler'], look['ruler_ticks']
        if not (show_labels or show_ticks):
            return
        top, text_height = widget._ruler_geometry(look)
        bottom_side = look['ruler_position'] == 'bottom'
        band = look.color('ruler_background_color')
        if show_labels and (band.alpha() or look['ruler_background_svg']):
            band_rect = QRectF(ev_rect.left(), top - 4, ev_rect.width(), widget.height() - top + 4) if bottom_side \
                else QRectF(ev_rect.left(), 0, ev_rect.width(), top + text_height + 4)
            painter.fillRect(band_rect, band)
            tile, tile_width = timeline_shapes.natural_shape(widget, look['ruler_background_svg'], band, band_rect.height())
            if tile is not None:
                timeline_shapes.tile(painter, tile, band_rect, tile_width)

        time_format = look['ruler_time_format']
        framerate = session.VIDEO.get('framerate') or 25
        metrics = QFontMetrics(look.ruler_font)
        # The widest label there is, the last one: no two labels touch.
        label_width = metrics.horizontalAdvance(timeline_style.time_label(duration, time_format, framerate))
        step = timeline_style.label_step(wpp, max(look['ruler_label_spacing'], label_width + 10))
        # From the label whose text reaches into the strip being painted.
        first = math.ceil(max(0.0, iter_left - label_width - 3) / wpp / step) * step
        last = min(duration, iter_right / wpp)

        if show_ticks:
            tick_pen = QPen(look.color('ruler_tick_color'), 1)
            length = look['ruler_tick_length']
            edge = top + text_height if bottom_side else top
            direction = -1 if bottom_side else 1
            painter.setPen(tick_pen)
            subdivisions = look['ruler_subdivisions'] + 1
            minor = step / subdivisions
            show_minor = subdivisions > 1 and minor * wpp >= 3
            tick_color = look.color('ruler_tick_color')
            major_shape = minor_shape = None
            if look['ruler_tick_svg']:
                width = length * timeline_svg.aspect(look['ruler_tick_svg'])
                major_shape = (timeline_shapes.shape(widget, look['ruler_tick_svg'], width, length, tick_color), width)
            if look['ruler_subtick_svg']:
                width = length / 2.0 * timeline_svg.aspect(look['ruler_subtick_svg'])
                minor_shape = (timeline_shapes.shape(widget, look['ruler_subtick_svg'], width, length / 2.0, tick_color), width)

            def tick(x, shape, tick_length):
                if shape is not None and shape[0] is not None:
                    # Drawn for a ruler at the top: turned over for one at the bottom.
                    painter.save()
                    painter.translate(x, edge)
                    painter.scale(1, direction)
                    timeline_shapes.draw(painter, shape[0], -shape[1] / 2.0, 0.0)
                    painter.restore()
                else:
                    painter.drawLine(QLineF(x, edge, x, edge + direction * tick_length))

            # A step earlier: the shorter ticks before the first label.
            seconds = max(0, first - step)
            while seconds <= last:
                tick(seconds * wpp, major_shape, length)
                if show_minor:
                    for i in range(1, subdivisions):
                        tick((seconds + minor * i) * wpp, minor_shape, length / 2.0)
                seconds += step

        if show_labels:
            painter.setFont(look.ruler_font)
            painter.setPen(look.color('time_text_color'))
            seconds = first
            while seconds <= last:
                painter.drawText(QRectF(seconds * wpp + 3, top, label_width + 4, text_height), Qt.AlignLeft,
                                 timeline_style.time_label(seconds, time_format, framerate))
                seconds += step

    def _paint_rendering(widget, painter, look, left, right):
        """A hairline along the top of what shows of the timeline, over the stretches still
        being rendered for smooth playback (modules.video_layer_bakes):
        dotted while they wait, a plain line on the one being made; gone
        once they are."""
        preview = getattr(widget.window(), 'preview_panel_player', None)
        patches = getattr(preview, '_video_layer_patches', None)
        stretches = patches.rendering() if patches is not None else ()
        if not stretches:
            return
        color, wpp = look.color('ruler_tick_color'), widget.width_proportion
        waits = QColor(color)
        waits.setAlphaF(color.alphaF() * 0.6)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, False)
        for start, end, now in stretches:
            first, last = max(int(start * wpp), int(left)), min(max(int(start * wpp) + 1, int(end * wpp)), int(right) + 1)
            if now:
                painter.fillRect(first, COVERED, max(0, last - first), RENDERING_HEIGHT, color)
                continue
            # (Counted from the timeline's start: a strip painted again has its dots where they were.)
            for x in range(first + -first % 3, last, 3):
                painter.fillRect(x, COVERED, 1, RENDERING_HEIGHT, waits)
        painter.restore()

    def rendering_changed(widget):
        """Only the line is painted again."""
        widget.update(QRect(0, COVERED, widget.width(), RENDERING_HEIGHT))

    def _paint_playhead(widget, painter, look, x):
        """The playhead's line at `x`, its glow, its head and its time."""
        color = look.color('cursor_color')
        width = look['cursor_width']
        height = float(widget.height())
        glow = look['cursor_glow']
        if glow:
            halo = QColor(color)
            halo.setAlphaF(color.alphaF() * 0.25)
            painter.setPen(QPen(halo, width + 2 * glow, Qt.SolidLine, Qt.FlatCap))
            painter.drawLine(QLineF(x, 0.0, x, height))
        line = None
        if look['cursor_line_style'] == 'custom':
            line = timeline_shapes.shape(widget, look['cursor_line_svg'], width, height, color)
        if line is not None:
            timeline_shapes.draw(painter, line, x - width / 2.0, 0.0)
        else:
            style = _LINE_STYLES.get(look['cursor_line_style'], Qt.SolidLine)
            painter.setPen(QPen(color, width, style, Qt.FlatCap))
            painter.drawLine(QLineF(x, 0.0, x, height))

        # The head and the time sit on the ruler's edge, the top of its labels
        # (or the bottom of them, along the bottom): the top of the timeline
        # is under the player's controls.
        ruler_top, ruler_height = widget._ruler_geometry(look)
        up = look['ruler_position'] == 'bottom'
        base = ruler_top + ruler_height if up else ruler_top
        sign = -1.0 if up else 1.0
        head, size = look['cursor_head'], float(look['cursor_head_size'])
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        if head == 'triangle':
            shape = QPainterPath()
            shape.moveTo(x - size / 2.0, base)
            shape.lineTo(x + size / 2.0, base)
            shape.lineTo(x, base + sign * size * 0.8)
            shape.closeSubpath()
            painter.drawPath(shape)
        elif head == 'circle':
            painter.drawEllipse(QPointF(x, base + sign * size / 2.0), size / 2.0, size / 2.0)
        elif head == 'flag':
            painter.drawRect(QRectF(x - width / 2.0, base - size if up else base, size * 1.6, size))
        elif head == 'custom':
            head_width = size * timeline_svg.aspect(look['cursor_head_svg'])
            shape = timeline_shapes.shape(widget, look['cursor_head_svg'], head_width, size, color)
            if shape is not None:
                timeline_shapes.draw(painter, shape, x - head_width / 2.0, base - size if up else base)
        beyond_head = size if head != 'none' else 0.0

        if look['cursor_show_time']:
            label = timeline_style.time_label(session.SUBTITLE.position or 0, look['ruler_time_format'],
                                              session.VIDEO.get('framerate') or 25, precise=True)
            painter.setFont(look.ruler_font)
            metrics = QFontMetrics(look.ruler_font)
            box_height = metrics.height() + 2
            box_top = base - beyond_head - 2 - box_height if up else base + beyond_head + 2
            box = QRectF(x + width / 2.0 + 2, box_top, metrics.horizontalAdvance(label) + 8, box_height)
            frame = timeline_frames.get(look['cursor_time_svg'])
            if frame is not None:
                time_color = look.color('cursor_time_background_color')
                timeline_frames.paint(painter, frame, box, time_color.name(QColor.HexRgb),
                                      widget.devicePixelRatioF(), look['cursor_time_svg'], opacity=time_color.alphaF())
            else:
                painter.setBrush(look.color('cursor_time_background_color'))
                painter.drawRoundedRect(box, 2.0, 2.0, Qt.AbsoluteSize)
            painter.setPen(look.color('cursor_time_text_color'))
            painter.drawText(box, Qt.AlignCenter, label)

    def _paint_playhead_badge(widget, painter, look, x, text):
        """The badge beside the playhead that says the playback repeats or
        is sped up."""
        font = QFont('Ubuntu Mono', 10)
        font.setBold(True)
        text_width = QFontMetrics(font).horizontalAdvance(text)
        top = float(look['cursor_badge_top'])
        bottom = top + 22
        width = text_width + 12
        side = -1 if look['cursor_badge_side'] == 'left' else 1
        far = x + side * width
        painter.setBrush(look.color('cursor_badge_color'))
        painter.setPen(Qt.NoPen)
        path = QPainterPath()
        shape = look['cursor_badge_shape']
        frame = timeline_frames.get(look['cursor_badge_svg']) if shape == 'custom' else None
        if frame is not None:
            badge = QRectF(min(x, far), top, width, bottom - top)
            badge_color = look.color('cursor_badge_color')
            painter.save()
            if side > 0:    # drawn for the playhead's left: mirrored on its right
                painter.translate(badge.center().x() * 2, 0)
                painter.scale(-1, 1)
            timeline_frames.paint(painter, frame, badge, badge_color.name(QColor.HexRgb),
                                  widget.devicePixelRatioF(), look['cursor_badge_svg'], opacity=badge_color.alphaF())
            painter.restore()
            path.addRect(badge)     # where the text goes
        elif shape == 'slanted':
            path.moveTo(x, top)
            path.lineTo(far, top)
            path.lineTo(far - side * 5, bottom)
            path.lineTo(x, bottom)
            path.closeSubpath()
        else:
            radius = 5.0 if shape == 'rounded' else 0.0
            path.addRoundedRect(QRectF(min(x, far), top, width, bottom - top), radius, radius)
        if frame is None:
            painter.drawPath(path)
        painter.setFont(font)
        painter.setPen(QPen(look.color('cursor_text_indicator')))
        painter.drawText(path.boundingRect() + QMarginsF(5, 0, 5, 0), Qt.AlignCenter | Qt.TextWordWrap, text)

    def playhead_reach(widget):
        """How far left and right of its line the playhead paints: what a
        repaint of the playhead alone has to cover."""
        look = timeline_style.current()
        reach = look['cursor_width'] / 2.0 + look['cursor_glow'] + 2
        if look['cursor_head'] == 'custom':
            reach = max(reach, look['cursor_head_size'] * timeline_svg.aspect(look['cursor_head_svg']) / 2.0 + 2)
        right = reach
        head = look['cursor_head']
        if head != 'none':
            across = {'flag': 1.6, 'custom': timeline_svg.aspect(look['cursor_head_svg']) / 2.0}.get(head, 0.5)
            right = max(right, look['cursor_head_size'] * across + 2)
        if look['cursor_show_time']:
            sample = timeline_style.time_label(session.VIDEO.get('duration') or 0, look['ruler_time_format'],
                                               session.VIDEO.get('framerate') or 25, precise=True)
            right = max(right, reach + QFontMetrics(look.ruler_font).horizontalAdvance(sample) + 16)
        # The badge: ~80 px for its text, with room to spare.
        if look['cursor_badge_side'] == 'left':
            return 96, int(right) + 8
        return int(reach) + 8, max(96, int(right) + 8)

    def _paint_collaborators(widget, painter):
        """The others in a shared project (modules.collab_service), each in their colour: the subtitle they
        selected, outlined; a tag on the one they type in; their playhead, a thin line with their handle at
        the foot. Never in the way of the timeline: a failure here only loses this overlay."""
        try:
            from subtitld.modules import collab_service, cue_ids
            people = collab_service.collaborators()
            if not people:
                return
            wpp = widget.width_proportion or 1.0
            segments = session.SUBTITLE.segments
        except Exception:
            return
        painter.save()
        try:
            font = QFont('Ubuntu', 7)
            font.setBold(True)
            painter.setFont(font)
            metrics = QFontMetrics(font)
            for person in people:
                color = QColor(person['color'])
                label = f"@{person['handle']}"
                for cue_id, typing in ((person.get('selected'), False), (person.get('editing'), True)):
                    cue = cue_ids.find(segments, cue_id)
                    if cue is None:
                        continue
                    rect = QRectF(cue['start'] * wpp, widget.subtitle_y - 2,
                                  max(2.0, (cue['end'] - cue['start']) * wpp), widget.subtitle_height + 4)
                    if typing:
                        text = f'✎ {label}'
                        tag = QRectF(rect.left(), rect.top() - 13, metrics.horizontalAdvance(text) + 8, 12)
                        painter.setPen(Qt.NoPen)
                        painter.setBrush(color)
                        painter.drawRoundedRect(tag, 2.0, 2.0)
                        painter.setPen(QColor('#10171d'))
                        painter.drawText(tag, Qt.AlignCenter, text)
                    else:
                        painter.setBrush(Qt.NoBrush)
                        painter.setPen(QPen(color, 2, Qt.DashLine))
                        painter.drawRoundedRect(rect, 3.0, 3.0, Qt.AbsoluteSize)
                playhead = person.get('playhead')
                if playhead is not None:
                    x = float(playhead) * wpp
                    line = QColor(color)
                    line.setAlpha(170)
                    painter.setPen(QPen(line, 1, Qt.SolidLine))
                    # The handle at the foot of the timeline, clear of the time and the playhead's own tag at the
                    # top: the foot that shows, above the scroll area's scrollbar.
                    bottom = float(widget.height())
                    try:
                        bottom = min(bottom, float(widget.parent().parent().viewport().height()))
                    except AttributeError:
                        pass
                    painter.drawLine(QLineF(x, 0.0, x, bottom - 12.0))
                    tag = QRectF(x, bottom - 12.0, metrics.horizontalAdvance(label) + 6, 12)
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(line)
                    painter.drawRect(tag)
                    painter.setPen(QColor('#10171d'))
                    painter.drawText(tag, Qt.AlignCenter, label)
        except Exception:
            import logging
            logging.getLogger(__name__).exception('timeline: could not draw the collaborators')
        finally:
            painter.restore()

    def _paint_body(widget, painter, event):
        # Live record take (painted after the segment loop). Hoisted OUT of the
        # `if segments:` block below: a new project has no segments but a
        # transcript-mode take still has to draw its provisional cue.
        _live = widget.live_take
        _live_sub = _live.get('subtitle') if _live else None
        _live_target_rect = None

        scroll_position = widget.parent().parent().horizontalScrollBar().value()
        scroll_width = widget.parent().parent().width()

        painter.setRenderHint(QPainter.Antialiasing)

        look = timeline_style.current()
        background = look.color('background_color')
        if background.alpha():
            painter.fillRect(event.rect(), background)
        tile, tile_width = timeline_shapes.natural_shape(widget, look['background_svg'], background, widget.height())
        if tile is not None:
            timeline_shapes.tile(painter, tile, QRectF(event.rect().left(), 0, event.rect().width(), widget.height()), tile_width)
        grid_pen = QPen(look.color('grid_color'), look['grid_width'], Qt.SolidLine)
        painter.setFont(look.ruler_font)

        # Iterate only the visible range. Earlier we walked every second of
        # the video and skipped via an inline `if xpos >= scroll_position …`,
        # which made paint scale O(duration) — at zoom 490 on a 60-min video
        # that's 3,600 iterations per repaint per scroll tick, which is what
        # made Ctrl+wheel feel sluggish.
        duration = float(session.VIDEO.get('duration', 60))
        wpp = widget.width_proportion or 1.0
        visible_right = scroll_position + scroll_width

        # Region-targeted iteration. When the playhead-strip timer fires at
        # 30 Hz it calls `widget.update(QRect(...))` with a narrow strip
        # around the cursor — Qt's clip spares the rasterizer outside that
        # rect, but the *Python* loops (per-second grid, per-subtitle,
        # waveform buckets, …) would still walk the whole viewport and
        # hold the GIL away from the audio callback. Clip those loops to
        # the intersection of (viewport, event.rect()).
        #
        # event.rect() is in widget coordinates — same coord system as
        # scroll_position — so we intersect directly. Fallback to the full
        # viewport if the intersection is degenerate (defensive; Qt should
        # always give us a rect that overlaps the visible area).
        ev_rect = event.rect()
        iter_left = max(scroll_position, ev_rect.left())
        iter_right = min(visible_right, ev_rect.right() + 1)
        if iter_right <= iter_left:
            iter_left = scroll_position
            iter_right = visible_right

        sec_start = max(0, int(iter_left / wpp))
        sec_end = min(int(duration), int(iter_right / wpp) + 1)
        timeline_cfg = session.CONFIG.get('timeline', {})
        show_grid = timeline_cfg.get('show_grid', False)
        grid_type = timeline_cfg.get('grid_type', False)
        widget._paint_ruler(painter, look, ev_rect, iter_left, iter_right, duration, wpp)

        grid_line, grid_line_width = timeline_shapes.natural_shape(widget, look['grid_line_svg'], look.color('grid_color'),
                                                    widget.height()) if show_grid else (None, 0.0)

        def grid_at(xpos):
            if grid_line is not None:
                timeline_shapes.draw(painter, grid_line, xpos - grid_line_width / 2.0, 0.0)
            else:
                painter.drawLine(xpos, 0, xpos, widget.height())

        for sec in range(sec_start, sec_end):
            xpos = sec * wpp
            if show_grid and grid_type == 'seconds':
                painter.setPen(grid_pen)
                grid_at(xpos)

        if show_grid:
            if grid_type == 'frames':
                framerate = session.VIDEO.get('framerate') or 25
                pixels_per_frame = wpp / framerate
                # Skip if frames are sub-pixel — drawing them is wasted work.
                if pixels_per_frame >= 1.0:
                    painter.setPen(grid_pen)
                    # iter_left/iter_right narrows to the dirty strip — see
                    # the comment block at the top of paintEvent.
                    frame_start = max(0, int(iter_left / pixels_per_frame))
                    frame_end = int(iter_right / pixels_per_frame) + 1
                    for frame_i in range(frame_start, frame_end):
                        grid_at(frame_i * pixels_per_frame)
            elif grid_type == 'shot_changes' and session.VIDEO.get('shot_changes'):
                painter.setPen(grid_pen)
                visible_start_sec = iter_left / wpp
                visible_end_sec = iter_right / wpp
                for cut in session.VIDEO['shot_changes']:
                    if cut < visible_start_sec or cut > visible_end_sec:
                        continue
                    grid_at(cut * wpp)

        if session.REPEAT_DURATION_BUFFER:
            rep_rect = QRectF(
                session.REPEAT_DURATION_BUFFER[0][0] * widget.width_proportion,
                0,
                (session.REPEAT_DURATION_BUFFER[0][1] - session.REPEAT_DURATION_BUFFER[0][0]) * widget.width_proportion,
                widget.height()
            )

            repeat_color = look.color('repeat_area_color')
            if look['repeat_area_gradient']:
                grad = QLinearGradient(0, 0, 0, 100)
                grad.setColorAt(0, repeat_color)
                faded = QColor(repeat_color)
                faded.setAlpha(0)
                grad.setColorAt(1, faded)
                painter.fillRect(rep_rect, grad)
            else:
                painter.fillRect(rep_rect, repeat_color)

        if widget.waveform_manager.samples is not None and look['show_waveform']:
            # The waveform is drawn once a tile (WAVEFORM_TILE px of the
            # timeline) and copied after: a full repaint used to fill a path
            # of thousands of points, the most of its time. Only the tiles in
            # the strip being painted are copied.
            tile_first = int(iter_left // WAVEFORM_TILE)
            tile_last = int((iter_right - 1) // WAVEFORM_TILE)
            painter.save()
            opacity = timeline_shapes.waveform_setting()[1]
            for manager, kind, gain in widget.waveform_layers():
                if gain <= 0.0:
                    continue
                painter.setOpacity(opacity * gain)
                for index in range(tile_first, tile_last + 1):
                    tile = widget._waveform_tile(look, index, manager, kind)
                    if tile is not None:
                        painter.drawPixmap(QPointF(index * WAVEFORM_TILE, 0.0), tile)
            painter.restore()

        # Onset markers (consonant-onset visual aid — see
        # `subtitld.modules.onset_detection`). Drawn AFTER the main
        # waveform so they read against it, but BEFORE the speaker
        # tracks / subtitles / dubs so the subtitle rect covers them.
        #
        # Suppressed during playback. The markers are a precision
        # alignment aid (pause + nudge dubs against plosives) — they
        # have no informational value while the playhead is moving.
        # Drawing them costs one QPointF allocation per visible
        # background onset + one QLineF per visible dub-onset; with
        # 60 s of speech in view that's ~600 + ~600 PyObject
        # allocations per paintEvent, all on the main thread. At 30 Hz
        # playhead refresh + ad-hoc scroll repaints, the GIL is held
        # long enough that the sounddevice callback misses its window
        # and audio cuts. Honoring the toggle the moment playback
        # stops feels instant to the user; the cost is zero when paused.
        _is_playing = False
        try:
            _is_playing = not widget.window().preview_panel_player.is_paused()
        except Exception:
            pass
        show_onset_markers = (
            not _is_playing
            and bool(session.CONFIG.get('timeline', {}).get('show_onset_markers', False))
        )
        if (show_onset_markers
                and widget.background_onsets is not None
                and len(widget.background_onsets) > 0
                and widget.width_proportion > 0):
            try:
                onsets = widget.background_onsets
                wpp = widget.width_proportion
                pm = widget._onset_marker_pixmap()
                pm_w = pm.width()
                # Cull to dirty rect. Each marker tail can leak `pm_w`
                # px to the right of its line, so widen the left search
                # to include onsets whose tail crosses into view.
                t_left = (iter_left - pm_w) / wpp
                t_right = iter_right / wpp
                lo = int(np.searchsorted(onsets, t_left, side='left'))
                hi = int(np.searchsorted(onsets, t_right, side='right'))
                for i in range(lo, hi):
                    painter.drawPixmap(QPointF(float(onsets[i]) * wpp, 0.0), pm)
            except Exception:
                # Never let onset overlay take down the paint event —
                # log once and continue so the rest of the timeline
                # still renders.
                import traceback, sys
                traceback.print_exc(file=sys.stderr)

        if widget.show_speaker_tracks and widget.show_speaker_color and cue_kinds.shown(cue_kinds.SUBTITLE):
            for i, speaker in enumerate(list(session.SPEAKERS.keys())):
                track_height = widget.subtitle_height / len(list(session.SPEAKERS.keys()))
                
                grad = QLinearGradient(0, widget.subtitle_y + (track_height*i), 0, widget.subtitle_y + (track_height*i) + track_height)

                c1 = QColor(session.SPEAKERS[speaker].get('color', '#b8cee0'))
                c1.setAlpha(0)
                grad.setColorAt(0, c1)
                c2 = QColor(session.SPEAKERS[speaker].get('color', '#b8cee0'))
                c2.setAlpha(15)
                grad.setColorAt(1, c2)

                track_rect = QRectF(
                    0,
                    widget.subtitle_y + (track_height*i),
                    widget.width(),
                    track_height
                )

                painter.fillRect(track_rect, grad)
                if session.SPEAKERS[speaker].get('image', None):
                    qimage = session.SPEAKERS[speaker]['image']
                    qimage_size = int(track_height * .3)
                    qimage = qimage.scaled(qimage_size, qimage_size)

                    x = scroll_position + 6
                    y = widget.subtitle_y + (track_height * (i+1)) - qimage_size + 6

                    painter.save()

                    path = QPainterPath()
                    path.addEllipse(x, y, qimage_size, qimage_size)
                    painter.setClipPath(path)

                    painter.drawImage(x, y, qimage)

                    painter.restore()


        if session.SUBTITLE.segments:
            painter.setOpacity(1)

            # The first mark or title made (or the last removed) moves the
            # subtitles' lane.
            if widget._present_kinds() != getattr(widget, '_kinds_present', None):
                widget._apply_geometry()
            # The kinds of cue hidden from the timeline (its buttons).
            hidden_kinds = {kind for kind in cue_kinds.KINDS if not cue_kinds.shown(kind)}
            # The audio clips have a button of their own: of a hidden
            # subtitle, its clip is still drawn.
            clips_shown = cue_kinds.shown(cue_kinds.AUDIO_CLIP)
            # Each theme's timing looked up once a paint.
            timings = {}

            def animation_of(cue):
                own = cue.get('title_theme') if cue_kinds.kind_of(cue) == cue_kinds.TITLE else cue.get('theme')
                key = (cue_kinds.kind_of(cue), own)
                if key not in timings:
                    timings[key] = themes.animation(cue)
                return timings[key]
            ordered_segments = [cue for cue in session.SUBTITLE.segments
                                if not hidden_kinds or cue_kinds.kind_of(cue) not in hidden_kinds
                                or clips_shown and cue.get('dubbing')]
            selected_subtitle = session.SUBTITLE.selected
            if selected_subtitle in ordered_segments:
                ordered_segments.remove(selected_subtitle)
                ordered_segments.append(selected_subtitle)
            # Subtitles that overlap cascade, the lower box in front.
            cascade = widget.cascade()
            if cascade:
                ordered_segments.sort(key=lambda cue: timeline_cascade.rank(cue, cascade))

            # Use the SCROLL VIEWPORT range here, NOT the dirty-strip
            # range. A subtitle's dub band can be drawn wider than the
            # subtitle's own [start, end] bounds — subclips with
            # negative offsets extend before the subtitle, stretched /
            # trimmed subclips after. If we filtered by the strip, a
            # paint event whose dirty rect is JUST the playhead strip
            # would skip every subtitle that doesn't overlap the strip
            # by its own bounds — and the off-strip pixels of any dub
            # band crossing the strip would never get refreshed,
            # producing the "split / vanishing left half" glitch the
            # user reported during playback. Qt still clips the actual
            # painting to the strip, so we just spend a few extra
            # checks iterating visible subtitles — cheap.
            visible_start_sec = scroll_position / wpp
            visible_end_sec = visible_right / wpp
            # Where each mark is, across the timeline, where the look says
            # so: a line from its top edge down through the mark, fading out
            # by the middle, behind the boxes (their own start line is drawn
            # with each mark).
            if cue_kinds.MARK not in hidden_kinds and look.box(timeline_style.MARK)['start_line'] == 'across':
                widget._paint_mark_lines(painter, ordered_segments, visible_start_sec, visible_end_sec)
            if cue_kinds.VIDEO not in hidden_kinds:
                widget._paint_layer_lanes(painter, timeline_style.VIDEO, widget.video_lanes, scroll_position, visible_right)
            if cue_kinds.TITLE not in hidden_kinds and len(widget.title_lanes) > 1:
                widget._paint_layer_lanes(painter, timeline_style.TITLE, widget.title_lanes, scroll_position, visible_right)
            speakers_keys = list(session.SPEAKERS.keys()) if widget.show_speaker_tracks and session.SPEAKERS else []
            speakers_index = {name: i for i, name in enumerate(speakers_keys)}
            speakers_count = len(speakers_keys)
            # Each kind of cue's box look, made when the first of its kind is
            # drawn and kept until the look (or the text's alignment) changes.
            if getattr(widget, '_box_paints_for', None) != (look, widget.subtitle_alignment):
                widget._box_paints_for, widget._box_paints = (look, widget.subtitle_alignment), {}
            box_paints = widget._box_paints
            dirty_rect = QRectF(ev_rect)
            # The strips a dragged playhead left and went to come as one
            # paint: a cue between them, in neither, is not drawn.
            dirty_region = event.region()
            if dirty_region.rectCount() > 1:
                def in_dirty(rect):
                    return dirty_region.intersects(rect.toAlignedRect())
            else:
                def in_dirty(rect):
                    return rect.intersects(dirty_rect)
            painted_kind = None
            current_selected = session.SUBTITLE.selected

            # ---- Per-paint invariants ----
            # Every subtitle in the loop was paying the cost of these dict
            # lookups + QColor allocations: with ~100 visible subtitles
            # this is ~600 dict-walks and ~6 QColor allocs per paint, on
            # the main thread, holding the GIL away from the audio
            # callback. Hoist once.
            dubbing_enabled = clips_shown and session.CONFIG.get('dubbing', {}).get('enabled', False)
            quality_check_enabled = session.CONFIG.get('quality_check', {}).get('enabled', False)
            review_track = review_marks.track()
            translation_cfg = session.CONFIG.get('translation', {})
            translation_opts = translation_cfg.get('engine_options', {}) if isinstance(translation_cfg, dict) else {}
            show_translations = translation_opts.get('show_translations', False)
            translation_target_lang = translation_opts.get('target_language', 'en-us')
            dub_waveform_color = look.color('dub_waveform_color')
            _rec_pending = getattr(widget, 'record_pending', None) or ()
            if _rec_pending:
                # Not `_, _, pen, body = ...`: assigning `_` anywhere in this
                # function makes it a local for all of it, which hides the
                # translation function `_()` the empty-state label calls.
                _rec_pen, _rec_body = _live_colors()[2:]
                _rec_pen = QPen(_rec_pen, 1.0, Qt.DashLine)

            for subtitle in ordered_segments:
                if subtitle['start'] > visible_end_sec:
                    continue
                if subtitle['end'] < visible_start_sec:
                    continue
                # Skip subtitles whose speaker is hidden via the eye toggle
                # in the speakers panel — keeps them in the model but stops
                # rendering them on the timeline.
                # Marks and titles are nobody's: no speaker hides or colours them.
                kind = timeline_style.kind_of(subtitle)
                clip_only = kind in hidden_kinds
                speaker_name = subtitle.get('speaker', 'A') if kind == timeline_style.SUBTITLE else None
                speaker_data = (session.SPEAKERS.get(speaker_name) or {}) if speaker_name else {}
                if speaker_data.get('hidden'):
                    continue
                speaker_color_str = speaker_data.get('color')

                if kind != painted_kind:
                    painted_kind = kind
                    if kind not in box_paints:
                        box_paints[kind] = _box_paint(widget, look.box(kind))
                    (lane_y, lane_height, selected_fill, unselected_fill, fill_gradient, selected_fill_end,
                     unselected_fill_end, box_radius, box_inset, box_border_width, box_pen, selected_box_pen,
                     padding_x, padding_y, speaker_strip_height, subtitle_border_color, text_color_unselected,
                     text_color_selected, qc_failed_color, translation_separator_color, smart_splice_line_color,
                     subtitle_font, text_flags, box_look) = (*widget.lane(kind), *box_paints[kind])
                    qc_text_color_unselected, qc_text_color_selected = text_color_unselected, text_color_selected
                    # The smart split's divider between the words: the box's text, faint,
                    # to show on a box of any colour.
                    smart_splice_divider_color = QColor(text_color_unselected)
                    smart_splice_divider_color.setAlpha(90)
                    # The kind's frames place the speaker's colour: no strip of the timeline's.
                    kind_places_speaker = timeline_frames.places_speaker(box_look)
                    painter.setFont(subtitle_font)
                    if kind == timeline_style.MARK:
                        # A mark's text: on one line, from its start.
                        text_flags = (text_flags & ~(Qt.AlignHorizontal_Mask | Qt.TextWordWrap)) | Qt.AlignLeft

                subtitle_track = [0, 1]
                if speakers_count and speaker_name:
                    subtitle_track = [speakers_index.get(speaker_name, 0), speakers_count]
                cue_lane_y, cue_lane_height = lane_y, lane_height
                if kind in (timeline_style.VIDEO, timeline_style.TITLE):
                    # A video layer in its layer's lane, a title in its track's.
                    cue_lane_y, cue_lane_height = widget.layer_lanes(kind).get(cue_kinds.layer_of(subtitle),
                                                                               (lane_y, lane_height))

                row_height = cue_lane_height / subtitle_track[1]
                box_top, box_height = timeline_cascade.band(cascade.get(id(subtitle)),
                                                            cue_lane_y + row_height * subtitle_track[0], row_height)
                subtitle_rect = QRectF(
                    subtitle['start'] * widget.width_proportion,
                    box_top,
                    (subtitle['end'] - subtitle['start']) * widget.width_proportion,
                    box_height
                )
                if kind == timeline_style.MARK and not cue_kinds.has_end(subtitle):
                    # A mark with no end is its label alone.
                    subtitle_rect.setWidth(widget.mark_width(subtitle))

                # Wholly outside what is being painted (while the video plays,
                # a strip around the playhead): none of it shows, but for a
                # dub clip, which can reach past it, and the live take's cue.
                if not in_dirty(subtitle_rect.adjusted(-2, -2, 2, 2)) \
                        and not (dubbing_enabled and subtitle.get('dubbing')) and subtitle is not _live_sub:
                    continue

                # Boxes are see-through: one behind others is not drawn
                # where they are, or its text would show under theirs.
                over = timeline_cascade.in_front(subtitle, cascade)
                if over:
                    uncovered = QPainterPath()
                    uncovered.addRect(QRectF(scroll_position - 50, 0, visible_right - scroll_position + 100, widget.height()))
                    for other in over:
                        covered = QPainterPath()
                        # A little wider, for a gap that tells two boxes of one colour apart.
                        covered.addRoundedRect(widget._front_rect(other, cascade).adjusted(-1.5, -1.5, 1.5, 1.5),
                                               box_radius, box_radius, Qt.AbsoluteSize)
                        uncovered = uncovered.subtracted(covered)
                    painter.setClipPath(uncovered)
                elif cascade:
                    painter.setClipping(False)

                subtitle_locked = subtitle.get('locked', False)
                # The selected subtitle's pieces moved with Shift: it is
                # drawn locked, its pieces as ever.
                held_still = not subtitle_locked and timeline_pieces.held(widget, subtitle)
                full_subtitle_rect = QRectF(subtitle_rect)

                # The box as the look draws it: the gap off its sides (never
                # past half its width), its border inside it.
                inset = min(box_inset, subtitle_rect.width() / 4.0)
                box_rect = subtitle_rect.adjusted(inset, 0, -inset, 0)
                if box_border_width:
                    half = box_border_width / 2.0
                    box_rect.adjust(half, half, -half, -half)
                is_current = current_selected == subtitle
                qc_approved = quality_check.approved(subtitle) if quality_check_enabled else True
                # The state's SVG frame, if the kind's look has one: drawn in
                # place of the fill and the border.
                if held_still:
                    frame_state = 'locked'
                elif is_current:
                    frame_state = 'selected'
                elif not qc_approved:
                    frame_state = 'failed'
                elif subtitle is widget.subtitle_under_the_cursor:
                    frame_state = 'hover'
                else:
                    frame_state = 'locked' if subtitle_locked else 'normal'
                frame_name = box_look.frame_name(frame_state)
                frame = timeline_frames.get(frame_name)
                painter.setPen(selected_box_pen if is_current else box_pen)
                fill_now = selected_fill if is_current else unselected_fill
                if kind == timeline_style.MARK:
                    fill_now = _category_fill(subtitle, fill_now, is_current)
                if fill_gradient:
                    box_fill = QLinearGradient(0, box_rect.top(), 0, box_rect.bottom())
                    box_fill.setColorAt(0, selected_fill if is_current else unselected_fill)
                    box_fill.setColorAt(1, selected_fill_end if is_current else unselected_fill_end)
                    painter.setBrush(QBrush(box_fill))
                else:
                    painter.setBrush(fill_now)
                if subtitle_locked:
                    painter.save()
                    painter.setOpacity(0.18)
                elif held_still:
                    # Only its box, not the pieces drawn on it.
                    painter.save()
                    painter.setOpacity(0.35)

                # A recorder placeholder still waiting for its transcript is a
                # real subtitle (selectable, editable) drawn in the faded
                # "not committed yet" palette the live cue uses.
                rec_pending = bool(_rec_pending) and subtitle.get('_rec') in _rec_pending
                # A video layer not made yet (or being made, or out of date):
                # its box faint, filling up as a progress bar while it is made.
                box_passes = _video_box_passes(box_rect, subtitle) if kind == timeline_style.VIDEO \
                    else () if clip_only else _PLAIN_BOX_PASS
                for box_clip, box_opacity in box_passes:
                    if box_clip is not None:
                        painter.save()
                        painter.setClipRect(box_clip, Qt.IntersectClip)
                        painter.setOpacity(painter.opacity() * box_opacity)
                    if rec_pending:
                        painter.save()
                        painter.setPen(_rec_pen)
                        if current_selected != subtitle:
                            painter.setBrush(_rec_body)
                        painter.drawRoundedRect(box_rect, box_radius, box_radius, Qt.AbsoluteSize)
                        painter.restore()
                    elif frame is not None:
                        # Only where it is being painted: during playback, that
                        # is a strip around the playhead, and a frame is several
                        # calls from Python a box.
                        if box_rect.intersects(dirty_rect):
                            speaker_hex = QColor(speaker_color_str).name(QColor.HexRgb) \
                                if widget.show_speaker_color and speaker_color_str else None
                            box_color = fill_now
                            timeline_frames.paint(painter, frame, box_rect, box_color.name(QColor.HexRgb),
                                                  widget.devicePixelRatioF(), frame_name, speaker_hex, box_color.alphaF())
                    else:
                        painter.drawRoundedRect(box_rect, box_radius, box_radius, Qt.AbsoluteSize)
                    if box_clip is not None:
                        painter.restore()
                if kind == timeline_style.VIDEO and box_rect.intersects(dirty_rect):
                    # Where the layer's render is (modules.video_layer_render).
                    _paint_video_state(painter, box_rect, subtitle)
                    # Masks hatched; a layer and its mask marked while either is selected.
                    _paint_mask(painter, box_rect, box_radius, subtitle, current_selected)
                if kind == timeline_style.VIDEO and box_rect.intersects(dirty_rect):
                    # Guides: a dotted line along them.
                    _paint_guide(painter, box_rect, box_radius, subtitle)
                if kind == timeline_style.SUBTITLE and not clip_only and box_rect.intersects(dirty_rect):
                    # Review (interface.review_marks): the state a line along its bottom, open notes a badge.
                    review_marks.paint_state_bar(painter, box_rect.adjusted(min(box_radius, box_rect.width() / 4), 0,
                                                                            -min(box_radius, box_rect.width() / 4), 0),
                                                 subtitle, review_track, vertical=False)
                    review_marks.paint_note_badge(painter, box_rect, subtitle)
                if held_still:
                    painter.restore()
                # An animated theme's intro and outro (modules.themes): a
                # fade over the box from each end for as long as they take,
                # in a warning red where the cue is shorter than both.
                timing = animation_of(subtitle) if kind != timeline_style.MARK and not clip_only else None
                if timing and box_rect.intersects(dirty_rect):
                    _paint_animation_zones(painter, box_rect, box_radius, timing,
                                           float(subtitle['end']) - float(subtitle['start']), widget.width_proportion)
                # Its keyframes (modules.keyframes): a mark for each key,
                # as the look draws them, filled on the selected cue.
                if subtitle.get('animation') and not clip_only and box_rect.intersects(dirty_rect):
                    keyframe_widgets.paint_keys(painter, box_rect, subtitle, look.box(kind),
                                                current_selected is subtitle, widget.devicePixelRatioF())
                if kind == timeline_style.MARK and box_look['start_line'] != 'none':
                    # Where the mark is: its start, a line in its colour, darker.
                    edge_color = QColor(fill_now.darker(170))
                    edge_color.setAlpha(255)
                    painter.fillRect(QRectF(box_rect.left(), box_rect.top(), 2, box_rect.height()), edge_color)

                if subtitle.get('dubbing') and dubbing_enabled:
                    dub = subtitle['dubbing'][0]
                    dub_path = dub.get('path')
                    if dub_path:
                        widget._request_dub_peaks(dub_path)
                        peaks = widget.dub_peaks.get(dub_path)
                        if peaks is None and not os.path.exists(dub_path):
                            # The dub's source WAV isn't on disk yet —
                            # almost certainly the USFX Phase 2 extractor
                            # is still streaming `assets/dubs/*` from the
                            # zip. Paint a hatched gray band at the
                            # subtitle's width as a "loading" indicator;
                            # when `_on_usfx_member_ready` fires we'll
                            # re-paint and `_request_dub_peaks` will
                            # spawn the real peaks worker. Falling back
                            # to the subtitle's own duration (rather than
                            # any dub-recorded width) is intentional: we
                            # have no way to know the real dub duration
                            # without reading the file, so the placeholder
                            # always sits flush under the subtitle.
                            band_ratio = widget.clip_band_ratio()
                            placeholder_x = subtitle['start'] * widget.width_proportion
                            placeholder_w = max(
                                0.0,
                                (subtitle['end'] - subtitle['start']) * widget.width_proportion,
                            )
                            if placeholder_w > 1:
                                placeholder_rect = QRectF(
                                    placeholder_x,
                                    subtitle_rect.top() + subtitle_rect.height() * (1.0 - band_ratio),
                                    placeholder_w,
                                    subtitle_rect.height() * band_ratio,
                                )
                                painter.save()
                                painter.setPen(Qt.NoPen)
                                # BDiagPattern is the standard Qt
                                # "candy-striped, not ready" look. The
                                # color is a desaturated speaker color so
                                # rows still read as belonging to the
                                # right speaker — just clearly muted vs
                                # the saturated fill used for ready clips.
                                hatch_color = QColor(speaker_color_str or '#1a73a8')
                                hatch_color.setAlpha(90)
                                painter.setBrush(QBrush(hatch_color, Qt.BDiagPattern))
                                painter.drawRoundedRect(
                                    placeholder_rect, 3.0, 3.0, Qt.AbsoluteSize,
                                )
                                painter.restore()
                        if peaks is not None:
                            mins, maxs, duration = peaks
                            # Independent-subclip model: the dub band is the
                            # bounding box of all subclips, but each subclip
                            # draws its OWN rounded rect inside the band so
                            # gaps and overlaps are visible. `dub_w` is just
                            # for the legacy stretch handle / lock badge
                            # anchoring; per-subclip rects use the offset
                            # field directly.
                            from subtitld.modules import dub_clip as _dub_clip
                            extent_lo, extent_hi = _dub_clip.clip_extent(dub)
                            total_dub_dur = max(0.0, extent_hi - extent_lo) or duration
                            dub_w = total_dub_dur * widget.width_proportion
                            if widget.dub_stretching is not None and widget.dub_stretching['subtitle'] is subtitle:
                                dub_w = widget.dub_stretching['current_width']
                            # Multi-subclip stretch (post-split, ffmpeg
                            # path) widens a single subclip rather than
                            # the whole dub — but `dub_inset` (and the
                            # `setClipRect` below) must still grow to
                            # cover the stretched subclip's new right
                            # edge, otherwise the waveform inside the
                            # stretched portion gets cropped.
                            elif (widget.dub_subclip_drag is not None
                                    and widget.dub_subclip_drag.get('mode') == 'stretch'
                                    and widget.dub_subclip_drag.get('dub') is dub):
                                drag = widget.dub_subclip_drag
                                drag_idx = drag.get('segment_index', -1)
                                seg_list = list(_dub_clip.iter_segment_ranges(dub))
                                if 0 <= drag_idx < len(seg_list):
                                    seg_t0_drag, _t1_old, _s = seg_list[drag_idx]
                                    new_t1 = seg_t0_drag + drag['current_width'] / widget.width_proportion
                                    new_hi = new_t1
                                    for _j, (_t0, _t1, _s2) in enumerate(seg_list):
                                        if _j == drag_idx:
                                            continue
                                        if _t1 > new_hi:
                                            new_hi = _t1
                                    dub_w = max(0.0, new_hi - extent_lo) * widget.width_proportion
                            if dub_w > 1:
                                band_ratio = widget.clip_band_ratio()
                                # `dub_inset` is the outer band — used for
                                # lock-badge / stretch-handle layout and for
                                # clipping the waveform paint. Anchor it at
                                # `extent_lo` (the actual leftmost subclip)
                                # rather than the dub origin (`dub['start']`),
                                # otherwise subclips offset rightward or
                                # leftward from the dub origin end up
                                # outside `dub_inset` and the `setClipRect`
                                # below crops their waveforms.
                                dub_inset_left = extent_lo * widget.width_proportion
                                dub_inset = QRectF(
                                    dub_inset_left,
                                    subtitle_rect.top() + subtitle_rect.height() * (1.0 - band_ratio),
                                    dub_w,
                                    subtitle_rect.height() * band_ratio,
                                )
                                fill_color = QColor(speaker_color_str or '#1a73a8')
                                fill_color.setAlpha(204)
                                painter.save()
                                painter.setPen(Qt.NoPen)
                                painter.setBrush(fill_color)

                                subtitle_start_x = subtitle['start'] * widget.width_proportion
                                subtitle_end_x = subtitle['end'] * widget.width_proportion

                                # Iterate subclips: each gets its own
                                # rounded rect with corner squaring on any
                                # edge that's inside the subtitle (matches
                                # the legacy "tucked-in" look). Edges that
                                # extend outside the subtitle keep the
                                # rounded corner so the dub clearly "spills"
                                # past the subtitle bound. We also collect
                                # subclip ranges here for the waveform pass
                                # below so we only iterate dub_clip helpers
                                # once.
                                segment_ranges = list(_dub_clip.iter_segment_ranges(dub))
                                hovered_subclip = widget.dub_subclip_hovered
                                dragging_subclip = widget.dub_subclip_drag
                                # Live stretch preview: the legacy stretch
                                # interaction only exists for single-subclip
                                # dubs, but the per-subclip iter_segment_ranges
                                # is driven by the on-disk source duration —
                                # so without this override the dub rect would
                                # stay at its original width while only the
                                # stretch icon's `dub_inset` widened. Force
                                # the one subclip to follow `current_width`
                                # so the whole clip rectangle tracks the
                                # cursor live.
                                stretch_active_here = (
                                    widget.dub_stretching is not None
                                    and widget.dub_stretching['subtitle'] is subtitle
                                    and len(segment_ranges) == 1
                                )
                                # Live stretch-preview geometry for a subclip.
                                # Returns the (left, right) screen x to draw
                                # during a drag. Right edge follows the cursor
                                # (`current_width` from the ORIGINAL left).
                                # When a plosive mark is the pivot, the LEFT
                                # edge also moves so the clip scales about the
                                # pivot (mark stays put) — matching what
                                # `_apply_subclip_stretch` commits on release.
                                # No active drag on this subclip → unchanged.
                                def _stretch_preview_edges(sub_idx, sx0_default, sx1_default):
                                    drag = widget.dub_subclip_drag
                                    st = None
                                    if (drag is not None
                                            and drag.get('dub') is dub
                                            and drag.get('segment_index') == sub_idx
                                            and drag.get('mode') == 'stretch'):
                                        st = drag
                                    elif stretch_active_here and sub_idx == 0:
                                        st = widget.dub_stretching
                                    if st is None:
                                        return sx0_default, sx1_default
                                    new_right = sx0_default + st['current_width']
                                    pivot_x = st.get('pivot_x')
                                    if pivot_x is None:
                                        return sx0_default, new_right
                                    denom = sx1_default - pivot_x
                                    if abs(denom) < 1e-6:
                                        return sx0_default, new_right
                                    ratio = (new_right - pivot_x) / denom
                                    if ratio <= 0:
                                        return sx0_default, new_right
                                    new_left = pivot_x + (sx0_default - pivot_x) * ratio
                                    return new_left, new_right
                                for sub_idx, (seg_t0, seg_t1, seg) in enumerate(segment_ranges):
                                    sx0, sx1 = _stretch_preview_edges(
                                        sub_idx,
                                        seg_t0 * widget.width_proportion,
                                        seg_t1 * widget.width_proportion,
                                    )
                                    sw = max(0.0, sx1 - sx0)
                                    if sw < 1:
                                        continue
                                    sub_rect = QRectF(
                                        sx0, dub_inset.top(),
                                        sw, dub_inset.height(),
                                    )
                                    bl_inside = not clip_only and subtitle_start_x <= sx0 <= subtitle_end_x
                                    br_inside = not clip_only and subtitle_start_x <= sx1 <= subtitle_end_x
                                    r = 3.0
                                    px = sub_rect.x()
                                    py = sub_rect.y()
                                    pw = sub_rect.width()
                                    ph = sub_rect.height()
                                    sub_path = QPainterPath()
                                    sub_path.moveTo(px + r, py)
                                    sub_path.lineTo(px + pw - r, py)
                                    sub_path.arcTo(px + pw - 2 * r, py, 2 * r, 2 * r, 90, -90)
                                    if br_inside:
                                        sub_path.lineTo(px + pw, py + ph)
                                    else:
                                        sub_path.lineTo(px + pw, py + ph - r)
                                        sub_path.arcTo(px + pw - 2 * r, py + ph - 2 * r, 2 * r, 2 * r, 0, -90)
                                    if bl_inside:
                                        sub_path.lineTo(px, py + ph)
                                    else:
                                        sub_path.lineTo(px + r, py + ph)
                                        sub_path.arcTo(px, py + ph - 2 * r, 2 * r, 2 * r, 270, -90)
                                    sub_path.lineTo(px, py + r)
                                    sub_path.arcTo(px, py, 2 * r, 2 * r, 180, -90)
                                    sub_path.closeSubpath()
                                    # Highlight the hovered/dragged subclip
                                    # by brightening its fill — gives a
                                    # visual handle for the body-drag.
                                    is_active = False
                                    if hovered_subclip and hovered_subclip['dub'] is dub \
                                            and hovered_subclip['segment_index'] == sub_idx:
                                        is_active = True
                                    if dragging_subclip and dragging_subclip['dub'] is dub \
                                            and dragging_subclip['segment_index'] == sub_idx:
                                        is_active = True
                                    if is_active:
                                        hl = QColor(speaker_color_str or '#1a73a8')
                                        hl = hl.lighter(140)
                                        hl.setAlpha(230)
                                        painter.setBrush(hl)
                                    else:
                                        painter.setBrush(fill_color)
                                    painter.drawPath(sub_path)

                                    # Edge-hover highlight — matches the
                                    # subtitle edge style (8px L-shape with
                                    # a fading white gradient). Drawn when
                                    # the user is hovering the matching
                                    # edge of this subclip OR actively
                                    # trimming/stretching it. Skipped when
                                    # a body-move drag is in progress so
                                    # the dragged subclip doesn't grow an
                                    # extra highlight on top of its
                                    # brightened fill.
                                    edge_side = None
                                    eh = widget.dub_subclip_edge_hovered
                                    if eh and eh['dub'] is dub and eh['segment_index'] == sub_idx:
                                        edge_side = eh.get('side')
                                    if dragging_subclip and dragging_subclip['dub'] is dub \
                                            and dragging_subclip['segment_index'] == sub_idx:
                                        dm = dragging_subclip.get('mode')
                                        if dm == 'trim_left':
                                            edge_side = 'left'
                                        elif dm == 'trim_right':
                                            edge_side = 'right'
                                    if edge_side in ('left', 'right'):
                                        handle_w = min(8.0, pw * 0.4)
                                        er = 3.0
                                        if edge_side == 'right':
                                            ex_outer = px + pw
                                            ex_inner = ex_outer - handle_w
                                            edge_path = QPainterPath()
                                            edge_path.moveTo(ex_inner, py)
                                            edge_path.lineTo(ex_outer - er, py)
                                            edge_path.arcTo(ex_outer - 2 * er, py, 2 * er, 2 * er, 90, -90)
                                            edge_path.lineTo(ex_outer, py + ph - er)
                                            edge_path.arcTo(ex_outer - 2 * er, py + ph - 2 * er, 2 * er, 2 * er, 0, -90)
                                            edge_path.lineTo(ex_inner, py + ph)
                                            grad = QLinearGradient(ex_outer, 0, ex_inner, 0)
                                        else:
                                            ex_outer = px
                                            ex_inner = ex_outer + handle_w
                                            edge_path = QPainterPath()
                                            edge_path.moveTo(ex_inner, py)
                                            edge_path.lineTo(ex_outer + er, py)
                                            edge_path.arcTo(ex_outer, py, 2 * er, 2 * er, 90, 90)
                                            edge_path.lineTo(ex_outer, py + ph - er)
                                            edge_path.arcTo(ex_outer, py + ph - 2 * er, 2 * er, 2 * er, 180, 90)
                                            edge_path.lineTo(ex_inner, py + ph)
                                            grad = QLinearGradient(ex_outer, 0, ex_inner, 0)
                                        grad.setColorAt(0, QColor(255, 255, 255, 255))
                                        grad.setColorAt(1, QColor(255, 255, 255, 0))
                                        painter.setPen(QPen(QBrush(grad), 2))
                                        painter.setBrush(Qt.NoBrush)
                                        painter.drawPath(edge_path)
                                        painter.setPen(Qt.NoPen)

                                # Lock badge — anchors the clip to the subtitle.
                                # Padlock sits at the clip's VISIBLE left edge
                                # (`dub_inset_left` = extent_lo), not the dub
                                # origin (`dub_x` = dub['start']). For a clip
                                # cropped at the start the two diverge, and
                                # anchoring at the origin left the padlock
                                # floating away from the clip it locks.
                                clip_locked = bool(dub.get('locked'))
                                lock_hovered = (widget.dub_lock_hovered == id(subtitle))
                                if clip_locked or lock_hovered:
                                    badge_h = 14.0
                                    badge_r = badge_h / 2.0
                                    clip_left_x = dub_inset_left
                                    if clip_left_x < subtitle_start_x:
                                        circle_x = clip_left_x
                                        extent_to = subtitle_start_x
                                    elif clip_left_x > subtitle_end_x:
                                        circle_x = subtitle_end_x
                                        extent_to = clip_left_x
                                    else:
                                        circle_x = clip_left_x
                                        extent_to = clip_left_x
                                    badge_left = min(circle_x, extent_to) - badge_r
                                    badge_right = max(circle_x, extent_to) + badge_r
                                    badge_cy = dub_inset.bottom()
                                    if clip_locked and lock_hovered:
                                        badge_alpha = 0.7
                                    elif clip_locked:
                                        badge_alpha = 1.0
                                    else:
                                        badge_alpha = 0.45
                                    painter.save()
                                    painter.setOpacity(badge_alpha)
                                    painter.setPen(Qt.NoPen)
                                    painter.setBrush(subtitle_border_color)
                                    badge_rect = QRectF(badge_left, badge_cy - badge_r, badge_right - badge_left, badge_h)
                                    painter.drawRoundedRect(badge_rect, badge_r, badge_r, Qt.AbsoluteSize)
                                    # Padlock glyph centered on circle_x
                                    painter.setPen(QPen(QColor(255, 255, 255, 230), 1.2))
                                    painter.setBrush(Qt.NoBrush)
                                    shackle = QRectF(circle_x - 2.4, badge_cy - 4.0, 4.8, 4.4)
                                    painter.drawArc(shackle, 0, 180 * 16)
                                    painter.setPen(Qt.NoPen)
                                    painter.setBrush(QColor(255, 255, 255, 230))
                                    body = QRectF(circle_x - 3.2, badge_cy - 0.5, 6.4, 5.0)
                                    painter.drawRoundedRect(body, 1.0, 1.0, Qt.AbsoluteSize)
                                    painter.restore()

                                # Stretch handle (right-edge bars + ratio
                                # readout) drawn per subclip. Click + drag
                                # the bars = stretch (changes timeline
                                # duration via ffmpeg atempo; preserves the
                                # source content). Click + drag the bare
                                # right edge = trim (changes which slice
                                # of the source plays). Single-subclip
                                # dubs keep the legacy stretch behavior
                                # (provider re-synthesis where supported).
                                if not subtitle_locked:
                                    n_subs = len(segment_ranges)
                                    subtitle_id = id(subtitle)
                                    legacy_end_hovered = (
                                        n_subs == 1
                                        and widget.dub_hovered_handle
                                        and widget.dub_hovered_handle[0] == subtitle_id
                                        and widget.dub_hovered_handle[1] == 'end'
                                    )
                                    for sub_idx, (seg_t0, seg_t1, seg) in enumerate(segment_ranges):
                                        # Per-subclip width (with live drag override).
                                        # Use the shared pivot-aware edges so the
                                        # handle/ratio track the same rect the body
                                        # loop draws (left edge shifts on a pivot).
                                        sub_sx0, sub_sx1 = _stretch_preview_edges(
                                            sub_idx,
                                            seg_t0 * widget.width_proportion,
                                            seg_t1 * widget.width_proportion,
                                        )
                                        active_stretch_state = None
                                        if (widget.dub_subclip_drag
                                                and widget.dub_subclip_drag['dub'] is dub
                                                and widget.dub_subclip_drag['segment_index'] == sub_idx
                                                and widget.dub_subclip_drag.get('mode') == 'stretch'):
                                            active_stretch_state = widget.dub_subclip_drag
                                        elif n_subs == 1 and stretch_active_here:
                                            active_stretch_state = widget.dub_stretching
                                        sub_w_px = sub_sx1 - sub_sx0
                                        # Need at least ~30px to fit the bars+text legibly.
                                        if sub_w_px < 30:
                                            continue

                                        if active_stretch_state is not None:
                                            orig_w = active_stretch_state.get('original_width', sub_w_px) or sub_w_px
                                            stretch_ratio = (sub_w_px / orig_w) if orig_w > 0 else 1.0
                                        else:
                                            # Per-subclip `rate` falls back to the
                                            # dub-level `rate` for legacy projects.
                                            rate_value = seg.get('rate', dub.get('rate', 0)) or 0
                                            stretch_ratio = 100.0 / (100.0 + rate_value) if (100 + rate_value) > 0 else 1.0

                                        hovered_here = legacy_end_hovered and sub_idx == 0
                                        if (widget.dub_subclip_stretch_hovered
                                                and widget.dub_subclip_stretch_hovered['dub'] is dub
                                                and widget.dub_subclip_stretch_hovered['segment_index'] == sub_idx):
                                            hovered_here = True
                                        bar_color = QColor(255, 255, 255, 255) if hovered_here else QColor(255, 255, 255, 180)

                                        bar_h = 10.0
                                        bar_top = dub_inset.top() + 3
                                        bar_bottom = bar_top + bar_h
                                        right_x = sub_sx1 - 5
                                        mid_y = (bar_top + bar_bottom) / 2.0

                                        if abs(stretch_ratio - 1.0) < 0.02:
                                            right_x += 1
                                            left_x = right_x - 4
                                            left_offset = 0.0
                                            right_offset = 0.0
                                        elif stretch_ratio > 1.0:
                                            left_x = right_x - 4
                                            left_offset = -2.0
                                            right_offset = 2.0
                                        else:
                                            right_x += 1
                                            left_x = right_x - 7
                                            left_offset = 2.0
                                            right_offset = -2.0

                                        bar_pen = QPen(bar_color, 2)
                                        bar_pen.setCapStyle(Qt.RoundCap)
                                        bar_pen.setJoinStyle(Qt.RoundJoin)
                                        painter.setPen(bar_pen)
                                        painter.setBrush(Qt.NoBrush)
                                        bar_path = QPainterPath()
                                        bar_path.moveTo(right_x, bar_top)
                                        bar_path.lineTo(right_x + right_offset, mid_y)
                                        bar_path.lineTo(right_x, bar_bottom)
                                        bar_path.moveTo(left_x, bar_top)
                                        bar_path.lineTo(left_x + left_offset, mid_y)
                                        bar_path.lineTo(left_x, bar_bottom)
                                        painter.drawPath(bar_path)

                                        if abs(stretch_ratio - 1.0) > 0.02:
                                            text = f"{stretch_ratio:.3f}x"
                                            speed_font = QFont('Montserrat', 6)
                                            speed_font.setBold(True)
                                            painter.setFont(speed_font)
                                            fm = painter.fontMetrics()
                                            text_w = fm.horizontalAdvance(text)
                                            painter.setPen(QColor(255, 255, 255, 130))
                                            painter.drawText(QRectF(left_x - 4 - text_w, bar_top, text_w, bar_h), Qt.AlignLeft | Qt.AlignVCenter, text)

                                if duration > 0:
                                    painter.setClipRect(dub_inset, Qt.IntersectClip)
                                    painter.setPen(Qt.NoPen)
                                    painter.setBrush(dub_waveform_color)
                                    # One waveform path per subclip — and
                                    # each subclip reads from ITS OWN
                                    # file's peaks rather than the dub's
                                    # main `dub_path`. After a stretch,
                                    # `seg['path']` points at a rate-
                                    # rendered cache file that has its
                                    # own peaks; falling back to the raw
                                    # dub peaks would show the wrong
                                    # waveform (and crop weirdly because
                                    # the file durations differ).
                                    cache_h = round(dub_inset.height())
                                    for sub_idx, (seg_t0, seg_t1, seg) in enumerate(segment_ranges):
                                        # Same stretch-preview override as
                                        # the rect-paint loop above: the
                                        # waveform has to move/widen with the
                                        # rect while the user drags (incl. the
                                        # pivot left-shift), or the peaks
                                        # visibly lag behind the cursor.
                                        sx0, sx1 = _stretch_preview_edges(
                                            sub_idx,
                                            seg_t0 * widget.width_proportion,
                                            seg_t1 * widget.width_proportion,
                                        )
                                        sw_px = max(0.0, sx1 - sx0)
                                        if sw_px < 1:
                                            continue
                                        seg_path = seg.get('path') or dub_path
                                        seg_peaks = widget.dub_peaks.get(seg_path)
                                        if seg_peaks is None:
                                            # Peaks not computed yet for
                                            # this subclip's file. Kick
                                            # off the worker; the next
                                            # paint after `finished` will
                                            # have them and the waveform
                                            # appears. Skipping silently
                                            # is fine — the band rect
                                            # already drew above so the
                                            # subclip is visible.
                                            if seg_path:
                                                widget._request_dub_peaks(seg_path)
                                                widget._request_dub_onsets(seg_path)
                                            continue
                                        seg_mins, seg_maxs, seg_duration = seg_peaks
                                        seg_count = len(seg_mins)
                                        if seg_count <= 0 or seg_duration <= 0:
                                            continue
                                        src_start = float(seg.get('start', 0.0))
                                        src_end = float(seg.get('end', seg_duration))
                                        b0 = max(0, int(round(src_start / seg_duration * seg_count)))
                                        b1 = min(seg_count, int(round(src_end / seg_duration * seg_count)))
                                        n = b1 - b0
                                        if n <= 0:
                                            continue
                                        cache_w = round(sw_px)
                                        cache_key = (seg_path, b0, b1, cache_w, cache_h)
                                        wf = widget._dub_waveform_path_cache.get(cache_key)
                                        if wf is None:
                                            scale = cache_h * 0.45
                                            pixel_per_bucket = cache_w / n
                                            wf = QPainterPath()
                                            wf.moveTo(0.0, -float(seg_maxs[b0]) * scale)
                                            x = pixel_per_bucket
                                            for j in range(1, n):
                                                wf.lineTo(x, -float(seg_maxs[b0 + j]) * scale)
                                                x += pixel_per_bucket
                                            x -= pixel_per_bucket
                                            for j in range(n - 1, -1, -1):
                                                wf.lineTo(x, -float(seg_mins[b0 + j]) * scale)
                                                x -= pixel_per_bucket
                                            wf.closeSubpath()
                                            if len(widget._dub_waveform_path_cache) > widget._DUB_PATH_CACHE_MAX:
                                                for k in list(widget._dub_waveform_path_cache)[:128]:
                                                    del widget._dub_waveform_path_cache[k]
                                            widget._dub_waveform_path_cache[cache_key] = wf
                                        center = dub_inset.center().y()
                                        painter.translate(sx0, center)
                                        painter.drawPath(wf)
                                        painter.translate(-sx0, -center)

                                        # Onset markers spanning the
                                        # whole timeline height (so the
                                        # user can sight-align dub edges
                                        # to the underlying video) —
                                        # line only, colored to match
                                        # the dub band. The dub waveform
                                        # `setClipRect(dub_inset)` would
                                        # crop them to the band, so we
                                        # disable clipping briefly. Same
                                        # source-coord → timeline
                                        # mapping as the waveform path:
                                        # the segment plays [src_start,
                                        # src_end] of its file, spread
                                        # over sw_px on screen.
                                        if show_onset_markers:
                                            try:
                                                seg_onsets = widget.dub_onsets.get(seg_path)
                                                if seg_onsets is None:
                                                    if seg_path:
                                                        widget._request_dub_onsets(seg_path)
                                                elif len(seg_onsets) > 0 and src_end > src_start:
                                                    lo_o = int(np.searchsorted(seg_onsets, src_start, side='left'))
                                                    hi_o = int(np.searchsorted(seg_onsets, src_end, side='right'))
                                                    if hi_o > lo_o:
                                                        onset_pen_color = QColor(speaker_color_str or '#1a73a8')
                                                        onset_pen_color.setAlpha(128)
                                                        normal_pen = QPen(onset_pen_color, 1)
                                                        # Selected mark (pivot) — amber, thicker,
                                                        # with a triangle handle at the top so it
                                                        # reads as "grabbed".
                                                        sel = widget.selected_onset
                                                        sel_src = (float(sel['source_time'])
                                                                   if sel and sel.get('seg_path') == seg_path
                                                                   and sel.get('subtitle') is subtitle
                                                                   else None)
                                                        sel_color = QColor('#ffd24a')
                                                        sel_pen = QPen(sel_color, 2)
                                                        painter.save()
                                                        try:
                                                            painter.setClipping(False)
                                                            y_top = 0.0
                                                            y_bot = float(widget.height())
                                                            scale_x = sw_px / (src_end - src_start)
                                                            for j in range(lo_o, hi_o):
                                                                src_t = float(seg_onsets[j])
                                                                ox = sx0 + (src_t - src_start) * scale_x
                                                                if sel_src is not None and abs(src_t - sel_src) < 1e-4:
                                                                    painter.setPen(sel_pen)
                                                                    painter.drawLine(QLineF(ox, y_top, ox, y_bot))
                                                                    tri = QPainterPath()
                                                                    tri.moveTo(ox - 4, y_top)
                                                                    tri.lineTo(ox + 4, y_top)
                                                                    tri.lineTo(ox, y_top + 6)
                                                                    tri.closeSubpath()
                                                                    painter.fillPath(tri, sel_color)
                                                                else:
                                                                    painter.setPen(normal_pen)
                                                                    painter.drawLine(QLineF(ox, y_top, ox, y_bot))
                                                        finally:
                                                            painter.restore()
                                            except Exception:
                                                import traceback, sys
                                                traceback.print_exc(file=sys.stderr)
                                painter.restore()

                if clip_only:
                    if subtitle_locked:
                        painter.restore()
                    continue

                if widget.show_speaker_color and speaker_color_str and not kind_places_speaker:
                    # The box's top edge in the speaker's colour, inside the
                    # box's own shape whatever its corners.
                    box_shape = QPainterPath()
                    box_shape.addRoundedRect(box_rect, box_radius, box_radius, Qt.AbsoluteSize)
                    strip = QPainterPath()
                    strip.addRect(QRectF(box_rect.left(), box_rect.top(), box_rect.width(), speaker_strip_height))
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(QColor(speaker_color_str))
                    painter.drawPath(box_shape.intersected(strip))

                subtitle_is_selected = current_selected == subtitle
                if quality_check_enabled:
                    if not qc_approved:
                        painter.setPen(qc_failed_color)
                    elif subtitle_is_selected:
                        painter.setPen(qc_text_color_selected)
                    else:
                        painter.setPen(qc_text_color_unselected)
                else:
                    if subtitle_is_selected:
                        painter.setPen(text_color_selected)
                    else:
                        painter.setPen(text_color_unselected)

                if subtitle.get('dubbing') and clips_shown:
                    subtitle_rect.setHeight(subtitle_rect.height() * (1.0 - CLIP_BAND_RATIO))
                # A subtitle timed word by word shows its pieces where its
                # text would be, as wide as its box, above a dub's clips.
                pieces_box = QRectF(subtitle_rect)
                timed = bool(timed_pieces(subtitle))

                def text_or_pieces(rect, text):
                    if timed:
                        timeline_pieces.paint(widget, painter, subtitle,
                                              QRectF(pieces_box.left(), rect.top(), pieces_box.width(), rect.height()))
                    else:
                        painter.drawText(rect, text_flags, text)

                if _live_sub is not None and subtitle is _live_sub:
                    # Reuse the rect the loop already computed (speaker tracks,
                    # locking, etc.) rather than duplicating that geometry.
                    _live_target_rect = QRectF(subtitle_rect)
                subtitle_rect -= QMarginsF(padding_x, padding_y, padding_x, padding_y)
                # The text's own 5 px off the top and bottom, but in a band
                # too thin for them (a mark's).
                text_margin = 5 if subtitle_rect.height() > 24 else 0

                painter.setFont(subtitle_font)

                # A translation under its text, a line between them: only
                # what is translated has one (a subtitle; not a mark, a
                # title or a video layer, whose box the line would cross).
                if show_translations and kind == timeline_style.SUBTITLE:
                    original_subtitle_rect = subtitle_rect - QMarginsF(0, 0, 0, subtitle_rect.height()*.5)

                    if widget.is_smart_splicing and isinstance(widget.is_smart_splicing, dict) and 'position' in widget.is_smart_splicing and widget._is_spliced(subtitle, cascade) and (subtitle_rect.x() < widget.is_smart_splicing.get('position', original_subtitle_rect.x() + (original_subtitle_rect.width() / 2)) < (subtitle_rect.x() + subtitle_rect.width())):
                        pos = widget.is_smart_splicing.get('position', original_subtitle_rect.x() + (original_subtitle_rect.width() / 2))
                        if 'left' in widget.is_smart_splicing and 'right' in widget.is_smart_splicing:
                            left_side = widget.is_smart_splicing['left']
                            right_side = widget.is_smart_splicing['right']
                            painter.drawText(original_subtitle_rect - QMarginsF(0, 0, (left_side[0] * original_subtitle_rect.width()) + 5, 0), Qt.AlignRight | Qt.AlignTop | Qt.TextWordWrap, markup.plain(left_side[1]))
                            painter.drawText(original_subtitle_rect - QMarginsF((right_side[0] * original_subtitle_rect.width()) + 5, 0, 0, 0), Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap, markup.plain(right_side[1]))
                            painter.setPen(smart_splice_divider_color)
                            painter.drawLine(original_subtitle_rect.x() + ((1 - left_side[0]) * original_subtitle_rect.width()), subtitle_rect.top(), original_subtitle_rect.x() + ((1 - left_side[0]) * original_subtitle_rect.width()), subtitle_rect.bottom())
                        if widget.is_smart_splicing['mode'] == 'split':
                            painter.setPen(smart_splice_line_color)
                            painter.drawLine(pos, subtitle_rect.top() - 6, pos, subtitle_rect.bottom() + 6)
                    else:
                        text_or_pieces(original_subtitle_rect - QMarginsF(0, text_margin, 0, text_margin), markup.plain(text_of(subtitle)))

                    translated_subtitle_rect = subtitle_rect - QMarginsF(0, subtitle_rect.height()*.5, 0, 0)

                    if subtitle_is_selected:
                        painter.setPen(text_color_selected)
                    else:
                        painter.setPen(text_color_unselected)

                    painter.drawText(translated_subtitle_rect - QMarginsF(0, text_margin, 0, text_margin), text_flags, markup.plain(subtitle.get('translations', {}).get(translation_target_lang, '')))

                    painter.setPen(translation_separator_color)
                    painter.setBrush(Qt.NoBrush)
                    painter.drawLine(translated_subtitle_rect.left(), translated_subtitle_rect.top(), translated_subtitle_rect.right(), translated_subtitle_rect.top())
                else:
                    original_subtitle_rect = subtitle_rect - QMarginsF(0, text_margin, 0, text_margin)
                    if widget.is_smart_splicing and isinstance(widget.is_smart_splicing, dict) and 'position' in widget.is_smart_splicing and widget._is_spliced(subtitle, cascade) and (subtitle_rect.x() < widget.is_smart_splicing.get('position', original_subtitle_rect.x() + (original_subtitle_rect.width() / 2)) < (subtitle_rect.x() + subtitle_rect.width())):
                        pos = widget.is_smart_splicing.get('position', original_subtitle_rect.x() + (original_subtitle_rect.width() / 2))
                        if 'left' in widget.is_smart_splicing and 'right' in widget.is_smart_splicing:
                            left_side = widget.is_smart_splicing['left']
                            right_side = widget.is_smart_splicing['right']
                            painter.drawText(original_subtitle_rect - QMarginsF(0, 0, (left_side[0] * original_subtitle_rect.width()) + 5, 0), Qt.AlignRight | Qt.AlignTop | Qt.TextWordWrap, markup.plain(left_side[1]))
                            painter.drawText(original_subtitle_rect - QMarginsF((right_side[0] * original_subtitle_rect.width()) + 5, 0, 0, 0), Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap, markup.plain(right_side[1]))
                            painter.setPen(smart_splice_divider_color)
                            painter.drawLine(original_subtitle_rect.x() + ((1 - left_side[0]) * original_subtitle_rect.width()), subtitle_rect.top(), original_subtitle_rect.x() + ((1 - left_side[0]) * original_subtitle_rect.width()), subtitle_rect.bottom())
                        if widget.is_smart_splicing['mode'] == 'split':
                            painter.setPen(smart_splice_line_color)
                            painter.drawLine(pos, subtitle_rect.top() - 6, pos, subtitle_rect.bottom() + 6)
                    else:
                        text_or_pieces(original_subtitle_rect, markup.plain(text_of(subtitle)) or ('…' if rec_pending else ''))

                # The start and end edges, as the kind's box look draws them:
                # the one under the mouse, or every box's both.
                if not subtitle_locked and not held_still and box_rect.width() > 40:
                    edge_hovered = widget.subtitle_edge_hovered
                    hovered_side = None
                    if subtitle == widget.subtitle_under_the_cursor and widget.show_limiters \
                            and edge_hovered and edge_hovered[0] == id(subtitle):
                        hovered_side = edge_hovered[1]
                    edge_box = look.box(kind)
                    for side in ('start', 'end'):
                        if timeline_edges.shown(edge_box, side == hovered_side):
                            timeline_edges.paint(painter, edge_box, box_rect, side, box_radius)

                lock_shape, lock_width = timeline_shapes.natural_shape(widget, box_look['lock_svg'], text_color_selected) \
                    if subtitle_locked or held_still else (None, 0.0)
                if subtitle_locked:
                    painter.restore()
                if lock_shape is not None:
                    timeline_shapes.draw(painter, lock_shape, full_subtitle_rect.right() - lock_width - 4.0, full_subtitle_rect.top() + 4.0)
                elif subtitle_locked or held_still:
                    badge_size = 10.0
                    badge_margin = 4.0
                    badge_rect = QRectF(
                        full_subtitle_rect.right() - badge_size - badge_margin,
                        full_subtitle_rect.top() + badge_margin,
                        badge_size,
                        badge_size,
                    )
                    painter.save()
                    painter.setPen(QPen(QColor(255, 255, 255, 230), 1.2))
                    painter.setBrush(Qt.NoBrush)
                    shackle = QRectF(
                        badge_rect.center().x() - 2.2, badge_rect.top() + 1.6,
                        4.4, 4.0,
                    )
                    painter.drawArc(shackle, 0, 180 * 16)
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(QColor(255, 255, 255, 230))
                    body = QRectF(
                        badge_rect.center().x() - 3.0, badge_rect.top() + 4.2,
                        6.0, 4.6,
                    )
                    painter.drawRoundedRect(body, 1.0, 1.0, Qt.AbsoluteSize)
                    painter.restore()

            if cascade:
                painter.setClipping(False)
            painter.setOpacity(1)

        if _live is not None:
            # Outside the `if segments:` block on purpose — a brand-new
            # project has no subtitles but a take must still be visible.
            # Guarded so a preview bug degrades one overlay instead of taking
            # down the whole frame.
            try:
                _paint_live_take(widget, painter, _live, _live_target_rect)
            except Exception:
                import traceback
                import sys as _sys
                traceback.print_exc(file=_sys.stderr)

        # On the line of the subtitles it pulls: with speaker tracks,
        # their speaker's track only.
        tug_y, tug_height = widget.subtitle_y, widget.subtitle_height
        lane = widget.subtitle_lane()
        tugged = session.SUBTITLE.selected if widget.tug_of_war_pressed else widget.subtitle_under_the_cursor
        if lane is not None and tugged:
            tug_height = widget.subtitle_height / len(session.SPEAKERS)
            tug_y += tug_height * lane(tugged)
        push_shape, push_width = timeline_shapes.natural_shape(widget, look['push_handle_svg'], look.color('selected_subtitle_arrow_color'),
                                                tug_height) if widget.show_tug_of_war else (None, 0.0)
        if push_shape is not None:
            timeline_shapes.draw(painter, push_shape, widget.show_tug_of_war * widget.width_proportion - push_width / 2.0,
                        tug_y)
        elif bool(widget.show_tug_of_war):
            tug_of_war_pen = QPen(look.color('selected_subtitle_arrow_color'), 4, Qt.SolidLine, Qt.RoundCap)
            painter.setPen(tug_of_war_pen)
            xpos = int(widget.show_tug_of_war * widget.width_proportion) - 4
            tug_dashes = max(2, min(6, int((tug_height - 8) / 8)))
            y_tug_pos = 0
            for _tug_i in range(tug_dashes):
                painter.drawLine(xpos, int(tug_y + 8 + y_tug_pos), int(xpos + 8), int(tug_y + 8 + y_tug_pos))
                # painter.drawLine(xpos, widget.subtitle_y + 8 + y_tug_pos, xpos + 8, widget.subtitle_y + widget.subtitle_height - 8)
                y_tug_pos += (tug_height - 8) / tug_dashes

        widget._paint_rendering(painter, look, iter_left, iter_right)

        # Collaborators in a shared project: their selection, the text they type in and their playhead.
        widget._paint_collaborators(painter)

        if (session.SUBTITLE.position or 0) is not None:
            # Sub-pixel cursor position. Truncating to int (the old code
            # did `int(position * width_proportion)`) snaps the cursor
            # to the nearest pixel column every frame, which at 60 Hz
            # makes it visibly "step" instead of glide. QLineF with
            # antialiasing renders the line at sub-pixel x by
            # distributing coverage across adjacent columns — so a
            # cursor at x=200.3 vs x=200.7 looks subtly different and
            # the eye reads the motion as continuous.
            cursor_pos_f = float(session.SUBTITLE.position or 0) * widget.width_proportion
            widget._paint_playhead(painter, look, cursor_pos_f)

            if (session.REPEAT_DURATION_BUFFER and (session.SUBTITLE.position or 0) > session.REPEAT_DURATION_BUFFER[0][0]) or (not session.CONFIG['playback_speed'] == 1.0):
                text = ''
                if session.CONFIG['repeat_activated']:
                    text += f'⤺{len(session.REPEAT_DURATION_BUFFER)}'

                if not session.CONFIG['playback_speed'] == 1.0:
                    text += (' ' if text else '') + f"x{session.CONFIG['playback_speed']}"

                widget._paint_playhead_badge(painter, look, int(cursor_pos_f), text)

        # Off-screen cursor indicators (only when auto-scroll is disabled).
        if session.CONFIG.get('timeline', {}).get('scrolling', 'page') == 'none' and (session.SUBTITLE.position or 0) is not None:
            cursor_pos = (session.SUBTITLE.position or 0) * widget.width_proportion
            arrow_color = look.color('offscreen_arrow_color')
            arrow_size = 6.0
            arrow_margin = 4.0
            arrow_y = look['cursor_badge_top'] + 4.0
            painter.setPen(Qt.NoPen)
            painter.setBrush(arrow_color)
            arrow_shape, arrow_width = timeline_shapes.natural_shape(widget, look['offscreen_arrow_svg'], arrow_color)
            if arrow_shape is not None and cursor_pos < scroll_position:
                # Drawn pointing right: mirrored for the left.
                painter.save()
                painter.translate(scroll_position + arrow_margin + arrow_width, arrow_y)
                painter.scale(-1, 1)
                timeline_shapes.draw(painter, arrow_shape, 0.0, 0.0)
                painter.restore()
            elif arrow_shape is not None and cursor_pos > scroll_position + scroll_width:
                timeline_shapes.draw(painter, arrow_shape, scroll_position + scroll_width - arrow_margin - arrow_width, arrow_y)
            elif cursor_pos < scroll_position:
                ax = scroll_position + arrow_margin
                arrow = QPainterPath()
                arrow.moveTo(ax, arrow_y + arrow_size / 2)
                arrow.lineTo(ax + arrow_size, arrow_y)
                arrow.lineTo(ax + arrow_size, arrow_y + arrow_size)
                arrow.closeSubpath()
                painter.drawPath(arrow)
            elif cursor_pos > scroll_position + scroll_width:
                ax = scroll_position + scroll_width - arrow_margin - arrow_size
                arrow = QPainterPath()
                arrow.moveTo(ax + arrow_size, arrow_y + arrow_size / 2)
                arrow.lineTo(ax, arrow_y)
                arrow.lineTo(ax, arrow_y + arrow_size)
                arrow.closeSubpath()
                painter.drawPath(arrow)

        # Empty-state phantom subtitle: draw at the cursor position when the
        # project has no subtitles and the mouse is hovering near the waveform's
        # vertical center band (set by mouseMoveEvent).
        if widget.empty_state_hover_x is not None and not session.SUBTITLE.segments:
            duration_default = float(session.CONFIG.get('default_new_subtitle_duration', 3.0) or 3.0)
            phantom_w = max(1.0, duration_default * widget.width_proportion)
            phantom_x = widget.empty_state_hover_x
            phantom_y = widget.subtitle_y
            phantom_h = widget.subtitle_height
            phantom_rect = QRectF(phantom_x, phantom_y, phantom_w, phantom_h)
            phantom_box = look.box()
            phantom_border = phantom_box.color('border_color')
            phantom_border.setAlphaF(0.35)
            painter.setPen(QPen(phantom_border, 1))
            painter.setBrush(Qt.NoBrush)
            phantom_radius = phantom_box['corner_radius']
            painter.drawRoundedRect(phantom_rect, phantom_radius, phantom_radius, Qt.AbsoluteSize)
            phantom_text_color = phantom_box.color('text_color')
            phantom_text_color.setAlphaF(0.85)
            painter.setPen(phantom_text_color)
            painter.setFont(phantom_box.font)
            painter.drawText(phantom_rect - QMarginsF(8, 4, 8, 4), Qt.AlignCenter | Qt.TextWordWrap, _('timeline.empty_state_label'))

    def _start_pan(widget, event):
        """The middle button pressed: the view follows the pointer until it is
        released, as in design apps. True when the event is the pan's."""
        if widget.pan_x is not None:
            event.accept()      # another button, pressed during a pan
            return True
        if event.button() != Qt.MiddleButton or event.buttons() & ~Qt.MiddleButton:
            return False
        # Screen coordinates: the widget itself moves under the pointer as the view scrolls.
        widget.pan_x = round(event.globalPosition().x())
        widget._cursor_before_pan = widget.cursor()
        widget.setCursor(Qt.ClosedHandCursor)
        event.accept()
        return True

    def _end_pan(widget):
        widget.pan_x = None
        widget.setCursor(widget._cursor_before_pan)

    def mousePressEvent(widget, event):
        if widget._start_pan(event):
            return
        # Right- (and middle-) clicks must NOT initiate any drag — they're
        # for the context menu. The release event for right-click is
        # swallowed by the menu, so any drag flag set here would stay
        # active and the user would see the clip following the cursor
        # after they dismiss the menu.
        if event.button() != Qt.LeftButton:
            event.ignore()
            return

        # The selected subtitle's pieces, when it is timed word by word.
        if timeline_pieces.press(widget, event):
            return

        # Per-subclip stretch handle (the bars+ratio icon near each
        # subclip's top-right corner) — must win over the subclip
        # body / edge hit-test below since the handle sits inside the
        # subclip rect and partially overlaps the right edge zone.
        #
        # Routing splits by whether the dub has been split into
        # multiple subclips:
        #
        #   * Single un-split clip → set up `dub_stretching` so
        #     mouseRelease invokes `provider.stretch(subtitle, ratio)`.
        #     For Edge TTS this re-synthesises the line at the new
        #     rate (preserving pitch); for Piper/Coqui the provider
        #     internally falls back to ffmpeg atempo on the cached
        #     raw WAV. Going through the provider keeps engine-
        #     specific behaviour intact.
        #
        #   * Already-split (>1 subclips) → ffmpeg-only path via
        #     `dub_subclip_drag` mode='stretch'. Once the user has
        #     edited a take, the subclips no longer correspond to the
        #     "line as a whole" the provider was given, so engine
        #     re-synthesis would either silently overwrite the other
        #     subclips or produce out-of-sync audio. ffmpeg atempo on
        #     each subclip's own (possibly already-rate-rendered)
        #     source is the safe option.
        stretch_hit = widget._dub_subclip_stretch_handle_at_position(event.pos())
        if stretch_hit is not None:
            from subtitld.modules import history, dub_clip
            dub = stretch_hit['dub']
            seg_idx = stretch_hit['segment_index']
            n_subs = len(list(dub_clip.iter_segment_ranges(dub)))
            # If a plosive mark on this subclip is selected, the stretch
            # pivots around it (whole clip scales about the mark) instead
            # of anchoring at the left edge. `pivot_x` is its screen x —
            # the drag preview and release math both read it.
            pivot_timeline = widget._selected_onset_pivot(dub, seg_idx)
            pivot_x = (pivot_timeline * widget.width_proportion
                       if pivot_timeline is not None else None)
            history.history_append()
            if n_subs > 1:
                # ffmpeg-only path (post-split subclips).
                widget.dub_subclip_drag = {
                    'subtitle': stretch_hit['subtitle'],
                    'dub': dub,
                    'segment_index': seg_idx,
                    'mode': 'stretch',
                    'original_width': stretch_hit['current_width'],
                    'current_width': stretch_hit['current_width'],
                    'start_x': event.pos().x(),
                    'pivot_timeline': pivot_timeline,
                    'pivot_x': pivot_x,
                }
            else:
                # Legacy single-clip path → provider.stretch on release,
                # UNLESS a pivot is set — pivot stretches always go through
                # the ffmpeg subclip path (which can move the left edge to
                # keep the pivot fixed; provider re-synthesis can't).
                widget.dub_stretching = {
                    'subtitle': stretch_hit['subtitle'],
                    'dub': dub,
                    'segment_index': seg_idx,
                    'start_x': event.pos().x(),
                    'original_width': stretch_hit['current_width'],
                    'current_width': stretch_hit['current_width'],
                    'pivot_timeline': pivot_timeline,
                    'pivot_x': pivot_x,
                }
                widget.dub_stretch_active = True
            widget.is_cursor_pressing = True
            event.accept()
            return

        # Plosive-mark selection — a discrete click on a dub-clip onset
        # mark selects it (one at a time). Runs after the stretch-handle
        # check (so the handle still wins) but BEFORE the subclip body /
        # move handlers, so clicking a mark selects it rather than
        # starting a clip drag. Only active while the overlay is visible.
        if bool(session.CONFIG.get('timeline', {}).get('show_onset_markers', False)):
            onset_hit = widget._dub_onset_at_position(event.pos())
            if onset_hit is not None:
                widget.selected_onset = {
                    'subtitle': onset_hit['subtitle'],
                    'seg_path': onset_hit['seg_path'],
                    'source_time': onset_hit['source_time'],
                }
                widget.is_cursor_pressing = False
                widget.update()
                event.accept()
                return
            elif widget.selected_onset is not None:
                # Clicked away from any mark → deselect, then fall through
                # so the click still does its normal thing (move clip,
                # select subtitle, seek…). Grabbing the stretch handle
                # keeps the selection — that branch already returned above.
                widget.selected_onset = None
                widget.update()

        # Subclip edge / body interactions — run BEFORE the dub-stretch
        # and full-dub drag handlers so a click inside a subclip's
        # rounded rect wins over the full-clip handlers. The subclip
        # rects live inside the subtitle area, so otherwise the click
        # would be consumed by `_dub_hit_at_position`.
        subclip_hit = widget._dub_subclip_at_position(event.pos())
        if subclip_hit is not None:
            from subtitld.modules import history, dub_clip
            dub = subclip_hit['dub']
            sub_segments = list(dub_clip.iter_segment_ranges(dub))
            n_subs = len(sub_segments)
            side = subclip_hit['side']
            # Trim edges — both single-subclip and multi-subclip dubs
            # trim by edge drag. Stretching is a distinct gesture on the
            # bars handle (checked above) so the two don't conflict.
            if side == 'left':
                history.history_append()
                # Make sure the dub has a `segments` field so trim works
                # on freshly-loaded legacy dubs too. normalize_segments
                # opens the file once for duration probing (main thread,
                # OK) then leaves it cached on disk.
                dub_clip.normalize_segments(dub)
                widget.dub_subclip_drag = {
                    'subtitle': subclip_hit['subtitle'],
                    'dub': dub,
                    'segment_index': subclip_hit['segment_index'],
                    'mode': 'trim_left',
                }
                widget.is_cursor_pressing = True
                event.accept()
                return
            if side == 'right':
                history.history_append()
                dub_clip.normalize_segments(dub)
                source_max = widget._source_duration_for_path(
                    subclip_hit['segment'].get('path')
                )
                widget.dub_subclip_drag = {
                    'subtitle': subclip_hit['subtitle'],
                    'dub': dub,
                    'segment_index': subclip_hit['segment_index'],
                    'mode': 'trim_right',
                    'source_max': source_max,
                }
                widget.is_cursor_pressing = True
                event.accept()
                return
            # Body click on a multi-subclip dub → move that subclip
            # independently. Single-subclip dubs fall through to the
            # legacy `_dub_hit_at_position` path so dragging the body
            # still moves `dub['start']` (and any locked subtitle moves
            # with it — old behavior preserved).
            if side is None and n_subs > 1:
                history.history_append()
                base = float(dub.get('start', 0.0))
                seg_offset = float(subclip_hit['segment'].get('offset', 0.0))
                subclip_left_x = (base + seg_offset) * widget.width_proportion
                widget.dub_subclip_drag = {
                    'subtitle': subclip_hit['subtitle'],
                    'dub': dub,
                    'segment_index': subclip_hit['segment_index'],
                    'mode': 'move',
                    'click_offset_x': event.pos().x() - subclip_left_x,
                }
                widget.is_cursor_pressing = True
                event.accept()
                return

        if widget.empty_state_hover_x is not None and not session.SUBTITLE.segments:
            position = event.pos().x() / widget.width_proportion
            duration = float(session.CONFIG.get('default_new_subtitle_duration', 3.0) or 3.0)
            subtitles.add_subtitle(position=position, duration=duration)
            playercontrols.show_kind(widget.window(), cue_kinds.SUBTITLE)
            if session.SUBTITLE.segments:
                session.SUBTITLE.selected = session.SUBTITLE.segments[0]
            widget.empty_state_hover_x = None
            window = widget.window()
            left_panel.update(window)
            textedit = getattr(window, 'left_panel_subtitleslist_textedit', None)
            if textedit is not None:
                textedit.setFocus(Qt.MouseFocusReason)
            widget.update()
            session.set_unsaved()
            event.accept()
            return

        lock_hit = widget._dub_lock_at_position(event.pos())
        if lock_hit is not None:
            _, dub = lock_hit
            dub['locked'] = not dub.get('locked', False)
            session.set_unsaved()
            widget.update()
            event.accept()
            return

        dub_end_hit = widget._dub_end_handle_at_position(event.pos())
        if dub_end_hit is not None:
            parent_subtitle, dub = dub_end_hit
            if parent_subtitle.get('locked'):
                event.accept()
                return
            dub_path = dub.get('path')
            peaks = widget.dub_peaks.get(dub_path) if dub_path else None
            if peaks is not None:
                _, _, duration = peaks
            else:
                # Peaks worker may not have finished computing for a
                # freshly-regenerated dub; probe the file directly so the
                # stretch can start on the first press instead of being
                # silently consumed.
                duration = 0.0
                if dub_path:
                    try:
                        import soundfile as sf
                        with sf.SoundFile(dub_path, 'r') as f:
                            if f.samplerate > 0:
                                duration = f.frames / f.samplerate
                    except Exception:
                        pass
                if duration <= 0:
                    event.accept()
                    return
            original_width = duration * widget.width_proportion
            widget.dub_stretching = {
                'subtitle': parent_subtitle,
                'dub': dub,
                'start_x': event.pos().x(),
                'original_width': original_width,
                'current_width': original_width,
            }
            widget.dub_stretch_active = True
            widget.is_cursor_pressing = True
            event.accept()
            return

        dub_hit = widget._dub_hit_at_position(event.pos())
        if dub_hit is not None:
            parent_subtitle, dub = dub_hit
            if parent_subtitle.get('locked'):
                event.accept()
                return
            widget.dub_start_is_clicked = True
            widget.dragging_dub = dub
            widget.dragging_dub_offset = event.pos().x() - (dub.get('start', 0.0) * widget.width_proportion)
            widget.is_cursor_pressing = True
            event.accept()
            return

        scroll_position = widget.parent().parent().horizontalScrollBar().value()
        scroll_width = widget.parent().parent().width()

        cursor_is_out_of_view = bool((session.SUBTITLE.position or 0) * widget.width_proportion < widget.parent().parent().horizontalScrollBar().value() or (session.SUBTITLE.position or 0) * widget.width_proportion > widget.parent().parent().width() + widget.parent().parent().horizontalScrollBar().value())
        
        widget.subtitle_under_the_cursor = widget._subtitle_at(event.pos())

        widget.is_cursor_pressing = True
        widget.subtitle_drag_recorded = False
        widget._snap_points = None
        session.SUBTITLE.selected = None
        widget._drag_overlapped = frozenset()
        under_row = widget.cue_row(widget.subtitle_under_the_cursor) if widget.subtitle_under_the_cursor else None

        for subtitle in session.SUBTITLE.segments:
            if (subtitle['start'] / session.VIDEO.get('duration', 0.01)) > ((scroll_position + scroll_width) / widget.width()):
                break
            elif (subtitle['end']) / session.VIDEO.get('duration', 0.01) < (scroll_position / widget.width()):
                continue
            elif widget.subtitle_under_the_cursor:
                y, h = under_row
                widget.show_limiters = bool(y < event.pos().y() < (y + h)) and widget._dub_hit_at_position(event.pos()) is None

                if widget.show_limiters and subtitle is widget.subtitle_under_the_cursor:

                # if event.pos().y() > widget.subtitle_y and event.pos().y() < (widget.subtitle_height + widget.subtitle_y) and (((event.pos().x()) / widget.width_proportion) > subtitle['start'] and ((event.pos().x()) / widget.width_proportion) < (subtitle['end'])):
                    edge = widget.edge_under(subtitle, event.pos(), prefer='end')
                    if edge is None:
                        # Outside its frame's click regions: the timeline under it.
                        break
                    session.SUBTITLE.selected = subtitle
                    if cue_kinds.kind_of(subtitle) == cue_kinds.SUBTITLE:
                        widget._drag_overlapped = timeline_cascade.overlapping(
                            subtitle, subtitles.lane_segments(subtitle, widget.subtitle_lane()))
                    if subtitle.get('locked') or timeline_pieces.held(widget, subtitle):
                        # Locked subtitles (or the selected one's pieces moved
                        # with Shift) can be selected but not dragged / resized.
                        break
                    if edge == 'end':
                        widget.subtitle_end_is_clicked = True
                        widget.offset = ((session.SUBTITLE.selected['end']) * widget.width_proportion) - event.pos().x()
                        widget.tug_of_war_pressed = widget.show_tug_of_war
                    else:
                        widget.offset = event.pos().x() - session.SUBTITLE.selected['start'] * widget.width_proportion
                        if edge == 'start':
                            widget.subtitle_start_is_clicked = True
                            widget.tug_of_war_pressed = widget.show_tug_of_war
                        else:
                            widget.subtitle_is_clicked = True
                    break

        if (widget.subtitle_is_clicked or widget.subtitle_start_is_clicked or widget.subtitle_end_is_clicked):
            widget.subtitle_clicked.emit()
        else:
            session.SUBTITLE.position = (event.pos().x() / widget.width()) * session.VIDEO.get('duration', 60)
            if session.CONFIG['repeat_activated']:
                session.REPEAT_DURATION_BUFFER = []
            widget.seek.emit(session.SUBTITLE.position or 0)
            left_panel.update(widget.window())

        widget.update()

    def leaveEvent(widget, event):
        changed = False
        if widget.dub_subclip_hovered or widget.dub_subclip_edge_hovered or widget.dub_subclip_stretch_hovered:
            widget.dub_subclip_hovered = widget.dub_subclip_edge_hovered = widget.dub_subclip_stretch_hovered = None
            changed = True
        if widget.dub_hovered_handle is not None:
            widget.dub_hovered_handle = None
            changed = True
        if widget.subtitle_edge_hovered is not None:
            widget.subtitle_edge_hovered = None
            changed = True
        if widget.dub_lock_hovered is not None:
            widget.dub_lock_hovered = None
            changed = True
        if widget.empty_state_hover_x is not None:
            widget.empty_state_hover_x = None
            changed = True
        if changed:
            widget.update()
        timeline_pieces.leave(widget)
        event.accept()

    def mouseReleaseEvent(widget, event):
        if widget.pan_x is not None:
            if event.button() == Qt.MiddleButton:
                widget._end_pan()
            event.accept()
            return
        if timeline_pieces.release(widget, event):
            return
        if widget.dub_subclip_drag is not None:
            drag = widget.dub_subclip_drag
            widget.dub_subclip_drag = None
            widget.is_cursor_pressing = False
            mode = drag.get('mode', 'move')
            # Stretch ends with an ffmpeg atempo re-render — apply only
            # if the user actually moved the cursor; tiny accidental
            # jiggles shouldn't churn ffmpeg.
            if mode == 'stretch':
                original_w = float(drag.get('original_width', 0.0))
                current_w = float(drag.get('current_width', original_w))
                if original_w > 0 and current_w > 0 and abs(current_w - original_w) > 2.0:
                    ratio, pivot = widget._stretch_ratio_and_pivot(
                        drag['dub'], drag['segment_index'],
                        original_w, current_w, drag.get('pivot_timeline'),
                    )
                    if ratio and ratio > 0:
                        widget._apply_subclip_stretch(
                            drag['dub'], drag['segment_index'], ratio,
                            pivot_timeline=pivot,
                        )
                # The clip's file re-rendered (new path + shifted onset
                # times), so a mark selection no longer maps to it — drop it.
                widget.selected_onset = None
            session.set_unsaved()
            widget._refresh_dub_after_edit()
            event.accept()
            return

        if widget.dub_stretch_active and widget.dub_stretching is not None:
            state = widget.dub_stretching
            widget.dub_stretch_active = False
            widget.is_cursor_pressing = False
            subtitle = state['subtitle']
            original_w = state['original_width']
            current_w = state['current_width']
            pivot_timeline = state.get('pivot_timeline')
            regenerated = False
            if (pivot_timeline is not None
                    and original_w > 0 and current_w > 0
                    and abs(current_w - original_w) > 2.0):
                # Pivot stretch — always via the ffmpeg subclip path, even
                # for a single un-split clip: only it can move the left
                # edge to keep the mark fixed (provider re-synthesis just
                # re-renders at a new rate, it can't reposition the clip).
                seg_idx = state.get('segment_index', 0)
                ratio, pivot = widget._stretch_ratio_and_pivot(
                    state['dub'], seg_idx, original_w, current_w, pivot_timeline,
                )
                if ratio and ratio > 0:
                    widget._apply_subclip_stretch(
                        state['dub'], seg_idx, ratio, pivot_timeline=pivot,
                    )
                    session.set_unsaved()
                    widget._refresh_dub_after_edit()
                    regenerated = True
                widget.selected_onset = None
                widget.dub_stretching = None
                widget.update()
                event.accept()
                return
            if original_w > 0 and current_w > 0 and abs(current_w - original_w) > 2.0:
                ratio = original_w / current_w
                # Route to the provider that produced the existing dub —
                # otherwise a Piper-generated dub would get re-rendered through
                # Edge TTS (cloud round-trip, wrong voice). Built-in EdgeTTS
                # does cloud re-synthesis; add-on TTS does host-side ffmpeg
                # stretch on the cached raw WAV — no engine re-run.
                dubs = subtitle.get('dubbing') or []
                engine_id = (dubs[0].get('engine') if dubs else None) or 'edge-tts'
                regenerated = False
                try:
                    from subtitld.modules.addons import get_manager
                    provider = get_manager().get(engine_id)
                except Exception:
                    provider = None
                if provider is not None and hasattr(provider, 'stretch'):
                    regenerated = provider.stretch(subtitle, ratio)
                else:
                    # Fallback for tests / pre-manager bootstrap.
                    from subtitld.interface.left_panel_dubbing import EdgeTTSEngine
                    regenerated = EdgeTTSEngine.stretch(subtitle, ratio)
            if not regenerated:
                widget.dub_stretching = None
            widget.update()
            event.accept()
            return

        if widget.dub_start_is_clicked:
            widget.dub_start_is_clicked = False
            widget.dragging_dub = None
            widget.is_cursor_pressing = False
            session.set_unsaved()
            widget.update()
            event.accept()
            return

        if (widget.subtitle_is_clicked or widget.subtitle_start_is_clicked or widget.subtitle_end_is_clicked):
            session.set_unsaved()
            # A guide moved, or a cue that follows one: the followers made again from where both are now.
            from subtitld.modules import guides
            moved = session.SUBTITLE.selected
            if isinstance(moved, dict) and (guides.is_guide(moved) or guides.guide_id(moved)):
                guides.refresh_moved([moved], session.SUBTITLE.segments, motion_tracking._safe())
        if widget._kept_layers:
            # Let go: a layer left empty has no lane any more.
            widget._kept_layers = frozenset()
            widget._apply_geometry()
        widget.subtitle_is_clicked = False
        widget.subtitle_start_is_clicked = False
        widget.subtitle_end_is_clicked = False
        widget.is_cursor_pressing = False
        widget.tug_of_war_pressed = False
        subtitle_under_position = subtitles.subtitle_under_current_position(position=event.pos().x() / widget.width_proportion)
        if widget.is_smart_splicing and subtitle_under_position:
            # Of subtitles that overlap, the one that was being split.
            under = widget.is_smart_splicing.get('subtitle') or widget._subtitle_at(event.pos())
            if under and cue_kinds.kind_of(under) == cue_kinds.SUBTITLE:
                subtitle_under_position = under
        if widget.is_smart_splicing and widget.is_smart_splicing['mode'] == 'words':
            widget.is_smart_splicing['subtitle'] = subtitle_under_position
            widget.is_smart_splicing['boundaries'] = [
                subtitle_under_position['start'] * widget.width_proportion,
                subtitle_under_position['end'] * widget.width_proportion
            ]
            widget.is_smart_splicing['mode'] = 'split'
        elif widget.is_smart_splicing and widget.is_smart_splicing['mode'] == 'split':
            last_text = widget.is_smart_splicing['left'][1].strip()
            next_text = widget.is_smart_splicing['right'][1].strip()
            pos = widget.is_smart_splicing['position'] / widget.width_proportion
            session.SUBTITLE.selected = subtitles.slice_subtitle(selected_subtitle=subtitle_under_position, position=pos, next_text=next_text, last_text=last_text)
            left_panel.update(widget.window())
            widget.setFocus(Qt.TabFocusReason)
            session.set_unsaved()
            widget.is_smart_splicing = False
            playercontrols.slice_selected_subtitle_button_update(widget.window())        
        widget.update()
        # Let go where there is no cue, a mark or a title in its band, or a
        # subtitle in its lane (modules.cue_kinds): nothing selected.
        if not subtitle_under_position and not widget._subtitle_at(event.pos()):
            session.SUBTITLE.selected = None
            left_panel.update(widget.window())
        event.accept()

    def mouseMoveEvent(widget, event):
        if widget.pan_x is not None:
            if event.buttons() & Qt.MiddleButton:
                x = round(event.globalPosition().x())
                bar = widget.window().timeline_scroll.horizontalScrollBar()
                bar.setValue(bar.value() - (x - widget.pan_x))
                widget.pan_x = x
                event.accept()
                return
            widget._end_pan()       # its release went elsewhere
        # The selected subtitle's pieces: an edge dragged, or the pointer over them.
        if timeline_pieces.move(widget, event):
            return
        # Live subclip drag — convert mouse x to a timeline offset and
        # dispatch to the right dub_clip helper based on drag mode. The
        # helpers reject negative-duration / out-of-bounds states so we
        # don't need to clamp here beyond the bare "no negative offset"
        # guard.
        drag = widget.dub_subclip_drag
        if drag is not None:
            from subtitld.modules import dub_clip
            dub = drag['dub']
            idx = drag['segment_index']
            mode = drag.get('mode', 'move')
            base = float(dub.get('start', 0.0))
            time_at_x = max(0.0, event.pos().x() / widget.width_proportion)
            if mode == 'move':
                new_left_x = event.pos().x() - drag.get('click_offset_x', 0.0)
                new_offset = (new_left_x / widget.width_proportion) - base
                dub_clip.move_subclip(dub, idx, new_offset)
            elif mode == 'trim_left':
                new_offset = time_at_x - base
                dub_clip.trim_subclip_left(dub, idx, new_offset, source_min=0.0)
            elif mode == 'trim_right':
                new_end_offset = time_at_x - base
                dub_clip.trim_subclip_right(
                    dub, idx, new_end_offset, source_max=drag.get('source_max'),
                )
            elif mode == 'stretch':
                # Stretch: just update the preview width — the real
                # work (ffmpeg re-render, schema update) happens on
                # mouseRelease so we don't churn ffmpeg on every move
                # event. Clamp to a minimum so the user can't drag the
                # rect to zero / invert it during the live preview.
                delta = event.pos().x() - drag.get('start_x', event.pos().x())
                new_w = max(10.0, drag.get('original_width', 0.0) + delta)
                drag['current_width'] = new_w
            widget.update()
            event.accept()
            return

        # Hover-work throttle. A bare hover (no button pressed, no drag in
        # progress) still runs the full O(n_subtitles) hover pipeline
        # below — subtitle-under-cursor scan, adjacent lookup, and several
        # per-subclip / per-handle hit-tests — on EVERY raw mouse-move.
        # X11 delivers move events faster than the display refresh, so on
        # a large project this pins the GUI thread's GIL and the background
        # mixer thread can't refill the audio ring within its ~200 ms of
        # pre-fill → the user hears playback cut out just from moving the
        # mouse over the timeline. Cap the hover pipeline to ~60 Hz while
        # playing (imperceptible for cursor/hover feedback) so the mixer
        # always gets GIL time. Paused → no throttle (full responsiveness,
        # and there's no audio to protect).
        if (not widget.is_cursor_pressing
                and not widget.dub_stretch_active
                and not widget.dub_start_is_clicked):
            try:
                _hover_playing = not widget.window().preview_panel_player.is_paused()
            except Exception:
                _hover_playing = False
            if _hover_playing:
                _hover_now_t = time.perf_counter()
                if _hover_now_t - widget._hover_throttle_last_t < 0.016:  # ~60 Hz
                    event.accept()
                    return
                widget._hover_throttle_last_t = _hover_now_t

        # Hover detection for subclips — set hovered state + cursor when
        # over a subclip body, edge, or stretch handle. Only when no
        # other drag is in progress so the cursor doesn't flicker.
        if not widget.dub_stretch_active and not widget.dub_start_is_clicked:
            # Stretch handle takes priority — it sits inside the subclip
            # rect and partially overlaps the right-edge zone, so without
            # this the edge would always win and the bars icon would
            # never get a chance.
            stretch_hover_hit = widget._dub_subclip_stretch_handle_at_position(event.pos())
            new_stretch = None
            new_body = None
            new_edge = None
            if stretch_hover_hit is not None:
                new_stretch = {
                    'dub': stretch_hover_hit['dub'],
                    'segment_index': stretch_hover_hit['segment_index'],
                }
            if new_stretch is None:
                sub_hit = widget._dub_subclip_at_position(event.pos())
                if sub_hit is not None:
                    # The same for a clip split into pieces and for one
                    # that never was, though they are dragged differently.
                    if sub_hit['side'] in ('left', 'right'):
                        new_edge = {
                            'dub': sub_hit['dub'],
                            'segment_index': sub_hit['segment_index'],
                            'side': sub_hit['side'],
                        }
                    else:
                        new_body = {
                            'dub': sub_hit['dub'],
                            'segment_index': sub_hit['segment_index'],
                        }
            changed = False
            if new_body != widget.dub_subclip_hovered:
                widget.dub_subclip_hovered = new_body
                changed = True
            if new_edge != widget.dub_subclip_edge_hovered:
                widget.dub_subclip_edge_hovered = new_edge
                changed = True
            if new_stretch != widget.dub_subclip_stretch_hovered:
                widget.dub_subclip_stretch_hovered = new_stretch
                changed = True
            if changed:
                widget.update()
            # Cursor priority: stretch handle uses SizeHorCursor (it's
            # a "resize" gesture, not an edge drag). Edge hover uses
            # the custom left/right arrow cursors that match the
            # subtitle edge convention — points outward in the
            # direction the edge will be dragged. Body hover uses the
            # sideways cursor: a clip only moves in time. `_dub_cursor_set`
            # tracks whether WE set the cursor on a previous move event,
            # so we know to clear it on hover-leave (QCursor equality
            # is unreliable for matching our pixmap cursors).
            if new_stretch is not None:
                widget.setCursor(Qt.SizeHorCursor)
                widget._dub_cursor_set = True
            elif new_edge is not None:
                if new_edge['side'] == 'left':
                    widget.setCursor(widget._left_arrow_cursor)
                else:
                    widget.setCursor(widget._right_arrow_cursor)
                widget._dub_cursor_set = True
            elif new_body is not None:
                widget.setCursor(Qt.SizeHorCursor)
                widget._dub_cursor_set = True
            elif getattr(widget, '_dub_cursor_set', False):
                # Bare timeline (no dub element under the cursor) uses the
                # text I-beam cursor — same convention as DAWs and video
                # editors where the timeline is a "click to position the
                # playhead" surface.
                widget.setCursor(Qt.IBeamCursor)
                widget._dub_cursor_set = False

        if widget.dub_stretch_active and widget.dub_stretching is not None:
            state = widget.dub_stretching
            delta = event.pos().x() - state['start_x']
            new_w = max(10.0, state['original_width'] + delta)
            state['current_width'] = new_w
            widget.update()
            return

        if widget.dub_start_is_clicked and widget.dragging_dub is not None:
            # No clamp: a dub may be dragged past both ends of the timeline
            # (start < 0, or beyond the media duration). The model and audio
            # engine already tolerate out-of-bounds positions — this matches
            # the multi-subclip drag path (`move_subclip`), which never
            # clamped. The part outside [0, duration] is simply clipped by
            # the timeline viewport when drawn.
            new_start = (event.pos().x() - widget.dragging_dub_offset) / widget.width_proportion
            widget.dragging_dub['start'] = new_start
            widget.update()
            return

        if not session.SUBTITLE.segments:
            if widget.is_cursor_pressing:
                # No subtitles to drag → a press-drag scrubs the playhead, just
                # like the non-empty path below (which this early return would
                # otherwise skip). Throttle to ~30 Hz while playing for the same
                # audio-callback reason as that path.
                is_paused = widget.window().preview_panel_player.is_paused()
                now_t = time.perf_counter()
                if is_paused or now_t - widget._drag_throttle_last_t >= 0.033:
                    widget._drag_throttle_last_t = now_t
                    session.SUBTITLE.position = (event.pos().x() / widget.width()) * session.VIDEO.get('duration', 60)
                    if session.CONFIG['repeat_activated']:
                        session.REPEAT_DURATION_BUFFER = []
                    widget.seek.emit(session.SUBTITLE.position or 0)
                    widget.update()
                return
            waveform_center_y = widget.waveform_y + (widget.waveform_height * 0.5)
            in_band = abs(event.pos().y() - waveform_center_y) <= 10
            new_x = event.pos().x() if in_band else None
            if new_x != widget.empty_state_hover_x:
                widget.empty_state_hover_x = new_x
                widget.update()
            if in_band:
                widget.setCursor(Qt.PointingHandCursor)
            else:
                # Empty project (no subtitles) — bare timeline → I-beam.
                widget.setCursor(Qt.IBeamCursor)
            return
        elif widget.empty_state_hover_x is not None:
            widget.empty_state_hover_x = None
            widget.update()

        if not widget.is_cursor_pressing:
            lock_hit = widget._dub_lock_at_position(event.pos())
            if lock_hit is not None:
                widget.setCursor(Qt.PointingHandCursor)
            elif widget._dub_hit_at_position(event.pos()) is not None:
                # Don't override the cursor that the per-subclip hover set
                # just above — that hit-test is more specific than
                # _dub_hit_at_position (which fires for the whole legacy
                # band) and should win.
                if not getattr(widget, '_dub_cursor_set', False):
                    widget.setCursor(Qt.SizeHorCursor)
            else:
                # Bare timeline (no subtitle, no dub element) → I-beam.
                # If the new per-subclip hover code already chose a
                # cursor (edge arrow, stretch resize, body move) leave
                # that alone.
                if not getattr(widget, '_dub_cursor_set', False):
                    widget.setCursor(Qt.IBeamCursor)

            new_hover = None
            end_hit = widget._dub_end_handle_at_position(event.pos())
            if end_hit is not None and not end_hit[0].get('locked'):
                new_hover = (id(end_hit[0]), 'end')
            if new_hover != widget.dub_hovered_handle:
                widget.dub_hovered_handle = new_hover
                widget.update()

            new_lock_hover = id(lock_hit[0]) if lock_hit is not None else None
            if new_lock_hover != widget.dub_lock_hovered:
                widget.dub_lock_hovered = new_lock_hover
                widget.update()

        cursor_time_position = event.pos().x() / widget.width_proportion #(event.pos().x() / widget.width()) * session.VIDEO.get('duration', 60)
        cursor_tug_of_war_range = 10 / widget.width_proportion

        under = widget._subtitle_at(event.pos())
        if under is not widget.subtitle_under_the_cursor:
            # Its review, if it has one: its state and first open note.
            widget.setToolTip(review_marks.tooltip(under) if under else '')
        if under is not widget.subtitle_under_the_cursor and any(
                timeline_style.current().box(kind)['frame_hover_svg'] for kind in timeline_style.KINDS):
            widget.update()     # a box's hover frame on, another's off
        widget.subtitle_under_the_cursor = under
        # The tug of war is between subtitles next to each other on one
        # line: with speaker tracks, the hovered one's speaker track.
        lane = widget.subtitle_lane()
        last, next = subtitles.get_adjacent_subtitles(
            position=cursor_time_position,
            segments=subtitles.lane_segments(widget.subtitle_under_the_cursor, lane) if widget.subtitle_under_the_cursor else None)
        
        if not widget.tug_of_war_pressed:
            widget.show_tug_of_war = False

        if widget.subtitle_under_the_cursor:
            y, h = widget.cue_row(widget.subtitle_under_the_cursor)
            widget.show_limiters = bool(y < event.pos().y() < (y + h)) and widget._dub_hit_at_position(event.pos()) is None

            new_edge_hover = None
            if not widget.is_cursor_pressing and widget.show_limiters and not widget.subtitle_under_the_cursor.get('locked') \
                    and not timeline_pieces.held(widget, widget.subtitle_under_the_cursor):
                edge = widget.edge_under(widget.subtitle_under_the_cursor, event.pos())
                if edge == 'start':
                    widget.setCursor(widget._left_arrow_cursor)
                    new_edge_hover = (id(widget.subtitle_under_the_cursor), 'start')
                elif edge == 'end':
                    widget.setCursor(widget._right_arrow_cursor)
                    new_edge_hover = (id(widget.subtitle_under_the_cursor), 'end')
                elif edge == 'body':
                    widget.setCursor(Qt.SizeHorCursor)
                else:
                    # Outside its frame's click regions: nothing to grab.
                    widget.unsetCursor()
            if new_edge_hover != widget.subtitle_edge_hovered:
                widget.subtitle_edge_hovered = new_edge_hover
                widget.update()

            if widget.show_limiters:
                if next and widget.subtitle_under_the_cursor['end'] - (cursor_tug_of_war_range * .5) < cursor_time_position < widget.subtitle_under_the_cursor['end'] + (cursor_tug_of_war_range*.5) and widget.subtitle_under_the_cursor['end'] + .001 > next['start'] - .02:
                    widget.show_tug_of_war = widget.subtitle_under_the_cursor['end'] + .0005
            
                if last and widget.subtitle_under_the_cursor['start'] - (cursor_tug_of_war_range*.5) < cursor_time_position < widget.subtitle_under_the_cursor['start'] + (cursor_tug_of_war_range*.5) and widget.subtitle_under_the_cursor['start'] - .001 < last['end'] + .02:
                    widget.show_tug_of_war = widget.subtitle_under_the_cursor['start'] - .0005

                if widget.is_smart_splicing:
                    cursor_position_in_subtitle = (event.pos().x() - (widget.subtitle_under_the_cursor['start'] * widget.width_proportion))
                    subtitle_width = ((widget.subtitle_under_the_cursor['end'] - widget.subtitle_under_the_cursor['start']) * widget.width_proportion)
                    
                    number_of_characters = len(markup.plain(text_of(widget.subtitle_under_the_cursor)).replace(' ', '')) or 1
                    if isinstance(widget.is_smart_splicing, dict) and widget.is_smart_splicing['mode'] == 'words':
                        character_width = subtitle_width / number_of_characters
                        left_words = ''
                        right_words = ''
                        for word in text_of(widget.subtitle_under_the_cursor).split():
                            if len(markup.plain(left_words + word).replace(' ', '')) * character_width > cursor_position_in_subtitle:
                                break
                            left_words += ' ' + word
                
                        right_words = text_of(widget.subtitle_under_the_cursor)[len(left_words):]
                        proportion = cursor_position_in_subtitle / subtitle_width
                        widget.is_smart_splicing = {
                            'mode': 'words',
                            'position': event.pos().x(),
                            'left': [1 - proportion, left_words],
                            'right': [proportion, right_words]
                        }
                        _timed_split_halves(widget, widget.subtitle_under_the_cursor)
                    elif isinstance(widget.is_smart_splicing, dict) and widget.is_smart_splicing['mode'] == 'split' and (widget.is_smart_splicing['boundaries'][0] <= event.pos().x() <= widget.is_smart_splicing['boundaries'][1]):
                        widget.is_smart_splicing['position'] = event.pos().x()
                        _timed_split_halves(widget, widget.is_smart_splicing.get('subtitle') or widget.subtitle_under_the_cursor)

        if widget.subtitle_is_clicked and widget.is_cursor_pressing:
            # A video layer or a title dragged up or down: onto the layer or track under the pointer.
            widget._drag_to_layer(session.SUBTITLE.selected, event.pos().y())

        if session.SUBTITLE.selected is not None and session.SUBTITLE.selected in session.SUBTITLE.segments:
            # Its neighbours on its own line: with speaker tracks, the
            # subtitles of another speaker neither stop nor follow it.
            # Nor do those it overlapped when it was pressed: it is moved
            # freely over them, and stopped by the others as ever.
            lane_segments = [item for item in subtitles.lane_segments(session.SUBTITLE.selected, lane)
                             if id(item) not in widget._drag_overlapped]
            i = lane_segments.index(session.SUBTITLE.selected)
            last = lane_segments[i - 1] if i > 0 else {'start': 0, 'end': 0, 'text': ''}
            nextsub = lane_segments[i + 1] if i < len(lane_segments) - 1 else {'start': session.VIDEO.get('duration', 60), 'end': 0, 'text': ''}
            # The video's start and end are edges to snap to as well. A
            # copy: appending to the session's own list grew it on every
            # mouse move.
            cuts_list = [0.0] + list(session.VIDEO.get('shot_changes') or []) + [session.VIDEO.get('duration', 60)]
            start_position = (event.pos().x() - widget.offset) / widget.width_proportion

            def cuts_around(position):
                """The cuts either side of `position`, held to the video."""
                index = min(max(bisect(cuts_list, position), 1), len(cuts_list) - 1)
                return cuts_list[index - 1], cuts_list[index]

            last_cut, next_cut = cuts_around(start_position)

            # One undo step per drag: only the first move that actually
            # changes the subtitle records one.
            from subtitld.modules import history
            dragged = session.SUBTITLE.selected
            timing = (dragged['start'], dragged['end'])
            # A video element, or a title, also snaps to the playhead and to the
            # edges of the cues on the other layers and lanes; its own layer's neighbours
            # stay the limits they are for a subtitle.
            snap_value = session.CONFIG.get('timeline', {}).get('snap_value', .1)
            minimum_width = session.CONFIG.get('default_values', {}).get('minimum_subtitle_width', 1)
            video_points = widget._video_snap_points(dragged) if (cue_kinds.kind_of(dragged) in (cue_kinds.VIDEO, cue_kinds.TITLE)
                                                                  and session.CONFIG.get('timeline', {}).get('snap', True)) else ()
            top = history.top_snapshot()
            record = not widget.subtitle_drag_recorded

            if widget.subtitle_start_is_clicked:
                end = session.SUBTITLE.selected['end']
                if not start_position > (end - session.CONFIG.get('default_values', {}).get('minimum_subtitle_width', 1)):
                    if not (bool(session.CONFIG.get('timeline', {}).get('snap_move_nereast', False) or widget.tug_of_war_pressed) and round(last['end'] + .001, 3) == round(session.SUBTITLE.selected['start'], 3)) and session.CONFIG.get('timeline', {}).get('snap', True) and session.CONFIG.get('timeline', {}).get('snap_limits', True) and (last['end'] + session.CONFIG.get('timeline', {}).get('snap_value', .1)) > start_position:
                        subtitles.move_start_subtitle(selected_subtitle=session.SUBTITLE.selected, absolute_time=last['end'] + 0.001, move_nereast=bool(session.CONFIG.get('timeline', {}).get('snap_move_nereast', False) or widget.tug_of_war_pressed), record=record, lane=lane)
                    elif video_points and (point := _nearest_point(video_points, start_position, snap_value)) is not None and point <= end - minimum_width:
                        subtitles.move_start_subtitle(selected_subtitle=session.SUBTITLE.selected, absolute_time=point, move_nereast=bool(session.CONFIG.get('timeline', {}).get('snap_move_nereast', False) or widget.tug_of_war_pressed), record=record, lane=lane)
                    elif session.CONFIG.get('timeline', {}).get('snap', True) and session.CONFIG.get('timeline', {}).get('snap_grid', False):
                        if session.CONFIG.get('timeline', {}).get('grid_type', False) == 'frames':
                            nearest_frame = round(start_position * session.VIDEO['framerate']) / session.VIDEO['framerate']
                            subtitles.move_start_subtitle(selected_subtitle=session.SUBTITLE.selected, absolute_time=nearest_frame, move_nereast=bool(session.CONFIG.get('timeline', {}).get('snap_move_nereast', False) or widget.tug_of_war_pressed), record=record, lane=lane)
                        elif session.CONFIG.get('timeline', {}).get('grid_type', False) == 'seconds' and float(start_position) > float(float(int(start_position) + 1) - float(session.CONFIG.get('timeline', {}).get('snap_value', .1))):
                            subtitles.move_start_subtitle(selected_subtitle=session.SUBTITLE.selected, absolute_time=float(int(start_position) + 1), move_nereast=bool(session.CONFIG.get('timeline', {}).get('snap_move_nereast', False) or widget.tug_of_war_pressed), record=record, lane=lane)
                        elif session.CONFIG.get('timeline', {}).get('grid_type', False) == 'seconds' and float(start_position) < float(float(int(start_position)) + float(session.CONFIG.get('timeline', {}).get('snap_value', .1))):
                            subtitles.move_start_subtitle(selected_subtitle=session.SUBTITLE.selected, absolute_time=float(int(start_position)), move_nereast=bool(session.CONFIG.get('timeline', {}).get('snap_move_nereast', False) or widget.tug_of_war_pressed), record=record, lane=lane)
                        elif session.CONFIG.get('timeline', {}).get('grid_type', False) == 'shot_changes' and start_position > next_cut - session.CONFIG.get('timeline', {}).get('snap_value', .1):
                            subtitles.move_start_subtitle(selected_subtitle=session.SUBTITLE.selected, absolute_time=next_cut, move_nereast=bool(session.CONFIG.get('timeline', {}).get('snap_move_nereast', False) or widget.tug_of_war_pressed), record=record, lane=lane)
                        elif session.CONFIG.get('timeline', {}).get('grid_type', False) == 'shot_changes' and start_position < last_cut + session.CONFIG.get('timeline', {}).get('snap_value', .1):
                            subtitles.move_start_subtitle(selected_subtitle=session.SUBTITLE.selected, absolute_time=last_cut, move_nereast=bool(session.CONFIG.get('timeline', {}).get('snap_move_nereast', False) or widget.tug_of_war_pressed), record=record, lane=lane)
                        else:
                            subtitles.move_start_subtitle(selected_subtitle=session.SUBTITLE.selected, absolute_time=start_position, move_nereast=bool(session.CONFIG.get('timeline', {}).get('snap_move_nereast', False) or widget.tug_of_war_pressed), record=record, lane=lane)
                    else:
                        subtitles.move_start_subtitle(selected_subtitle=session.SUBTITLE.selected, absolute_time=start_position, move_nereast=bool(session.CONFIG.get('timeline', {}).get('snap_move_nereast', False) or widget.tug_of_war_pressed), record=record, lane=lane)
                if widget.tug_of_war_pressed:
                    widget.show_tug_of_war = session.SUBTITLE.selected['start']
            elif widget.subtitle_end_is_clicked:
                end_position = (event.pos().x() + widget.offset) / widget.width_proportion
                last_cut, next_cut = cuts_around(end_position)
                if not end_position < (session.SUBTITLE.selected['start'] + session.CONFIG.get('default_values', {}).get('minimum_subtitle_width', 1)):
                    if not (bool(session.CONFIG.get('timeline', {}).get('snap_move_nereast', False) or widget.tug_of_war_pressed) and round(end_position, 3) >= round(nextsub['start'] - 0.001, 3)) and session.CONFIG.get('timeline', {}).get('snap', True) and session.CONFIG.get('timeline', {}).get('snap_limits', True) and (nextsub['start'] - session.CONFIG.get('timeline', {}).get('snap_value', .1)) < end_position:
                        subtitles.move_end_subtitle(selected_subtitle=session.SUBTITLE.selected, absolute_time=(nextsub['start'] - 0.001), move_nereast=bool(session.CONFIG.get('timeline', {}).get('snap_move_nereast', False) or widget.tug_of_war_pressed), record=record, lane=lane)
                    elif video_points and (point := _nearest_point(video_points, end_position, snap_value)) is not None and point >= session.SUBTITLE.selected['start'] + minimum_width:
                        subtitles.move_end_subtitle(selected_subtitle=session.SUBTITLE.selected, absolute_time=point, move_nereast=bool(session.CONFIG.get('timeline', {}).get('snap_move_nereast', False) or widget.tug_of_war_pressed), record=record, lane=lane)
                    elif session.CONFIG.get('timeline', {}).get('snap', True) and session.CONFIG.get('timeline', {}).get('snap_grid', False):
                        if session.CONFIG.get('timeline', {}).get('grid_type', False) == 'frames':
                            nearest_frame = round(end_position * session.VIDEO['framerate']) / session.VIDEO['framerate']
                            subtitles.move_end_subtitle(selected_subtitle=session.SUBTITLE.selected, absolute_time=nearest_frame, move_nereast=bool(session.CONFIG.get('timeline', {}).get('snap_move_nereast', False) or widget.tug_of_war_pressed), record=record, lane=lane)
                        elif session.CONFIG.get('timeline', {}).get('grid_type', False) == 'seconds' and float(end_position) > float(float(int(end_position) + 1) - float(session.CONFIG.get('timeline', {}).get('snap_value', .1))):
                            subtitles.move_end_subtitle(selected_subtitle=session.SUBTITLE.selected, absolute_time=float(int(end_position) + 1), move_nereast=bool(session.CONFIG.get('timeline', {}).get('snap_move_nereast', False) or widget.tug_of_war_pressed), record=record, lane=lane)
                        elif session.CONFIG.get('timeline', {}).get('grid_type', False) == 'seconds' and float(end_position) < float(float(int(end_position)) + float(session.CONFIG.get('timeline', {}).get('snap_value', .1))):
                            subtitles.move_end_subtitle(selected_subtitle=session.SUBTITLE.selected, absolute_time=float(int(end_position)), move_nereast=bool(session.CONFIG.get('timeline', {}).get('snap_move_nereast', False) or widget.tug_of_war_pressed), record=record, lane=lane)
                        elif session.CONFIG.get('timeline', {}).get('grid_type', False) == 'shot_changes' and end_position > next_cut - session.CONFIG.get('timeline', {}).get('snap_value', .1):
                            subtitles.move_end_subtitle(selected_subtitle=session.SUBTITLE.selected, absolute_time=next_cut, move_nereast=bool(session.CONFIG.get('timeline', {}).get('snap_move_nereast', False) or widget.tug_of_war_pressed), record=record, lane=lane)
                        elif session.CONFIG.get('timeline', {}).get('grid_type', False) == 'shot_changes' and end_position < last_cut + session.CONFIG.get('timeline', {}).get('snap_value', .1):
                            subtitles.move_end_subtitle(selected_subtitle=session.SUBTITLE.selected, absolute_time=last_cut, move_nereast=bool(session.CONFIG.get('timeline', {}).get('snap_move_nereast', False) or widget.tug_of_war_pressed), record=record, lane=lane)
                        else:
                            subtitles.move_end_subtitle(selected_subtitle=session.SUBTITLE.selected, absolute_time=end_position, move_nereast=bool(session.CONFIG.get('timeline', {}).get('snap_move_nereast', False) or widget.tug_of_war_pressed), record=record, lane=lane)
                    else:
                        subtitles.move_end_subtitle(selected_subtitle=session.SUBTITLE.selected, absolute_time=end_position, move_nereast=bool(session.CONFIG.get('timeline', {}).get('snap_move_nereast', False) or widget.tug_of_war_pressed), record=record, lane=lane)
                if widget.tug_of_war_pressed:
                    widget.show_tug_of_war = session.SUBTITLE.selected['end']
            elif widget.subtitle_is_clicked:
                if session.CONFIG.get('timeline', {}).get('snap', True) and session.CONFIG.get('timeline', {}).get('snap_moving', True) and ((nextsub['start'] - session.CONFIG.get('timeline', {}).get('snap_value', .1)) < (start_position + (session.SUBTITLE.selected['end'] - session.SUBTITLE.selected['start'])) or (last['end'] + session.CONFIG.get('timeline', {}).get('snap_value', .1)) > start_position):
                    if (nextsub['start'] - session.CONFIG.get('timeline', {}).get('snap_value', .1)) < (start_position + (session.SUBTITLE.selected['end'] - session.SUBTITLE.selected['start'])):
                        subtitles.move_subtitle(selected_subtitle=session.SUBTITLE.selected, absolute_time=nextsub['start'] - (session.SUBTITLE.selected['end'] - session.SUBTITLE.selected['start']) - 0.001, record=record)
                    else:
                        subtitles.move_subtitle(selected_subtitle=session.SUBTITLE.selected, absolute_time=last['end'] + 0.001, record=record)
                elif video_points and session.CONFIG.get('timeline', {}).get('snap_moving', True) and (moved := _moved_to_point(video_points, start_position, session.SUBTITLE.selected['end'] - session.SUBTITLE.selected['start'], snap_value)) is not None:
                    subtitles.move_subtitle(selected_subtitle=session.SUBTITLE.selected, absolute_time=moved, record=record)
                elif session.CONFIG.get('timeline', {}).get('snap', True) and session.CONFIG.get('timeline', {}).get('snap_grid', False):
                    if session.CONFIG.get('timeline', {}).get('grid_type', False) == 'frames':
                        nearest_frame = round(start_position * session.VIDEO['framerate']) / session.VIDEO['framerate']
                        subtitles.move_subtitle(selected_subtitle=session.SUBTITLE.selected, absolute_time=nearest_frame, record=record)
                    elif session.CONFIG.get('timeline', {}).get('grid_type', False) == 'seconds' and float(start_position) > float(float(int(start_position) + 1) - float(session.CONFIG.get('timeline', {}).get('snap_value', .1))):
                        subtitles.move_subtitle(selected_subtitle=session.SUBTITLE.selected, absolute_time=float(int(start_position) + 1), record=record)
                    elif session.CONFIG.get('timeline', {}).get('grid_type', False) == 'seconds' and float(start_position) < float(float(int(start_position)) + float(session.CONFIG.get('timeline', {}).get('snap_value', .1))):
                        subtitles.move_subtitle(selected_subtitle=session.SUBTITLE.selected, absolute_time=float(int(start_position)), record=record)
                    elif session.CONFIG.get('timeline', {}).get('grid_type', False) == 'shot_changes' and start_position > next_cut - session.CONFIG.get('timeline', {}).get('snap_value', .1):
                        subtitles.move_subtitle(selected_subtitle=session.SUBTITLE.selected, absolute_time=next_cut, record=record)
                    elif session.CONFIG.get('timeline', {}).get('grid_type', False) == 'shot_changes' and start_position < last_cut + session.CONFIG.get('timeline', {}).get('snap_value', .1):
                        subtitles.move_subtitle(selected_subtitle=session.SUBTITLE.selected, absolute_time=last_cut, record=record)
                    else:
                        subtitles.move_subtitle(selected_subtitle=session.SUBTITLE.selected, absolute_time=start_position, record=record)
                else:
                    subtitles.move_subtitle(selected_subtitle=session.SUBTITLE.selected, absolute_time=start_position, record=record)

            if (dragged['start'], dragged['end']) != timing:
                widget.subtitle_drag_recorded = True
            elif history.top_snapshot() is not top:
                # The move went nowhere (held by a snap, say): take back the
                # step it pushed, so the drag's one step is a real change.
                history.ALL_HISTORY.pop()


        # Throttle the heavy "drag while playing" branch to ~30 Hz.
        # Mouse moves fire at the display refresh rate; without a gate,
        # each one fires QMediaPlayer.setPosition() + audio-engine
        # seek() + a full-widget repaint, holding the GIL long enough
        # that the sounddevice callback misses its window and audio
        # hangs. Paused → no gate (full responsiveness); playing → gate.
        is_paused = widget.window().preview_panel_player.is_paused()
        should_throttle = (not is_paused) and widget.is_cursor_pressing
        emit_drag_work = True
        if should_throttle:
            now_t = time.perf_counter()
            if now_t - widget._drag_throttle_last_t < 0.033:  # ~30 Hz
                emit_drag_work = False
            else:
                widget._drag_throttle_last_t = now_t

        if (widget.is_cursor_pressing and emit_drag_work
                and not (widget.subtitle_start_is_clicked or widget.subtitle_end_is_clicked or widget.subtitle_is_clicked)):
            old_x = (session.SUBTITLE.position or 0.0) * widget.width_proportion
            session.SUBTITLE.position = (event.pos().x() / widget.width()) * session.VIDEO.get('duration', 60)
            widget.seek.emit(session.SUBTITLE.position or 0)
            # Only the playhead moved: where it was and where it is are
            # drawn again, not every cue in view.
            widget.update_playhead(old_x)
            return

        # Repaint on every move when the user is actively dragging
        # (edges, body, playhead — anything that sets is_cursor_pressing),
        # otherwise the drag lags behind the cursor during playback because
        # the only repaint is the 4Hz throttled timer in playercontrols.
        # When idle (no press) during playback we still defer to that
        # timer; the hover-state branches above already call update() on
        # state changes, so the cursor/hover visuals stay correct.
        if is_paused or (widget.is_cursor_pressing and emit_drag_work):
            widget.update()

    def update_playhead(widget, old_x):
        """Draw again the strips the playhead left (at `old_x`) and is in."""
        pad_left, pad_right = widget.playhead_reach()
        height = widget.height()
        for x in {int(old_x), int((session.SUBTITLE.position or 0.0) * widget.width_proportion)}:
            widget.update(QRect(x - int(pad_left) - 1, 0, int(pad_left + pad_right) + 2, height))

    def mouseDoubleClickEvent(widget, event):
        if widget._start_pan(event):    # two quick drags: the second press comes as a double click
            return
        # A key of an animated cue: its animation, fine-tuned.
        found = keyframe_widgets.key_under(widget, event.position()) if event.button() == Qt.LeftButton else None
        if found is not None:
            event.accept()
            cue, at = found
            session.SUBTITLE.selected = cue
            keyframe_widgets.edit_animation(widget.window(), cue, None, at)
            widget.update()
            return
        if timeline_pieces.double_click(widget, event):
            return
        widget.update()
        event.accept()

    def resizeEvent(widget, event):
        """Function to call when timeline is resized"""
        widget.width_proportion = widget.width() / session.VIDEO.get('duration', 0.01)
        widget._apply_geometry()
        event.accept()

    def layer_lanes(widget, kind):
        """{number: (top, height)} of the lanes of the video layers, or of
        the titles' tracks."""
        return (widget.video_lanes if kind == timeline_style.VIDEO else widget.title_lanes) or {}

    def layer_at(widget, kind, y):
        """The layer (or track of titles, as `kind` says) whose lane is at
        `y`: one of the lanes shown, or the one above the top one in a lane's
        height over it; None elsewhere."""
        lanes = widget.layer_lanes(kind)
        for number, (top, height) in lanes.items():
            if top - 1 <= y < top + height + 1:
                return number
        if lanes:
            number = max(lanes)
            top, height = lanes[number]
            if top - height - 2 <= y < top and number < cue_kinds.MAX_LAYER:
                return number + 1
        return None

    def _video_snap_points(widget, cue):
        """What a dragged video element or title snaps to besides its own layer's
        neighbours: the playhead, and the start and end of every other cue,
        on any layer or lane. Gathered once a drag (none of them moves while
        it lasts), sorted."""
        if widget._snap_points is not None and widget._snap_points[0] is cue:
            return widget._snap_points[1]
        points = {float(session.SUBTITLE.position or 0.0)}
        for other in session.SUBTITLE.segments:
            if other is not cue:
                points.add(float(other['start']))
                points.add(float(other['end']))
        widget._snap_points = (cue, sorted(points))
        return widget._snap_points[1]

    def _drag_to_layer(widget, cue, y):
        """Put the video layer or title being dragged on the layer or track
        under `y`, when nothing there is where it is in time. The drag's one undo
        step takes it back. True when it moved."""
        kind = cue_kinds.kind_of(cue)
        if not isinstance(cue, dict) or kind not in (cue_kinds.VIDEO, cue_kinds.TITLE) \
                or cue not in session.SUBTITLE.segments:
            return False
        number = widget.layer_at(kind, y)
        if number is None or number == cue_kinds.layer_of(cue):
            return False
        of_its_kind = cue_kinds.of_kind(session.SUBTITLE.segments, kind)
        if (kind == cue_kinds.TITLE or widget.lanes_fill) and number not in widget.layer_lanes(kind) \
                and not any(other is not cue and cue_kinds.layer_of(other) == number - 1 for other in of_its_kind):
            # A new track is made over other titles only. The titles' tracks (and
            # any lanes that fill the timeline) grow down from the top, so the pointer is still above the one just made.
            return False
        for other in of_its_kind:
            if other is not cue and cue_kinds.layer_of(other) == number \
                    and other['start'] < cue['end'] and cue['start'] < other['end']:
                return False
        from subtitld.modules import history
        if not widget.subtitle_drag_recorded:
            history.history_append()
            widget.subtitle_drag_recorded = True
        if not widget._kept_layers:
            widget._kept_layers = frozenset({(kind, cue_kinds.layer_of(cue))})
        cue['layer'] = number
        widget._apply_geometry()
        session.set_unsaved()
        from subtitld.interface import left_panel_subtitleslist
        window = widget.window()
        if kind == cue_kinds.VIDEO and hasattr(window, 'left_panel_subtitleslist_video_layer_panel'):
            left_panel_subtitleslist.video_layer_changed(window, panel=True)
        widget.update()
        return True

    def _apply_geometry(widget):
        """Where each kind of cue's lane and the waveform are, as the look
        says. The subtitles' lane is subtitle_y and subtitle_height, where
        the mouse finds them."""
        look = timeline_style.current()
        height = widget.height()
        widget.lanes = {}
        for kind in timeline_style.KINDS:
            box = look.box(kind)
            if box['full_height']:
                widget.lanes[kind] = (0, max(10, height))
            elif box['height']:
                widget.lanes[kind] = (box['top'], box['height'])
            else:
                widget.lanes[kind] = (box['top'], max(10, height - box['top'] - box['bottom']))
        # A band of marks or titles above the subtitles' middle pushes their
        # lane down below it, while it is shown and has cues in it: a
        # project without marks or titles keeps its subtitles where they were.
        widget._kinds_present = present = widget._present_kinds()
        top, lane_height = widget.lanes[timeline_style.SUBTITLE]
        bottom = top + lane_height
        widget.waveform_y = look['waveform_top']
        widget.waveform_height = max(0, height - look['waveform_top'] - look['waveform_bottom'])
        # Nothing on the subtitles' lane: what is shown has its room.
        widget.lanes_fill = not cue_kinds.shown(cue_kinds.SUBTITLE) and cue_kinds.AUDIO_CLIP not in present
        if widget.lanes_fill:
            widget.subtitle_y, widget.subtitle_height = top, lane_height
            widget._fill_lanes(look, present, top, bottom)
            return
        widget._place_title_lanes(present, bottom, height)
        for kind, (band_top, band_height) in widget.lanes.items():
            if kind == timeline_style.VIDEO or kind not in present or not cue_kinds.shown(kind) \
                    or band_height >= height:
                continue
            if band_top < (top + bottom) / 2 and band_top + band_height + 2 > top:
                top = band_top + band_height + 2
        # The video layers' lanes (VIDEO_LAYERS_PLAN.md), one a layer, layer 1
        # lowest, stacked up from the subtitles' bottom edge, which they push up.
        widget.video_lanes = {}
        numbers = sorted(item[1] for item in present if isinstance(item, tuple) and item[0] == cue_kinds.VIDEO) \
            if cue_kinds.shown(cue_kinds.VIDEO) else []
        if numbers:
            box = look.box(timeline_style.VIDEO)
            lane_height = max(6, box['height'] or 14)
            lane_bottom = bottom - box['bottom']
            # Never more of the band than half of it: lanes shrink first.
            room = max(10, (bottom - top) / 2)
            lane_height = min(lane_height, max(4, room / len(numbers) - 2))
            for number in numbers:
                widget.video_lanes[number] = (lane_bottom - lane_height, lane_height)
                lane_bottom -= lane_height + 2
            widget.lanes[timeline_style.VIDEO] = (lane_bottom + 2, bottom - lane_bottom - 2)
            bottom = lane_bottom
        widget.lanes[timeline_style.SUBTITLE] = (top, max(10, bottom - top))
        widget.subtitle_y, widget.subtitle_height = widget.lanes[timeline_style.SUBTITLE]

    lanes_fill = False      # the subtitles and their clips are hidden, and the other lanes have their room

    def _fill_lanes(widget, look, present, top, bottom):
        """The lanes with no subtitle or audio clip to leave room for: the
        video layers and the titles' tracks share it all evenly, the titles
        on the side of the video layers the look has them on. The marks keep
        their band beside those, and have it all when alone."""
        def shown_numbers(kind):
            return sorted((item[1] for item in present if isinstance(item, tuple) and item[0] == kind),
                          reverse=True) if cue_kinds.shown(kind) else []

        widget.video_lanes, widget.title_lanes = {}, {}
        marks = cue_kinds.MARK in present and cue_kinds.shown(cue_kinds.MARK)
        titles, videos = shown_numbers(cue_kinds.TITLE), shown_numbers(cue_kinds.VIDEO)
        middle = (top + bottom) / 2
        mark_box, title_box = look.box(timeline_style.MARK), look.box(timeline_style.TITLE)
        if look.box(timeline_style.SUBTITLE)['full_height']:
            top = min(max(top, mark_box['top']), middle)       # clear of the ruler
        title_top, title_height = widget.lanes[timeline_style.TITLE]
        titles_first = title_box['full_height'] or title_top + title_height / 2 < middle
        if titles and titles_first and not title_box['full_height']:
            top = min(top, title_top)
        if marks and not mark_box['full_height']:
            mark_top, mark_height = widget.lanes[timeline_style.MARK]
            if not titles and not videos:
                top = min(top, mark_top)
                widget.lanes[timeline_style.MARK] = (top, max(10, bottom - top))
            elif mark_top + mark_height / 2 < middle:
                top = max(top, mark_top + mark_height + 2)
            else:
                bottom = min(bottom, mark_top - 2)
        rows = [(widget.title_lanes, number) for number in titles]
        rows[len(rows) if titles_first else 0:0] = [(widget.video_lanes, number) for number in videos]
        if not rows:
            return
        gap = 2
        lane_height = max(4, (bottom - top + gap) / len(rows) - gap)
        for place, (lanes, number) in enumerate(rows):
            lanes[number] = (top + place * (lane_height + gap), lane_height)
        for kind, lanes in ((timeline_style.TITLE, widget.title_lanes), (timeline_style.VIDEO, widget.video_lanes)):
            if lanes:
                first = min(lane_top for lane_top, _height in lanes.values())
                widget.lanes[kind] = (first, len(lanes) * (lane_height + gap) - gap)

    def _place_title_lanes(widget, present, bottom, height):
        """The titles' tracks, one a lane, track 1 lowest: the look's band of
        titles is the top one's, and it grows down by a lane for each of the
        others (the subtitles make room), never past half of what is there
        to `bottom`: lanes shrink first. A band in the lower half, or as tall
        as the timeline, is shared out among them as it is."""
        widget.title_lanes = {}
        numbers = sorted((item[1] for item in present if isinstance(item, tuple) and item[0] == cue_kinds.TITLE),
                         reverse=True) if cue_kinds.shown(cue_kinds.TITLE) else []
        if not numbers:
            return
        band_top, band_height = widget.lanes[timeline_style.TITLE]
        lane_height, gap = band_height, 2
        if len(numbers) > 1:
            room = band_height
            if band_height < height and band_top + band_height / 2 < height / 2:
                room = max(band_height, (bottom - band_top) / 2)
            lane_height = min(band_height, max(4, (room + gap) / len(numbers) - gap))
        for place, number in enumerate(numbers):
            widget.title_lanes[number] = (band_top + place * (lane_height + gap), lane_height)
        widget.lanes[timeline_style.TITLE] = (band_top, len(numbers) * (lane_height + gap) - gap)

    video_lanes, title_lanes = {}, {}
    _kept_layers = frozenset()       # (kind, layer)s whose lanes stay while a video layer or title is dragged off them

    def _present_kinds(widget):
        """The kinds of cue other than subtitles the project has, and
        ('video', n) or ('title', n) for each layer its video layers, and
        each track its titles, are on (and the one a cue being dragged left, until it is let go: the lanes do not
        move under the pointer)."""
        try:                    # every paint: the cues' own 'kind' read straight
            kinds = {cue.get('kind') for cue in session.SUBTITLE.segments}
        except (AttributeError, TypeError):
            kinds = {cue_kinds.kind_of(cue) for cue in session.SUBTITLE.segments}
        present = {kind for kind in (cue_kinds.MARK, cue_kinds.TITLE) if kind in kinds}
        if cue_kinds.VIDEO in kinds:
            present.add(cue_kinds.VIDEO)
        for kind in (cue_kinds.VIDEO, cue_kinds.TITLE):
            if kind in kinds:
                present.update((kind, number) for number in cue_kinds.layer_numbers(session.SUBTITLE.segments, kind))
                present.update(item for item in widget._kept_layers if item[0] == kind)
        if not cue_kinds.shown(cue_kinds.SUBTITLE) and cue_kinds.shown(cue_kinds.AUDIO_CLIP) \
                and session.CONFIG.get('dubbing', {}).get('enabled', False) \
                and any(cue.get('dubbing') for cue in session.SUBTITLE.segments):
            present.add(cue_kinds.AUDIO_CLIP)       # clips alone on the subtitles' lane
        return frozenset(present)

    def lane(widget, kind):
        """The top and height of the band a kind of cue's boxes are in."""
        return widget.lanes.get(kind) or widget.lanes[timeline_style.SUBTITLE]

    def cascade(widget):
        """Where the subtitles that overlap go on their row (timeline_cascade)."""
        # With the boxes hidden, only what has a clip to show takes room.
        only = None if cue_kinds.shown(cue_kinds.SUBTITLE) else (lambda cue: bool(cue.get('dubbing')))
        return timeline_cascade.places(widget.subtitle_lane(), only)

    def clip_band_ratio(widget):
        """How much of a subtitle's height its audio clips take: the bottom
        quarter, or all of it while the subtitles are hidden."""
        return CLIP_BAND_RATIO if cue_kinds.shown(cue_kinds.SUBTITLE) else 1.0

    def _front_rect(widget, subtitle, cascade):
        """What a subtitle covers of those behind it: its box or, while the
        subtitles are hidden, its audio clips."""
        rect = widget.box_rect(subtitle, cascade)
        if not cue_kinds.shown(cue_kinds.SUBTITLE) and subtitle.get('dubbing'):
            from subtitld.modules import dub_clip
            start, end = dub_clip.clip_extent(subtitle['dubbing'][0])
            rect.setLeft(start * widget.width_proportion)
            rect.setRight(end * widget.width_proportion)
        return rect

    def subtitle_band(widget, subtitle, cascade=None):
        """(top, height) of a subtitle's box: its speaker's track when they
        have tracks, its step of the cascade when it overlaps another."""
        lane = widget.subtitle_lane()
        rows = len(session.SPEAKERS) if lane is not None else 1
        height = widget.subtitle_height / rows
        top = widget.subtitle_y + height * (lane(subtitle) if lane is not None else 0)
        if cascade is None:
            cascade = widget.cascade()
        return timeline_cascade.band(cascade.get(id(subtitle)), top, height)

    def _is_covered(widget, subtitle, pos, cascade):
        """Whether another subtitle is in front of `subtitle` at `pos`."""
        return any(widget._front_rect(other, cascade).contains(QPointF(pos))
                   for other in timeline_cascade.in_front(subtitle, cascade))

    def _is_spliced(widget, subtitle, cascade):
        """Whether the split under way is `subtitle`'s: of those that
        overlap, only the one it was started on."""
        if id(subtitle) not in cascade:
            return True
        return (widget.is_smart_splicing.get('subtitle') or widget.subtitle_under_the_cursor) is subtitle

    def box_rect(widget, subtitle, cascade=None):
        """Where a cue's box is drawn: its kind's lane, its speaker's row,
        its step of the cascade, the look's gap off its sides."""
        kind = timeline_style.kind_of(subtitle)
        lane_y, lane_height = widget.lane(kind)
        if kind in (timeline_style.VIDEO, timeline_style.TITLE):
            lane_y, lane_height = widget.layer_lanes(kind).get(cue_kinds.layer_of(subtitle), (lane_y, lane_height))
        if kind == timeline_style.SUBTITLE:
            lane_y, lane_height = widget.subtitle_band(subtitle, cascade)
        rect = QRectF(subtitle['start'] * widget.width_proportion, lane_y,
                      (subtitle['end'] - subtitle['start']) * widget.width_proportion, lane_height)
        if kind == timeline_style.MARK and not cue_kinds.has_end(subtitle):
            rect.setWidth(widget.mark_width(subtitle))
        inset = min(timeline_style.current().box(kind)['gap'] / 2.0, rect.width() / 4.0)
        return rect.adjusted(inset, 0, -inset, 0)

    def frame_state(widget, subtitle):
        """Which of its look's frames a cue's box is drawn with now."""
        if timeline_pieces.held(widget, subtitle):
            return 'locked'
        if subtitle is session.SUBTITLE.selected:
            return 'selected'
        box = timeline_style.current().box(timeline_style.kind_of(subtitle))
        if box['frame_failed_svg'] and not quality_check.approved(subtitle):
            return 'failed'
        if subtitle is widget.subtitle_under_the_cursor:
            return 'hover'
        return 'locked' if subtitle.get('locked') else 'normal'

    def edge_under(widget, subtitle, pos, prefer='start'):
        """What of a cue `pos` grabs: 'start' or 'end' (that edge), 'body'
        (the cue, to move it) or None (nothing: outside its frame's click
        regions). By the frame's regions when it has them, by the look's grab
        zone otherwise. A box too short for both edges gives `prefer`."""
        box = timeline_style.current().box(timeline_style.kind_of(subtitle))
        frame = timeline_frames.get(box.frame_name(widget.frame_state(subtitle)))
        if frame is not None and frame.has_regions:
            found = timeline_frames.regions(frame, widget.box_rect(subtitle))
            point = QPointF(pos)
            order = ('end', 'start', 'body') if prefer == 'end' else ('start', 'end', 'body')
            return next((what for what in order if any(r.contains(point) for r in found.get(what, ()))), None)
        grab = box['edge_grab_width']
        x = pos.x()
        near = {'start': x < subtitle['start'] * widget.width_proportion + grab,
                'end': x > subtitle['end'] * widget.width_proportion - grab}
        order = ('end', 'start') if prefer == 'end' else ('start', 'end')
        return next((edge for edge in order if near[edge]), 'body')

    def apply_style(widget):
        """Paint again with the look as it is now."""
        widget._onset_marker_pm_cache = None
        timeline_svg.forget()
        timeline_frames.forget()
        widget._apply_geometry()
        widget.update()

    def update_size(widget):
        # A resize, not a move to 0: the scroll area places the timeline where its scroll bar is.
        widget.resize(int(session.VIDEO.get('duration', 0.01) * session.CONFIG.get('timeline_zoom', 1)), widget.parent().parent().height())

    def load_waveform(widget):
        filepath = session.VIDEO.get("filepath")
        if not filepath:
            return

        # Every video open comes through here, so the shot changes are
        # started here too.
        widget.load_shot_changes()

        # Update waveform manager filepath for cache key
        widget.waveform_manager.filepath = filepath

        # From the cache (samples + levels) when there is one, else from the file: either way in
        # the loader's thread, as the cache of a long video is a big read (on_waveform_loaded).
        widget.audio_thread.filepath = filepath
        widget.audio_thread.cache_path = widget.waveform_manager._cache_path()
        widget.audio_thread.start()

    def load_shot_changes(widget):
        """Fill `session.VIDEO['shot_changes']` with the video's cuts, from the
        cache or from a background pass. Audio-only files (no 'width' from
        the probe) have none."""
        from subtitld.modules import shot_changes
        widget.stop_shot_change_detection()
        filepath = session.VIDEO.get('filepath')
        # An audio file's size is its canvas's (modules.canvas): no picture, no cuts.
        if not filepath or not session.VIDEO.get('width') or session.VIDEO.get('kind') == 'audio':
            return
        cuts = shot_changes.cached_shot_changes(filepath)
        if cuts is not None:
            session.VIDEO['shot_changes'] = cuts
            return
        thread = shot_changes.ShotChangeThread(filepath, session.VIDEO.get('duration', 0.0), parent=widget)
        thread.response.connect(widget._on_shot_changes_ready)
        thread.progress.connect(widget._show_shot_changes_progress)
        thread.finished.connect(lambda: widget._show_shot_changes_progress(None) if widget.shot_change_thread is thread else None)
        widget.shot_change_thread = thread
        widget._show_shot_changes_progress(0.0)
        thread.start()

    def close_project(widget):
        """The project was closed: its waveforms, onsets and shot changes
        go, and what was still loading them says nothing more."""
        if widget.audio_thread.isRunning():
            widget.audio_thread.cancel()    # its ffmpeg ends: the wait is short
            widget.audio_thread.wait()
        widget.audio_thread._cancelled = False    # it loads the next video's
        widget.stop_shot_change_detection()
        thread, widget.background_onset_thread = widget.background_onset_thread, None
        if thread is not None and thread.isRunning() and hasattr(thread, 'cancel'):
            thread.cancel()
        # The levels still being worked out for the old waveforms are threads of theirs, with no parent:
        # the waveforms are kept until those end.
        retired = [widget.waveform_manager, *widget.stem_managers.values()]
        widget._retired_waveforms = [manager for manager in getattr(widget, '_retired_waveforms', []) + retired
                                     if manager.workers]
        widget.waveform_manager = WaveformManager()
        widget.stem_managers = {}
        widget._waveform_tiles = timeline_shapes.TileCache(WAVEFORM_TILES_BYTES)
        widget.background_onsets = None
        widget.dub_peaks = {}
        widget.dub_onsets = {}
        widget.selected_onset = None
        widget._dub_waveform_path_cache = {}

    def stop_shot_change_detection(widget):
        thread = widget.shot_change_thread
        widget.shot_change_thread = None
        if thread is not None and thread.isRunning():
            thread.stop()
            thread.wait()
        widget._show_shot_changes_progress(None)

    def _show_shot_changes_progress(widget, progress):
        """On the grid's shot changes button, in the player controls."""
        if hasattr(widget.window(), 'grid_shot_changes_button'):
            playercontrols.shot_changes_progress(widget.window(), progress)

    def _on_shot_changes_ready(widget, response):
        filepath, cuts = response
        if session.VIDEO.get('filepath') != filepath:  # another video was opened meanwhile
            return
        session.VIDEO['shot_changes'] = cuts
        widget.update()
        vtimeline = getattr(widget.window(), 'vtimeline_panel', None)
        if vtimeline is not None:
            vtimeline.canvas.update()

    def on_waveform_loaded(widget, samples, samplerate, levels):
        session.VIDEO["samplerate"] = samplerate
        # Decoded samples are saved to the cache with their first level, a moment later and in a
        # thread of their own (_on_level_ready).
        widget.waveform_manager.adopt(samples, levels)
        # Onset markers ride alongside the waveform cache: load from
        # disk if present, otherwise kick off the background detector
        # on the now-loaded samples.
        widget._load_or_compute_background_onsets()
        QTimer.singleShot(100 if levels else 1000, lambda: widget.update())

    def _background_onsets_cache_path(widget, source='mix'):
        """Cache file for the main-audio onset times. `source` is 'mix'
        (full audio) or 'vocals' — kept as separate files so vocals
        detection (the preferred path once separation has run) can be
        stored alongside an existing mix cache without overwriting.
        Shares the same cache key as the waveform pipeline so the
        cache invalidates whenever the waveform one does."""
        cache_dir = widget.waveform_manager.cache_dir
        if not cache_dir or not widget.waveform_manager.filepath:
            return None
        cache_key = utils.get_cache_key(widget.waveform_manager.filepath)
        if not cache_key:
            return None
        suffix = '_onsets_vocals' if source == 'vocals' else '_onsets'
        return os.path.join(cache_dir, f"{cache_key}{suffix}.npy")

    def _vocals_source_path(widget):
        """Return the cached vocals FLAC path for the current video, or
        None if separation hasn't produced one yet. Plosives stand out
        far more on the vocals-only track than on the full mix, so the
        background-onset pass switches over the moment it's available."""
        try:
            from subtitld.modules import bounce
            return bounce._vocals_audio_path()
        except Exception:
            return None

    def _load_or_compute_background_onsets(widget):
        # Prefer vocals when available. Both caches live alongside each
        # other, so we read whichever matches the source we're about to
        # use. If a vocals cache exists, that overrides the mix cache
        # even if the latter was populated earlier.
        vocals_path = widget._vocals_source_path()
        if vocals_path:
            cache_file = widget._background_onsets_cache_path(source='vocals')
            if cache_file and os.path.exists(cache_file):
                try:
                    widget.background_onsets = np.load(cache_file).astype(np.float32)
                    return
                except Exception:
                    pass
            prev = widget.background_onset_thread
            if prev is not None and prev.isRunning():
                if hasattr(prev, 'cancel'):
                    prev.cancel()
            thread = BackgroundOnsetsFromFileWorker(vocals_path, parent=widget)
            thread.finished.connect(lambda o: widget._on_background_onsets_ready(o, source='vocals'))
            widget.background_onset_thread = thread
            thread.start()
            return

        # No vocals yet — use the full-mix samples already in memory.
        cache_file = widget._background_onsets_cache_path(source='mix')
        if cache_file and os.path.exists(cache_file):
            try:
                widget.background_onsets = np.load(cache_file).astype(np.float32)
                return
            except Exception:
                pass
        samples = widget.waveform_manager.samples
        sr = session.VIDEO.get('samplerate', 48000)
        if samples is None or getattr(samples, 'size', 0) == 0:
            return
        prev = widget.background_onset_thread
        if prev is not None and prev.isRunning():
            if hasattr(prev, 'cancel'):
                prev.cancel()
        thread = OnsetDetectionThread(samples, sr, parent=widget)
        thread.finished.connect(lambda o: widget._on_background_onsets_ready(o, source='mix'))
        widget.background_onset_thread = thread
        thread.start()

    def _on_background_onsets_ready(widget, onsets, source='mix'):
        widget.background_onsets = onsets
        cache_file = widget._background_onsets_cache_path(source=source)
        if cache_file is not None:
            try:
                np.save(cache_file, onsets)
            except Exception:
                pass
        widget.update()

    def on_vocals_separation_ready(widget):
        """Called by playercontrols when the vocals-separated track
        becomes available (either via the fast-path cache hit on reopen
        or after live separation finishes). Re-runs the background-onset
        pass against vocals so plosives stop competing with music
        transients in the spectral-flux output, and draws the waveforms
        of the new stems."""
        widget.forget_stems()
        widget._load_or_compute_background_onsets()

    def _dubbed_segments(widget):
        """The cues whose dubs the mouse can take: none while the audio
        clips are hidden from the timeline."""
        return session.SUBTITLE.segments if cue_kinds.shown(cue_kinds.AUDIO_CLIP) else []

    def _dub_hit_at_position(widget, pos, handle_only=False, edge=None):
        """Return (subtitle, dub) if pos is over a dub clip.
        If `edge='start'`, restrict to the leftmost 8px. If `edge='end'`, restrict
        to the rightmost 8px. `handle_only=True` is an alias for edge='start'."""
        if handle_only and edge is None:
            edge = 'start'
        band_ratio = widget.clip_band_ratio()
        cascade = widget.cascade()

        for subtitle in widget._dubbed_segments():
            if not subtitle.get('dubbing'):
                continue
            dub = subtitle['dubbing'][0]

            # On-screen rect must come from the dub's TIMELINE extent, not
            # the raw file duration. A stretched or left-cropped subclip
            # plays [start, end] of its file placed at `offset`, so its
            # visible width is `end - start` and its left edge sits at
            # `dub['start'] + offset` — NOT `dub['start']` + raw-file
            # length. Using the raw duration (from dub_peaks) + bare
            # `dub['start']` produced a hit rect that didn't match what
            # the user sees, so clicks fell through to whichever other
            # dub's (equally wrong) rect happened to cover that x — the
            # "wrong / last clip gets moved" bug.
            base = float(dub.get('start', subtitle.get('start', 0.0)))
            segments = dub.get('segments')
            lo = hi = None
            if segments:
                for seg in segments:
                    if seg.get('type', 'audio') != 'audio':
                        continue
                    seg_end = seg.get('end')
                    if seg_end is None:
                        continue
                    seg_t0 = base + float(seg.get('offset', 0.0))
                    seg_t1 = seg_t0 + (float(seg_end) - float(seg.get('start', 0.0)))
                    lo = seg_t0 if lo is None or seg_t0 < lo else lo
                    hi = seg_t1 if hi is None or seg_t1 > hi else hi
            if lo is None:
                # Legacy dub (no segments yet) — fall back to the cached
                # raw-file duration from dub_peaks. Correct here because an
                # un-edited dub has offset 0 and plays its whole file.
                dub_path = dub.get('path')
                peaks = widget.dub_peaks.get(dub_path) if dub_path else None
                if peaks is None:
                    continue
                lo, hi = base, base + peaks[2]

            dub_x = lo * widget.width_proportion
            dub_w = (hi - lo) * widget.width_proportion

            if edge == 'start':
                hit_left = dub_x
                hit_right = dub_x + 8
            elif edge == 'end':
                hit_left = dub_x + dub_w - 12
                hit_right = dub_x + dub_w
            else:
                hit_left = dub_x
                hit_right = dub_x + dub_w

            bar_y, bar_h = widget.subtitle_band(subtitle, cascade)
            top = bar_y + bar_h * (1.0 - band_ratio)
            bottom = bar_y + bar_h - 2

            # Right-edge stretch handle only occupies the top 1/3 of the clip
            # height; the bottom 2/3 of that slice falls through to the body.
            if edge == 'end':
                bottom = top + (bottom - top) / 3.0

            if hit_left <= pos.x() <= hit_right and top <= pos.y() <= bottom \
                    and not widget._is_covered(subtitle, pos, cascade):
                return (subtitle, dub)

        return None

    def _dub_handle_at_position(widget, pos):
        return widget._dub_hit_at_position(pos, edge='start')

    def _dub_end_handle_at_position(widget, pos):
        return widget._dub_hit_at_position(pos, edge='end')

    def _dub_lock_badge_rect(widget, subtitle, cascade=None):
        """Return the QRectF that the lock badge occupies for `subtitle`,
        or None if no first dub or peaks not yet loaded."""
        dubs = subtitle.get('dubbing') or []
        if not dubs:
            return None
        dub = dubs[0]
        dub_path = dub.get('path')
        if not dub_path:
            return None
        peaks = widget.dub_peaks.get(dub_path)
        if peaks is None:
            return None
        _, _, duration = peaks
        dub_x = dub.get('start', subtitle['start']) * widget.width_proportion
        dub_w = duration * widget.width_proportion
        if widget.dub_stretching is not None and widget.dub_stretching['subtitle'] is subtitle:
            dub_w = widget.dub_stretching['current_width']

        bar_y, bar_h = widget.subtitle_band(subtitle, cascade)
        dub_inset_bottom = bar_y + bar_h

        subtitle_start_x = subtitle['start'] * widget.width_proportion
        subtitle_end_x = subtitle['end'] * widget.width_proportion
        if dub_x < subtitle_start_x:
            circle_x = dub_x
            extent_to = subtitle_start_x
        elif dub_x > subtitle_end_x:
            circle_x = subtitle_end_x
            extent_to = dub_x
        else:
            circle_x = dub_x
            extent_to = dub_x
        badge_h = 14.0
        badge_r = badge_h / 2.0
        badge_left = min(circle_x, extent_to) - badge_r
        badge_right = max(circle_x, extent_to) + badge_r
        return QRectF(badge_left, dub_inset_bottom - badge_r, badge_right - badge_left, badge_h)

    def _dub_lock_at_position(widget, pos):
        """Return (subtitle, dub) when pos is inside a dub's lock-badge area."""
        cascade = widget.cascade()
        for subtitle in widget._dubbed_segments():
            rect = widget._dub_lock_badge_rect(subtitle, cascade)
            if rect is not None and rect.contains(pos) and not widget._is_covered(subtitle, pos, cascade):
                return (subtitle, subtitle['dubbing'][0])
        return None

    def subtitle_lane(widget):
        """What puts subtitles on one line of the timeline, as a function of
        a subtitle: its speaker track when speakers have tracks of their
        own; None when every subtitle is on the one line."""
        return subtitles.speaker_lane(widget.show_speaker_tracks)

    def _paint_mark_lines(widget, painter, cues, first, last):
        """Each mark's line at its start, in its category's colour darkened:
        from the timeline's top edge, solid down to the bottom of the
        marks' band, then fading to nothing by the middle of the
        timeline."""
        band_top, band_height = widget.lane(timeline_style.MARK)
        solid_until = band_top + band_height
        fade_until = max(solid_until + 1.0, widget.height() * 0.5)
        painter.save()
        painter.setPen(Qt.NoPen)
        for cue in cues:
            if cue.get('kind') != cue_kinds.MARK or not first - 1 <= cue['start'] <= last:
                continue
            color = QColor(cue_kinds.category(cue.get('category'))['color']).darker(170)
            color.setAlpha(255)
            clear = QColor(color)
            clear.setAlpha(0)
            x = cue['start'] * widget.width_proportion
            gradient = QLinearGradient(0, 0, 0, fade_until)
            gradient.setColorAt(0.0, color)
            gradient.setColorAt(solid_until / fade_until, color)
            gradient.setColorAt(1.0, clear)
            painter.fillRect(QRectF(x, 0, 2, fade_until), QBrush(gradient))
        painter.restore()

    def mark_width(widget, mark):
        """How wide a mark with no end is drawn: its text, in its look's
        font, and the look's padding either side."""
        box = timeline_style.current().box(timeline_style.MARK)
        text = markup.plain(text_of(mark)).replace('\n', ' ').strip()
        return max(12.0, QFontMetrics(box.font).horizontalAdvance(text) + 2 * box['padding_x'] + 2)

    def _paint_layer_lanes(widget, painter, kind, lanes, left, right):
        """Each video layer's (or titles' track's) lane a faint band, its number at the left of
        what is in view, behind the layer's boxes."""
        if not lanes:
            return
        painter.save()
        color = QColor(timeline_style.current().box(kind)['fill_color'])
        band = QColor(color)
        band.setAlpha(28)
        label = QColor(color)
        label.setAlpha(150)
        font = QFont('Montserrat', 6)
        font.setBold(True)
        painter.setFont(font)
        for number, (top, height) in lanes.items():
            painter.fillRect(QRectF(left, top, right - left, height), band)
            painter.setPen(label)
            painter.drawText(QRectF(left + 3, top, 24, height), Qt.AlignLeft | Qt.AlignVCenter, str(number))
        painter.restore()

    def cue_row(widget, cue):
        """(top, height) of the row a cue's box is in: its kind's lane, and
        for a subtitle its speaker's track when speakers have tracks."""
        rect = widget.box_rect(cue)
        return rect.top(), rect.height()

    def _subtitle_at(widget, pos):
        """The cue under pos: a mark or title in its band, else the subtitle
        there; with speaker tracks, the one on the track under the pointer,
        as subtitles of two speakers can overlap. Kinds hidden from the
        timeline are not there to take."""
        position = pos.x() / widget.width_proportion
        for kind in (timeline_style.MARK, timeline_style.TITLE):
            band_top, band_height = widget.lane(kind)
            if not cue_kinds.shown(kind) or not band_top <= pos.y() < band_top + band_height:
                continue
            tracks = widget.title_lanes if kind == timeline_style.TITLE and len(widget.title_lanes) > 1 else {}
            number = next((number for number, (top, height) in tracks.items() if top <= pos.y() < top + height + 2), None)
            found = [item for item in session.SUBTITLE.segments
                     if cue_kinds.kind_of(item) == kind and (not tracks or cue_kinds.layer_of(item) == number)
                     and widget.box_rect(item).left() <= pos.x() < widget.box_rect(item).right()]
            if found:
                # The latest to start: an open-ended one under it is longer.
                return max(found, key=lambda item: item['start'])
            if tracks:
                # An empty stretch of a track of titles takes no subtitle.
                return False
        if cue_kinds.shown(cue_kinds.VIDEO):
            for number, (band_top, band_height) in getattr(widget, 'video_lanes', {}).items():
                if not band_top <= pos.y() < band_top + band_height:
                    continue
                found = [item for item in session.SUBTITLE.segments
                         if cue_kinds.kind_of(item) == cue_kinds.VIDEO and cue_kinds.layer_of(item) == number
                         and item['start'] <= position < item['end']]
                if found:
                    return max(found, key=lambda item: item['start'])
                # An empty stretch of a layer's lane takes no subtitle.
                return False
        if not cue_kinds.shown(cue_kinds.SUBTITLE):
            return False
        # Of those that overlap, the box in front there.
        cascade = widget.cascade()
        if cascade:
            found = [item for item in cue_kinds.subtitles(session.SUBTITLE.segments)
                     if id(item) in cascade and item['start'] <= position < item['end']]
            found = [item for item in found if (band := widget.subtitle_band(item, cascade))[0] <= pos.y() < sum(band)]
            if found:
                return max(found, key=lambda item: timeline_cascade.rank(item, cascade))
        lane = widget.subtitle_lane()
        if lane is not None and widget.subtitle_y <= pos.y() < widget.subtitle_y + widget.subtitle_height:
            track = int((pos.y() - widget.subtitle_y) / (widget.subtitle_height / len(session.SPEAKERS)))
            found = next((item for item in cue_kinds.subtitles(session.SUBTITLE.segments)
                          if lane(item) == track and item['start'] <= position < item['end']), False)
            if found:
                return found
        return subtitles.subtitle_under_current_position(position=position)

    def _subclip_track_geometry(widget, subtitle, cascade=None):
        """Vertical geometry of the dub band for `subtitle`. Returns
        (band_top, band_bottom) — the same y-range the paint code uses,
        per-speaker-track aware so hit-tests line up with the right row."""
        sub_top, track_h = widget.subtitle_band(subtitle, cascade)
        band_ratio = widget.clip_band_ratio()
        return (sub_top + track_h * (1.0 - band_ratio), sub_top + track_h)

    def _dub_subclip_at_position(widget, pos, edge_threshold_px=5):
        """Hit-test against the per-subclip rects. Returns a dict:
            {subtitle, dub, segment_index, segment, segment_t0, segment_t1,
             time_at_x, side}
        where `side` is one of 'left', 'right', or None. 'left'/'right'
        means the cursor is within `edge_threshold_px` of that edge —
        the caller decides whether to treat that as a trim or a body
        action. None means the cursor is inside the body but not on an
        edge.

        Returns None when no subclip is under the cursor."""
        from subtitld.modules import dub_clip
        if widget.width_proportion <= 0:
            return None
        time_at_x = pos.x() / widget.width_proportion
        cascade = widget.cascade()
        for subtitle in widget._dubbed_segments():
            if not subtitle.get('dubbing'):
                continue
            if session.SPEAKERS.get(subtitle.get('speaker', 'A'), {}).get('hidden'):
                continue
            band_top, band_bottom = widget._subclip_track_geometry(subtitle, cascade)
            # Slight Y slack so the rect stays grabbable at the
            # sub-pixel boundary.
            if not (band_top - 2 <= pos.y() <= band_bottom + 2) or widget._is_covered(subtitle, pos, cascade):
                continue
            dub = subtitle['dubbing'][0]
            for idx, (t0, t1, seg) in enumerate(dub_clip.iter_segment_ranges(dub)):
                sx0 = t0 * widget.width_proportion
                sx1 = t1 * widget.width_proportion
                if pos.x() < sx0 - edge_threshold_px:
                    continue
                if pos.x() > sx1 + edge_threshold_px:
                    continue
                side = None
                if abs(pos.x() - sx0) <= edge_threshold_px:
                    side = 'left'
                elif abs(pos.x() - sx1) <= edge_threshold_px:
                    side = 'right'
                return {
                    'subtitle': subtitle, 'dub': dub,
                    'segment_index': idx, 'segment': seg,
                    'segment_t0': t0, 'segment_t1': t1,
                    'time_at_x': time_at_x, 'side': side,
                }
        return None

    def _onset_timeline_pos(widget, seg_t0, seg_source_start, source_time):
        """Timeline seconds of a dub onset. A subclip maps its source
        region [start, end] 1:1 onto its timeline span (the playback rate
        is baked into the file), so an onset at `source_time` in the file
        lands at ``seg_t0 + (source_time - seg_source_start)``."""
        return seg_t0 + (source_time - seg_source_start)

    def _dub_onset_at_position(widget, pos, threshold_px=5):
        """Hit-test the per-dub-clip onset marks. Returns
            {subtitle, dub, segment_index, seg_path, source_time, timeline_pos}
        for the nearest mark within `threshold_px` of the cursor x (and
        inside the clip's dub band), or None. Only meaningful while the
        onset overlay is visible."""
        from subtitld.modules import dub_clip
        wpp = widget.width_proportion
        if wpp <= 0:
            return None
        best = None
        best_dx = threshold_px + 1
        cascade = widget.cascade()
        for subtitle in widget._dubbed_segments():
            if not subtitle.get('dubbing'):
                continue
            if session.SPEAKERS.get(subtitle.get('speaker', 'A'), {}).get('hidden'):
                continue
            band_top, band_bottom = widget._subclip_track_geometry(subtitle, cascade)
            if not (band_top - 2 <= pos.y() <= band_bottom + 2) or widget._is_covered(subtitle, pos, cascade):
                continue
            dub = subtitle['dubbing'][0]
            for idx, (t0, t1, seg) in enumerate(dub_clip.iter_segment_ranges(dub)):
                seg_path = seg.get('path')
                onsets = widget.dub_onsets.get(seg_path) if seg_path else None
                if onsets is None or len(onsets) == 0:
                    continue
                src_start = float(seg.get('start', 0.0))
                src_end = float(seg.get('end', 0.0))
                lo = int(np.searchsorted(onsets, src_start, side='left'))
                hi = int(np.searchsorted(onsets, src_end, side='right'))
                for j in range(lo, hi):
                    src_time = float(onsets[j])
                    onset_x = widget._onset_timeline_pos(t0, src_start, src_time) * wpp
                    dx = abs(pos.x() - onset_x)
                    if dx <= threshold_px and dx < best_dx:
                        best_dx = dx
                        best = {
                            'subtitle': subtitle, 'dub': dub,
                            'segment_index': idx, 'seg_path': seg_path,
                            'source_time': src_time,
                            'timeline_pos': widget._onset_timeline_pos(t0, src_start, src_time),
                        }
        return best

    def _selected_onset_pivot(widget, dub, segment_index):
        """If the currently-selected onset belongs to `dub`'s subclip at
        `segment_index`, return its CURRENT timeline position (seconds) —
        the pivot the stretch should scale around. Else None."""
        sel = widget.selected_onset
        if not sel:
            return None
        from subtitld.modules import dub_clip
        ranges = list(dub_clip.iter_segment_ranges(dub))
        if not (0 <= segment_index < len(ranges)):
            return None
        t0, _t1, seg = ranges[segment_index]
        if seg.get('path') != sel.get('seg_path'):
            return None
        if sel.get('subtitle') is not None and sel['subtitle'] is not widget._subtitle_for_dub(dub):
            return None
        src_start = float(seg.get('start', 0.0))
        src_end = float(seg.get('end', 0.0))
        st = float(sel.get('source_time', 0.0))
        # Only a pivot if the mark still falls within the played region.
        if not (src_start - 1e-6 <= st <= src_end + 1e-6):
            return None
        return widget._onset_timeline_pos(t0, src_start, st)

    def _subtitle_for_dub(widget, dub):
        for subtitle in session.SUBTITLE.segments:
            dubs = subtitle.get('dubbing') or []
            if dubs and dubs[0] is dub:
                return subtitle
        return None

    def _refresh_dub_after_edit(widget):
        """After a dub-subclip edit, push the new state to the audio
        engine and repaint the timeline."""
        widget.update()
        window = widget.window()
        preview = getattr(window, 'preview_panel_player', None)
        if preview is None:
            return
        device = getattr(preview, '_audio_device', None)
        if device is not None and hasattr(device, 'sync_subtitle_dubs'):
            device.sync_subtitle_dubs(session.SUBTITLE.segments)

    def _dub_subclip_stretch_handle_at_position(widget, pos, halo_px=4):
        """Hit-test the per-subclip stretch handle (bars icon at the
        top-right of each subclip rect). Returns
        {subtitle, dub, segment_index, segment, current_width} or None.

        Matches the geometry in `paintEvent`: a ~14px-wide × 14px-tall
        zone anchored at the subclip's top-right corner. `halo_px` widens
        the hit area beyond the visible bars so a steady cursor doesn't
        need pixel-perfect aim."""
        from subtitld.modules import dub_clip
        if widget.width_proportion <= 0:
            return None
        cascade = widget.cascade()
        for subtitle in widget._dubbed_segments():
            if not subtitle.get('dubbing'):
                continue
            if session.SPEAKERS.get(subtitle.get('speaker', 'A'), {}).get('hidden'):
                continue
            band_top, band_bottom = widget._subclip_track_geometry(subtitle, cascade)
            # The handle sits ~3px below the band top with a height of ~10px.
            handle_top = band_top + 3 - halo_px
            handle_bottom = band_top + 3 + 10 + halo_px
            if not (handle_top <= pos.y() <= handle_bottom) or widget._is_covered(subtitle, pos, cascade):
                continue
            dub = subtitle['dubbing'][0]
            for idx, (t0, t1, seg) in enumerate(dub_clip.iter_segment_ranges(dub)):
                sx0 = t0 * widget.width_proportion
                sx1 = t1 * widget.width_proportion
                if sx1 - sx0 < 30:
                    continue
                # Handle zone: ~14px from the right edge inward. Matches
                # the visible bars which span from (sx1 - 12) to (sx1 - 4).
                if (sx1 - 14 - halo_px) <= pos.x() <= (sx1 + halo_px):
                    return {
                        'subtitle': subtitle, 'dub': dub,
                        'segment_index': idx, 'segment': seg,
                        'current_width': sx1 - sx0,
                    }
        return None

    def _stretch_ratio_and_pivot(widget, dub, seg_idx, original_w, current_w,
                                 pivot_timeline):
        """Resolve the (new_dur / old_dur) ratio for a stretch release,
        plus the pivot to pass to `_apply_subclip_stretch`.

        Without a pivot: the plain left-anchored ratio `current_w /
        original_w`. With a pivot at timeline second P: the clip scales
        about P, so the ratio is measured from the pivot to the dragged
        right edge — `(new_right - P) / (old_right - P)`. Returns
        (ratio, pivot) or (None, None) if the geometry is degenerate."""
        from subtitld.modules import dub_clip
        wpp = widget.width_proportion
        fallback = (current_w / original_w, None) if original_w > 0 else (None, None)
        if pivot_timeline is None or wpp <= 0:
            return fallback
        ranges = list(dub_clip.iter_segment_ranges(dub))
        if not (0 <= seg_idx < len(ranges)):
            return fallback
        t0, t1, _seg = ranges[seg_idx]
        new_right_time = t0 + current_w / wpp
        denom = t1 - pivot_timeline
        if abs(denom) < 1e-6:
            # Pivot sits at (or past) the right edge — scaling about it is
            # undefined; fall back to a left-anchored stretch.
            return fallback
        ratio = (new_right_time - pivot_timeline) / denom
        if ratio <= 0:
            return (None, None)
        return (ratio, pivot_timeline)

    def _apply_subclip_stretch(widget, dub, segment_index, ratio, pivot_timeline=None):
        """Re-render a subclip at a new rate so it occupies `ratio` times
        its current timeline duration. `ratio > 1` slows the clip down
        (the file becomes longer, the user dragged the right edge out);
        `ratio < 1` speeds it up.

        `pivot_timeline` (seconds) is the fixed point the stretch scales
        around. When None (the default), the left edge stays put — the
        clip grows/shrinks rightward. When set (a selected plosive mark),
        the whole clip scales uniformly about that timeline position: both
        edges move proportionally away from it, and the mark stays put.
        We keep the mark fixed by moving the subclip's `offset` so its new
        left edge lands at ``pivot + (old_left - pivot) * ratio``.

        Uses `audio_stretch.stretch_by_rate` (host-side ffmpeg atempo).
        Never re-synthesizes via the TTS provider, even on dubs that
        were originally Edge-TTS generated — the user explicitly chose
        the per-subclip stretch UI, and ffmpeg is consistent across
        engines.

        Always stretches from the IMMUTABLE raw path (stored in
        `seg['raw_path']` once any stretch has been applied) so repeated
        stretches don't compound quality loss."""
        from pathlib import Path
        from subtitld.modules import audio_stretch, dub_clip
        # Materialise the segments list for legacy single-clip dubs
        # (those that still only have `dub['path']` and no `segments`
        # field). Without this the early-return on `not segments`
        # silently swallows every stretch on a freshly-loaded
        # un-edited dub. normalize_segments is main-thread-safe and
        # opens the source file once to fill `end` with a concrete
        # duration.
        segments = dub_clip.normalize_segments(dub)
        if not segments or not (0 <= segment_index < len(segments)):
            return
        seg = segments[segment_index]
        if seg.get('type', 'audio') != 'audio':
            return
        end = seg.get('end')
        if end is None:
            return
        old_start = float(seg.get('start', 0.0))
        old_end = float(end)
        old_offset = float(seg.get('offset', 0.0))
        if old_end <= old_start:
            return

        # `raw_path` is set on first stretch and preserved for all future
        # re-renders. The current `path` may already be a rate-rendered
        # cache file; raw is the master copy.
        raw_path = seg.get('raw_path') or seg.get('path')
        if not raw_path:
            return
        current_rate = int(seg.get('rate', 0) or 0)

        # current_factor = ratio of CURRENT file's playback speed to RAW.
        # rate_pct convention (subtitld UI units): factor = 1 + rate/100.
        # rate=0 → factor=1 (RAW). rate=+50 → factor=1.5 (1.5× faster, file
        # is 1/1.5 of raw duration).
        current_factor = 1.0 + current_rate / 100.0
        # User-facing `ratio` is new_timeline_dur / old_timeline_dur.
        # The CONTENT length (in raw seconds) is constant, so the new
        # file's factor relative to raw is current_factor / ratio.
        new_factor = current_factor / max(ratio, 1e-6)
        new_rate = int(round((new_factor - 1.0) * 100))
        # Clamp to audio_stretch's safe range. ±100 → factor in [0, 2];
        # going outside risks atempo chains that degrade quality.
        new_rate = max(-100, min(100, new_rate))

        try:
            new_path = audio_stretch.stretch_by_rate(Path(raw_path), new_rate)
        except Exception:
            return
        # Schema update: source coords for the same content shift by
        # current_factor / new_factor = ratio. So new_start = old_start
        # * ratio, new_end = old_end * ratio. Derivation:
        #   raw_start = old_start * current_factor
        #   new_start = raw_start / new_factor = old_start * ratio
        seg['raw_path'] = str(raw_path)
        seg['path'] = str(new_path)
        seg['rate'] = new_rate
        seg['start'] = old_start * ratio
        seg['end'] = old_end * ratio
        # Pivot: keep the selected mark's timeline position fixed by
        # moving the subclip's left edge to `pivot + (old_left - pivot) *
        # ratio`. Without a pivot, `offset` is untouched (left-edge
        # anchor). `offset` is a TIMELINE coordinate, so it is NOT scaled
        # the way `start`/`end` (source coords) are — see the addon
        # provider stretch for the same distinction.
        if pivot_timeline is not None:
            base = float(dub.get('start', 0.0))
            old_left = base + old_offset
            new_left = pivot_timeline + (old_left - pivot_timeline) * ratio
            seg['offset'] = new_left - base
        # Kick off the peaks worker for the new file immediately so the
        # waveform shows up as soon as ffmpeg's read-and-bucket pass
        # finishes — without this the next paint requests peaks on
        # demand, but the user sees a beat of "no waveform" while the
        # worker spins up. Idempotent (no-op if already cached or
        # in-flight).
        widget._request_dub_peaks(str(new_path))

    def _source_duration_for_path(widget, path):
        """File duration for a dub path — used as the upper bound when
        trimming a subclip's right edge. Cached via dub_peaks (already
        populated for every visible dub) so this is just a dict lookup
        in the hot path."""
        if not path:
            return None
        peaks = widget.dub_peaks.get(path)
        if peaks is not None:
            return float(peaks[2])
        return None

    def contextMenuEvent(widget, event):
        from PySide6.QtWidgets import QMenu
        from subtitld.modules import dub_clip, history
        hit = widget._dub_subclip_at_position(event.pos())
        if hit is None:
            widget._cue_menu(event)
            return
        menu = QMenu(widget)
        act_split = menu.addAction(_('timeline.dub.split_here'))

        def do_split():
            history.history_append()
            offset = hit['time_at_x'] - hit['segment_t0']
            if dub_clip.split_audio_segment(hit['dub'], hit['segment_index'], offset):
                session.set_unsaved()
                widget._refresh_dub_after_edit()

        act_split.triggered.connect(do_split)

        # Remove is enabled only when more than one subclip exists —
        # removing the last subclip would leave an empty take.
        if len(list(dub_clip.iter_segment_ranges(hit['dub']))) > 1:
            act_remove = menu.addAction(_('timeline.dub.remove_segment'))

            def do_remove():
                history.history_append()
                if dub_clip.remove_segment(hit['dub'], hit['segment_index']):
                    session.set_unsaved()
                    widget._refresh_dub_after_edit()

            act_remove.triggered.connect(do_remove)

        menu.exec(event.globalPos())
        event.accept()

    def _cue_menu(widget, event):
        """Right-click on the timeline away from a dub: a mark or a title
        there (modules.cue_kinds); a mark's category, for the one under
        the pointer."""
        from PySide6.QtWidgets import QMenu
        from subtitld.interface import playercontrols
        window = widget.window()
        position = max(0.0, event.pos().x() / widget.width_proportion)
        under = widget._subtitle_at(event.pos())
        menu = QMenu(widget)
        add_marks = menu.addMenu(_('timeline.add_mark_here'))
        for category_id in cue_kinds.categories():
            action = add_marks.addAction(cue_kinds.display_name(category_id, _))
            action.triggered.connect(lambda _checked=False, category_id=category_id:
                                     playercontrols.add_mark(window, position, category_id))
        menu.addAction(_('timeline.add_title_here')).triggered.connect(
            lambda: playercontrols.add_title(window, position))
        menu.addSeparator()
        if under:
            menu.addAction(_('timeline.copy')).triggered.connect(lambda: playercontrols.copy_cue(under))
        paste = menu.addAction(_('timeline.paste_here'))
        paste.setEnabled(playercontrols.copied_cue() is not None)
        paste.triggered.connect(lambda: playercontrols.paste_cue(window, position))
        if under and cue_kinds.kind_of(under) in cue_kinds.TEXT_KINDS:
            menu.addSeparator()
            playercontrols.add_turn_actions(menu, window, under)
        if motion_tracking.trackable(under):
            # Following something in the picture (interface.motion_tracking).
            menu.addSeparator()
            motion_tracking.add_actions(menu, widget, under)
        if review_marks.is_reviewed(under):
            menu.addSeparator()
            review_marks.add_menu(menu, window, under)
        if under and cue_kinds.kind_of(under) == cue_kinds.MARK:
            menu.addSeparator()
            categories = menu.addMenu(_('timeline.mark_category'))
            for category_id in cue_kinds.categories():
                action = categories.addAction(cue_kinds.display_name(category_id, _))
                action.setCheckable(True)
                action.setChecked(category_id == under.get('category'))
                action.triggered.connect(lambda _checked=False, category_id=category_id, mark=under:
                                         widget._set_mark_category(mark, category_id))
        menu.exec(event.globalPos())
        event.accept()

    def _set_mark_category(widget, mark, category_id):
        from subtitld.modules import history
        history.history_append(session.SUBTITLE.segments)
        mark['category'] = category_id
        session.CONFIG.setdefault('marks', {})['last_category'] = category_id
        session.set_unsaved()
        left_panel.update(widget.window())
        widget.update()

    def _dub_cache_signature(widget, path):
        """Content-aware key for a dub file's peaks/onset caches.

        Keying by the bare filename stem (the old behaviour) served stale
        data whenever two dub files shared a basename but differed in
        content — e.g. a "Save As" / copied project keeps the original
        dub uids, so its files live under a different project-hash extract
        dir but reuse the same ``<uid>.wav`` names. The global
        ``dub_<uid>_peaks.npy`` cache then drew the OTHER project's
        waveform while the engine played this project's actual audio.

        The signature mixes the absolute path (unique per project +
        subclip) with size + mtime (invalidates on any re-render), all
        from a single ``stat`` — no file read, so it's cheap enough for
        the paint-driven `_request_dub_peaks` call site."""
        try:
            st = os.stat(path)
            raw = f'{os.path.abspath(path)}|{st.st_size}|{st.st_mtime_ns}'
        except OSError:
            raw = os.path.abspath(path)
        return hashlib.md5(raw.encode('utf-8')).hexdigest()[:16]

    def _dub_cache_path(widget, path):
        cache_dir = os.path.join(session.PATH_SUBTITLD_USER_CACHE, 'waveform')
        os.makedirs(cache_dir, exist_ok=True)
        return os.path.join(cache_dir, f'dub_{widget._dub_cache_signature(path)}_peaks.npy')

    def _request_dub_peaks(widget, path):
        if path in widget.dub_peaks or path in widget.dub_workers:
            return
        cache_file = widget._dub_cache_path(path)
        if cache_file and os.path.exists(cache_file):
            peaks = waveform_cache.load_peaks(cache_file)
            if peaks is not None:
                widget.dub_peaks[path] = peaks
                return
        if not os.path.exists(path):
            return
        worker = DubPeaksWorker(path)
        worker.peaks_ready.connect(widget._on_dub_peaks_ready)
        worker.finished.connect(lambda: _release_worker(widget.dub_workers, path, widget.dub_peaks))
        widget.dub_workers[path] = worker
        worker.start()

    def _on_dub_peaks_ready(widget, path, mins, maxs, duration):
        widget.dub_peaks[path] = (mins, maxs, duration)
        cache_file = widget._dub_cache_path(path)
        if cache_file:
            try:
                waveform_cache.save_peaks(cache_file, mins, maxs, duration)
            except Exception:
                pass
        widget.update()

    def _onset_marker_pixmap(widget):
        """Pre-rendered onset glyph: a thin vertical line at x=0 plus an
        ellipse-shaped radial gradient centered at the left edge / mid
        height of the pixmap, fading outward. Cached per widget height —
        building a fresh gradient per onset was the per-paint hot path
        on dense speech audio.

        Ellipse trick: QRadialGradient is intrinsically circular, so we
        build a unit-radius circle on a non-uniformly scaled painter
        (x scaled by `width`, y scaled by `h/2`). The asymmetric scale
        stretches the circle into the desired ellipse without needing
        a custom QImage / per-pixel fill."""
        h = max(1, widget.height())
        look = timeline_style.current()
        cache = getattr(widget, '_onset_marker_pm_cache', None)
        if cache is not None and cache[1] == (h, look['onset_marker_svg']):
            return cache[0]
        base = look.color('onset_marker_color')
        shape, _width = timeline_shapes.natural_shape(widget, look['onset_marker_svg'], base, h)
        if shape is not None:
            # The look's own marker, as transparent as its colour, baked in.
            image, opacity = shape
            pm = QPixmap(image.size())
            pm.setDevicePixelRatio(image.devicePixelRatio())
            pm.fill(Qt.transparent)
            p = QPainter(pm)
            p.setOpacity(opacity)
            p.drawPixmap(0, 0, image)
            p.end()
            widget._onset_marker_pm_cache = (pm, (h, look['onset_marker_svg']))
            return pm
        line_color = QColor(base); line_color.setAlpha(85)
        # Both the line and the halo are kept subtle so they read as a
        # background guide rather than competing with the waveform /
        # subtitle text on top.
        grad_center = QColor(base); grad_center.setAlpha(28)
        grad_edge = QColor(base); grad_edge.setAlpha(0)
        width = 32
        pm = QPixmap(width, h)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)

        cy = h / 2.0
        p.save()
        p.translate(0.0, cy)
        # Asymmetric scale: 1 unit in x = `width` px, 1 unit in y = `cy`
        # px. After this transform the unit-radius circle below is drawn
        # as an ellipse with horizontal radius `width` and vertical
        # radius `cy`, centered at the (transformed) origin = pixmap
        # (0, h/2).
        p.scale(float(width), cy if cy > 0 else 1.0)
        grad = QRadialGradient(0.0, 0.0, 1.0)
        grad.setColorAt(0.0, grad_center)
        grad.setColorAt(1.0, grad_edge)
        # Fill the unit-half-square that covers the whole pixmap in
        # scaled coords: x in [0, 1], y in [-1, 1].
        p.fillRect(QRectF(0.0, -1.0, 1.0, 2.0), QBrush(grad))
        p.restore()

        # Vertical line on top of the gradient so the line stays sharp.
        p.fillRect(QRectF(0.0, 0.0, 1.0, float(h)), line_color)
        p.end()
        widget._onset_marker_pm_cache = (pm, (h, look['onset_marker_svg']))
        return pm

    def _dub_onsets_cache_path(widget, path):
        cache_dir = os.path.join(session.PATH_SUBTITLD_USER_CACHE, 'waveform')
        os.makedirs(cache_dir, exist_ok=True)
        return os.path.join(cache_dir, f'dub_{widget._dub_cache_signature(path)}_onsets.npy')

    def _request_dub_onsets(widget, path):
        if path in widget.dub_onsets or path in widget.dub_onset_workers:
            return
        cache_file = widget._dub_onsets_cache_path(path)
        if cache_file and os.path.exists(cache_file):
            try:
                widget.dub_onsets[path] = np.load(cache_file).astype(np.float32)
                return
            except Exception:
                pass
        if not os.path.exists(path):
            return
        worker = DubOnsetsWorker(path)
        worker.onsets_ready.connect(widget._on_dub_onsets_ready)
        worker.finished.connect(lambda: _release_worker(widget.dub_onset_workers, path, widget.dub_onsets))
        widget.dub_onset_workers[path] = worker
        worker.start()

    def _on_dub_onsets_ready(widget, path, onsets):
        widget.dub_onsets[path] = onsets
        cache_file = widget._dub_onsets_cache_path(path)
        if cache_file:
            try:
                np.save(cache_file, onsets)
            except Exception:
                pass
        widget.update()


def update_subtitles_panel_subtitle_selected(self):
    self.subtitles_panel_qlistwidget.update_content()
    left_panel.update(self)


CLIP_BAND_RATIO = 0.25           # of a subtitle's height, its audio clips' (clip_band_ratio)


# The waveform is drawn in tiles this wide, kept up to this many bytes.
WAVEFORM_TILE = 512
COVERED = 25                # px at its top that lie under the row of buttons above it (playercontrols)
RENDERING_HEIGHT = 1        # of the line over what is still being rendered for playback
WAVEFORM_TILES_BYTES = 32 * 1024 * 1024

_VERTICAL_ALIGNMENT = {'top': Qt.AlignTop, 'center': Qt.AlignVCenter, 'bottom': Qt.AlignBottom}
_LINE_STYLES = {'solid': Qt.SolidLine, 'dashed': Qt.DashLine, 'dotted': Qt.DotLine}


def _nearest_point(points, value, reach):
    """The point of the sorted `points` nearest `value`, if nearer than
    `reach`; else None."""
    index = bisect(points, value)
    near = [point for point in points[max(0, index - 1):index + 1] if abs(point - value) < reach]
    return min(near, key=lambda point: abs(point - value)) if near else None


def _moved_to_point(points, start, length, reach):
    """Where a cue `length` long, its start dragged to `start`, goes when
    either of its edges comes nearer a point than `reach`: the nearer of the
    two; else None."""
    found = []
    for edge in (0.0, length):
        point = _nearest_point(points, start + edge, reach)
        if point is not None:
            found.append(point - edge)
    return min(found, key=lambda moved: abs(moved - start)) if found else None


def _timed_split_halves(widget, subtitle):
    """A subtitle timed word by word is cut where the time is
    (subtitles.slice_subtitle): the smart split shows the words each side
    of its line as the cut will leave them."""
    if not timed_pieces(subtitle):
        return
    split = widget.is_smart_splicing
    at = split['position'] / widget.width_proportion - subtitle['start']
    halves = segment_text.cut(subtitle, at)
    if halves:
        split['left'][1], split['right'][1] = text_of(halves[0]), text_of(halves[1])
    elif at <= timed_pieces(subtitle)[0]['start']:
        split['left'][1], split['right'][1] = '', text_of(subtitle)
    else:
        split['left'][1], split['right'][1] = text_of(subtitle), ''


def _box_paint(widget, box):
    """What the timeline paints a kind's boxes with, made once a paint:
    in the order its paint loop takes them."""
    border_width = box['border_width']
    return (box.color('selected_fill_color'), box.color('fill_color'), box['fill_gradient'],
            box.color('selected_fill_gradient_color'), box.color('fill_gradient_color'),
            box['corner_radius'], box['gap'] / 2.0, border_width,
            QPen(box.color('border_color'), border_width) if border_width else Qt.NoPen,
            QPen(box.color('selected_border_color'), border_width) if border_width else Qt.NoPen,
            box['padding_x'], box['padding_y'], box['speaker_strip_height'], box.color('border_color'),
            box.color('text_color'), box.color('selected_text_color'), box.color('failed_check_text_color'),
            QPen(box.color('text_color'), 1), box.color('selected_text_color'), box.font,
            widget.subtitle_alignment | _VERTICAL_ALIGNMENT[box['text_vertical_alignment']] | Qt.TextWordWrap, box)


ANIMATION_TINT = QColor(255, 255, 255, 70)
ANIMATION_SHORT = QColor('#c8e0574f')


def _paint_animation_zones(painter, box_rect, radius, timing, length, pixels_per_second):
    """An animated cue's intro and outro over its box: each a fade from the
    box's end inward, as wide as it lasts. Where the cue is shorter than the
    two together, both in red."""
    intro, outro = timing
    short = length < intro + outro - 1e-6
    tint = ANIMATION_SHORT if short else ANIMATION_TINT
    clear = QColor(tint)
    clear.setAlpha(0)
    painter.save()
    clip = QPainterPath()
    clip.addRoundedRect(box_rect, radius, radius)
    painter.setClipPath(clip, Qt.IntersectClip)
    painter.setPen(Qt.NoPen)
    for width, from_left in ((intro * pixels_per_second, True), (outro * pixels_per_second, False)):
        width = min(width, box_rect.width())
        if width < 1:
            continue
        zone = QRectF(box_rect.left() if from_left else box_rect.right() - width, box_rect.top(), width,
                      box_rect.height())
        fade = QLinearGradient(zone.left(), 0, zone.right(), 0)
        fade.setColorAt(0, tint if from_left else clear)
        fade.setColorAt(1, clear if from_left else tint)
        painter.fillRect(zone, QBrush(fade))
    painter.restore()


def _category_fill(mark, look_fill, selected):
    """A mark's fill: its category's colour (modules.cue_kinds) at the
    look's opacity, lighter while it is selected."""
    color = QColor(cue_kinds.category(mark.get('category'))['color'])
    if selected:
        color = color.lighter(125)
    color.setAlphaF(color.alphaF() * look_fill.alphaF())
    return color


def _live_colors():
    """Border/fill for an in-progress cue: the ordinary subtitle palette, faded.

    Read from config rather than hardcoded so a retheme carries over. Deriving
    from `subtitle_border_color` / `subtitle_fill_color` also makes the
    provisional cue read as "a subtitle that isn't committed yet" rather than a
    different kind of object — the earlier yellow said "warning", which is the
    wrong idea for something working exactly as intended.
    """
    look = timeline_style.current()
    border = look.box().color('border_color')
    fill = look.box().color('fill_color')
    # Alphas chosen so the dashes stay legible over the track while the body
    # stays clearly lighter than a committed cue.
    accent = QColor(border)
    accent.setAlpha(200)
    pending_pen = QColor(border)
    pending_pen.setAlpha(110)
    body = QColor(fill)
    body.setAlpha(45)
    pending_body = QColor(fill)
    pending_body.setAlpha(30)
    return accent, body, pending_pen, pending_body


def live_take_tick(widget, live):
    """Fold newly-recorded buckets into the live strip and invalidate.

    Called ~15Hz from RecordController._live_tick, on the GUI thread.
    """
    wpp = float(getattr(widget, 'width_proportion', 0) or 0)
    if wpp <= 0:
        return
    buf = live.get('buffer')
    if buf is None:
        return

    # Only the buckets not yet folded in — O(new), never O(take).
    start, mins, maxs = buf.read_since(live.get('buckets_drawn', 0))
    if mins is not None and len(mins):
        live['buckets_drawn'] = start + len(mins)

    edge_x = live['end'] * wpp
    last_x = live.get('last_edge_x')
    live['last_edge_x'] = edge_x
    if last_x is None:
        widget.update()
        return

    # While playing, playercontrols already invalidates a full-height strip
    # around the playhead every 33ms: [min(old,new) - 96, max(old,new) + 8].
    # If our growth edge falls inside that, we schedule nothing at all.
    # The window is ASYMMETRIC because that invalidation is: 96px of pad to
    # the LEFT of the head, only 8px to the right.
    head_x = float(session.SUBTITLE.position or 0) * wpp
    strip = getattr(widget.window(), '_timeline_repaint_timer', None)
    if strip is not None and strip.isActive():
        delta = edge_x - head_x
        if -80.0 <= delta <= 4.0:
            return

    lo = int(min(last_x, edge_x)) - 4
    hi = int(max(last_x, edge_x)) + 4
    top = int(getattr(widget, 'subtitle_y', 0) or 0)
    height = int(getattr(widget, 'subtitle_height', widget.height()) or widget.height())
    widget.update(QRect(lo, max(0, top - 2), max(8, hi - lo), height + 4))


def _paint_live_take(widget, painter, live, target_rect):
    """Draw the in-progress take: provisional cue, band and live waveform."""
    wpp = float(getattr(widget, 'width_proportion', 0) or 0)
    if wpp <= 0:
        return
    base = float(live.get('base', 0.0))
    end = float(live.get('end', base))
    if end <= base:
        return
    x0 = base * wpp
    x1 = end * wpp
    if x1 - x0 < 2.0:
        x1 = x0 + 2.0

    accent, body, _pending_pen, _pending_body = _live_colors()
    # Transcript mode records only to produce text — there is no audio clip to
    # keep, so drawing a waveform advertises something the take will not leave
    # behind. Audio mode keeps it: there the waveform IS the deliverable.
    transcript = live.get('mode') == 'transcript'
    show_audio = not transcript

    top = float(getattr(widget, 'subtitle_y', 0) or 0)
    height = float(getattr(widget, 'subtitle_height', 30) or 30)

    # Transcript mode draws only the cue being spoken. Cut cues are real
    # subtitles already (painted by the segment loop), and silence is not a
    # cue, so there is no take-wide box to draw.
    cue_start = live.get('cue_start')
    cue_end = live.get('cue_end')
    if cue_start is not None and cue_end is not None and cue_end > cue_start:
        x0 = float(cue_start) * wpp
        x1 = float(cue_end) * wpp
    elif transcript:
        return

    if target_rect is not None:
        cue_rect = QRectF(target_rect)
    else:
        # No target subtitle: a provisional cue drawn where a real one would be.
        cue_rect = QRectF(x0, top, x1 - x0, height)
        painter.save()
        try:
            pen = QPen(accent, 1.5, Qt.DashLine)
            painter.setPen(pen)
            painter.setBrush(body)
            radius = timeline_style.current().box()['corner_radius']
            painter.drawRoundedRect(cue_rect, radius, radius, Qt.AbsoluteSize)
        finally:
            painter.restore()

    # The audio band sits in the bottom quarter of the cue, exactly where a
    # committed dub is drawn, so the handover at commit is invisible.
    #
    # Transcript mode skips it entirely: that take leaves no audio clip behind,
    # only text, so drawing a waveform would advertise an artefact the user is
    # never going to get.
    if show_audio:
        band = QRectF(x0,
                      cue_rect.top() + cue_rect.height() * (1.0 - CLIP_BAND_RATIO),
                      x1 - x0,
                      cue_rect.height() * CLIP_BAND_RATIO)
        buf = live.get('buffer')
        painter.save()
        try:
            painter.setClipRect(band.adjusted(-1, -1, 1, 1))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(26, 115, 168, 190))
            painter.drawRoundedRect(band, 2.0, 2.0, Qt.AbsoluteSize)

            if buf is not None:
                n = buf.bucket_count
                if n:
                    _, mins, maxs = buf.read_since(0)
                    if mins is not None and len(mins):
                        bucket_s = buf.bucket_seconds
                        cy = band.center().y()
                        half = band.height() * 0.5
                        peak = max(0.05, float(live.get('peak', 0.0)) or 0.05)
                        scale = half / peak
                        painter.setBrush(QColor(255, 255, 255, 210))
                        # One rect per pixel column, not per bucket: at low zoom
                        # many buckets share a column, at high zoom a column spans
                        # several pixels. Either way the cost tracks pixels shown.
                        step = max(1, int(round(1.0 / max(1e-6, bucket_s * wpp))))
                        for i in range(0, len(mins), step):
                            lo = float(mins[i:i + step].min())
                            hi = float(maxs[i:i + step].max())
                            cx = x0 + (i * bucket_s) * wpp
                            w = max(1.0, step * bucket_s * wpp)
                            top_y = cy - hi * scale
                            h = max(1.0, (hi - lo) * scale)
                            painter.drawRect(QRectF(cx, top_y, w, h))
        finally:
            painter.restore()

    # Leading edge marker, so the user can see it is live.
    painter.save()
    try:
        painter.setPen(QPen(accent, 1.5))
        painter.drawLine(QLineF(x1, cue_rect.top(), x1, cue_rect.bottom()))
    finally:
        painter.restore()


def load(self):
    self.timeline_scroll = TimelineScroll()

    self.timeline_widget = Timeline()
    self.timeline_widget.setObjectName('timeline_widget')
    self.timeline_widget.seek.connect(lambda pos: self.preview_panel_player.seek(pos))
    baker = getattr(getattr(self.preview_panel_player, '_video_layer_patches', None), 'baker', None)
    if baker is not None:
        baker.changed.connect(self.timeline_widget.rendering_changed)
    self.timeline_widget.subtitle_clicked.connect(lambda: update_subtitles_panel_subtitle_selected(self))

    # Disabled: this used to fire `self.timeline_widget.update()` per
    # QMediaPlayer position update (~30Hz). With ~hundreds of dub clips
    # each paint takes 30-60ms, holding the GIL and starving the audio
    # thread. The throttled `_timeline_repaint_timer` in playercontrols
    # already drives the periodic repaint at 4Hz; we don't need a second
    # connection here.
    # self.preview_panel_player.position_changed_signal.connect(lambda: self.timeline_widget.update())

    self.timeline_scroll.setWidget(self.timeline_widget)


def update_scrollbar(self, position=0):
    """Function to update scrollbar of timeline"""
    current_position_in_timeline_widget = ((session.SUBTITLE.position or 0) / session.VIDEO.get('duration', 0.01)) * self.timeline_widget.width()
    offset = 0

    if position == 'middle':
        if (self.timeline_widget.width() - (self.timeline_scroll.width() * .5)) > current_position_in_timeline_widget > self.timeline_scroll.width() * .5:
            offset = self.timeline_scroll.width() * .5
    elif isinstance(position, float):
        offset = self.timeline_scroll.width() * position
    elif isinstance(position, int):
        offset = position

    self.timeline_scroll.horizontalScrollBar().setValue(int(current_position_in_timeline_widget - offset))


def apply_repeat(self):
    """Repeat playback: each stretch of `playback_repeat_duration` seconds
    plays `playback_repeat_times` times, then the next one starts. The
    buffer holds a stretch per play left; past the end of one, the playhead
    goes back to its start, unless that was its last play. True when the
    buffer changed, so the timeline shows the stretch anew."""
    if not session.CONFIG.get('repeat_activated'):
        return False
    position = session.SUBTITLE.position or 0
    duration = session.CONFIG['playback_repeat_duration']
    times = session.CONFIG['playback_repeat_times']
    buffer = session.REPEAT_DURATION_BUFFER
    if not buffer:
        session.REPEAT_DURATION_BUFFER = [[position, position + duration] for _ in range(times)]
        return True
    start, end = buffer[0]
    if position <= end:
        return False
    del buffer[0]
    if buffer:
        self.preview_panel_player.set_position(start, keep_repeat=True)
    else:
        buffer.extend([end, end + duration] for _ in range(times))
    return True


def update(self):
    """Function to update timeline"""
    apply_repeat(self)

    if not self.preview_panel_player.is_paused() and self.timeline_widget.pan_x is None:
        current_position_in_timeline_widget = ((session.SUBTITLE.position or 0) * (self.timeline_widget.width() / session.VIDEO.get('duration', 0.01)))
        if session.CONFIG.get('timeline', {}).get('scrolling', 'page') == 'follow':
            update_scrollbar(self, position='middle')
        elif session.CONFIG.get('timeline', {}).get('scrolling', 'page') == 'page' and current_position_in_timeline_widget > self.timeline_scroll.width() + self.timeline_scroll.horizontalScrollBar().value():
            update_scrollbar(self)

    self.timeline_widget.update()



FAILED_COLOR = QColor('#e05050')


MASK_COLOR = QColor('#3fa6a0')


def _paint_mask(painter, rect, radius, cue, selected):
    """Masks (modules.video_layer_masks) hatched across their box; a picture
    layer that uses one has a small mask in its corner. While a mask or a
    layer that uses it is selected, the other is outlined too."""
    from subtitld.modules import video_layer_masks
    if rect.width() < 3:
        return
    segments = session.SUBTITLE.segments
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    if cue_kinds.is_mask(cue):
        clip = QPainterPath()
        clip.addRoundedRect(rect, radius, radius)
        painter.setClipPath(clip)
        hatch = QColor(MASK_COLOR)
        hatch.setAlpha(110)
        painter.setPen(QPen(hatch, 1.2))
        step = 6.0
        x = rect.left() - rect.height()
        while x < rect.right():
            painter.drawLine(QPointF(x, rect.bottom()), QPointF(x + rect.height(), rect.top()))
            x += step
        painter.setClipping(False)
        linked = isinstance(selected, dict) and selected is not cue and \
            video_layer_masks.mask_of(selected, segments) is cue
    else:
        mask = video_layer_masks.mask_of(cue, segments)
        if mask is not None and rect.width() > 18 and rect.height() > 10:
            glyph = QRectF(rect.right() - 13, rect.top() + 3, 10, 7)
            path = QPainterPath()
            path.addRect(glyph)
            path.addEllipse(glyph.adjusted(2, 1, -2, -1))
            path.setFillRule(Qt.OddEvenFill)
            painter.fillPath(path, MASK_COLOR)
        linked = mask is not None and selected is mask
    if linked:
        painter.setPen(QPen(MASK_COLOR, 2))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), radius, radius)
    painter.restore()


GUIDE_COLOR = QColor('#ffb02e')


def _paint_guide(painter, rect, radius, cue):
    """A guide (modules.guides): one dotted line along its box, left out
    where its track is lost."""
    from subtitld.modules import guides
    if rect.width() < 9 or rect.height() < 5 or not guides.is_guide(cue):
        return
    left, right = rect.left() + 4, rect.right() - 4
    # Along the middle of a lane too thin for a name, under the name of a taller one.
    y = rect.center().y() if rect.height() < 22 else rect.bottom() - 4.5
    found = guides.track_of(cue)
    length = float(cue['end']) - float(cue['start'])
    stretches = [(left, right)]
    if found and length > 0 and any(sample[5] <= 0 for sample in found['samples']):
        stretches, start, last = [], None, None
        for sample in found['samples']:
            x = left + (right - left) * min(1.0, max(0.0, sample[0] / length))
            if sample[5] <= 0:
                if start is not None and last > start:
                    stretches.append((start, last))
                start = None
                continue
            start = x if start is None else start
            last = x
        if start is not None and last > start:
            stretches.append((start, last))
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    pen = QPen(GUIDE_COLOR, 2.0)
    pen.setCapStyle(Qt.RoundCap)
    pen.setDashPattern([0.01, 2.5])     # round dots, 5 px apart
    painter.setPen(pen)
    for start, end in stretches:
        painter.drawLine(QPointF(start, y), QPointF(end, y))
    painter.restore()


_PLAIN_BOX_PASS = ((None, 1.0),)
# A video layer's box where its render is not made yet: fainter than a made
# one, and still plain to see with the pale fill of a box that is not selected.
UNMADE_OPACITY = 0.6


def _drawn_by_preview(cue):
    """Whether the preview draws a video layer from its settings (Fill,
    Shapes, Image, a Video whose file is here): seen whether its render is
    made or not."""
    return not cue_kinds.is_mask(cue) and (video_layer_builtin.live(cue) or video_layer_builtin.timed(cue))


def _video_box_passes(rect, cue):
    """How a video layer's box is drawn, [(clip or None, opacity)]: whole
    once the preview shows all of it (made, or with no render to wait for);
    otherwise faint (UNMADE_OPACITY), and while its render is made filling up
    from the left as a progress bar, opaque as far as the work has come
    (reading the picture included, so a little ahead of the frames that are
    finished; an add-on need not tell those)."""
    state = video_layer_render.shown_state(cue)
    if state in (video_layer_render.READY, video_layer_render.NO_EFFECT) or _drawn_by_preview(cue):
        return _PLAIN_BOX_PASS
    done = 0.0
    if state == video_layer_render.MAKING:
        job = video_layer_render.job_for(cue)
        # A glimpse is one frame, not a stretch from its start.
        if job is not None and job.glimpse is None:
            done = min(1.0, max(0.0, float(job.value)))
    whole = rect.adjusted(-2, -2, 2, 2)
    split = rect.left() + rect.width() * done if done > 0 else whole.left()
    passes = [(QRectF(split, whole.top(), whole.right() - split, whole.height()), UNMADE_OPACITY)]
    if done > 0:
        passes.append((QRectF(whole.left(), whole.top(), split - whole.left(), whole.height()), 1.0))
    return passes


def _paint_video_state(painter, rect, cue):
    """A red line along the bottom of a video layer's box whose render could
    not be made. (One that is being made fills its box: _video_box_passes.)"""
    if rect.width() < 4 or video_layer_render.shown_state(cue) != video_layer_render.FAILED:
        return
    painter.fillRect(QRectF(rect.left() + 1, rect.bottom() - 2.5, rect.width() - 2, 2), FAILED_COLOR)
