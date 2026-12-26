"""Masks: video layers that say where other layers show (VIDEO_LAYERS_PLAN.md, Masks).

A mask is a video layer whose 'role' is 'mask' (cue_kinds.is_mask). It is
never drawn as picture. It is either **drawn**, a 'mask_shape' ('rect',
'ellipse' or 'polygon') filling its region, whose 'mask_points' (for a
polygon) are in 0..1 of that region and whose region may be keyframed; or
**generated**, by its pile of effects (modules.video_layer_chain), made
and stored like any render, of which only the alpha is used (a live pile,
Fill or Shapes, is drawn from its settings instead). A mask with
neither covers nothing. (New masks are generated: drawn shapes are kept for
the projects that have them, and are to come back as an effect.)

A picture layer uses one with its 'mask' dict, {'id', 'invert', 'feather'}:
the mask's cue id, whether the layer shows everywhere but the mask, and how
far the mask's edge is softened, in pixels of a 1080-line picture (scaled
to the video's height). A layer whose mask is gone shows as if it had
none. Outside its mask's time a layer shows nothing, inverted or not.

The mask is applied where the layer's patches are laid, not in its render:
`Matte.apply()` multiplies a patch by the mask's matte for that frame. What
decides the matte (`signature()`) goes into the render keys of the layers
above a masked one (video_layers.render_key), as they read the masked
picture.

Cleaning and lookups are Qt-free; the matte itself is drawn with Qt (and
softened with numpy), imported when one is drawn.
"""

import copy
import math
import threading
from collections import OrderedDict

from subtitld.modules import cue_kinds, keyframes

ROLE = 'role'
MASK = cue_kinds.MASK_ROLE
RECT, ELLIPSE, POLYGON = 'rect', 'ellipse', 'polygon'
SHAPES = (RECT, ELLIPSE, POLYGON)
MAX_FEATHER = 200.0
REFERENCE_HEIGHT = 1080.0
MATTES_KEPT = 24
# A matte softened before it is carried (Matte._carried) is softened to a
# step of this: one that is 5% softer than asked is not told from it.
SOFT_STEP = 1.1
# Pixels from the picture's corner past which a selection is not carried by
# the library (`carry`): the place is not one to count in.
FAR_OFF = 1e7
# A mask laid this much wider than taller (or the other way) than it was
# made has its edge softened where it is laid: before, it would not be as
# soft across as down.
STRETCHED = 0.08

# Where a mask is laid (its region's x, y, size and turn) may move: it then
# follows what it masks (modules.video_layer_place).
from subtitld.modules import video_layer_place  # noqa: E402


# --------------------------------------------------------------------------- #
# Cleaning                                                                     #
# --------------------------------------------------------------------------- #
def clean_shape(value):
    """A drawn mask's shape, or None."""
    return value if value in SHAPES else None


def default_points():
    """A new polygon's points: a diamond touching the region's sides."""
    return [[0.5, 0.0], [1.0, 0.5], [0.5, 1.0], [0.0, 0.5]]


def clean_points(points):
    """A polygon's points, [[x, y], ...] in 0..1 of its region, three or
    more; None when they are not."""
    if not isinstance(points, (list, tuple)):
        return None
    out = []
    for point in points:
        try:
            x, y = (float(value) for value in point)
        except (TypeError, ValueError):
            return None
        if x != x or y != y:  # NaN
            return None
        out.append([round(min(max(x, 0.0), 1.0), 6), round(min(max(y, 0.0), 1.0), 6)])
    return out if len(out) >= 3 else None


def clean_link(link):
    """A picture layer's {'id', 'invert', 'feather'}: only what differs from
    the defaults besides the id; None for no mask."""
    if not isinstance(link, dict):
        return None
    mask_id = str(link.get('id') or '').strip()
    if not mask_id:
        return None
    out = {'id': mask_id}
    if link.get('invert') is True:
        out['invert'] = True
    try:
        feather = float(link.get('feather') or 0)
    except (TypeError, ValueError):
        feather = 0.0
    if feather == feather and feather > 0:
        out['feather'] = round(min(feather, MAX_FEATHER), 2)
    return out


