"""Video files laid over the video by the Video effect (modules.video_layer_builtin):
what a file is, which of its frames shows when, and its frames decoded.

A file is read by FFmpeg (video in any container FFmpeg opens, and APNG),
or by Qt (animated GIF and WebP: FFmpeg reads no animated WebP), with its
transparency where it has one: VP9's alpha (WebM) needs libvpx's decoder,
named before the input; ProRes 4444, QuickTime Animation, PNG in MOV,
APNG, GIF and WebP carry theirs in their pictures. A phone's turned video
comes upright (FFmpeg turns it; its size is the turned one).

`probe(path)` says what a file is: the Video effect's settings for it.
`clip_time(into, settings)` is where in the file a layer is `into` seconds
from its start: from its first frame, again and again when it loops,
nothing once it has ended when it does not. Frames are counted at the
project's frame rate (`frame_index`), so the preview and the renders pick
the same one.

The preview draws a layer's frames as it is shown (`reader(...)`, one per
file and size, kept a few at a time): a `Reader` decodes them on a thread
of its own, ahead of the one asked for while it plays, starting again
where one is asked for out of its way, and says `hub.ready` as they come.
Until one has come, the frame decoded nearest before it is shown. A file
much larger than it is shown is read from a smaller copy, once there is
one (modules.video_layer_copies). A
render reads them in order (`frames(...)`).

With the video engine on (modules.video_engine), a Reader decodes with
the engine's own decoder instead of an `ffmpeg` program: no program to
start at each jump (a loop's turn is a seek), and its frames come ready
to lay over the picture. It picks the frames the `ffmpeg` program's `fps`
filter picks and reads untagged colours as that program does, so the
preview shows what the render will. A file it does not read as that
program does (one turned by its metadata; a WebM's transparency where the
FFmpeg here has no libvpx) is read by the program as before.

A file whose screen is made see-through (its settings' 'key',
modules.video_layer_key) is decoded by the engine's decoder in the renders
too, and in the preview whatever plays it: the key is in that decoder, on
the frame as the file has it. One it does not read has its frames keyed as
they come from the program or from Qt.
"""

import bisect
import json
import logging
import os
import subprocess
import threading
import time
from collections import OrderedDict

from subtitld.modules import session, video_layer_key

log = logging.getLogger(__name__)

FFMPEG, QT = 'ffmpeg', 'qt'
# Pixel formats with alpha (FFmpeg's names hold an 'a' for it, and pal8 may).
_ALPHA_FORMATS = ('yuva', 'rgba', 'bgra', 'argb', 'abgr', 'gbrap', 'ya8', 'ya16', 'pal8', 'rgba64', 'bgra64')
QT_FORMATS = ('gif', 'webp')
READERS_KEPT = 4
FRAMES_KEPT = 96            # decoded frames a reader keeps
AHEAD_SECONDS = 1.5         # how far a reader decodes past the frame asked for
OWNED = 0.5                 # an owner that has not asked for a reader for this long has left it (seconds)
REST_AFTER = 0.2            # a reader not asked for this long, while another is, decodes nothing (seconds)
QT_BYTES = 600_000_000      # an animation read by Qt is made smaller to keep its frames under this
EXTENSIONS = ('mp4', 'm4v', 'mov', 'mkv', 'webm', 'avi', 'wmv', 'flv', 'mpg', 'mpeg', 'ts', 'mts', 'm2ts', 'ogv',
              '3gp', 'mxf', 'gif', 'webp', 'apng', 'png')


def _number(value, default=0.0):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if number == number and number not in (float('inf'), float('-inf')) else default


def _rate(text):
    """A frame rate as ffprobe writes it ('30000/1001'), 0 for none."""
    try:
        top, _slash, bottom = str(text or '').partition('/')
        value = float(top) / float(bottom or 1)
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0
    return value if 0 < value < 1000 else 0.0


# --------------------------------------------------------------------------- #
# What a file is                                                              #
# --------------------------------------------------------------------------- #
def _qt_animation(path):
    """(width, height, [delays in seconds]) of a GIF or WebP Qt reads as an
    animation, or None."""
    from PySide6.QtGui import QImageReader
    reader = QImageReader(str(path))
    if bytes(reader.format()).decode('ascii', 'replace').lower() not in QT_FORMATS or not reader.supportsAnimation():
        return None
    delays, size = [], None
    while True:
        image = reader.read()
        if image.isNull():
            break
        size = size or (image.width(), image.height())
        delays.append(reader.nextImageDelay())
    if size is None:
        return None
    # A delay is the one after a frame; browsers show 0 and under 20 ms as 100 ms.
    return size[0], size[1], [(delay if delay >= 20 else 100) / 1000.0 for delay in delays]


