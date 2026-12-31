"""The video engine's compositor (VIDEO_ENGINE_PLAN.md, M2): whole frames.

A frame of the picture is made here, on a thread of its own: the video's
frame from the decoder, then every layer's picture over it, lowest first,
into one image. It is made only once all of its layers are known and here,
so what the preview gets is never a frame with a layer missing: until a
frame is whole, the one before it is what there is to show.

The player (player.py) says where playback is (`aim`) and takes the newest
whole frame that is due (`take`). While playing, the frames a little ahead
are made too, so each is there before its time.

What is laid over a frame is asked here, not on the player's thread, of
the scene the player hands over (`set_scene`): an object that stands for
the video layers as they were when it was made, whose `plan(number,
playing, size)` gives a frame's layers, or says that one is still on its
way. The player's thread works nothing out for a frame: it hands over
another scene when something changed, and shows what is made. The layers
of the frames ahead are asked for on a second thread (the planner's,
`_plan_ahead`), while this one makes frames: the two halves of a frame's
work, what is laid on it and the laying, run side by side, each frame's
layers there before the frame is made. A frame waiting for a layer is
asked about again when told one came (`nudge`) and every so often; one
that never comes is given up on after `hold_limit` seconds, and the frame
made without it. (Without a scene the player says each frame's layers
itself, `offer`: how it was before, kept for those who ask that way.)

A layer is a picture laid on the frame (`Layer`: stretched, faded, through
a selection) or something worked out on the frame where it stands in the
pile (`Effect`: a blur, squares), by the library, with the other threads
running. Nothing of an effect is kept anywhere: what it is laid with is in
the scene, so a change to it shows on the very next frame made.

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

And one that has the layers in it: playing, a stretch baked in the
background (modules.video_layer_bakes; the scene's `baked(number)` says
which has a frame) gives its frames whole, nothing asked and nothing laid.
The video is decoded along with it, for the frames' times and to be there
where the bake ends.
"""

import ctypes
import logging
import math
import threading
import time
from collections import OrderedDict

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
# A scene's layers still on their way are asked about again this often, in
# seconds, when nothing has said one came.
ASK_AGAIN = 0.05
# While playing, the layers about to start are made ready this often.
PREPARE_EVERY = 0.25
# A frame waits this long for a layer, in seconds (the player's HOLD_LIMIT
# says another: `hold_limit`).
HOLD_LIMIT = 3.0
# A scene's layers for a frame are asked for again once they are this old,
# in seconds, though nothing says they changed, and the frame shown looked
# at again as often: whatever was not told is put right within it.
LOOK_AGAIN = 1.0
# Playing with more to do than there is time for (see Compositor._play):
# the frame due not whole for this long, in seconds, one ahead is made
# instead; and one later than this is passed over for one ahead again.
BEHIND_AFTER = 0.12
LATE_LIMIT = 0.25
# Playing, a layer is given up on after this many times `hold_limit`: a slow
# machine takes long over a frame, and must not have it shown without one.
PLAYING_HOLDS = 4
# Playing, a layer whose very picture is late but which has an earlier one
# (a Video's frame, its file slow to decode) is waited for this long, in
# seconds; then the frame goes out with that one. Else the whole picture
# stood still for seconds, the sound going on.
NEAR_HOLD = 0.15
# Bakes kept open (the one playing and the next), and how long before its
# time the next one is opened, in seconds.
BAKES_OPEN = 3
BAKE_AHEAD = 1.0

log = logging.getLogger(__name__)
FIRST_BY = 0.0005       # a frame this much after the place asked is the file's first, not the place's own
                        # (a place is rounded to the microsecond: its own frame may be a hair after it)


class Mask:
    """A selection the size of the frame, a byte a pixel (an Alpha8 or a
    Grayscale8 QImage): what a layer shows through, or an effect works in.
    Read, never written; the picture is kept with it."""
    __slots__ = ('image', 'pixels', 'width', 'height', 'stride')

    def __init__(self, image):
        if image.format() not in (QImage.Format_Alpha8, QImage.Format_Grayscale8):
            image = image.convertToFormat(QImage.Format_Alpha8)
        self.image = image
        self.pixels = library.pixels(image)
        self.width, self.height, self.stride = image.width(), image.height(), image.bytesPerLine()


