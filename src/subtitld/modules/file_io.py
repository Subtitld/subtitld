import os
import contextlib
import codecs
import copy
import math
import locale
import re
import hashlib
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile
import time
import uuid
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as xml_escape
from docx import Document
import datetime

from PySide6.QtWidgets import QFileDialog
from PySide6.QtCore import Qt, QThread, Signal, QByteArray, QBuffer, QIODevice
from PySide6.QtGui import QImage, QPixmap

from subtitld.modules import ass
from subtitld.modules import canvas
from subtitld.modules import chapters
from subtitld.modules import cue_kinds
from subtitld.modules import glossary
from subtitld.modules import title_themes
from subtitld.modules import themes
from subtitld.modules import avid_subcap
from subtitld.modules import ayato
from subtitld.modules import bdn
from subtitld.modules import caption_vendors
from subtitld.modules import cavena890
from subtitld.modules import cheetahcap
from subtitld.modules import collab_state
from subtitld.modules import documents
from subtitld.modules import cue_ids
from subtitld.modules import dcp
from subtitld.modules import detx
from subtitld.modules import dvd_scripts
from subtitld.modules import dvdsup
from subtitld.modules import ebustl
from subtitld.modules import eztitles
from subtitld.modules import edl
from subtitld.modules import hls
from subtitld.modules import isobmff_text
from subtitld.modules import fcpxml
from subtitld.modules import generic_text
from subtitld.modules import timecode
from subtitld.modules import export_options
from subtitld.modules import json_subtitles
from subtitld.modules import json_dialects
from subtitld.modules import cdg
from subtitld.modules import kar
from subtitld.modules import karaoke
from subtitld.modules import kbp
from subtitld.modules import kate
from subtitld.modules import lambdacap
from subtitld.modules import layouts
from subtitld.modules import aeneas
from subtitld.modules import annotation
from subtitld.modules import audacity
from subtitld.modules import legacy
from subtitld.modules import lrc
from subtitld.modules import markers
from subtitld.modules import mcc
from subtitld.modules import microdvd
from subtitld.modules import mxf
from subtitld.modules import pac
from subtitld.modules import pgs
from subtitld.modules import picture_indexes
from subtitld.modules import plaintext
from subtitld.modules import project_export
from subtitld.modules import sami
from subtitld.modules import sbv
from subtitld.modules import segment
from subtitld.modules import softni
from subtitld.modules import spot
from subtitld.modules import scc
from subtitld.modules import srt
from subtitld.modules import subtitle_styles
from subtitld.modules import swift
from subtitld.modules import teletext
from subtitld.modules import tsb4
from subtitld.modules import session
from subtitld.modules import ttml
from subtitld.modules import textst
from subtitld.modules import tmx
from subtitld.modules import transcripts
from subtitld.modules import ttxt
from subtitld.modules import waveform
from subtitld.modules import webvtt
from subtitld.modules import xml_dialects
from subtitld.modules import youtube_timedtext
from subtitld.modules import usf
from subtitld.modules.video_link import web_link
from subtitld.modules import ultrastar
from subtitld.modules import utils
from subtitld.modules import video_subtitles
from subtitld.modules import vobsub
from subtitld.modules import xmltree


class CorruptedProjectFileError(Exception):
    """Raised by `process_subtitles_file` when the USFX zip on disk is
    structurally damaged (Bad CRC, truncated, missing required members).
    The UI catches this to show a friendly dialog instead of crashing."""


class PictureSubtitlesError(CorruptedProjectFileError):
    """Raised by `process_subtitles_file` for a file whose subtitles are
    pictures (a VobSub's .idx or .sub, a PGS .sup, a DVD's bare .sup, a CD+G .cdg, a BDN's
    PNGs, a picture index's images, a TTML file in IMSC's Image Profile with pictures it gives no
    words for, DCP subtitles with <Image>s, an Ogg Kate stream's bitmaps), not text: nothing is wrong
    with it, but only an OCR add-on can make text of it (picture_ocr).
    `path` is the file,
    `kind` 'vobsub', 'pgs', 'dvdsup', 'bdn', 'imsc', 'dcp', 'cdg', 'kate', or a key
    of picture_indexes.FORMATS in lower case ('scenaristbmp', 'son', 'dost',
    'spumux', 'timedimages', 'fcpimage', 'rhozet', and the read-only 'seimagehtml')."""

    def __init__(self, path, kind='vobsub'):
        super().__init__(path)
        self.path = path
        self.kind = kind
# `signals.SIGNALS` MUST be imported at module-load time, NOT lazily
# from inside the background extractor's `run()`. SIGNALS is a QObject
# singleton; its thread affinity is whichever thread imports the module
# first. If the worker thread is the first importer, the QObject is
# parented to a QThread that exits shortly afterwards — and every later
# `emit()` from the main thread silently goes to a dead receiver,
# breaking the progress bar, the Save-button gate, and the per-dub
# `usfx_member_ready` repaints. Importing here forces creation on the
# main thread the first time file_io is loaded (during app startup).
from subtitld.modules.signals import SIGNALS


def _safe_asset_name(name):
    safe = ''.join(c if c.isalnum() or c in '-_.' else '_' for c in str(name))
    return safe or 'unnamed'


# Speaker thumbnails only render at ~64 px in the speakers panel. Original
# captures from `preview_panel._apply_face_selection` were the full face
# crop at video resolution — easily 400×400+ for HD source. A project with
# 30 speakers at 600×600 ARGB is ~40 MB held resident for nothing; at 4K
# face crops it can balloon past 200 MB. Cap on load so old projects
# benefit without touching their files. Kept in sync with the cap in
# `interface/preview_panel.py`.
SPEAKER_IMAGE_MAX_DIM = 256


def _downscale_speaker_image(qimg):
    if qimg is None or qimg.isNull():
        return qimg
    if max(qimg.width(), qimg.height()) <= SPEAKER_IMAGE_MAX_DIM:
        return qimg
    return qimg.scaled(
        SPEAKER_IMAGE_MAX_DIM, SPEAKER_IMAGE_MAX_DIM,
        Qt.KeepAspectRatio, Qt.SmoothTransformation,
    )


def _usfx_extract_dir(usfx_path):
    project_hash = hashlib.md5(os.path.abspath(usfx_path).encode('utf-8')).hexdigest()
    path = os.path.join(session.PATH_SUBTITLD_USER_CACHE, 'usfx', project_hash)
    os.makedirs(path, exist_ok=True)
    return path


def _path_inside(base, relative):
    """`relative` joined onto `base` and normalised, or None when the
    result would land outside `base`. Paths in a project (dub and subclip
    paths in subtitles.usf, member names in the zip) come from the file,
    so a crafted one could say `../../somewhere/file.wav` and have the
    audio engine read, or the extractor write, anywhere.

    The check compares realpaths, so `..`, a drive letter and a symlink
    are all resolved first; the path returned keeps `base` as given, not
    its realpath, because the audio engine matches a dub's path to the
    one the background extractor announces by plain string equality, and
    both are built here."""
    joined = os.path.normpath(os.path.join(base, relative))
    root = os.path.realpath(base)
    try:
        if os.path.commonpath([root, os.path.realpath(joined)]) == root:
            return joined
    except ValueError:
        # Another drive on Windows: certainly not inside.
        pass
    return None


def _fsync(fd):
    """Push what was written to `fd` past the OS cache onto the disk.
    On macOS fsync() stops at the drive's own cache; F_FULLFSYNC goes all
    the way, and falls back to fsync() where the filesystem refuses it."""
    if sys.platform == 'darwin':
        try:
            import fcntl
            fcntl.fcntl(fd, fcntl.F_FULLFSYNC)
            return
        except (ImportError, AttributeError, OSError):
            pass
    os.fsync(fd)


def _fsync_file(path):
    """Flush `path`'s bytes to disk before it is renamed over a project:
    without it a power loss right after the rename can leave a zero-length
    or truncated file on some filesystems. Opened for writing because
    Windows only flushes handles that can write."""
    with open(path, 'r+b') as fh:
        _fsync(fh.fileno())


def _fsync_dir(path):
    """Flush the directory entry a rename just changed, so the new name
    survives a power loss too. POSIX only: Windows can't open a directory
    with os.open. Best-effort — by now
    the file is in place, and a filesystem that can't sync a directory
    (some network mounts) shouldn't turn a good save into a failed one."""
    if os.name == 'nt':
        return
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        _fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


# The fonts and pictures a project carries (session.SUBTITLE.attachments,
# from an ASS script's [Fonts] and [Graphics]): in a USFX, each a member of
# its own under assets/attachments/, and in the manifest an <attachment>
# naming its kind, the name it had and its member. Read from the zip as the
# project opens: they are small, and the next save needs them.
USFX_ATTACHMENTS = 'assets/attachments/'
_ATTACHMENT_KINDS = ('fonts', 'graphics')
# More than any font a subtitle file carries: a crafted project's member is
# not read whole into memory.
_ATTACHMENT_MAX = 64 * 1024 * 1024


def _usfx_attachment_members(attachments):
    """{member: (kind, name, bytes)} for a project's attachments."""
    members = {}
    for kind in _ATTACHMENT_KINDS:
        for index, (name, data) in enumerate(sorted(((attachments or {}).get(kind) or {}).items())):
            if data:
                members[f'{USFX_ATTACHMENTS}{kind}/{index}_{_safe_asset_name(name)}'] = (kind, str(name), bytes(data))
    return members


def _usfx_attachments(zf, names):
    """The attachments a USFX's manifest lists, from its open zip `zf`."""
    if 'manifest.xml' not in names:
        return {}
    try:
        manifest = xmltree.parse(zf.read('manifest.xml'))
    except Exception:
        return {}
    found = {}
    for tag in manifest.find_all('attachment'):
        kind, name, member = tag.get('kind'), tag.get('name') or '', tag.get('path') or ''
        if kind not in _ATTACHMENT_KINDS or not name or not member.startswith(USFX_ATTACHMENTS) \
                or member not in names or zf.getinfo(member).file_size > _ATTACHMENT_MAX:
            continue
        found.setdefault(kind, {})[name] = zf.read(member)
    return found


# The theme files a project draws with (modules.themes): in a USFX, each a
# member of its own under assets/themes/, its id the name. Read from the zip
# as the project opens, and kept by Subtitld while it is open, never
# installed.
USFX_THEMES = 'assets/themes/'


def _usfx_themes(zf, names):
    """{member: bytes} of the theme files a USFX carries, from its open zip `zf`."""
    return {name: zf.read(name) for name in names
            if name.startswith(USFX_THEMES) and name.endswith(themes.EXTENSION) and '/' not in name[len(USFX_THEMES):]
            and zf.getinfo(name).file_size <= themes.MAX_BYTES}


def _is_phase1_usfx_member(name):
    """Return True for zip members that must be on disk before the
    production screen can render. Everything else streams in via
    `_USFXBackgroundExtractor` while the UI is already responsive.

    Phase 1 covers:
      * `subtitles.usf` / `manifest.xml` / a bare-root `.usf` —
        parsed synchronously to populate the segment list, speakers,
        and video pointer the production screen needs to render.
      * `assets/speakers/*` — speaker thumbnails. Total payload is
        small (< 5 MB even on 30-speaker projects) and the
        downstream decode/downscale already runs off the main thread
        via `_SpeakerImageLoader`. Keeping them in Phase 1 means the
        speakers panel populates within the same paint as the
        timeline, without a visible "speakers are blank for a second"
        flash.

    Phase 2 (handled by `_USFXBackgroundExtractor`):
      * `assets/dubs/*` — TTS dub WAVs. Historically the biggest cost
        on big projects (hundreds of MB across hundreds of subtitles);
        moving these off the main thread is the single largest perceived
        win. The audio engine tolerates missing dub paths and the
        timeline paints a hatched placeholder until each file lands.
      * `assets/waveform.npy` — main timeline peaks cache.
      * `assets/audio/*.flac` — audio-separation stems.
      * `assets/video/*` — bundled source video, handled upstream by
        `peek_usfx_video()`.
    """
    if not name or name.endswith('/'):
        return False
    if name == 'subtitles.usf' or name == 'manifest.xml':
        return True
    if name.startswith('assets/speakers/'):
        return True
    # Tolerate `.usf` at the zip root with an unusual filename.
    if '/' not in name and name.lower().endswith('.usf'):
        return True
    return False


class _USFXBackgroundExtractor(QThread):
    """Stream the deferred USFX members to their target paths after the
    production screen is already visible. Phase 1 extracts only what's
    needed for first paint (subtitles.usf, manifest.xml, speaker thumbs);
    this thread handles the rest in the background:

      * `assets/dubs/<uid>.<fmt>` → `<extract_dir>/assets/dubs/<uid>.<fmt>`
        — the per-subtitle TTS WAVs. On a project with hundreds of dubs
        this is the single biggest item by total bytes; deferring it is
        what makes the production screen show up "instantly" on big
        projects.
      * `assets/waveform.npy` → `<cache>/waveform/<key>_waveform.npy`
      * `assets/audio/<kind>.flac` → `<audiosep>/<key>_<kind>.flac`

    If a downstream feature (audio separation, zoom-out, dub playback) is
    invoked before this finishes, the affected code paths fall back to
    silence or a hatched placeholder — no user-visible error. Writes are
    atomic via `.tmp` + `os.replace`, so a crash mid-extract leaves clean
    state, not a half-written cache.

    There used to be a global progress signal driving a thin bar at the
    bottom of the window; it was removed because the per-dub
    `usfx_member_ready` repaints already give the user concrete visual
    feedback (the matching clip un-hatches the instant its bytes land,
    far more legible than an abstract percent). The per-instance
    `progress` signal is kept for tests that want to assert the chunked
    loop actually iterates through to 100%.

    Per-member completion (`usfx_member_ready`) lets the timeline repaint
    each dub clip and the audio engine preload it the instant its file
    lands — no need to wait for the whole batch.
    """
    # Per-instance progress signal — observable by tests for chunked
    # iteration verification. No production listener; the UI relies on
    # `usfx_member_ready` for visual feedback instead.
    progress = Signal(int)

    # 1 MiB chunks balance "few progress emits" against responsiveness
    # for the 50–500 MB items typical here.
    _CHUNK = 1 << 20

    def __init__(self, usfx_path, cache_key, extract_dir=None, parent=None):
        super().__init__(parent)
        self._usfx_path = usfx_path
        self._cache_key = cache_key
        # extract_dir is required for dub coverage; legacy callers that
        # only wanted the waveform/FLAC streaming still work without it
        # (dubs are simply skipped from the work list).
        self._extract_dir = extract_dir
        self._extracted_bytes = 0
        self._total_bytes = 0
        self._last_pct = -1

    def _emit_progress(self):
        if self._total_bytes <= 0:
            return
        pct = int(self._extracted_bytes * 100 / self._total_bytes)
        if pct == self._last_pct:
            return
        self._last_pct = pct
        # Per-instance signal only — the hub variant is gone with the
        # progress bar. Best-effort: never let a test-only signal raise
        # into the extractor's hot loop.
        try:
            self.progress.emit(pct)
        except Exception:
            pass

    def _emit_member_ready(self, arcname, target_path):
        """Tell listeners (timeline, audio engine) that `arcname` is now
        on disk at `target_path`. Best-effort — never raises."""
        try:
            SIGNALS.usfx_member_ready.emit(arcname, target_path)
        except Exception:
            pass

    def _stream(self, zf, arcname, target_path, file_size):
        # Reuse the cache only when the on-disk file is byte-for-byte the
        # same size as the archived member. A pure existence check served
        # STALE assets after a crash: autosave overwrites the original
        # .usfx in place, but its extract dir (keyed by the unchanged
        # path) still held the pre-edit dub — so we'd play the old audio
        # while the waveform/peaks were recomputed from the new file. The
        # extracted file is a raw copy, so its size equals the member's
        # uncompressed size exactly; any difference means a different
        # version and forces a re-extract (which also bumps mtime, so the
        # content-aware peaks/onset caches refresh in lockstep).
        if os.path.exists(target_path) and os.path.getsize(target_path) == file_size:
            # Skip but still account the bytes — otherwise the percent
            # never reaches 100 when a cache already exists.
            self._extracted_bytes += file_size
            self._emit_progress()
            # The file is already there — listeners that connected late
            # still need to know it's available.
            self._emit_member_ready(arcname, target_path)
            return
        os.makedirs(os.path.dirname(target_path), exist_ok=True)
        tmp = target_path + '.tmp'
        try:
            with zf.open(arcname) as src, open(tmp, 'wb') as dst:
                while True:
                    if self.isInterruptionRequested():
                        # Subtitld is quitting: drop the partial file
                        # below; the next open extracts it again.
                        raise InterruptedError
                    chunk = src.read(self._CHUNK)
                    if not chunk:
                        break
                    dst.write(chunk)
                    self._extracted_bytes += len(chunk)
                    self._emit_progress()
            # No fsync here, unlike `save_file`: this is a cache of the
            # .usfx, and a file a power loss leaves empty or short fails
            # the size check above on the next open and is extracted
            # again. A sync per dub cost ~8 ms each on NVMe (2.3 s for
            # 300 dubs, against 0.03 s without), all of it before the
            # Save button unlocks.
            os.replace(tmp, target_path)
        except Exception:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            # Don't emit member_ready if the rename never landed —
            # downstream listeners would try to read a path that doesn't
            # exist (the audio engine tolerates it but the timeline's
            # peaks worker would just bounce off `os.path.exists`).
            return
        self._emit_member_ready(arcname, target_path)

    def _heavy_targets(self, names):
        """Yield (arcname, target_path) for each zip member this thread
        is responsible for. Called twice: once to sum total bytes for the
        progress denominator, then again during the actual extract.

        Order matters for perceived speed: dubs first so playback can
        start as early as possible; waveform next so the main timeline
        peak band fills in; FLAC stems last because nothing immediate
        depends on them (audio separation is a deliberate user action).
        """
        if self._extract_dir:
            # zipfile.namelist() returns members in archive order; filter
            # to the dubs directory. Skip directory entries (trailing /).
            for name in sorted(names):
                if not name.startswith('assets/dubs/') or name.endswith('/'):
                    continue
                # Map directly: arcname `assets/dubs/uid.wav` lands at
                # `<extract_dir>/assets/dubs/uid.wav` — same path the
                # main-thread USFX parse stored in `dub['path']`, built
                # by the same helper. Member names come from the file,
                # and unlike `zf.extract` this write doesn't clean them:
                # one that climbs out of the extract dir is skipped.
                target = _path_inside(self._extract_dir, name)
                if target:
                    yield name, target
        if 'assets/waveform.npy' in names:
            target = os.path.join(
                session.PATH_SUBTITLD_USER_CACHE, 'waveform',
                f'{self._cache_key}_waveform.npy',
            )
            yield 'assets/waveform.npy', target
        for kind in ('original', 'vocals', 'background'):
            arc = f'assets/audio/{kind}.flac'
            if arc in names:
                target = os.path.join(
                    session.PATH_SUBTITLD_DATA_AUDIOSEPARATION,
                    f'{self._cache_key}_{kind}.flac',
                )
                yield arc, target

    def run(self):
        # `cache_key` is required for the FLAC/waveform targets; the dub
        # branch only needs `extract_dir`. If we have neither, nothing to
        # do — but bail only if BOTH are missing so dub-only zips still
        # work.
        if not os.path.isfile(self._usfx_path):
            return
        if not self._cache_key and not self._extract_dir:
            return
        try:
            with zipfile.ZipFile(self._usfx_path, 'r') as zf:
                names = set(zf.namelist())
                # First pass: sum uncompressed bytes across the members
                # we'll actually handle, so progress is a true percent.
                pairs = list(self._heavy_targets(names))
                for arc, _target in pairs:
                    try:
                        self._total_bytes += zf.getinfo(arc).file_size
                    except KeyError:
                        pass
                if self._total_bytes <= 0:
                    return
                # Second pass: stream each member with progress per chunk.
                for arc, target in pairs:
                    if self.isInterruptionRequested():
                        return
                    try:
                        size = zf.getinfo(arc).file_size
                    except KeyError:
                        size = 0
                    self._stream(zf, arc, target, size)
                # If we skipped everything (all caches already present),
                # the first byte accounting in _stream already emitted
                # the final 100%. If for some reason _emit_progress
                # didn't fire 100, force it now.
                if self._last_pct < 100:
                    self._extracted_bytes = self._total_bytes
                    self._emit_progress()
        except Exception:
            # Background pre-cache is best-effort; any failure just means
            # the affected feature will recompute on demand later.
            pass


def _start_speaker_image_loader(items):
    """Spawn a `_SpeakerImageLoader` for `items` if there is any work to
    do, and park the reference on `session` so the QThread isn't GC'd
    mid-run. A subsequent project open replaces it; the prior thread
    either finishes naturally or is gracefully orphaned (its writes go
    into `session.SPEAKERS` regardless of which project is loaded — but
    since `session.SPEAKERS` is reset on each open, stale writes from a
    previous load would be no-ops for absent names)."""
    if not items or _quitting:
        return
    loader = _SpeakerImageLoader(items)
    session.SPEAKER_IMAGE_LOAD = loader
    _track_background_loader(loader)
    loader.start()


# Every project-open loader started and not yet seen finished, the ones a
# later open replaced on `session` included, so `stop_background_loaders`
# can wait for each and none is garbage-collected mid-run.
_background_loaders = []
# Set by `stop_background_loaders`: events still run after aboutToQuit, and
# a loader started then would outlive the wait.
_quitting = False


def _track_background_loader(thread):
    _background_loaders[:] = [t for t in _background_loaders if not t.isFinished()]
    _background_loaders.append(thread)


def stop_background_loaders(milliseconds=5000):
    """Subtitld is quitting: ask the project-open loaders (the USFX
    asset extractor, the speaker thumbnail decoder) to stop, and wait for
    them. A QThread destroyed while still running aborts the process
    ("QThread: Destroyed while thread '' is still running"), which is what
    closing Subtitld right after opening a big project did. Both check for
    the request between chunks/thumbnails, so the wait is short; it is
    bounded all the same so a stuck read can't hang the quit. Saves are
    waited for in full: one cut short would lose the user's work."""
    global _quitting
    _quitting = True
    for thread in _background_loaders:
        thread.requestInterruption()
    deadline = time.monotonic() + milliseconds / 1000
    for thread in list(_background_loaders):
        thread.wait(max(0, int((deadline - time.monotonic()) * 1000)))
    _background_loaders[:] = [t for t in _background_loaders if not t.isFinished()]
    wait_for_save_threads()


