"""The video layers' patches over the picture, on the preview (VIDEO_LAYERS_PLAN.md).

For the frame on screen (the media time of the frame painted, not the
playhead's), each video layer showing whose render is whole in the store
(modules.video_layer_store), or being made and finished as far as that frame
(video_layer_render.frame_made), draws its patch for that frame, lowest layer
first, under the titles and subtitles. While a layer's render is made again
(its pile changed), the one made before for it is drawn: the picture does
not blink out and back. A layer never made draws nothing; its lane says so.

A live pile (modules.video_layer_builtin.live: Fill, Shapes, Image) is not
read from the store: it is drawn here from its settings, so a change, even
one being dragged, shows at once; at the size the preview shows the
picture (`layers(shown=...)`), the video's own at most, so a picture laid
by Image is as sharp as the screen allows, not stretched from a render's
360 lines.

Reading and decoding run on two threads of their own: the preview asks for
what it needs and draws what has come, and an image that comes back has it
painted again (`ready`). While the video plays, the next half second of
frames is asked for ahead. Decoded images are kept, the most recent
PATCHES_KEPT of them.

The media's fingerprint (what the store and the render keys go by) reads a
little of the file, so it too is worked out off the GUI thread, once.

A pile with a Video (video_layer_builtin.timed) is drawn here too, frame by
frame, from its file's frames as they are decoded (modules.
video_layer_media: `ready` again when one comes); where its file is not on
this computer, its render is drawn as any other.

A layer with a mask (modules.video_layer_masks) is drawn through it: its
patch multiplied by the mask's matte for that frame, kept for the next
paint. Masks themselves draw nothing.

The video engine (modules.video_engine) does not draw what has come: it
asks for a frame's `plan`, every layer's picture for it and whether any is
still on its way, and shows the frame only once all of them are on it. It
asks ahead of the frame shown, and `prepare` reads what the layers about
to start will need. `came` says something asked for has come (a patch
read, even when there was none to read), `changed` that what was drawn
before may be drawn otherwise now.

The engine asks from its own thread, not the window's: of a `scene()`,
which stands for the video layers as they were when it was made (copies
of them, their render keys, their masks' mattes, what is being dragged),
so that nothing it reads changes under it. The window's thread makes
another scene when something changed, cheaply (only the layers that
changed are copied again), and works nothing out for a frame. Everything
here that is drawn or read for a frame goes through a scene, the
preview's own painting (`layers`) too: one made then and there.

On the engine a layer that fades or shows through a mask is not drawn
into a picture of its own for each frame: the engine's library lays the
patch as it is, as much of it as shows and through the mask's matte. And a
pile the engine works out on the frame itself (modules.video_layer_builtin.
frame_drawn: Blur) has no patch at all: its plan says what to do to the
frame and where (its selection, softened), so a change to it, even one
being dragged, is on the next frame.

A plan goes by frames, as a layer's render and an export do
(video_layers.frame_range): a layer is on the frames its render has, and a
Video's file starts on the first of them. `layers` goes by the frame's
time, which differs by a frame where a layer starts between two frames,
nearer the one before: there it starts a frame late, and where two layers
drawn from renders meet, that frame has neither (the first one's render is
over, the next one's time not begun). A plan has the next one's.
"""

import copy
import itertools
import logging
import pickle
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import threading

from PySide6.QtCore import QObject, QRectF, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QTransform

from subtitld.modules import (cue_kinds, session, video_layer_bakes, video_layer_blur, video_layer_builtin, video_layer_chain,
                              video_layer_masks, video_layer_place, video_layer_render, video_layer_store,
                              video_layers)
from subtitld.modules.video_engine import compositor as composing
from subtitld.modules.video_engine import library as engine_library

log = logging.getLogger(__name__)

PATCHES_KEPT = 160
AHEAD_SECONDS = 0.5
# The engine asks ahead, and prepares the layers about to start: more are
# kept, as far as they fit in so many bytes (a patch can be the whole
# picture); these many at least, whatever their size.
ENGINE_PATCHES_KEPT = 320
ENGINE_PATCH_BYTES = 256 * 1024 * 1024
PATCHES_ALWAYS = 24
# A layer about to start has this many of its first frames read ahead.
PREPARED_FRAMES = 3
# Selections worked out for the piles drawn on the frame, kept: each is a
# byte a pixel of the picture as shown.
SELECTIONS_KEPT = 24
# A layer's own region is selected by a block made for its size (`_block`)
# while it is within this much of the block's, across and down.
BLOCK_FITS = (0.94, 1.06)
BLOCK_MOST = 4.0                # times the picture's width or height: past it, the region is drawn


def _bytes(found):
    """The memory a patch read takes; none where the render has no patch."""
    return found[1].sizeInBytes() if found is not None else 0


class Plan:
    """What is laid over one frame of the picture: `items`, lowest layer
    first, each (x, y, w, h in 0..1 of the picture, QImage), or, on the
    engine, what its compositor lays as it is (a Layer that fades or shows
    through a mask, an Effect worked out on the frame); `pending` while a
    layer's picture for it is still on its way; `key`, the same for the
    same pictures in the same places. `near`: pending, with each picture on
    its way (a Video's frame) having an earlier one of its own in `items`."""
    __slots__ = ('items', 'pending', 'key', 'near')

    def __init__(self, items=(), pending=False, key=(), near=False):
        self.items, self.pending, self.key, self.near = items, pending, key, near