# --------------------------------------------------------------------------- #
# Lookups                                                                      #
# --------------------------------------------------------------------------- #
def is_mask(cue):
    return cue_kinds.is_mask(cue)


def masks(segments):
    """The masks of `segments`, lowest layer first."""
    return [cue for cue in cue_kinds.video_layers(segments or []) if is_mask(cue)]


def link_of(cue):
    """The clean mask link of picture layer `cue`, or None (masks have none)."""
    if not isinstance(cue, dict) or is_mask(cue) or cue_kinds.kind_of(cue) != cue_kinds.VIDEO:
        return None
    return clean_link(cue.get('mask'))


def mask_of(cue, segments):
    """The mask picture layer `cue` uses, or None (none, or it is gone)."""
    link = link_of(cue)
    if link is None:
        return None
    return next((other for other in segments or [] if is_mask(other) and str(other.get('id') or '') == link['id']),
                None)


def missing_mask(cue, segments):
    """Whether `cue` names a mask the project does not have."""
    return link_of(cue) is not None and mask_of(cue, segments) is None


def masked_by(mask, segments):
    """The picture layers that use `mask`."""
    mask_id = str((mask or {}).get('id') or '')
    return [cue for cue in cue_kinds.picture_layers(segments or [])
            if mask_id and (link_of(cue) or {}).get('id') == mask_id]


def generated(mask):
    """Whether a mask is made by its effects (its shape is then not used)."""
    from subtitld.modules import video_layer_chain
    return bool(is_mask(mask) and video_layer_chain.has_effects(mask))


def shape_of(mask):
    """A drawn mask's shape, or None (generated, or none chosen)."""
    if not is_mask(mask) or generated(mask):
        return None
    return clean_shape(mask.get('mask_shape'))


def points_of(mask):
    """A polygon mask's points (the default diamond while it has none)."""
    return clean_points(mask.get('mask_points')) or default_points()


def region_at(mask, seconds):
    """The region the mask is laid at `seconds` into the video (it may
    move, and leave the picture); None for the whole picture, unmoved."""
    into = float(seconds) - float(mask.get('start', 0))
    if not video_layer_place.animates(mask):
        return cue_kinds.clean_region(mask.get('region'))
    return video_layer_place.region_at(mask, into)


def placement_at(mask, seconds):
    """Where the mask is laid `seconds` into the video (video_layer_place.placement_at)."""
    return video_layer_place.placement_at(mask, float(seconds) - float(mask.get('start', 0)))


def signature(cue, segments, fingerprint, rate=None, full=False):
    """What decides the matte picture layer `cue` is laid through, for the
    render keys of the layers above it; None when it has no mask."""
    mask = mask_of(cue, segments)
    if mask is None:
        return None
    from subtitld.modules import video_layers
    rate = rate or video_layers.fps()
    link = dict(link_of(cue))
    link.pop('id', None)
    what = {'link': link, 'frames': list(video_layers.frame_range(mask, rate))}
    if generated(mask):
        what['render'] = video_layers.render_key(mask, segments, fingerprint, rate, full=full)
    else:
        what['shape'] = shape_of(mask) or ''
        what['region'] = cue_kinds.clean_region(mask.get('region'))
    placed = video_layer_place.signature(mask)
    if placed:
        what['place'] = placed
    if not generated(mask):
        if shape_of(mask) == POLYGON:
            what['points'] = points_of(mask)
    return what


