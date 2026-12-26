"""The decoder prototype (packaging/video-engine) from Python, through ctypes.

The app's own binding is src/subtitld/modules/video_engine/library.py.
"""

import ctypes

import numpy


class Info(ctypes.Structure):
    _fields_ = [('width', ctypes.c_int32), ('height', ctypes.c_int32),
                ('rate_num', ctypes.c_int32), ('rate_den', ctypes.c_int32),
                ('duration_us', ctypes.c_int64), ('start_us', ctypes.c_int64), ('frames', ctypes.c_int64),
                ('rotation', ctypes.c_int32), ('bits', ctypes.c_int32),
                ('codec', ctypes.c_char * 32), ('pix_fmt', ctypes.c_char * 32),
                ('file_start_us', ctypes.c_int64), ('sar_num', ctypes.c_int32), ('sar_den', ctypes.c_int32),
                ('alpha', ctypes.c_int32)]


def load(library):
    lib = ctypes.CDLL(str(library))
    lib.sv_version.restype = ctypes.c_char_p
    lib.sv_open.restype = ctypes.c_void_p
    lib.sv_open.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
    lib.sv_close.argtypes = [ctypes.c_void_p]
    lib.sv_info.argtypes = [ctypes.c_void_p, ctypes.POINTER(Info)]
    lib.sv_set_output.argtypes = [ctypes.c_void_p] + [ctypes.c_int] * 5
    lib.sv_frame_at.argtypes = [ctypes.c_void_p, ctypes.c_int64, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                ctypes.POINTER(ctypes.c_int64)]
    lib.sv_stats.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int64)]
    lib.sv_blend.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                             ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    lib.sv_blend.restype = None
    return lib


BILINEAR_FAST, BILINEAR, BICUBIC, AREA = range(4)


class Decoder:
    def __init__(self, lib, path, size=None, threads=0, scaler=BILINEAR, ahead=12, behind=8):
        self.lib = lib
        error = ctypes.create_string_buffer(256)
        self.handle = lib.sv_open(str(path).encode(), threads, error, 256)
        if not self.handle:
            raise RuntimeError(f'{path}: {error.value.decode(errors="replace")}')
        self.info = Info()
        lib.sv_info(self.handle, ctypes.byref(self.info))
        self.rate = self.info.rate_num / max(1, self.info.rate_den)
        self.size = None
        self.set_output(size or (self.info.width, self.info.height), scaler, ahead, behind)

    def set_output(self, size, scaler=BILINEAR, ahead=12, behind=8):
        self.size = (int(size[0]), int(size[1]))
        if self.lib.sv_set_output(self.handle, self.size[0], self.size[1], scaler, ahead, behind) != 0:
            raise ValueError(f'output {size}')
        self.buffer = numpy.empty((self.size[1], self.size[0], 4), numpy.uint8)

    def frame_at(self, seconds, wait_ms=5000, copy=True, into=None):
        """(BGRA array or None, the frame's time in seconds). The array is
        the decoder's own, overwritten by the next call, unless `into`."""
        pts = ctypes.c_int64(-1)
        target = self.buffer if into is None else into
        got = self.lib.sv_frame_at(self.handle, int(round(seconds * 1_000_000)),
                                   target.ctypes.data if copy else None, target.strides[0], int(wait_ms),
                                   ctypes.byref(pts))
        if got < 0:
            raise RuntimeError('the decoder failed')
        if got == 0:
            return None, None
        return (target if copy else True), pts.value / 1_000_000

    def stats(self):
        out = (ctypes.c_int64 * 4)()
        self.lib.sv_stats(self.handle, out)
        return dict(zip(('seeks', 'decoded', 'converted', 'retries'), out))

    def close(self):
        if self.handle:
            self.lib.sv_close(self.handle)
            self.handle = None