NOTHING = Plan()


class _Live(QObject):
    """`changed`: a live pile's settings tried (not kept): paint again."""
    changed = Signal()


live = _Live()


def _part(cue):
    """What of one video layer the render keys and masks depend on, cheaply compared."""
    return (id(cue), cue.get('start'), cue.get('end'), cue.get('layer'),
            repr(video_layer_chain.key_part(cue)), repr(cue_kinds.clean_region(cue.get('region'))),
            cue.get('id'), cue.get('role'), cue.get('mask_shape'), repr(cue.get('mask_points')),
            repr(cue.get('mask')), repr(cue.get('animation')), cue.get('rotation'), cue.get('opacity'))


def _signature(segments):
    """What the video layers' render keys and masks depend on, cheaply compared."""
    return tuple(_part(cue) for cue in cue_kinds.of_kind(segments, cue_kinds.VIDEO))


def _copied(cue):
    """A copy of a cue that shares nothing with it, of its own kind."""
    try:
        return pickle.loads(pickle.dumps(cue, pickle.HIGHEST_PROTOCOL))
    except Exception:                   # something in it pickle does not take
        return copy.deepcopy(cue)


class _Structure:
    """The video layers as they stood when it was made: copies of them
    (`segments`; nothing changes them, so any thread may read them), their
    render keys and their masks' mattes by the copies' ids, the store and
    what was being tried (`previews`)."""
    __slots__ = ('stamp', 'segments', 'rate', 'fingerprint', 'store', 'keys', 'mattes', 'previews', 'live_keys',
                 'moving', 'parts')


class Scene:
    """What is laid over the picture, as the project stood when this was
    made: the same object for as long as nothing changed. `plan` and
    `prepare` may be asked from any thread, one at a time. `due`: playing,
    the earliest frame still to be shown (the engine says it); None: not."""
    __slots__ = ('painter', 'structure', 'draft', 'stamp', 'due', 'found')

    def __init__(self, painter, structure, draft, stamp):
        self.painter, self.structure, self.draft, self.stamp = painter, structure, draft, stamp
        self.due = None
        self.found = None               # its pieces (`pieces`)

    def plan(self, frame, playing=False, shown=None):
        """The Plan of frame `frame` (PatchPainter.plan)."""
        return self.painter._plan(self, frame, playing, shown)

    def prepare(self, frame, seconds=1.0):
        """The layers about to start after `frame` made ready (PatchPainter.prepare)."""
        self.painter._prepare(self, frame, seconds)

    def pieces(self):
        """The stretches of it that are, or can be, baked (modules.video_layer_bakes)."""
        if self.found is None:
            self.found = video_layer_bakes.pieces(self.structure) if self.draft is None else []
        return self.found

    def baked(self, number):
        """The bake that has frame `number` with its layers on it, or None."""
        if not video_layer_bakes.enabled():
            return None
        return video_layer_bakes.find(self.pieces(), number)

    def past(self):
        """Whether the layers are others by now."""
        now = self.painter._structure
        return now is not self.structure and (now is None or now.stamp[:3] != self.structure.stamp[:3])


