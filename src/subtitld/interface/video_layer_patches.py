"""The video layers' patches over the picture, on the preview (VIDEO_LAYERS_PLAN.md).

For the frame on screen (the media time of the frame painted, not the
playhead's), each video layer showing whose render is whole in the store
(modules.video_layer_store) draws its patch for that frame, lowest layer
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

A plan goes by frames, as a layer's render and an export do
(video_layers.frame_range): a layer is on the frames its render has, and a
Video's file starts on the first of them. `layers` goes by the frame's
time, which differs by a frame where a layer starts between two frames,
nearer the one before: there it starts a frame late, and where two layers
drawn from renders meet, that frame has neither (the first one's render is
over, the next one's time not begun). A plan has the next one's.
"""

import logging
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import threading

from PySide6.QtCore import QObject, QRectF, Signal
from PySide6.QtGui import QImage

from subtitld.modules import (cue_kinds, session, video_layer_builtin, video_layer_chain, video_layer_masks,
                              video_layer_place, video_layer_render, video_layer_store, video_layers)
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


def _bytes(found):
    """The memory a patch read takes; none where the render has no patch."""
    return found[1].sizeInBytes() if found is not None else 0


class Plan:
    """What is laid over one frame of the picture: `items`, lowest layer
    first, each (x, y, w, h in 0..1 of the picture, QImage); `pending`
    while a layer's picture for it is still on its way; `key`, the same
    for the same pictures in the same places."""
    __slots__ = ('items', 'pending', 'key')

    def __init__(self, items=(), pending=False, key=()):
        self.items, self.pending, self.key = items, pending, key


NOTHING = Plan()


class _Live(QObject):
    """`changed`: a live pile's settings tried (not kept): paint again."""
    changed = Signal()


live = _Live()


