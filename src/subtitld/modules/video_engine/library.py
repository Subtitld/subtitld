"""The video engine's decoder (packaging/video-engine/subtitld_video.c)
from Python, through ctypes. No Qt here.

A frame is asked for by time, in seconds: the frame showing then is the
last one whose timestamp is not after it. The decoder keeps the frames
around the time last asked for, decoded on a thread of its own, so asking
again a little later (playing) or a little earlier (a step back) is
answered from memory.

Frames are BGRA, premultiplied where the file's picture is see-through:
what a QImage calls ARGB32_Premultiplied (RGB32 for one that is not), and
turned as the file says its picture is shown (a phone's video held
upright). `blend` lays such a picture over another, stretched where it has
to be, without Qt and with the other threads running. `Decoder.set_key`
and `key_picture` make a green screen's colour see-through.

Also here, as they need the same FFmpeg and nothing else: `picture` (a
PNG's pixels, decoded with the other threads running, which Qt's own
reader does not let them), `file_tags` (what a file says of itself) and
`Sound` (a file's sound, read from any sample on).
"""

import ctypes
import glob
import os
import sys

from subtitld.modules.video_engine import source_build

BILINEAR_FAST, BILINEAR, BICUBIC, AREA = range(4)
# How an untagged picture's colours are read: as the preview reads the
# video's, or as the `ffmpeg` program does (a Video element's render).
COLORS_PREVIEW, COLORS_FFMPEG = 0, 1

_LOG_QUIET, _LOG_ERROR = -8, 16

_state = {'tried': False, 'lib': None, 'error': None}
# FFmpeg's libraries, each after the ones it needs.
_FFMPEG = ('avutil', 'swresample', 'swscale', 'avcodec', 'avformat')


class Info(ctypes.Structure):
    _fields_ = [('width', ctypes.c_int32), ('height', ctypes.c_int32),
                ('rate_num', ctypes.c_int32), ('rate_den', ctypes.c_int32),
                ('duration_us', ctypes.c_int64), ('start_us', ctypes.c_int64), ('frames', ctypes.c_int64),
                ('rotation', ctypes.c_int32), ('bits', ctypes.c_int32),
                ('codec', ctypes.c_char * 32), ('pix_fmt', ctypes.c_char * 32),
                ('file_start_us', ctypes.c_int64), ('sar_num', ctypes.c_int32), ('sar_den', ctypes.c_int32),
                ('alpha', ctypes.c_int32), ('transposed', ctypes.c_int32)]


class Key(ctypes.Structure):
    """A screen's colour to be made see-through (subtitld_video.c, "the
    key"): the colour, 0 to 255 each; the shares of it, 0 to 1, below which
    a pixel is all kept and above which it is all gone; how much of its
    light on what is kept is taken away, 0 to 1; and whether what is kept
    is shown instead, white on black."""
    _fields_ = [('red', ctypes.c_float), ('green', ctypes.c_float), ('blue', ctypes.c_float),
                ('low', ctypes.c_float), ('high', ctypes.c_float), ('spill', ctypes.c_float),
                ('matte', ctypes.c_int32)]


class NoVideo(Exception):
    """The file has no picture."""


class NoDecoder(Exception):
    """The FFmpeg here has not the decoder asked for by name."""


class NoSound(Exception):
    """The file has no sound."""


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


def _qt_ffmpeg():
    """Where PySide6 keeps its own FFmpeg (the first of the folders that
    has it), and its libraries' names there, each after the ones it
    needs."""
    if sys.platform == 'win32':
        import PySide6
        # Beside Qt's own DLLs; a frozen app may have them at its top.
        folders = [os.path.dirname(PySide6.__file__), getattr(sys, '_MEIPASS', None)]
        return [folder for folder in folders if folder], ['%s-*.dll' % name for name in _FFMPEG]
    from PySide6.QtCore import QLibraryInfo
    folders = [QLibraryInfo.path(QLibraryInfo.LibraryPath.LibrariesPath)]
    if sys.platform == 'darwin':
        return folders, ['lib%s.*.dylib' % name for name in _FFMPEG]
    # Qt's stand-ins for OpenSSL and VA-API first, which that FFmpeg needs.
    return folders, ['libQt6FFmpegStub-*.so*'] + ['lib%s.so.*' % name for name in _FFMPEG]


