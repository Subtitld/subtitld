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
"""

import logging
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import threading

from PySide6.QtCore import QObject, QRectF, Signal
from PySide6.QtGui import QImage

from subtitld.modules import (cue_kinds, session, video_layer_builtin, video_layer_chain, video_layer_masks,
                              video_layer_place, video_layer_render, video_layer_store, video_layers)

log = logging.getLogger(__name__)

PATCHES_KEPT = 160
AHEAD_SECONDS = 0.5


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

    def __init__(self, parent=None):
        super().__init__(parent)
        self.known.connect(self._known)
        live.changed.connect(self.ready)
        from subtitld.modules import video_layer_media
        video_layer_media.signals().ready.connect(self.ready)
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='video-layer-patches')
        self.lock = threading.Lock()
        self.images = OrderedDict()     # (key, frame) -> (QRectF of 0..1, QImage, (x, y, w, h)) or None
        self.mattes = {}                # id(cue) -> the video_layer_masks.Matte a masked layer is laid through
        self.masked = OrderedDict()     # (key, frame, id(matte)) -> the patch through its matte, or None
        self.placed = OrderedDict()     # (key, frame, placement) -> the patch where it is laid, or None
        self.asked = set()
        self.reads = 0                  # moves on when what was read may no longer hold (forget)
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
            self.reads += 1
            if not key:
                self.images.clear()
                self.asked.clear()
                self.masked.clear()
                self.placed.clear()
                self.shown.clear()
            else:
                for item in [item for item in self.images if item[0] == key]:
                    del self.images[item]
                for item in [item for item in self.masked if item[0] == key]:
                    del self.masked[item]
                for item in [item for item in self.placed if item[0] == key]:
                    del self.placed[item]
                self.asked = {item for item in self.asked if item[0] != key}
            # A generated mask's render may be the one made again.
            self.keys_for = None
            self.latest_keys.clear()
        self.ready.emit()

    def more(self, key):
        """More frames of render `key`, being made, are finished: those looked for before they were are read again."""
        with self.lock:
            self.reads += 1
            for item in [item for item, found in self.images.items() if item[0] == key and found is None]:
                del self.images[item]
        self.ready.emit()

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
        if shown is not None:
            self.shown_size = (max(1, int(round(shown[0]))), max(1, int(round(shown[1]))))
        # Hiding the lanes on the timeline does not hide what the layers do to the picture.
        if session.SUBTITLE is None:
            return []
        segments = session.SUBTITLE.segments
        showing = video_layers.showing(segments, at)
        if not showing:
            return []
        keys = self.render_keys()
        if not keys:
            return []
        store = video_layer_store.for_media(self.fingerprint)
        if store is None:
            return []
        rate = video_layers.fps()
        frame = video_layers.frame_of(at, rate)
        out = []
        for cue in showing:
            if not video_layer_chain.has_effects(cue):
                continue
            if video_layer_builtin.live(cue):
                # As it stands at this frame: its shapes' keys may move.
                steps = video_layer_builtin.live_settings(cue, into=frame / rate - float(cue.get('start') or 0.0))
                found = self._live(cue, steps)
                key = ('live', repr(steps), self._live_size())
            elif video_layer_builtin.timed(cue):
                found, key = self._timed(cue, frame, rate)
            elif self.draft is not None and self.draft[0] == cue.get('id') \
                    and self._drafted(store, frame) is not None:
                key = self.draft[2]
                found = self._laid(self.draft[1], key, frame, self._drafted(store, frame))
                if found:
                    matte = self.mattes.get(id(cue))
                    if matte is not None:
                        found = self._through(matte, key, frame, found)
                    if found:
                        out.append(found[:2])
                continue
            else:
                key = keys.get(id(cue))
                if not key:
                    continue
                found = self._get(store, key, frame)
                ready = video_layer_render.state(cue, segments, self.fingerprint, rate) == video_layer_render.READY \
                    or video_layer_render.frame_made(key, frame)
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
                        found = self._get(store, previous, frame)
                        if found or not self._read_yet(store, previous, frame):
                            key = previous
                # Until the frame is read (just asked for, or a render just
                # made), what was drawn for it before, if that was its render
                # or the one before: the picture does not blink.
                seen = self.shown.get(cue.get('id'))
                if found is None and seen is not None and seen[0] == frame and not self._read_yet(store, key, frame) \
                        and (ready or seen[2] == key):
                    found, key = seen[1], seen[2]
                if found:
                    self.shown[cue.get('id')] = (frame, found, key)
            if found:
                found = self._laid(cue, key, frame, found)
            if found:
                matte = self.mattes.get(id(cue))
                if matte is not None:
                    found = self._through(matte, key, frame, found)
                if found:
                    out.append(found[:2])
            if playing and isinstance(key, str):
                last = min(video_layers.frame_range(cue, rate)[1], frame + int(AHEAD_SECONDS * rate) + 1)
                for ahead in range(frame + 1, last):
                    self._get(store, key, ahead)
        return out

    def _drafted(self, store, frame):
        """The dragged selection's glimpse, when it is of `frame` and read; else None (asked for)."""
        key = self.draft[2]
        if not key.endswith(f'~{frame}'):
            return None
        return self._get(store, key, frame)

    def _read_yet(self, store, key, frame):
        with self.lock:
            return (key, frame) in self.images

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
            while len(self.live_images) > 8:
                self.live_images.popitem(last=False)
        else:
            self.live_images.move_to_end(item)
        return (QRectF(0, 0, 1, 1), image, (0, 0, width, height))

    def _timed(self, cue, frame, rate):
        """A pile with a Video, drawn for `frame` at the live size: (patch,
        its key). A file's frame not decoded yet is asked for (`ready` when
        it comes); the one decoded nearest before it shows meanwhile."""
        width, height = self._live_size()
        into = frame / rate - float(cue.get('start') or 0.0)
        steps = video_layer_builtin.live_settings(cue, into=into)
        frames = video_layer_builtin.video_frames(cue, steps, into, width, height, rate)
        marker = tuple((number, id(image) if image is not None else None, exact)
                       for number, (image, exact) in sorted(frames.items()))
        key = ('timed', repr(steps), width, height, marker)
        image = self.live_images.get(key)
        if image is None:
            image = video_layer_builtin.live_image(steps, width, height, frames=frames)
            self.live_images[key] = image
            while len(self.live_images) > 8:
                self.live_images.popitem(last=False)
        else:
            self.live_images.move_to_end(key)
        return (QRectF(0, 0, 1, 1), image, (0, 0, width, height)), key

    def _laid(self, cue, key, frame, found):
        """A patch where its layer is laid at `frame`, as opaque as it is
        there (modules.video_layer_place): kept, as the preview paints the
        same frame many times."""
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
        item = (key, frame)
        with self.lock:
            if item in self.images:
                self.images.move_to_end(item)
                return self.images[item]
            if item in self.asked:
                return None
            self.asked.add(item)
        self.pool.submit(self._read, store, key, frame)
        return None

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
                image = QImage.fromData(data, codec.upper())
                if not image.isNull():
                    image = image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
                    found = (QRectF(x / render['width'], y / render['height'],
                                    w / render['width'], h / render['height']), image,
                             (x, y, render['width'], render['height']))
        except Exception as error:  # a store that went away under it, a bad image
            log.warning('video layers: patch %s/%s not read: %s', key, frame, error)
        with self.lock:
            self.asked.discard((key, frame))
            # Nothing there, but the render moved on meanwhile: asked for again.
            stale = found is None and reads != self.reads
            if not stale:
                self.images[(key, frame)] = found
            while len(self.images) > PATCHES_KEPT:
                self.images.popitem(last=False)
        if (found is not None or stale) and not self.closed:
            self.ready.emit()
