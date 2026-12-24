"""The video engine's compositor (VIDEO_ENGINE_PLAN.md, M2): whole frames.

A frame of the picture is made here, on a thread of its own: the video's
frame from the decoder, then every layer's picture over it, lowest first,
into one image. It is made only once all of its layers are known and here,
so what the preview gets is never a frame with a layer missing: until a
frame is whole, the one before it is what there is to show.

The player (player.py) says where playback is (`aim`) and what is laid
over each frame (`offer`: a frame number's layers, or that they are still
on their way), and takes the newest whole frame that is due (`take`).
While playing, the frames a little ahead are made too, so each is there
before its time.

A frame is known by its time in the file; its layers by its number, the
time counted in the project's frames (modules.video_layers.frame_of), as
the layers' own renders are. The pictures are QImages whose pixels are
written here straight from C (library.py), with the other threads
running: no Qt call that holds them up.
"""

import threading

from PySide6.QtGui import QImage

from subtitld.modules import video_layers
from subtitld.modules.video_engine import library

# Frames made ahead of the one due while playing.
AHEAD = 6
# Whole frames kept: those ahead, the one out, a few behind.
KEPT = AHEAD + 6
# How long the decoder is waited for at a time, in ms.
WAIT_MS = 30


class Layer:
    """A layer's picture as the compositor lays it: where, in 0..1 of the
    picture, and its pixels (premultiplied). Made on the thread that owns
    the picture; the picture is kept with it."""
    __slots__ = ('x', 'y', 'w', 'h', 'image', 'pixels', 'width', 'height', 'stride')

    def __init__(self, x, y, w, h, image):
        if image.format() != QImage.Format_ARGB32_Premultiplied:
            image = image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        self.x, self.y, self.w, self.h = x, y, w, h
        self.image = image
        self.pixels = library.pixels(image)
        self.width, self.height, self.stride = image.width(), image.height(), image.bytesPerLine()


class Layers:
    """What is laid over one frame: `key`, the same for the same pictures
    in the same places; `pending` while one is still on its way."""
    __slots__ = ('key', 'pending', 'layers')

    def __init__(self, key=(), pending=False, layers=()):
        self.key, self.pending, self.layers = key, pending, layers


class Whole:
    """A frame with all its layers on it."""
    __slots__ = ('image', 'seconds', 'number', 'key')

    def __init__(self, image, seconds, number, key):
        self.image, self.seconds, self.number, self.key = image, seconds, number, key


