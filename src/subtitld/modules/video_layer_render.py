"""Making a video layer's render (VIDEO_LAYERS_PLAN.md, M4).

A render is made on the user's click, one layer at a time:

1. Subtitld writes the stretch of picture the effect is to read as a
   lossless RGB video (FFV1): the layer's frames, in the colours the preview
   shows (video_layers.rgb_filter), cropped to the layer's region and a
   margin around it, with the renders of the layers below already laid over
   it (chained stacking). An effect never decodes the video itself.
2. For an effect that needs sound, the media's audio for the same frames, as
   a WAV.
3. The add-on is asked (`video.patch`) and writes patches and a
   patches.json; they go into the store under the layer's render key.

A layer below whose effect has not been made stops it: the picture it would
read is not there yet. Each step can be stopped (`Job.cancel`), and nothing
of a stopped or failed render is kept.

`state()` says where a layer is: no effect, not made, being made, made, or
out of date (made, but changed since, or a layer below it was).
"""

import json
import logging
import os
import shutil
import subprocess
import tempfile
import threading

from PySide6.QtCore import QObject, QRect, Signal
from PySide6.QtGui import QImage, QPainter

from subtitld.modules import cue_kinds, session, video_layer_effects, video_layer_masks, video_layer_store, video_layers

log = logging.getLogger(__name__)

MARGIN = 32          # pixels of picture around the region the effect also reads
NO_EFFECT, NOT_MADE, MAKING, READY, OUT_OF_DATE, RECEIVING = (
    'no_effect', 'not_made', 'making', 'ready', 'out_of_date', 'receiving')
MAX_PATCH_BYTES = 64 * 2**20


class Cancelled(Exception):
    pass


# --------------------------------------------------------------------------- #
# Geometry                                                                    #
# --------------------------------------------------------------------------- #
def region_pixels(region, width, height):
    """[x, y, w, h] in pixels of a region (0..1), None for the whole picture."""
    region = cue_kinds.clean_region(region)
    if region is None:
        return None
    x = min(width - 1, max(0, int(round(region['x'] * width))))
    y = min(height - 1, max(0, int(round(region['y'] * height))))
    w = max(1, min(width - x, int(round(region['w'] * width))))
    h = max(1, min(height - y, int(round(region['h'] * height))))
    return [x, y, w, h]


def frames_rect(region, width, height, margin=MARGIN):
    """[x, y, w, h] of the picture an effect reads: its region and `margin`
    around it, inside the picture, in even numbers; the whole picture for
    none."""
    pixels = region_pixels(region, width, height)
    if pixels is None:
        return [0, 0, width, height]
    x, y, w, h = pixels
    left, top = max(0, x - margin) // 2 * 2, max(0, y - margin) // 2 * 2
    right, bottom = min(width, x + w + margin), min(height, y + h + margin)
    w, h = right - left, bottom - top
    w, h = max(2, w - w % 2), max(2, h - h % 2)
    return [left, top, min(w, width - left), min(h, height - top)]