# --------------------------------------------------------------------------- #
# Mattes                                                                       #
# --------------------------------------------------------------------------- #
class Matte:
    """The matte picture layer `cue` is laid through, from copies of its link
    and mask taken now (a render being made goes on while the project
    changes). `store` holds a generated mask's render, `key` its render key.
    Draws and keeps the last MATTES_KEPT mattes; safe to share between
    threads."""

    def __init__(self, cue, segments, rate, store=None, fingerprint=None, full=False):
        from subtitld.modules import video_layers
        mask = mask_of(cue, segments)
        self.link = dict(link_of(cue) or {})
        self.mask = copy.deepcopy(mask)
        self.rate = float(rate)
        self.first, self.end = video_layers.frame_range(mask, rate) if mask else (0, 0)
        self.store = store
        self.key = video_layers.render_key(mask, segments, fingerprint, rate, full=full) \
            if mask is not None and generated(mask) else None
        # A mask whose pile is live (video_layer_builtin.live: Fill, Shapes) is
        # drawn from its settings, not read from its render: a change shows at
        # once (the preview's include what is being dragged; an export's not).
        from subtitld.modules import video_layer_builtin
        self.live = copy.deepcopy(video_layer_builtin.live_settings(mask, previews=not full)) \
            if self.key is not None and video_layer_builtin.live(mask) else None
        self.lock = threading.Lock()
        self.kept = OrderedDict()

    def covers(self, frame):
        """Whether the mask shows at `frame`: outside it, the layer shows nothing."""
        return self.first <= int(frame) < self.end

    def _place(self, frame):
        """(where the mask is laid at `frame`, the same as a key): (None,
        None) where it is laid as it was made."""
        placed = placement_at(self.mask, frame / self.rate)
        if placed is None:
            return None, None
        return placed, (tuple(sorted(placed[0].items())), tuple(sorted(placed[1].items())), round(placed[2], 4))

    def _shape_key(self, width, height):
        shape = shape_of(self.mask)
        region = cue_kinds.clean_region(self.mask.get('region'))
        points = points_of(self.mask) if shape == POLYGON else None
        return ('drawn', shape, None if region is None else tuple(sorted(region.items())),
                None if points is None else tuple(map(tuple, points)), width, height)

    def _opacity(self, frame):
        """How opaque the mask is at `frame` (video_layer_place): its matte
        is that much of itself."""
        return round(video_layer_place.opacity_at(self.mask, frame / self.rate - float(self.mask.get('start', 0))), 4)

    def image(self, frame, width, height):
        """The matte at `frame` on a `width` x `height` picture: a QImage
        (Alpha8), opaque where the layer shows, as much as the mask's
        opacity lets it. None outside the mask's time. Read, never
        written: it is kept here."""
        found = self.softened(frame, width, height)
        return None if found is None else found[0]

    def softened(self, frame, width, height, more=0.0):
        """(the matte at `frame`, as `image` gives it, its edge softened
        further by a Gaussian of `more` pixels (an effect's own feather);
        where it is anything: (x, y, w, h), None when nowhere). None
        outside the mask's time.

        A mask that is carried (it follows something, or its keys move it)
        is drawn once where it was made, its edge softened there, and laid
        at each frame's place by the video engine's library where that is
        here (`_carried`): nothing of it is drawn again for a frame."""
        if self.mask is None or not self.covers(frame):
            return None
        width, height = int(width), int(height)
        amount = self._opacity(frame)
        placed, place = self._place(frame)
        more = round(float(more), 2) if more and more >= 0.3 else 0.0
        live = self.live
        if live is not None:
            # Its shapes as they stand then, where their keys move
            # (video_layer_builtin.steps_at).
            from subtitld.modules import video_layer_builtin
            live = video_layer_builtin.steps_at(self.mask, live, frame / self.rate - float(self.mask.get('start', 0)))
            shape = ('live as drawn', width, height) + ((repr(live),) if live is not self.live else ())
        elif self.key:
            shape = ('made', frame, width, height)
        else:
            shape = self._shape_key(width, height)
        marker = (shape, place, amount, more)
        with self.lock:
            if marker in self.kept:
                self.kept.move_to_end(marker)
                return self.kept[marker]
        drawn = self._as_drawn(shape, live, frame, width, height)
        feather = float(self.link.get('feather') or 0) * height / REFERENCE_HEIGHT
        feather = feather if feather >= 0.5 else 0.0
        found = self._carried(drawn, shape, placed, width, height, feather, more, amount) if placed is not None else None
        if found is None:
            image = self._laid(drawn, placed, width, height)
            if feather:
                image = soften(image, feather)
            if self.link.get('invert'):
                if image is drawn:
                    image = image.copy()        # the one kept as drawn stays as it is
                image.invertPixels(image.InvertMode.InvertRgba)
            if amount < 1.0:
                image = video_layer_place.fade(image, amount) or self._blank(width, height)
            if more:
                image = _softened_by(image, more)
            found = (image, _bounds(image))
        self._keep(marker, found)
        return found

    def _keep(self, marker, value):
        with self.lock:
            self.kept[marker] = value
            while len(self.kept) > MATTES_KEPT:
                self.kept.popitem(last=False)

    def _as_drawn(self, shape, live, frame, width, height):
        """The matte where the mask was made (`shape`: what it is, as a
        key), before it is carried anywhere: kept, but for a generated
        mask's, which is another on every frame."""
        if self.live is not None:
            return self._live_drawn(live, width, height)
        if self.key:
            return self._made(frame, width, height)
        with self.lock:
            if shape in self.kept:
                self.kept.move_to_end(shape)
                return self.kept[shape]
        image = self._drawn(frame, width, height)
        self._keep(shape, image)
        return image

    def _live_drawn(self, live, width, height):
        """A live mask's shapes (`live`: its settings as they stand at the
        frame) drawn where they were made, kept: a mask that only moves, as
        one following a guide does on every frame, is drawn once and then
        carried, its soft edges not worked out again for each frame."""
        from subtitld.modules import video_layer_builtin
        from PySide6.QtGui import QImage
        marker = ('live as drawn', width, height) + ((repr(live),) if live is not self.live else ())
        with self.lock:
            if marker in self.kept:
                self.kept.move_to_end(marker)
                return self.kept[marker]
        image = video_layer_builtin.live_image(live, width, height).convertToFormat(QImage.Format_Alpha8)
        self._keep(marker, image)
        return image

    def _carried(self, drawn, shape, placed, width, height, feather, more, amount):
        """The matte of a mask laid elsewhere than it was made (`placed`),
        from the one drawn there (`drawn`, known as `shape`), by the video
        engine's library: moved, sized and turned in one go, in C, with
        the other threads running. Its edge is softened before it is
        carried, once for all the frames (by as much less as the mask is
        made larger: laid, it is as soft as asked), then turned inside out
        and faded as the layer says. (QImage, where it is anything); None
        where the library is not here, or the mask is stretched one way
        more than the other (its edge is then softened where it is laid,
        as it always was)."""
        library = _engine()
        if library is None:
            return None
        made, laid, _turn = placed
        try:
            across, down = laid['w'] / made['w'], laid['h'] / made['h']
        except ZeroDivisionError:
            return None
        if not (across > 0 and down > 0):
            return None
        sigma = 0.0
        if feather:
            # (`soften`: three boxes of this half-width, which make a Gaussian of this much)
            side = max(1, int(round(feather * 0.8)))
            sigma = math.sqrt(side * (side + 1.0))
        sigma = math.hypot(sigma, more)
        if sigma and abs(across / down - 1.0) > STRETCHED:
            return None
        source = self._source(library, drawn, shape, sigma / math.sqrt(across * down))
        if source is None:
            return None
        return carry(library, source, video_layer_place.transform(placed, width, height), width, height, amount,
                     bool(self.link.get('invert')))

    def _source(self, library, drawn, shape, sigma):
        """`drawn` (kept as `shape`) as it is carried from: (QImage, its
        pixels, the room added around it, where it is anything), with its
        edge softened by about `sigma` pixels (to a step of SOFT_STEP: a
        mask that grows a little from frame to frame has one for many
        frames) and room around it for that. Kept, but for a generated
        mask's."""
        step = int(round(math.log(sigma) / math.log(SOFT_STEP))) if sigma >= 0.3 else None
        marker = ('source', shape, step)
        with self.lock:
            if marker in self.kept:
                self.kept.move_to_end(marker)
                return self.kept[marker]
        source = soft_source(library, drawn, SOFT_STEP ** step if step is not None else 0.0)
        if source is not None and shape[0] != 'made':
            self._keep(marker, source)
        return source

    def _blank(self, width, height):
        from PySide6.QtGui import QImage
        image = QImage(int(width), int(height), QImage.Format_Alpha8)
        image.fill(0)
        return image

    def _laid(self, image, placed, width, height):
        """The matte made where the mask was made, carried where it is laid
        (`placed`: moved, sized, turned), drawn by Qt."""
        if placed is None:
            return image
        from PySide6.QtGui import QPainter
        out = self._blank(width, height)
        painter = QPainter(out)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setTransform(video_layer_place.transform(placed, width, height))
        painter.drawImage(0, 0, image)
        painter.end()
        return out

    def _drawn(self, frame, width, height):
        from PySide6.QtCore import QPointF, QRectF, Qt
        from PySide6.QtGui import QColor, QPainter, QPolygonF
        image = self._blank(width, height)
        shape = shape_of(self.mask)
        if shape is None:
            return image
        # Drawn where it was made; carried where it is laid by `_laid`.
        region = cue_kinds.clean_region(self.mask.get('region')) or dict(video_layer_place.WHOLE)
        box = QRectF(region['x'] * width, region['y'] * height, region['w'] * width, region['h'] * height)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(255, 255, 255, 255))
        if shape == RECT:
            painter.drawRect(box)
        elif shape == ELLIPSE:
            painter.drawEllipse(box)
        else:
            painter.drawPolygon(QPolygonF([QPointF(box.x() + x * box.width(), box.y() + y * box.height())
                                           for x, y in points_of(self.mask)]))
        painter.end()
        return image

    def _made(self, frame, width, height):
        """A generated mask's patch at `frame`, its alpha the matte; nothing
        where it has none (or its render is not made)."""
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QImage, QPainter
        from subtitld.modules import video_layer_store
        image = self._blank(width, height)
        if self.store is None:
            return image
        render = self.store.render(self.key)
        if render is None or render['state'] != video_layer_store.READY or render['width'] <= 0:
            return image
        found = self.store.patch(self.key, frame)
        if found is None:
            return image
        x, y, w, h, codec, data = found
        picture = QImage.fromData(data, codec.upper())
        if picture.isNull():
            return image
        sx, sy = width / render['width'], height / render['height']
        painter = QPainter(image)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawImage(QRectF(x * sx, y * sy, w * sx, h * sy), picture)
        painter.end()
        return image

    def apply(self, patch, x, y, frame, width, height):
        """`patch` (a QImage laid at x, y on a `width` x `height` picture,
        at its own size) as it shows through the matte at `frame`: a new
        QImage, or None when nothing of it shows."""
        from PySide6.QtGui import QImage, QPainter
        matte = self.image(frame, width, height)
        if matte is None:
            return None
        out = patch.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        painter = QPainter(out)
        painter.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        painter.drawImage(0, 0, matte, int(x), int(y), out.width(), out.height())
        painter.end()
        return out


