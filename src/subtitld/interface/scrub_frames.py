"""The preview while the playhead is dragged (PERFORMANCE.md).

QMediaPlayer decodes from the keyframe before each frame it is asked for:
at 1080p with keyframes seconds apart, a tenth of a second or more. Asked
for a new place every few milliseconds, as a dragged playhead asks, it
starts again each time and shows a frame now and then: the picture
stutters, two frames a second.

So seeks that follow one another quickly while the video is paused are a
scrub, and the scrubber takes them:

- With the video's scrub copy (modules.scrub_copy: small, every frame a
  keyframe), each place is read from the copy on a thread of its own, the
  newest asked for first, in a few milliseconds, and drawn over the
  picture. The player is left alone until the hand rests (REST_MS), when
  it goes to that place, exactly, and its frame takes the copy's place.
- Without it (being made, switched off, or no OpenCV), one player seek at
  a time: the next place is asked for once a frame of the last one comes.
  Without OpenCV no copy is made either: nothing here would read it.

The sound goes where the playhead rests, once.

On the video engine (modules.video_engine) the frames of a scrub are the
engine's own: it reads the copy itself, with no OpenCV (so Haiku, which
has none, scrubs fast too), lays the video layers over each frame as over
any other, and asked for one place after another shows the newest. Here
only the hand is followed: which seeks are a scrub, where it rests (the
engine then gives that place's frame exactly), and the sound there.
"""

import math
import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QImage

from subtitld.modules import scrub_copy

try:
    import cv2
except ImportError:                     # not on every platform
    cv2 = None

SCRUB_GAP = 0.25        # seconds between two seeks that make them a scrub
REST_MS = 140           # the hand still this long: the player goes there
IN_FLIGHT = 0.3         # a player seek with no frame after this is let go


class Decoder(threading.Thread):
    """Reads frames of an all-intra video, the newest asked for first."""

    def __init__(self, path, emit):
        super().__init__(name='scrub-frames', daemon=True)
        self.path = path
        self.emit = emit
        self.condition = threading.Condition()
        self.wanted = None
        self.stopped = False
        self.failed = False
        self.rate = None
        self.size = None            # (width, height) the preview draws at, in device pixels

    def request(self, seconds):
        with self.condition:
            self.wanted = seconds
            self.condition.notify()

    def stop(self):
        with self.condition:
            self.stopped = True
            self.condition.notify()

    def run(self):
        capture = cv2.VideoCapture(self.path)
        if not capture.isOpened():
            self.failed = True
            return
        rate = capture.get(cv2.CAP_PROP_FPS) or 25.0
        count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        self.rate = rate
        last = None
        try:
            while True:
                with self.condition:
                    while self.wanted is None and not self.stopped:
                        self.condition.wait()
                    if self.stopped:
                        return
                    seconds, self.wanted = self.wanted, None
                index = max(0, int(math.floor(seconds * rate + 1e-6)))
                if count:
                    index = min(index, count - 1)
                if index == last:
                    continue
                if last is None or index != last + 1:
                    capture.set(cv2.CAP_PROP_POS_FRAMES, index)
                ok, frame = capture.read()
                if not ok or frame is None:
                    last = None
                    continue
                last = index
                # At the size it is drawn, four bytes a pixel: the preview
                # draws it as it is, no scaling or converting there.
                size = self.size
                if size and (size[0], size[1]) != (frame.shape[1], frame.shape[0]):
                    frame = cv2.resize(frame, size, interpolation=cv2.INTER_LINEAR)
                bgra = cv2.cvtColor(frame, cv2.COLOR_BGR2BGRA)
                height, width = bgra.shape[:2]
                image = QImage(bgra.data, width, height, 4 * width, QImage.Format_RGB32).copy()
                self.emit(image, index / rate, seconds)
        finally:
            capture.release()


