"""The player's frames made ready to draw, off the GUI thread (PERFORMANCE.md).

QGraphicsVideoItem draws each frame by turning it into an image and
scaling it smoothly as it paints, on the GUI thread. Here a thread of its
own turns the newest frame into an image already the size the preview
draws it, four bytes a pixel, and the preview puts it on whole pixels as it
is: a quarter of a millisecond.

The turning is OpenCV's on the frame's own planes (NV12 or YUV 4:2:0,
eight bits), by the matrix and range Qt reads the frame with: OpenCV lets
the other threads run while it works, as Qt's toImage() and scaled() do
not (from Python they held the GUI thread up to 80 ms; measured
2026-12-17). A frame any other way (a hardware one, ten bits, turned or
mirrored) and a platform without OpenCV are drawn by the item as before,
and so is a frame not made yet (the first, or the window resized).

Qt turns frames on the GPU where it can, by their tags; without one (no
RHI backend) it turns them on the CPU by BT.601, limited range, whatever
they say. Which it does here is asked once, of a frame made for it
(`qt_reads_tags`), and followed.

A frame decoded on the GPU stays there until its planes are first asked
for, and bringing them down can fail (`fetch` has when, and what Qt does
with such a frame afterwards): a frame is asked through `fetch` or `image`
before Qt is let near its pixels.
"""

import threading

from PySide6.QtCore import QObject, Signal
from PySide6.QtCore import QSize
from PySide6.QtGui import QColor, QImage
from PySide6.QtMultimedia import QVideoFrame, QVideoFrameFormat

try:
    import cv2
    import numpy
except ImportError:                     # not on every platform
    cv2 = numpy = None

# (Kr, Kb) of each matrix (ITU-R BT.601, BT.709, BT.2020).
_MATRICES = {'bt601': (0.299, 0.114), 'bt709': (0.2126, 0.0722), 'bt2020': (0.2627, 0.0593)}
_matrix_cache = {}


def available():
    return cv2 is not None


class Unreadable(Exception):
    """A frame whose planes cannot be had (`fetch`)."""


# A frame is mapped here by one thread at a time, and by Qt only once it is
# in memory. A map that fails says so through Qt's message handler, which is
# Python's (console.qt_message): on the worker's thread it waits for the GIL
# with the frame's own lock held. The GUI thread, mapping that frame from
# inside Qt (a paint) with the GIL held, then waited for the frame's lock for
# ever: the window froze (seen 2026-12-25, on Wayland). Waiting for this
# lock instead, in Python, lets go of the GIL.
_mapping = threading.Lock()


def fetch(frame):
    """Bring `frame`'s planes into system memory; whether they can be read.

    A frame decoded on the GPU is brought down the first time it is mapped,
    and that can fail. Seen on VAAPI (Intel, 2026-12-25): after every seek
    FFmpeg's decoder lets go of its hardware context and makes another, and
    a frame of the old one brought down at that moment is refused ("Error
    transferring the data to system memory: -5"). Qt (6.11) then keeps the
    empty frame it had ready for the data, so every later map of that frame
    says yes and hands out planes that are not there. Qt's own toImage()
    and paint() read them: without a GPU the process dies there (the tests,
    offscreen); with one the frame comes out blank.

    So: the frame on screen is fetched before the player is sent anywhere
    (it is in memory by the time the decoder is taken down), and a frame
    that says no here, at the first asking or any later one, is never
    handed to Qt to draw. Once in memory a frame stays there: asking again
    costs nothing. A frame that is not Qt's (nothing to map) is readable.
    """
    if frame is None:
        return False
    mapper = getattr(frame, 'map', None)
    if mapper is None:
        return True
    try:
        if not frame.isValid():
            return False
        with _mapping:
            if not mapper(QVideoFrame.ReadOnly):
                return False
    except RuntimeError:
        return False
    try:
        return frame.bytesPerLine(0) > 0
    finally:
        frame.unmap()


def image(frame):
    """`frame` as the image Qt makes of it; None for no frame and for one
    whose planes cannot be had (`fetch`)."""
    if frame is None or not fetch(frame):
        return None
    picture = frame.toImage()
    return None if picture.isNull() else picture