class Layer:
    """A layer's picture as the compositor lays it: where, in 0..1 of the
    picture, and its pixels (premultiplied); `amount` of it, 0 to 1 (a
    layer that fades), and through `mask` (a Mask the frame's size) where
    it has one. Made on the thread that owns the picture; the picture is
    kept with it."""
    __slots__ = ('x', 'y', 'w', 'h', 'image', 'pixels', 'width', 'height', 'stride', 'amount', 'mask')

    def __init__(self, x, y, w, h, image, amount=1.0, mask=None):
        if image.format() != QImage.Format_ARGB32_Premultiplied:
            image = image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        self.x, self.y, self.w, self.h = x, y, w, h
        self.image = image
        self.pixels = library.pixels(image)
        self.width, self.height, self.stride = image.width(), image.height(), image.bytesPerLine()
        self.amount, self.mask = amount, mask

    def lay(self, pixels, width, height, stride):
        """Onto a frame's `pixels`; False when it was laid out for a frame
        of another size (its mask is that frame's)."""
        mask = self.mask
        if mask is not None and (mask.width != width or mask.height != height):
            return False
        library.blend(pixels, width, height, stride, self.pixels, self.width, self.height, self.stride,
                      self.x * width, self.y * height, self.w * width, self.h * height, self.amount,
                      mask.pixels if mask is not None else None, mask.stride if mask is not None else 0)
        return True


class Effect:
    """Something worked out on the frame itself, where it stands among the
    layers: the frame as it is by then (the video and what is laid under)
    blurred or made into squares (`kind`: library.BLUR or PIXELATE, of
    `strength` pixels) inside `rect` (x, y, w, h in pixels of a frame
    `size`), `amount` of it, through `mask` (a Mask that size) where it
    has one."""
    __slots__ = ('kind', 'strength', 'rect', 'size', 'amount', 'mask')

    def __init__(self, kind, strength, rect, size, amount=1.0, mask=None):
        self.kind, self.strength, self.rect, self.size = kind, strength, rect, size
        self.amount, self.mask = amount, mask

    def lay(self, pixels, width, height, stride):
        """On a frame's `pixels`; False when it was worked out for a frame
        of another size, or could not be done."""
        if (width, height) != tuple(self.size):
            return False
        mask = self.mask
        return library.blur(pixels, width, height, stride, self.rect, self.kind, self.strength, self.amount,
                            mask.pixels if mask is not None else None, mask.stride if mask is not None else 0)


def as_layer(item):
    """What a plan has for a layer, as the compositor lays it: a Layer or
    an Effect as it is, a Layer of (x, y, w, h, QImage)."""
    return item if isinstance(item, (Layer, Effect)) else Layer(*item)


class Layers:
    """What is laid over one frame: `key`, the same for the same pictures
    in the same places; `pending` while one is still on its way. Asked of
    a scene, also what it was asked of and when (see Compositor._planned)."""
    __slots__ = ('key', 'pending', 'layers', 'scene', 'size', 'waits', 'since', 'forced', 'near', 'nudged', 'at',
                 'bake')

    def __init__(self, key=(), pending=False, layers=()):
        self.key, self.pending, self.layers = key, pending, layers
        self.scene = self.size = self.since = None
        self.waits = self.forced = False
        self.near = False               # given up on for an earlier picture of its own (NEAR_HOLD)
        self.nudged, self.at = 0, 0.0
        self.bake = None                # a bake with the frame and its layers in it (Compositor._baked)


class Bare:
    """A scene with nothing laid over the picture."""
    items, pending, key = (), False, ()

    def plan(self, number, playing=False, size=None):
        return self

    def prepare(self, number):
        pass


BARE = Bare()


class _Unread:
    """A frame's layers that could not be asked for: on their way, as far as is known."""
    items, pending, key = (), True, ('unread',)