class Scrubber(QObject):
    """Takes the seeks of a scrub off the player of `preview`."""

    _decoded = Signal(object, float, float)
    _copy_made = Signal(str, object)

    def __init__(self, preview):
        super().__init__(preview)
        self.preview = preview
        # The preview's player is the video engine: the frames are its own.
        self.engine = bool(getattr(preview, '_engine', False))
        self.media = None           # the file the player plays
        self.source = None          # the all-intra file frames are read from
        self.decoder = None
        self.image = None           # the copy's frame drawn over the picture
        self.time = None            # its time
        self.target = None          # where the playhead is in a scrub
        self.last_seek = 0.0
        self.in_flight = None       # when the player was sent somewhere, no frame since
        self.player_at = None       # where it was sent last
        self.sent_at = 0.0
        self.exact = False          # the player went where the hand rests: its frame replaces the copy's
        self.size = None            # where the preview draws the picture, in device pixels
        self.rest_timer = QTimer(self)
        self.rest_timer.setSingleShot(True)
        self.rest_timer.timeout.connect(self.settle)
        self._decoded.connect(self._on_decoded)
        self._copy_made.connect(self._on_copy_made)

    # -- the media ---------------------------------------------------------

    def set_media(self, path, kind=None):
        """The player plays `path` now: its copy is read, or made."""
        self._stop_decoder()
        self.media = str(path) if path else None
        self.image = self.time = self.target = None
        self.in_flight = self.player_at = None
        self.exact = False
        self.rest_timer.stop()
        if not self.media or kind == 'audio':
            self.source = None
            self._tell_engine()
            return
        if not self._reads_copy():
            self.source = None              # and none is made
            return
        # A proxy (modules.proxy) has its copy too: its colours may be read
        # otherwise than OpenCV reads them.
        self.source = scrub_copy.ready(self.media)
        self._tell_engine()
        if self.source is None:
            scrub_copy.ensure(self.media, done=self._made, kind=kind)
        else:
            self._decoder()             # open now: the first drag is not kept waiting

    def _reads_copy(self):
        """Whether anything here reads a scrub copy: the video engine does,
        itself (with no OpenCV), and OpenCV does (Decoder). Where nothing
        does, none is made (set_media): it would take the processor and the
        disk for nothing."""
        return self.engine or cv2 is not None

    def _made(self, source, made):
        # On the maker's thread.
        try:
            self._copy_made.emit(source, made)
        except RuntimeError:            # this preview is gone
            pass

    def _on_copy_made(self, source, made):
        if made and source == self.media:
            self.source = made
            self._tell_engine()
            self._decoder()

    def _tell_engine(self):
        """The engine reads the copy itself: it is told where it is."""
        if self.engine:
            self.preview._media_player.set_quick(self.source)

    def _stop_decoder(self):
        if self.decoder is not None:
            self.decoder.stop()
            self.decoder = None

    def _decoder(self):
        """The thread reading the copy, started when first needed; None
        when there is nothing to read from, or the engine reads it."""
        if self.engine or cv2 is None or not self.source:
            return None
        if self.decoder is not None and (self.decoder.failed or self.decoder.path != self.source):
            if self.decoder.failed:
                self.source = None
            self._stop_decoder()
            if self.source is None:
                return None
        if self.decoder is None:
            self.decoder = Decoder(self.source, self._emit_decoded)
            self.decoder.size = self.size
            self.decoder.start()
        return self.decoder

    def _emit_decoded(self, image, at, asked):
        try:
            self._decoded.emit(image, at, asked)
        except RuntimeError:            # this preview is gone
            pass

    # -- seeking -----------------------------------------------------------

    def draw_size(self, width, height):
        """The preview draws the picture `width` × `height` device pixels:
        the copy's frames are made that size. The size, rounded."""
        size = (max(1, int(round(width))), max(1, int(round(height))))
        self.size = size
        if self.decoder is not None:
            self.decoder.size = size
        return size

    def active(self):
        """Whether a scrub is going on: the hand has not rested yet."""
        return self.rest_timer.isActive()

    def seek(self, seconds):
        """Take a seek of the preview's, at `seconds`, while paused. True
        when it is part of a scrub and taken here; False when the player
        should go there now."""
        now = time.perf_counter()
        scrubbing = now - self.last_seek < SCRUB_GAP
        self.last_seek = now
        if not scrubbing:
            self.target = None
            self.player_at = seconds
            self.in_flight = self.sent_at = now
            self.exact = True
            self.rest_timer.stop()
            return False
        self.target = seconds
        self.rest_timer.start(REST_MS)
        if self.engine:
            # Its frame of there, as soon as can be; the exact one when
            # the hand rests (`settle` sends it there).
            self.player_at = None
            self.preview._media_player.scrub(seconds)
            return True
        decoder = self._decoder()
        if decoder is not None:
            decoder.request(seconds)
        elif self.in_flight is None or now - self.in_flight > IN_FLIGHT:
            self._send(seconds)
        return True

    def _send(self, seconds):
        # The frame that came is in memory before the player is sent on.
        self.preview._hold_frame()
        self.in_flight = self.sent_at = time.perf_counter()
        self.player_at = seconds
        self.preview.set_picture_position(seconds)

    def settle(self):
        """The hand rests (or the video is to play): the player and the
        sound go where the playhead is."""
        self.rest_timer.stop()
        target, self.target = self.target, None
        if target is None:
            return
        if self.player_at != target:
            self._send(target)
            self.exact = True
        elif self.image is not None:
            self.exact = True
        self.preview._audio_device.seek(target)
        self.preview.update_subtitle_layer()

    def frame_shown(self, frame):
        """A frame of the player's came."""
        self.in_flight = None
        if self.engine:
            return                      # nothing of this scrubber's is drawn over it
        if self.target is not None and self.decoder is None and self.player_at != self.target:
            self._send(self.target)          # the next place of the scrub
        elif self.exact and not self.active() and self._there(frame):
            self.exact = False
            if self.image is not None:
                self.image = self.time = None
                self.preview._graphics_video_item.update()

    def _there(self, frame):
        """Whether `frame` is of where the player was sent last (an earlier
        seek's may come first), or it has been long enough not to wait."""
        if self.player_at is None or time.perf_counter() - self.sent_at > 1.0:
            return True
        try:
            at = frame.startTime() / 1_000_000
        except (AttributeError, RuntimeError):
            return True
        return at < 0 or abs(at - self.player_at) < 0.1

    def _on_decoded(self, image, at, asked):
        if self.target is None and not self.exact:
            return                           # late: the player shows the place already
        self.image, self.time = image, at
        self.preview._graphics_video_item.update()

    def drop(self):
        """Nothing of a scrub left: the copy's frame goes, the player stays."""
        self.rest_timer.stop()
        self.target = None
        self.exact = False
        if self.image is not None:
            self.image = self.time = None
            self.preview._graphics_video_item.update()

    def close(self):
        self._stop_decoder()