def matrix_of(frame_format, height):
    """('bt601' | 'bt709' | 'bt2020', full range) Qt reads frames of
    `frame_format` by; None for any other. Untagged: BT.709 above 576 lines,
    BT.601 up to them, as modules.video_layers.colors_from."""
    space = frame_format.colorSpace()
    if space == QVideoFrameFormat.ColorSpace_BT601:
        name = 'bt601'
    elif space == QVideoFrameFormat.ColorSpace_BT709:
        name = 'bt709'
    elif space == QVideoFrameFormat.ColorSpace_BT2020:
        name = 'bt2020'
    elif space == QVideoFrameFormat.ColorSpace_Undefined:
        name = 'bt709' if height > 576 else 'bt601'
    else:
        return None
    return name, frame_format.colorRange() == QVideoFrameFormat.ColorRange_Full


_reads_tags = None


def qt_reads_tags():
    """Whether Qt turns frames into pictures here by their colour tags (on
    the GPU), rather than by BT.601 limited whatever they say (on the CPU).
    Asked once, of a BT.709 full-range frame of one colour; on the GUI
    thread, where the preview's frames are turned."""
    global _reads_tags
    if _reads_tags is None:
        fmt = QVideoFrameFormat(QSize(16, 16), QVideoFrameFormat.Format_NV12)
        fmt.setColorSpace(QVideoFrameFormat.ColorSpace_BT709)
        fmt.setColorRange(QVideoFrameFormat.ColorRange_Full)
        frame = QVideoFrame(fmt)
        try:
            if not frame.map(QVideoFrame.WriteOnly):
                raise RuntimeError('cannot write a frame')
            numpy.frombuffer(frame.bits(0), numpy.uint8)[:] = 120
            chroma = numpy.frombuffer(frame.bits(1), numpy.uint8).reshape(-1, 2)
            chroma[:, 0], chroma[:, 1] = 90, 200
            frame.unmap()
            got = QColor(frame.toImage().pixel(8, 8))
            # BT.709 full range: (233, 93, 49); BT.601 limited: (236, 77, 44).
            _reads_tags = abs(got.green() - 93) < abs(got.green() - 77)
        except (RuntimeError, ValueError):
            _reads_tags = True
    return _reads_tags


def transform(name, full):
    """The 3 × 4 matrix cv2.transform turns (Y, U, V) into (B, G, R) by."""
    key = (name, full)
    if key not in _matrix_cache:
        kr, kb = _MATRICES[name]
        kg = 1.0 - kr - kb
        k, kc = (1.0, 1.0) if full else (255.0 / 219.0, 255.0 / 224.0)
        rows = numpy.array([[k, 2.0 * (1.0 - kb) * kc, 0.0],
                            [k, -2.0 * kb * (1.0 - kb) / kg * kc, -2.0 * kr * (1.0 - kr) / kg * kc],
                            [k, 0.0, 2.0 * (1.0 - kr) * kc]], numpy.float32)
        offset = -(rows @ numpy.array([0.0 if full else 16.0, 128.0, 128.0], numpy.float32))
        _matrix_cache[key] = numpy.hstack([rows, offset[:, None]])
    return _matrix_cache[key]


def _turned(frame, frame_format):
    """Whether `frame` is drawn turned or mirrored (a phone's video, say)."""
    for value in (frame.rotation(), frame_format.rotation()):
        if int(getattr(value, 'value', value) or 0):
            return True
    return bool(frame.mirrored() or frame_format.isMirrored())