def _ffprobe(path):
    run = subprocess.run([str(session.FFPROBE_EXECUTABLE), '-v', 'error', '-show_streams', '-show_format',
                          '-of', 'json', str(path)], capture_output=True, timeout=60, check=False,
                         startupinfo=session.STARTUPINFO)
    return json.loads(run.stdout or b'{}')


def _packets_duration(path):
    """The length of a stream that says none (an APNG): its packets' durations added up."""
    run = subprocess.run([str(session.FFPROBE_EXECUTABLE), '-v', 'error', '-select_streams', 'v:0',
                          '-show_entries', 'packet=duration_time', '-of', 'csv=p=0', str(path)],
                         capture_output=True, timeout=60, check=False, startupinfo=session.STARTUPINFO)
    total = sum(_number(line.strip().strip(','), 0.0) for line in run.stdout.decode(errors='replace').splitlines())
    return total


def probe(path):
    """(settings, '') for the Video effect from the file at `path`, or
    (None, why not)."""
    from subtitld.modules import video_layers
    path = os.path.abspath(str(path))
    if not os.path.isfile(path):
        return None, 'not found'
    out = {'path': path, 'name': os.path.basename(path), 'fingerprint': video_layers.media_fingerprint(path)}
    animation = _qt_animation(path)
    if animation is not None:
        width, height, delays = animation
        duration = sum(delays)
        out.update(width=width, height=height, duration=round(duration, 4), frames=len(delays),
                   fps=round(len(delays) / duration, 3) if duration > 0 else 0.0, alpha=True, reader=QT,
                   codec=os.path.splitext(path)[1].lstrip('.').lower(), loop=True)
        return video_settings(out), ''
    try:
        found = _ffprobe(path)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return None, str(error)
    streams = [stream for stream in found.get('streams') or [] if stream.get('codec_type') == 'video'
               and not (stream.get('disposition') or {}).get('attached_pic')]
    if not streams:
        return None, 'it has no moving picture'
    stream = streams[0]
    width, height = int(_number(stream.get('width'))), int(_number(stream.get('height')))
    if width <= 0 or height <= 0:
        return None, 'its picture has no size'
    turn = 0
    for side in stream.get('side_data_list') or []:
        turn = int(_number(side.get('rotation'), 0))
    if turn == 0:
        turn = int(_number((stream.get('tags') or {}).get('rotate'), 0))
    if abs(turn) % 180 == 90:
        width, height = height, width
    codec = str(stream.get('codec_name') or '')
    pix_fmt = str(stream.get('pix_fmt') or '')
    tags = {str(key).lower(): value for key, value in (stream.get('tags') or {}).items()}
    alpha = any(pix_fmt.startswith(prefix) for prefix in _ALPHA_FORMATS) or str(tags.get('alpha_mode')) == '1'
    duration = _number(stream.get('duration')) or _number((found.get('format') or {}).get('duration'))
    if duration <= 0:
        duration = _packets_duration(path)
    fps = _rate(stream.get('avg_frame_rate')) or _rate(stream.get('r_frame_rate'))
    frames = int(_number(stream.get('nb_frames')))
    if duration <= 0 and frames > 0 and fps > 0:
        duration = frames / fps
    if duration <= 0:
        # A single picture (a PNG that is not animated): shown for as long as the layer.
        duration, frames = 0.0, 1
    animated = codec in ('apng', 'gif')
    out.update(width=width, height=height, duration=round(duration, 4), fps=round(fps, 3), frames=frames,
               alpha=bool(alpha), reader=FFMPEG, codec=codec, vp9_alpha=codec == 'vp9' and alpha,
               loop=animated)
    return video_settings(out), ''


