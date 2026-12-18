"""A small copy of the open video, every frame a keyframe, for scrubbing
(PERFORMANCE.md).

Dragging the playhead asks for a new frame many times a second. In a video
whose keyframes are seconds apart, each exact frame is decoded from the
keyframe before it: a tenth of a second or more at 1080p, so the player
shows a frame now and then and the picture stutters. In this copy every
frame stands alone and is small (HEIGHT lines): one is read in a few
milliseconds, so the preview shows a frame for each move of the hand
(interface.scrub_frames), and the exact frame of the original once it
rests.

It is made once per video in the background, at a low priority and with a
few threads, beside the proxies (modules.proxy), keyed by the video's path,
size and time (a changed video makes it again), and the copies kept are
held under LIMIT_BYTES, the least recently used going first. Video only,
H.264 all-intra, as the proxies are.

Qt-free: the maker is a thread of its own, its end said by a callback (on
its thread).
"""

import os
import subprocess
import threading

from subtitld.modules import session, utils

HEIGHT = 360
CRF = 30
THREADS = 4
LIMIT_BYTES = 3 * 1024 ** 3
SUFFIX = '_scrub.mkv'

_makers = {}
_lock = threading.Lock()


def enabled():
    config = session.CONFIG if isinstance(session.CONFIG, dict) else {}
    return config.get('scrub_copies', True) is not False


def path_for(source):
    """Where the copy of `source` is kept; None when `source` cannot be read."""
    key = utils.get_cache_key(source)
    return os.path.join(str(session.PATH_SUBTITLD_DATA_PROXY), key + SUFFIX) if key else None


def ready(source):
    """The copy of `source` when it is made, else None. Its time is touched,
    so the copies used last are kept longest."""
    path = path_for(source) if source else None
    if path is None:
        return None
    try:
        if os.path.getsize(path) > 0:
            try:
                os.utime(path)
            except OSError:
                pass
            return path
    except OSError:
        pass
    return None


def making(source):
    with _lock:
        maker = _makers.get(source)
        return maker is not None and maker.is_alive()


def command(source, output, colors=None):
    """The FFmpeg command that makes the copy of `source` at `output`.
    `colors` ({'matrix', 'range'}, modules.video_layers.picture_colors) are
    how the preview reads the source's colours: the copy is turned from
    them into BT.601, limited range, and tagged so, which is how OpenCV
    reads it (interface.scrub_frames): its frames look as the player's."""
    colors = colors or {'matrix': 'bt709', 'range': 'tv'}
    # No taller than HEIGHT (never made bigger), even sides.
    scale = (f"scale=-2:'min({HEIGHT},trunc(ih/2)*2)':in_color_matrix={colors['matrix']}:"
             f"in_range={colors['range']}:out_color_matrix=bt601:out_range=tv")
    return [str(session.FFMPEG_EXECUTABLE), '-hide_banner', '-loglevel', 'error', '-nostdin', '-y',
            '-threads', str(THREADS), '-i', str(source), '-map', '0:v:0', '-an', '-sn', '-dn',
            '-vf', scale, '-pix_fmt', 'yuv420p',
            '-colorspace', 'smpte170m', '-color_primaries', 'smpte170m', '-color_trc', 'smpte170m', '-color_range', 'tv',
            '-c:v', 'libx264', '-preset', 'veryfast', '-tune', 'fastdecode', '-crf', str(CRF),
            '-g', '1', '-x264-params', 'keyint=1:scenecut=0', '-threads', str(THREADS), str(output)]


def _low_priority():
    try:
        os.nice(10)
    except (AttributeError, OSError):
        pass


class Maker(threading.Thread):
    """Makes the copy of `source`; `done(source, path or None)` after."""

    def __init__(self, source, done=None):
        super().__init__(name='scrub-copy', daemon=True)
        self.source = source
        self.done = done
        self.process = None
        self.cancelled = False

    def run(self):
        output = path_for(self.source)
        partial = (output or '') + '.part.mkv'
        made = None
        try:
            if output is None:
                raise OSError('the video cannot be read')
            os.makedirs(os.path.dirname(output), exist_ok=True)
            options = {'stdout': subprocess.DEVNULL, 'stderr': subprocess.PIPE}
            if os.name == 'posix':
                options['preexec_fn'] = _low_priority
            else:
                options['startupinfo'] = session.STARTUPINFO
                options['creationflags'] = getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0)
            from subtitld.modules import video_layers
            colors = video_layers.picture_colors(self.source)
            self.process = subprocess.Popen(command(self.source, partial, colors), **options)
            _out, error = self.process.communicate()
            if self.process.returncode == 0 and not self.cancelled and os.path.getsize(partial) > 0:
                os.replace(partial, output)
                made = output
                prune(keep=output)
        except (OSError, ValueError):
            made = None
        finally:
            if made is None:
                try:
                    os.remove(partial)
                except OSError:
                    pass
            with _lock:
                if _makers.get(self.source) is self:
                    del _makers[self.source]
        if self.done is not None and not self.cancelled:
            self.done(self.source, made)

    def cancel(self):
        self.cancelled = True
        try:
            if self.process is not None and self.process.poll() is None:
                self.process.terminate()
        except OSError:
            pass


def is_copy(source):
    """Whether `source` is a scrub copy itself."""
    return str(source).endswith(SUFFIX)


def ensure(source, done=None, kind=None):
    """Start making the copy of `source` unless it is made, being made, or
    not wanted (switched off, or sound alone). Whether it started."""
    if not source or kind == 'audio' or not enabled() or not os.path.isfile(source) or is_copy(source):
        return False
    if ready(source):
        return False
    with _lock:
        maker = _makers.get(source)
        if maker is not None and maker.is_alive():
            return False
        # One copy at a time: a video opened after another stops the other's.
        for other in list(_makers.values()):
            other.cancel()
        maker = Maker(source, done)
        _makers[source] = maker
    maker.start()
    return True


def cancel_all():
    with _lock:
        makers = list(_makers.values())
    for maker in makers:
        maker.cancel()


def prune(keep=None, limit=LIMIT_BYTES):
    """The copies kept under `limit` bytes, the least recently used going
    first (never `keep`)."""
    folder = str(session.PATH_SUBTITLD_DATA_PROXY)
    try:
        names = [name for name in os.listdir(folder) if name.endswith(SUFFIX)]
    except OSError:
        return
    found = []
    for name in names:
        path = os.path.join(folder, name)
        try:
            stat = os.stat(path)
        except OSError:
            continue
        found.append((stat.st_mtime, stat.st_size, path))
    total = sum(size for _when, size, _path in found)
    for _when, size, path in sorted(found):
        if total <= limit:
            break
        if path == keep:
            continue
        try:
            os.remove(path)
            total -= size
        except OSError:
            pass