class PatchPainter(QObject):
    # A patch asked for came: paint again.
    ready = Signal()
    # The open video's fingerprint is known (worked out off the GUI thread).
    known = Signal()
    # Something asked for has come, a patch read with nothing in it included.
    came = Signal()
    # What was drawn before may be drawn otherwise now.
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.known.connect(self._known)
        live.changed.connect(self.ready)
        live.changed.connect(self.changed)
        from subtitld.modules import video_layer_media
        video_layer_media.signals().ready.connect(self.ready)
        video_layer_media.signals().came.connect(self.came)
        self.patches_kept, self.live_kept = PATCHES_KEPT, 8
        self.bytes_kept, self.images_bytes = None, 0
        self.engine = False             # the preview's player is the video engine (`for_engine`)
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='video-layer-patches')
        self.lock = threading.Lock()
        # One at a time walks the layers of a frame (the engine's thread,
        # or the window's when it paints them itself).
        self.walking = threading.RLock()
        self.missing = False            # the last plan walked: a layer on its way has no picture at all yet
        self.images = OrderedDict()     # (key, frame) -> (QRectF of 0..1, QImage, (x, y, w, h)) or None
        self.masked = OrderedDict()     # (key, frame, the matte's number) -> the patch through its matte, or None
        self.placed = OrderedDict()     # (key, frame, placement) -> the patch where it is laid, or None
        self.asked = set()
        self.reads = 0                  # moves on when what was read may no longer hold (forget)
        self.fingerprint = None         # None: not worked out yet
        self.fingerprint_for = None     # the media path it is of
        self.closed = False
        # The scene as it stands (`scene()`), and what is kept from one to
        # the next: each layer's copy while the layer is as it was, each
        # masked layer's matte while what it is made of is.
        self._scene = None
        self._structure = None
        self._copies = {}               # id(cue) -> (the cue, its part of the signature, its copy)
        self._mattes = {}               # cue id -> (what it was made of, the Matte, its mask's copy)
        # Each matte made is given a number of its own, by which it is told
        # from another (the address of one let go is another's soon after:
        # a frame kept by it would pass for the same frame).
        self._serials = itertools.count(1)
        self.forgotten = 0              # how many times what was read was let go (`forget`)
        self.parted = 0                 # how many times more frames of a render being made came (`more`)
        self._making = None             # the layers whose preview render is being made, as last seen
        self.selections = OrderedDict()   # what a selection is of -> (a compositor Mask, its bounds) or None
        # cue id -> (its region's size in pixels when made, its feather, a
        # selection carried from: video_layer_masks.soft_source): the block
        # a layer with no mask is selected by, laid at each frame's place.
        self.blocks = {}
        # (cue id, the layer as dragged): a layer whose selection is being
        # dragged and that is drawn from what it is, not from a render (a
        # mask, a live pile, a pile drawn on the frame): shown where it is
        # dragged, at once.
        self.moving = None
        # Called, from the thread that read it, when something asked for
        # has come: the engine's player, told without waiting for the
        # window's thread (`came` says the same there).
        self.wake = None
        self.baker = None               # told of each new scene (video_layer_bakes.Baker)
        video_layer_render.hub.changed.connect(self._renders_changed)
        self.size = None                # the preview renders' (width, height), with the fingerprint
        self.own_size = None            # the video's own (width, height)
        self.shown_size = None          # (width, height) in pixels the preview shows the picture at
        self.live_images = OrderedDict()  # repr(steps) -> QImage
        self.latest_keys = {}           # cue id -> the render last made for it (store.latest)
        self.shown = {}                 # cue id -> (frame, patch, key) last drawn for it
        # (cue id, the layer as dragged, glimpse key): a selection being
        # dragged, drawn as made there once it is (video_layer_render.draft).
        self.draft = None

    def close(self):
        self.closed = True
        if self.baker is not None:
            self.baker.close()
        self.pool.shutdown(wait=False, cancel_futures=True)
        from subtitld.modules import video_layer_media
        video_layer_media.close_all()

    # ---------------------------------------------------------------- state
    def forget(self, key=None):
        """Patches read before are read again: every one, or one render's (a
        render made again, taken from a co-editor, or cleared)."""
        with self.lock:
            self.reads += 1
            if not key:
                self.images.clear()
                self.images_bytes = 0
                self.asked.clear()
                self.masked.clear()
                self.placed.clear()
            else:
                for item in [item for item in self.images if item[0] == key]:
                    del self.images[item]
                self.images_bytes = sum(_bytes(found) for found in self.images.values())
                for item in [item for item in self.masked if item[0] == key]:
                    del self.masked[item]
                for item in [item for item in self.placed if item[0] == key]:
                    del self.placed[item]
                self.asked = {item for item in self.asked if item[0] != key}
        # A generated mask's render may be the one made again: the mattes
        # are made again, and whoever walks sees the store as it is now.
        self.forgotten += 1
        with self.walking:
            self.latest_keys.clear()
            if not key:
                self.shown.clear()
                self.selections.clear()
                self.blocks.clear()
        self.ready.emit()
        self.changed.emit()

    def _renders_changed(self, _cue_id=''):
        """A render started, moved on or ended: `changed` when the layers
        being made are others than before (not for each step of one)."""
        making = video_layer_render.making()
        if making != self._making:
            self._making = making
            self.changed.emit()

    def for_engine(self):
        """The video engine asks ahead of the frame shown: more patches are
        kept, within a size, and they are decoded by the engine's library."""
        self.patches_kept, self.bytes_kept = ENGINE_PATCHES_KEPT, ENGINE_PATCH_BYTES
        self.engine = True
        # Its library works some piles out on the frame itself: no render of them is made.
        video_layer_builtin.engine_draws(engine_library.on_frame())

    def _decode(self, data, codec):
        """A patch's bytes as a picture, premultiplied; a null one when
        they are none. On the engine its library decodes them where it can
        (a PNG, a WebP kept exactly: the same pixels), as it lets the other
        threads run meanwhile. Qt's reader holds them up for as long as it
        reads, 2 to 9 ms a patch: a few at once, as at a layer's start, and
        the window stood still for a frame or two. Qt reads the rest."""
        if self.engine:
            made = []

            def make(width, height):
                made.append(QImage(width, height, QImage.Format_ARGB32_Premultiplied))
                return engine_library.pixels(made[0])

            try:
                if engine_library.picture(data, make):
                    return made[0]
            except Exception:           # the library gone: Qt's reader
                pass
        image = QImage.fromData(data, codec.upper())
        return image if image.isNull() else image.convertToFormat(QImage.Format_ARGB32_Premultiplied)

    def more(self, key):
        """More frames of render `key`, being made, are finished: those looked for before they were are read again."""
        with self.lock:
            self.reads += 1
            for item in [item for item, found in self.images.items() if item[0] == key and found is None]:
                del self.images[item]
        # Another scene: the engine asks again for the frames it has made without them.
        self.parted += 1
        self.ready.emit()
        self.changed.emit()

    def _media(self):
        video = session.VIDEO if isinstance(session.VIDEO, dict) else {}
        path = video.get('filepath')
        if path != self.fingerprint_for:
            self.fingerprint_for, self.fingerprint = path, None
            self.forget()
            if path:
                self.pool.submit(self._work_out_fingerprint, path)
        return self.fingerprint

    def _work_out_fingerprint(self, path):
        value = video_layers.media_fingerprint(path)
        width, height = video_layers.picture_size(path)
        if self.closed or path != self.fingerprint_for:
            return
        self.size = video_layers.render_size(width, height) if width > 0 and height > 0 else None
        self.own_size = (width, height) if width > 0 and height > 0 else None
        self.fingerprint = value or ''
        self.known.emit()
        self.ready.emit()
        self.changed.emit()

    def know(self, path, fingerprint, size):
        """The open video's fingerprint and its picture's (width, height),
        from one who has them: nothing is worked out, and all is known at once."""
        self.fingerprint_for, self.fingerprint, self.own_size = path, fingerprint, size
        self.size = video_layers.render_size(*size)

    def _known(self):
        """Layers asked about before the fingerprint was known were told "not made": asked again."""
        from subtitld.modules import video_layer_render
        video_layer_render.hub.changed.emit('')

    def render_keys(self):
        """{id(cue): render key} for the open project and media, or {} while
        the media's fingerprint is not known."""
        return self.scene().structure.live_keys

    # ---------------------------------------------------------------- scene
    def scene(self):
        """What is laid over the picture, as the project stands now (a
        Scene): the one made before for as long as nothing it depends on
        changed. Asked on the window's thread, often: what changed is told
        by comparing a signature of the video layers, and only the layers
        that did are copied again."""
        fingerprint = self._media()
        subtitle = session.SUBTITLE
        cues = cue_kinds.of_kind(subtitle.segments, cue_kinds.VIDEO) if subtitle is not None else []
        parts = tuple(_part(cue) for cue in cues)
        moving = self.moving
        # Settings being dragged change the live piles and the live masks' mattes.
        stamp = (fingerprint, video_layers.fps(), parts, repr(video_layer_builtin._previewing), self.forgotten)
        structure = self._structure
        # (What is dragged is told by which it is, not by what it holds: the
        # one before is still held here, so another is never taken for it.)
        if structure is None or structure.stamp != stamp or structure.moving is not moving:
            structure = self._structure = self._build(stamp, cues, parts, moving)
        draft = self.draft
        making = (video_layer_render.making(), self.parted)
        scene = self._scene
        if scene is None or scene.structure is not structure or scene.draft is not draft or scene.stamp != making:
            scene = self._scene = Scene(self, structure, draft, making)
            if self.baker is not None:
                self.baker.touch()
        return scene

    def _build(self, stamp, cues, parts, moving):
        """A _Structure of the video layers `cues` as they stand."""
        fingerprint, rate = stamp[0], stamp[1]
        kept, copies = {}, []
        for cue, part in zip(cues, parts):
            held = self._copies.get(id(cue))
            if held is None or held[0] is not cue or held[1] != part:
                held = (cue, part, _copied(cue))
                video_layer_builtin.ensure_copies(held[2])
            kept[id(cue)] = held
            copies.append(held[2])
        self._copies = kept
        if moving is not None:
            # The layer being dragged, as it is dragged.
            copies = [type(cue)(moving[1]) if cue.get('id') == moving[0] else cue for cue in copies]
        structure = _Structure()
        structure.stamp, structure.segments, structure.rate, structure.moving = stamp, copies, rate, moving
        structure.fingerprint = fingerprint
        structure.previews = {uid: dict(settings) for uid, settings in video_layer_builtin._previewing.items()}
        # (what of each layer its bakes are made of: not which object it is)
        structure.parts = {id(copied): part[1:] for copied, part in zip(copies, parts)}
        structure.keys, structure.mattes, structure.store, mattes = {}, {}, None, {}
        if fingerprint:
            structure.keys = video_layers.keys(copies, fingerprint, rate)
            store = structure.store = video_layer_store.for_media(fingerprint)
            for cue in cue_kinds.picture_layers(copies):
                mask = video_layer_masks.mask_of(cue, copies)
                if mask is None:
                    continue
                # A matte is kept, with all it has drawn, while what it is
                # made of is as it was.
                what = (id(mask), repr(video_layer_masks.link_of(cue)), structure.keys.get(id(mask)), rate,
                        fingerprint, self.forgotten,
                        repr(video_layer_builtin.live_settings(mask)) if video_layer_builtin.live(mask) else None)
                held = self._mattes.get(cue.get('id'))
                if held is not None and held[0] == what:
                    matte = held[1]
                else:
                    matte = video_layer_masks.Matte(cue, copies, rate, store=store, fingerprint=fingerprint)
                    matte.serial = next(self._serials)
                mattes[cue.get('id')] = (what, matte, mask)
                structure.mattes[id(cue)] = matte
        self._mattes = mattes
        structure.live_keys = {id(cue): structure.keys[id(copied)] for cue, copied in zip(cues, copies)
                               if id(copied) in structure.keys}
        with self.lock:
            self.masked.clear()
        return structure

    # -------------------------------------------------------------- drawing
    def layers(self, at, playing=False, shown=None):
        """[(QRectF in 0..1 of the picture, QImage)] to draw over the frame
        at `at` seconds, lowest layer first; `shown`, the (width, height) in
        pixels the picture is drawn at, for the live piles."""
        return [found[:2] for _key, found in self._walk(self.scene(), at, None, playing, shown)[0]]

    def plan(self, frame, playing=False, shown=None):
        """The Plan of frame `frame` of the picture (counted as
        video_layers.frame_of counts), for the video engine: every layer
        showing at it, or `pending` while one is on its way. Asking is what
        has it read, decoded or drawn."""
        return self._plan(self.scene(), frame, playing, shown)

    def _plan(self, scene, frame, playing, shown):
        with self.walking:
            self.missing = False
            found, pending = self._walk(scene, None, int(frame), playing, shown,
                                        on_frame=self.engine and engine_library.on_frame())
            if not found and not pending:
                return NOTHING
            items = tuple(self._item(entry) for _key, entry in found)
            return Plan(items, pending, (self.shown_size, tuple(key for key, _found in found)),
                        pending and not self.missing)

    @staticmethod
    def _item(entry):
        """What a plan has of one layer: (x, y, w, h, QImage), or what the
        engine's compositor lays as it is."""
        if isinstance(entry, composing.Effect):
            return entry
        area, image = entry[0], entry[1]
        if len(entry) > 3 and (entry[3] < 1.0 or entry[4] is not None):
            return composing.Layer(area.x(), area.y(), area.width(), area.height(), image, entry[3], entry[4])
        return (area.x(), area.y(), area.width(), area.height(), image)

    def rendering(self):
        """[(start, end, whether it is this moment)] in seconds: the
        stretches still to be baked for smooth playback, for the timeline's
        line. As last worked out; nothing is worked out for it."""
        scene, baker = self._scene, self.baker
        if baker is None or scene is None or not scene.found:
            return []
        return [(piece.first / piece.rate, piece.end / piece.rate, now) for piece, now in baker.waiting(scene.found)]

    def prepare(self, frame, seconds=1.0):
        """The layers that start within `seconds` after frame `frame` have
        their first frames asked for now, so they are here when their time
        comes: patches read, a Video's file opened, an Image's picture
        decoded."""
        self._prepare(self.scene(), frame, seconds)

    def _prepare(self, scene, frame, seconds):
        structure = scene.structure
        on_frame = self.engine and engine_library.on_frame()
        for cue in cue_kinds.picture_layers(structure.segments):
            first = video_layers.frame_range(cue, structure.rate)[0]
            if frame < first <= frame + int(seconds * structure.rate):
                for number in range(first, first + PREPARED_FRAMES):
                    self._walk(scene, None, number, False, None, on_frame=on_frame)

    def _walk(self, scene, at, frame, playing, shown, on_frame=False):
        """([(what it is, (QRectF in 0..1, QImage, where it is laid))],
        whether a layer's picture is still on its way) for the frame at
        `at` seconds, or frame `frame` (then at its own time), of `scene`.
        `on_frame`: for the engine's compositor, which fades a patch and
        lays it through its mask itself (then what is found has, after
        where it is laid, how much of it shows and a compositor Mask or
        None), and works a pile drawn on the frame out there (a compositor
        Effect in the place of what is found)."""
        with self.walking:
            return self._walked(scene, at, frame, playing, shown, on_frame)

    def _walked(self, scene, at, frame, playing, shown, on_frame):
        if shown is not None:
            self.shown_size = (max(1, int(round(shown[0]))), max(1, int(round(shown[1]))))
        # Hiding the lanes on the timeline does not hide what the layers do to the picture.
        structure = scene.structure
        segments = structure.segments
        if not segments:
            return [], False
        rate = structure.rate
        draft = scene.draft
        firsts = None
        if at is None:
            # By frames: on the ones its render has.
            at = frame / rate
            firsts = {}
            for cue in cue_kinds.picture_layers(segments):
                first, end = video_layers.frame_range(cue, rate)
                if first <= frame < end:
                    firsts[id(cue)] = first
            showing = [cue for cue in cue_kinds.picture_layers(segments) if id(cue) in firsts]
        else:
            showing = video_layers.showing(segments, at)
        if not showing:
            return [], False
        keys = structure.keys
        if not keys:
            # Not known yet which renders these are (the media's fingerprint
            # is being worked out): on their way.
            return [], structure.fingerprint is None and any(video_layer_chain.has_effects(cue) for cue in showing)
        store = structure.store
        if store is None:
            return [], False
        if frame is None:
            frame = video_layers.frame_of(at, rate)
        out, pending = [], False
        for cue in showing:
            if not video_layer_chain.has_effects(cue):
                continue
            if on_frame and video_layer_builtin.frame_drawn(cue):
                # Worked out on the frame itself: nothing read, nothing kept.
                found = self._on_frame(structure, cue, frame, rate)
                if found is not None:
                    out.append(found)
                continue
            if video_layer_builtin.live(cue):
                # As it stands at this frame: its shapes' keys may move.
                steps = video_layer_builtin.live_settings(cue, previews=structure.previews,
                                                          into=frame / rate - float(cue.get('start') or 0.0))
                found = self._live(cue, steps)
                key = ('live', repr(steps), self._live_size())
            elif video_layer_builtin.timed(cue):
                found, key, exact, begun = self._timed(
                    cue, frame, rate, firsts[id(cue)] if firsts is not None else None, structure.previews,
                    None if scene.due is None else frame - scene.due)
                pending = pending or not exact
                self.missing = self.missing or not begun
            elif draft is not None and draft[0] == cue.get('id') \
                    and self._drafted(draft, store, frame) is not None:
                # A selection being dragged: the frame as made with it there.
                key = draft[2]
                found = self._laid(draft[1], key, frame, self._drafted(draft, store, frame))
                if found:
                    what = [(key, frame, 'draft')]
                    found = self._masked(structure, cue, key, frame, found, what, on_frame, 1.0)
                    if found:
                        out.append((tuple(what), found))
                continue
            else:
                key = keys.get(id(cue))
                if not key:
                    continue
                # Whether it is read is asked with the patch, in one look: a
                # read that ends between two looks would have the frame taken
                # for one with no patch.
                found, read = self._look(store, key, frame)
                ready = video_layer_render.state(cue, segments, structure.fingerprint, rate,
                                                 key=key) == video_layer_render.READY \
                    or video_layer_render.frame_made(key, frame)
                if found is None and ready and not read:
                    pending = self.missing = True
                if found is None and not ready:
                    # Being made: its glimpse of this frame, if one was made
                    # first (video_layer_render: the frame on screen first).
                    glimpse = video_layer_render.glimpse_key(key, frame)
                    found = self._get(store, glimpse, frame)
                    if found:
                        key = glimpse
                if found is None and not ready:
                    # Being made again: the one made before meanwhile.
                    previous = self._latest(store, cue.get('id'))
                    if previous and previous != key and '~' not in key:
                        found, read = self._look(store, previous, frame)
                        if found or not read:
                            key = previous
                        if found is None and not read:
                            pending = self.missing = True
                # Until the frame is read (just asked for, or a render just
                # made), what was drawn for it before, if that was its render
                # or the one before: the picture does not blink.
                seen = self.shown.get(cue.get('id'))
                if found is None and seen is not None and seen[0] == frame and not read \
                        and (ready or seen[2] == key):
                    found, key = seen[1], seen[2]
                if found:
                    self.shown[cue.get('id')] = (frame, found, key)
            if found:
                what = [key if isinstance(key, tuple) else (key, frame)]
                into = frame / rate - float(cue.get('start') or 0.0)
                placed = video_layer_place.placement_at(cue, into)
                amount = round(video_layer_place.opacity_at(cue, into), 4)
                if placed is not None or amount < 1.0:
                    what.append((repr(placed), amount))
                if on_frame:
                    # Carried to its place here; faded by the compositor as it is laid.
                    found = self._laid(cue, key, frame, found, placed, 1.0) if amount > 0.0 else None
                else:
                    found = self._laid(cue, key, frame, found, placed, amount)
                if found:
                    found = self._masked(structure, cue, key, frame, found, what, on_frame, amount)
                if found:
                    out.append((tuple(what), found))
            if playing and isinstance(key, str):
                last = min(video_layers.frame_range(cue, rate)[1], frame + int(AHEAD_SECONDS * rate) + 1)
                for ahead in range(frame + 1, last):
                    self._get(store, key, ahead)
        return out, pending

    def _masked(self, structure, cue, key, frame, found, what, on_frame, amount):
        """A patch found for layer `cue` as it shows through the layer's
        mask, if it has one (None when nothing of it does), with where it
        is laid added to `what`. For the engine's compositor (`on_frame`)
        the patch stays as it is: how much of it shows and the mask's matte
        (a compositor Mask) go with it."""
        matte = structure.mattes.get(id(cue))
        mask = None
        if matte is not None:
            what.append(('matte', matte.serial))
            if on_frame:
                mask = self._mask(matte, frame)
                if mask is None:
                    return None
            else:
                found = self._through(matte, key, frame, found)
                if not found:
                    return None
        area = found[0]
        what.append((area.x(), area.y(), area.width(), area.height()))
        return found + (amount, mask) if on_frame else found

    def _mask(self, matte, frame):
        """A mask's matte at `frame` as the compositor takes it: the size
        the picture is shown at. None outside the mask's time."""
        width, height = self.shown_size or self._live_size()
        image = matte.image(frame, width, height)
        return None if image is None else composing.Mask(image)

    def _on_frame(self, structure, cue, frame, rate):
        """A pile the engine works out on the frame itself (Blur): (what it
        is, a compositor Effect), or None when nothing of it shows at
        `frame`. Its selection is the layer's mask, else its region where
        it is laid then, softened by the effect's feather; kept, for the
        frame asked again."""
        width, height = self.shown_size or self._live_size()
        into = frame / rate - float(cue.get('start') or 0.0)
        amount = round(video_layer_place.opacity_at(cue, into), 4)
        if amount <= 0.0:
            return None
        matte = structure.mattes.get(id(cue))
        if matte is not None:
            where = ('matte', matte.serial)
        else:
            where = ('region', tuple((round(x, 2), round(y, 2))
                                     for x, y in video_layer_place.selection_at(cue, into, width, height)))
        scale = height / video_layer_blur.REFERENCE_HEIGHT
        out = None
        for item in video_layer_chain.active(cue):
            settings = video_layer_blur.blur_settings(structure.previews.get(str(item.get('uid')),
                                                                             item.get('settings')))
            feather = settings['feather'] * scale
            feather = round(feather, 2) if feather >= 0.3 else 0.0
            marker = (cue.get('id'), frame, width, height, where, feather)
            held = self.selections.get(marker)
            if held is None:
                held = self.selections[marker] = (self._selection(cue, matte, frame, rate, width, height, feather),)
                while len(self.selections) > SELECTIONS_KEPT:
                    self.selections.popitem(last=False)
            else:
                self.selections.move_to_end(marker)
            if held[0] is None:
                continue
            mask, rect = held[0]
            strength = max(0.5, settings['strength'] * scale)
            kind = engine_library.PIXELATE if settings['kind'] == video_layer_blur.PIXELATE else engine_library.BLUR
            # One effect a layer for now: a pile of several Blurs lays the last (its lane says one).
            out = ((('on frame', kind, round(strength, 3), feather, where, amount, frame, width, height),),
                   composing.Effect(kind, strength, rect, (width, height), amount, mask))
        return out

    def _selection(self, cue, matte, frame, rate, width, height, feather):
        """(a compositor Mask, (x, y, w, h) of where it is anything) of
        layer `cue`'s selection at `frame` on a `width` x `height` picture,
        its edge softened by `feather` pixels; None when it is nothing.
        Its mask's matte, softened so (kept there), or its own region: a
        block, softened once, laid where the region is at each frame."""
        if matte is not None:
            found = matte.softened(frame, width, height, feather)
            if found is None or found[1] is None:
                return None
            return composing.Mask(found[0]), found[1]
        found = self._block(cue, frame, rate, width, height, feather)
        if found is not False:
            return found
        image = video_layer_render.selection_image(cue, matte, frame, rate, width, height)
        pixels = engine_library.pixels(image)
        if feather > 0:
            engine_library.soften_by(pixels, width, height, image.bytesPerLine(), feather)
        rect = engine_library.bounds(pixels, width, height, image.bytesPerLine())
        del pixels
        return None if rect is None else (composing.Mask(image), rect)

    def _block(self, cue, frame, rate, width, height, feather):
        """Layer `cue`'s own region as its selection at `frame`: (a
        compositor Mask, where it is anything), None when it is nothing
        there, False where it has to be drawn (`_selection`). A block the
        region's size, its edge softened once, is laid where the region is
        at each frame, moved, sized and turned by the library: nothing is
        drawn or softened for a frame. (A region that grows past a few per
        cent of the block has another made: its edge is as soft as asked
        to within that.)"""
        into = frame / rate - float(cue.get('start') or 0.0)
        laid, turn = video_layer_place.region_at(cue, into), video_layer_place.rotation_at(cue, into)
        w, h = laid['w'] * width, laid['h'] * height
        # (one many times the picture's size would be a block as large: drawn, it is cut to the picture)
        if not (1.0 <= w <= BLOCK_MOST * width and 1.0 <= h <= BLOCK_MOST * height):
            return False
        held = self.blocks.get(cue.get('id'))
        if held is None or held[1] != feather or not (BLOCK_FITS[0] < w / held[0][0] < BLOCK_FITS[1]
                                                     and BLOCK_FITS[0] < h / held[0][1] < BLOCK_FITS[1]):
            size = (max(1, int(round(w))), max(1, int(round(h))))
            block = QImage(size[0] + 2, size[1] + 2, QImage.Format_Alpha8)
            block.fill(0)
            painter = QPainter(block)
            painter.setCompositionMode(QPainter.CompositionMode_Source)
            painter.fillRect(1, 1, size[0], size[1], QColor(255, 255, 255, 255))
            painter.end()
            source = video_layer_masks.soft_source(engine_library, block, feather)
            if source is None:
                return False
            held = self.blocks[cue.get('id')] = (size, feather, source)
        size, _feather, source = held
        # (the block has a pixel of nothing around it, and the room its soft edge was given)
        room = source[2] + 1
        transform = QTransform()
        transform.translate((laid['x'] + laid['w'] / 2) * width, (laid['y'] + laid['h'] / 2) * height)
        transform.rotate(turn)
        transform.scale(w / size[0], h / size[1])
        transform.translate(-(room + size[0] / 2), -(room + size[1] / 2))
        # `carry` counts from the block's own first pixel: its room is added there.
        found = video_layer_masks.carry(engine_library, (source[0], source[1], 0, source[3]), transform, width, height)
        if found is None:
            return False
        return None if found[1] is None else (composing.Mask(found[0]), found[1])

    def _drafted(self, draft, store, frame):
        """The dragged selection's glimpse, when it is of `frame` and read; else None (asked for)."""
        key = draft[2]
        if not key.endswith(f'~{frame}'):
            return None
        return self._get(store, key, frame)

    def _latest(self, store, cue_id):
        """The render last made for a layer (kept until a render is made or read again)."""
        if cue_id not in self.latest_keys:
            self.latest_keys[cue_id] = store.latest(cue_id)
        return self.latest_keys[cue_id]

    def _live_size(self):
        """(width, height) a live pile is drawn at: as the preview shows the
        picture, the video's own at most; the renders' before it is shown,
        16:9 when the picture's size is not known (not probed)."""
        shown, own = self.shown_size, self.own_size
        if shown is None:
            return self.size or (640, 360)
        if own is not None and shown[0] > own[0]:
            return own
        return shown

    def _live(self, cue, steps=None):
        """A live pile's picture, kept by its settings (`steps`, as it stands
        at the frame shown) and size."""
        width, height = self._live_size()
        steps = steps if steps is not None else video_layer_builtin.live_settings(cue)
        item = (repr(steps), width, height)
        image = self.live_images.get(item)
        if image is None:
            image = video_layer_builtin.live_image(steps, width, height)
            self.live_images[item] = image
            while len(self.live_images) > self.live_kept:
                self.live_images.popitem(last=False)
        else:
            self.live_images.move_to_end(item)
        return (QRectF(0, 0, 1, 1), image, (0, 0, width, height))

    def _timed(self, cue, frame, rate, first=None, previews=True, gone=None):
        """A pile with a Video, drawn for `frame` at the live size: (patch,
        its key, whether every Video's frame in it is the very one, whether
        each has one, that or an earlier). A file's frame not decoded yet is asked for (`ready` when it comes);
        the one decoded nearest before it shows meanwhile. `first`, the
        layer's first frame when frames are gone by: the file starts on it,
        as in its render."""
        width, height = self._live_size()
        into = frame / rate - float(cue.get('start') or 0.0)
        steps = video_layer_builtin.live_settings(cue, previews=previews, into=into)
        frames = video_layer_builtin.video_frames(cue, steps, into if first is None else (frame - first) / rate,
                                                  width, height, rate, gone)
        # (Qt's own number for a picture: the address of one let go is soon
        # another's, and what was drawn from the first passed for the second.)
        marker = tuple((number, image.cacheKey() if image is not None else None, exact)
                       for number, (image, exact) in sorted(frames.items()))
        key = ('timed', repr(steps), width, height, marker)
        image = self.live_images.get(key)
        if image is None:
            image = video_layer_builtin.live_image(steps, width, height, frames=frames)
            self.live_images[key] = image
            while len(self.live_images) > self.live_kept:
                self.live_images.popitem(last=False)
        else:
            self.live_images.move_to_end(key)
        exact = all(very for _image, very in frames.values())
        begun = all(very or picture is not None for picture, very in frames.values())
        return (QRectF(0, 0, 1, 1), image, (0, 0, width, height)), key, exact, begun

    def _laid(self, cue, key, frame, found, placed=None, amount=None):
        """A patch where its layer is laid at `frame`, as opaque as it is
        there (modules.video_layer_place; `placed` and `amount` when they
        are worked out already): kept, as the preview paints the same frame
        many times."""
        if amount is None:
            into = frame / video_layers.fps() - float(cue.get('start') or 0.0)
            placed = video_layer_place.placement_at(cue, into)
            amount = round(video_layer_place.opacity_at(cue, into), 4)
        if placed is None and amount >= 1.0:
            return found
        item = (key, frame, repr(placed), amount)
        with self.lock:
            if item in self.placed:
                self.placed.move_to_end(item)
                return self.placed[item]
        _rect, image, (x, y, width, height) = found
        image, x, y = video_layer_place.lay(image, x, y, placed, width, height)
        image = video_layer_place.fade(image, amount)
        result = None if image is None else (QRectF(x / width, y / height, image.width() / width,
                                                    image.height() / height), image, (x, y, width, height))
        with self.lock:
            self.placed[item] = result
            while len(self.placed) > PATCHES_KEPT:
                self.placed.popitem(last=False)
        return result

    def _through(self, matte, key, frame, found):
        """A patch laid through its layer's mask at `frame`: kept, as the
        preview paints the same frame many times."""
        item = (key, frame, matte.serial)
        with self.lock:
            if item in self.masked:
                self.masked.move_to_end(item)
                return self.masked[item]
        rect, image, (x, y, width, height) = found
        shown = matte.apply(image, x, y, frame, width, height)
        result = (rect, shown, found[2]) if shown is not None else None
        with self.lock:
            self.masked[item] = result
            while len(self.masked) > PATCHES_KEPT:
                self.masked.popitem(last=False)
        return result

    def _get(self, store, key, frame):
        return self._look(store, key, frame)[0]

    def _look(self, store, key, frame):
        """(a render's patch for `frame`, whether it is read): None and read
        where the render has none there; not read, it is asked for."""
        item = (key, frame)
        with self.lock:
            if item in self.images:
                self.images.move_to_end(item)
                return self.images[item], True
            if item in self.asked:
                return None, False
            self.asked.add(item)
        self.pool.submit(self._read, store, key, frame)
        return None, False

    def _read(self, store, key, frame):
        if self.closed:
            return
        found, reads = None, self.reads
        try:
            render = store.render(key)
            drawn = render and (render['state'] == video_layer_store.READY
                                or video_layer_render.frame_made(key, frame))
            patch = store.patch(key, frame) if drawn else None
            if patch is not None and render['width'] > 0 and render['height'] > 0:
                x, y, w, h, codec, data = patch
                image = self._decode(data, codec)
                if not image.isNull():
                    found = (QRectF(x / render['width'], y / render['height'],
                                    w / render['width'], h / render['height']), image,
                             (x, y, render['width'], render['height']))
        except Exception as error:  # a store that went away under it, a bad image
            log.warning('video layers: patch %s/%s not read: %s', key, frame, error)
        with self.lock:
            self.asked.discard((key, frame))
            # Nothing there, but the render moved on meanwhile: asked for again.
            stale = found is None and reads != self.reads
            # Kept; the oldest go past the count kept and, on the engine,
            # past the bytes kept.
            self.images_bytes += _bytes(found) - _bytes(self.images.pop((key, frame), None))
            if not stale:
                self.images[(key, frame)] = found
            while len(self.images) > self.patches_kept or (
                    self.bytes_kept is not None and self.images_bytes > self.bytes_kept
                    and len(self.images) > PATCHES_ALWAYS):
                self.images_bytes -= _bytes(self.images.popitem(last=False)[1])
        if self.closed:
            return
        wake = self.wake
        if wake is not None:
            try:
                wake()
            except Exception:           # the player is gone
                pass
        if found is not None or stale:
            self.ready.emit()
        self.came.emit()
