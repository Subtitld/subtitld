"""Tracking a cue (MOTION_TRACKING_PLAN.md): the trackers the installed
add-ons offer, the stretch of the cue a tracker can follow (cut at the shot
changes around the reference frame), the frames it reads, and the request.

1. Subtitld writes the cue's stretch of picture in the colours the preview
   shows, scaled down to fit TRACK_WIDTH x TRACK_HEIGHT: as a lossless RGB
   video (FFV1, video_layer_render.write_frames), or, for a tracker that
   asks for it ('frames': 'gray' or 'rgb'), as raw grey levels or raw RGB,
   which it reads with nothing but numpy. A tracker never decodes the video
   itself.
2. The add-on is asked (`video.track`) with the box the user drew on the
   reference frame, and follows it both ways from there. The samples it
   finds come in parts, for the preview to draw the path as it grows.
3. Its samples become the cue's track (modules.tracking): seconds from the
   cue's start, fractions of the picture.

The job can be stopped (`TrackJob.cancel`); nothing of a stopped one is kept.
"""

import logging
import os
import shutil
import tempfile
import threading
from typing import NamedTuple

from PySide6.QtCore import QObject, Signal

from subtitld.modules import session, shot_changes, tracking, video_layer_render, video_layers

log = logging.getLogger(__name__)

# The frames a tracker reads are made at most this wide (and at most
# TRACK_HEIGHT tall), smaller pictures as they are.
TRACK_WIDTH = 1280
TRACK_HEIGHT = 1280


class Tracker(NamedTuple):
    id: str                 # '<add-on id>/<tracker id>'
    name: str
    kind: str = 'object'    # 'surface' or 'object'
    speed: str = 'fast'     # 'fast' or 'slow'
    frames: str = 'ffv1'    # 'ffv1', 'gray' or 'rgb': how it reads the frames

    @property
    def addon(self):
        return self.id.split('/', 1)[0]

    @property
    def tracker(self):
        """Its id in its add-on."""
        return self.id.split('/', 1)[1] if '/' in self.id else self.id


def _providers():
    from subtitld.modules.addons.manager import get_manager
    from subtitld.modules.addons.provider import TASK_VIDEO_TRACK
    return get_manager().providers_for_task(TASK_VIDEO_TRACK)


def available():
    """The trackers this computer has, by add-on, then as each lists them."""
    out = []
    for provider in sorted(_providers(), key=lambda p: p.id):
        for found in getattr(provider, 'trackers', []) or []:
            out.append(Tracker(id=f'{provider.id}/{found["id"]}', name=found.get('name') or found['id'],
                               kind=found.get('kind') or 'object', speed=found.get('speed') or 'fast',
                               frames=found.get('frames') or 'ffv1'))
    return out


def get(tracker_id):
    return next((found for found in available() if found.id == tracker_id), None) if tracker_id else None


def provider_of(tracker_id):
    addon = str(tracker_id or '').split('/', 1)[0]
    return next((provider for provider in _providers() if provider.id == addon), None)


# --------------------------------------------------------------------------- #
# The stretch                                                                 #
# --------------------------------------------------------------------------- #
def stretch(cue, into, rate, cuts=()):
    """(first, end, reference) frames a tracker reads for `cue` with the box
    drawn `into` seconds from its start: the cue's frames, cut short at the
    shot changes (`cuts`, seconds of the video) either side of the
    reference frame, end not included."""
    first, end = video_layers.frame_range(cue, rate)
    reference = min(max(video_layers.frame_of(float(cue['start']) + float(into), rate), first), end - 1)
    for cut in cuts or ():
        frame = video_layers.frame_of(cut, rate)
        if first < frame <= reference:
            first = frame
        elif reference < frame < end:
            end = frame
    return first, end, reference


def scaled_size(width, height, most_width=TRACK_WIDTH, most_height=TRACK_HEIGHT):
    """(width, height) the frames are written at: the picture's, made
    smaller to fit, in even numbers."""
    share = min(1.0, most_width / float(width), most_height / float(height))
    w, h = int(round(width * share)), int(round(height * share))
    return max(2, w - w % 2), max(2, h - h % 2)


def cuts_for(path):
    """The shot changes found for the video at `path`, or none."""
    try:
        return shot_changes.cached_shot_changes(path) or []
    except Exception:
        return []


