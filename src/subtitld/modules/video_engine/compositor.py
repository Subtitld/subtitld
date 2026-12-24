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

Two more sources of the picture under the layers (M3):

- A dragged playhead asks for frames faster than a video with keyframes
  seconds apart gives them. With the video's scrub copy (`set_quick`:
  small, every frame a keyframe, modules.scrub_copy) a place aimed at
  `quick` is read from the copy, unless the video's own frame is decoded
  already: a frame for each move of the hand, whole all the same. The
  player then aims at the place again, not quick, for the exact frame.
- Sound alone has no picture but its canvas: a `Still` stands in for the
  decoder, every frame the same picture, so the layers over a canvas are
  never missing either.
"""

import ctypes
import math
import threading

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from subtitld.modules import video_layers
from subtitld.modules.video_engine import library

# Frames made ahead of the one due while playing.
AHEAD = 6
# Whole frames kept: those ahead, the one out, a few behind.
KEPT = AHEAD + 6
# How long the decoder is waited for at a time, in ms.
WAIT_MS = 30
# Frames of the scrub copy kept whole: the hand has moved on from them.
ROUGH_KEPT = 4
FIRST_BY = 0.0005       # a frame this much after the place asked is the file's first, not the place's own
                        # (a place is rounded to the microsecond: its own frame may be a hair after it)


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
    """A frame with all its layers on it. `rough`: the picture under them
    is the scrub copy's, not the video's own."""
    __slots__ = ('image', 'seconds', 'number', 'key', 'rough')

    def __init__(self, image, seconds, number, key, rough=False):
        self.image, self.seconds, self.number, self.key, self.rough = image, seconds, number, key, rough


class Still:
    """One picture for every frame, where a file has none of its own
    (sound alone, on its canvas): what the compositor asks of a decoder.
    Made, and given another picture or size, on the thread that owns the
    picture."""
    duration = 0.0
    rotation = 0
    alpha = False

    def __init__(self, image, rate):
        self.rate = rate if rate and rate > 0 else video_layers.DEFAULT_FPS
        self.picture = image
        self.size = (image.width(), image.height())
        self._scaled = None
        self.set_output(self.size)

    def shown_size(self):
        return self.picture.width(), self.picture.height()

    def set_picture(self, image):
        self.picture = image
        self.set_output(self.size)

    def set_output(self, size, scaler=None):
        size = (max(2, int(size[0])), max(2, int(size[1])))
        scaled = self.picture
        if (scaled.width(), scaled.height()) != size:
            scaled = scaled.scaled(size[0], size[1], Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        if scaled.format() != QImage.Format_RGB32:
            scaled = scaled.convertToFormat(QImage.Format_RGB32)
        # Swapped whole: the compositor's thread reads it meanwhile.
        self._scaled = (scaled, library.pixels(scaled), scaled.bytesPerLine())
        self.size = size

    def showing(self, seconds, wait_ms=0):
        return math.floor(max(0.0, seconds) * self.rate + 1e-6) / self.rate

    def has(self, seconds):
        return True

    def frame_at(self, seconds, into, stride, wait_ms=0):
        _image, pixels, own = self._scaled
        if stride != own or len(into) != len(pixels):
            return None                 # another size meanwhile
        ctypes.memmove(into, pixels, len(pixels))
        return self.showing(seconds)

    def stats(self):
        return {}

    def close(self):
        pass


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
        # A dragged playhead: frames from the video's scrub copy.
        self.quick = False              # the place aimed at is wanted fast rather than exact
        self.quick_path = None          # the copy
        self.quick_decoder = None       # opened on the compositor's thread when first needed
        self.quick_failed = None        # the copy that could not be opened
        self.rough = {}                 # time -> Whole, the copy's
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

    def aim(self, at, playing, rate, quick=False):
        """Playback is at `at` seconds, playing or not; frames are counted
        at `rate` a second for their layers. `quick` (paused): a frame of
        that place as soon as can be, the scrub copy's if the video's own
        is not decoded."""
        quick = bool(quick) and not playing
        with self.cond:
            if at == self.at and playing == self.playing and rate == self.rate and quick == self.quick:
                return
            self.at, self.playing, self.rate, self.quick = at, playing, rate, quick
            self._stir()

    def set_quick(self, path):
        """The video's scrub copy is at `path` (None: there is none)."""
        with self.cond:
            self.quick_path = str(path) if path else None
            self._stir()

    def has_copy(self):
        """Whether quick looks are taken from a scrub copy."""
        with self.cond:
            return self.quick_path is not None and self.quick_path != self.quick_failed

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
            self.rough.clear()
            self.due = (None, None)
            self._stir()

    def take(self, at):
        """(a whole frame whose layers are those now offered, or None; the
        place the compositor last looked at; the time of the frame showing
        there, None while it is not decoded). Playing, the frame is the
        newest showing at or before `at`; paused, the one of the place
        looked at (the scrub copy's, where that was made)."""
        with self.cond:
            if not self.playing:
                found = None
                if self.due[1] is not None:
                    for frames in (self.frames, self.rough) if self.quick else (self.frames,):
                        found = self._current(frames.get(self.due[1]))
                        if found is not None:
                            break
                return found, self.due[0], self.due[1]
            best = None
            limit = at + 1e-6
            if self.first is not None and limit < self.first:
                limit = self.first
            for seconds, whole in self.frames.items():
                if seconds <= limit and (best is None or seconds > best.seconds) \
                        and self._current(whole) is not None:
                    best = whole
            return best, self.due[0], self.due[1]

    def _current(self, whole):
        """`whole` if its layers are those now offered, else None."""
        if whole is None:
            return None
        plan = self.plans.get(whole.number)
        return whole if plan is not None and plan.key == whole.key else None

    def close(self):
        with self.cond:
            self.closed = True
            self.cond.notify_all()
        self.thread.join()
        if self.quick_decoder is not None:
            self.quick_decoder.close()
            self.quick_decoder = None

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
                quick = self.quick and not playing
            if at is None or self.failed:
                continue
            try:
                seconds, again = self._make(at, rate, serial, WAIT_MS, due=True, quick=quick)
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

    def _copy(self, at):
        """The scrub copy's decoder for a quick look at `at`, or None: when
        there is no copy, it cannot be read, or the video's own frame of
        that place is decoded already (a step to the frame beside)."""
        with self.cond:
            path, size = self.quick_path, self.size
        if path is None or path == self.quick_failed or self.decoder.has(at):
            return None
        copy = self.quick_decoder
        if copy is not None and copy.path != path:
            copy.close()
            copy = self.quick_decoder = None
        if copy is None:
            try:
                # Its times are the player's already (FFmpeg made it from
                # the video's), and the hand goes anywhere: little is
                # decoded around a place.
                copy = self.quick_decoder = library.Decoder(path, size=size, ahead=2, behind=2, start=0.0)
            except Exception:
                self.quick_failed = path
                return None
        if copy.size != size:
            copy.set_output(size)
        return copy

    def _make(self, at, rate, serial, wait_ms, due=False, quick=False):
        """The frame showing at `at`, whole: (its time, False) once it is
        among the frames, (None, whether to ask again) when it cannot be
        made yet: not decoded (again), or its layers not all here (the
        player says when they are)."""
        decoder, frames = self.decoder, self.frames
        if quick:
            copy = self._copy(at)
            if copy is not None:
                decoder, frames = copy, self.rough
        rough = frames is self.rough
        try:
            seconds = decoder.showing(at, wait_ms)
        except RuntimeError:
            if not rough:
                raise
            # The copy cannot be read: the video's own frames, as without one.
            self.quick_failed = decoder.path
            return None, True
        if due:
            with self.cond:
                if serial == self.serial:
                    self.due = (at, seconds)
                if seconds is not None and seconds > at + FIRST_BY and not rough:
                    # The frame showing there is a later one: the file's
                    # first, where its picture starts after its time does.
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
            have = frames.get(seconds)
            if have is not None and have.key == plan.key:
                return seconds, False
            if plan.pending:
                return None, False
            width, height = self.size
        image = QImage(width, height, QImage.Format_RGB32)
        stride = image.bytesPerLine()
        pixels = library.pixels(image)
        if decoder.frame_at(at, pixels, stride) != seconds:
            return None, True       # another size or place meanwhile
        for layer in plan.layers:
            library.blend(pixels, width, height, stride, layer.pixels, layer.width, layer.height, layer.stride,
                          layer.x * width, layer.y * height, layer.w * width, layer.h * height)
        del pixels
        whole = Whole(image, seconds, number, plan.key, rough)
        with self.cond:
            if serial != self.serial or self.closed:
                return None, False
            frames[seconds] = whole
            self.made += 1
            kept = ROUGH_KEPT if rough else KEPT
            if len(frames) > kept:
                # The furthest from where playback is go first.
                here = self.at if self.at is not None else seconds
                for old in sorted(frames, key=lambda value: abs(value - here), reverse=True)[:len(frames) - kept]:
                    del frames[old]
        if self.came is not None:
            self.came()
        return seconds, False