def _load_qt_ffmpeg():
    """PySide6's own FFmpeg, loaded by path so that a library built against
    it finds it: it is in no folder the loader looks in."""
    try:
        folders, patterns = _qt_ffmpeg()
    except Exception:
        return
    mode = getattr(ctypes, 'RTLD_GLOBAL', 0)
    for folder in folders:
        found = [sorted(glob.glob(os.path.join(folder, pattern))) for pattern in patterns]
        if not any(found):
            continue
        for paths in found:
            for path in paths:
                try:
                    ctypes.CDLL(path, mode=mode)
                except OSError:
                    pass
        return


def _open(path):
    if sys.platform == 'win32':
        # Windows has no path written in a library to look along (the
        # RPATH a package's build gives it elsewhere: build.sh), and takes
        # a library of the same name that is loaded already: PySide6's
        # FFmpeg first, which the library is built against there.
        _load_qt_ffmpeg()
        return ctypes.CDLL(path)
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
    paths = list(_candidates())
    if paths and not os.environ.get('SUBTITLD_VIDEO_LIBRARY'):
        # Run from the source, it is built the first time (source_build.py).
        source_build.ensure(paths[0])
    for path in paths:
        if not os.path.isfile(path):
            continue
        try:
            lib = _open(path)
            lib.sv_version.restype = ctypes.c_char_p
            lib.sv_linked.restype = ctypes.c_uint
            lib.sv_decodes.restype = ctypes.c_int
            lib.sv_decodes.argtypes = [ctypes.c_char_p]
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
            lib.sv_has.argtypes = [ctypes.c_void_p, ctypes.c_int64]
            lib.sv_picture.restype = ctypes.c_void_p
            lib.sv_picture.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.POINTER(ctypes.c_int),
                                       ctypes.POINTER(ctypes.c_int)]
            lib.sv_free.argtypes = [ctypes.c_void_p]
            lib.sv_free.restype = None
            lib.sv_file_tags.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int]
            lib.sv_file_cover.restype = ctypes.c_void_p
            lib.sv_file_cover.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_int)]
            lib.sv_sound_open.restype = ctypes.c_void_p
            lib.sv_sound_open.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
            lib.sv_sound_info.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int64)]
            lib.sv_sound_info.restype = None
            lib.sv_sound_read.argtypes = [ctypes.c_void_p, ctypes.c_int64, ctypes.c_int, ctypes.c_void_p]
            lib.sv_sound_close.argtypes = [ctypes.c_void_p]
            lib.sv_sound_close.restype = None
            lib.sv_set_log_level.argtypes = [ctypes.c_int]
            lib.sv_set_log_level.restype = None
        except (OSError, AttributeError) as problem:
            _state['error'] = f'{path}: {problem}'
            continue
        try:
            # Subtitld's own effects on the frame (a library built before
            # them has none: `on_frame`).
            lib.sv_blend_through.restype = None
            lib.sv_blend_through.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                             ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                             ctypes.c_double, ctypes.c_double, ctypes.c_double, ctypes.c_double,
                                             ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
            lib.sv_bounds.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                      ctypes.POINTER(ctypes.c_int)]
            lib.sv_soften.argtypes = [ctypes.c_void_p] + [ctypes.c_int] * 6
            lib.sv_soften_by.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_double]
            lib.sv_blur.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, ctypes.c_double, ctypes.c_int]
            lib.sv_place.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                     ctypes.POINTER(ctypes.c_double), ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
            _state['on_frame'] = True
        except AttributeError:
            _state['on_frame'] = False
        try:
            lib.sv_set_key.argtypes = [ctypes.c_void_p, ctypes.POINTER(Key)]
            lib.sv_key.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.POINTER(Key),
                                   ctypes.c_int]
            _state['keys'] = True
        except AttributeError:          # a library built before it
            _state['keys'] = False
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
        _state['error'] = 'the library is not built (packaging/video-engine/build.sh)' + (
            f': {source_build.problem()}' if source_build.problem() else '')
    return None


def error():
    return _state['error']