# The raw frame formats: ffmpeg's pixel format and the bytes of a pixel.
RAW_FRAMES = {'gray': ('gray', 1), 'rgb': ('rgb24', 3)}


def write_gray_frames(video_path, out_path, first, end, rate, colors, size, cancelled=lambda: False,
                      progress=lambda value: None, processes=None, frames='gray'):
    """Frames `first` up to `end` of `video_path` as raw pixels at
    `out_path`, scaled to `size` (width, height), one frame after another:
    grey levels, a byte a pixel, or with `frames` 'rgb' red, green and blue,
    three bytes a pixel. The number of frames written (fewer than asked
    where the video ends)."""
    import subprocess
    width, height = int(size[0]), int(size[1])
    count = max(1, end - first)
    seek = max(0.0, (first - 0.5) / rate)
    pixel_format, pixel_bytes = RAW_FRAMES[frames]
    command = [str(session.FFMPEG_EXECUTABLE), '-v', 'error', '-nostdin', '-ss', f'{seek:.6f}', '-i', str(video_path),
               '-map', '0:v:0', '-fps_mode', 'passthrough', '-frames:v', str(count),
               '-vf', f'{video_layers.rgb_filter(colors)},scale={width}:{height}:flags=area,format={pixel_format}',
               '-f', 'rawvideo', '-pix_fmt', pixel_format, '-']
    processes = processes if processes is not None else []
    frame_bytes = width * height * pixel_bytes
    written = 0
    decode = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              startupinfo=session.STARTUPINFO)
    processes.append(decode)
    try:
        with open(out_path, 'wb') as handle:
            while written < count:
                if cancelled():
                    raise video_layer_render.Cancelled()
                data = decode.stdout.read(frame_bytes)
                if len(data) < frame_bytes:
                    break
                handle.write(data)
                written += 1
                progress(written / count)
        decode.stdout.close()
        decode.wait(timeout=30)
    finally:
        video_layer_render._kill(decode)
    if written == 0:
        raise RuntimeError('The video has no picture there')
    return written