def matte_for(cue, segments, rate, store=None, fingerprint=None, full=False):
    """A Matte for picture layer `cue`, or None when it has no mask (or its
    mask is gone)."""
    if mask_of(cue, segments) is None:
        return None
    return Matte(cue, segments, rate, store=store, fingerprint=fingerprint, full=full)


def _engine():
    """The video engine's library where it is here and works on selections
    (in C, with the other threads running); else None."""
    try:
        from subtitld.modules.video_engine import library
        return library if library.on_frame() else None
    except Exception:
        return None


def _bounds(image):
    """Where a matte is anything: (x, y, w, h), None when nowhere; all of
    it where there is no library to say."""
    library = _engine()
    if library is None:
        return 0, 0, image.width(), image.height()
    pixels = library.pixels(image)
    try:
        return library.bounds(pixels, image.width(), image.height(), image.bytesPerLine())
    finally:
        del pixels


def _softened_by(image, sigma):
    """A matte with its edge softened by a Gaussian of `sigma` pixels: a
    picture of its own."""
    library = _engine()
    if library is None:
        return soften(image, sigma / 0.8)
    out = image.copy()
    pixels = library.pixels(out)
    library.soften_by(pixels, out.width(), out.height(), out.bytesPerLine(), sigma)
    del pixels
    return out