# --------------------------------------------------------------------------- #
# The frames an effect reads                                                  #
# --------------------------------------------------------------------------- #
def _kill(process):
    if process is not None and process.poll() is None:
        try:
            process.kill()
        except OSError:
            pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def write_frames(video_path, out_path, first, end, rate, colors, rect, below=(), store=None,
                 cancelled=lambda: False, progress=lambda value: None, processes=None, size=None, scaled=None):
    """Frames `first` up to `end` of `video_path`, of the area `rect` of the
    picture, as an FFV1 video at `out_path`, with the patches of the renders
    `below` (keys in `store`, lowest first) laid over them. An entry of
    `below` may be (key, matte): that layer is laid through its mask
    (video_layer_masks.Matte) on a picture of `size` (width, height). With
    `scaled` (width, height), the frames are made that size after cropping
    (with nothing laid over them: `below` must be empty). The number of
    frames written (fewer than asked where the video ends)."""
    x, y, w, h = rect
    scale = ''
    if scaled:
        if below:
            raise ValueError('frames with layers laid over them are not scaled')
        scale = f',scale={int(scaled[0])}:{int(scaled[1])}:flags=area'
        w, h = int(scaled[0]), int(scaled[1])
    count = max(1, end - first)
    seek = max(0.0, (first - 0.5) / rate)
    decoder = [str(session.FFMPEG_EXECUTABLE), '-v', 'error', '-nostdin', '-ss', f'{seek:.6f}', '-i', str(video_path),
               '-map', '0:v:0', '-fps_mode', 'passthrough', '-frames:v', str(count), '-vf', f'{video_layers.rgb_filter(colors)},crop={rect[2]}:{rect[3]}:{x}:{y}{scale}',
               '-f', 'rawvideo', '-pix_fmt', 'rgba', '-']
    encoder = [str(session.FFMPEG_EXECUTABLE), '-v', 'error', '-nostdin', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgba',
               '-s', f'{w}x{h}', '-r', f'{rate:.6f}', '-i', '-', '-c:v', 'ffv1', '-pix_fmt', 'bgr0', str(out_path)]
    processes = processes if processes is not None else []
    size_bytes = w * h * 4
    layers = [entry if isinstance(entry, tuple) else (entry, None) for entry in below]
    written = 0
    decode = encode = None
    try:
        decode = subprocess.Popen(decoder, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        processes.append(decode)
        encode = subprocess.Popen(encoder, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        processes.append(encode)
        while written < count:
            if cancelled():
                raise Cancelled()
            data = decode.stdout.read(size_bytes)
            if len(data) < size_bytes:
                break
            frame = first + written
            patches = [(found, matte) for found, matte in ((store.patch(key, frame), matte) for key, matte in layers)
                       if found] if store else []
            if patches:
                image = QImage(data, w, h, w * 4, QImage.Format_RGBA8888).copy()
                painter = QPainter(image)
                for (px, py, pw, ph, codec, patch), matte in patches:
                    picture = QImage.fromData(patch, codec.upper())
                    if not picture.isNull() and matte is not None:
                        picture = matte.apply(picture, px, py, frame, *(size or (x + w, y + h)))
                    if picture is not None and not picture.isNull():
                        painter.drawImage(QRect(px - x, py - y, pw, ph), picture)
                painter.end()
                data = bytes(image.constBits())[:size_bytes]
            encode.stdin.write(data)
            written += 1
            progress(written / count)
        encode.stdin.close()
        if encode.wait(timeout=600) != 0:
            raise RuntimeError(f'FFmpeg could not write the frames: {encode.stderr.read().decode(errors="replace")[-400:]}')
        decode.stdout.close()
        decode.wait(timeout=30)
    except BrokenPipeError:
        raise RuntimeError(f'FFmpeg could not write the frames: {encode.stderr.read().decode(errors="replace")[-400:]}')
    finally:
        _kill(decode)
        _kill(encode)
    if written == 0:
        raise RuntimeError('The video has no picture there')
    return written


def write_audio(video_path, out_path, first, end, rate, processes=None):
    """The media's sound for frames `first` up to `end`, as a WAV; None for
    media with no sound."""
    command = [str(session.FFMPEG_EXECUTABLE), '-v', 'error', '-nostdin', '-y', '-ss', f'{first / rate:.6f}',
               '-t', f'{(end - first) / rate:.6f}', '-i', str(video_path), '-map', '0:a:0?', '-vn',
               '-c:a', 'pcm_s16le', str(out_path)]
    process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    if processes is not None:
        processes.append(process)
    try:
        process.wait(timeout=600)
    finally:
        _kill(process)
    return str(out_path) if os.path.isfile(out_path) and os.path.getsize(out_path) > 44 else None


# --------------------------------------------------------------------------- #
# What the add-on wrote                                                       #
# --------------------------------------------------------------------------- #
def _codec(data):
    if data[:8] == b'\x89PNG\r\n\x1a\n':
        return 'png'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'webp'
    return None


def read_patches(manifest_path, output_dir, first, end, width, height):
    """[(frame, (x, y, w, h), bytes, codec)] from an add-on's patches.json.

    Only what it may give is taken: frames of the layer, rectangles inside
    the picture, PNG or WebP files inside `output_dir`. Anything else is
    an error, so a broken effect is not stored as if it worked."""
    root = os.path.realpath(output_dir)
    path = os.path.realpath(manifest_path)
    if os.path.commonpath([root, path]) != root:
        raise ValueError('its patches.json is not where it was asked to write')
    with open(path, encoding='utf-8') as handle:
        manifest = json.load(handle)
    entries = manifest.get('patches') if isinstance(manifest, dict) else None
    if not isinstance(entries, list):
        raise ValueError('patches.json has no list of patches')
    out = {}
    for number, entry in enumerate(entries):
        try:
            frame = int(entry['frame'])
            x, y, w, h = (int(entry[key]) for key in ('x', 'y', 'w', 'h'))
            name = str(entry['file'])
        except (KeyError, TypeError, ValueError):
            raise ValueError(f'patch {number + 1} is not whole')
        if not first <= frame < end:
            raise ValueError(f'patch {number + 1} is for frame {frame}, not one of the layer\'s')
        if w <= 0 or h <= 0 or x < 0 or y < 0 or x + w > width or y + h > height:
            raise ValueError(f'patch {number + 1} is not inside the picture')
        file_path = os.path.realpath(os.path.join(root, name))
        if os.path.commonpath([root, file_path]) != root or not os.path.isfile(file_path):
            raise ValueError(f'patch {number + 1}: {name} is not among what it wrote')
        if os.path.getsize(file_path) > MAX_PATCH_BYTES:
            raise ValueError(f'patch {number + 1} is too big')
        with open(file_path, 'rb') as handle:
            data = handle.read()
        codec = _codec(data)
        if codec is None:
            raise ValueError(f'patch {number + 1} is not a PNG or WebP picture')
        out[frame] = (frame, (x, y, w, h), data, codec)
    return [out[frame] for frame in sorted(out)]


# --------------------------------------------------------------------------- #
# Jobs                                                                        #
# --------------------------------------------------------------------------- #
class _Hub(QObject):
    # A layer's state changed (its cue id): started, moved on, made, stopped.
    changed = Signal(str)
    # A render was made (its key): what the preview kept of it is read again.
    made = Signal(str)


hub = _Hub()
_jobs = {}


def job_for(cue):
    return _jobs.get(str(cue.get('id') or '')) if isinstance(cue, dict) else None


def jobs_folder():
    return os.path.join(str(session.PATH_SUBTITLD_USER_CACHE), 'video_layer_jobs')


class Job(QObject):
    """Making one layer's render. `progress(value 0..1, step)`, then
    `finished(made, message)`; started by `make()`."""

    progress = Signal(float, str)
    finished = Signal(bool, str)
    _prepared = Signal(dict)
    _stored = Signal(bool, str)

    PREPARING, EFFECT, STORING = 'preparing', 'effect', 'storing'

    def __init__(self, cue, segments, video_path, fingerprint, rate, effect, provider):
        super().__init__()
        self.cue_id = str(cue.get('id') or '')
        self.cue = dict(cue)
        self.video_path = str(video_path)
        self.fingerprint = fingerprint
        self.rate = rate
        self.effect = effect
        self.provider = provider
        self.key = video_layers.render_key(cue, segments, fingerprint, rate)
        self.store = video_layer_store.for_media(fingerprint)
        # The layers below, each laid through its mask when it has one (as the preview shows them).
        self.below = [(video_layers.render_key(other, segments, fingerprint, rate),
                       video_layer_masks.matte_for(other, segments, rate, self.store, fingerprint))
                      for other in cue_kinds.below(cue, segments) if other.get('effect')]
        self.first, self.end = video_layers.frame_range(cue, rate)
        self.value, self.step = 0.0, self.PREPARING
        self.request_id = f'video-layer-{self.key[:12]}'
        self.folder = None
        self.processes = []
        self.stopped = False
        self.done = False
        self._prepared.connect(self._ask)
        self._stored.connect(self._finish)

    # ---------------------------------------------------------------- steps
    def start(self):
        threading.Thread(target=self._prepare, name='video-layer-prepare', daemon=True).start()

    def _report(self, value, step):
        self.value, self.step = value, step
        self.progress.emit(value, step)
        hub.changed.emit(self.cue_id)

    def _prepare(self):
        try:
            width, height = video_layers.picture_size(self.video_path)
            if width <= 0 or height <= 0:
                raise RuntimeError('The video has no picture')
            os.makedirs(jobs_folder(), exist_ok=True)
            self.folder = tempfile.mkdtemp(prefix=self.key[:12] + '-', dir=jobs_folder())
            output_dir = os.path.join(self.folder, 'patches')
            os.makedirs(output_dir)
            colors = video_layers.picture_colors(self.video_path)
            rect = frames_rect(self.cue.get('region'), width, height)
            frames_path = os.path.join(self.folder, 'frames.mkv')
            written = write_frames(self.video_path, frames_path, self.first, self.end, self.rate, colors, rect,
                                   self.below, self.store, cancelled=lambda: self.stopped,
                                   progress=lambda value: self._report(0.2 * value, self.PREPARING),
                                   processes=self.processes, size=(width, height))
            audio_path = None
            if self.effect.needs_audio:
                audio_path = write_audio(self.video_path, os.path.join(self.folder, 'audio.wav'), self.first,
                                         self.first + written, self.rate, self.processes)
            if self.stopped:
                raise Cancelled()
            self.width, self.height = width, height
            params = {'effect': self.effect.effect, 'frames_path': frames_path, 'frames_rect': rect,
                      'start_frame': self.first, 'end_frame': self.first + written, 'fps': self.rate,
                      'width': width, 'height': height, 'colors': colors,
                      'region': region_pixels(self.cue.get('region'), width, height),
                      'audio_path': audio_path, 'video_path': self.video_path, 'output_dir': output_dir,
                      'options': video_layer_effects.options(self.effect, self.cue.get('effect_settings'))}
            self._prepared.emit(params)
        except Cancelled:
            self._stored.emit(False, '')
        except Exception as error:  # FFmpeg missing or failing, a full disk
            log.warning('video layers: frames for %s not written: %s', self.key, error)
            self._stored.emit(False, str(error))

    def _ask(self, params):
        if self.stopped:
            self._finish(False, '')
            return
        self.params = params
        self._report(0.2, self.EFFECT)
        self.provider.progress.connect(self._effect_progress)
        self.provider.patches_ready.connect(self._effect_done)
        self.provider.error.connect(self._effect_failed)
        self.provider.patch(self.request_id, params)

    def _effect_progress(self, request_id, value, message):
        if request_id == self.request_id and not self.stopped:
            self._report(0.2 + 0.75 * min(1.0, max(0.0, float(value))), self.EFFECT)

    def _effect_failed(self, request_id, message):
        if request_id == self.request_id:
            self._finish(False, '' if self.stopped else message)

    def _effect_done(self, request_id, manifest_path):
        if request_id != self.request_id or self.stopped:
            return
        self._report(0.95, self.STORING)
        threading.Thread(target=self._import, args=(manifest_path,), name='video-layer-store', daemon=True).start()

    def _import(self, manifest_path):
        try:
            patches = read_patches(manifest_path, self.params['output_dir'], self.first, self.params['end_frame'],
                                   self.width, self.height)
            self.store.begin(self.key, self.cue.get('effect') or '', self.rate, self.width, self.height,
                             self.first, self.end)
            for frame, rect, data, codec in patches:
                if self.stopped:
                    raise Cancelled()
                self.store.add(self.key, frame, rect, data, codec)
            self.store.finish(self.key, self.cue_id)
            self._stored.emit(True, '')
        except Cancelled:
            self.store.discard(self.key)
            self._stored.emit(False, '')
        except Exception as error:
            log.warning('video layers: patches for %s not kept: %s', self.key, error)
            try:
                self.store.discard(self.key)
            except Exception:
                pass
            self._stored.emit(False, str(error))

    def _finish(self, made, message):
        if self.done:
            return
        self.done = True
        for signal, slot in ((self.provider.progress, self._effect_progress),
                             (self.provider.patches_ready, self._effect_done),
                             (self.provider.error, self._effect_failed)):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        for process in self.processes:
            _kill(process)
        if self.folder:
            shutil.rmtree(self.folder, ignore_errors=True)
        if _jobs.get(self.cue_id) is self:
            del _jobs[self.cue_id]
        _states.clear()
        if made:
            self.value = 1.0
            hub.made.emit(self.key)
        self.finished.emit(made, message)
        hub.changed.emit(self.cue_id)

    def cancel(self):
        """Stop it; nothing of it is kept."""
        if self.done:
            return
        self.stopped = True
        for process in list(self.processes):
            _kill(process)
        if self.step == self.EFFECT:
            self.provider.cancel(self.request_id)
            self._finish(False, '')


def make(cue, segments=None):
    """Start making `cue`'s render; the Job, or a message saying why not."""
    segments = segments if segments is not None else session.SUBTITLE.segments
    if job_for(cue) is not None:
        return job_for(cue)
    effect = video_layer_effects.get(cue.get('effect'))
    provider = video_layer_effects.provider_of(cue.get('effect'))
    if effect is None or provider is None:
        return 'no_effect'
    video = session.VIDEO if isinstance(session.VIDEO, dict) else {}
    path = video.get('filepath')
    fingerprint = video_layers.media_fingerprint(path)
    if not path or not fingerprint:
        return 'no_video'
    rate = video_layers.fps()
    for other in cue_kinds.below(cue, segments):
        if other.get('effect') and state(other, segments, fingerprint, rate) != READY:
            return 'below_not_made'
        # A layer below is read through its mask: one an effect makes must be made too.
        mask = video_layer_masks.mask_of(other, segments)
        if mask is not None and video_layer_masks.generated(mask) \
                and state(mask, segments, fingerprint, rate) != READY:
            return 'below_not_made'
    job = Job(cue, segments, path, fingerprint, rate, effect, provider)
    _jobs[job.cue_id] = job
    _states.clear()
    job.start()
    hub.changed.emit(job.cue_id)
    return job


def cancel(cue):
    job = job_for(cue)
    if job is not None:
        job.cancel()


def cancel_all():
    """Stop every render being made (the app is closing)."""
    for job in list(_jobs.values()):
        job.cancel()


# --------------------------------------------------------------------------- #
# States                                                                      #
# --------------------------------------------------------------------------- #
_states = {}


def state(cue, segments=None, fingerprint=None, rate=None):
    """NO_EFFECT, NOT_MADE, MAKING, READY, OUT_OF_DATE or RECEIVING (a
    co-editor is sending it; see above). Asked
    for while painting: known states are kept until a render changes."""
    if not cue.get('effect'):
        return NO_EFFECT
    if job_for(cue) is not None:
        return MAKING
    if fingerprint is None:
        video = session.VIDEO if isinstance(session.VIDEO, dict) else {}
        fingerprint = video_layers.known_fingerprint(video.get('filepath'))
    if not fingerprint:
        return NOT_MADE
    segments = segments if segments is not None else session.SUBTITLE.segments
    key = video_layers.render_key(cue, segments, fingerprint, rate)
    found = _states.get((cue.get('id'), key))
    if found is None:
        store = video_layer_store.for_media(fingerprint)
        if store.ready(key):
            found = READY
        elif store.latest(cue.get('id')):
            found = OUT_OF_DATE
        else:
            found = NOT_MADE
        _states[(cue.get('id'), key)] = found
    if found != READY and key in _receiving:
        return RECEIVING
    return found


def forget_states():
    _states.clear()


_receiving = set()


def set_receiving(keys):
    """The render keys a co-editor is sending this computer now (modules.collab_service)."""
    global _receiving
    keys = set(keys)
    if keys != _receiving:
        _receiving = keys
        hub.changed.emit('')


def came(key):
    """A render made elsewhere is here now (a bundle read, or one a co-editor sent): its layers show it."""
    _states.clear()
    hub.made.emit(key)
    hub.changed.emit('')