def video_settings(settings):
    """The Video effect's settings, cleaned (see modules.video_layer_builtin)."""
    settings = settings if isinstance(settings, dict) else {}
    out = {'path': str(settings.get('path') or ''), 'name': str(settings.get('name') or '')[:255],
           'fingerprint': str(settings.get('fingerprint') or '')[:64],
           'reader': QT if settings.get('reader') == QT else FFMPEG,
           'codec': str(settings.get('codec') or '')[:32]}
    for key in ('width', 'height', 'frames'):
        out[key] = max(0, int(_number(settings.get(key))))
    for key in ('duration', 'fps'):
        out[key] = max(0.0, round(_number(settings.get(key)), 4))
    for key in ('alpha', 'vp9_alpha', 'loop'):
        out[key] = bool(settings.get(key))
    key = video_layer_key.clean(settings.get('key'))
    if key is not None:
        out['key'] = key
    return out


def resolve(settings):
    """The file a Video's settings are of, where it is on this computer: its
    path, else a file of its name beside the project or the video (a folder
    moved, or opened on another computer); None when there is none."""
    path = str((settings or {}).get('path') or '')
    if path and os.path.isfile(path):
        return path
    name = str((settings or {}).get('name') or '') or os.path.basename(path)
    if not name:
        return None
    folders = []
    subtitle = getattr(session, 'SUBTITLE', None)
    if subtitle is not None and getattr(subtitle, 'filepath', ''):
        folders.append(os.path.dirname(subtitle.filepath))
    video = session.VIDEO if isinstance(session.VIDEO, dict) else {}
    if video.get('filepath'):
        folders.append(os.path.dirname(video['filepath']))
    for folder in folders:
        candidate = os.path.join(folder, name)
        if folder and os.path.isfile(candidate):
            return candidate
    return None


# --------------------------------------------------------------------------- #
# Which frame shows when                                                      #
# --------------------------------------------------------------------------- #
def clip_time(into, settings):
    """Where in the file a layer shows `into` seconds from its start: None
    before its start, and after the file's end unless it loops. A single
    picture is shown throughout."""
    into = float(into)
    if into < 0:
        return None
    duration = float(settings.get('duration') or 0.0)
    if duration <= 0:
        return 0.0
    if settings.get('loop'):
        return into % duration
    return into if into < duration else None


def frame_index(seconds, rate):
    """The frame of the file shown at `seconds` into it, counted at `rate`
    (the project's frame rate)."""
    return int(seconds * rate + 1e-6)


def _scale_filter(size):
    return f'scale={int(size[0])}:{int(size[1])}:flags=bicubic,format=rgba' if size else 'format=rgba'


def _ffmpeg_command(path, settings, rate, size, start=0.0, loop=False, count=None):
    command = [str(session.FFMPEG_EXECUTABLE), '-v', 'error', '-nostdin']
    if loop:
        command += ['-stream_loop', '-1']
    if start > 0:
        command += ['-ss', f'{start:.6f}']
    if settings.get('vp9_alpha'):
        command += ['-c:v', 'libvpx-vp9']
    command += ['-i', str(path), '-map', '0:v:0', '-an', '-sn', '-vf', f'fps={rate:.6f},{_scale_filter(size)}']
    if count is not None:
        command += ['-frames:v', str(int(count))]
    return command + ['-f', 'rawvideo', '-pix_fmt', 'rgba', '-']


def _decoder(path, settings, size, keyed=False):
    """The video engine's decoder for a file, at `size`, where it reads it
    as the `ffmpeg` program would, with its key; None where it does not, or
    there is none. `keyed`: only for a file that has a key."""
    key = video_layer_key.active(settings)
    if settings.get('reader') == QT or (keyed and key is None):
        return None
    if key is not None and not video_layer_key.available():
        return None
    try:
        from subtitld.modules import video_engine
        from subtitld.modules.video_engine import library
        if key is None and not video_engine.enabled():
            return None
        decoder = library.Decoder(path, scaler=library.BICUBIC, colors=library.COLORS_FFMPEG,
                                  decoder='libvpx-vp9' if settings.get('vp9_alpha') else None)
    except Exception as problem:         # no such decoder here, a file it cannot open: the program tries
        log.info('video layer: %s read by ffmpeg, not the engine: %s', path, problem)
        return None
    if decoder.rotation % 360 != 0:
        decoder.close()
        return None
    if key is not None:
        decoder.set_key(video_layer_key.native(key))
    decoder.set_output(size)
    return decoder


def _decoder_time(index, rate):
    """Where the engine's decoder is asked for frame `index`: the one the
    `fps` filter gives it, the last starting before the middle of its time."""
    return max(0.0, (index + 0.5) / rate - 1e-6)