class Compositor:
    def __init__(self, decoder, came=None):
        self.decoder = decoder
        # Called from the compositor's thread when a whole frame is made.
        self.came = came
        self.cond = threading.Condition()
        self.closed = False
        self.stirred = False
        self.serial = 0
        self.at = None                  # where playback is, in seconds
        self.playing = False
        self.rate = video_layers.DEFAULT_FPS
        self.size = decoder.size
        self.plans = {}                 # frame number -> Layers
        self.frames = {}                # time -> Whole
        self.missing = set()            # frame numbers whose layers were not offered
        # (the place last looked at, the time of the frame showing there or
        # None while it is not decoded)
        self.due = (None, None)
        # The time of the file's first frame, once known to be after 0 (a
        # file whose sound starts first): it shows from 0 on.
        self.first = None
        self.failed = False
        self.made = 0
        self.thread = threading.Thread(target=self._run, name='video-engine-compositor', daemon=True)
        self.thread.start()

    # -- from the player's thread ------------------------------------------

    def aim(self, at, playing, rate):
        """Playback is at `at` seconds, playing or not; frames are counted
        at `rate` a second for their layers."""
        with self.cond:
            if at == self.at and playing == self.playing and rate == self.rate:
                return
            self.at, self.playing, self.rate = at, playing, rate
            self._stir()

    def offer(self, number, layers):
        """Frame `number`'s layers (a Layers), as they stand."""
        with self.cond:
            self.plans[number] = layers
            self.missing.discard(number)
            self._stir()

    def forget(self, keep):
        """Layers offered for frames outside `keep` (a range of numbers) are let go."""
        with self.cond:
            for number in [number for number in self.plans if number not in keep]:
                del self.plans[number]

    def wants(self):
        """Frame numbers a frame waits for the layers of."""
        with self.cond:
            return sorted(self.missing)

    def resize(self, size):
        """The decoder's frames come `size` from now on: the ones made are
        of the size before."""
        with self.cond:
            self.size = size
            self.serial += 1
            self.frames.clear()
            self.due = (None, None)
            self._stir()

    def take(self, at):
        """(the newest whole frame showing at or before `at` whose layers
        are those now offered, or None; the place the compositor last
        looked at; the time of the frame showing there, None while it is
        not decoded)."""
        with self.cond:
            best = None
            limit = at + 1e-6
            if self.first is not None and limit < self.first:
                limit = self.first
            for seconds, whole in self.frames.items():
                if seconds <= limit and (best is None or seconds > best.seconds):
                    plan = self.plans.get(whole.number)
                    if plan is not None and plan.key == whole.key:
                        best = whole
            return best, self.due[0], self.due[1]

    def close(self):
        with self.cond:
            self.closed = True
            self.cond.notify_all()
        self.thread.join()

    def _stir(self):
        self.stirred = True
        self.cond.notify_all()

    # -- on its own thread -------------------------------------------------

    def _run(self):
        while True:
            with self.cond:
                while not self.closed and not self.stirred:
                    self.cond.wait(0.5)
                if self.closed:
                    return
                self.stirred = False
                at, playing, rate, serial = self.at, self.playing, self.rate, self.serial
            if at is None or self.failed:
                continue
            try:
                seconds, again = self._make(at, rate, serial, WAIT_MS, due=True)
                if seconds is not None and playing:
                    step = 1.0 / self.decoder.rate if self.decoder.rate > 0 else 1.0 / rate
                    for _number in range(AHEAD):
                        with self.cond:
                            if self.closed or self.serial != serial:
                                break
                        after, again = self._make(seconds + step * 1.5, rate, serial, WAIT_MS)
                        if after is None:
                            break
                        seconds = max(after, seconds + step * 0.5)
                if again:
                    # The decoder has not the frame yet: asked again, without
                    # waiting to be told.
                    with self.cond:
                        self.stirred = True
            except RuntimeError:
                self.failed = True
                if self.came is not None:
                    self.came()

    def _make(self, at, rate, serial, wait_ms, due=False):
        """The frame showing at `at`, whole: (its time, False) once it is
        among the frames, (None, whether to ask again) when it cannot be
        made yet: not decoded (again), or its layers not all here (the
        player says when they are)."""
        seconds = self.decoder.showing(at, wait_ms)
        if due:
            with self.cond:
                if serial == self.serial:
                    self.due = (at, seconds)
                if seconds is not None and seconds > at:
                    self.first = seconds
        if seconds is None:
            return None, True
        number = video_layers.frame_of(seconds, rate)
        with self.cond:
            if serial != self.serial:
                return None, False
            plan = self.plans.get(number)
            if plan is None:
                self.missing.add(number)
                return None, False
            have = self.frames.get(seconds)
            if have is not None and have.key == plan.key:
                return seconds, False
            if plan.pending:
                return None, False
            width, height = self.size
        image = QImage(width, height, QImage.Format_RGB32)
        stride = image.bytesPerLine()
        pixels = library.pixels(image)
        if self.decoder.frame_at(at, pixels, stride) != seconds:
            return None, True       # another size or place meanwhile
        for layer in plan.layers:
            library.blend(pixels, width, height, stride, layer.pixels, layer.width, layer.height, layer.stride,
                          layer.x * width, layer.y * height, layer.w * width, layer.h * height)
        del pixels
        whole = Whole(image, seconds, number, plan.key)
        with self.cond:
            if serial != self.serial or self.closed:
                return None, False
            self.frames[seconds] = whole
            self.made += 1
            if len(self.frames) > KEPT:
                # The furthest from where playback is go first.
                here = self.at if self.at is not None else seconds
                for old in sorted(self.frames, key=lambda value: abs(value - here), reverse=True)[:len(self.frames) - KEPT]:
                    del self.frames[old]
        if self.came is not None:
            self.came()
        return seconds, False
