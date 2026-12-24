"""The video engine's decoder (packaging/video-engine/subtitld_video.c)
from Python, through ctypes. No Qt here.

A frame is asked for by time, in seconds: the frame showing then is the
last one whose timestamp is not after it. The decoder keeps the frames
around the time last asked for, decoded on a thread of its own, so asking
again a little later (playing) or a little earlier (a step back) is
answered from memory.

Frames are BGRA, premultiplied where the file's picture is see-through:
what a QImage calls ARGB32_Premultiplied (RGB32 for one that is not).
`blend` lays such a picture over another, stretched where it has to be,
without Qt and with the other threads running.
"""

import ctypes
import glob
import os
import sys

BILINEAR_FAST, BILINEAR, BICUBIC, AREA = range(4)
# How an untagged picture's colours are read: as the preview reads the
# video's, or as the `ffmpeg` program does (a Video element's render).
COLORS_PREVIEW, COLORS_FFMPEG = 0, 1

_LOG_QUIET, _LOG_ERROR = -8, 16

_state = {'tried': False, 'lib': None, 'error': None}


class Info(ctypes.Structure):
    _fields_ = [('width', ctypes.c_int32), ('height', ctypes.c_int32),
                ('rate_num', ctypes.c_int32), ('rate_den', ctypes.c_int32),
                ('duration_us', ctypes.c_int64), ('start_us', ctypes.c_int64), ('frames', ctypes.c_int64),
                ('rotation', ctypes.c_int32), ('bits', ctypes.c_int32),
                ('codec', ctypes.c_char * 32), ('pix_fmt', ctypes.c_char * 32),
                ('file_start_us', ctypes.c_int64), ('sar_num', ctypes.c_int32), ('sar_den', ctypes.c_int32),
                ('alpha', ctypes.c_int32)]


class NoVideo(Exception):
    """The file has no picture."""


class NoDecoder(Exception):
    """The FFmpeg here has not the decoder asked for by name."""


def _names():
    if sys.platform == 'win32':
        return ('subtitldvideo.dll',)
    if sys.platform == 'darwin':
        return ('libsubtitldvideo.dylib',)
    return ('libsubtitldvideo.so',)


def _candidates():
    given = os.environ.get('SUBTITLD_VIDEO_LIBRARY')
    if given:
        yield given
    here = os.path.dirname(os.path.abspath(__file__))
    for name in _names():
        yield os.path.join(here, name)


def _load_qt_ffmpeg():
    """PySide6's own FFmpeg, loaded by path so that a library built against
    it finds it: it is in no folder the loader looks in. Qt's stand-ins for
    OpenSSL and VA-API first, which that FFmpeg needs."""
    try:
        from PySide6.QtCore import QLibraryInfo
        folder = QLibraryInfo.path(QLibraryInfo.LibraryPath.LibrariesPath)
    except Exception:
        return
    mode = getattr(ctypes, 'RTLD_GLOBAL', 0)
    for pattern in ('libQt6FFmpegStub-*.so*', 'libavutil.so.*', 'libswresample.so.*', 'libswscale.so.*',
                    'libavcodec.so.*', 'libavformat.so.*'):
        for path in sorted(glob.glob(os.path.join(folder, pattern))):
            try:
                ctypes.CDLL(path, mode=mode)
            except OSError:
                pass


def _open(path):
    try:
        return ctypes.CDLL(path)
    except OSError:
        _load_qt_ffmpeg()
        return ctypes.CDLL(path)


def load():
    """The library, or None when it is not here or does not load (`error()`
    says why). Looked for once."""
    if _state['tried']:
        return _state['lib']
    _state['tried'] = True
    for path in _candidates():
        if not os.path.isfile(path):
            continue
        try:
            lib = _open(path)
            lib.sv_version.restype = ctypes.c_char_p
            lib.sv_open.restype = ctypes.c_void_p
            lib.sv_open.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
            lib.sv_open_with.restype = ctypes.c_void_p
            lib.sv_open_with.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
                                         ctypes.c_char_p, ctypes.c_int]
            lib.sv_blend_scaled.restype = None
            lib.sv_blend_scaled.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                            ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                            ctypes.c_double, ctypes.c_double, ctypes.c_double, ctypes.c_double]
            lib.sv_close.argtypes = [ctypes.c_void_p]
            lib.sv_close.restype = None
            lib.sv_info.argtypes = [ctypes.c_void_p, ctypes.POINTER(Info)]
            lib.sv_info.restype = None
            lib.sv_set_output.argtypes = [ctypes.c_void_p] + [ctypes.c_int] * 5
            lib.sv_frame_at.argtypes = [ctypes.c_void_p, ctypes.c_int64, ctypes.c_void_p, ctypes.c_int,
                                        ctypes.c_int, ctypes.POINTER(ctypes.c_int64)]
            lib.sv_stats.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int64)]
            lib.sv_stats.restype = None
            lib.sv_set_log_level.argtypes = [ctypes.c_int]
            lib.sv_set_log_level.restype = None
        except (OSError, AttributeError) as problem:
            _state['error'] = f'{path}: {problem}'
            continue
        # FFmpeg's own messages stay out of the console unless debugging.
        try:
            from subtitld.modules import console
            lib.sv_set_log_level(_LOG_ERROR if console.enabled() else _LOG_QUIET)
        except Exception:
            lib.sv_set_log_level(_LOG_QUIET)
        _state['lib'] = lib
        _state['path'] = path
        return lib
    if _state['error'] is None:
        _state['error'] = 'the library is not built (packaging/video-engine/build.sh)'
    return None