def soft_source(library, drawn, sigma):
    """A selection (`drawn`: a QImage, Alpha8 or Grayscale8) as it is
    carried from (`carry`): (QImage, its pixels, the room added around it,
    where it is anything or None). With `sigma` (pixels, 0: none) its edge
    is softened, in a picture with room around it for that: carried, the
    soft edge is whole wherever the selection lands."""
    from PySide6.QtGui import QImage, QPainter
    room = 0
    image = drawn
    if sigma >= 0.3:
        room = int(math.ceil(3 * sigma)) + 2
        image = QImage(drawn.width() + 2 * room, drawn.height() + 2 * room, QImage.Format_Alpha8)
        image.fill(0)
        painter = QPainter(image)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.drawImage(room, room, drawn)
        painter.end()
    pixels = library.pixels(image)
    if room and not library.soften_by(pixels, image.width(), image.height(), image.bytesPerLine(), sigma):
        return None
    return image, pixels, room, library.bounds(pixels, image.width(), image.height(), image.bytesPerLine())


def carry(library, source, transform, width, height, amount=1.0, invert=False):
    """A selection (`source`, from `soft_source`) laid on a `width` x
    `height` picture where `transform` (a QTransform, from the pixels it
    was drawn at to those it is laid at) takes it, by the video engine's
    library: (QImage, Alpha8; where it is anything, (x, y, w, h), None
    when nowhere), `amount` of it, inside out first where `invert`. None
    when it cannot be (a place that cannot be turned back)."""
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QImage
    image, pixels, room, box = source
    back, fine = transform.inverted()
    if not fine:
        return None
    rect = (0, 0, 0, 0)
    if box is not None:
        area = transform.mapRect(QRectF(box[0] - room, box[1] - room, box[2], box[3]))
        edges = (area.left(), area.top(), area.width(), area.height())
        if not all(math.isfinite(edge) and abs(edge) < FAR_OFF for edge in edges):
            return None                 # laid nowhere that can be counted
        rect = (int(math.floor(edges[0])) - 1, int(math.floor(edges[1])) - 1,
                int(math.ceil(edges[2])) + 3, int(math.ceil(edges[3])) + 3)
    out = QImage(int(width), int(height), QImage.Format_Alpha8)
    into = library.pixels(out)
    where = library.place(pixels, image.width(), image.height(), image.bytesPerLine(), into, out.width(),
                          out.height(), out.bytesPerLine(),
                          (back.m11(), back.m12(), back.m21(), back.m22(), back.dx() + room, back.dy() + room),
                          rect, amount, invert)
    del into
    return None if where is False else (out, where)