class _SpeakerImageLoader(QThread):
    """Decode + downscale speaker thumbnails off the main thread.

    QImage is a value class and its `loadFromData` / `load` / `scaled`
    methods are reentrant — safe to call on a non-GUI thread. Doing the
    work here removes ~10–50 ms per speaker (HD face crops at 4K source)
    from the main-thread USF/USFX load.

    Each item is a `(speaker_name, image_bytes_or_None, fallback_path_or_None)`
    tuple. The first non-empty source that decodes wins. Results are
    published via `signals.SIGNALS.speaker_image_ready` and written into
    `session.SPEAKERS[name]['image']` from this thread — dict mutation in
    CPython is GIL-protected, and the UI re-renders on the queued signal
    delivery (i.e., after the write has landed).
    """
    def __init__(self, items, parent=None):
        super().__init__(parent)
        # Copy so the caller can keep mutating the original.
        self._items = list(items)

    def run(self):
        # SIGNALS comes from the module-level import — see the long note
        # at the top of file_io.py. The previous lazy import here was
        # the bug that broke `speaker_image_ready` deliveries.
        for name, image_bytes, fallback_path in self._items:
            if self.isInterruptionRequested():
                return
            qimg = None
            try:
                if image_bytes:
                    qi = QImage()
                    if qi.loadFromData(image_bytes):
                        qimg = _downscale_speaker_image(qi)
                elif fallback_path and os.path.isfile(fallback_path):
                    qi = QImage()
                    if qi.load(fallback_path):
                        qimg = _downscale_speaker_image(qi)
            except Exception:
                qimg = None
            if qimg is None or qimg.isNull():
                continue
            # Write into the session dict from the worker — atomic per
            # CPython's GIL — then signal the UI to redraw. The receive
            # slot is on the main thread, so Qt queues the delivery; by
            # the time it fires, the dict already reflects the new image.
            try:
                bucket = session.SPEAKERS.setdefault(name, {})
                bucket['image'] = qimg
            except Exception:
                continue
            try:
                SIGNALS.speaker_image_ready.emit(name)
            except Exception:
                pass


USFX_OPTION_DEFAULTS = {
    'include_speaker_images': True,
    'include_waveform_cache': False,
    'include_original_audio': False,
    'include_processed_audio': False,
    'include_original_video': False,
    'include_themes': False,
}


def _get_usfx_options():
    """Merge stored defaults with fallback values."""
    stored = {}
    if isinstance(session.CONFIG, dict):
        stored = session.CONFIG.get('default_values', {}).get('usfx_options') or {}
    return {**USFX_OPTION_DEFAULTS, **stored}

from subtitld.interface.translation import _


class ThreadGenerateHashOfVideo(QThread):
    """Thread to hash the video file"""
    response = Signal(list)
    filepath = ''

    def run(self):
        if self.filepath and os.path.isfile(self.filepath):
            md5_object = hashlib.md5()
            block_size = 128 * md5_object.block_size
            with open(self.filepath, 'rb') as file_object:
                chunk = file_object.read(block_size)
                while chunk:
                    if self.isInterruptionRequested():
                        return
                    md5_object.update(chunk)
                    chunk = file_object.read(block_size)

            md5_hash = md5_object.hexdigest()

            self.response.emit([self.filepath, md5_hash])


def _known_language(tag):
    """Subtitld's code ('pt-br') for a language a file names ('pt-BR',
    'pt_BR', 'fr', or ISO 639-2's 'fre'), or '' when it names none Subtitld
    knows. A language alone is its main country's ('fr-fr'), English the
    United States'."""
    tag = (tag or '').strip().lower().replace('_', '-')
    known = list(session.LANGUAGE_DICT_LIST.values())
    if not tag:
        return ''
    if tag in known:
        return tag
    primary = tag.split('-')[0]
    primary = usf.FROM_ISO639_2.get(primary, primary) if len(primary) == 3 else primary
    for candidate in ('en-us' if primary == 'en' else '', f'{primary}-{primary}'):
        if candidate in known:
            return candidate
    return next((code for code in known if code.split('-')[0] == primary), '')


def _is_kate(path):
    """Whether the Ogg file at `path` holds a Kate stream, by its bytes."""
    try:
        with open(path, 'rb') as ogg_file:
            return kate.is_kate(ogg_file.read(65536))
    except OSError:
        return False


def _youtube_xml(path):
    """Whether the XML file at `path` is YouTube's timed text, by its root."""
    try:
        for _event, element in ET.iterparse(path, events=('start',)):
            return youtube_timedtext.kind(element) is not None
    except ET.ParseError:
        return False
    return False


def _is_ebu_stl(path):
    """Whether the .stl at `path` is EBU STL and not Spruce's text script."""
    try:
        with open(path, 'rb') as stl_file:
            return ebustl.is_stl(stl_file.read(ebustl.GSI_SIZE))
    except OSError:
        return False


def _xml_dialect(path):
    """Which of modules.xml_dialects' dialects the XML file at `path` is, or ''."""
    try:
        return xml_dialects.looks_like(_text_of(path))
    except (OSError, ValueError):
        return ''


def _is_lambda_cap(path):
    """Whether the .cap at `path` is Lambda's text and not Cheetah's binary."""
    try:
        with open(path, 'rb') as cap_file:
            return lambdacap.is_lambda(cap_file.read(256))
    except OSError:
        return False


def _cap_vendor(path):
    """'NCI' or 'CAPMAKER' for a .cap of either house's, by its bytes, else
    None (Cheetah's, Lambda's)."""
    try:
        with open(path, 'rb') as cap_file:
            return caption_vendors.looks_like_cap(cap_file.read(4096))
    except OSError:
        return None


def _vendor_fps():
    """The rate to count a vendor format's frames at: the video's, else 25."""
    return float(session.VIDEO.get('framerate') or 0) or 25.0


def _text_of(path):
    """The text of a subtitle file, decoded as SRT's bytes are."""
    with open(path, 'rb') as subtitle_file:
        return srt.decode(subtitle_file.read())


def _spruce_stl(path):
    """Whether a .stl holds Spruce's text script instead of EBU STL.

    A .stl that is neither — a 3D model, which is what most .stl files in
    the world are — goes to the EBU reader all the same, so the error the
    user sees says what the file is not.
    """
    if _is_ebu_stl(path):
        return False
    try:
        return legacy.kind(_text_of(path)) == 'spruce'
    except OSError:
        return False


def _open_script(path, fmt):
    """The subtitles in a DVD authoring script (modules.dvd_scripts) read as
    `fmt`, at its rate or the video's; its rate, drop-frame, layout, header
    and UTF-16 (DVD Studio Pro's own) kept to save it again as it was."""
    with open(path, 'rb') as script_file:
        data = script_file.read()
    segments_list, settings = dvd_scripts.parse(srt.decode(data), fmt, session.VIDEO.get('framerate'))
    kept = dict(fps=settings['fps'], timecode='drop' if settings['drop'] else 'non-drop',
                script_layout=settings['layout'], script_header=settings['header'])
    if data[:2] in (b'\xff\xfe', b'\xfe\xff'):
        kept['encoding'] = 'utf-16'
    session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, **kept)
    return segments_list


def _language_like_project(tag):
    """Subtitld's code for a language a file names (a code, as "pt" or
    "en_us", or a name, as Whisper keeps "English"), the project's own when
    it is the same language ("pt" in a "pt-br" project), or '' for none."""
    tag = str(tag or '').strip()
    if not tag:
        return ''
    if not re.fullmatch(r'[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{2,8})*', tag):
        named = next((code for name, code in session.LANGUAGE_DICT_LIST.items()
                      if name.split(' (')[0].lower() == tag.lower()), '')
        tag = named.split('-')[0] if named else ''
    code = _known_language(tag)
    project = str(session.SUBTITLE.language or '')
    if code and project.split('-')[0] == code.split('-')[0] and '-' not in tag.replace('_', '-'):
        return project
    return code


def _usf_language(code, name=''):
    """Subtitld's code for a USF language: by the name the element holds
    ("Portuguese (Brazil)"), else by its code, Subtitld's or ISO 639-2's;
    else the code as written."""
    by_name = session.LANGUAGE_DICT_LIST.get((name or '').strip())
    if by_name:
        return by_name
    return _known_language(code) or (code or '').strip()


def _plain_text_segments(text):
    """The Import panel's reading of plain text: a subtitle a line, as
    written, five seconds each, one after the other. Blank lines are
    left out."""
    lines = (line.strip() for line in text.splitlines())
    return [{'start': index * 5.0, 'end': index * 5.0 + 5.0, 'text': line}
            for index, line in enumerate(line for line in lines if line)]


def _open_layout(path, layout):
    """The subtitles in the file at `path`, read as the layout `layout`
    (modules.layouts); frames at the video's rate, else 25, kept as the
    export's rate to save it again so."""
    fps = session.VIDEO.get('framerate')
    try:
        segments_list = layouts.read_file(path, layout, fps)
    except (ValueError, IndexError, KeyError) as error:
        raise CorruptedProjectFileError(f'{layout.name}: {error}') from error
    if layout.frames:
        session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, fps=float(fps or 25.0))
    for segment in segments_list:
        segment.setdefault('speaker', 'A')
    return segments_list, layout.id


def _open_txt(path):
    """The subtitles in a .txt and the format they were in, asked in order:

    1. the named formats that write .txt, each sure of its own: UltraStar,
       Avid SubCap, Softel Swift, the DVD authoring scripts (Encore, DVD
       Architect, Scenarist, DVD Producer, Avid DVD), Audacity's labels,
       then the player era's (VPlayer, TMPlayer, MPL2, Captions 32, Oresme,
       DVDSS, QTtext ...);
    2. the shapes of the nameless ones (modules.generic_text): times and
       text on a line, times over text, frames, a table, JSON; an SRT,
       WebVTT or MicroDVD saved as .txt is read by its own reader there;
    3. plain text, read as the Import panel reads it.

    The order matters: a later step would read an earlier step's file,
    worse (Avid SubCap's lines as DVDSS, any of them as generic times).
    """
    text = _text_of(path)
    fps = session.VIDEO.get('framerate')
    if ultrastar.kind(text):
        # An UltraStar song: its syllables as karaoke codes, its notes'
        # pitches on the subtitles, its title and artist as metadata and
        # the rest of its headers (BPM, GAP, the audio...) beside them,
        # so it is written back as it was; its language the project's.
        try:
            segments_list, song, headers = ultrastar.parse(text)
        except ValueError as error:
            raise CorruptedProjectFileError(str(error)) from error
        session.SUBTITLE.metadata = dict(song, ultrastar=headers)
        code = _language_like_project(dict(headers).get('LANGUAGE'))
        if code:
            session.SUBTITLE.language = code
        return segments_list, 'ULTRASTAR'
    if avid_subcap.is_subcap(text):
        # Avid SubCap, which Media Composer writes as .txt: its times in
        # frames, at the video's rate (drop-frame when the file is); the
        # rate, the drop-frame and the hour it counts from kept to save
        # it again as it was. Its timecode lines would read as DVDSS.
        segments_list, subcap_settings = avid_subcap.read(path, fps)
        session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, fps=subcap_settings['fps'],
                                         timecode='drop' if subcap_settings['drop'] else 'non-drop',
                                         timeline_start=subcap_settings['start'])
        return segments_list, 'AVID'
    if swift.looks_like(text):
        # Softel Swift's text export, in one of its three layouts.
        segments_list, swift_settings = swift.parse_text(text, fps)
        session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, fps=swift_settings['fps'])
        return segments_list, {'duration': 'SWIFTTEXT', 'number': 'SWIFTNUMBERS',
                               'number-duration': 'SWIFTNUMBERSDURATION'}[swift_settings['layout']]
    found = dvd_scripts.kind(text, 'txt')
    if found:
        # The DVD authoring tools' scripts, told apart (and from DVDSS,
        # whose lines Encore's look like) by their layouts.
        return _open_script(path, found), dvd_scripts.SESSION_IDS[found]
    if audacity.looks_like(text):
        # Audacity's labels: tab-parted seconds and a text, nothing else.
        try:
            return audacity.read(path), 'AUDACITY'
        except ValueError as error:
            raise CorruptedProjectFileError(str(error)) from error
    found = legacy.kind(text)
    if found:
        # VPlayer, TMPlayer and their kin wrote .txt.
        return legacy.parse(text, found, fps), legacy.SESSION_IDS[found]
    found = layouts.sniff_text(text, 'txt', 'last')
    if found:
        # A layout told only by its shape (modules.layouts), before the
        # shapes of nobody's format.
        return _open_layout(path, found)
    detected = generic_text.detect(text, fps)
    if detected:
        # Nobody's format, in a shape it can be read in. Read only, so it
        # is saved as SRT; an SRT or a WebVTT found here as itself.
        return [dict(segment) for segment in detected.segments], \
            'VTT' if detected.shape == generic_text.WEBVTT else 'SRT'
    # Plain text: a transcript, a script, notes.
    return (_plain_text_segments(text) if text.strip() else []), 'TXT'


def _word_limits():
    """The length the quality check asks of a subtitle, for files of words
    grouped into subtitles (modules.json_subtitles.from_words)."""
    from subtitld.modules.quality_check import presets as quality_presets
    return quality_presets.limits()


def _transcript_opened(segments_list, language=None):
    """A transcript's speakers listed for the project and kept as its
    speakers when saved again ('voice'), translations by Subtitld's
    language codes, its language the project's."""
    named = False
    for segment in segments_list:
        if segment.get('translations'):
            segment['translations'] = {_language_like_project(tag) or tag.lower(): text
                                       for tag, text in segment['translations'].items()}
        if segment.get('speaker'):
            named = True
            session.SPEAKERS.setdefault(segment['speaker'], {'image': None})
        segment.setdefault('speaker', 'A')
    if named:
        session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, speakers='voice')
    code = _language_like_project(language)
    if code:
        session.SUBTITLE.language = code


def _edit_rate(fps):
    """(numerator, denominator) of a frame rate: 24000/1001 for 23.976,
    30000/1001 for 29.97 and 60000/1001 for 59.94, as video has them."""
    fps = float(fps or 24)
    for nominal in (24, 30, 48, 60):
        if abs(fps - nominal * 1000 / 1001) < 0.01:
            return (nominal * 1000, 1001)
    return (int(round(fps)), 1)


def _not_read_message(path):
    """Why a file of a kind Subtitld does not read cannot be opened. Praat
    saves many kinds of object as the same "ooTextFile" text (a PitchTier,
    a PointProcess, a KlattGrid...), and only a TextGrid holds labels to
    read as subtitles."""
    try:
        with open(path, 'rb') as unknown_file:
            head = srt.decode(unknown_file.read(256))
    except (OSError, ValueError):
        head = ''
    praat = re.match(r'File type = "ooTextFile[^"]*"\s+Object class = "([^"\s]+)', head)
    if praat and praat.group(1) != 'TextGrid':
        return (f'This is a Praat {praat.group(1)}, which holds no text. Subtitld reads Praat\'s TextGrid: '
                'make one in Praat (Annotate, To TextGrid...) and save it with "Save as text file".')
    extension = os.path.splitext(path)[1]
    # An extension some readers take only by what the file holds (an Ogg
    # with Kate in it, a .son index of pictures).
    known = {ext.lower() for listed in (session.LIST_OF_SUPPORTED_SUBTITLE_EXTENSIONS, session.LIST_OF_PICTURE_SUBTITLE_EXTENSIONS,
                                        session.LIST_OF_READ_ONLY_SUBTITLE_EXTENSIONS)
             for kind in listed.values() for ext in kind['extensions']}
    if extension[1:].lower() in known:
        return f'This {extension} file holds no subtitles Subtitld can read.'
    return f'Subtitld does not read {extension} files.' if extension else 'Subtitld does not read this file.'


