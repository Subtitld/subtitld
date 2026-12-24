"""The video engine's player: what the preview asks of QMediaPlayer, done
with our own decoder (library.py). The preview holds one or the other
(`interface.preview_panel`), so the calls and signals here are
QMediaPlayer's, as far as Subtitld uses them, and so are the state and
status values.

It has no sound: the sound engine plays it, and is the clock. `clock` is
asked for the position while playing; when it has none to give (no sound
device), time itself is the clock, at the playback rate.

The picture comes as `Frame`s in `frameChanged`, already the size the
preview draws them (`set_size`), and whole: the video's frame with every
video layer showing at it laid over (compositor.py). `layers` is asked
what is laid over each frame, a little ahead of its time; a frame one of
whose layers has not come is not shown. Paused, the frame out is the one
under the position, exactly and whole; until it is, the one before stays.
Playing, the picture holds the last whole frame while a later one waits
for a layer, and the sound goes on: `late` counts the frames that were not
there at their time, `held` how long the picture stood for them.

Not here yet (VIDEO_ENGINE_PLAN.md, M3): rotated video turned, the file's
own sound before the sound engine has it, most of the metadata.
"""

import threading
import time

from PySide6.QtCore import QObject, QSize, QSizeF, QTimer, Qt, Signal
from PySide6.QtMultimedia import QMediaMetaData, QMediaPlayer

from subtitld.modules import video_layers
from subtitld.modules.video_engine import compositor as composing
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
# Layers still on their way are asked about again this often, in seconds,
# when nothing has said one came.
ASK_AGAIN = 0.05
# While playing, the layers about to start are made ready this often.
PREPARE_EVERY = 0.25
# A frame waits this long for a layer, in seconds. Then it is shown without
# it and counted (`gave_up`): a file that cannot be read must not stop the
# picture for good.
HOLD_LIMIT = 3.0


class Frame:
    """A frame of the picture, as far as the preview asks a QVideoFrame:
    the video's, with the video layers showing at it laid over. `number`
    is the frame its layers are of, `key` what they were."""

    def __init__(self, image, seconds, number=0, key=()):
        self.image = image
        self.seconds = seconds
        self.number = number
        self.key = key

    def isValid(self):
        return True

    def startTime(self):
        """Its time in the file, in microseconds."""
        return int(round(self.seconds * 1_000_000))

    def size(self):
        return self.image.size()

    def toImage(self):
        """A picture of its own."""
        return self.image.copy()


class _Nothing:
    """No layers over a frame."""
    items, pending, key = (), False, ()