def version():
    lib = load()
    return lib.sv_version().decode() if lib is not None else None


def linked():
    """The libavcodec the library found when it was loaded, as (major,
    minor, micro): `version()` names the one it was built with."""
    lib = load()
    if lib is None:
        return None
    number = lib.sv_linked()
    return number >> 16, (number >> 8) & 255, number & 255


def decodes(name):
    """Whether the library's FFmpeg decodes a format, named as FFmpeg names
    it ('av1'), with no GPU's help, which is the only way the engine
    decodes: True or False, None without the library or for a name FFmpeg
    does not know. PySide6's own FFmpeg does not decode AV1 so."""
    lib = load()
    if lib is None:
        return None
    answer = lib.sv_decodes(name.encode())
    return None if answer < 0 else bool(answer)


def where():
    """The library's file, once loaded."""
    return _state.get('path') if load() is not None else None


def pixels(image):
    """A QImage's pixels as ctypes sees them (what `blend` and
    `Decoder.frame_at` take): made on the thread that owns the picture,
    and good for as long as the picture is kept and not changed."""
    memory = image.bits()
    return (ctypes.c_ubyte * memory.nbytes).from_buffer(memory)


def blend(onto, width, height, stride, picture, picture_width, picture_height, picture_stride, x, y, w, h,
          amount=1.0, mask=None, mask_stride=0):
    """`picture` (premultiplied BGRA) over `onto` (BGRA, opaque), stretched
    into the rectangle x, y, w, h of it, in pixels, fractions allowed. Both
    are `pixels()` or writable buffers. `amount`, 0 to 1: how much of it
    shows (a layer that fades); `mask`: a selection it shows through, a
    byte a pixel of `onto`, `mask_stride` a row (a layer laid through its
    mask). Both need a library that has the frame's effects (`on_frame`).
    The other threads run meanwhile."""
    if amount >= 1.0 and mask is None:
        load().sv_blend_scaled(onto, width, height, stride, picture, picture_width, picture_height, picture_stride,
                               float(x), float(y), float(w), float(h))
    else:
        load().sv_blend_through(onto, width, height, stride, picture, picture_width, picture_height,
                                picture_stride, float(x), float(y), float(w), float(h),
                                int(round(max(0.0, min(1.0, amount)) * 256)), mask, int(mask_stride))


def on_frame():
    """Whether the library works Subtitld's own effects out on the frame
    (`blur`, `soften`, `bounds`, `place`, a `blend` faded or through a
    mask): one built before them does not."""
    return load() is not None and bool(_state.get('on_frame'))


def keys():
    """Whether the library makes a screen's colour see-through (`Key`): one
    built before that does not."""
    return load() is not None and bool(_state.get('keys'))


def key_picture(picture, width, height, stride, key, threads=2):
    """A picture keyed where it stands: BGRA not premultiplied (a QImage's
    ARGB32), which is then premultiplied (ARGB32_Premultiplied). `picture`
    is `pixels()` or a writable buffer. False when it could not be. The
    other threads run meanwhile."""
    return load().sv_key(picture, int(width), int(height), int(stride), ctypes.byref(key), int(threads)) == 0


BLUR, PIXELATE = 0, 1


def blur(onto, width, height, stride, rect, kind, strength, amount=1.0, mask=None, mask_stride=0):
    """The rectangle `rect` (x, y, w, h, in pixels) of `onto` (BGRA,
    opaque) blurred (BLUR: a Gaussian of `strength` pixels) or made into
    squares (PIXELATE: `strength` pixels wide), where it stands: `amount`
    of it, 0 to 1, and through `mask` where one is given (a byte a pixel of
    `onto`, `mask_stride` a row). False when there was no memory for it.
    The other threads run meanwhile."""
    x, y, w, h = (int(value) for value in rect)
    return load().sv_blur(onto, width, height, stride, mask, int(mask_stride), x, y, w, h, int(kind),
                          float(strength), int(round(max(0.0, min(1.0, amount)) * 256))) == 0