def process_subtitles_file(subtitle_file=False, subtitle_format='SRT'):
    """Definition to process subtitle file. It returns a dict with the subtitles."""
    segments_list = []
    # Only a USFX can be a shared project (modules.collab_state).
    collab_state.opening(None)
    # Only USF and USFX files remember a subtitld.cc origin; any other file starts without one.
    session.SUBTITLE.origin = None
    # What a file says about itself belongs to that file: the one opened
    # before must not lend its title to the next.
    session.SUBTITLE.metadata = None
    session.SUBTITLE.mark_categories = None
    # And where its video was downloaded from: a file that says none leaves
    # it to the video (interface/startscreen.load_productionscreen).
    session.SUBTITLE.video_url = None
    # And the canvas an audio file is shown with: a file that has none gets
    # the audio file's own (modules.canvas).
    session.SUBTITLE.canvas = None
    # And the subtitle theme it is drawn with: a file that names none is
    # drawn with the app's (modules.subtitle_styles).
    session.SUBTITLE.theme = None
    # And what it is quality-checked by: the app's presets, for a file
    # that names none (modules.quality_check.presets).
    session.SUBTITLE.quality = None
    # And its review settings (modules.review).
    session.SUBTITLE.review_settings = None
    # And the glossaries it uses (modules.glossary).
    session.SUBTITLE.glossaries = None
    # So are the fonts and pictures it carries (an ASS script's [Fonts] and
    # [Graphics], a USFX's assets/attachments/).
    session.SUBTITLE.attachments = None
    # And the theme files it carries (a USFX's assets/themes/).
    themes.carry({})

    # Final Cut Pro's bundle is a folder with the document in it.
    if subtitle_file and os.path.isdir(subtitle_file) and subtitle_file.lower().rstrip('/\\').endswith('.fcpxmld'):
        subtitle_file = subtitle_file.rstrip('/\\')
    first_layout = layouts.detect(subtitle_file, 'first') if subtitle_file and os.path.isfile(subtitle_file) else None
    if subtitle_file and (os.path.isfile(subtitle_file) or (os.path.isdir(subtitle_file) and subtitle_file.lower().endswith('.fcpxmld'))):
        if first_layout:
            # A layout sure of its own (modules.layouts): its marks are
            # its alone, so it is asked before the readers below.
            segments_list, subtitle_format = _open_layout(subtitle_file, first_layout)

        elif subtitle_file.lower().endswith(('.srt')):
            segments_list = srt.read(subtitle_file)
            if not segments_list:
                # MicroDVD saved as .srt, as players and FFmpeg read it by
                # its lines: no SRT timing in it, "{start}{end}" lines.
                with open(subtitle_file, 'rb') as srt_file:
                    data = srt_file.read()
                if microdvd.kind(data) == 'microdvd' and microdvd.parse(srt.decode(data))[0]:
                    subtitle_format = 'SUB'
                    segments_list, declared = microdvd.parse(srt.decode(data), session.VIDEO.get('framerate'))
                    if declared:
                        session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, fps=declared)

        elif subtitle_file.lower().endswith(('.vtt', '.webvtt')):
            subtitle_format = 'VTT'
            segments_list = webvtt.read(subtitle_file)
            session.SUBTITLE.video_url = webvtt.read_video_link(subtitle_file)
            # Its cues numbered, as SRT's are: numbered again when saved.
            if webvtt.numbered(_text_of(subtitle_file)):
                session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, vtt_layout='numbered')

        elif subtitle_file.lower().endswith('.m3u8'):
            # HLS: the WebVTT segments a playlist lists, as one file again;
            # the rendition's language for the project's, its segments'
            # length and timestamp map kept to save it again as it was.
            subtitle_format = 'HLS'
            try:
                segments_list, hls_settings = hls.read(subtitle_file, language=session.SUBTITLE.language)
            except (ValueError, OSError) as error:
                raise CorruptedProjectFileError(str(error)) from error
            if _known_language(hls_settings['language']):
                session.SUBTITLE.language = _known_language(hls_settings['language'])
            session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, mpegts=hls_settings.get('mpegts', 0),
                                             segment_duration=hls_settings['segment_duration'])

        elif subtitle_file.lower().endswith(('.cmft', '.mpd')):
            # WebVTT or TTML in fragmented MP4, in a CMAF track file or the
            # segments a DASH manifest names: what it carries, in which
            # profile, and its segments' length kept to save it again.
            subtitle_format = 'DASH' if subtitle_file.lower().endswith('.mpd') else 'CMFT'
            try:
                segments_list, mp4_settings = isobmff_text.read(subtitle_file, language=session.SUBTITLE.language)
            except (ValueError, OSError) as error:
                raise CorruptedProjectFileError(str(error)) from error
            if _known_language(mp4_settings['language']):
                session.SUBTITLE.language = _known_language(mp4_settings['language'])
            carriage = 'wvtt' if mp4_settings['codec'] == 'wvtt' else mp4_settings['profile'] or 'imsc1.1'
            session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, mp4_text=carriage,
                                             segment_duration=mp4_settings['segment_duration'] or isobmff_text.SEGMENT_DURATION)

        elif subtitle_file.lower().endswith('.ismt'):
            # Smooth Streaming's text track: TTML in PIFF fragments; its
            # language and fragments' length kept to save it again.
            subtitle_format = 'ISMT'
            try:
                segments_list, mp4_settings = isobmff_text.read(subtitle_file, language=session.SUBTITLE.language)
            except (ValueError, OSError) as error:
                raise CorruptedProjectFileError(str(error)) from error
            if _known_language(mp4_settings['language']):
                session.SUBTITLE.language = _known_language(mp4_settings['language'])
            session.FORMAT['options'] = dict(session.FORMAT.get('options') or {},
                                             segment_duration=mp4_settings['segment_duration'] or isobmff_text.SEGMENT_DURATION)

        elif subtitle_file.lower().endswith('.lrc'):
            # Lyrics: word stamps as karaoke codes, the ID tags (title,
            # artist, album ...) as metadata to write back.
            subtitle_format = 'LRC'
            try:
                segments_list, lrc_metadata = lrc.read(subtitle_file)
            except ValueError as error:
                raise CorruptedProjectFileError(str(error)) from error
            if lrc_metadata:
                session.SUBTITLE.metadata = lrc_metadata
            # Thousandths, or no ending moments, and Walaoke's parts: saved
            # again the same way.
            with open(subtitle_file, 'rb') as lrc_file:
                lrc_options = {'lrc_times': lrc.dialect(srt.decode(lrc_file.read()))}
            if any(segment.get('speaker') for segment in segments_list):
                lrc_options['speakers'] = 'voice'
            session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, **lrc_options)

        elif subtitle_file.lower().endswith(('.kar', '.mid', '.midi')):
            # Karaoke MIDI: a line a subtitle, its syllables as karaoke codes,
            # the title and artist (and the other @ headers) as metadata; the
            # file's path kept, so saving it again keeps its music. A .mid
            # whose words are lyric events (XF's among them) is saved as one.
            subtitle_format = 'KAR'
            try:
                segments_list, kar_metadata = kar.read(subtitle_file)
                with open(subtitle_file, 'rb') as midi_file:
                    if not subtitle_file.lower().endswith('.kar') and kar.words_kind(midi_file.read()) != 'kar':
                        subtitle_format = 'MIDI'
            except ValueError as error:
                raise CorruptedProjectFileError(str(error)) from error
            if kar_metadata:
                session.SUBTITLE.metadata = kar_metadata
            session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, kar_source=os.path.abspath(subtitle_file))

        elif subtitle_file.lower().endswith('.kbp'):
            # Karaoke Builder Studio: a line a subtitle, its syllables as
            # karaoke codes, a page's first line marked; the title, the
            # artist and the template kept to be written back.
            subtitle_format = 'KBP'
            try:
                segments_list, kbp_metadata = kbp.read(subtitle_file)
            except ValueError as error:
                raise CorruptedProjectFileError(str(error)) from error
            session.SUBTITLE.metadata = kbp_metadata

        elif subtitle_file.lower().endswith(('.ogg', '.oga', '.ogv')) and _is_kate(subtitle_file):
            # Ogg Kate: the first Kate stream of the file, its language for
            # the project's and its category kept for a save as Kate.
            subtitle_format = 'KATE'
            try:
                segments_list, kate_info = kate.read(subtitle_file)
            except ValueError as error:
                raise CorruptedProjectFileError(str(error)) from error
            if _known_language(kate_info['language']):
                session.SUBTITLE.language = _known_language(kate_info['language'])
            if kate_info['category']:
                session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, kate_category=kate_info['category'])
            # Pictures (as kateenc makes of a DVD's): for an OCR add-on.
            with open(subtitle_file, 'rb') as kate_file:
                if kate.has_bitmaps(kate_file.read()):
                    raise PictureSubtitlesError(subtitle_file, 'kate')

        elif subtitle_file.lower().endswith(('.srv3', '.ytt', '.srv1')) or (
                subtitle_file.lower().endswith('.xml') and _youtube_xml(subtitle_file)):
            # YouTube's timed text: srv3 (styles and places), or srv1.
            subtitle_format = 'XML'
            try:
                segments_list = youtube_timedtext.read(subtitle_file)
            except ET.ParseError as error:
                line, column = error.position
                raise CorruptedProjectFileError(f'Line {line}, column {column + 1}: {error}') from error
            except ValueError as error:
                raise CorruptedProjectFileError(str(error)) from error

        elif subtitle_file.lower().endswith('.xml') and legacy.kind(_text_of(subtitle_file)) == 'texml':
            # QuickTime's XML for the timed text of a 3GPP track: a
            # sample a subtitle, and no start times anywhere in it.
            subtitle_format = 'TEXML'
            try:
                segments_list = legacy.parse(_text_of(subtitle_file), 'texml')
            except ValueError as error:
                raise CorruptedProjectFileError(str(error)) from error

        elif subtitle_file.lower().endswith('.xml') and legacy.kind(_text_of(subtitle_file)) == 'captionate':
            # Captionate's XML, from the Flash era: its own root element,
            # and nothing a TTML reader would make sense of.
            subtitle_format = 'CAPTIONATE'
            try:
                segments_list = legacy.parse(_text_of(subtitle_file), 'captionate')
            except ValueError as error:
                raise CorruptedProjectFileError(str(error)) from error
            # Its times written again as it wrote them.
            if re.search(r'<timeformat>\s*hh:mm:ss:ff', _text_of(subtitle_file), re.I):
                session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, captionate_times='clock')

        elif subtitle_file.lower().endswith(('.fcpxml', '.fcpxmld')):
            # Final Cut Pro's captions (its titles, where it has none): the
            # first language the subtitles', the others their translations,
            # as SAMI's are; the sequence's frame rate, drop-frame and start
            # kept to save it again as it was.
            subtitle_format = 'FCPXML'
            try:
                segments_list, fcp_settings = fcpxml.read(subtitle_file)
            except (OSError, ValueError) as error:
                raise CorruptedProjectFileError(str(error)) from error
            codes = {tag: _known_language(tag) or tag.lower() for tag in fcp_settings['languages']}
            if fcp_settings['languages'] and _known_language(fcp_settings['languages'][0]):
                session.SUBTITLE.language = _known_language(fcp_settings['languages'][0])
            for segment in segments_list:
                if 'translations' in segment:
                    segment['translations'] = {codes[tag]: text for tag, text in segment['translations'].items()}
            session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, timeline_start=fcp_settings['start'],
                                             fcpxml_layout=fcp_settings.get('layout', 'captions'),
                                             timecode='drop' if fcp_settings['drop'] else 'non-drop',
                                             **({'fps': fcp_settings['fps']} if fcp_settings['fps'] else {}))

        elif subtitle_file.lower().endswith('.xml') and dcp.is_dcp(subtitle_file):
            # A cinema's subtitles, Interop's or SMPTE's: kept in the same
            # generation, at a SMPTE reel's frame rate, for the next save;
            # its language the project's, its title what it says of itself.
            subtitle_format = 'DCP'
            try:
                segments_list, dcp_settings = dcp.read(subtitle_file)
            except ValueError as error:
                raise CorruptedProjectFileError(str(error)) from error
            kept = {'dcp_standard': dcp_settings['standard']}
            if dcp_settings['standard'] == dcp.SMPTE:
                kept['dcp_smpte'] = dcp_settings.get('generation', '2010')
            if dcp_settings['fps'] in dcp.RATES:
                kept['dcp_fps'] = dcp_settings['fps']
            session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, **kept)
            language = _language_like_project(dcp_settings['language'])
            if language:
                session.SUBTITLE.language = language
            if dcp_settings['metadata']:
                session.SUBTITLE.metadata = dcp_settings['metadata']
            # Subtitles that are pictures are for an OCR add-on, as a disc's are.
            if dcp.has_images(subtitle_file):
                raise PictureSubtitlesError(subtitle_file, 'dcp')

        elif subtitle_file.lower().endswith('.xml') and bdn.is_bdn(subtitle_file):
            # A Blu-ray's subtitles as they are authored: PNGs beside the
            # XML, and no words anywhere, so an OCR add-on reads them. Its
            # frame rate kept for the next save as BDN.
            subtitle_format = 'BDN'
            try:
                graphics, bdn_settings = bdn.read(subtitle_file)
            except ValueError as error:
                raise CorruptedProjectFileError(str(error)) from error
            session.FORMAT['options'] = dict(session.FORMAT.get('options') or {},
                                             bdn_fps=bdn.rate_for(bdn_settings['fps']))
            if bdn_settings['title']:
                session.SUBTITLE.metadata = {'title': bdn_settings['title']}
            segments_list = []
            if graphics:
                raise PictureSubtitlesError(subtitle_file, 'bdn')

        elif subtitle_file.lower().endswith(('.xml', '.csv')) and markers.kind(_text_of(subtitle_file)):
            # An editor's markers as subtitles: EDIUS's list (CSV, or the XML
            # of its version 4) and Premiere's CSV; the rate, EDIUS's
            # version and units kept to save it again as it was.
            found = markers.kind(_text_of(subtitle_file))
            subtitle_format = 'PREMIERE' if found == 'premiere' else 'EDIUS'
            try:
                segments_list, marker_settings = markers.parse(_text_of(subtitle_file), session.VIDEO.get('framerate'))
            except ValueError as error:
                raise CorruptedProjectFileError(str(error)) from error
            kept = {'fps': marker_settings['fps'], 'marker_units': marker_settings['units']}
            if marker_settings['version']:
                kept['marker_version'] = marker_settings['version']
            if found == 'premiere':
                kept['timecode'] = 'drop' if marker_settings['drop'] else 'non-drop'
            session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, **kept)

        elif subtitle_file.lower().endswith(('.csv', '.tsv')):
            # Any other table of times and text (modules.generic_text):
            # Subtitle Edit's Csv to Csv5 and Tsv, Audition's markers as
            # Subtitld exports them, a spreadsheet's. Read only.
            detected = generic_text.detect(_text_of(subtitle_file), session.VIDEO.get('framerate'),
                                           extension=subtitle_file.lower().rsplit('.', 1)[1])
            if detected is None:
                raise CorruptedProjectFileError("Not a marker list (neither EDIUS's nor Premiere's header is there), "
                                                'nor columns of times and text Subtitld can read')
            subtitle_format = 'TABLE'
            segments_list = [dict(segment) for segment in detected.segments]
            # A speaker column (Audition's description, Nuendo's character)
            # names speakers the project lists.
            for segment in segments_list:
                if segment.get('speaker'):
                    session.SPEAKERS.setdefault(segment['speaker'], {'image': None})

        elif subtitle_file.lower().endswith('.xml') and picture_indexes.kind(subtitle_file):
            # spumux's, Timed Images', Final Cut Pro's and Rhozet's lists of
            # pictures: for an OCR add-on, as a BDN's are.
            raise PictureSubtitlesError(subtitle_file, picture_indexes.kind(subtitle_file).lower())

        elif subtitle_file.lower().endswith('.eztxml') or (
                subtitle_file.lower().endswith('.xml') and eztitles.looks_like(_text_of(subtitle_file)[:4096])):
            # EZTitles' XML project: its times in its time code standard,
            # kept to save it again at the same rate.
            subtitle_format = 'EZTXML'
            try:
                segments_list, ezt_settings = eztitles.read(subtitle_file)
            except ValueError as error:
                raise CorruptedProjectFileError(str(error)) from error
            session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, fps=ezt_settings['fps'])

        elif subtitle_file.lower().endswith(('.xml', '.dfxp', '.ttml')) and _xml_dialect(subtitle_file):
            # The smaller XML dialects (Flash, the 2006 Timed Text draft,
            # Rhozet, Ninsight, ...): which one kept, to save it again so;
            # frames at the video's rate, else 25.
            subtitle_format = 'XMLDIALECT'
            try:
                segments_list, xml_language, xml_metadata, dialect = xml_dialects.read(
                    subtitle_file, fps=session.VIDEO.get('framerate'))
            except ET.ParseError as error:
                line, column = error.position
                raise CorruptedProjectFileError(f'Line {line}, column {column + 1}: {error}') from error
            except ValueError as error:
                raise CorruptedProjectFileError(str(error)) from error
            if _known_language(xml_language):
                session.SUBTITLE.language = _known_language(xml_language)
            if xml_metadata:
                session.SUBTITLE.metadata = xml_metadata
            session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, xml_dialect=dialect)

        elif subtitle_file.lower().endswith(('.ttml', '.dfxp', '.xml', '.itt', '.imscr')):
            # TTML in any of its profiles; a .dfxp is saved as DFXP again.
            # IMSC Rosetta's .imscr is IMSC 1.1 text profile TTML too.
            subtitle_format = 'DFXP' if subtitle_file.lower().endswith('.dfxp') else 'TTML'
            try:
                segments_list, ttml_language, ttml_metadata = ttml.read(subtitle_file)
            except ET.ParseError as error:
                line, column = error.position
                raise CorruptedProjectFileError(f'Line {line}, column {column + 1}: {error}') from error
            except ValueError as error:
                raise CorruptedProjectFileError(str(error)) from error
            # IMSC's Image Profile: subtitles that are pictures. Those whose
            # words the file gives are read as them; a picture with none is
            # for an OCR add-on, as a disc's are.
            with open(subtitle_file, 'rb') as ttml_file:
                has_pictures = b'backgroundImage' in ttml_file.read()
            if has_pictures and any(not image['alt'] for image in ttml.read_images(subtitle_file)[0]):
                raise PictureSubtitlesError(subtitle_file, 'imsc')
            language = _known_language(ttml_language)
            if language:
                session.SUBTITLE.language = language
            # What the file says about itself (ttm:title, ttm:desc,
            # ttm:copyright): kept on the subtitle, written out again.
            if ttml_metadata:
                session.SUBTITLE.metadata = ttml_metadata
            # An EBU-TT file's programme start (EBU Tech 3360's TCP), kept for
            # saving it as EBU STL or EBU-TT again.
            programme = ((ttml_metadata or {}).get('stl') or {}).get('TCP', '')
            label = ':'.join(programme[i:i + 2] for i in range(0, 8, 2)) if len(programme) == 8 else ''
            if label in ebustl.STARTS:
                session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, start=label)
            # A DAPT script's other languages are the subtitles'
            # translations, by Subtitld's codes for them; its characters
            # (any agent named) are speakers the project lists.
            for segment in segments_list:
                if segment.get('translations'):
                    segment['translations'] = {_language_like_project(tag) or tag.lower(): text
                                               for tag, text in segment['translations'].items()}
                if segment.get('speaker'):
                    session.SPEAKERS.setdefault(segment['speaker'], {'image': None})
            if (ttml_metadata or {}).get('dapt'):
                session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, profile='dapt')
            # The 2006-10 draft's namespace, or none, kept for the next save.
            ttml_head = _text_of(subtitle_file)[:4096]
            ttml_namespace = 'ttaf2006-10' if '2006/10/ttaf1' in ttml_head else (
                'none' if re.search(r'<tt[\s>]', ttml_head) and 'xmlns=' not in ttml_head else 'ttml')
            if ttml_namespace != 'ttml':
                session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, ttml_namespace=ttml_namespace)

        elif subtitle_file.lower().endswith('.smi') and legacy.kind(_text_of(subtitle_file)) == 'smiltext':
            # SMIL and SAMI both answer to .smi, and only one of them is
            # Microsoft's.
            subtitle_format = 'SMILTEXT'
            try:
                segments_list = legacy.parse(_text_of(subtitle_file), 'smiltext')
            except ValueError as error:
                raise CorruptedProjectFileError(str(error)) from error

        elif subtitle_file.lower().endswith(('.smi', '.sami')):
            # Every language the file holds: the first the subtitles', the
            # others their translations.
            subtitle_format = 'SAMI'
            segments_list, sami_languages = sami.read(subtitle_file)
            # Its layout (quoted and closed, YouTube's, AVDicPlayer's) kept.
            session.FORMAT['options'] = dict(session.FORMAT.get('options') or {},
                                             sami_layout=sami.layout_of(_text_of(subtitle_file)))
            codes = {tag: _known_language(tag) or tag.lower() for tag in sami_languages}
            if sami_languages and _known_language(sami_languages[0]):
                session.SUBTITLE.language = _known_language(sami_languages[0])
            for segment in segments_list:
                if 'translations' in segment:
                    segment['translations'] = {codes[tag]: text for tag, text in segment['translations'].items()}

        elif subtitle_file.lower().endswith(('.sbv')):
            # YouTube's SubViewer; ">> NAME: " begins a speaker's subtitle.
            subtitle_format = 'SBV'
            segments_list = sbv.read(subtitle_file)

        elif subtitle_file.lower().endswith(('.ass', '.ssa')):
            subtitle_format = 'ASS'
            segments_list, attachments = ass.read_file(subtitle_file)
            if attachments:
                session.SUBTITLE.attachments = attachments
            session.SUBTITLE.video_url = ass.read_video_link(subtitle_file)

        elif subtitle_file.lower().endswith(('.sub')):
            # MicroDVD, counted in frames: the rate it declares, else the
            # video's, else 25. A .sub can also be SubViewer 2's text, read as
            # SBV, or VobSub's pictures, which are no text to edit.
            with open(subtitle_file, 'rb') as sub_file:
                data = sub_file.read()
            sub_kind = microdvd.kind(data)
            if sub_kind == 'vobsub':
                raise PictureSubtitlesError(subtitle_file, 'vobsub')
            if tsb4.looks_like(data):
                # SubtitleNext's binary TSB4, read only: frames at the
                # video's rate, else 25.
                subtitle_format = 'TSB4'
                try:
                    segments_list, _settings = tsb4.parse(data, _vendor_fps())
                except ValueError as error:
                    raise CorruptedProjectFileError(str(error)) from error
            elif softni.looks_like(data):
                # SoftNi's text, its times with a period or a colon before
                # the frames; the rate its *TIMING* says kept.
                subtitle_format = 'SOFTNICOLON' if softni.looks_like(data) == softni.COLON else 'SOFTNI'
                segments_list, softni_settings = softni.parse(srt.decode(data), session.VIDEO.get('framerate'))
                session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, fps=softni_settings['fps'])
            elif sub_kind == 'subviewer':
                # SubViewer 2 (SBV is YouTube's take on it), saved as
                # itself under the header it came with.
                subtitle_format = 'SUBVIEWER2'
                segments_list = sbv.parse(srt.decode(data), bars=sbv.bars_for_lines(srt.decode(data)))
                session.FORMAT['options'] = dict(session.FORMAT.get('options') or {},
                                                 subviewer_header=sbv.subviewer2_header(srt.decode(data)))
            elif legacy.kind(data) in ('mpsub', 'subviewer1', 'subsonic', 'powerdivx'):
                # MPSub and SubViewer 1 are .sub as well, and neither is
                # MicroDVD: counted in frames, the text would come out at
                # the wrong times and the right ones would look plausible.
                found = legacy.kind(data)
                subtitle_format = legacy.SESSION_IDS[found]
                segments_list = legacy.parse(srt.decode(data), found, session.VIDEO.get('framerate'))
            elif dvd_scripts.kind(data, 'sub') == 'dvdarchitect':
                # DVD Architect's script, whose last field is hundredths.
                subtitle_format = 'DVDARCHITECT'
                segments_list = _open_script(subtitle_file, 'dvdarchitect')
            else:
                subtitle_format = 'SUB'
                segments_list, declared = microdvd.parse(srt.decode(data), session.VIDEO.get('framerate'))
                if declared:
                    session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, fps=declared)

        elif subtitle_file.lower().endswith(('.idx', '.sup')):
            # DVD's VobSub index and Blu-ray's PGS: pictures, for an OCR add-on.
            # A .sup of bare DVD subpicture units ("SP", not PGS's "PG") is
            # a DVD's, told by its bytes.
            if subtitle_file.lower().endswith('.sup'):
                with open(subtitle_file, 'rb') as sup_file:
                    raise PictureSubtitlesError(subtitle_file, 'dvdsup' if dvdsup.is_dvdsup(sup_file.read(16)) else 'pgs')
            raise PictureSubtitlesError(subtitle_file, 'vobsub')

        elif subtitle_file.lower().endswith('.cdg'):
            # CD+G karaoke graphics: pictures too, when the bytes are packs.
            with open(subtitle_file, 'rb') as cdg_file:
                if not cdg.is_cdg(cdg_file.read(cdg.PACK * 300)):
                    raise CorruptedProjectFileError('Not a CD+G file: its packs are not graphics packs')
            raise PictureSubtitlesError(subtitle_file, 'cdg')

        elif subtitle_file.lower().endswith('.stl') and _spruce_stl(subtitle_file):
            # Spruce's script is .stl too, and is text where EBU STL is
            # binary. Three unrelated formats share this extension. DVD
            # Studio Pro's is the same script with a header of settings,
            # tabs around its commas or drop-frame times: it keeps them.
            if dvd_scripts.stl_flavour(_text_of(subtitle_file)) == 'dvdstudiopro':
                subtitle_format = 'DVDSTUDIOPRO'
                segments_list = _open_script(subtitle_file, 'dvdstudiopro')
            else:
                subtitle_format = 'SPRUCE'
                segments_list = legacy.parse(_text_of(subtitle_file), 'spruce', session.VIDEO.get('framerate'))

        elif subtitle_file.lower().endswith(('.html', '.htm')) and picture_indexes.kind(subtitle_file):
            # Subtitle Edit's HTML index of the PNGs its OCR window saved:
            # pictures, for an OCR add-on.
            raise PictureSubtitlesError(subtitle_file, picture_indexes.kind(subtitle_file).lower())

        elif subtitle_file.lower().endswith(('.sst', '.son', '.dost')) and picture_indexes.kind(subtitle_file):
            # Scenarist's and SON's scripts of BMPs or TIFFs, DOST's of PNGs:
            # pictures, for an OCR add-on.
            raise PictureSubtitlesError(subtitle_file, picture_indexes.kind(subtitle_file).lower())

        elif subtitle_file.lower().endswith('.sst') and dvd_scripts.is_picture_script(_text_of(subtitle_file)):
            raise CorruptedProjectFileError('A Scenarist subtitle script of pictures: its subtitles are '
                                            'image files, not text')

        elif subtitle_file.lower().endswith('.sst') and dvd_scripts.kind(_text_of(subtitle_file), 'sst') == 'scenarist':
            # Scenarist's subtitle script, which Stream SubText shares .sst with.
            subtitle_format = 'SCENARIST'
            segments_list = _open_script(subtitle_file, 'scenarist')

        elif subtitle_file.lower().endswith('.txt'):
            # .txt is everybody's: the cascade in `_open_txt` asks the
            # named formats, then the shapes of the nameless ones, then
            # reads what is left as plain text.
            segments_list, subtitle_format = _open_txt(subtitle_file)

        elif subtitle_file.lower().endswith(('.mpl', '.mpl2', '.pjs', '.aqt', '.rt', '.tts', '.zeg',
                                             '.vsf', '.sbt', '.jss', '.js', '.s2k', '.xss',
                                             '.scr', '.mac', '.sst', '.ssts',
                                             '.dks', '.psb', '.cmml', '.smil', '.ssf', '.txml')):
            # The player era: the extension narrows it, the bytes decide it.
            try:
                segments_list, found = legacy.read(subtitle_file, session.VIDEO.get('framerate'))
            except ValueError as error:
                raise CorruptedProjectFileError(str(error)) from error
            subtitle_format = legacy.SESSION_IDS[found]

        elif subtitle_file.lower().endswith(('.stl')):
            # EBU STL: its language for the project's, its frame rate, display
            # and programme start kept to save it again as it was.
            subtitle_format = 'STL'
            try:
                segments_list, stl_settings = ebustl.read(subtitle_file)
            except ValueError as error:
                raise CorruptedProjectFileError(str(error)) from error
            if _known_language(stl_settings['language']):
                session.SUBTITLE.language = _known_language(stl_settings['language'])
            session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, stl_fps=stl_settings['fps'],
                                             display=stl_settings['display'], start=stl_settings['start'])
            # What its GSI says of who made it and for what, which EBU-TT
            # carries (EBU Tech 3360) and a save as STL writes back.
            with open(subtitle_file, 'rb') as stl_file:
                gsi = ebustl.gsi_values(stl_file.read(ebustl.GSI_SIZE))
            if gsi:
                session.SUBTITLE.metadata = dict({'title': gsi['OPT']} if gsi.get('OPT') else {}, stl=gsi)

        elif subtitle_file.lower().endswith('.cap') and _is_lambda_cap(subtitle_file):
            # Lambda CAP, Japanese subtitles: frames at the video's rate, else
            # 30, or drop-frame at 29.97 where its header says; the rate, the
            # timecode and the encoding kept to save it again as it was.
            subtitle_format = 'LAMBDACAP'
            try:
                segments_list, lambda_settings = lambdacap.read(subtitle_file, session.VIDEO.get('framerate'))
            except ValueError as error:
                raise CorruptedProjectFileError(str(error)) from error
            session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, fps=lambda_settings['fps'],
                                             timecode='drop' if lambda_settings['drop'] else 'non-drop',
                                             lambda_encoding=lambda_settings['encoding'])

        elif subtitle_file.lower().endswith('.cap') and _cap_vendor(subtitle_file):
            # NCI's captions (read only) and CapMaker Plus: frames at the
            # video's rate, else 25, kept to save it again.
            try:
                segments_list, vendor_settings, subtitle_format = caption_vendors.read(subtitle_file, _vendor_fps())
            except ValueError as error:
                raise CorruptedProjectFileError(str(error)) from error
            session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, fps=vendor_settings['fps'])

        elif subtitle_file.lower().endswith('.cap'):
            # Cheetah CAP: frames that do not say their rate, counted at the
            # video's, else 25; the rate kept to save it again as it was.
            subtitle_format = 'CAP'
            try:
                segments_list, cap_settings = cheetahcap.read(subtitle_file, session.VIDEO.get('framerate'))
            except ValueError as error:
                raise CorruptedProjectFileError(str(error)) from error
            session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, fps=cap_settings['fps'])

        elif subtitle_file.lower().endswith('.ttxt'):
            # GPAC's TTXT, an MP4 text track as XML; a CCExtractor transcript,
            # which shares the extension, says it is not one.
            subtitle_format = 'TTXT'
            try:
                segments_list = ttxt.read(subtitle_file)
            except ValueError as error:
                raise CorruptedProjectFileError(str(error)) from error

        elif subtitle_file.lower().endswith(('.textgrid', '.eaf', '.trs', '.exb', '.cha', '.ctm', '.tmx')):
            # Transcripts of speech research and recognition: Praat's
            # TextGrid, CHAT and CTM (modules.transcripts), ELAN, Transcriber
            # and EXMARaLDA (modules.annotation), and Subtitle Edit's TMX.
            # Their speakers and translations become the project's.
            extension = subtitle_file.lower().rsplit('.', 1)[-1]
            subtitle_format = {'textgrid': 'TEXTGRID', 'eaf': 'EAF', 'trs': 'TRS', 'exb': 'EXB', 'cha': 'CHAT',
                               'ctm': 'CTM', 'tmx': 'TMX'}[extension]
            language = None
            try:
                if extension == 'textgrid':
                    segments_list = transcripts.read_textgrid(subtitle_file, limits=_word_limits())
                elif extension == 'cha':
                    segments_list, language = transcripts.read_chat(subtitle_file)
                elif extension == 'ctm':
                    segments_list = transcripts.read_ctm(subtitle_file, _word_limits())
                elif extension == 'eaf':
                    segments_list, language = annotation.read_eaf(subtitle_file)
                elif extension == 'trs':
                    segments_list, language = annotation.read_trs(subtitle_file)
                elif extension == 'exb':
                    segments_list = annotation.read_exb(subtitle_file, _word_limits())
                else:
                    segments_list, language = tmx.read(subtitle_file)
            except ValueError as error:
                raise CorruptedProjectFileError(str(error)) from error
            _transcript_opened(segments_list, language)

        elif subtitle_file.lower().endswith('.mxf'):
            # MXF with subtitles in it: a timed text track file (SMPTE ST
            # 429-5), a DCP's SMPTE subtitles or IMF's IMSC, or EBU STL in
            # MXF (SMPTE ST 2075), told by the essence its header names.
            with open(subtitle_file, 'rb') as mxf_file:
                found = mxf.kind(mxf_file.read(4096))
            try:
                if found == 'stl':
                    carried = mxf.read_stl(subtitle_file)
                    subtitle_format = 'STLMXF'
                    segments_list, stl_settings = ebustl.parse(carried['stl'])
                    language = _known_language(stl_settings['language']) or _language_like_project(carried['language'])
                    if language:
                        session.SUBTITLE.language = language
                    session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, stl_fps=stl_settings['fps'],
                                                     display=stl_settings['display'], start=stl_settings['start'])
                    gsi = ebustl.gsi_values(carried['stl'][:ebustl.GSI_SIZE])
                    if gsi:
                        session.SUBTITLE.metadata = dict({'title': gsi['OPT']} if gsi.get('OPT') else {}, stl=gsi)
                elif found == 'timed-text':
                    carried = mxf.read_timed_text(subtitle_file)
                    if carried['namespace'].startswith('http://www.smpte-ra.org/schemas/428-7/'):
                        subtitle_format = 'DCPMXF'
                        segments_list, dcp_settings = dcp.parse(carried['document'])
                        kept = {}
                        if dcp_settings['fps'] in dcp.RATES:
                            kept['dcp_fps'] = dcp_settings['fps']
                        session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, **kept)
                        language = _language_like_project(dcp_settings['language'])
                        if language:
                            session.SUBTITLE.language = language
                        if dcp_settings['metadata']:
                            session.SUBTITLE.metadata = dcp_settings['metadata']
                        # Pictures are for an OCR add-on, as a loose reel's
                        # are: the reel and its PNGs taken out beside each
                        # other, as a mastering tool's input would be.
                        if b'Image' in carried['document']:
                            folder = tempfile.mkdtemp(prefix='subtitld-dcp-mxf-')
                            reel = os.path.join(folder, os.path.splitext(os.path.basename(subtitle_file))[0] + '.xml')
                            with open(reel, 'wb') as reel_file:
                                reel_file.write(carried['document'])
                            for resource in carried['resources']:
                                if resource['id'] and resource['data'] is not None and resource['type'] == 'image/png':
                                    with open(os.path.join(folder, f'{resource["id"]}.png'), 'wb') as png_file:
                                        png_file.write(resource['data'])
                            if dcp.has_images(reel):
                                raise PictureSubtitlesError(reel, 'dcp')
                    else:
                        subtitle_format = 'IMSCMXF'
                        segments_list, ttml_language, ttml_metadata = ttml.read_text(ttml._text_of(carried['document']))
                        language = _known_language(ttml_language)
                        if language:
                            session.SUBTITLE.language = language
                        if ttml_metadata:
                            session.SUBTITLE.metadata = ttml_metadata
                        rate = carried['rate']
                        if rate and rate[1]:
                            session.FORMAT['options'] = dict(session.FORMAT.get('options') or {},
                                                             fps=round(rate[0] / rate[1], 3))
                else:
                    raise CorruptedProjectFileError('This MXF carries no subtitles Subtitld reads: no timed text '
                                                    '(SMPTE ST 429-5) and no EBU STL (SMPTE ST 2075)')
            except ValueError as error:
                raise CorruptedProjectFileError(str(error)) from error

        elif subtitle_file.lower().endswith('.edl'):
            # A CMX 3600 EDL: its locators or markers, else its events' clip
            # names; the rate, the drop-frame, the hour it counts from and
            # the way it held the subtitles kept to save it again so.
            subtitle_format = 'EDL'
            segments_list, edl_settings = edl.read(subtitle_file, session.VIDEO.get('framerate'))
            session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, fps=edl_settings['fps'],
                                             timecode='drop' if edl_settings['drop'] else 'non-drop',
                                             timeline_start=edl_settings['start'], edl_style=edl_settings['style'])
            if edl_settings['title']:
                session.SUBTITLE.metadata = {'title': edl_settings['title']}

        elif subtitle_file.lower().endswith('.detx'):
            # A Cappella DetX into a dubbing session: each line a subtitle,
            # its role the speaker, in the project's list with the role's
            # colour and picture; what the file says of itself kept to write
            # it back.
            subtitle_format = 'DETX'
            try:
                segments_list, detx_settings = detx.read(subtitle_file, session.VIDEO.get('framerate'))
            except ValueError as error:
                raise CorruptedProjectFileError(str(error)) from error
            session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, fps=detx_settings['fps'])
            session.SUBTITLE.metadata = dict({'title': detx_settings['title']} if detx_settings['title'] else {},
                                                detx=detx_settings['metadata'])
            image_jobs = []
            for speaker_name, speaker_data in detx_settings['speakers'].items():
                existing = session.SPEAKERS.setdefault(speaker_name, {'image': None})
                if speaker_data.get('color'):
                    existing['color'] = speaker_data['color']
                if speaker_data.get('image_bytes'):
                    image_jobs.append((speaker_name, bytes(speaker_data['image_bytes']), None))
            if image_jobs:
                _start_speaker_image_loader(image_jobs)

        elif subtitle_file.lower().endswith('.890'):
            # Cavena 890: frames counted at the video's rate, else 25; its
            # language for the project's, its title the project's, its rate
            # and programme start kept to save it again as it was.
            subtitle_format = 'CAVENA890'
            try:
                segments_list, cavena_settings = cavena890.read(subtitle_file, session.VIDEO.get('framerate'))
            except ValueError as error:
                raise CorruptedProjectFileError(str(error)) from error
            if _known_language(cavena_settings['language']):
                session.SUBTITLE.language = _known_language(cavena_settings['language'])
            if cavena_settings['title']:
                session.SUBTITLE.metadata = {'title': cavena_settings['title']}
            session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, fps=cavena_settings['fps'],
                                             start=cavena_settings['start'])

        elif subtitle_file.lower().endswith(('.ezt', '.aya', '.spt', '.sptx', '.xif', '.sif', '.asc', '.cin',
                                             '.ult', '.uld')):
            # Subtitling houses' own formats, each by its bytes: the rate a
            # file says, else the video's, else 25, kept to save it again.
            lowered = subtitle_file.lower()
            try:
                if lowered.endswith('.ezt'):
                    subtitle_format = 'EZT'
                    segments_list, vendor_settings = eztitles.read_binary(subtitle_file, session.VIDEO.get('framerate'))
                elif lowered.endswith('.aya'):
                    subtitle_format = 'AYATO'
                    segments_list, vendor_settings = ayato.read(subtitle_file, _vendor_fps())
                elif lowered.endswith(('.spt', '.sptx')):
                    subtitle_format = 'SPOT'
                    segments_list, vendor_settings = spot.read(subtitle_file, _vendor_fps())
                elif lowered.endswith(('.xif', '.sif')):
                    subtitle_format = 'XIF' if lowered.endswith('.xif') else 'SIF'
                    segments_list, vendor_settings = swift.read(subtitle_file, session.VIDEO.get('framerate'))
                elif lowered.endswith('.asc'):
                    if not cheetahcap.looks_like_asc(_text_of(subtitle_file)):
                        raise ValueError('Not a Cheetah ASCII file: it has no "** Caption Number" line')
                    subtitle_format = 'CHEETAHASC'
                    segments_list, vendor_settings = cheetahcap.read_asc(subtitle_file, session.VIDEO.get('framerate'))
                else:
                    segments_list, vendor_settings, subtitle_format = caption_vendors.read(subtitle_file, _vendor_fps())
            except ValueError as error:
                raise CorruptedProjectFileError(str(error)) from error
            session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, fps=vendor_settings['fps'])

        elif subtitle_file.lower().endswith('.dvbttx'):
            # A Manzanita dump of a DVB teletext stream, read only: its
            # first subtitle page, in the language its preamble gives.
            subtitle_format = 'DVBTTX'
            try:
                segments_list, teletext_info = teletext.read_manzanita(subtitle_file)
            except (OSError, ValueError) as error:
                raise CorruptedProjectFileError(str(error)) from error
            if _known_language(teletext_info['language']):
                session.SUBTITLE.language = _known_language(teletext_info['language'])

        elif subtitle_file.lower().endswith('.rac'):
            # Screen's PAC recovery file: PAC's records without its header,
            # read only, opened as PAC to be saved as one.
            subtitle_format = 'PAC'
            rate = _vendor_fps()
            try:
                segments_list, pac_settings = pac.read(subtitle_file, fps=rate)
            except ValueError as error:
                raise CorruptedProjectFileError(str(error)) from error
            session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, fps=rate,
                                             pac_code_page=pac_settings['code_page'])

        elif subtitle_file.lower().endswith(('.pac', '.fpc')):
            # Screen's PAC and UniPac. Neither says its frame rate, so the
            # video's, else 25; nor its code page, which is found from the
            # text. Both kept to save it again as it was, and the language
            # the file names (or its script does) becomes the project's.
            subtitle_format = 'FPC' if subtitle_file.lower().endswith('.fpc') else 'PAC'
            rate = float(session.VIDEO.get('framerate') or 0) or pac.DEFAULT_FPS
            try:
                segments_list, pac_settings = pac.read(subtitle_file, fps=rate)
            except ValueError as error:
                raise CorruptedProjectFileError(str(error)) from error
            if _known_language(pac_settings['language']):
                session.SUBTITLE.language = _known_language(pac_settings['language'])
            session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, fps=rate,
                                             pac_code_page=pac_settings['code_page'])

        elif subtitle_file.lower().endswith(('.mcc')):
            # MacCaption: the CEA-708 captions of its packets, else the CEA-608
            # ones; its frame rate and what it carries kept to save it again
            # as it was.
            subtitle_format = 'MCC'
            try:
                segments_list, mcc_settings = mcc.read(subtitle_file)
            except ValueError as error:
                raise CorruptedProjectFileError(str(error)) from error
            session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, mcc_rate=mcc_settings['rate'],
                                             mcc_captions=mcc_settings['captions'])

        elif subtitle_file.lower().endswith(('.scc')):
            # CEA-608 captions, decoded as a caption decoder shows them.
            subtitle_format = 'SCC'
            segments_list = scc.read(subtitle_file)

        elif subtitle_file.lower().endswith(('.usf')):
            subtitle_format = 'USF'
            reader = usf.USFReader(language_of=_usf_language)
            # USF is XML: in the encoding it declares, UTF-8 unless it says otherwise.
            with open(subtitle_file, 'rb') as usf_file:
                try:
                    segments_list = reader.read(usf_file.read())
                except ValueError as error:
                    raise CorruptedProjectFileError(str(error)) from error
            if reader.language:
                session.SUBTITLE.language = reader.language
            if reader.origin:
                session.SUBTITLE.origin = reader.origin
            # What its media speaks goes with the language it names: a file
            # that names only its own leaves none of the last project's.
            if reader.source_language:
                session.SUBTITLE.source_language = reader.source_language
            elif reader.language:
                session.SUBTITLE.source_language = None
            if reader.metadata:
                session.SUBTITLE.metadata = reader.metadata
            session.SUBTITLE.video_url = reader.video_url
            session.SUBTITLE.canvas = reader.canvas
            # The categories its marks use, as it carries them.
            session.SUBTITLE.mark_categories = cue_kinds.adopt(reader.mark_categories) or None
            session.SUBTITLE.theme = subtitle_styles.adopt(reader.theme)
            session.SUBTITLE.quality = reader.quality
            session.SUBTITLE.review_settings = reader.review_settings
            session.SUBTITLE.glossaries = glossary.adopt(reader.glossaries)[0]
            # Speaker color/dubbing metadata is cheap — set synchronously.
            # Image decode + downscale moves to `_SpeakerImageLoader` so
            # 20 HD face crops don't add 0.5–2 s to the main-thread open.
            image_jobs = []
            for speaker_name, speaker_data in reader.speakers.items():
                existing = session.SPEAKERS.get(speaker_name, {})
                if 'color' in speaker_data:
                    existing['color'] = speaker_data['color']
                if isinstance(speaker_data.get('dubbing'), dict):
                    existing['dubbing'] = speaker_data['dubbing']
                session.SPEAKERS[speaker_name] = existing
                image_bytes = speaker_data.get('image_bytes')
                if image_bytes:
                    image_jobs.append((speaker_name, bytes(image_bytes), None))
            _start_speaker_image_loader(image_jobs)

            if not isinstance(session.FORMAT, dict):
                session.FORMAT = {}
            session.FORMAT['format'] = 'USF'
            session.FORMAT['options'] = {
                'embed_speaker_images': reader.has_embedded_images,
                'embed_audio_clips': reader.has_embedded_audio_clips,
            }

            dub_cache_dir = os.path.join(session.PATH_SUBTITLD_USER_CACHE, 'waveform')
            os.makedirs(dub_cache_dir, exist_ok=True)
            for segment in segments_list:
                for dub in segment.get('dubbing', []) or []:
                    raw = dub.pop('_embedded_bytes', None)
                    fmt = dub.pop('_embedded_format', 'wav')
                    if raw and dub.get('uid'):
                        # Both come from the file: cleaned like the USFX
                        # arcnames, so a uid of `../../somewhere/x` with a
                        # format of its choosing can't create a file
                        # outside the cache. Real uids are hex, unchanged.
                        target = os.path.join(dub_cache_dir, f'{_safe_asset_name(dub["uid"])}.{_safe_asset_name(fmt)}')
                        if not os.path.exists(target):
                            try:
                                with open(target, 'wb') as wf:
                                    wf.write(raw)
                            except Exception:
                                pass
                        dub['path'] = target

        elif subtitle_file.lower().endswith(('.usfx')):
            subtitle_format = 'USFX'
            extract_dir = _usfx_extract_dir(subtitle_file)

            # Phase 1: extract only what the production screen needs to
            # render — USF/manifest/speakers/dubs. Heavy assets (FLAC
            # stems, waveform.npy) stream in afterwards via
            # _USFXBackgroundExtractor; bundled video is handled upstream
            # by peek_usfx_video().
            #
            # A corrupted USFX (Bad CRC, truncated, not a zip) raises
            # `zipfile.BadZipFile`. Re-raise as `CorruptedProjectFileError`
            # so the UI layer (startscreen) can catch a single typed
            # exception and show a friendly dialog instead of crashing
            # the open flow.
            try:
                with zipfile.ZipFile(subtitle_file, 'r') as zf:
                    for member in zf.namelist():
                        if _is_phase1_usfx_member(member):
                            zf.extract(member, extract_dir)
                    # From the file itself, not the extract folder: that can
                    # still hold an earlier save's.
                    names = zf.namelist()
                    attachments = _usfx_attachments(zf, names)
                    if attachments:
                        session.SUBTITLE.attachments = attachments
                    themes.carry(_usfx_themes(zf, names))
                    if collab_state.STATE_MEMBER in names:
                        pending = zf.read(collab_state.PENDING_MEMBER) if collab_state.PENDING_MEMBER in names else b''
                        base = zf.read(collab_state.BASE_MEMBER) if collab_state.BASE_MEMBER in names else None
                        chat = zf.read(collab_state.CHAT_MEMBER) if collab_state.CHAT_MEMBER in names else None
                        collab_state.opening(collab_state.read(zf.read(collab_state.STATE_MEMBER), pending, base, chat))
            except zipfile.BadZipFile as exc:
                raise CorruptedProjectFileError(str(exc)) from exc

            inner_usf = os.path.join(extract_dir, 'subtitles.usf')
            if not os.path.exists(inner_usf):
                for fname in os.listdir(extract_dir):
                    if fname.lower().endswith('.usf'):
                        inner_usf = os.path.join(extract_dir, fname)
                        break

            reader = usf.USFReader(language_of=_usf_language)
            with open(inner_usf, 'rb') as fh:
                try:
                    segments_list = reader.read(fh.read())
                except ValueError as error:
                    raise CorruptedProjectFileError(str(error)) from error

            if reader.language:
                session.SUBTITLE.language = reader.language
            if reader.origin:
                session.SUBTITLE.origin = reader.origin
            # What its media speaks goes with the language it names: a file
            # that names only its own leaves none of the last project's.
            if reader.source_language:
                session.SUBTITLE.source_language = reader.source_language
            elif reader.language:
                session.SUBTITLE.source_language = None
            if reader.metadata:
                session.SUBTITLE.metadata = reader.metadata
            session.SUBTITLE.video_url = reader.video_url
            session.SUBTITLE.canvas = reader.canvas
            # The categories its marks use, as it carries them.
            session.SUBTITLE.mark_categories = cue_kinds.adopt(reader.mark_categories) or None
            session.SUBTITLE.theme = subtitle_styles.adopt(reader.theme)
            session.SUBTITLE.quality = reader.quality
            session.SUBTITLE.review_settings = reader.review_settings
            session.SUBTITLE.glossaries = glossary.adopt(reader.glossaries)[0]

            # Speaker color/dubbing metadata stays inline; image decode
            # is dispatched to `_SpeakerImageLoader` (same rationale as
            # the USF branch above). The fallback file-path resolution
            # also moves into the loader so its disk reads come off main.
            speakers_dir = os.path.join(extract_dir, 'assets', 'speakers')
            image_jobs = []
            for speaker_name, speaker_data in reader.speakers.items():
                existing = session.SPEAKERS.get(speaker_name, {})
                if 'color' in speaker_data:
                    existing['color'] = speaker_data['color']
                if isinstance(speaker_data.get('dubbing'), dict):
                    existing['dubbing'] = speaker_data['dubbing']
                session.SPEAKERS[speaker_name] = existing
                image_bytes = speaker_data.get('image_bytes')
                if image_bytes:
                    image_jobs.append((speaker_name, bytes(image_bytes), None))
                else:
                    # Try the first extension that exists on disk; the
                    # loader will load it. Cheap path-exists checks stay
                    # on main — they're a handful of stat() calls.
                    safe_name = _safe_asset_name(speaker_name)
                    fallback = None
                    for ext in ('png', 'jpg', 'jpeg'):
                        candidate = os.path.join(speakers_dir, f'{safe_name}.{ext}')
                        if os.path.exists(candidate):
                            fallback = candidate
                            break
                    if fallback:
                        image_jobs.append((speaker_name, None, fallback))
            _start_speaker_image_loader(image_jobs)

            # Relative paths are arcnames under the extract dir. One that
            # climbs out of it (`../../somewhere/file.wav`) only comes
            # from a crafted project: it's dropped, and the dub plays as
            # silence, as it does when its file is missing.
            for segment in segments_list:
                for dub in segment.get('dubbing', []) or []:
                    path = dub.get('path', '')
                    if path and not os.path.isabs(path):
                        inside = _path_inside(extract_dir, path)
                        if inside:
                            dub['path'] = inside
                        else:
                            dub.pop('path')
                    # Mirror the rewrite for subclip paths: the saver
                    # bundled each unique source under `assets/dubs/`
                    # and stored the arcname; map back to the extracted
                    # absolute path so the audio engine / timeline can
                    # open the file. Skip entries already absolute (came
                    # from a legacy project or an in-place edit since load).
                    for seg in dub.get('segments', []) or []:
                        for key in ('path', 'raw_path'):
                            p = seg.get(key, '')
                            if p and not os.path.isabs(p):
                                inside = _path_inside(extract_dir, p)
                                if inside:
                                    seg[key] = inside
                                else:
                                    seg.pop(key)

            # Resolve the project's source video. Priority: bundled video file →
            # original-path entry recorded in the manifest → same-folder match
            # against the manifest basename. Fall back is leaving session.VIDEO
            # empty so the start screen prompts the user.
            if not isinstance(session.VIDEO, dict):
                session.VIDEO = {}

            bundled_video_dir = os.path.join(extract_dir, 'assets', 'video')
            if os.path.isdir(bundled_video_dir):
                for fname in sorted(os.listdir(bundled_video_dir)):
                    candidate = os.path.join(bundled_video_dir, fname)
                    if os.path.isfile(candidate):
                        session.VIDEO['filepath'] = candidate
                        break

            manifest_path = os.path.join(extract_dir, 'manifest.xml')
            manifest_soup = None
            if os.path.isfile(manifest_path):
                try:
                    manifest_soup = xmltree.parse(open(manifest_path, encoding='utf-8').read())
                except Exception:
                    manifest_soup = None

            if not session.VIDEO.get('filepath') and manifest_soup is not None:
                source_tag = manifest_soup.find('source')
                if source_tag is not None:
                    recorded_path = source_tag.get('path', '') or ''
                    recorded_basename = source_tag.get('basename', '') or os.path.basename(recorded_path)
                    usfx_dir = os.path.dirname(os.path.abspath(subtitle_file))
                    for candidate in (recorded_path, os.path.join(usfx_dir, recorded_basename) if recorded_basename else ''):
                        if candidate and os.path.isfile(candidate):
                            session.VIDEO['filepath'] = candidate
                            break

            if manifest_soup is not None:
                voicemix_tag = manifest_soup.find('voicemix')
                if voicemix_tag is not None and voicemix_tag.get('volume') is not None:
                    try:
                        session.VIDEO['music_voice_separation_volume_pending'] = float(voicemix_tag.get('volume'))
                    except (TypeError, ValueError):
                        pass

            # Spawn the Phase 2 extractor to stream heavy assets (FLAC
            # stems, waveform.npy) into their final cache locations in
            # the background. The reference is parked on the session
            # module so the QThread isn't garbage-collected mid-run; a
            # subsequent project open replaces it (the old thread either
            # finishes or its remaining writes no-op against existing
            # cache files via the `os.path.exists` guard in `_stream`).
            #
            # The `finished` signal is re-emitted on the global session
            # signal hub so the UI's progress-bar overlay can connect
            # once at startup and never has to track per-load instances.
            current_video = session.VIDEO.get('filepath') if isinstance(session.VIDEO, dict) else None
            current_key = utils.get_cache_key(current_video) if current_video else None
            # Spawn the extractor whenever there's *anything* deferred to
            # do: a cache_key for FLAC/waveform targets, or just the
            # extract_dir for dubs. Most USFX zips have at least dubs, so
            # the cache_key absence (e.g. video not yet resolved) is no
            # longer a reason to skip the whole background pass.
            if (current_key or extract_dir) and not _quitting:
                extractor = _USFXBackgroundExtractor(
                    subtitle_file, current_key, extract_dir=extract_dir,
                )
                try:
                    # Signal-to-signal forwarding (not signal-to-`.emit`
                    # bound method). Both forms work now that SIGNALS is
                    # imported at module load and so lives on the main
                    # thread, but signal-to-signal is the idiomatic Qt
                    # pattern and avoids relying on PySide6's tracking
                    # of a bound-method receiver.
                    extractor.finished.connect(SIGNALS.usfx_background_load_finished)
                    # Emit synchronously *before* start() so listeners
                    # (e.g. Save-button gate) flip to "loading" state
                    # without a race against the first emitted frame from
                    # the worker thread.
                    SIGNALS.usfx_background_load_started.emit()
                except Exception:
                    pass
                session.USFX_BACKGROUND_LOAD = extractor
                _track_background_loader(extractor)
                extractor.start()

            if not isinstance(session.FORMAT, dict):
                session.FORMAT = {}
            session.FORMAT['format'] = 'USFX'
            session.FORMAT['options'] = {}

        elif subtitle_file.lower().endswith(('.json', '.json3', '.bcc', '.atpj', '.clqtt', '.gst')):
            # Subtitld's own JSON (Whisper's shape) is read as the plain-text
            # editor reads it, every field kept and every mistake placed; what
            # other tools write (whisper.cpp, WhisperX, YouTube, Bilibili,
            # speech-to-text services, Amara) by modules.json_subtitles.
            subtitle_format = 'BCC' if subtitle_file.lower().endswith('.bcc') else 'JSON'
            with open(subtitle_file, 'rb') as json_file:
                text = srt.decode(json_file.read())
            try:
                data = json_subtitles.loads(text)
            except ValueError as error:
                raise CorruptedProjectFileError(f"Line {getattr(error, 'lineno', '?')}, column {getattr(error, 'colno', '?')}: "
                                                f"{getattr(error, 'msg', error)}") from error
            language = None
            if aeneas.looks_like(data):
                # An aeneas sync map: "fragments" of lines.
                subtitle_format = 'AENEAS'
                segments_list, language = aeneas.parse(data)
                for segment in segments_list:
                    segment.setdefault('speaker', 'A')
            # The platforms' own shapes (modules.json_dialects), which neither
            # Subtitld's JSON nor json_subtitles' tools are.
            elif json_dialects.kind(data):
                dialect = json_dialects.kind(data)
                subtitle_format = 'JSONDIALECT'
                try:
                    segments_list, language, _dialect = json_dialects.read(data, dialect, fps=session.VIDEO.get('framerate'))
                except ValueError as error:
                    raise CorruptedProjectFileError(str(error)) from error
                for segment in segments_list:
                    segment.setdefault('speaker', 'A')
                session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, json_dialect=dialect)
            elif json_subtitles.kind(data) is None and json_subtitles.is_subtitlds(data):
                result = plaintext.parse(text, plaintext.JSON, session.LANGUAGE_DICT_LIST.values())
                if not result.ok:
                    problem = result.errors[0]
                    raise CorruptedProjectFileError(f'Line {problem.line}, column {problem.column}: {problem.message}')
                for cue in result.cues:
                    segment = {'start': cue.start, 'end': cue.end, 'text': cue.text}
                    segment.update(cue.meta)
                    segment.setdefault('speaker', 'A')
                    segments_list.append(segment)
                if isinstance(data, list):
                    # A bare array is Subtitle Edit's JSON too, whose line
                    # breaks are "<br />" in the string.
                    for segment in segments_list:
                        if isinstance(segment.get('text'), str):
                            segment['text'] = re.sub(r'<br\s*/?>', '\n', segment['text'], flags=re.I)
                language = data.get('language') if isinstance(data, dict) else None
            else:
                limits = _word_limits()
                try:
                    segments_list, language, _tool = json_subtitles.read(data, limits)
                except ValueError as error:
                    # No tool it knows: an array of timed objects all the
                    # same (modules.generic_text), else nothing to read.
                    detected = generic_text.from_json(data, session.VIDEO.get('framerate'))
                    if detected is None or detected.confidence < generic_text.THRESHOLD:
                        raise CorruptedProjectFileError(str(error)) from error
                    segments_list = [dict(segment) for segment in detected.segments]
                for segment in segments_list:
                    segment.setdefault('speaker', 'A')
            # The language: the file's, else its name's ("video.en.json3").
            if not language:
                parts = os.path.basename(subtitle_file).split('.')
                language = parts[-2] if len(parts) > 2 and re.fullmatch(r'[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{2,8})*', parts[-2]) else None
            code = _language_like_project(language)
            if code:
                session.SUBTITLE.language = code

        elif layouts.detect(subtitle_file, 'last'):
            # A layout told by its shape alone, in a file no reader above took.
            segments_list, subtitle_format = _open_layout(subtitle_file, layouts.detect(subtitle_file, 'last'))

        else:
            # A file of a kind no reader here takes: said so, rather than
            # opened as an empty SRT.
            raise CorruptedProjectFileError(_not_read_message(subtitle_file))

    if not 'format' in session.FORMAT:
        session.FORMAT['format'] = subtitle_format

    # Karaoke codes in the text are its timing: the subtitle is timed by them.
    karaoke.timed_texts(segments_list)
    cue_ids.ensure_ids(segments_list)
    return segments_list, subtitle_format