def error():
    return _state['error']


def version():
    lib = load()
    return lib.sv_version().decode() if lib is not None else None


def pixels(image):
    """A QImage's pixels as ctypes sees them (what `blend` and
    `Decoder.frame_at` take): made on the thread that owns the picture,
    and good for as long as the picture is kept and not changed."""
    memory = image.bits()
    return (ctypes.c_ubyte * memory.nbytes).from_buffer(memory)


def blend(onto, width, height, stride, picture, picture_width, picture_height, picture_stride, x, y, w, h):
    """`picture` (premultiplied BGRA) over `onto` (BGRA, opaque), stretched
    into the rectangle x, y, w, h of it, in pixels, fractions allowed. Both
    are `pixels()` or writable buffers. The other threads run meanwhile."""
    load().sv_blend_scaled(onto, width, height, stride, picture, picture_width, picture_height, picture_stride,
                           float(x), float(y), float(w), float(h))


class Decoder:
    """One video file's frames."""

    def __init__(self, path, size=None, threads=0, scaler=BILINEAR, ahead=12, behind=8, decoder=None,
                 colors=COLORS_PREVIEW):
        lib = load()
        if lib is None:
            raise RuntimeError(error())
        self.lib = lib
        self.path = str(path)
        message = ctypes.create_string_buffer(256)
        self.handle = lib.sv_open_with(os.fsencode(self.path), threads, decoder.encode() if decoder else None,
                                       colors, message, 256)
        if not self.handle:
            text = message.value.decode(errors='replace')
            if text == 'no video stream':
                raise NoVideo(self.path)
            if text.startswith('no decoder '):
                raise NoDecoder(text)
            raise RuntimeError(f'{self.path}: {text}')
        info = Info()
        lib.sv_info(self.handle, ctypes.byref(info))
        self.info = info
        self.width, self.height = info.width, info.height
        self.rate = info.rate_num / info.rate_den if info.rate_num > 0 and info.rate_den > 0 else 0.0
        self.duration = info.duration_us / 1_000_000
        # The file's 0 in the stream's time: a transport stream's first
        # frame is rarely at 0, and the player's 0 is that frame.
        self.start = info.file_start_us / 1_000_000
        self.codec = info.codec.decode(errors='replace')
        self.alpha = bool(info.alpha)
        self.rotation = info.rotation
        self.size = (info.width, info.height)
        self.scaler, self.ahead, self.behind = scaler, ahead, behind
        if size:
            self.set_output(size)

    def shown_size(self):
        """The picture's width and height as shown: the pixels' shape taken
        in (a DVD's are not square)."""
        info = self.info
        width = self.width * info.sar_num / max(1, info.sar_den)
        return max(2, int(round(width))), self.height

    def set_output(self, size, scaler=None):
        """Frames come `size` (width, height) from now on."""
        size = (max(2, int(size[0])), max(2, int(size[1])))
        if scaler is not None:
            self.scaler = scaler
        if self.lib.sv_set_output(self.handle, size[0], size[1], self.scaler, self.ahead, self.behind) != 0:
            raise ValueError(f'output {size}')
        self.size = size

    def showing(self, seconds, wait_ms=0):
        """The time of the frame showing at `seconds`, if it is decoded;
        None while it is not (it is being, from this call on). Raises
        RuntimeError when the file cannot be decoded."""
        return self._ask(seconds, None, 0, wait_ms)

    def frame_at(self, seconds, into, stride, wait_ms=0):
        """The frame showing at `seconds` copied into `into` (a writable
        buffer of size[1] rows of `stride` bytes, BGRA, or `pixels()` of a
        QImage that size): its time, or None while it is not decoded."""
        pointer = into if isinstance(into, ctypes.Array) else (ctypes.c_char * len(into)).from_buffer(into)
        return self._ask(seconds, pointer, stride, wait_ms)

    def _ask(self, seconds, pointer, stride, wait_ms):
        pts = ctypes.c_int64(-1)
        got = self.lib.sv_frame_at(self.handle, int(round((seconds + self.start) * 1_000_000)), pointer, stride,
                                   int(wait_ms), ctypes.byref(pts))
        if got < 0:
            raise RuntimeError(f'{self.path}: the picture cannot be decoded')
        if got == 0:
            return None
        return pts.value / 1_000_000 - self.start

    def stats(self):
        out = (ctypes.c_int64 * 4)()
        self.lib.sv_stats(self.handle, out)
        return dict(zip(('seeks', 'decoded', 'converted', 'retries'), out))

    def close(self):
        handle, self.handle = self.handle, None
        if handle:
            self.lib.sv_close(handle)