class _Known:
    """What was last heard of a frame's layers: their key, whether one was
    on its way, since when, and whether the frame was let go without it."""
    __slots__ = ('key', 'pending', 'since', 'forced')

    def __init__(self, key, pending, since, forced):
        self.key, self.pending, self.since, self.forced = key, pending, since, forced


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
    # A whole frame was made (said from the compositor's thread).
    _made = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        # () -> seconds, or None when there is no clock but time.
        self.clock = None
        # () -> seconds: the length of a file with no picture.
        self.length = None
        # (frame number, playing, (width, height)) -> what is laid over that
        # frame of the picture, drawn `width` × `height`: an object with
        # `items` ((x, y, w, h in 0..1, QImage), lowest first), `pending`
        # (one is still on its way) and `key` (the same for the same
        # pictures in the same places); None for nothing. Asked ahead.
        self.layers = None
        # () -> the frames a second the layers are counted at.
        self.frame_rate = None
        # (frame number) -> None: the layers about to start after that
        # frame are made ready.
        self.prepare = None
        # () -> seconds, or None: where playback is about to go back to (a
        # stretch being repeated).
        self.loop_start = None
        self._decoder = None
        self._compositor = None
        self._known = {}                # frame number -> _Known
        self._stale = False             # every frame's layers are to be asked again
        self._came = False              # something a frame waited for has come
        self._asked_at = 0.0
        self._prepared_at = 0.0
        self._whole = None              # the compositor's frame that is out
        self._jumped = True             # the place changed since the frame out
        self._settling = True           # no frame on time yet since a start, a jump or a new size
        self._late_mark = None
        self._held_since = None
        self._has_video = False
        self._status = QMediaPlayer.NoMedia
        self._state = QMediaPlayer.StoppedState
        self._rate = 1.0
        self._position = 0.0
        self._anchor = (0.0, time.perf_counter())
        self._said = None               # the position last said, and when
        self._token = 0
        self._frame = None
        self._box = None                # the size the preview draws at
        self.late = 0                   # frames that were not whole at their time, while playing
        self.held = 0.0                 # seconds the picture stood for them
        self.gave_up = 0                # frames shown without a layer that never came
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.timeout.connect(self._apply_box)
        self._opened.connect(self._on_opened)
        self._made.connect(self._on_made)

    # -- the file ----------------------------------------------------------

    def setSource(self, url):
        """Open the file at `url` (a QUrl; an empty one closes). It is
        opened on a thread: mediaStatusChanged says when it is."""
        path = url.toLocalFile() if url is not None and not url.isEmpty() else ''
        self._token += 1
        self._drop_decoder()
        self._timer.stop()
        self._has_video = False
        self._whole = None
        self._jumped = self._settling = True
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
            self._compositor = composing.Compositor(decoder, came=lambda: self._say_made(token))
            self._known = {}
            self._stale = self._jumped = self._settling = True
        self._set_status(QMediaPlayer.LoadedMedia)
        if problem:
            self.pictureFailed.emit()
        self._timer.start()

    def _say_made(self, token):
        """From the compositor's thread: a whole frame was made."""
        try:
            self._made.emit(token)
        except RuntimeError:            # this player is gone
            pass

    def _on_made(self, token):
        if token == self._token and self._compositor is not None:
            self._timer.start()
            self._tick()

    @staticmethod
    def _close(compositor, decoder):
        # The compositor first: it asks the decoder.
        if compositor is not None:
            compositor.close()
        if decoder is not None:
            decoder.close()

    def _drop_decoder(self):
        decoder, self._decoder = self._decoder, None
        compositor, self._compositor = self._compositor, None
        self._known = {}
        if decoder is not None or compositor is not None:
            # Closing waits for their threads: not on this one.
            threading.Thread(target=self._close, args=(compositor, decoder), daemon=True).start()

    def close(self):
        """The end of the app: the decoder closed before this returns."""
        self._token += 1
        self._timer.stop()
        decoder, self._decoder = self._decoder, None
        compositor, self._compositor = self._compositor, None
        self._close(compositor, decoder)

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
        if self._whole is None:
            self._apply_box()
        else:
            self._resize_timer.start(RESIZE_REST_MS)

    def _apply_box(self):
        self._resize_timer.stop()
        if self._decoder is None or self._box is None or self._box == self._decoder.size:
            return
        self._decoder.set_output(self._box)
        self._compositor.resize(self._decoder.size)
        # The layers drawn at the picture's size are drawn again.
        self._stale = self._settling = True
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
        self._settling = True
        self._prepared_at = 0.0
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
        if self._held_since is not None:
            self.held += time.perf_counter() - self._held_since
            self._held_since = None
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
        self._jumped = self._settling = True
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

    # -- the layers --------------------------------------------------------

    def nudge(self):
        """Something a frame may wait for has come (a patch read, a file's
        frame decoded): the frames waiting are asked about again."""
        self._came = True
        self._wake()

    def changed(self):
        """What is laid over the picture may have changed: every frame's
        layers are asked again, and the frames whose have are made again."""
        self._stale = True
        self._wake()

    def check(self):
        """As the preview paints: the frame out's layers asked once more.
        Whatever has the preview painted again without saying what changed
        (a layer dragged, a setting tried) is seen here."""
        frame = self._frame
        if frame is None or self.layers is None or self._compositor is None:
            return
        plan = self._ask(frame.number, False)
        known = self._known.get(frame.number)
        if plan.key != (known.key if known is not None else frame.key) \
                or (known is not None and plan.pending != known.pending):
            self.changed()

    def _wake(self):
        if self._compositor is not None and not self._timer.isActive():
            self._timer.start()

    def _layers_rate(self):
        rate = 0.0
        if self.frame_rate is not None:
            try:
                rate = float(self.frame_rate() or 0.0)
            except (TypeError, ValueError):
                rate = 0.0
        if rate <= 0 and self._decoder is not None:
            rate = self._decoder.rate
        return rate if rate > 0 else video_layers.DEFAULT_FPS

    def _ask(self, number, playing):
        if self.layers is None:
            return _Nothing
        return self.layers(number, playing, self._decoder.size) or _Nothing

    def _offer(self, number, playing, now):
        """The compositor is told what is laid over the frames it is about
        to make: those from `number` on, as they stand now."""
        compositor = self._compositor
        ahead = composing.AHEAD + 2 if playing else 1
        first, last = max(0, number - 1), number + ahead
        again = self._came or now - self._asked_at >= ASK_AGAIN
        stale, self._stale, self._came = self._stale, False, False
        numbers = list(range(first, last + 1))
        numbers += [wanted for wanted in compositor.wants() if not first <= wanted <= last]
        waited = False
        for wanted in numbers:
            known = self._known.get(wanted)
            if known is not None and not stale and not known.pending:
                continue
            waited = waited or (known is not None and known.pending)
            if known is not None and not stale and not again:
                continue
            # The frames playback comes to last say how far ahead to read.
            plan = self._ask(wanted, playing and wanted == last)
            since = None
            if plan.pending:
                since = known.since if known is not None and known.since is not None else now
            forced = plan.pending and now - since > HOLD_LIMIT
            if forced and not (known is not None and known.forced):
                self.gave_up += 1
            if known is None or known.key != plan.key or known.pending != plan.pending or known.forced != forced:
                compositor.offer(wanted, composing.Layers(
                    plan.key, plan.pending and not forced,
                    tuple(composing.Layer(*item) for item in plan.items)))
            self._known[wanted] = _Known(plan.key, plan.pending, since, forced)
        if again and (waited or stale):
            self._asked_at = now
        # The frames gone by are let go soon: what is laid over each is kept
        # with it, and a layer's picture can be as large as the frame.
        if len(self._known) > 2 * (ahead + 2):
            keep = range(first - 2, last + 3)
            self._known = {wanted: known for wanted, known in self._known.items() if wanted in keep}
            compositor.forget(keep)
        if playing and self.prepare is not None and now - self._prepared_at >= PREPARE_EVERY:
            self._prepared_at = now
            self.prepare(number)
            back = self.loop_start() if self.loop_start is not None else None
            if back is not None:
                # Where a repeated stretch starts again: its layers read now.
                start = video_layers.frame_of(back, self._layers_rate())
                for wanted in range(start, start + 3):
                    self._ask(wanted, False)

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
        compositor = self._compositor
        if compositor is None:
            if not playing:
                self._timer.stop()
            return
        if compositor.failed:
            self._failed()
            return
        if self._present(at, playing) and not playing:
            self._timer.stop()

    def _present(self, at, playing):
        """Put out the whole frame showing at `at`. True when the frame out
        is that one; False while it is not made yet (the one out stays)."""
        compositor = self._compositor
        rate = self._layers_rate()
        number = video_layers.frame_of(at, rate)
        now = time.perf_counter()
        self._offer(number, playing, now)
        compositor.aim(at, playing, rate)
        whole, looked_at, due = compositor.take(at)
        if not playing:
            # The frame of this very place, and nothing else.
            exact = whole is not None and looked_at == at and due is not None and whole.seconds == due
            if exact and whole is not self._whole:
                self._put_out(whole)
            return exact
        # Whether the newest whole frame is the one due, as far as the
        # compositor has looked (a few ms behind this).
        on_time = (whole is not None and due is not None and looked_at is not None
                   and 0.0 <= at - looked_at < 0.25 and whole.seconds >= due - 1e-6)
        out = self._whole
        if whole is not None and whole is not out:
            # A jump is followed by the frame of where it landed; else the
            # picture goes on, to the newest frame that is whole.
            if on_time if (self._jumped or out is None) else whole.seconds >= out.seconds:
                self._put_out(whole)
        if on_time:
            self._settling = False
            if self._held_since is not None:
                self.held += now - self._held_since
                self._held_since = None
        elif not self._settling:
            mark = due if due is not None and looked_at is not None and 0.0 <= at - looked_at < 0.25 else -1 - number
            if mark != self._late_mark:
                self._late_mark = mark
                self.late += 1
            if self._held_since is None:
                self._held_since = now
        return on_time

    def _put_out(self, whole):
        self._whole = whole
        self._jumped = False
        self._frame = Frame(whole.image, whole.seconds, whole.number, whole.key)
        self.frameChanged.emit(self._frame)

    def frame(self):
        """The frame out, or None."""
        return self._frame

    def _failed(self):
        self._drop_decoder()
        self.pictureFailed.emit()

    def _ended(self, length):
        self._position = length
        if self._held_since is not None:
            self.held += time.perf_counter() - self._held_since
            self._held_since = None
        self._state = QMediaPlayer.PausedState
        self.playbackStateChanged.emit(self._state)
        self.positionChanged.emit(int(round(length * 1000)))
        self._set_status(QMediaPlayer.EndOfMedia)
        # The last frame, should the one out be another: the timer goes on
        # until it is out.
        if self._compositor is None:
            self._timer.stop()

    def stats(self):
        """The decoder's counts and the presenter's, for a look at how it does."""
        counts = self._decoder.stats() if self._decoder is not None else {}
        counts['late'] = self.late
        counts['held_ms'] = round(self.held * 1000, 1)
        counts['gave_up'] = self.gave_up
        counts['made'] = self._compositor.made if self._compositor is not None else 0
        return counts