def process_video_file(video_file=False):
    """Function to process video file. It returns a dict with video properties."""
    video_metadata = {}
    json_result = waveform.ffmpeg_load_metadata(video_file)
    video_metadata['audio'] = False
    video_metadata['audio_is_present'] = False
    video_metadata['waveform'] = {}
    video_metadata['duration'] = float(json_result.get('format', {}).get('duration', '0.01'))
    for stream in json_result.get('streams', []):
        if stream.get('codec_type', '') == 'video' and not stream.get('codec_name', 'png') in ['png', 'mjpeg']:
            video_metadata['width'] = int(stream.get('width', 640))
            video_metadata['height'] = int(stream.get('height', 480))
            video_metadata['codec'] = str(stream.get('codec_name', '') or '')
            video_metadata['framerate'] = int(stream.get('r_frame_rate', '1/30').split('/', 1)[0]) / int(stream.get('r_frame_rate', '1/30').split('/', 1)[-1])
        elif stream.get('codec_type', '') in ['audio']:
            video_metadata['audio_is_present'] = True
    # What the Import panel offers to read from the video's own subtitle
    # tracks, from this same probe. Project files keep only the video's
    # path and come here again on open, so older ones get it too.
    # A teletext stream lists its pages in the file's PMT, read at its
    # start, which the probe does not give, and a DVB subtitle stream its
    # services.
    # A subtitle stream FFmpeg does not know may say what it is in its
    # extradata (Matroska's USF), which the probe gives only when asked.
    json_result = video_subtitles.with_extradata(json_result, video_file, waveform.FFPROBE_EXECUTABLE,
                                                 session.STARTUPINFO)
    video_metadata['subtitle_tracks'] = video_subtitles.with_dvb_pages(video_subtitles.with_teletext_pages(
        video_subtitles.tracks(json_result, language_of=_known_language), video_file, language_of=_known_language),
        video_file, language_of=_known_language)
    video_metadata['filepath'] = video_file
    video_metadata['shot_changes'] = []
    # Sound and no picture (a song, whose cover art is not a picture to edit
    # over): shown on a canvas (modules.canvas), which gives it the size and
    # rate the rest of the app reads. The project's canvas, once it is read,
    # takes the default's place (interface/startscreen.load_productionscreen).
    if 'width' not in video_metadata and video_metadata['audio_is_present']:
        video_metadata['kind'] = 'audio'
        video_metadata['codec'] = next((str(stream.get('codec_name') or '') for stream in json_result.get('streams', [])
                                        if stream.get('codec_type') == 'audio'), '')
        video_metadata['cover'] = canvas.read_cover(video_file)
        canvas.apply(video_metadata, canvas.default(video_metadata['cover']))

    return video_metadata