# --------------------------------------------------------------------------- #
# The job                                                                     #
# --------------------------------------------------------------------------- #
class TrackJob(QObject):
    """Tracking one cue. `progress(value 0..1, step)`, `samples(samples so
    far)` (a track's samples, seconds from the cue's start), then
    `finished(tracking or None, message)`."""

    progress = Signal(float, str)
    samples = Signal(list)
    finished = Signal(object, str)
    _prepared = Signal(dict)
    _failed = Signal(str)

    PREPARING, TRACKING = 'preparing', 'tracking'

    def __init__(self, cue, tracker, provider, video_path, rate, into, box, cuts=(), links=tracking.DEFAULT_LINKS,
                 safe=(0.1, 0.1)):
        super().__init__()
        self.cue = cue
        self.start = float(cue['start'])
        self.tracker = tracker
        self.provider = provider
        self.video_path = str(video_path)
        self.rate = float(rate)
        self.into = float(into)
        self.box = [float(value) for value in box]
        self.links = links
        self.safe = safe
        self.first, self.end, self.reference = stretch(cue, into, self.rate, cuts)
        self.found = []           # frame samples so far
        self.value, self.step = 0.0, self.PREPARING
        self.request_id = f'track-{id(self):x}'
        self.folder = None
        self.processes = []
        self.stopped = False
        self.done = False
        self._prepared.connect(self._ask)
        self._failed.connect(lambda message: self._finish(None, message))

    def start_job(self):
        threading.Thread(target=self._prepare, name='track-prepare', daemon=True).start()

    def _report(self, value, step):
        self.value, self.step = value, step
        self.progress.emit(value, step)

    def _prepare(self):
        try:
            width, height = video_layers.picture_size(self.video_path)
            if width <= 0 or height <= 0:
                raise RuntimeError('The video has no picture')
            self.folder = tempfile.mkdtemp(prefix='track-', dir=_folder())
            colors = video_layers.picture_colors(self.video_path)
            size = scaled_size(width, height)
            progress = lambda value: self._report(0.1 * value, self.PREPARING)
            if self.tracker.frames in RAW_FRAMES:
                frames_path = os.path.join(self.folder, f'frames.{self.tracker.frames}')
                written = write_gray_frames(self.video_path, frames_path, self.first, self.end, self.rate, colors,
                                            size, cancelled=lambda: self.stopped, progress=progress,
                                            processes=self.processes, frames=self.tracker.frames)
            else:
                frames_path = os.path.join(self.folder, 'frames.mkv')
                written = video_layer_render.write_frames(
                    self.video_path, frames_path, self.first, self.end, self.rate, colors, [0, 0, width, height],
                    cancelled=lambda: self.stopped, progress=progress, processes=self.processes, scaled=size)
            if self.stopped:
                raise video_layer_render.Cancelled()
            self.end = self.first + written
            self.reference = min(self.reference, self.end - 1)
            self._prepared.emit({'tracker': self.tracker.tracker, 'frames_path': frames_path,
                                 'frames_format': self.tracker.frames, 'frames_size': list(size),
                                 'frames_rect': [0, 0, width, height], 'start_frame': self.first,
                                 'end_frame': self.end, 'reference_frame': self.reference, 'fps': self.rate,
                                 'width': width, 'height': height, 'box': self.box, 'options': {}})
        except video_layer_render.Cancelled:
            self._failed.emit('')
        except Exception as error:  # FFmpeg missing or failing, a full disk
            log.warning('tracking: frames not written: %s', error)
            self._failed.emit(str(error))

    def _ask(self, params):
        if self.stopped:
            self._finish(None, '')
            return
        self._report(0.1, self.TRACKING)
        self.provider.progress.connect(self._tracker_progress)
        self.provider.samples.connect(self._tracker_samples)
        self.provider.tracked.connect(self._tracker_done)
        self.provider.error.connect(self._tracker_failed)
        self.provider.track(self.request_id, params)

    def _track_samples(self, frame_samples):
        return tracking.from_frames(frame_samples, self.start, self.rate)

    def _tracker_progress(self, request_id, value, message):
        if request_id == self.request_id and not self.stopped:
            self._report(0.1 + 0.9 * min(1.0, max(0.0, float(value))), self.TRACKING)

    def _tracker_samples(self, request_id, found):
        if request_id != self.request_id or self.stopped:
            return
        self.found.extend(found)
        self.samples.emit(self._track_samples(self.found))

    def _tracker_failed(self, request_id, message):
        if request_id == self.request_id:
            self._finish(None, '' if self.stopped else message)

    def _tracker_done(self, request_id, found):
        if request_id != self.request_id or self.stopped:
            return
        samples = [sample for sample in self._track_samples(found)]
        made = tracking.make(self.tracker.id, self.reference / self.rate - self.start, self.box, self.rate,
                             samples, cue=self.cue, links=self.links, safe=self.safe)
        if made is None:
            self._finish(None, 'The tracker found nothing')
            return
        self._finish(made, '')

    def _finish(self, made, message):
        if self.done:
            return
        self.done = True
        for signal, slot in ((self.provider.progress, self._tracker_progress),
                             (self.provider.samples, self._tracker_samples),
                             (self.provider.tracked, self._tracker_done),
                             (self.provider.error, self._tracker_failed)):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        for process in self.processes:
            video_layer_render._kill(process)
        if self.folder:
            shutil.rmtree(self.folder, ignore_errors=True)
        if made is not None:
            self.value = 1.0
        self.finished.emit(made, message)

    def cancel(self):
        """Stop it; nothing of it is kept."""
        if self.done:
            return
        self.stopped = True
        for process in list(self.processes):
            video_layer_render._kill(process)
        if self.step == self.TRACKING:
            self.provider.cancel(self.request_id)
            self._finish(None, '')


def _folder():
    folder = os.path.join(str(session.PATH_SUBTITLD_USER_CACHE), 'tracking_jobs')
    os.makedirs(folder, exist_ok=True)
    return folder


def track(cue, tracker_id, into, box, links=tracking.DEFAULT_LINKS, safe=(0.1, 0.1)):
    """Start tracking `cue` with the tracker `tracker_id` from the box `box`
    ([x, y, w, h], fractions of the picture) drawn `into` seconds from its
    start: the TrackJob, or why not ('no_tracker', 'no_video')."""
    tracker = get(tracker_id)
    provider = provider_of(tracker_id)
    if tracker is None or provider is None:
        return 'no_tracker'
    video = session.VIDEO if isinstance(session.VIDEO, dict) else {}
    path = video.get('filepath')
    if not path:
        return 'no_video'
    job = TrackJob(cue, tracker, provider, path, video_layers.fps(), into, box, cuts_for(path), links, safe)
    job.start_job()
    return job