def _decoded(decoder, settings, rate, count, size, cancelled):
    """`frames()` from the engine's decoder."""
    from PySide6.QtGui import QImage
    from subtitld.modules.video_engine import library
    held = (None, None)
    for k in range(count):
        seconds = clip_time(k / rate, settings)
        if seconds is None:
            yield k, None
            continue
        index = frame_index(seconds, rate)
        if held[0] != index:
            image = QImage(int(size[0]), int(size[1]), QImage.Format_ARGB32_Premultiplied)
            pixels = library.pixels(image)
            while decoder.frame_at(_decoder_time(index, rate), pixels, image.bytesPerLine(), wait_ms=100) is None:
                if cancelled():
                    return
            del pixels
            held = (index, image)
        if cancelled():
            return
        yield k, held[1]


class NoKey(RuntimeError):
    """A file's screen cannot be made see-through here."""


class _QtFrames:
    """An animation's frames as Qt reads them, each with the time it starts,
    at `size` (or its own, made smaller to keep under QT_BYTES)."""

    def __init__(self, path, size=None):
        from PySide6.QtCore import QSize, Qt
        from PySide6.QtGui import QImage, QImageReader
        reader = QImageReader(str(path))
        self.images, self.starts = [], []
        at = 0.0
        scale = None
        while True:
            image = reader.read()
            if image.isNull():
                break
            delay = reader.nextImageDelay()
            if size:
                image = image.scaled(QSize(int(size[0]), int(size[1])), Qt.IgnoreAspectRatio,
                                     Qt.SmoothTransformation)
            elif scale is None:
                frames = max(1, reader.imageCount())
                scale = min(1.0, (QT_BYTES / max(1, frames * image.width() * image.height() * 4)) ** 0.5)
            if not size and scale is not None and scale < 1.0:
                image = image.scaled(max(1, int(image.width() * scale)), max(1, int(image.height() * scale)),
                                     Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            self.images.append(image.convertToFormat(QImage.Format_RGBA8888))
            self.starts.append(at)
            at += (delay if delay >= 20 else 100) / 1000.0
        self.duration = at

    def at(self, seconds):
        if not self.images:
            return None
        return self.images[max(0, bisect.bisect_right(self.starts, seconds) - 1)]


def frames(settings, rate, first, count, size, path=None, cancelled=lambda: False):
    """The file's frames a layer shows on its `count` frames from layer
    frame 0 (`first` is not used but for the caller), at `size` (width,
    height): yields (layer frame index from 0, QImage or None where nothing
    shows), its screen see-through where it has a key."""
    path = path or resolve(settings)
    if not path:
        raise RuntimeError(f"{settings.get('name') or 'The video file'} is not on this computer")
    key = video_layer_key.active(settings)
    if key is None:
        yield from _plain_frames(settings, rate, count, size, path, cancelled)
        return
    if not video_layer_key.available():
        # Never the screen itself, over the video, in its place.
        raise NoKey('Removing a green screen needs the video engine, which is not here')
    decoder = _decoder(path, settings, size, keyed=True)
    if decoder is not None:
        try:
            yield from _decoded(decoder, settings, rate, count, size, cancelled)
        finally:
            decoder.close()
        return
    last = made = None
    for k, image in _plain_frames(settings, rate, count, size, path, cancelled):
        if image is not None and image is not last:
            last, made = image, video_layer_key.apply(image, key)
        yield k, (None if image is None else made)


def _plain_frames(settings, rate, count, size, path, cancelled):
    """`frames()` as the `ffmpeg` program or Qt reads them, with no key."""
    from PySide6.QtGui import QImage
    times = [clip_time(k / rate, settings) for k in range(count)]
    if settings.get('reader') == QT:
        animation = _QtFrames(path, size)
        for k, seconds in enumerate(times):
            if cancelled():
                return
            yield k, (None if seconds is None else animation.at(seconds))
        return
    shown = sum(1 for seconds in times if seconds is not None)
    if shown == 0:
        for k in range(count):
            yield k, None
        return
    duration = float(settings.get('duration') or 0.0)
    loop = bool(settings.get('loop')) and duration > 0
    still = duration <= 0
    # Looping, it is read on and on; else only as far as it shows.
    wanted = count if loop else (1 if still else shown)
    command = _ffmpeg_command(path, settings, rate, size, loop=loop, count=wanted)
    width, height = int(size[0]), int(size[1])
    frame_bytes = width * height * 4
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               startupinfo=session.STARTUPINFO)
    try:
        last = None
        for k, seconds in enumerate(times):
            if cancelled():
                return
            if seconds is None:
                yield k, None
                continue
            if still and last is not None:
                yield k, last
                continue
            data = process.stdout.read(frame_bytes)
            if len(data) < frame_bytes:
                # The file ended a frame early (its length rounded): its last frame stays.
                yield k, last
                continue
            last = QImage(data, width, height, width * 4, QImage.Format_RGBA8888).copy()
            yield k, last
    finally:
        try:
            process.kill()
        except OSError:
            pass
        process.wait()