def import_file(filename=False, subtitle_format=False):  # , fit_to_length=False, length=.01, distribute_fixed_duration=False):
    """The subtitles in a .txt, .srt or .docx, and the file's format, for
    the Import panel to add to the project. A list of its own: the
    project's subtitles are left as they are."""
    segments = []
    if filename:
        if filename.lower().endswith(('.txt')):
            subtitle_format = 'TXT'
            with open(filename, 'rb') as txt_file:
                data = txt_file.read()
            try:
                txt_content = data.decode('utf-8-sig')
            except UnicodeDecodeError:
                # not UTF-8: an older file in the system's own code page
                txt_content = data.decode(locale.getpreferredencoding(False), errors='replace')
            segments += _plain_text_segments(txt_content)

        elif filename.lower().endswith(('.srt')):
            subtitle_format = 'SRT'
            segments += process_subtitles_file(subtitle_file=filename, subtitle_format=subtitle_format)[0]

        elif filename.lower().endswith(('.docx')):
            subtitle_format = 'DOCX'
            # a subtitle a paragraph, as plain text has one a line
            doc = Document(filename)
            segments += _plain_text_segments('\n'.join(par.text for par in doc.paragraphs))

    return segments, subtitle_format


def _ensure_dub_files_present(segments, existing_usfx_path):
    """Re-materialise any dub files referenced by `segments` whose
    absolute paths don't currently exist on disk, by copying their
    bytes out of `existing_usfx_path` (the USFX we're about to
    overwrite). No-op when `existing_usfx_path` doesn't exist or
    isn't a valid zip — first-ever save still works the old way.

    Without this rescue, a save run while the background extractor
    is still streaming dubs (or after the user cleared the cache)
    would silently produce a USFX missing those files. See the
    long comment in `save_file` for the full motivation."""
    if not existing_usfx_path or not os.path.isfile(existing_usfx_path):
        return

    missing = []  # list of (absolute_path, expected_arcname)
    extract_root = os.path.join(session.PATH_SUBTITLD_USER_CACHE, 'usfx')

    def _consider(p):
        if not p or not isinstance(p, str):
            return
        if os.path.isfile(p):
            return
        # Only ever rewrite files in an extract dir. An absolute path
        # kept from the project as it was read (a legacy project, or a
        # crafted one) can name any folder, and the bytes written come
        # from the zip.
        if not os.path.isabs(p) or not _path_inside(extract_root, p):
            return
        # Derive the arcname by finding the `assets/dubs/...` substring
        # of the absolute path. `process_subtitles_file` builds the
        # session's dub paths as `<extract_dir>/assets/dubs/<file>`,
        # so the suffix is stable across machines. Searched with `/`
        # separators, so a Windows path matches too.
        marker = '/assets/dubs/'
        posix = p.replace(os.sep, '/')
        idx = posix.find(marker)
        if idx < 0:
            return
        arcname = posix[idx + 1:]
        missing.append((p, arcname))

    for segment in segments:
        for dub in segment.get('dubbing', []) or []:
            _consider(dub.get('path'))
            for seg in dub.get('segments', []) or []:
                _consider(seg.get('path'))
                _consider(seg.get('raw_path'))

    if not missing:
        return

    try:
        with zipfile.ZipFile(existing_usfx_path, 'r') as old_zf:
            namelist = set(old_zf.namelist())
            for abs_path, arcname in missing:
                if arcname not in namelist:
                    continue
                try:
                    os.makedirs(os.path.dirname(abs_path), exist_ok=True)
                    with old_zf.open(arcname) as src, open(abs_path, 'wb') as dst:
                        shutil.copyfileobj(src, dst)
                except Exception:
                    # One bad member shouldn't block the others — the
                    # bundling loop below will still silently skip
                    # whatever we couldn't rescue, same as before.
                    pass
    except zipfile.BadZipFile:
        # Existing USFX is corrupted; nothing to rescue from. The
        # bundling loop will skip missing files as before.
        return


# Formats that keep every kind of cue, or take what they want of each.
KIND_FORMATS = ('USF', 'USFX')
# Formats of subtitles that can carry titles too, when the export asks.
TITLE_FORMATS = ('ASS', 'DFXP', 'TTML')


def _of_kinds(subtitle, kinds, leave_out=()):
    """`subtitle` with only its cues of `kinds`, the same cues, but for
    those in `leave_out`: a view, never the project changed."""
    left_out = {id(item) for item in leave_out}
    if not left_out and all(cue_kinds.kind_of(item) in kinds for item in subtitle.segments):
        return subtitle
    view = segment.Subtitle({name: getattr(subtitle, name) for name in segment.Subtitle.FIELDS})
    view.segments = [item for item in subtitle.segments
                     if cue_kinds.kind_of(item) in kinds and id(item) not in left_out]
    return view