def bounds(grey, width, height, stride):
    """(x, y, w, h) of where a selection is other than nothing (`grey`: a
    byte a pixel, `pixels()` of a Grayscale8 or Alpha8 picture); None when
    it is nothing anywhere."""
    out = (ctypes.c_int * 4)()
    if not load().sv_bounds(grey, width, height, stride, out):
        return None
    return out[0], out[1], out[2], out[3]


def place(selection, selection_width, selection_height, selection_stride, into, width, height, stride, matrix,
          rect, amount=1.0, invert=False):
    """A selection (a byte a pixel) carried onto a picture's own (`into`,
    a byte a pixel, `width` x `height`: all of it written), moved, sized
    and turned in one go: a pixel of `rect` (x, y, w, h) is what the
    selection is where `matrix` takes its middle to (six numbers: across
    m0 X + m2 Y + m4, down m1 X + m3 Y + m5), nothing past the selection's
    edges and around `rect`; then `amount` of it, 0 to 1, inside out first
    where `invert`. Both are `pixels()` or writable buffers. Gives where
    the picture is anything, (x, y, w, h), None when nowhere; False for
    sizes that cannot be. The other threads run meanwhile."""
    out = (ctypes.c_int * 4)()
    x, y, w, h = (int(value) for value in rect)
    found = load().sv_place(selection, int(selection_width), int(selection_height), int(selection_stride), into,
                            int(width), int(height), int(stride), (ctypes.c_double * 6)(*matrix), x, y, w, h,
                            int(round(max(0.0, min(1.0, amount)) * 256)), 1 if invert else 0, out)
    if found < 0:
        return False
    return (out[0], out[1], out[2], out[3]) if found else None


def soften(grey, width, height, stride, radii):
    """A selection's edge made soft, where it stands (`grey`: a byte a
    pixel, writable): three box blurs of half-widths `radii`, the
    picture's edges held. False when there was no memory for it."""
    first, second, third = (int(value) for value in radii)
    return load().sv_soften(grey, width, height, stride, first, second, third) == 0


def soften_by(grey, width, height, stride, sigma):
    """The same by a Gaussian of `sigma` pixels (three box blurs that make
    one, whatever its reach)."""
    return load().sv_soften_by(grey, width, height, stride, float(sigma)) == 0


def picture(data, make):
    """Decode `data` (the bytes of a PNG, or of a WebP that keeps its
    pixels exactly) with the other threads running. `make(width, height)`
    is called once its size is known, on this thread, and gives where its
    pixels go: `pixels()` of a QImage that size (BGRA premultiplied, a row
    straight after the last), or None to leave it. True when they were put
    there; False when the bytes are neither (a WebP that does not keep
    them exactly comes out a little otherwise from one FFmpeg to the next:
    Qt reads those), are broken, or the FFmpeg here cannot read them."""
    lib = load()
    if lib is None:
        return False
    width, height = ctypes.c_int(), ctypes.c_int()
    pointer = lib.sv_picture(data, len(data), ctypes.byref(width), ctypes.byref(height))
    if not pointer:
        return False
    try:
        into = make(width.value, height.value)
        if into is None:
            return False
        ctypes.memmove(into, pointer, width.value * height.value * 4)
    finally:
        lib.sv_free(pointer)
    return True


def file_tags(path):
    """What the file at `path` says of itself: {name: text}. Its tags are
    'tag:title' and so on, lower case; the rest duration_us, bit_rate,
    video_bit_rate, video_codec, hdr, audio_bit_rate, audio_codec,
    sample_rate, channels, where known. {} when it cannot be read."""
    lib = load()
    if lib is None:
        return {}
    out = ctypes.create_string_buffer(32768)
    if lib.sv_file_tags(os.fsencode(str(path)), out, len(out)) < 0:
        return {}
    found = {}
    for line in out.value.decode(errors='replace').split('\n'):
        name, mark, value = line.partition('=')
        if mark and name not in found:
            found[name] = value
    return found


def file_cover(path):
    """The picture attached to the file at `path` (an album's cover), as
    the file stores it: a PNG's or a JPEG's bytes. None when it has none."""
    lib = load()
    if lib is None:
        return None
    size = ctypes.c_int(0)
    pointer = lib.sv_file_cover(os.fsencode(str(path)), ctypes.byref(size))
    if not pointer:
        return None
    try:
        return ctypes.string_at(pointer, size.value)
    finally:
        lib.sv_free(pointer)


