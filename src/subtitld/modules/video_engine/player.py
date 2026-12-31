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
video layer showing at it laid over (compositor.py). What is laid over a
frame is worked out on the compositor's thread, from the `scene` this
player hands it: this thread, the window's, only asks for the scene when
it may have changed (`changed`, `check`) and shows the frames that come.
(`layers`, asked on this thread for each frame a little ahead of its
time, is how it was before, and still how it is without a `scene`.) A
frame one of whose layers has not come is not shown. Paused, the frame out is the one
under the position, exactly and whole; until it is, the one before stays.
Playing, the picture holds the last whole frame while a later one waits
for a layer, and the sound goes on: `late` counts the frames that were not
there at their time, `held` for how long they were not. Where that goes on,
the machine having more to do than time for, frames are passed over and
the picture goes on with those that can be whole (Compositor._play):
`longest` is the longest it stood still.

A dragged playhead asks for places faster than a video with keyframes
seconds apart gives their frames: `scrub` sends the picture alone to a
place and takes its frame from the video's scrub copy (`set_quick`), whole
all the same; `setPosition` there then gives the frame exactly. A file
with sound alone has its canvas for a picture (`set_canvas`), the layers
laid over it as over a video's frames. `still` is the video's own frame at
its own size, with nothing over it, for a picture kept or sent.

The file's own sound, until the sound engine has it extracted, is sound.py.
"""

import threading
import time

from PySide6.QtCore import QDateTime, QObject, QSize, QSizeF, QTimer, Qt, Signal
from PySide6.QtGui import QImage
from PySide6.QtMultimedia import QMediaMetaData, QMediaPlayer, QtVideo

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
# The scene is asked for again this often, in seconds, when nothing has
# said it may have changed.
SCENE_EVERY = 0.5
# A frame waits this long for a layer, in seconds. Then it is shown without
# it and counted (`gave_up`): a file that cannot be read must not stop the
# picture for good.
HOLD_LIMIT = 3.0
# The picture follows the clock's word (the sound's) at a steady pace: what
# it is off by is made up for over CLOCK_EASE seconds, or at once when it is
# off by more than CLOCK_OFF.
CLOCK_EASE = 0.5
CLOCK_OFF = 0.1
# `still` waits this long for the frame, in ms.
STILL_WAIT_MS = 4000

# A file's tags (FFmpeg's names) as QMediaMetaData has them, as Qt's own
# player reads them: the first of a key that the file has.
_TAGS = (('title', QMediaMetaData.Title), ('comment', QMediaMetaData.Comment),
         ('description', QMediaMetaData.Description), ('synopsis', QMediaMetaData.Description),
         ('genre', QMediaMetaData.Genre), ('date', QMediaMetaData.Date), ('year', QMediaMetaData.Date),
         ('creation_time', QMediaMetaData.Date), ('language', QMediaMetaData.Language),
         ('author', QMediaMetaData.Author), ('artist', QMediaMetaData.ContributingArtist),
         ('copyright', QMediaMetaData.Copyright), ('publisher', QMediaMetaData.Publisher),
         ('album', QMediaMetaData.AlbumTitle), ('album_artist', QMediaMetaData.AlbumArtist),
         ('track', QMediaMetaData.TrackNumber), ('performer', QMediaMetaData.LeadPerformer),
         ('composer', QMediaMetaData.Composer))
_TURNS = {0: QtVideo.Rotation.None_, 90: QtVideo.Rotation.Clockwise90, 180: QtVideo.Rotation.Clockwise180,
          270: QtVideo.Rotation.Clockwise270}


def metadata_of(tags):
    """What a file says of itself (library.file_tags) by QMediaMetaData's keys."""
    values = {}
    for name, key in _TAGS:
        text = (tags.get('tag:' + name) or '').strip()
        if not text or key in values:
            continue
        if key == QMediaMetaData.Date:
            for form in (Qt.ISODateWithMs, Qt.ISODate):
                moment = QDateTime.fromString(text, form)
                if moment.isValid():
                    text = moment
                    break
        elif key == QMediaMetaData.TrackNumber:
            first = text.split('/')[0].strip()
            text = int(first) if first.isdigit() else text
        values[key] = text
    for name, key in (('audio_bit_rate', QMediaMetaData.AudioBitRate), ('video_bit_rate', QMediaMetaData.VideoBitRate)):
        if (tags.get(name) or '').isdigit():
            values[key] = int(tags[name])
    if 'hdr' in tags:
        values[QMediaMetaData.HasHdrContent] = tags['hdr'] == '1'
    return values