def save_file(final_file, subtitle_format='USFX', language='en'):
    """Function to save the subtitle project. A subtitles dict and the format is given.

    The `language` argument is treated as a fallback — the document's own
    `session.SUBTITLE.language` (set on import / transcription / by the
    user) wins when present so reloading a USFX restores the language the
    user actually picked, not the UI-default.

    Reads document state through local bindings (`SUBTITLE` / `SPEAKERS`
    / `VIDEO` / `FORMAT`) that come from the calling thread's snapshot
    when one is set (background save threads), falling back to live session
    when called synchronously on the main thread. The snapshot path
    avoids racing the UI thread's edits during the write."""
    snap = getattr(_thread_snapshot, 'snapshot', None) or _active_save_snapshot
    if snap is not None:
        SUBTITLE = snap['SUBTITLE']
        SPEAKERS = snap['SPEAKERS']
        VIDEO = snap['VIDEO']
        FORMAT = snap['FORMAT']
        thumbnail = snap.get('THUMBNAIL')
        collab_members = snap.get('COLLAB') or {}
    else:
        SUBTITLE = session.SUBTITLE
        SPEAKERS = session.SPEAKERS
        VIDEO = session.VIDEO
        FORMAT = session.FORMAT
        thumbnail = None
        collab_members = collab_state.export()
    document_language = (SUBTITLE.language or '').strip()
    if document_language:
        language = document_language
    # Marks and titles are Subtitld's own (modules.cue_kinds): a format of
    # subtitles gets the subtitles, and the titles where it can draw them
    # and the export asks; USF keeps them all, and the formats that carry
    # marks take them from the whole project.
    if subtitle_format in chapters.FORMATS:
        # The marks, as chapters or a marker list (modules.chapters).
        options = FORMAT.get('options', {}) if isinstance(FORMAT, dict) else {}
        chapters.save(final_file, subtitle_format, SUBTITLE.segments, options.get('marks'),
                      duration=float(VIDEO.get('duration') or 0) or None)
        return
    if subtitle_format not in KIND_FORMATS:
        keep = {cue_kinds.SUBTITLE}
        options_asked = FORMAT.get('options', {}) if isinstance(FORMAT, dict) else {}
        if subtitle_format in TITLE_FORMATS and options_asked.get('titles'):
            keep.add(cue_kinds.TITLE)
        # A title whose theme has no look for a format of subtitles is
        # drawn only: it shows in a burned-in video alone.
        drawn_only = [item for item in SUBTITLE.segments
                      if cue_kinds.kind_of(item) == cue_kinds.TITLE and not title_themes.exportable(item)]
        SUBTITLE = _of_kinds(SUBTITLE, keep, leave_out=drawn_only)
    # `segments` may legitimately be empty — e.g. the user loaded a
    # video and clicked Save before transcribing or adding any
    # subtitles. We still want to persist the project file (video
    # reference, speakers, manifest). The old truthiness check made the
    # whole body a no-op, and the caller saw `success=True` because
    # nothing raised — UI showed "saved" while no file landed.
    if SUBTITLE.segments is not None:
        # if not final_file.lower().endswith('.' + format.lower()):
        #     final_file += '.' + format.lower()

        if 'format' not in FORMAT:
            # Write back to the live session as well so the next save
            # from the main thread sees the chosen format. Harmless when
            # FORMAT *is* the live session dict.
            FORMAT['format'] = subtitle_format
            if FORMAT is not session.FORMAT:
                session.FORMAT['format'] = subtitle_format

        # The formats of timed text only write the text and times the
        # export's options ask for (export_options): a translation, the
        # speakers' names, without formatting, shifted.
        options = FORMAT.get('options', {}) if isinstance(FORMAT, dict) else {}
        if subtitle_format in export_options.TEXT_FORMATS:
            segments = export_options.prepare(SUBTITLE.segments, options,
                                              karaoke_codes=export_options.karaoke_codes_for(subtitle_format, options))

        if subtitle_format in layouts.LAYOUTS:
            # One of the layouts (modules.layouts): frames at the export's
            # rate, the video's, else 25.
            layouts.save(final_file, segments, subtitle_format,
                         fps=float(options.get('fps') or VIDEO.get('framerate') or 25.0),
                         encoding=options.get('encoding') if options.get('encoding') in export_options.ENCODINGS else None,
                         line_end=export_options.LINE_ENDS.get(options.get('line_ends'), '\n'))

        elif subtitle_format == 'SRT':
            srt.save(final_file, segments,
                     encoding=options.get('encoding') if options.get('encoding') in export_options.ENCODINGS else 'utf-8',
                     line_end=export_options.LINE_ENDS.get(options.get('line_ends'), '\n'))

        elif subtitle_format == 'VTT':
            # Speakers as voice tags when the export asks for them.
            webvtt.save(final_file, segments, voices=options.get('speakers') == 'voice', video_url=SUBTITLE.video_url,
                        numbers=options.get('vtt_layout') == 'numbered')

        elif subtitle_format == 'HLS':
            # The playlist and its WebVTT segments, in a folder beside it,
            # for as long as the video lasts.
            hls.save(final_file, segments,
                     duration=float(options.get('segment_duration') or hls.SEGMENT_DURATION),
                     mpegts=int(options.get('mpegts', hls.MPEGTS) or 0),
                     voices=options.get('speakers') == 'voice',
                     total=float(VIDEO.get('duration') or 0) if VIDEO.get('filepath') else 0.0)

        elif subtitle_format in ('CMFT', 'DASH'):
            # A CMAF text track, WebVTT or TTML in the profile asked for, or
            # a DASH manifest with its segments in a folder beside it; in the
            # language of the text written, for as long as the video lasts.
            carriage = options.get('mp4_text') if options.get('mp4_text') in isobmff_text.CARRIAGES else 'wvtt'
            (isobmff_text.save if subtitle_format == 'CMFT' else isobmff_text.save_dash)(
                final_file, segments, codec='wvtt' if carriage == 'wvtt' else 'stpp',
                duration=float(options.get('segment_duration') or isobmff_text.SEGMENT_DURATION),
                language=options.get('language') if options.get('text') == 'translation' and options.get('language')
                else language,
                voices=options.get('speakers') == 'voice',
                profile=carriage if carriage != 'wvtt' else 'imsc1.1',
                look=options.get('look') if options.get('look') in ttml.LOOKS else 'clean',
                preview=subtitle_styles.preview_look(), metadata=SUBTITLE.metadata,
                total=float(VIDEO.get('duration') or 0) if VIDEO.get('filepath') else 0.0)

        elif subtitle_format in ['DFXP', 'TTML'] and options.get('profile') in ttml.IMAGE_PROFILES:
            # IMSC's Image Profile: each subtitle drawn as the preview draws
            # it, a PNG in a folder beside the file, its words as alt text.
            # The pictures are the video's size, else a 1920x1080 one.
            from subtitld.interface import subtitle_pictures
            size = (int(session.VIDEO.get('width') or 0) or 1920, int(session.VIDEO.get('height') or 0) or 1080)
            stem = os.path.splitext(os.path.basename(final_file))[0]
            folder = os.path.join(os.path.dirname(os.path.abspath(final_file)), f'{stem}_pictures')
            pictures = subtitle_pictures.draw(segments, size, folder)
            for picture in pictures:
                picture['href'] = f'{stem}_pictures/{os.path.basename(picture["path"])}'
            with open(final_file, 'w', encoding='utf-8', newline='\n') as ttml_file:
                ttml_file.write(ttml.write_images(
                    pictures, size,
                    language=options.get('language') if options.get('text') == 'translation' and options.get('language')
                    else language,
                    profile=options['profile'], metadata=SUBTITLE.metadata))

        elif subtitle_format == 'CDG':
            # CD+G karaoke graphics, a page a subtitle wiped as it is sung,
            # as long as the video; MP3+G: the video's sound beside it as an
            # MP3 by the same name, when the export asks.
            cdg.save(final_file, segments, duration=float(VIDEO.get('duration') or 0))
            if options.get('cdg_mp3') and VIDEO.get('filepath') and os.path.isfile(VIDEO['filepath']):
                subprocess.run([str(session.FFMPEG_EXECUTABLE), '-hide_banner', '-loglevel', 'error', '-y',
                                '-i', VIDEO['filepath'], '-vn', '-codec:a', 'libmp3lame', '-q:a', '2',
                                os.path.splitext(final_file)[0] + '.mp3'],
                               check=True, capture_output=True, startupinfo=session.STARTUPINFO)

        elif subtitle_format in ('VOBSUB', 'PGS', 'DVDSUP'):
            # A DVD's VobSub or SUP and a Blu-ray's PGS: each subtitle drawn
            # as the preview draws it, then cut to the colours the disc's
            # pictures hold. PGS on the video's frame, else a 1920x1080 one;
            # VobSub and SUP on DVD's PAL or NTSC frame as the export asks,
            # else the video's, else the DVD frame of its rate. The drawings go once
            # they are encoded.
            from subtitld.interface import subtitle_pictures
            width, height = int(VIDEO.get('width') or 0), int(VIDEO.get('height') or 0)
            if subtitle_format == 'PGS':
                size = (width or 1920, height or 1080)
            else:
                size = vobsub.frame_size(options.get('vobsub_size'), width, height, VIDEO.get('framerate'))
            with tempfile.TemporaryDirectory(prefix='subtitld-pictures-') as folder:
                drawn = subtitle_pictures.draw(segments, size, folder)
                pictures = (dict(picture, rgba=subtitle_pictures.rgba(picture['path'])) for picture in drawn)
                if subtitle_format == 'PGS':
                    pgs.save(final_file, pictures, size, fps=VIDEO.get('framerate'))
                elif subtitle_format == 'DVDSUP':
                    # A DVD's .sup, its palette in an .ifo beside it.
                    dvdsup.save(final_file, pictures, size,
                                language=options.get('language') if options.get('text') == 'translation'
                                and options.get('language') else language)
                else:
                    vobsub.save(final_file, pictures, size,
                                language=options.get('language') if options.get('text') == 'translation'
                                and options.get('language') else language)

        elif subtitle_format in ['DFXP', 'TTML']:
            # In the language of the text written: a translation's alone, the
            # original's otherwise. Speakers as agents when the export asks.
            # SMPTE-TT states the video's frame rate, and carries the
            # subtitles as CEA-608 captions too when the export asks.
            profile = options.get('profile') if options.get('profile') in ttml.PROFILES else 'ttml1'
            extra = {}
            if profile == 'smpte-tt':
                if VIDEO.get('framerate'):
                    extra['fps'] = float(VIDEO['framerate'])
                extra['tunnel'] = bool(options.get('tunnel_608'))
            # DAPT is a script of the whole subtitle: its text in the
            # project's language, every translation beside it, every
            # speaker a character, the dubs heard, whatever the export asks
            # of the text.
            if profile == 'dapt':
                segments = export_options.prepare(SUBTITLE.segments, dict(options, text='original', speakers='none'))
                options = dict(options, text='original')
                # The recordings linked or held in the script itself.
                if options.get('dapt_audio') in ttml.DAPT_AUDIO:
                    extra['audio'] = options['dapt_audio']
            # EBU-TT is timed in timecode where there is a frame rate (the
            # video's, else the STL's it came from), from the programme
            # start the file was opened with; in media time without one.
            if profile == 'ebu-tt':
                stl = (SUBTITLE.metadata or {}).get('stl') or {}
                stl_rate = {'STL25.01': 25.0, 'STL30.01': 30000 / 1001}.get(stl.get('DFC'))
                rate = float(VIDEO.get('framerate') or 0) or stl_rate
                if rate:
                    extra['fps'] = rate
                    programme = stl.get('TCP', '')
                    extra['start'] = options.get('start') or (
                        ':'.join(programme[i:i + 2] for i in range(0, 8, 2)) if len(programme) == 8 else None)
            # Titles, where the export asks for them, as cues at their place
            # in their theme's font, size and colour (modules.title_themes).
            segments = [title_themes.as_subtitle(segment) if segment.get('kind') == cue_kinds.TITLE else segment
                        for segment in segments]
            ttml.save(final_file, segments,
                      language=options.get('language') if options.get('text') == 'translation' and options.get('language')
                      else language,
                      agents=options.get('speakers') == 'voice',
                      look=options.get('look') if options.get('look') in ttml.LOOKS else 'clean',
                      preview=subtitle_styles.preview_look(),
                      profile=profile, metadata=SUBTITLE.metadata,
                      namespace=options.get('ttml_namespace') if options.get('ttml_namespace') in ttml.NAMESPACES else 'ttml',
                      **extra)

        elif subtitle_format == 'SAMI':
            # A class for each language written: the original's, the
            # translation's, or both, the translation a second language
            # players offer (with only the subtitles it has).
            names = {code: name for name, code in session.LANGUAGE_DICT_LIST.items()}
            translation = options.get('language') or ''
            if options.get('text') == 'both' and translation:
                translated = [segment for segment in export_options.prepare(SUBTITLE.segments, dict(options, text='translation'))
                              if str((segment.get('translations') or {}).get(translation) or '').strip()]
                tracks = [(language, names.get(language, language),
                           export_options.prepare(SUBTITLE.segments, dict(options, text='original'))),
                          (translation, names.get(translation, translation), translated)]
            else:
                written = translation if options.get('text') == 'translation' and translation else language
                tracks = [(written, names.get(written, written), segments)]
            sami.save(final_file, tracks, sources=options.get('speakers') == 'voice',
                      encoding=options.get('encoding') if options.get('encoding') in export_options.ENCODINGS else 'utf-8',
                      line_end=export_options.LINE_ENDS.get(options.get('line_ends'), '\n'),
                      layout=options.get('sami_layout') if options.get('sami_layout') in sami.LAYOUTS else 'sami')

        elif subtitle_format == 'SCC':
            # Captions the way the export asks for them (pop-on, roll-up or
            # paint-on, in CC1 or CC2), in drop-frame timecode unless it asks
            # otherwise; speakers as captioners mark them when it asks.
            scc.save(final_file, segments, drop_frame=options.get('timecode') != 'non-drop',
                     speaker_changes=options.get('speakers') == 'voice',
                     mode=options.get('caption_mode') or 'pop', channel=options.get('caption_channel') or 1)

        elif subtitle_format == 'ASS':
            # Sized to the video, in the export's look; .ssa as SSA v4.
            ass.save(final_file, segments, VIDEO.get('width'), VIDEO.get('height'),
                     look=options.get('look') if options.get('look') in ass.LOOKS else 'clean',
                     preview=subtitle_styles.preview_look(), attachments=SUBTITLE.attachments,
                     video_url=SUBTITLE.video_url)

        elif subtitle_format == 'MCC':
            # Captions the way the export asks for them, in CEA-608 and
            # CEA-708 (or CEA-608 alone), a packet a frame, at the export's
            # frame rate (the video's); speakers as captioners mark them. A
            # translation asked for as well gets a CEA-708 service of its own.
            rate = options.get('mcc_rate') if options.get('mcc_rate') in mcc.RATES else mcc.rate_for(VIDEO.get('framerate'))
            services = {}
            if options.get('caption_service_language'):
                beside = export_options.prepare(SUBTITLE.segments, dict(
                    options, text='translation', language=options['caption_service_language']))
                services = {2: beside}
            # OP-47 asked for: the same subtitles as a teletext page beside them.
            teletext_tracks = [{'segments': segments, 'language': SUBTITLE.language or ''}] \
                if options.get('mcc_captions') == 'op47' else None
            mcc.save(final_file, segments, rate=rate or '29.97DF', speaker_changes=options.get('speakers') == 'voice',
                     captions='608' if options.get('mcc_captions') == '608' else 'both',
                     mode=options.get('caption_mode') or 'pop', channel=options.get('caption_channel') or 1,
                     services=services, teletext_tracks=teletext_tracks)

        elif subtitle_format == 'STL':
            # In the language of the text written; frames at the export's rate
            # (the video's, else 25), for teletext or open subtitles, from the
            # programme start it asks.
            video_rate = float(VIDEO.get('framerate') or 25)
            ebustl.save(final_file, segments,
                        fps=int(options.get('stl_fps') or (30 if abs(video_rate - 30) < 0.1 or abs(video_rate - 60) < 0.1 else 25)),
                        display=options.get('display') if options.get('display') in ebustl.DISPLAYS else 'teletext',
                        start=options.get('start') if options.get('start') in ebustl.STARTS else ebustl.STARTS[0],
                        language=options.get('language') if options.get('text') == 'translation' and options.get('language')
                        else language,
                        title=os.path.splitext(os.path.basename(VIDEO.get('filepath')))[0] if VIDEO.get('filepath')
                        else (SUBTITLE.metadata or {}).get('title')
                        or os.path.splitext(os.path.basename(final_file))[0],
                        gsi=(SUBTITLE.metadata or {}).get('stl'))

        elif subtitle_format in dvd_scripts.SESSION_FORMATS:
            # The DVD authoring scripts: frames at the export's rate (the
            # video's, else 25), drop-frame where asked and the format has
            # it, in the layout and under the header the file was opened
            # with, else the format's own.
            dvd_scripts.save(final_file, segments, dvd_scripts.SESSION_FORMATS[subtitle_format],
                             fps=float(options.get('fps') or VIDEO.get('framerate') or dvd_scripts.DEFAULT_FPS),
                             drop=options.get('timecode') == 'drop',
                             layout=options.get('script_layout'), header=options.get('script_header'),
                             encoding=options.get('encoding') if options.get('encoding') in export_options.ENCODINGS else 'utf-8',
                             line_end=export_options.LINE_ENDS.get(options.get('line_ends'), '\n'),
                             title=os.path.splitext(os.path.basename(VIDEO.get('filepath') or final_file))[0])

        elif subtitle_format == 'AVID':
            # Avid SubCap: frames at the export's rate (the video's, else
            # 25), drop-frame at 29.97 and 59.94 unless it asks otherwise,
            # from the timeline start it asks; the plain text, in the
            # export's encoding and line ends.
            avid_subcap.save(final_file, segments, fps=float(options.get('fps') or VIDEO.get('framerate') or avid_subcap.DEFAULT_FPS),
                             drop=options.get('timecode') != 'non-drop',
                             start=options.get('timeline_start') if options.get('timeline_start') in avid_subcap.STARTS
                             else avid_subcap.STARTS[0],
                             encoding=options.get('encoding') if options.get('encoding') in export_options.ENCODINGS else 'utf-8',
                             line_end=export_options.LINE_ENDS.get(options.get('line_ends'), '\n'))

        elif subtitle_format == 'FCPXML':
            # A Final Cut Pro project of captions: a role for each language
            # written (the original and the translation, when the export
            # asks for both, as two caption languages), on the frames of the
            # export's rate (the video's), from the timeline start it asks.
            translation = options.get('language') or ''
            if options.get('text') == 'both' and translation:
                tracks = [(language, export_options.prepare(SUBTITLE.segments, dict(options, text='original'))),
                          (translation, [segment for segment in export_options.prepare(
                              SUBTITLE.segments, dict(options, text='translation'))
                              if str((segment.get('translations') or {}).get(translation) or '').strip()])]
            else:
                tracks = [(translation if options.get('text') == 'translation' and translation else language, segments)]
            fcpxml.save(final_file, tracks, fps=float(options.get('fps') or VIDEO.get('framerate') or fcpxml.DEFAULT_FPS),
                        drop=options.get('timecode') != 'non-drop',
                        start=options.get('timeline_start') if options.get('timeline_start') in fcpxml.STARTS
                        else fcpxml.STARTS[0],
                        title=os.path.splitext(os.path.basename(VIDEO.get('filepath') or final_file.rstrip('/\\')))[0],
                        width=VIDEO.get('width') or 1920, height=VIDEO.get('height') or 1080,
                        layout=options.get('fcpxml_layout') if options.get('fcpxml_layout') in fcpxml.LAYOUTS else 'captions')

        elif subtitle_format == 'BDN':
            # A Blu-ray's authoring files: each subtitle drawn as the
            # preview draws it, a PNG beside the XML named after it (as
            # BDSup2Sub names them), on a picture the video's size, else a
            # 1920x1080 one; times at the export's rate, else the video's
            # nearest a Blu-ray plays.
            from subtitld.interface import subtitle_pictures
            size = (int(VIDEO.get('width') or 0) or bdn.DEFAULT_SIZE[0],
                    int(VIDEO.get('height') or 0) or bdn.DEFAULT_SIZE[1])
            stem = os.path.splitext(os.path.basename(final_file))[0]
            pictures = subtitle_pictures.draw(segments, size, os.path.dirname(os.path.abspath(final_file)),
                                              stem=f'{stem}_')
            for picture in pictures:
                picture['href'] = os.path.basename(picture['path'])
            bdn.save(final_file, pictures, size, **bdn_options(options, language, final_file, SUBTITLE, VIDEO))

        elif subtitle_format in picture_indexes.FORMATS:
            # Scenarist's and SON's BMPs, DOST's, spumux's, Timed Images',
            # Final Cut Pro's and Rhozet's PNGs: each subtitle drawn as the
            # preview draws it, the images beside the index, named after it.
            # The DVD tools' on DVD's PAL or NTSC frame as the export asks
            # (else the video's, else the DVD frame of its rate), the others
            # on the video's, else a 1920x1080 one.
            from subtitld.interface import subtitle_pictures
            width, height = int(VIDEO.get('width') or 0), int(VIDEO.get('height') or 0)
            if subtitle_format in picture_indexes.DVD_FORMATS:
                size = vobsub.frame_size(options.get('vobsub_size'), width, height, VIDEO.get('framerate'))
            else:
                size = (width or picture_indexes.DEFAULT_SIZE[0], height or picture_indexes.DEFAULT_SIZE[1])
            with tempfile.TemporaryDirectory(prefix='subtitld-pictures-') as folder:
                drawn = subtitle_pictures.draw(segments, size, folder)
                pictures = [dict(picture, rgba=subtitle_pictures.rgba(picture['path'])) for picture in drawn]
                picture_indexes.save(final_file, subtitle_format, pictures, size, fps=VIDEO.get('framerate'))

        elif subtitle_format == 'DCP' and options.get('dcp_content') == 'pictures':
            # A cinema's subtitles as pictures: each drawn as the preview
            # draws it, on a picture the video's size, else 1920x1080, a
            # PNG beside the XML. Interop's <Image> names it by its file;
            # SMPTE's by a urn:uuid, and its PNG is <uuid>.png, loose, for a
            # mastering tool to wrap with the XML into the MXF SMPTE asks for.
            from subtitld.interface import subtitle_pictures
            size = (int(VIDEO.get('width') or 0) or 1920, int(VIDEO.get('height') or 0) or 1080)
            standard = options.get('dcp_standard') if options.get('dcp_standard') in dcp.STANDARDS else dcp.SMPTE
            folder = os.path.dirname(os.path.abspath(final_file))
            stem = os.path.splitext(os.path.basename(final_file))[0]
            # The PNGs a SMPTE reel written here before named by UUID: its
            # own, which a new export would leave behind under other names.
            if os.path.isfile(final_file) and dcp.is_dcp(final_file):
                try:
                    earlier = dcp.read_images(final_file)[0]
                except (OSError, ValueError):
                    earlier = []
                for image in earlier:
                    if image['href'].lower().startswith('urn:uuid:'):
                        named = os.path.join(folder, dcp.image_files(image['href'])[0])
                        if os.path.isfile(named):
                            os.remove(named)
            pictures = subtitle_pictures.draw(segments, size, folder, stem=f'{stem}_')
            for picture in pictures:
                if standard == dcp.SMPTE:
                    identifier = str(uuid.uuid4())
                    renamed = os.path.join(folder, f'{identifier}.png')
                    os.replace(picture['path'], renamed)
                    picture['path'], picture['href'] = renamed, f'urn:uuid:{identifier}'
                else:
                    picture['href'] = os.path.basename(picture['path'])
            dcp.save_images(final_file, pictures, size, standard=standard,
                            fps=options.get('dcp_fps') if options.get('dcp_fps') in dcp.RATES
                            else dcp.rate_for(VIDEO.get('framerate')),
                            language=options.get('language') if options.get('text') == 'translation'
                            and options.get('language') else language,
                            title=(SUBTITLE.metadata or {}).get('title')
                            or os.path.splitext(os.path.basename(VIDEO.get('filepath') or final_file))[0])

        elif subtitle_format == 'DCP':
            # Interop or SMPTE as the export asks (the generation of a file
            # opened, for its next save); a SMPTE reel's frames at the
            # export's rate, else the video's nearest, else 24; in the
            # language of the text written, for the film the file was for,
            # else the video.
            dcp.save(final_file, segments,
                     standard=options.get('dcp_standard') if options.get('dcp_standard') in dcp.STANDARDS else dcp.SMPTE,
                     generation=options.get('dcp_smpte') if options.get('dcp_smpte') in dcp.SMPTE_GENERATIONS else '2010',
                     fps=options.get('dcp_fps') if options.get('dcp_fps') in dcp.RATES else dcp.rate_for(VIDEO.get('framerate')),
                     language=options.get('language') if options.get('text') == 'translation' and options.get('language')
                     else language,
                     title=(SUBTITLE.metadata or {}).get('title')
                     or os.path.splitext(os.path.basename(VIDEO.get('filepath') or final_file))[0])

        elif subtitle_format == 'CAP':
            # Frames at the export's rate, or the video's, else 25: the file
            # does not say which.
            cheetahcap.save(final_file, segments, fps=float(options.get('fps') or VIDEO.get('framerate') or 25))

        elif subtitle_format == 'LAMBDACAP':
            # Frames at the export's rate, or the video's, else 30; drop-frame
            # at 29.97 and 59.94 unless it asks otherwise; in the encoding the
            # file opened was in, else UTF-8 with a byte order mark.
            lambdacap.save(final_file, segments, fps=float(options.get('fps') or VIDEO.get('framerate') or lambdacap.DEFAULT_FPS),
                           drop=options.get('timecode') != 'non-drop',
                           encoding=options.get('lambda_encoding') or 'utf-8-sig')

        elif subtitle_format == 'EZTXML':
            # Cued in the time code standard of the export's rate (the
            # video's, else 25): 30drop at 29.97, 60drop at 59.94.
            eztitles.save(final_file, segments, fps=float(options.get('fps') or VIDEO.get('framerate') or 25))

        elif subtitle_format == 'AYATO':
            # Frames from the start at the export's rate (the video's, else 25).
            ayato.save(final_file, segments, fps=float(options.get('fps') or VIDEO.get('framerate') or 25))

        elif subtitle_format in ('SOFTNI', 'SOFTNICOLON'):
            # Frames of a second at the export's rate, in *TIMING* too.
            softni.save(final_file, segments, fps=float(options.get('fps') or VIDEO.get('framerate') or 25),
                        separator=softni.COLON if subtitle_format == 'SOFTNICOLON' else softni.PERIOD)

        elif subtitle_format in ('SWIFTTEXT', 'SWIFTNUMBERS', 'SWIFTNUMBERSDURATION', 'XIF', 'SIF'):
            # Softel Swift: frames of a second at the export's rate; XIF and
            # SIF name the project (its title, else the video's name).
            kind = {'SWIFTTEXT': 'duration', 'SWIFTNUMBERS': 'number', 'SWIFTNUMBERSDURATION': 'number-duration',
                    'XIF': 'xif', 'SIF': 'sif'}[subtitle_format]
            swift.save(final_file, segments, kind, fps=float(options.get('fps') or VIDEO.get('framerate') or 25),
                       title=(SUBTITLE.metadata or {}).get('title')
                       or os.path.splitext(os.path.basename(VIDEO.get('filepath') or final_file))[0])

        elif subtitle_format == 'CHEETAHASC':
            # Drop-frame at 29.97 and 59.94, else frames of a second.
            cheetahcap.save_asc(final_file, segments, fps=float(options.get('fps') or VIDEO.get('framerate') or 25))

        elif subtitle_format == 'CAPMAKER':
            # Frames of a second at the export's rate (the video's, else 25).
            caption_vendors.save_capmaker(final_file, segments, fps=float(options.get('fps') or VIDEO.get('framerate') or 25))

        elif subtitle_format == 'DCPMXF':
            # A SMPTE DCP's subtitle track file (ST 429-5): the reel, text or
            # pictures, wrapped with its PNGs, at the reel's rate; the
            # track file's duration to the last subtitle's end.
            fps = options.get('dcp_fps') if options.get('dcp_fps') in dcp.RATES else dcp.rate_for(VIDEO.get('framerate'))
            reel_language = options.get('language') if options.get('text') == 'translation' and options.get('language') \
                else language
            title = (SUBTITLE.metadata or {}).get('title') or \
                os.path.splitext(os.path.basename(VIDEO.get('filepath') or final_file))[0]
            identifier = uuid.uuid4()
            resources = []
            if options.get('dcp_content') == 'pictures':
                from subtitld.interface import subtitle_pictures
                size = (int(VIDEO.get('width') or 0) or 1920, int(VIDEO.get('height') or 0) or 1080)
                folder = tempfile.mkdtemp(prefix='subtitld-dcp-mxf-')
                try:
                    pictures = subtitle_pictures.draw(segments, size, folder, stem='picture_')
                    for picture in pictures:
                        picture_id = uuid.uuid4()
                        with open(picture['path'], 'rb') as png_file:
                            resources.append((picture_id, 'image/png', png_file.read()))
                        picture['href'] = f'urn:uuid:{picture_id}'
                finally:
                    shutil.rmtree(folder, ignore_errors=True)
                reel = dcp.write_images(pictures, size, standard=dcp.SMPTE, fps=fps, language=reel_language, title=title,
                                        identifier=identifier)
            else:
                reel = dcp.write(segments, standard=dcp.SMPTE, fps=fps, language=reel_language, title=title,
                                 identifier=identifier)
            last = max([float(segment.get('end', 0)) for segment in segments] or [0])
            with open(final_file, 'wb') as mxf_file:
                mxf_file.write(mxf.write_timed_text(reel.encode('utf-8'), resources, (fps, 1), int(math.ceil(last * fps)),
                                                    dcp.SMPTE_NAMESPACE, identifier, mxf.DCP))

        elif subtitle_format == 'IMSCMXF':
            # IMF's timed text track file: an IMSC 1.1 document in an ST
            # 429-5 track file laid out as IMF's are, at the video's rate
            # (else 24), to the last subtitle's end. Its descriptor names the
            # document's IMSC profile, not TTML's namespace: ST 2067-2 has it
            # so, asdcplib writes it so and bmx refuses any other value.
            rate = _edit_rate(VIDEO.get('framerate') or options.get('fps') or 24)
            document = ttml.write(segments, language=options.get('language') if options.get('text') == 'translation'
                                  and options.get('language') else language,
                                  agents=options.get('speakers') == 'voice',
                                  look=options.get('look') if options.get('look') in ttml.LOOKS else 'clean',
                                  preview=subtitle_styles.preview_look(), profile='imsc1.1',
                                  metadata=SUBTITLE.metadata)
            last = max([float(segment.get('end', 0)) for segment in segments] or [0])
            with open(final_file, 'wb') as mxf_file:
                mxf_file.write(mxf.write_timed_text(document.encode('utf-8'), [], rate,
                                                    int(math.ceil(last * rate[0] / rate[1])),
                                                    'http://www.w3.org/ns/ttml/profile/imsc1.1/text', None, mxf.IMF))

        elif subtitle_format == 'STLMXF':
            # EBU STL in MXF (SMPTE ST 2075): the STL written as a .stl is,
            # in a Generic Stream, its language and programme start in the
            # descriptor.
            video_rate = float(VIDEO.get('framerate') or 25)
            stl_language = options.get('language') if options.get('text') == 'translation' and options.get('language') \
                else language
            stl_start = options.get('start') if options.get('start') in ebustl.STARTS else ebustl.STARTS[0]
            stl_fps = int(options.get('stl_fps') or (30 if abs(video_rate - 30) < 0.1 or abs(video_rate - 60) < 0.1 else 25))
            stl = ebustl.write(segments, fps=stl_fps,
                               display=options.get('display') if options.get('display') in ebustl.DISPLAYS else 'teletext',
                               start=stl_start, language=stl_language,
                               title=(SUBTITLE.metadata or {}).get('title')
                               or os.path.splitext(os.path.basename(VIDEO.get('filepath') or final_file))[0],
                               gsi=(SUBTITLE.metadata or {}).get('stl'))
            hours = int(stl_start[:2])
            reference = hours * 3600 * stl_fps
            last = max([float(segment.get('end', 0)) for segment in segments] or [0])
            with open(final_file, 'wb') as mxf_file:
                mxf_file.write(mxf.write_stl(stl, language=export_options.language_tag(stl_language), reference=reference,
                                             duration=int(math.ceil(last * (stl_fps if stl_fps == 25 else 30000 / 1001)))))

        elif subtitle_format == 'EDL':
            # A CMX 3600 EDL: frames at the export's rate (the video's, else
            # 25), drop-frame at 29.97 and 59.94 unless asked otherwise,
            # from the timeline start asked, the subtitles as events,
            # locators or markers.
            edl.save(final_file, segments, fps=float(options.get('fps') or VIDEO.get('framerate') or edl.DEFAULT_FPS),
                     drop=options.get('timecode') != 'non-drop',
                     start=options.get('timeline_start') if options.get('timeline_start') in avid_subcap.STARTS
                     else avid_subcap.STARTS[0],
                     style=options.get('edl_style') if options.get('edl_style') in edl.STYLES else 'events',
                     title=(SUBTITLE.metadata or {}).get('title')
                     or os.path.splitext(os.path.basename(VIDEO.get('filepath') or final_file))[0])

        elif subtitle_format == 'EDIUS':
            # EDIUS's marker list: the XML of version 4 for a .xml, else the
            # CSV in the version it was opened in (3 for a new one); frames
            # at the export's rate, or milliseconds as the file had them.
            version = 4 if final_file.lower().endswith('.xml') else (
                options.get('marker_version') if options.get('marker_version') in (2, 3) else 3)
            markers.save(final_file, segments, kind='edius', fps=float(options.get('fps') or VIDEO.get('framerate') or 25),
                         version=version, units='ms' if options.get('marker_units') == 'ms' else 'frames')

        elif subtitle_format == 'PREMIERE':
            # Premiere's marker CSV: frames at the export's rate, drop-frame
            # where asked at 29.97 and 59.94.
            markers.save(final_file, segments, kind='premiere', fps=float(options.get('fps') or VIDEO.get('framerate') or 25),
                         drop=options.get('timecode') == 'drop')

        elif subtitle_format == 'DETX':
            # A Cappella DetX: a line each subtitle, a role each speaker in
            # the speaker's colour, the header, loops and shots of the file
            # opened, frames at its rate (the export's, the video's, else 25).
            detx.save(final_file, segments, fps=float(options.get('fps') or VIDEO.get('framerate') or detx.DEFAULT_FPS),
                      metadata=(SUBTITLE.metadata or {}).get('detx'), speakers=SPEAKERS,
                      title=(SUBTITLE.metadata or {}).get('title')
                      or os.path.splitext(os.path.basename(VIDEO.get('filepath') or final_file))[0])

        elif subtitle_format == 'TTXT':
            # An MP4 text track's samples, the stream the video's size.
            ttxt.save(final_file, segments, width=VIDEO.get('width'), height=VIDEO.get('height'))

        elif subtitle_format in ('TEXTGRID', 'EAF', 'TRS', 'EXB', 'CHAT'):
            # Transcripts: plain text; the speakers as the format keeps
            # them (tiers, participants) when the export asks for them, the
            # video as the media they are linked to.
            by_speaker = options.get('speakers') == 'voice'
            media = VIDEO.get('filepath') or ''
            stem = os.path.splitext(os.path.basename(media or final_file))[0]
            if subtitle_format == 'TEXTGRID':
                transcripts.save_textgrid(final_file, segments, by_speaker)
            elif subtitle_format == 'CHAT':
                transcripts.save_chat(final_file, segments, language, by_speaker, stem if media else None,
                                      video=bool(VIDEO.get('width')))
            elif subtitle_format == 'EAF':
                annotation.save_eaf(final_file, segments, language, by_speaker, media or None)
            elif subtitle_format == 'TRS':
                annotation.save_trs(final_file, segments, language, by_speaker, media or None)
            else:
                annotation.save_exb(final_file, segments, by_speaker, media or None, stem)

        elif subtitle_format == 'CTM':
            # A word a line: the recording the video's name.
            transcripts.save_ctm(final_file, segments, os.path.splitext(os.path.basename(VIDEO.get('filepath') or final_file))[0])

        elif subtitle_format == 'AUDACITY':
            audacity.save(final_file, segments)

        elif subtitle_format == 'AENEAS':
            aeneas.save(final_file, segments, language)

        elif subtitle_format == 'TMX':
            # The original and every translation, side by side: the text
            # option does not apply.
            from subtitld import __version__
            tmx.save(final_file, export_options.prepare(SUBTITLE.segments, dict(options, text='original')),
                     language, __version__)

        elif subtitle_format == 'CAVENA890':
            # In the character table of the text's language; frames at the
            # export's rate (the video's, else 25), from the programme start
            # it asks; the project's title, else the video's name.
            cavena890.save(final_file, segments, fps=float(options.get('fps') or VIDEO.get('framerate') or 25),
                           language=options.get('language') if options.get('text') == 'translation' and options.get('language')
                           else language,
                           title=(SUBTITLE.metadata or {}).get('title')
                           or os.path.splitext(os.path.basename(VIDEO.get('filepath') or final_file))[0],
                           start=options.get('start') if options.get('start') in cavena890.STARTS else cavena890.STARTS[0])

        elif subtitle_format in ('PAC', 'FPC'):
            # Frames at the export's rate (the video's, else 25); PAC in the
            # code page it asks for when the text fits it, else the one the
            # text's language or characters ask for; UniPac in UTF-8.
            pac.save(final_file, segments,
                     fps=float(options.get('fps') or VIDEO.get('framerate') or pac.DEFAULT_FPS),
                     code_page=options.get('pac_code_page') or 'auto', unicode=subtitle_format == 'FPC',
                     language=options.get('language') if options.get('text') == 'translation' and options.get('language')
                     else language)

        elif subtitle_format == 'BCC':
            # Bilibili's: plain text, the player's default look, no overlaps.
            json_subtitles.save_bilibili(final_file, segments)

        elif subtitle_format == 'SBV':
            # Plain text, as SBV has no formatting; speakers as YouTube asks
            # them written when the export asks.
            sbv.save(final_file, segments, speakers=options.get('speakers') == 'voice')

        elif subtitle_format == 'SUBVIEWER2':
            # Hundredths and "[br]", under the header the file opened had,
            # in the export's encoding and line ends.
            sbv.save_subviewer2(final_file, segments, options.get('subviewer_header') or '',
                                encoding=options.get('encoding') if options.get('encoding') in export_options.ENCODINGS else 'utf-8',
                                line_end=export_options.LINE_ENDS.get(options.get('line_ends'), '\n'))

        elif subtitle_format == 'SUB':
            # MicroDVD counts in frames: the export's frame rate, or the
            # video's, which its first line declares; in the export's encoding
            # and line ends.
            microdvd.save(final_file, segments, float(options.get('fps') or VIDEO.get('framerate') or 25),
                          encoding=options.get('encoding') if options.get('encoding') in export_options.ENCODINGS else 'utf-8',
                          line_end=export_options.LINE_ENDS.get(options.get('line_ends'), '\n'))

        elif subtitle_format == 'LRC':
            # Lyrics, with the ID tags the file opened had, in the export's
            # encoding and line ends, its moments as it had them; the
            # speakers as Walaoke's parts when the export asks for their way.
            lrc.save(final_file, segments, metadata=SUBTITLE.metadata,
                     encoding=options.get('encoding') if options.get('encoding') in export_options.ENCODINGS else 'utf-8',
                     line_end=export_options.LINE_ENDS.get(options.get('line_ends'), '\n'),
                     walaoke=options.get('speakers') == 'voice',
                     dialect=options.get('lrc_times') if options.get('lrc_times') in lrc.DIALECTS else 'hundredths')

        elif subtitle_format == 'ULTRASTAR':
            # A song: the headers it was opened with (its BPM and GAP, so no
            # note moves), else new ones naming the video as its audio, and
            # the video's name as its title when it has none.
            metadata = dict(SUBTITLE.metadata or {})
            video_name = os.path.basename(VIDEO.get('filepath') or '')
            metadata.setdefault('title', os.path.splitext(video_name or os.path.basename(final_file))[0])
            ultrastar.save(final_file, segments, metadata=metadata, headers=metadata.get('ultrastar'),
                           audio=video_name)

        elif subtitle_format == 'KBP':
            # A Karaoke Builder Studio project: the template it was opened
            # with, else kbputils' default, the video as its song.
            kbp.save(final_file, segments, metadata=SUBTITLE.metadata,
                     audio=os.path.basename(VIDEO.get('filepath') or ''))

        elif subtitle_format == 'TEXTST':
            # A Blu-ray's TextST, in a transport stream of its own, on a
            # plane the video's size (else 1920x1080), its language the
            # text's.
            textst.save(final_file, segments, size=(int(VIDEO.get('width') or 0), int(VIDEO.get('height') or 0)),
                        language=usf.iso639_2(options.get('language') if options.get('text') == 'translation'
                                              and options.get('language') else language) or 'und')

        elif subtitle_format == 'KATE':
            # Ogg Kate, alone in its file: the category it was opened with
            # (subtitles, SUB, without one), the canvas the video's size.
            kate.save(final_file, segments,
                      language=options.get('language') if options.get('text') == 'translation' and options.get('language')
                      else language, category=options.get('kate_category') or 'SUB',
                      width=int(VIDEO.get('width') or 0), height=int(VIDEO.get('height') or 0))

        elif subtitle_format in ('KAR', 'MIDI'):
            # The words of a karaoke song, with the music of the MIDI file it
            # was opened from when that is still there; else words alone, the
            # video's name as the title when it has none. MIDI: as lyric
            # events, not KAR's text events.
            source = None
            if options.get('kar_source') and os.path.isfile(options['kar_source']):
                with open(options['kar_source'], 'rb') as source_file:
                    source = source_file.read()
                if not kar.is_midi(source):
                    source = None
            metadata = dict(SUBTITLE.metadata or {})
            metadata.setdefault('title', os.path.splitext(os.path.basename(VIDEO.get('filepath') or final_file))[0])
            kar.save(final_file, segments, metadata=metadata, source=source, lyrics=subtitle_format == 'MIDI')

        elif subtitle_format == 'CAPTIONATE' and options.get('captionate_times') == 'clock':
            # Captionate's hh:mm:ss:ff/30 layout, as Subtitle Edit writes it.
            with open(final_file, 'w', encoding=options.get('encoding') if options.get('encoding') in export_options.ENCODINGS
                      else 'utf-8', newline=export_options.LINE_ENDS.get(options.get('line_ends'), '\n')) as captionate_file:
                captionate_file.write(legacy.write_captionate(segments, 'clock'))

        elif subtitle_format in legacy.SESSION_FORMATS:
            # The player era. The ones counted in frames (AQTitle, Spruce)
            # take the export's rate, or the video's, as MicroDVD does; the
            # rest carry their own unit and need none.
            legacy.save(final_file, segments, legacy.SESSION_FORMATS[subtitle_format],
                        fps=float(options.get('fps') or VIDEO.get('framerate') or legacy.DEFAULT_FPS),
                        encoding=options.get('encoding') if options.get('encoding') in export_options.ENCODINGS else 'utf-8',
                        line_end=export_options.LINE_ENDS.get(options.get('line_ends'), '\n'))

        elif subtitle_format == 'ISMT':
            # Smooth Streaming's text track: TTML in PIFF fragments, in the
            # language of the text written, for as long as the video lasts.
            isobmff_text.save_ismt(
                final_file, segments, duration=float(options.get('segment_duration') or isobmff_text.SEGMENT_DURATION),
                language=options.get('language') if options.get('text') == 'translation' and options.get('language')
                else language,
                voices=options.get('speakers') == 'voice', metadata=SUBTITLE.metadata,
                total=float(VIDEO.get('duration') or 0) if VIDEO.get('filepath') else 0.0)

        elif subtitle_format == 'XMLDIALECT':
            # One of the smaller XML dialects, the one asked for (Flash's
            # by default); frames at the export's rate, the video's, else 25.
            xml_dialects.save(final_file, segments,
                              options.get('xml_dialect') if options.get('xml_dialect') in xml_dialects.WRITABLE else 'flash',
                              fps=float(options.get('fps') or VIDEO.get('framerate') or xml_dialects.DEFAULT_FPS),
                              language=options.get('language') if options.get('text') == 'translation'
                              and options.get('language') else language)

        elif subtitle_format == 'JSONDIALECT':
            # One of the platforms' JSON shapes, the one asked for (Wistia's
            # by default), in the language of the text written.
            json_dialects.save(final_file, segments,
                               options.get('json_dialect') if options.get('json_dialect') in json_dialects.WRITABLE else 'wistia',
                               language=options.get('language') if options.get('text') == 'translation' and options.get('language')
                               else language,
                               fps=float(options.get('fps') or VIDEO.get('framerate') or json_dialects.DEFAULT_FPS))

        elif subtitle_format in ['XML']:
            # YouTube's timed text, srv3: pens for the formatting, window
            # positions for the places.
            youtube_timedtext.save(final_file, segments)

        elif subtitle_format in ['JSON']:
            # Whisper's format, as the plain-text editor writes it. Runtime
            # keys (`_`-prefixed, e.g. `_rec`) are never written.
            text = plaintext.serialize(SUBTITLE.segments, plaintext.JSON,
                                       language=SUBTITLE.language)
            open(final_file, mode='w', encoding='utf-8').write(text)

        elif subtitle_format in project_export.FORMATS:
            # A project of another program, the subtitles and their dub on
            # its timeline (modules.project_export).
            project_export.save(final_file, subtitle_format, SUBTITLE, VIDEO, options.get('project'),
                                names={key: _(f'export_dialog.project_track_{key}')
                                       for key in ('video', 'audio', 'background', 'subtitles', 'video_layer')})

        elif subtitle_format in documents.FORMATS:
            # A document to read, of what the Documents tab chose to hold
            # (modules.documents); an export from before it, Audition's
            # markers.
            chosen = dict(options.get('document') or {})
            content = chosen.pop('content', None) or (documents.MARKERS if options.get('csv_type') else None)
            documents.save(final_file, subtitle_format, content, SUBTITLE.segments, chosen,
                           fps=VIDEO.get('framerate'), title=documents.title_for(SUBTITLE, VIDEO, final_file),
                           texts={key: _(f'export_dialog.document_{key}') for key in documents.TEXTS},
                           speakers=session.SPEAKERS)

        elif subtitle_format in ['USF']:
            options = FORMAT.get('options', {}) if isinstance(FORMAT, dict) else {}
            embed_speaker_images = bool(options.get('embed_speaker_images', False))
            embed_audio_clips = bool(options.get('embed_audio_clips', False))

            writer_speakers = {}
            for name, data in SPEAKERS.items():
                if not isinstance(data, dict):
                    continue
                entry = {}
                if data.get('color'):
                    entry['color'] = data['color']
                if isinstance(data.get('dubbing'), dict):
                    entry['dubbing'] = data['dubbing']
                if embed_speaker_images and isinstance(data.get('image'), QImage):
                    buf = QByteArray()
                    qbuf = QBuffer(buf)
                    qbuf.open(QIODevice.WriteOnly)
                    if data['image'].save(qbuf, 'PNG'):
                        entry['image_bytes'] = bytes(buf)
                    qbuf.close()
                if entry:
                    writer_speakers[name] = entry

            # Languages by their ISO 639-2 codes and names, and a title, as USF
            # specifies.
            open(final_file, mode='w', encoding='utf-8').write(usf.USFWriter().write(
                SUBTITLE.segments,
                speakers=writer_speakers,
                language=language,
                metadata={'title': os.path.splitext(os.path.basename(VIDEO.get('filepath') or final_file))[0],
                          **{key: value for key, value in (SUBTITLE.metadata or {}).items()
                             if str(value or '').strip()}},
                embed_audio_clips=embed_audio_clips,
                origin=SUBTITLE.origin,
                names={code: name for name, code in session.LANGUAGE_DICT_LIST.items()},
                source_language=SUBTITLE.source_language,
                mark_categories=cue_kinds.project_table(SUBTITLE.segments),
                theme=subtitle_styles.project_table(SUBTITLE.segments),
                quality=SUBTITLE.quality,
                review_settings=SUBTITLE.review_settings,
                glossaries=SUBTITLE.glossaries,
                video_url=SUBTITLE.video_url,
                canvas=SUBTITLE.canvas,
            ))

        elif subtitle_format in ['USFX']:
            usfx_options = _get_usfx_options()

            writer_speakers = {}
            speaker_image_bytes = {}
            for name, data in SPEAKERS.items():
                if not isinstance(data, dict):
                    continue
                entry = {}
                if data.get('color'):
                    entry['color'] = data['color']
                if isinstance(data.get('dubbing'), dict):
                    entry['dubbing'] = data['dubbing']
                if usfx_options['include_speaker_images'] and isinstance(data.get('image'), QImage):
                    buf = QByteArray()
                    qbuf = QBuffer(buf)
                    qbuf.open(QIODevice.WriteOnly)
                    if data['image'].save(qbuf, 'PNG'):
                        speaker_image_bytes[name] = bytes(buf)
                    qbuf.close()
                if entry:
                    writer_speakers[name] = entry

            # When a save thread's snapshot populated SUBTITLE, this
            # deepcopy is on a stable snapshot taken under the main
            # thread — safe from the iteration race that took the
            # whole app down before the snapshot path landed.
            segments_copy = copy.deepcopy(SUBTITLE.segments)

            # Before bundling: rescue any dub files we're about to lose.
            #
            # The session's dub paths are absolute paths into the USFX
            # extract dir (set by `process_subtitles_file` on open). If
            # the user cleared the cache, or the background extractor
            # hasn't gotten to a particular `assets/dubs/...` member
            # yet, the file won't exist on disk RIGHT NOW — and the
            # bundling loop below would silently skip it (line 1227's
            # `os.path.isfile` check). On the *next* open the dub would
            # have no audio, even though the previous USFX had it.
            #
            # We re-extract any missing dub members from the existing
            # USFX (the one we're about to overwrite) so they're back
            # on disk before the bundling loop runs. This is also why
            # save is non-destructive even when the cache is empty.
            _ensure_dub_files_present(segments_copy, final_file)
            dub_files_to_include = {}
            for segment in segments_copy:
                for dub in segment.get('dubbing', []) or []:
                    uid = dub.get('uid')
                    if not uid:
                        continue
                    source_path = dub.get('path')
                    if source_path and os.path.isfile(source_path):
                        ext = (os.path.splitext(source_path)[1].lstrip('.').lower() or 'wav')
                        # Dubs over one file (a subtitle and its pasted
                        # copy) share its entry.
                        arcname = dub_files_to_include.setdefault(
                            source_path, f'assets/dubs/{_safe_asset_name(uid)}.{ext}')
                        dub['path'] = arcname
                    # Per-subclip paths (the split/stretch list). Each
                    # unique source file gets one zip entry; subclips
                    # referencing the same source (the common case after
                    # plain splits) collapse onto the same arcname.
                    # Stretched subclips have a different `path` than the
                    # dub-level one — they get a uid-namespaced arcname.
                    # `raw_path` (immutable raw source for re-stretching)
                    # gets bundled too so stretch-after-reload still works.
                    counter = [0]
                    def _register_subclip_path(src):
                        if not src or not os.path.isfile(src):
                            return None
                        if src in dub_files_to_include:
                            return dub_files_to_include[src]
                        base = os.path.basename(src)
                        safe_base = _safe_asset_name(base)
                        arc = f'assets/dubs/{_safe_asset_name(uid)}__{counter[0]}__{safe_base}'
                        counter[0] += 1
                        dub_files_to_include[src] = arc
                        return arc
                    for seg in dub.get('segments', []) or []:
                        for key in ('path', 'raw_path'):
                            new_arc = _register_subclip_path(seg.get(key))
                            if new_arc:
                                seg[key] = new_arc

            # Collect optional bundled assets (video + separation caches + waveform cache).
            video_path = VIDEO.get('filepath', '') if isinstance(VIDEO, dict) else ''
            video_cache_key = utils.get_cache_key(video_path) if video_path else None
            extra_files_to_include = {}  # source path -> arcname

            if usfx_options['include_original_video'] and video_path and os.path.isfile(video_path):
                extra_files_to_include[video_path] = f'assets/video/{_safe_asset_name(os.path.basename(video_path))}'

            if video_cache_key:
                if usfx_options['include_waveform_cache']:
                    wf_source = os.path.join(session.PATH_SUBTITLD_USER_CACHE, 'waveform', f'{video_cache_key}_waveform.npy')
                    if os.path.isfile(wf_source):
                        extra_files_to_include[wf_source] = 'assets/waveform.npy'
                if usfx_options['include_original_audio']:
                    src = os.path.join(session.PATH_SUBTITLD_DATA_AUDIOSEPARATION, f'{video_cache_key}_original.flac')
                    if os.path.isfile(src):
                        extra_files_to_include[src] = 'assets/audio/original.flac'
                if usfx_options['include_processed_audio']:
                    for kind in ('vocals', 'background'):
                        src = os.path.join(session.PATH_SUBTITLD_DATA_AUDIOSEPARATION, f'{video_cache_key}_{kind}.flac')
                        if os.path.isfile(src):
                            extra_files_to_include[src] = f'assets/audio/{kind}.flac'

            xml_content = usf.USFWriter().write(
                segments_copy,
                speakers=writer_speakers,
                language=language,
                metadata={'title': os.path.splitext(os.path.basename(VIDEO.get('filepath') or final_file))[0],
                          **{key: value for key, value in (SUBTITLE.metadata or {}).items()
                             if str(value or '').strip()}},
                embed_audio_clips=False,
                origin=SUBTITLE.origin,
                names={code: name for name, code in session.LANGUAGE_DICT_LIST.items()},
                source_language=SUBTITLE.source_language,
                mark_categories=cue_kinds.project_table(segments_copy),
                theme=subtitle_styles.project_table(segments_copy),
                quality=SUBTITLE.quality,
                review_settings=SUBTITLE.review_settings,
                glossaries=SUBTITLE.glossaries,
                video_url=SUBTITLE.video_url,
                canvas=SUBTITLE.canvas,
            )

            def _mime_for(path_in_zip):
                ext = path_in_zip.rsplit('.', 1)[-1].lower()
                return {
                    'usf': 'application/x-usf+xml',
                    'png': 'image/png',
                    'wav': 'audio/wav',
                    'flac': 'audio/flac',
                    'mp3': 'audio/mpeg',
                    'mp4': 'video/mp4',
                    'mkv': 'video/x-matroska',
                    'mov': 'video/quicktime',
                    'webm': 'video/webm',
                    'ogv': 'video/ogg',
                    'avi': 'video/x-msvideo',
                    'npy': 'application/octet-stream',
                }.get(ext, 'application/octet-stream')

            if thumbnail is None and snap is None and subtitle_format == 'USFX':
                thumbnail = _thumbnail_png()
            if not thumbnail and os.path.isfile(final_file):
                # No picture now (the video not loaded, or missing): keep the
                # one the file had.
                try:
                    with zipfile.ZipFile(final_file) as old_bundle:
                        thumbnail = old_bundle.read('thumbnail.png')
                except (KeyError, OSError, zipfile.BadZipFile):
                    thumbnail = None
            attachment_members = _usfx_attachment_members(SUBTITLE.attachments)
            theme_members = {f'{USFX_THEMES}{theme.id}{themes.EXTENSION}': theme.html.encode('utf-8')
                             for theme in themes.to_embed(segments_copy, SUBTITLE.theme,
                                                          installed=usfx_options['include_themes'])}
            manifest_entries = [('subtitles.usf', 'application/x-usf+xml')]
            if thumbnail:
                manifest_entries.append(('thumbnail.png', 'image/png'))
            for name in speaker_image_bytes:
                manifest_entries.append((f'assets/speakers/{_safe_asset_name(name)}.png', 'image/png'))
            for arc in dub_files_to_include.values():
                manifest_entries.append((arc, _mime_for(arc)))
            for arc in extra_files_to_include.values():
                manifest_entries.append((arc, _mime_for(arc)))
            for arc in collab_members:
                manifest_entries.append((arc, 'application/json' if arc.endswith('.json') else 'application/x-ndjson'))
            for arc in attachment_members:
                manifest_entries.append((arc, 'application/octet-stream'))
            for arc in theme_members:
                manifest_entries.append((arc, 'text/html'))

            manifest_lines = ['<?xml version="1.0" encoding="UTF-8"?>',
                              '<manifest version="1.0">',
                              '  <format>USFX</format>',
                              '  <generator>Subtitld</generator>']
            video_link = web_link(SUBTITLE.video_url)
            if video_path or video_link:
                quoted = {chr(34): '&quot;'}
                source_attributes = ''
                if video_path:
                    source_attributes += (f' path="{xml_escape(video_path, quoted)}"'
                                          f' basename="{xml_escape(os.path.basename(video_path), quoted)}"')
                if video_link:
                    # Where the video was downloaded from: opened where it is
                    # not, the project offers to download it again.
                    source_attributes += f' url="{xml_escape(video_link, quoted)}"'
                manifest_lines.append(f'  <source{source_attributes}/>')
            mvs = VIDEO.get('music_voice_separation') if isinstance(VIDEO, dict) else None
            if isinstance(mvs, dict) and 'volume' in mvs:
                try:
                    manifest_lines.append(f'  <voicemix volume="{float(mvs["volume"]):.4f}"/>')
                except (TypeError, ValueError):
                    pass
            for path, mime in manifest_entries:
                manifest_lines.append(f'  <entry path="{path}" type="{mime}"/>')
            for arc, (kind, name, _data) in attachment_members.items():
                manifest_lines.append(f'  <attachment kind="{kind}" name="{xml_escape(name, {chr(34): "&quot;"})}" '
                                      f'path="{arc}"/>')
            manifest_lines.append('</manifest>')
            manifest_xml = '\n'.join(manifest_lines)

            tmp_path = final_file + '.tmp'
            try:
                with zipfile.ZipFile(tmp_path, 'w', zipfile.ZIP_DEFLATED) as zf:
                    zf.writestr('subtitles.usf', xml_content)
                    zf.writestr('manifest.xml', manifest_xml)
                    if thumbnail:
                        # Already compressed: stored as is.
                        zf.writestr('thumbnail.png', thumbnail, compress_type=zipfile.ZIP_STORED)
                    for source, arc in dub_files_to_include.items():
                        zf.write(source, arc)
                    for name, img_bytes in speaker_image_bytes.items():
                        zf.writestr(f'assets/speakers/{_safe_asset_name(name)}.png', img_bytes)
                    for source, arc in extra_files_to_include.items():
                        zf.write(source, arc)
                    for arc, data in collab_members.items():
                        zf.writestr(arc, data)
                    for arc, (_kind, _name, data) in attachment_members.items():
                        zf.writestr(arc, data)
                    for arc, data in theme_members.items():
                        zf.writestr(arc, data)
                # Verify the tmp file is a structurally valid zip with
                # intact CRCs for every member BEFORE atomic rename —
                # otherwise a partial / I/O-corrupted write would
                # overwrite the (still valid) destination, and the next
                # open would crash on `Bad CRC-32`. testzip() returns
                # the name of the first bad member, or None on success.
                with zipfile.ZipFile(tmp_path, 'r') as zf_check:
                    bad = zf_check.testzip()
                    if bad is not None:
                        raise zipfile.BadZipFile(
                            f'CRC mismatch on member {bad!r} — refusing to overwrite destination',
                        )
                # The bytes on disk, not just in the OS cache, before the
                # rename: otherwise a power loss right after it can leave
                # the project zero-length or truncated, the previous
                # version already gone.
                _fsync_file(tmp_path)
                os.replace(tmp_path, final_file)
            except Exception:
                if os.path.exists(tmp_path):
                    try:
                        os.unlink(tmp_path)
                    except Exception:
                        pass
                raise
            # And the rename itself, recorded in the folder.
            _fsync_dir(os.path.dirname(os.path.abspath(final_file)))