class Sound:
    """One file's sound, two channels at `rate` samples a second, read from
    any sample on. Samples are counted from the sound's own first one."""

    def __init__(self, path, rate=48000):
        lib = load()
        if lib is None:
            raise RuntimeError(error())
        self.lib = lib
        self.path = str(path)
        self.rate = int(rate)
        message = ctypes.create_string_buffer(256)
        self.handle = lib.sv_sound_open(os.fsencode(self.path), self.rate, message, 256)
        if not self.handle:
            text = message.value.decode(errors='replace')
            if text == 'no sound':
                raise NoSound(self.path)
            raise RuntimeError(f'{self.path}: {text}')
        info = (ctypes.c_int64 * 4)()
        lib.sv_sound_info(self.handle, info)
        # As the file says its length: one that says none has 0.
        self.frames = int(info[0])
        self.source_rate, self.source_channels = int(info[1]), int(info[2])
        # Where its first sample is in the file's time, in seconds.
        self.start = info[3] / 1_000_000

    def read(self, start, count, into):
        """`count` samples from sample `start` on into `into` (the address
        of count × 2 floats), silence where the file has none: how many
        were the file's."""
        if not self.handle:
            return 0
        return self.lib.sv_sound_read(self.handle, int(start), int(count), into)

    def close(self):
        handle, self.handle = self.handle, None
        if handle:
            self.lib.sv_sound_close(handle)


class Decoder:
    """One video file's frames."""

    def __init__(self, path, size=None, threads=0, scaler=BILINEAR, ahead=12, behind=8, decoder=None,
                 colors=COLORS_PREVIEW, start=None):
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
        # As shown: a picture on its side has the file's the other way.
        self.transposed = bool(info.transposed)
        self.width, self.height = (info.height, info.width) if self.transposed else (info.width, info.height)
        self.rate = info.rate_num / info.rate_den if info.rate_num > 0 and info.rate_den > 0 else 0.0
        self.duration = info.duration_us / 1_000_000
        # The file's 0 in the stream's time: a transport stream's first
        # frame is rarely at 0, and the player's 0 is that frame. `start`
        # says another (0 for a copy made of a video, whose times are the
        # player's already).
        self.start = info.file_start_us / 1_000_000 if start is None else float(start)
        self.codec = info.codec.decode(errors='replace')
        self.alpha = bool(info.alpha)
        self.rotation = info.rotation
        self.size = (self.width, self.height)
        self.scaler, self.ahead, self.behind = scaler, ahead, behind
        if size:
            self.set_output(size)

    def shown_size(self):
        """The picture's width and height as shown: the pixels' shape taken
        in (a DVD's are not square)."""
        info = self.info
        width = info.width * info.sar_num / max(1, info.sar_den)
        shown = max(2, int(round(width))), info.height
        return (shown[1], shown[0]) if self.transposed else shown

    def set_output(self, size, scaler=None):
        """Frames come `size` (width, height) from now on."""
        size = (max(2, int(size[0])), max(2, int(size[1])))
        if scaler is not None:
            self.scaler = scaler
        if self.lib.sv_set_output(self.handle, size[0], size[1], self.scaler, self.ahead, self.behind) != 0:
            raise ValueError(f'output {size}')
        self.size = size

    def set_key(self, key):
        """Frames come keyed by `key` (a Key) from now on, see-through where
        the screen was; as they are with None. The ones decoded are made
        again from what they were decoded to."""
        self.lib.sv_set_key(self.handle, ctypes.byref(key) if key is not None else None)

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

    def has(self, seconds):
        """Whether the frame showing at `seconds` is decoded. Nothing is
        asked: the decoder goes on with what it was at."""
        return bool(self.handle) and bool(
            self.lib.sv_has(self.handle, int(round((seconds + self.start) * 1_000_000))))

    def stats(self):
        out = (ctypes.c_int64 * 4)()
        self.lib.sv_stats(self.handle, out)
        return dict(zip(('seeks', 'decoded', 'converted', 'retries'), out))

    def close(self):
        handle, self.handle = self.handle, None
        if handle:
            self.lib.sv_close(handle)