def first_frame(settings, size, path=None, at=None):
    """One frame of the file (a third of the way in, or `at` seconds), a QImage, null when it cannot be read."""
    from PySide6.QtGui import QImage
    path = path or resolve(settings)
    if not path:
        return QImage()
    duration = float(settings.get('duration') or 0.0)
    seconds = duration / 3 if at is None else at
    if settings.get('reader') == QT:
        animation = _QtFrames(path, size)
        return animation.at(seconds) or QImage()
    command = _ffmpeg_command(path, settings, 25.0, size, start=seconds, count=1)
    try:
        run = subprocess.run(command, capture_output=True, timeout=30, check=False, startupinfo=session.STARTUPINFO)
    except (OSError, subprocess.SubprocessError):
        return QImage()
    width, height = int(size[0]), int(size[1])
    if len(run.stdout) < width * height * 4:
        return QImage()
    return QImage(run.stdout, width, height, width * 4, QImage.Format_RGBA8888).copy()


# --------------------------------------------------------------------------- #
# The preview's frames                                                        #
# --------------------------------------------------------------------------- #
def _hub():
    from PySide6.QtCore import QObject, Signal

    class Hub(QObject):
        # The frame last asked for was decoded: paint again.
        ready = Signal()
        # A frame was decoded, asked for last or ahead (the video engine's
        # readers say it; it waits for each frame it will show).
        came = Signal()
    return Hub()


hub = None
_readers = OrderedDict()
_readers_lock = threading.Lock()


def signals():
    """The object whose `ready` says a frame was decoded (made on the GUI thread the first time)."""
    global hub
    if hub is None:
        hub = _hub()
    return hub


def reader(path, settings, rate, size, owner=None):
    """The Reader of `path` at `size` (width, height) and `rate`, with its
    key, made the first time; the least recent dropped past READERS_KEPT.
    `owner`: what asks for it (a layer's Video). One that was that owner's
    alone, with another key, takes this one: a key's control being dragged
    needs nothing opened."""
    signals()
    file = (str(path), int(size[0]), int(size[1]), round(float(rate), 4), bool(settings.get('vp9_alpha')),
            settings.get('reader'))
    screen = video_layer_key.active(settings)
    key = file + (repr(screen),)
    with _readers_lock:
        found = _readers.get(key)
        if found is not None:
            _readers.move_to_end(key)
            found.owners[owner] = time.monotonic()
            return found
        other = next((held for held, one in _readers.items()
                      if held[:-1] == file and one.can_rekey(screen, owner)), None) if owner is not None else None
        if other is not None:
            found = _readers[key] = _readers.pop(other)
            found.set_key(screen, settings)
            found.owners = {owner: time.monotonic()}
            return found
        found = _readers[key] = Reader(path, settings, rate, size)
        found.owners[owner] = time.monotonic()
        while len(_readers) > READERS_KEPT:
            _key, old = _readers.popitem(last=False)
            old.close()
    return found


def copied(path):
    """The file at `path` has its preview copy now (video_layer_copies): its
    readers are let go, and what waited on them asks again."""
    with _readers_lock:
        for key in [key for key in _readers if key[0] == str(path)]:
            _readers.pop(key).close()
    if hub is not None:
        hub.ready.emit()
        hub.came.emit()


def close_all():
    with _readers_lock:
        for found in _readers.values():
            found.close()
        _readers.clear()


