"""The video engine's player: what the preview asks of QMediaPlayer, done
with our own decoder (library.py). The preview holds one or the other
(`interface.preview_panel`), so the calls and signals here are
QMediaPlayer's, as far as Subtitld uses them, and so are the state and
status values.

It has no sound: the sound engine plays it, and is the clock. `clock` is
asked for the position while playing; when it has none to give (no sound
device), time itself is the clock, at the playback rate.

The picture comes as `Frame`s in `frameChanged`, already the size the
preview draws them (`set_size`). Paused, the frame is the one under the
position, exactly; until it is decoded the one before stays.

Not here yet (VIDEO_ENGINE_PLAN.md, M2 and M3): the layers composed into
the frame, rotated video turned, the file's own sound before the sound
engine has it, most of the metadata.
"""

import threading
import time

from PySide6.QtCore import QObject, QSize, QSizeF, QTimer, Qt, Signal
from PySide6.QtGui import QImage
from PySide6.QtMultimedia import QMediaMetaData, QMediaPlayer

from subtitld.modules.video_engine import library

# The presenter's period, in ms: a frame is shown at most this long after
# its time.
TICK_MS = 4
# positionChanged while playing, in seconds.
POSITION_EVERY = 0.04
# A new size is asked of the decoder once it has stood this long (a
# splitter dragged gives one at every paint), in ms.
RESIZE_REST_MS = 120
# The box frames are made to fit until the preview says its own.
FIRST_BOX = (1280, 720)


class Frame:
    """A frame of the picture, as far as the preview asks a QVideoFrame."""

    def __init__(self, image, seconds, memory):
        self.image = image
        self.seconds = seconds
        self._memory = memory           # what the image is drawn from

    def isValid(self):
        return True

    def startTime(self):
        """Its time in the file, in microseconds."""
        return int(round(self.seconds * 1_000_000))

    def size(self):
        return self.image.size()

    def toImage(self):
        """A picture of its own: this one's memory is used again two
        frames on."""
        return self.image.copy()


class MetaData:
    """What is known of the file, asked as QMediaMetaData is."""

    def __init__(self, values=None):
        self.values = values or {}

    def value(self, key):
        return self.values.get(key)