def soften(image, radius):
    """An Alpha8 QImage blurred by about `radius` pixels (three box blurs,
    close to a Gaussian), for a feathered edge: a picture of its own.
    Worked out by the video engine's library where it is here (in C, and
    only where the picture is anything: a small shape on a large picture
    costs little), else with numpy; a level at most between the two."""
    from PySide6.QtGui import QImage
    width, height, line = image.width(), image.height(), image.bytesPerLine()
    if width <= 0 or height <= 0:
        return image
    # Three box blurs of side 2r+1 make a Gaussian of about sigma r; r from the radius asked.
    side = max(1, int(round(radius * 0.8)))
    if image.format() in (QImage.Format_Alpha8, QImage.Format_Grayscale8):
        try:
            from subtitld.modules.video_engine import library
            if library.on_frame():
                out = image.copy()
                pixels = library.pixels(out)
                done = library.soften(pixels, width, height, out.bytesPerLine(), (side, side, side))
                del pixels
                if done:
                    return out
        except Exception:               # no library, no memory: numpy
            pass
    import numpy
    data = numpy.frombuffer(image.constBits(), numpy.uint8, count=line * height).reshape(height, line)[:, :width]
    values = data.astype(numpy.float32)
    for axis in (0, 1, 0, 1, 0, 1):
        values = _box(values, side, axis)
    out = numpy.ascontiguousarray(numpy.clip(numpy.rint(values), 0, 255).astype(numpy.uint8))
    result = QImage(out.data, width, height, width, QImage.Format_Alpha8)
    return result.copy()


def _box(values, side, axis):
    """A box blur of half-width `side` along `axis`, edges held."""
    pad = [(0, 0), (0, 0)]
    pad[axis] = (side + 1, side)
    import numpy
    padded = numpy.pad(values, pad, mode='edge')
    summed = numpy.cumsum(padded, axis=axis, dtype=numpy.float64)
    count = values.shape[axis]
    if axis == 0:
        window = summed[2 * side + 1:2 * side + 1 + count] - summed[:count]
    else:
        window = summed[:, 2 * side + 1:2 * side + 1 + count] - summed[:, :count]
    return (window / (2 * side + 1)).astype(numpy.float32)