class Reader:
    """A file's frames at one size and frame rate, decoded on a thread of its
    own: `frame(index)` gives frame `index` (counted at the rate) when it is
    decoded, else the nearest one before it decoded, and asks for it. A
    file that cannot be read gives nothing, and says it is the very frame:
    nothing waits for it.

    One left behind (the preview was another size a moment ago) does not
    go on decoding beside the one asked now: with a heavy file each would
    have half the computer, and playback wait for the one it needs."""

    asked_last = 0.0                     # when any reader was asked, by time.monotonic()

    def __init__(self, path, settings, rate, size):
        self.path, self.settings, self.rate = str(path), dict(settings), float(rate)
        self.size = (max(1, int(size[0])), max(1, int(size[1])))
        self.lock = threading.Condition()
        self.images = OrderedDict()      # index -> QImage
        self.wanted = None               # the index last asked for
        self.due = None                  # playing, the earliest still to be shown (`frame`)
        self.asked = time.monotonic()    # when this one was
        self.key = video_layer_key.active(settings)
        self.owners = {}                 # what asked for it -> when, last
        self.keyed = 0                   # another each time the key is changed
        self.stale = None                # the last frame shown with the key before, until one with this comes
        self.closed = False
        self.failed = False
        self.engine = False              # decoded by the video engine's decoder
        self.qt = None
        self.thread = threading.Thread(target=self._run, name='subtitld-video-layer-reader', daemon=True)
        self.thread.start()

    def close(self):
        with self.lock:
            self.closed = True
            self.lock.notify_all()

    def can_rekey(self, key, owner):
        """Whether this can go on with another key, for `owner`: it is its
        alone, and both have one (a file with none may be read another
        way: `_decoder`)."""
        if self.closed or self.failed or key is None or self.key is None or owner not in self.owners:
            return False
        now = time.monotonic()
        return not any(now - asked < OWNED for other, asked in self.owners.items() if other != owner)

    def set_key(self, key, settings):
        """The frames kept are another key's: decoded anew with this one,
        the last of them shown meanwhile."""
        with self.lock:
            if self.images:
                shown = self.wanted if self.wanted in self.images else max(self.images)
                self.stale = self.images[shown]
            self.images.clear()
            self.key, self.settings = key, dict(settings)
            self.keyed += 1
            self.lock.notify_all()

    def frame(self, index, gone=None):
        """(Frame `index` or the nearest before it decoded, whether it is
        the very one). `gone`: playing, how many frames before it are still
        to be shown; those earlier are not decoded, should this be behind.
        None: not playing, or not known."""
        index = max(0, int(index))
        with self.lock:
            if index in self.images:
                self.images.move_to_end(index)
                found = self.images[index]
            else:
                before = [key for key in self.images if key <= index]
                found = self.images[max(before)] if before else self.stale
            self.due = max(0, index - max(0, int(gone))) if gone is not None else None
            rested = self._resting()
            self.asked = Reader.asked_last = time.monotonic()
            if self.wanted != index or rested:
                self.wanted = index
                self.lock.notify_all()
            return found, index in self.images or self.failed

    def _resting(self):
        """Whether others are asked for frames and this one is not any more."""
        return Reader.asked_last - self.asked > REST_AFTER

    def _keep(self, index, image, keyed=0):
        """`keyed`: self.keyed as it was when `image` was asked for."""
        with self.lock:
            if keyed != self.keyed:
                return False                    # another key's: not this one's any more
            self.images[index] = image
            self.stale = None
            self.images.move_to_end(index)
            while len(self.images) > FRAMES_KEPT:
                self.images.popitem(last=False)
            asked = index == self.wanted
        # Painted again for the frame asked for, not each one decoded ahead.
        if asked and hub is not None:
            hub.ready.emit()
        if self.engine and hub is not None:
            hub.came.emit()
        return True

    def _run(self):
        try:
            if self.settings.get('reader') == QT:
                self._run_qt()
            else:
                decoder = _decoder(self.path, self.settings, self.size)
                if decoder is not None:
                    self.engine = True
                    try:
                        self._run_engine(decoder)
                    finally:
                        decoder.close()
                else:
                    self._run_ffmpeg()
        except Exception:
            log.exception('video layer: reading %s', self.path)
            self._fail()

    def _fail(self):
        with self.lock:
            self.failed = True
        if hub is not None:
            hub.ready.emit()
            hub.came.emit()

    def _run_engine(self, decoder):
        """Frames from the engine's decoder, decoded straight into the
        pictures handed out. Frame `index` is the one the `fps` filter
        gives it: the last starting before the middle of its time."""
        from PySide6.QtGui import QImage
        from subtitld.modules.video_engine import library
        width, height = self.size
        ahead = max(2, int(AHEAD_SECONDS * self.rate))
        duration = float(self.settings.get('duration') or 0.0)
        # Past the file's last frame there is only that frame again.
        last = int(duration * self.rate) if duration > 0 else 0
        next_index = None
        keyed = 0

        def going():
            """Playing: the first frame from the one due on that is not
            decoded; None when enough are. In order, however many of them
            are asked for at once: a file is quick to read forwards alone."""
            end = min(self.due + ahead, max(self.due, last))
            return next((index for index in range(self.due, end + 1) if index not in self.images), None)

        def idle():
            if self.wanted is None or self._resting():
                return True
            if self.due is not None:
                return going() is None and self.wanted in self.images
            return self.wanted in self.images and (
                next_index is None or next_index > min(self.wanted + ahead, max(self.wanted, last)))

        while True:
            with self.lock:
                while not self.closed and idle():
                    self.lock.wait()
                if self.closed:
                    return
                wanted = self.wanted
                missing = wanted not in self.images
                first = going() if self.due is not None else None
                if keyed != self.keyed:
                    # The decoder has what they were made of: from the one shown on.
                    keyed, next_index = self.keyed, None
                    decoder.set_key(video_layer_key.native(self.key) if self.key is not None else None)
            if first is not None:
                next_index = first
            elif next_index is None or (missing and wanted < next_index) or wanted > next_index + ahead:
                next_index = wanted
            if next_index in self.images:
                next_index += 1
                continue
            image = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
            pixels = library.pixels(image)
            at = _decoder_time(next_index, self.rate)
            while decoder.frame_at(at, pixels, image.bytesPerLine(), wait_ms=100) is None:
                with self.lock:
                    # Asked for elsewhere meanwhile, or gone by: there first.
                    if self.closed or self._resting() or keyed != self.keyed:
                        break
                    if self.due is not None:
                        if not self.due <= next_index <= self.due + ahead and next_index != self.wanted:
                            break
                    elif self.wanted not in self.images and (
                            self.wanted < next_index or self.wanted > next_index + ahead):
                        break
            else:
                del pixels
                self._keep(next_index, image, keyed)
                next_index += 1

    def _run_qt(self):
        animation = _QtFrames(self.path, self.size)
        while True:
            with self.lock:
                while not self.closed and (self.wanted is None or self.wanted in self.images):
                    self.lock.wait()
                if self.closed:
                    return
                index, key, keyed = self.wanted, self.key, self.keyed
            image = animation.at(index / self.rate)
            if image is not None:
                self._keep(index, video_layer_key.apply(image, key), keyed)

    def _run_ffmpeg(self):
        from PySide6.QtGui import QImage
        width, height = self.size
        frame_bytes = width * height * 4
        process, next_index = None, None
        ahead = max(2, int(AHEAD_SECONDS * self.rate))
        try:
            while True:
                with self.lock:
                    while not self.closed and (self.wanted is None or (
                            self.wanted in self.images and (process is None or next_index > self.wanted + ahead))):
                        self.lock.wait()
                    if self.closed:
                        return
                    wanted = self.wanted
                    missing = wanted not in self.images
                    key, keyed = self.key, self.keyed
                # Out of the way of the one decoding: start again where it is asked for. A frame
                # decoded already, behind where it decodes, is not: it goes on ahead.
                if process is None or (missing and wanted < next_index) or wanted > next_index + ahead:
                    if process is not None:
                        process.kill()
                        process.wait()
                    start = wanted / self.rate
                    command = _ffmpeg_command(self.path, self.settings, self.rate, self.size, start=start)
                    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                               startupinfo=session.STARTUPINFO)
                    next_index = wanted
                data = process.stdout.read(frame_bytes)
                if len(data) < frame_bytes:
                    # The file's end: what was asked past it shows its last frame.
                    process.wait()
                    process = None
                    with self.lock:
                        before = [key for key in self.images if key < next_index]
                        last = self.images.get(max(before)) if before else None
                        if last is not None and self.wanted is not None and self.wanted not in self.images:
                            self.images[self.wanted] = last
                        wanted_now = self.wanted
                    if last is not None:
                        if hub is not None:
                            hub.ready.emit()
                    with self.lock:
                        while not self.closed and self.wanted == wanted_now:
                            self.lock.wait()
                        if self.closed:
                            return
                    continue
                image = QImage(data, width, height, width * 4, QImage.Format_RGBA8888).copy()
                self._keep(next_index, video_layer_key.apply(image, key), keyed)
                next_index += 1
        finally:
            if process is not None:
                process.kill()
                process.wait()