def convert(frame, size, by_tags=True):
    """`frame` (a QVideoFrame) as (QImage, the array it is drawn from) at
    `size` (width, height), RGB32; None for a frame made otherwise than
    this can read. Turned by its tags, or (`by_tags` false) by BT.601
    limited, as Qt without a GPU. Unreadable is raised for a frame whose
    planes cannot be had (`fetch`): Qt is not to draw that one either."""
    if cv2 is None or frame.handleType() != QVideoFrame.NoHandle:
        return None
    frame_format = frame.surfaceFormat()
    pixel = frame_format.pixelFormat()
    if pixel not in (QVideoFrameFormat.Format_NV12, QVideoFrameFormat.Format_YUV420P):
        return None
    if _turned(frame, frame_format) or frame_format.scanLineDirection() != QVideoFrameFormat.TopToBottom:
        return None
    width, height = frame.width(), frame.height()
    matrix = matrix_of(frame_format, height) if by_tags else ('bt601', False)
    if matrix is None or width < 2 or height < 2:
        return None
    with _mapping:
        mapped = frame.map(QVideoFrame.ReadOnly)
    if not mapped:
        raise Unreadable()
    try:
        if frame.bytesPerLine(0) <= 0:
            raise Unreadable()          # mapped once already, and it failed then
        luma = numpy.frombuffer(frame.bits(0), numpy.uint8).reshape(-1, frame.bytesPerLine(0))[:height, :width]
        out_size = (int(size[0]), int(size[1]))
        y = cv2.resize(luma, out_size, interpolation=cv2.INTER_AREA)
        half_w, half_h = width // 2, height // 2
        if pixel == QVideoFrameFormat.Format_NV12:
            chroma = numpy.frombuffer(frame.bits(1), numpy.uint8).reshape(-1, frame.bytesPerLine(1))
            chroma = chroma[:half_h, :half_w * 2].reshape(half_h, half_w, 2)
            uv = cv2.resize(chroma, out_size, interpolation=cv2.INTER_LINEAR)
            u, v = uv[:, :, 0], uv[:, :, 1]
        else:
            planes = []
            for index in (1, 2):
                plane = numpy.frombuffer(frame.bits(index), numpy.uint8).reshape(-1, frame.bytesPerLine(index))
                planes.append(cv2.resize(plane[:half_h, :half_w], out_size, interpolation=cv2.INTER_LINEAR))
            u, v = planes
    finally:
        frame.unmap()
    bgr = cv2.transform(cv2.merge([y, u, v]), transform(*matrix))
    bgra = cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA)
    image = QImage(bgra.data, out_size[0], out_size[1], 4 * out_size[0], QImage.Format_RGB32)
    return image, bgra


class Scaler(QObject):
    """Turns the newest frame handed to it into an image the size wanted."""

    ready = Signal()
    _made = Signal(object, object, object, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.size = None            # (width, height) in device pixels
        self.image = None           # the newest frame, made
        self.frame_time = None      # its start time, microseconds
        self._array = None          # what self.image is drawn from
        self._condition = threading.Condition()
        self._wanted = None         # (frame, size, generation) waiting
        self._by_tags = True        # turned as Qt turns them here (qt_reads_tags)
        self._last = None
        self._stopped = False
        self._generation = 0        # a new video, a new one: what was made before is dropped
        self._made.connect(self._on_made)
        self._thread = None
        if available():
            self._by_tags = qt_reads_tags()
            self._thread = threading.Thread(target=self._run, name='video-frames', daemon=True)
            self._thread.start()

    def want(self, size, frame=None):
        """Make `frame` (or the last one handed over, again) at `size`."""
        if self._thread is None:
            return
        with self._condition:
            frame = frame if frame is not None else self._last
            if frame is None or not size:
                return
            self._last = frame
            self._wanted = (frame, size, self._generation)
            self._condition.notify()

    def submit(self, frame):
        """A new frame came: made at the size last drawn, if one was."""
        if self._thread is None:
            return
        with self._condition:
            self._last = frame
        if self.size is not None:
            self.want(self.size, frame)

    def resize(self, width, height):
        """The preview draws the picture `width` × `height` device pixels:
        a new size has the last frame made again. The size, rounded."""
        size = (max(1, int(round(width))), max(1, int(round(height))))
        if size != self.size:
            self.size = size
            self.want(size)
        return size

    def forget(self):
        """Another video: nothing made of the last one is drawn."""
        with self._condition:
            self._last = None
            self._wanted = None
            self._generation += 1
        self.image = self.frame_time = self._array = None

    def stop(self):
        with self._condition:
            self._stopped = True
            self._condition.notify()

    def _run(self):
        while True:
            with self._condition:
                while self._wanted is None and not self._stopped:
                    self._condition.wait()
                if self._stopped:
                    return
                (frame, size, generation), self._wanted = self._wanted, None
            try:
                made = convert(frame, size, self._by_tags)
                at = frame.startTime()
            except Unreadable:
                # Nothing is said of it: the frame before stays drawn (the
                # item would hand this one to Qt) until the next one comes.
                continue
            except (RuntimeError, ValueError, AttributeError, TypeError, cv2.error):
                made, at = None, None
            try:
                self._made.emit(made, at, size, generation)
            except RuntimeError:         # the preview is gone
                return

    def _on_made(self, made, at, size, generation):
        if generation != self._generation:
            return                       # another video's
        if made is None:
            # A frame this cannot read: the item draws it, as Qt does.
            if self.image is not None:
                self.image = self.frame_time = self._array = None
                self.ready.emit()
            return
        if size != self.size:
            return                       # made for a size no longer drawn
        self.image, self._array = made
        self.frame_time = at
        self.ready.emit()