class Frame:
    """A frame of the picture, as far as the preview asks a QVideoFrame:
    the video's (or a canvas, for sound alone), with the video layers
    showing at it laid over. `number` is the frame its layers are of, `key`
    what they were."""

    def __init__(self, image, seconds, number=0, key=(), rough=False):
        self.image = image
        self.seconds = seconds
        self.number = number
        self.key = key
        # The picture under the layers is the scrub copy's (a dragged
        # playhead's), not the video's own.
        self.rough = rough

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

    def keys(self):
        return list(self.values)

    def isEmpty(self):
        return not self.values


class Player(QObject):
    positionChanged = Signal(int)
    mediaStatusChanged = Signal(object)
    playbackStateChanged = Signal(object)
    # A Frame.
    frameChanged = Signal(object)
    # The file has a picture and it cannot be decoded.
    pictureFailed = Signal()
    _opened = Signal(int, object, str)
    _tagged = Signal(int, object)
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
        # () -> what is laid over the picture, as it stands now: an object
        # the compositor's thread asks for each frame's layers
        # (`plan(frame number, playing, (width, height))`, which gives what
        # `layers` does, and `prepare(frame number)`), the same object for
        # as long as nothing changed; None for nothing. Asked on this
        # thread when something may have changed, so it must be quick when
        # nothing has. With it, `layers` and `prepare` are not asked.
        self.scene = None
        # () -> the frames a second the layers are counted at.
        self.frame_rate = None
        # (frame number) -> None: the layers about to start after that
        # frame are made ready.
        self.prepare = None
        # () -> seconds, or None: where playback is about to go back to (a
        # stretch being repeated).
        self.loop_start = None
        # The picture under the layers: the file's decoder, or a Still
        # (the canvas of a file with sound alone).
        self._decoder = None
        self._compositor = None
        self._path = ''
        self._tags = {}                 # what the file says of itself, by QMediaMetaData's keys
        self._canvas = None             # the picture of a file with sound alone
        self._quick_path = None         # the video's scrub copy
        self._quick = False             # the place is a dragged playhead's: its frame fast, not exact
        self._chasing = False           # a dragged playhead's frame is on its way and not out yet
        self._next = None               # where the hand went meanwhile, with no copy to look at
        self._known = {}                # frame number -> _Known
        self._scene = None              # the scene the compositor has
        self._scene_at = 0.0            # when it was last asked for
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
        self._following = False         # the clock has been followed since playback started or jumped
        self._said = None               # the position last said, and when
        self._token = 0
        self._frame = None
        self._box = None                # the size the preview draws at
        self.late = 0                   # frames that were not whole at their time, while playing
        self.held = 0.0                 # seconds the picture stood for them
        self.gave_up = 0                # frames shown without a layer that never came
        self.longest = 0.0              # the longest the picture stood between two frames, playing, in seconds
        self._out_at = None             # when the frame out came, while playing
        self._jumped_to = 0.0           # where the last jump went
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.timeout.connect(self._apply_box)
        self._opened.connect(self._on_opened)
        self._tagged.connect(self._on_tagged)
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
        self._whole = self._frame = None
        self._jumped = self._settling = True
        self._position = 0.0
        self._path = path
        self._tags = {}
        self._quick_path = None
        self._quick = self._chasing = False
        self._next = None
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
                return
            # What the file says of itself, once the picture is on its way.
            values = metadata_of(library.file_tags(path))
            cover = library.file_cover(path)
            if cover:
                # As QMediaPlayer says it: the picture attached to the file.
                image = QImage.fromData(cover)
                if not image.isNull():
                    values[QMediaMetaData.ThumbnailImage] = image
            try:
                self._tagged.emit(token, values)
            except RuntimeError:
                pass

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
            self._compositor.set_quick(self._quick_path)
            self._known = {}
            self._stale = self._jumped = self._settling = True
        self._set_status(QMediaPlayer.LoadedMedia)
        if problem:
            self.pictureFailed.emit()
        elif decoder is None:
            self._use_canvas()
        self._timer.start()

    def _on_tagged(self, token, values):
        if token == self._token:
            self._tags = values

    # -- sound alone: its canvas -------------------------------------------

    def set_canvas(self, image):
        """The picture of a file with sound alone (a QImage; None for
        none): the layers are laid over it as over a video's frames. Said
        as often as the preview likes: the same picture again is nothing."""
        if image is self._canvas:
            return
        self._canvas = image
        self._use_canvas()

    def _use_canvas(self):
        base = self._decoder
        if isinstance(base, library.Decoder) or self._has_video \
                or self._status in (QMediaPlayer.NoMedia, QMediaPlayer.LoadingMedia):
            return
        image = self._canvas
        if image is None or image.isNull():
            if base is not None:
                self._drop_decoder()
                self._whole = self._frame = None
            return
        if base is None:
            token = self._token
            self._decoder = composing.Still(image, self._layers_rate())
            self._fit(self._box or FIRST_BOX)
            self._box = None
            self._compositor = composing.Compositor(self._decoder, came=lambda: self._say_made(token))
            self._known = {}
        else:
            # Another picture: every frame is made again, at the size the
            # preview's next paint says (it may be of another shape).
            base.set_picture(image)
            self._fit(base.size)
            self._compositor.resize(base.size)
            self._whole = None
            self._box = None
        self._stale = self._jumped = self._settling = True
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
        values = dict(self._tags)
        decoder = self._decoder
        if isinstance(decoder, library.Decoder):
            values[QMediaMetaData.Resolution] = QSize(*decoder.shown_size())
            if decoder.rate > 0:
                values[QMediaMetaData.VideoFrameRate] = decoder.rate
            turn = _TURNS.get(decoder.rotation % 360)
            if turn is not None:
                values[QMediaMetaData.Orientation] = turn
        if self._status not in (QMediaPlayer.NoMedia, QMediaPlayer.LoadingMedia) and self.duration() > 0:
            values[QMediaMetaData.Duration] = self.duration()
        return MetaData(values)

    def native_size(self):
        """The picture's size as shown, a QSizeF; empty with no picture."""
        if self._decoder is None:
            return QSizeF()
        return QSizeF(*self._decoder.shown_size())

    def still(self):
        """The video's own frame of where the picture is, at the video's
        own size and with nothing laid over it, as a QImage; None when
        there is none (no picture, or it cannot be decoded). It is decoded
        for this, which takes a moment: for a picture kept or sent, not
        for drawing."""
        decoder, frame = self._decoder, self._frame
        if not isinstance(decoder, library.Decoder) or frame is None:
            return None
        try:
            own = library.Decoder(decoder.path, ahead=1, behind=0)
        except Exception:
            return None
        image, got = None, None
        try:
            own.set_output(own.shown_size())
            image = QImage(own.size[0], own.size[1],
                           QImage.Format_ARGB32_Premultiplied if own.alpha else QImage.Format_RGB32)
            pixels = library.pixels(image)
            got = own.frame_at(frame.seconds + 0.001, pixels, image.bytesPerLine(), wait_ms=STILL_WAIT_MS)
            del pixels
        except Exception:
            got = None
        finally:
            # Closing waits for its thread: not on this one.
            threading.Thread(target=own.close, daemon=True).start()
        return image if got is not None else None

    # -- a dragged playhead ------------------------------------------------

    def set_quick(self, path):
        """The video's scrub copy is at `path` (modules.scrub_copy; None
        for none): `scrub` reads from it."""
        self._quick_path = str(path) if path else None
        if self._compositor is not None and isinstance(self._decoder, library.Decoder):
            self._compositor.set_quick(self._quick_path)

    def scrub(self, seconds):
        """The picture alone to `seconds`, as soon as a frame of there can
        be shown: the scrub copy's, unless the video's own is decoded
        already (a step to the frame beside), or there is no copy. Whole
        all the same. Paused only, and nothing is said of the position:
        `setPosition` there, once the hand rests, gives the frame exactly."""
        if self._state == QMediaPlayer.PlayingState:
            return
        seconds = max(0.0, float(seconds))
        compositor = self._compositor
        if self._quick and self._chasing and not (compositor is not None and compositor.has_copy()):
            # No copy to look at: the video's own decoder takes a seek's
            # time for each place, and a place asked before it is there
            # starts the seek over. A hand that keeps moving would see
            # nothing until it rests. So the frame it is on its way to is
            # shown first, and the newest place asked is the next.
            self._next = seconds
            return
        self._look(seconds)

    def _look(self, seconds):
        self._position = seconds
        self._anchor = (self._position, time.perf_counter())
        self._following = False
        self._quick = self._chasing = True
        self._next = None
        self._jumped = self._settling = True
        if self._status == QMediaPlayer.EndOfMedia:
            self._set_status(QMediaPlayer.LoadedMedia)
        self._timer.start()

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
        self._following = False
        self._said = None
        self._settling = True
        self._quick = self._chasing = False
        self._next = None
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
        if self._out_at is not None:
            self.longest = max(self.longest, time.perf_counter() - self._out_at)
            self._out_at = None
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
        self._position = self._jumped_to = max(0.0, milliseconds / 1000)
        self._anchor = (self._position, time.perf_counter())
        self._following = False
        self._quick = self._chasing = False
        self._next = None
        self._jumped = self._settling = True
        if self._status == QMediaPlayer.EndOfMedia:
            self._set_status(QMediaPlayer.LoadedMedia)
        self._timer.start()
        self.positionChanged.emit(int(milliseconds))

    def _now(self):
        """Where playback is, in seconds: by the clock, else the time since
        it was last known, at the rate.

        A sound device says when a block will be heard only roughly: the
        clock goes back and forth by 8 ms from one block to the next
        (measured on PipeWire, 2026-12-30), and frames were out for that
        much less or more than their time. So time goes on at the rate and
        is drawn to the clock little by little."""
        said = None
        if self.clock is not None:
            try:
                said = self.clock()
            except Exception:
                said = None
        now = time.perf_counter()
        at = self._anchor[0] + (now - self._anchor[1]) * self._rate
        if said is not None:
            off = said - at
            if not self._following or abs(off) > CLOCK_OFF:
                at = said
            else:
                at += off * min(1.0, (now - self._anchor[1]) / CLOCK_EASE)
            self._following = True
            self._anchor = (at, now)    # should the clock go, time goes on from here
        return max(0.0, at)

    # -- the layers --------------------------------------------------------

    def nudge(self):
        """Something a frame may wait for has come (a patch read, a file's
        frame decoded): the frames waiting are asked about again."""
        self._came = True
        self._wake()

    def poke(self):
        """The same as `nudge`, from any thread (the one that read a
        patch): the compositor is told straight away, not once this
        thread gets to it."""
        compositor = self._compositor
        if compositor is not None:
            compositor.nudge()

    def changed(self):
        """What is laid over the picture may have changed: every frame's
        layers are asked again, and the frames whose have are made again."""
        self._stale = True
        self._wake()

    def check(self):
        """As the preview paints: the frame out's layers asked once more.
        Whatever has the preview painted again without saying what changed
        (a layer dragged, a setting tried) is seen here. With a scene, the
        scene is asked for again: the same one when nothing changed."""
        if self.scene is not None:
            if self._compositor is not None and not self._stale:
                self.changed()
            return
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

    def _hand_over(self, playing, now):
        """The compositor is given the scene, asked for again when it may
        have changed: it asks the scene for each frame's layers itself."""
        compositor = self._compositor
        if self._stale or self._scene is None or now - self._scene_at >= SCENE_EVERY:
            self._stale = False
            self._scene_at = now
            self._scene = self.scene() or composing.BARE
        compositor.hold_limit = HOLD_LIMIT
        compositor.set_scene(self._scene)
        if self._came:
            self._came = False
            compositor.nudge()
        if playing and now - self._prepared_at >= PREPARE_EVERY:
            self._prepared_at = now
            back = self.loop_start() if self.loop_start is not None else None
            compositor.look_back(None if back is None else video_layers.frame_of(back, self._layers_rate()))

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
                    tuple(composing.as_layer(item) for item in plan.items)))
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
        self._show(at, playing)
        # Said after the picture is out: those told (the timeline, the lists)
        # can take longer than half a frame, and the frame out would be that late.
        if playing and self._state == QMediaPlayer.PlayingState \
                and (self._said is None or abs(at - self._said) >= POSITION_EVERY):
            self._said = at
            self.positionChanged.emit(int(round(at * 1000)))

    def _show(self, at, playing):
        """The frame showing at `at` put out, should it be made."""
        compositor = self._compositor
        if compositor is None:
            if not playing:
                self._timer.stop()
            return
        if compositor.failed:
            self._failed()
            return
        if self._present(at, playing) and not playing:
            self._chasing = False
            if self._next is not None and self._quick:
                self._look(self._next)      # where the hand went meanwhile
            else:
                self._timer.stop()

    def _present(self, at, playing):
        """Put out the whole frame showing at `at`. True when the frame out
        is that one; False while it is not made yet (the one out stays)."""
        compositor = self._compositor
        rate = self._layers_rate()
        number = video_layers.frame_of(at, rate)
        now = time.perf_counter()
        if isinstance(self._decoder, composing.Still):
            self._decoder.rate = rate   # a canvas's frames are the project's
        if self.scene is not None:
            self._hand_over(playing, now)
        else:
            self._offer(number, playing, now)
        compositor.aim(at, playing, rate, quick=self._quick)
        whole, looked_at, due = compositor.take(at)
        if not playing:
            self._out_at = None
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
            # (Behind, the first frame after a jump is one after where it landed.)
            if (on_time or whole.seconds >= self._jumped_to) if (self._jumped or out is None) \
                    else whole.seconds >= out.seconds:
                if self._out_at is not None:
                    self.longest = max(self.longest, now - self._out_at)
                self._out_at = now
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
        self._frame = Frame(whole.image, whole.seconds, whole.number, whole.key, whole.rough)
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
        counts['longest_ms'] = round(self.longest * 1000, 1)
        counts['passed'] = self._compositor.passed if self._compositor is not None else 0
        counts['gave_up'] = self.gave_up + (self._compositor.gave_up if self._compositor is not None else 0)
        counts['made'] = self._compositor.made if self._compositor is not None else 0
        counts['baked'] = self._compositor.from_bakes if self._compositor is not None else 0
        return counts