def _signature(segments):
    """What the video layers' render keys and masks depend on, cheaply compared."""
    return tuple((id(cue), cue.get('start'), cue.get('end'), cue.get('layer'),
                  repr(video_layer_chain.key_part(cue)), repr(cue_kinds.clean_region(cue.get('region'))),
                  cue.get('id'), cue.get('role'), cue.get('mask_shape'), repr(cue.get('mask_points')),
                  repr(cue.get('mask')), repr(cue.get('animation')), cue.get('rotation'), cue.get('opacity'))
                 for cue in cue_kinds.of_kind(segments, cue_kinds.VIDEO))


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
        self.images = OrderedDict()     # (key, frame) -> (QRectF of 0..1, QImage, (x, y, w, h)) or None
        self.mattes = {}                # id(cue) -> the video_layer_masks.Matte a masked layer is laid through
        self.masked = OrderedDict()     # (key, frame, id(matte)) -> the patch through its matte, or None
        self.placed = OrderedDict()     # (key, frame, placement) -> the patch where it is laid, or None
        self.asked = set()
        self.fingerprint = None         # None: not worked out yet
        self.fingerprint_for = None     # the media path it is of
        self.keys_for = None
        self.keys = {}
        self.closed = False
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
        self.pool.shutdown(wait=False, cancel_futures=True)
        from subtitld.modules import video_layer_media
        video_layer_media.close_all()

    # ---------------------------------------------------------------- state
    def forget(self, key=None):
        """Patches read before are read again: every one, or one render's (a
        render made again, taken from a co-editor, or cleared)."""
        with self.lock:
            if not key:
                self.images.clear()
                self.images_bytes = 0
                self.asked.clear()
                self.masked.clear()
                self.placed.clear()
                self.shown.clear()
            else:
                for item in [item for item in self.images if item[0] == key]:
                    del self.images[item]
                self.images_bytes = sum(_bytes(found) for found in self.images.values())
                for item in [item for item in self.masked if item[0] == key]:
                    del self.masked[item]
                for item in [item for item in self.placed if item[0] == key]:
                    del self.placed[item]
                self.asked = {item for item in self.asked if item[0] != key}
            # A generated mask's render may be the one made again.
            self.keys_for = None
            self.latest_keys.clear()
        self.ready.emit()
        self.changed.emit()

    def for_engine(self):
        """The video engine asks ahead of the frame shown: more patches are
        kept, within a size, and they are decoded by the engine's library."""
        self.patches_kept, self.bytes_kept = ENGINE_PATCHES_KEPT, ENGINE_PATCH_BYTES
        self.engine = True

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

    def _media(self):
        video = session.VIDEO if isinstance(session.VIDEO, dict) else {}
        path = video.get('filepath')
        if path != self.fingerprint_for:
            self.fingerprint_for, self.fingerprint = path, None
            self.keys_for = None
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

    def _known(self):
        """Layers asked about before the fingerprint was known were told "not made": asked again."""
        from subtitld.modules import video_layer_render
        video_layer_render.hub.changed.emit('')

    def render_keys(self):
        """{id(cue): render key} for the open project and media, or {} while
        the media's fingerprint is not known."""
        fingerprint = self._media()
        if not fingerprint:
            return {}
        segments = session.SUBTITLE.segments
        # Settings being dragged change the live masks' mattes.
        signature = (fingerprint, video_layers.fps(), _signature(segments), repr(video_layer_builtin._previewing))
        if signature != self.keys_for:
            self.keys_for = signature
            self.keys = video_layers.keys(segments, fingerprint)
            store = video_layer_store.for_media(fingerprint)
            rate = video_layers.fps()
            self.mattes = {id(cue): matte for cue in cue_kinds.picture_layers(segments)
                           for matte in [video_layer_masks.matte_for(cue, segments, rate, store, fingerprint)]
                           if matte is not None}
            with self.lock:
                self.masked.clear()
        return self.keys

    # -------------------------------------------------------------- drawing
    def layers(self, at, playing=False, shown=None):
        """[(QRectF in 0..1 of the picture, QImage)] to draw over the frame
        at `at` seconds, lowest layer first; `shown`, the (width, height) in
        pixels the picture is drawn at, for the live piles."""
        return [found[:2] for _key, found in self._walk(at, None, playing, shown)[0]]

    def plan(self, frame, playing=False, shown=None):
        """The Plan of frame `frame` of the picture (counted as
        video_layers.frame_of counts), for the video engine: every layer
        showing at it, or `pending` while one is on its way. Asking is what
        has it read, decoded or drawn."""
        found, pending = self._walk(None, int(frame), playing, shown)
        if not found and not pending:
            return NOTHING
        items = tuple((area.x(), area.y(), area.width(), area.height(), image) for _key, (area, image, _at) in found)
        return Plan(items, pending, (self.shown_size, tuple(key for key, _found in found)))

    def prepare(self, frame, seconds=1.0):
        """The layers that start within `seconds` after frame `frame` have
        their first frames asked for now, so they are here when their time
        comes: patches read, a Video's file opened, an Image's picture
        decoded."""
        if session.SUBTITLE is None:
            return
        rate = video_layers.fps()
        for cue in cue_kinds.picture_layers(session.SUBTITLE.segments):
            first = video_layers.frame_range(cue, rate)[0]
            if frame < first <= frame + int(seconds * rate):
                for number in range(first, first + PREPARED_FRAMES):
                    self._walk(None, number, False, None)

    def _walk(self, at, frame, playing, shown):
        """([(what it is, (QRectF in 0..1, QImage, where it is laid))],
        whether a layer's picture is still on its way) for the frame at
        `at` seconds, or frame `frame` (then at its own time)."""
        if shown is not None:
            self.shown_size = (max(1, int(round(shown[0]))), max(1, int(round(shown[1]))))
        # Hiding the lanes on the timeline does not hide what the layers do to the picture.
        if session.SUBTITLE is None:
            return [], False
        segments = session.SUBTITLE.segments
        rate = video_layers.fps()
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
        keys = self.render_keys()
        if not keys:
            # Not known yet which renders these are (the media's fingerprint
            # is being worked out): on their way.
            return [], self.fingerprint is None and any(video_layer_chain.has_effects(cue) for cue in showing)
        store = video_layer_store.for_media(self.fingerprint)
        if store is None:
            return [], False
        if frame is None:
            frame = video_layers.frame_of(at, rate)
        out, pending = [], False
        for cue in showing:
            if not video_layer_chain.has_effects(cue):
                continue
            if video_layer_builtin.live(cue):
                # As it stands at this frame: its shapes' keys may move.
                steps = video_layer_builtin.live_settings(cue, into=frame / rate - float(cue.get('start') or 0.0))
                found = self._live(cue, steps)
                key = ('live', repr(steps), self._live_size())
            elif video_layer_builtin.timed(cue):
                found, key, exact = self._timed(cue, frame, rate, firsts[id(cue)] if firsts is not None else None)
                pending = pending or not exact
            elif self.draft is not None and self.draft[0] == cue.get('id') \
                    and self._drafted(store, frame) is not None:
                # A selection being dragged: the frame as made with it there.
                key = self.draft[2]
                found = self._laid(self.draft[1], key, frame, self._drafted(store, frame))
                if found:
                    what = [(key, frame, 'draft')]
                    matte = self.mattes.get(id(cue))
                    if matte is not None:
                        what.append(id(matte))
                        found = self._through(matte, key, frame, found)
                    if found:
                        area = found[0]
                        what.append((area.x(), area.y(), area.width(), area.height()))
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
                ready = video_layer_render.state(cue, segments, self.fingerprint, rate) == video_layer_render.READY
                if found is None and ready and not read:
                    pending = True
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
                            pending = True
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
                found = self._laid(cue, key, frame, found, placed, amount)
            if found:
                matte = self.mattes.get(id(cue))
                if matte is not None:
                    what.append(id(matte))
                    found = self._through(matte, key, frame, found)
                if found:
                    area = found[0]
                    what.append((area.x(), area.y(), area.width(), area.height()))
                    out.append((tuple(what), found))
            if playing and isinstance(key, str):
                last = min(video_layers.frame_range(cue, rate)[1], frame + int(AHEAD_SECONDS * rate) + 1)
                for ahead in range(frame + 1, last):
                    self._get(store, key, ahead)
        return out, pending

    def _drafted(self, store, frame):
        """The dragged selection's glimpse, when it is of `frame` and read; else None (asked for)."""
        key = self.draft[2]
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

    def _timed(self, cue, frame, rate, first=None):
        """A pile with a Video, drawn for `frame` at the live size: (patch,
        its key, whether every Video's frame in it is the very one). A
        file's frame not decoded yet is asked for (`ready` when it comes);
        the one decoded nearest before it shows meanwhile. `first`, the
        layer's first frame when frames are gone by: the file starts on it,
        as in its render."""
        width, height = self._live_size()
        into = frame / rate - float(cue.get('start') or 0.0)
        steps = video_layer_builtin.live_settings(cue, into=into)
        frames = video_layer_builtin.video_frames(cue, steps, into if first is None else (frame - first) / rate,
                                                  width, height, rate)
        marker = tuple((number, id(image) if image is not None else None, exact)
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
        return (QRectF(0, 0, 1, 1), image, (0, 0, width, height)), key, exact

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
        item = (key, frame, id(matte))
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
        found = None
        try:
            render = store.render(key)
            patch = store.patch(key, frame) if render and render['state'] == video_layer_store.READY else None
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
            # Kept; the oldest go past the count kept and, on the engine,
            # past the bytes kept.
            self.images_bytes += _bytes(found) - _bytes(self.images.pop((key, frame), None))
            self.images[(key, frame)] = found
            while len(self.images) > self.patches_kept or (
                    self.bytes_kept is not None and self.images_bytes > self.bytes_kept
                    and len(self.images) > PATCHES_ALWAYS):
                self.images_bytes -= _bytes(self.images.popitem(last=False)[1])
        if self.closed:
            return
        if found is not None:
            self.ready.emit()
        self.came.emit()