class _Baked:
    """A frame whose layers are on it already, in `bake`."""
    items, pending = (), False

    def __init__(self, bake, number):
        self.key = ('baked', bake.path, number)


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
        lock = threading.RLock()
        self.cond = threading.Condition(lock)
        # The planner's thread waits on this for where to ask ahead from
        # (`ahead`), and whoever needs a frame's layers that the other
        # thread is asking for just now waits on `planned` for them.
        self.asking = threading.Condition(lock)
        self.planned = threading.Condition(lock)
        self.ahead = None               # (scene, where playback is, rate, playing): to ask ahead from
        self.planning = set()           # frame numbers whose layers are being asked for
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
        # What is laid over the picture, asked on this thread (`set_scene`);
        # None: the player offers each frame's layers itself.
        self.scene = None
        self.nudged = 0                 # how many times something waited for was said to have come
        self.waiting = False            # a frame waits for a layer of the scene's
        self.hold_limit = HOLD_LIMIT
        self.gave_up = 0                # frames made without a layer that never came
        self.back = None                # the frame a repeated stretch starts again on
        self.prepared_at = 0.0
        # (the place last looked at, the time of the frame showing there or
        # None while it is not decoded)
        self.due = (None, None)
        # The time of the file's first frame, once known to be after 0 (a
        # file whose sound starts first): it shows from 0 on.
        self.first = None
        self.failed = False
        self.made = 0
        # Falling behind (on this object's own thread):
        # the place of the frame being made in place of the one due (None:
        # keeping up), the first one made since, when it was picked, and
        # how long the last one took; since when the frame due is not
        # whole; and whether a layer was given up on, playing, and has not
        # come since.
        self.chase = None
        self.chase_first = None
        self.chase_since = self.chase_lead = 0.0
        self.chase_cost = 0.2
        self.chase_at = 0.0             # where playback was when this was last looked at
        self.behind_since = None
        self.starved = False
        self.near_late = False          # playing, a frame went out with an earlier picture of a layer (NEAR_HOLD)
        self.passed = 0                 # times frames were passed over
        # Bakes being played (modules.video_layer_bakes), on this object's
        # own thread: path -> its decoder, the one last used last.
        self.bakes = OrderedDict()
        self.from_bakes = 0             # frames made from one
        self.thread = threading.Thread(target=self._run, name='video-engine-compositor', daemon=True)
        self.thread.start()
        self.planner = threading.Thread(target=self._plan_ahead, name='video-engine-planner', daemon=True)
        self.planner.start()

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
            path = str(path) if path else None
            if path != self.quick_path:
                # The frames kept from the copy before are not this one's
                # (or there is none now): not shown for a place again.
                self.rough.clear()
            self.quick_path = path
            self._stir()

    def has_copy(self):
        """Whether quick looks are taken from a scrub copy."""
        with self.cond:
            return self.quick_path is not None and self.quick_path != self.quick_failed

    def set_scene(self, scene):
        """What is laid over the picture is `scene` from now on: asked on
        this thread for each frame it makes (`scene.plan(number, playing,
        size)`: an object with `items`, `pending` and `key`, or None for
        nothing; `scene.prepare(number)` now and then while playing). The
        same one again is nothing; another has every frame's layers asked
        again, and the frames whose are other than they were made again."""
        with self.cond:
            if scene is self.scene:
                return
            self.scene = scene
            self._stir()

    def nudge(self):
        """Something a frame's layers may wait for has come (a patch read,
        a file's frame decoded): those waiting are asked about again. From
        any thread."""
        with self.cond:
            self.nudged += 1
            # Nothing is made again for it while no frame waits: playing,
            # something comes for every frame. (One that is found to wait
            # only after this is seen to by `_run`, which counts these.)
            if self.scene is not None and self.waiting:
                self._stir()

    def look_back(self, number):
        """Playback is about to go back to frame `number` (a stretch being
        repeated; None: it is not): its layers are read ahead."""
        self.back = number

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
        """`whole` if its layers are those now offered, or those the scene
        has for it now, else None."""
        if whole is None:
            return None
        plan = self.plans.get(whole.number)
        if plan is None or plan.key != whole.key:
            return None
        if self.scene is not None and (plan.scene is not self.scene or plan.size != self.size):
            return None                 # not asked of this scene yet: it may be otherwise now
        return whole

    def close(self):
        with self.cond:
            self.closed = True
            self.cond.notify_all()
            self.asking.notify_all()
            self.planned.notify_all()
        self.thread.join()
        self.planner.join()
        if self.quick_decoder is not None:
            self.quick_decoder.close()
            self.quick_decoder = None
        for decoder in self.bakes.values():
            decoder.close()
        self.bakes.clear()

    def _stir(self):
        self.stirred = True
        self.cond.notify_all()

    # -- on its own thread -------------------------------------------------

    def _run(self):
        nudged = 0
        while True:
            with self.cond:
                while not self.closed and not self.stirred:
                    # A frame found to wait, when something has come since
                    # it was last looked at (while it was being asked
                    # about, perhaps): asked about again now.
                    if self.waiting and self.nudged != nudged:
                        break
                    # A frame waiting for a layer of the scene's is asked
                    # about again without being told to; and the frame
                    # shown is looked at again now and then.
                    if not self.cond.wait(ASK_AGAIN if self.waiting else LOOK_AGAIN) and self.scene is not None:
                        break
                if self.closed:
                    return
                self.stirred = False
                self.waiting = False
                nudged = self.nudged
                at, playing, rate, serial = self.at, self.playing, self.rate, self.serial
                quick = self.quick and not playing
                scene = self.scene
            if at is None or self.failed:
                continue
            try:
                if scene is not None:
                    # The layers of the frames about to be made: asked for
                    # on the planner's thread, from now, while this one
                    # makes the frame due.
                    with self.cond:
                        start = self._from(at, playing)
                        # Playing, the frames before this one are of no use
                        # any more: a layer's file behind passes over them.
                        scene.due = video_layers.frame_of(start, rate) if playing else None
                        self.ahead = (scene, start, rate, playing)
                        self.asking.notify()
                if playing:
                    if scene is not None:
                        self._next_bake(at, rate, self.size)
                    again = self._play(at, rate, serial)
                else:
                    self.chase = self.behind_since = None
                    _seconds, again = self._make(at, rate, serial, WAIT_MS, due=True, quick=quick)
                if again:
                    # The decoder has not the frame yet: asked again, without
                    # waiting to be told.
                    with self.cond:
                        self.stirred = True
            except RuntimeError:
                self.failed = True
                if self.came is not None:
                    self.came()

    def _from(self, at, playing):
        """The place frames are made from: playback's, or, behind it, the
        one being made in its place."""
        if not playing or self.chase is None:
            return at
        step = 1.0 / self.decoder.rate if self.decoder.rate > 0 else 1.0 / self.rate
        # One picked and not made yet is kept to for longer: another picked
        # in its place throws away what was done for it. (Playback gone
        # back leaves it further ahead than it was ever picked.)
        # And with the frames going on, a little late is better than what a
        # jump costs (up to a keyframe's distance decoded for nothing).
        # Playback gone elsewhere, neither is of use.
        late = max(LATE_LIMIT, 1.2 * self.chase_cost) if self.chase_first is not None \
            else PLAYING_HOLDS * self.hold_limit
        gone, self.chase_at = at - self.chase_at, at
        if gone > 1.0 or self.chase < at - late or self.chase > at + max(self.chase_lead, AHEAD * step) + 0.25:
            self._pick(at, step)
        return self.chase

    def _pick(self, at, step):
        """Pick the frame to make in place of the one due: as far ahead as
        the last one took, so it is there at its time."""
        now = time.perf_counter()
        lead = min(1.0, max(2 * step, 1.2 * self.chase_cost))
        self.chase, self.chase_first, self.chase_since, self.chase_lead = at + lead, None, now, lead
        self.chase_at = at
        self.passed += 1

    def _play(self, at, rate, serial):
        """Playing: the frame due and those ahead made whole. True when the
        decoder has to be asked again.

        With more to do than there is time for (a video or a layer's file
        that decodes slower than it plays, another program at work), the
        frame due is never there: by the time its layers are, another is,
        and the picture would stand still for as long as that lasts. So
        once it has not been whole for BEHIND_AFTER, one ahead is picked
        and kept to until it is whole, however late, then
        those after it, until they come later than a jump ahead would take
        (or LATE_LIMIT) and one ahead is picked again. The picture
        goes on with fewer frames, each of them whole."""
        step = 1.0 / self.decoder.rate if self.decoder.rate > 0 else 1.0 / rate
        if self.chase is None:
            seconds, again = self._make(at, rate, serial, WAIT_MS, due=True)
            if seconds is not None:
                self.behind_since = None
                for _number in range(AHEAD):
                    with self.cond:
                        if self.closed or self.serial != serial:
                            break
                    after, again = self._make(seconds + step * 1.5, rate, serial, WAIT_MS)
                    if after is None:
                        break
                    seconds = max(after, seconds + step * 0.5)
                return again
            now = time.perf_counter()
            if self.behind_since is None:
                self.behind_since = now
            if now - self.behind_since < BEHIND_AFTER:
                return again
            self._pick(at, step)
            return True
        with self.cond:
            if serial == self.serial:
                self.due = (at, None)
        again = False
        for _number in range(AHEAD):
            with self.cond:
                if self.closed or self.serial != serial:
                    return False
            if self.chase_first is not None and self.chase > at + (AHEAD + 1) * step:
                break
            seconds, again = self._make(self.chase, rate, serial, WAIT_MS)
            if seconds is None:
                break
            if self.chase_first is None:
                self.chase_first = seconds
                took = time.perf_counter() - self.chase_since
                self.chase_cost = min(1.0, 0.3 * self.chase_cost + 0.7 * took)
            self.chase = max(seconds, self.chase - step * 0.5) + step * 1.5
        if self.chase_first is not None and self.chase_first <= at and self.chase > at + 3 * step \
                and self.decoder.has(at):
            # Caught up: the frame due is made already, and more.
            self.chase = self.behind_since = None
        return again

    def _plan_ahead(self):
        """The planner's thread: the layers of the frames about to be made
        are asked for here, from where the compositor's thread last said
        playback is, and while playing the layers about to start are made
        ready. A scene works a frame's layers out one thread at a time,
        so this one being ahead is what lets the other only lay them."""
        while True:
            with self.cond:
                while not self.closed and self.ahead is None:
                    self.asking.wait()
                if self.closed:
                    return
                scene, at, rate, playing = self.ahead
                self.ahead = None
            try:
                self._ask_ahead(scene, at, rate, playing)
                if playing:
                    self._prepare(scene, at, rate)
            except Exception:               # (a scene's own failures are caught where it is asked)
                log.exception('video engine: asking for the layers ahead')

    def _prepare(self, scene, at, rate):
        """Now and then while playing: the layers about to start, and those
        where a repeated stretch starts again, are made ready."""
        now = time.perf_counter()
        if now - self.prepared_at < PREPARE_EVERY:
            return
        self.prepared_at = now
        try:
            number = video_layers.frame_of(at, rate)
            scene.prepare(number)
            here = self._baked(scene, number)
            if here is not None and here.end - number <= rate * BAKE_AHEAD and self._baked(scene, here.end) is None:
                # Out of a bake into layers laid as they play: theirs are made ready too.
                with self.cond:
                    size = self.size
                for wanted in range(here.end, here.end + 3):
                    scene.plan(wanted, False, size)
            back = self.back
            if back is not None:
                with self.cond:
                    size = self.size
                for wanted in range(back, back + 3):
                    scene.plan(wanted, False, size)
        except Exception:               # what it reads went away under it: the next time
            log.exception('video engine: making layers ready')

    def _ask_ahead(self, scene, at, rate, playing):
        """The layers of the frames about to be made are asked for now,
        whether or not the frame due could be made: what they need (a
        patch read, a file's frame decoded) is on its way before their
        time, not from it. On the planner's thread; left for the next
        place as soon as the compositor's thread says one."""
        number = video_layers.frame_of(at, rate)
        with self.cond:
            size, serial = self.size, self.serial
        last = number + (AHEAD + 2 if playing else 1)
        for wanted in range(max(0, number if playing and self.chase is not None else number - 1), last + 1):
            with self.cond:
                if self.closed or self.serial != serial or self.scene is not scene or self.ahead is not None:
                    return
            # The frame playback comes to last says how far ahead to read.
            # (One the compositor's thread is asking for itself is left to it.)
            found = self._planned(scene, wanted, playing and wanted == last, size, wait=False)
            if found is not None and found.waits:
                with self.cond:
                    if not self.waiting:
                        # The compositor's thread asks again soon, not when it next looks.
                        self.waiting = True
                        self.cond.notify_all()

    def _planned(self, scene, number, ahead, size, wait=True):
        """Frame `number`'s layers as `scene` has them for a frame `size`
        (a Layers): asked of it, unless they were already; and again while
        one is on its way, when told one came or every ASK_AGAIN. One that
        does not come within `hold_limit` is given up on: the frame is made
        without it, and with it once it comes after all. From either
        thread: while the other is asking for this frame's, they are
        waited for (`wait`), or None is given (the other has them soon)."""
        with self.cond:
            while True:
                now = time.perf_counter()
                held = self.plans.get(number)
                if held is not None and held.bake is not None and (not self.playing or not held.bake.ready()):
                    held = None         # paused, a frame is its layers laid on the video's own
                if held is not None and held.near and not self.playing:
                    held = None         # with their very pictures
                nudged = self.nudged
                if held is not None and held.scene is scene and held.size == size and (
                        now - held.at < LOOK_AGAIN if not held.waits else
                        # (one given up on is looked for less often; and a frame that
                        # goes out with an earlier picture keeps it: each one decoded
                        # is a nearer one, and it would be made again for all of them)
                        (held.near or held.nudged == nudged)
                        and now - held.at < (1.0 if held.forced else ASK_AGAIN)):
                    return held
                if number not in self.planning or self.closed:
                    break
                if not wait:
                    return None
                self.planned.wait(0.1)
            self.planning.add(number)
        try:
            return self._ask(scene, number, ahead, size, held, nudged, now)
        finally:
            with self.cond:
                self.planning.discard(number)
                self.planned.notify_all()

    def _ask(self, scene, number, ahead, size, held, nudged, now):
        """`_planned`, once the layers have to be asked for: with no lock
        held, it may take a moment."""
        try:
            bake = self._baked(scene, number)
            plan = _Baked(bake, number) if bake is not None else scene.plan(number, ahead, size) or BARE
        except Exception:               # what it reads went away under it: nothing, and asked again
            log.exception('video engine: a frame\'s layers')
            bake, plan = None, _Unread
        since = None
        if plan.pending:
            # How long it has waited, while it was asked about all along:
            # a wait of some time ago is not this one.
            going = held is not None and held.since is not None and now - held.at < (1.5 if held.forced else 0.5)
            since = held.since if going else now
        with self.cond:
            playing = self.playing
            if not plan.pending:
                self.starved = self.near_late = False
            limit = self.hold_limit * (PLAYING_HOLDS if playing else 1)
            near = playing and plan.pending and getattr(plan, 'near', False)
            if near:
                # Its file behind, the next frames do not each wait as long
                # again: until one's very picture is here when asked for.
                forced = self.near_late or now - since > NEAR_HOLD
                self.near_late = forced
            else:
                forced = plan.pending and (now - since > limit or (self.starved and playing))
            if forced and playing and not near:
                self.starved = True         # its next frames are not waited for as long again
        layers = Layers(plan.key, plan.pending and not forced, tuple(as_layer(item) for item in plan.items))
        layers.scene, layers.size, layers.waits = scene, size, plan.pending
        layers.since, layers.forced, layers.nudged, layers.at = since, forced, nudged, now
        layers.near = near and forced
        layers.bake = bake
        with self.cond:
            if forced and not near and not (held is not None and held.forced):
                self.gave_up += 1
            self.plans[number] = layers
            if len(self.plans) > 6 * (AHEAD + 4):
                # Those furthest from this one are let go: what is laid over
                # each frame is kept with it, and can be as large as the frame.
                for old in sorted(self.plans, key=lambda value: abs(value - number), reverse=True)[
                        :len(self.plans) - 3 * (AHEAD + 4)]:
                    del self.plans[old]
        return layers

    def _baked(self, scene, number):
        """The bake to play frame `number` from, or None: playing, where
        `scene` has one."""
        with self.cond:
            if not self.playing:
                return None
        find = getattr(scene, 'baked', None)
        return find(number) if find is not None else None

    def _from_bake(self, bake, number, pixels, stride, size):
        """Frame `number` out of `bake`, into `pixels`: whether it is there
        (it is being decoded, else). One that cannot be read is not asked
        again."""
        decoder = self._bake_decoder(bake, size)
        if decoder is None:
            return False
        try:
            return decoder.frame_at(bake.seconds(number), pixels, stride, WAIT_MS) is not None
        except RuntimeError:
            self._bake_broken(bake)
            return False

    def _bake_decoder(self, bake, size):
        decoder = self.bakes.get(bake.path)
        if decoder is None:
            try:
                decoder = library.Decoder(bake.path, size=size, start=0.0)
            except Exception:
                self._bake_broken(bake)
                return None
            self.bakes[bake.path] = decoder
            while len(self.bakes) > BAKES_OPEN:
                self.bakes.popitem(last=False)[1].close()
        else:
            self.bakes.move_to_end(bake.path)
        if decoder.size != size:
            decoder.set_output(size)
        return decoder

    def _bake_broken(self, bake):
        from subtitld.modules import video_layer_bakes
        log.warning('video engine: %s cannot be read', bake.path)
        video_layer_bakes.broken(bake)
        decoder = self.bakes.pop(bake.path, None)
        if decoder is not None:
            decoder.close()

    def _next_bake(self, at, rate, size):
        """Playing: the bake about to start is opened and its first frame
        decoded before its time."""
        scene = self.scene
        number = video_layers.frame_of(at, rate)
        here, bake = self._baked(scene, number), self._baked(scene, number + int(rate * BAKE_AHEAD))
        if bake is not None and bake is not here and number < bake.first and bake.path not in self.bakes:
            decoder = self._bake_decoder(bake, size)
            if decoder is not None:
                try:
                    decoder.showing(bake.seconds(bake.first))
                except RuntimeError:
                    self._bake_broken(bake)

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
        player says when they are; a scene's are asked about again)."""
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
            scene, size = self.scene, self.size
        # A scene is asked here, with no lock held: it may take a moment.
        plan = self._planned(scene, number, False, size) if scene is not None else None
        with self.cond:
            if serial != self.serial:
                return None, False
            if scene is None:
                plan = self.plans.get(number)
                if plan is None:
                    self.missing.add(number)
                    return None, False
            have = frames.get(seconds)
            if have is not None and have.key == plan.key:
                if plan.waits:
                    self.waiting = True     # made without a layer given up on: with it, should it come
                return seconds, False
            if plan.waits:
                self.waiting = True
            if plan.pending:
                return None, False
            width, height = size
        image = QImage(width, height, QImage.Format_RGB32)
        stride = image.bytesPerLine()
        pixels = library.pixels(image)
        if plan.bake is not None:
            if not self._from_bake(plan.bake, number, pixels, stride, size):
                return None, True
            self.from_bakes += 1
        elif decoder.frame_at(at, pixels, stride) != seconds:
            return None, True       # another size or place meanwhile
        for layer in plan.layers:
            if not layer.lay(pixels, width, height, stride):
                # Laid out for a frame of another size (or it could not be
                # done): not a frame with something missing.
                del pixels
                return None, False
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