def peek_usfx_video(usfx_path):
    """Inspect a USFX bundle and return the resolved video path without
    loading the full project. Used by the start screen so it can skip the
    'select video' prompt when the project remembers (or bundles) it.
    Returns the absolute path on success, otherwise None."""
    if not usfx_path or not os.path.isfile(usfx_path):
        return None
    try:
        with zipfile.ZipFile(usfx_path, 'r') as zf:
            usfx_dir = os.path.dirname(os.path.abspath(usfx_path))

            # Bundled video first. `zf.extract` cleans the member name
            # but the path checked and returned here is built from it as
            # is, so a `..` in it could hand back any file as the video.
            for name in zf.namelist():
                if name.startswith('assets/video/') and not name.endswith('/'):
                    extract_dir = _usfx_extract_dir(usfx_path)
                    target = _path_inside(extract_dir, name)
                    if not target:
                        continue
                    if not os.path.isfile(target):
                        zf.extract(name, extract_dir)
                    if os.path.isfile(target):
                        return target

            try:
                manifest_data = zf.read('manifest.xml').decode('utf-8')
            except KeyError:
                return None

        soup = xmltree.parse(manifest_data)
        source = soup.find('source')
        if source is None:
            return None

        recorded_path = source.get('path', '') or ''
        recorded_basename = source.get('basename', '') or os.path.basename(recorded_path)

        for candidate in (recorded_path, os.path.join(usfx_dir, recorded_basename) if recorded_basename else ''):
            if candidate and os.path.isfile(candidate):
                return candidate
    except Exception:
        return None
    return None