class Player(QObject):
    positionChanged = Signal(int)
    mediaStatusChanged = Signal(object)
    playbackStateChanged = Signal(object)
    # A Frame.
    frameChanged = Signal(object)
    # The file has a picture and it cannot be decoded.
    pictureFailed = Signal()
    _opened = Signal(int, object, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        # () -> seconds, or None when there is no clock but time.
        self.clock = None
        # () -> seconds: the length of a file with no picture.
        self.length = None
        self._decoder = None
        self._has_video = False
        self._status = QMediaPlayer.NoMedia
        self._state = QMediaPlayer.StoppedState
        self._rate = 1.0
        self._position = 0.0
        self._anchor = (0.0, time.perf_counter())
        self._said = None               # the position last said, and when
        self._token = 0
        self._shown = None              # the time and size of the frame out
        self._frame = None
        self._memory = [None, None]     # two pictures' worth, used in turn
        self._turn = 0
        self._box = None                # the size the preview draws at
        self.late = 0                   # ticks while playing with no frame ready
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.timeout.connect(self._apply_box)
        self._opened.connect(self._on_opened)

    # -- the file ----------------------------------------------------------

    def setSource(self, url):
        """Open the file at `url` (a QUrl; an empty one closes). It is
        opened on a thread: mediaStatusChanged says when it is."""
        path = url.toLocalFile() if url is not None and not url.isEmpty() else ''
        self._token += 1
        self._drop_decoder()
        self._timer.stop()
        self._has_video = False
        self._shown = None
        self._position = 0.0
        if self._state != QMediaPlayer.StoppedState:
            self._state = QMediaPlayer.StoppedState
            self.playbackStateChanged.emit(self._state)
        if not path:
            self._set_status(QMediaPlayer.NoMedia)
            return
        self._set_status(QMediaPlayer.LoadingMedia)
        token = self._token

        def work():
            decoder, problem = None, ''
            try:
                decoder = library.Decoder(path)
            except library.NoVideo:
                pass
            except Exception as error:
                problem = str(error) or 'failed'
            try:
                self._opened.emit(token, decoder, problem)
            except RuntimeError:        # this player is gone
                if decoder is not None:
                    decoder.close()

        threading.Thread(target=work, name='video-engine-open', daemon=True).start()

    def _on_opened(self, token, decoder, problem):
        if token != self._token:
            if decoder is not None:
                threading.Thread(target=decoder.close, daemon=True).start()
            return
        self._decoder = decoder
        self._has_video = decoder is not None or bool(problem)
        if decoder is not None:
            # Near the size the preview drew the last picture at; its next
            # paint says this one's.
            self._fit(self._box or FIRST_BOX)
            self._box = None
        self._set_status(QMediaPlayer.LoadedMedia)
        if problem:
            self.pictureFailed.emit()
        self._timer.start()

    def _drop_decoder(self):
        decoder, self._decoder = self._decoder, None
        if decoder is not None:
            # Closing waits for its thread: not on this one.
            threading.Thread(target=decoder.close, daemon=True).start()

    def close(self):
        """The end of the app: the decoder closed before this returns."""
        self._token += 1
        self._timer.stop()
        decoder, self._decoder = self._decoder, None
        if decoder is not None:
            decoder.close()

    def _set_status(self, status):
        if status != self._status:
            self._status = status
            self.mediaStatusChanged.emit(status)

    def mediaStatus(self):
        return self._status

    def hasVideo(self):
        return self._has_video

    def duration(self):
        """In milliseconds; 0 when not known."""
        seconds = self._length()
        return int(round(seconds * 1000)) if seconds > 0 else 0

    def _length(self):
        if self._decoder is not None and self._decoder.duration > 0:
            return self._decoder.duration
        if self.length is not None:
            try:
                return float(self.length() or 0.0)
            except (TypeError, ValueError):
                return 0.0
        return 0.0

    def metaData(self):
        decoder = self._decoder
        if decoder is None:
            return MetaData()
        values = {QMediaMetaData.Resolution: QSize(*decoder.shown_size()),
                  QMediaMetaData.Duration: self.duration()}
        if decoder.rate > 0:
            values[QMediaMetaData.VideoFrameRate] = decoder.rate
        return MetaData(values)

    def native_size(self):
        """The picture's size as shown, a QSizeF; empty with no picture."""
        if self._decoder is None:
            return QSizeF()
        return QSizeF(*self._decoder.shown_size())

    # -- the size frames are made ------------------------------------------

    def set_size(self, width, height):
        """The preview draws the picture `width` × `height` device pixels:
        frames are made that size, once it has stood a moment."""
        box = (max(2, int(round(width))), max(2, int(round(height))))
        if box == self._box:
            return
        self._box = box
        if self._decoder is None:
            return
        if self._shown is None:
            self._apply_box()
        else:
            self._resize_timer.start(RESIZE_REST_MS)

    def _apply_box(self):
        self._resize_timer.stop()
        if self._decoder is None or self._box is None or self._box == self._decoder.size:
            return
        self._decoder.set_output(self._box)
        self._timer.start()

    def _fit(self, box):
        """Until the preview has said its size for this picture: the
        picture's shape inside `box`."""
        width, height = self._decoder.shown_size()
        scale = min(box[0] / width, box[1] / height)
        self._decoder.set_output((max(2, int(round(width * scale))), max(2, int(round(height * scale)))))

    # -- playing -----------------------------------------------------------

    def playbackState(self):
        return self._state

    def setPlaybackRate(self, rate):
        if self._state == QMediaPlayer.PlayingState:
            self._anchor = (self._now(), time.perf_counter())
        self._rate = max(0.0, float(rate))

    def playbackRate(self):
        return self._rate

    def play(self):
        if self._state == QMediaPlayer.PlayingState:
            return
        length = self._length()
        if length > 0 and self._position >= length:
            self._position = 0.0
        self._anchor = (self._position, time.perf_counter())
        self._said = None
        self._state = QMediaPlayer.PlayingState
        if self._status == QMediaPlayer.EndOfMedia:
            self._set_status(QMediaPlayer.LoadedMedia)
        self.playbackStateChanged.emit(self._state)
        self._timer.start()

    def pause(self):
        if self._state == QMediaPlayer.PlayingState:
            self._position = self._now()
        if self._state == QMediaPlayer.PausedState:
            return
        self._state = QMediaPlayer.PausedState
        self.playbackStateChanged.emit(self._state)
        # The frame of where it stopped, should the one out be another.
        self._timer.start()

    def stop(self):
        self.pause()
        self.setPosition(0)

    def position(self):
        """In milliseconds."""
        seconds = self._now() if self._state == QMediaPlayer.PlayingState else self._position
        return int(round(seconds * 1000))

    def setPosition(self, milliseconds):
        self._position = max(0.0, milliseconds / 1000)
        self._anchor = (self._position, time.perf_counter())
        if self._status == QMediaPlayer.EndOfMedia:
            self._set_status(QMediaPlayer.LoadedMedia)
        self._timer.start()
        self.positionChanged.emit(int(milliseconds))

    def _now(self):
        """Where playback is, in seconds: the clock's word, else the time
        since the last one, at the rate."""
        at = None
        if self.clock is not None:
            try:
                at = self.clock()
            except Exception:
                at = None
        now = time.perf_counter()
        if at is None:
            at = self._anchor[0] + (now - self._anchor[1]) * self._rate
        else:
            self._anchor = (at, now)    # should the clock go, time goes on from here
        return max(0.0, at)

    # -- the presenter -----------------------------------------------------

    def _tick(self):
        playing = self._state == QMediaPlayer.PlayingState
        at = self._now() if playing else self._position
        if playing:
            length = self._length()
            if length > 0 and at >= length:
                self._ended(length)
                return
            if self._said is None or abs(at - self._said) >= POSITION_EVERY:
                self._said = at
                self.positionChanged.emit(int(round(at * 1000)))
        if self._decoder is None:
            if not playing:
                self._timer.stop()
            return
        shown = self._present(at)
        if playing:
            if not shown:
                self.late += 1
        elif shown:
            self._timer.stop()

    def _present(self, at):
        """Put out the frame showing at `at`. True when the frame out is
        that one; False while it is not decoded yet."""
        decoder = self._decoder
        try:
            pts = decoder.showing(at)
            if pts is None:
                return False
            mark = (pts, decoder.size)
            if mark == self._shown:
                return True
            width, height = decoder.size
            stride = width * 4
            memory = self._memory[self._turn]
            if memory is None or len(memory) != stride * height:
                memory = self._memory[self._turn] = bytearray(stride * height)
            pts = decoder.frame_at(at, memory, stride)
            if pts is None:
                return False
        except RuntimeError:
            self._failed()
            return False
        self._turn = 1 - self._turn
        # Opaque: the fourth byte is not looked at, the quickest to draw.
        image = QImage(memory, width, height, stride, QImage.Format_RGB32)
        self._shown = (pts, decoder.size)
        self._frame = Frame(image, pts, memory)
        self.frameChanged.emit(self._frame)
        return True

    def frame(self):
        """The frame out, or None."""
        return self._frame

    def _failed(self):
        self._drop_decoder()
        self.pictureFailed.emit()

    def _ended(self, length):
        self._position = length
        if self._decoder is not None:
            try:
                self._present(length)
            except Exception:
                pass
        self._timer.stop()
        self._state = QMediaPlayer.PausedState
        self.playbackStateChanged.emit(self._state)
        self.positionChanged.emit(int(round(length * 1000)))
        self._set_status(QMediaPlayer.EndOfMedia)

    def stats(self):
        """The decoder's counts and the late ticks, for a look at how it does."""
        counts = self._decoder.stats() if self._decoder is not None else {}
        counts['late'] = self.late
        return counts