def peek_usfx_video_url(usfx_path):
    """The link a USFX's video was downloaded from, as its manifest keeps
    it (else its USF's), or None. For the start screen, when the video is
    not where the project left it."""
    try:
        with zipfile.ZipFile(usfx_path, 'r') as zf:
            names = set(zf.namelist())
            if 'manifest.xml' in names:
                source = xmltree.parse(zf.read('manifest.xml').decode('utf-8')).find('source')
                link = web_link(source.get('url')) if source is not None else ''
                if link:
                    return link
            if 'subtitles.usf' in names:
                reader = usf.USFReader()
                reader.read(zf.read('subtitles.usf'))
                return reader.video_url
    except Exception:
        return None
    return None


def peek_video_url(subtitle_path):
    """The link a subtitle file says its video was downloaded from (USFX, USF, ASS, SSA, WebVTT), or None."""
    extension = str(subtitle_path or '').rsplit('.', 1)[-1].lower()
    try:
        if extension == 'usfx':
            return peek_usfx_video_url(subtitle_path)
        if extension == 'usf':
            return peek_usf_video_url(subtitle_path)
        if extension in ('ass', 'ssa'):
            return ass.read_video_link(subtitle_path)
        if extension in ('vtt', 'webvtt'):
            return webvtt.read_video_link(subtitle_path)
    except (OSError, ValueError, UnicodeError):
        return None
    return None


def peek_usf_video_url(usf_path):
    """The link a USF's video was downloaded from, or None."""
    try:
        reader = usf.USFReader()
        with open(usf_path, 'rb') as usf_file:
            reader.read(usf_file.read())
        return reader.video_url
    except Exception:
        return None


def _autosave_filename_stem():
    if session.SUBTITLE.filepath:
        stem = os.path.basename(session.SUBTITLE.filepath).rsplit('.', 1)[0]
        if stem:
            return stem
    if session.VIDEO.get('filepath'):
        return os.path.basename(session.VIDEO['filepath']).rsplit('.', 1)[0]
    return ''


def _prune_backups(stem):
    max_count = int(session.CONFIG.get('autosave', {}).get('backup_max_count', 20))
    if max_count <= 0:
        return
    backup_dir = str(session.PATH_SUBTITLD_DATA_BACKUP)
    try:
        candidates = [
            os.path.join(backup_dir, name)
            for name in os.listdir(backup_dir)
            if name.startswith(stem + '_') and name.endswith('.usfx')
        ]
    except OSError:
        return
    candidates.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    for stale in candidates[max_count:]:
        try:
            os.unlink(stale)
        except OSError:
            pass


# Module-level save coordination. Two crashes were tracked to this area:
#   1. The autosave backup timer + the autosave original timer can fire
#      within milliseconds and spawn two `SaveFileThread`s that run their
#      USFX writes concurrently. `_save_lock` serialises them so at most
#      one save runs at a time — the second blocks until the first
#      releases.
#   2. The save thread used to deepcopy `session.SUBTITLE.segments`
#      directly while the UI thread could still be editing the list
#      (add/remove subtitle). That can raise `RuntimeError: list changed
#      size during iteration` deep inside CPython's deepcopy, taking the
#      whole app down. `_snapshot_for_save()` runs on the main thread
#      BEFORE the worker starts, producing a stable copy that the worker
#      reads through `_thread_snapshot`, each thread its own.
# Only a .usfx write takes the lock: an export to another format writes
# its own file from its own snapshot, so it does not wait out an autosave
# of a large project (its dubs zipped and checked take seconds).
_save_lock = threading.Lock()
_thread_snapshot = threading.local()
# The snapshot a save on the main thread reads, set by tests.
_active_save_snapshot = None

# Set by the preview: a function returning the picture as it is (the
# video's frame with its subtitle) as PNG bytes, or None. Saved in a .usfx
# as thumbnail.png, what file managers show of it.
thumbnail_provider = None


def _thumbnail_png():
    """Main thread only: the preview's picture for a .usfx, or None."""
    if thumbnail_provider is None or threading.current_thread() is not threading.main_thread():
        return None
    try:
        return thumbnail_provider()
    except Exception:
        return None
_save_in_progress = False


def _detached(value):
    """A deep copy of `value` that a save thread may read while the main
    thread edits the original. Pictures (a speaker's QImage) cannot be
    deep-copied, which made every snapshot fail; Qt's own copy of one is
    shared until either side writes to it, so it is taken instead."""
    if isinstance(value, segment.Subtitle):
        return segment.Subtitle({key: _detached(item) for key, item in value.items()})
    if isinstance(value, dict):
        return {key: _detached(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_detached(item) for item in value]
    if isinstance(value, QImage):
        return QImage(value)
    if isinstance(value, QPixmap):
        return QPixmap(value)
    return copy.deepcopy(value)


def _snapshot_for_save(thumbnail=True):
    """Main thread only. Deep-copy the mutable session collections so
    the save thread sees a stable view regardless of user edits during
    the write. Returns None if the live state itself is mid-mutation —
    callers (especially autosave) can use that to retry later.
    `thumbnail`: whether to draw the picture a .usfx carries; the other
    formats have no use for it."""
    try:
        return {
            'THUMBNAIL': _thumbnail_png() if thumbnail else None,
            'COLLAB': collab_state.export(),
            'SUBTITLE': _detached(session.SUBTITLE),
            'SPEAKERS': _detached(session.SPEAKERS),
            'VIDEO': _detached(session.VIDEO),
            'FORMAT': _detached(session.FORMAT) if isinstance(session.FORMAT, dict) else session.FORMAT,
        }
    except Exception:
        return None


class SaveFileThread(QThread):
    """Run `save_file()` on a background thread so the UI stays responsive
    while USFX bundles are zipped and assets are written to disk."""
    save_finished = Signal(str, bool, str)  # (filepath, success, error)

    def __init__(self, final_file, subtitle_format, language, snapshot=None, parent=None):
        super().__init__(parent)
        self._final_file = final_file
        self._subtitle_format = subtitle_format
        self._language = language
        self._snapshot = snapshot

    def run(self):
        success = False
        error = ''
        try:
            # Serialise .usfx writes: a previous save thread
            # (autosave-backup, autosave-original, manual save) holding
            # `_save_lock` forces this one to wait rather than writing
            # to the same paths concurrently. Exports go straight on.
            with _save_lock if self._subtitle_format == 'USFX' else contextlib.nullcontext():
                _thread_snapshot.snapshot = self._snapshot
                try:
                    save_file(self._final_file, self._subtitle_format, self._language)
                    success = True
                except Exception as exc:
                    error = str(exc)
                finally:
                    _thread_snapshot.snapshot = None
        except Exception as exc:
            error = str(exc)
        self.save_finished.emit(self._final_file, success, error)


_active_save_threads = []


def wait_for_save_threads():
    """Block until every in-flight save thread finishes. Call before exit so
    autosave/manual saves still flush even when the user closes the window
    while a write is queued or running."""
    for thread in list(_active_save_threads):
        try:
            thread.wait()
        except RuntimeError:
            pass


def save_file_async(final_file, subtitle_format='USFX', language='en', on_done=None, parent=None):
    """Spawn a `SaveFileThread`, optionally wire `on_done(path, ok, err)`,
    keep a reference so the QThread isn't garbage-collected mid-save.

    Takes a deep-copy snapshot of the mutable session state on the MAIN
    thread before starting the worker — without this, the worker's own
    deepcopy could race a UI-thread edit and crash."""
    global _save_in_progress
    snapshot = _snapshot_for_save(thumbnail=subtitle_format == 'USFX')
    thread = SaveFileThread(final_file, subtitle_format, language, snapshot=snapshot, parent=parent)

    def _cleanup(path, success, error):
        global _save_in_progress
        _save_in_progress = False
        if on_done is not None:
            on_done(path, success, error)
        if thread in _active_save_threads:
            _active_save_threads.remove(thread)
        thread.deleteLater()

    thread.save_finished.connect(_cleanup, Qt.QueuedConnection)
    _active_save_threads.append(thread)
    _save_in_progress = True
    thread.start()
    return thread


def bdn_options(options, language, final_file, subtitle=None, video=None):
    """What bdn.write takes besides the pictures, for an export to
    `final_file` with `options`: the rate, the language and the title."""
    subtitle = session.SUBTITLE if subtitle is None else subtitle
    video = session.VIDEO if video is None else video
    return {'fps': options.get('bdn_fps') if options.get('bdn_fps') in bdn.RATES else bdn.rate_for(video.get('framerate')),
            'language': options.get('language') if options.get('text') == 'translation' and options.get('language')
            else language,
            'title': (subtitle.get('metadata') or {}).get('title')
            or os.path.splitext(os.path.basename(video.get('filepath') or final_file))[0]}


def picture_frame(subtitle_format, options=None, video=None):
    """The frame (width, height) an export in `subtitle_format` with
    `options` draws its subtitles on as pictures, as save_file sizes it; None
    for an export that writes no pictures. `video`: session.VIDEO's kind."""
    options = options or {}
    video = session.VIDEO if video is None else video
    width, height = int(video.get('width') or 0), int(video.get('height') or 0)
    if subtitle_format in ('DFXP', 'TTML') and options.get('profile') in ttml.IMAGE_PROFILES:
        return width or 1920, height or 1080
    if subtitle_format == 'PGS':
        return width or 1920, height or 1080
    if subtitle_format in ('VOBSUB', 'DVDSUP'):
        return vobsub.frame_size(options.get('vobsub_size'), width, height, video.get('framerate'))
    if subtitle_format == 'BDN':
        return width or bdn.DEFAULT_SIZE[0], height or bdn.DEFAULT_SIZE[1]
    if subtitle_format in picture_indexes.DVD_FORMATS:
        return vobsub.frame_size(options.get('vobsub_size'), width, height, video.get('framerate'))
    if subtitle_format in picture_indexes.FORMATS:
        return width or picture_indexes.DEFAULT_SIZE[0], height or picture_indexes.DEFAULT_SIZE[1]
    if subtitle_format in ('DCP', 'DCPMXF') and options.get('dcp_content') == 'pictures':
        return width or 1920, height or 1080
    return None


class PreviewBinary(Exception):
    """The file a preview wrote is not text."""


class PreviewBusy(Exception):
    """A save holds the lock: the preview is to be tried again later."""


def preview_file(subtitle_format, options, language='en', max_lines=200, max_bytes=20000):
    """The start of the file `save_file` would write in `subtitle_format`
    with `options`: at most `max_lines` lines and `max_bytes` bytes, as
    text. Written to a folder of its own and thrown away; the session is
    read through a snapshot (as a save thread reads it), so nothing in it
    changes. Raises PreviewBinary for a file that is not text, PreviewBusy
    for a .usfx while a .usfx save runs; whatever the writer raises
    otherwise."""
    snapshot = _snapshot_for_save(thumbnail=False)
    if snapshot is None:
        raise PreviewBusy()
    snapshot['FORMAT'] = dict(snapshot['FORMAT'] if isinstance(snapshot['FORMAT'], dict) else {},
                              format=subtitle_format, options=dict(options or {}))
    lock = _save_lock if subtitle_format == 'USFX' else threading.Lock()
    if not lock.acquire(blocking=False):
        raise PreviewBusy()
    folder = tempfile.mkdtemp(prefix='subtitld-preview-')
    try:
        _thread_snapshot.snapshot = snapshot
        try:
            path = os.path.join(folder, 'preview.' + subtitle_format.lower())
            save_file(path, subtitle_format, language)
        finally:
            _thread_snapshot.snapshot = None
        with open(path, 'rb') as written:
            data = written.read(max_bytes)
    finally:
        lock.release()
        shutil.rmtree(folder, ignore_errors=True)

    # SRT's encoding as chosen; the others write UTF-8, some with a mark.
    encoding = 'utf-8-sig'
    if subtitle_format == 'SRT' and options.get('encoding') in export_options.ENCODINGS:
        encoding = 'utf-16' if options['encoding'] == 'utf-16' else options['encoding']
        encoding = 'utf-8-sig' if encoding == 'utf-8' else encoding
    try:
        # Not final: the cut may fall inside a character.
        text = codecs.getincrementaldecoder(encoding)().decode(data, final=False)
    except (UnicodeDecodeError, LookupError):
        raise PreviewBinary()
    if any(ord(char) < 32 and char not in '\t\n\r\f' for char in text):
        raise PreviewBinary()
    lines = text.splitlines(keepends=True)
    return ''.join(lines[:max_lines])


def autosave_backup_timer_timeout(force=False):
    if not session.SUBTITLE:
        return
    if not force and not session.AUTOSAVE_BACKUP_DIRTY:
        return
    # If another save is already in flight (the autosave-original
    # timer, a manual save, or this same timer's previous run still
    # finishing) skip this tick. It fires every few minutes; the next
    # one will catch up. Without this, two save threads can spawn in
    # the same event-loop pass and crash on a shared deepcopy of
    # `session.SUBTITLE.segments`.
    if _save_in_progress:
        return
    stem = _autosave_filename_stem()
    if not stem:
        return
    timestamp = datetime.datetime.now().strftime("%Y%m%d%H%M%S")

    def _on_done(path, success, _error):
        if not success:
            return
        _prune_backups(stem)
        session.AUTOSAVE_BACKUP_DIRTY = False
        session.AUTOSAVE_LAST_BACKUP = datetime.datetime.now()
        for callback in session._autosave_status_callbacks:
            callback()

    save_file_async(
        os.path.join(str(session.PATH_SUBTITLD_DATA_BACKUP), f'{stem}_{timestamp}.usfx'),
        'USFX',
        session.CONFIG.get('selected_language', 'en'),
        on_done=_on_done,
    )


def autosave_original_timer_timeout():
    if not session.SUBTITLE:
        return
    if not session.UNSAVED:
        return
    if not (session.SUBTITLE.filepath or '').lower().endswith('.usfx'):
        return
    # See `autosave_backup_timer_timeout` for why we skip when a save
    # is already in flight.
    if _save_in_progress:
        return

    def _on_done(_path, success, _error):
        if not success:
            return
        session.set_unsaved(False)
        session.AUTOSAVE_BACKUP_DIRTY = False
        session.AUTOSAVE_LAST_ORIGINAL = datetime.datetime.now()
        session.notify_save_success()
        for callback in session._autosave_status_callbacks:
            callback()

    save_file_async(
        session.SUBTITLE.filepath,
        'USFX',
        session.CONFIG['selected_language'],
        on_done=_on_done,
    )
