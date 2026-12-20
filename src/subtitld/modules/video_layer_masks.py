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

    def _placed(self, frame):
        """Where the mask is laid at `frame`, as a key; None where it was made."""
        placed = placement_at(self.mask, frame / self.rate)
        return None if placed is None else (tuple(sorted(placed[0].items())), tuple(sorted(placed[1].items())),
                                            round(placed[2], 4))

    def _drawn_key(self, frame, width, height):
        shape = shape_of(self.mask)
        region = cue_kinds.clean_region(self.mask.get('region'))
        points = points_of(self.mask) if shape == POLYGON else None
        return ('drawn', shape, None if region is None else tuple(sorted(region.items())),
                None if points is None else tuple(map(tuple, points)), width, height, self._placed(frame))

    def _opacity(self, frame):
        """How opaque the mask is at `frame` (video_layer_place): its matte
        is that much of itself."""
        return round(video_layer_place.opacity_at(self.mask, frame / self.rate - float(self.mask.get('start', 0))), 4)

    def image(self, frame, width, height):
        """The matte at `frame` on a `width` x `height` picture: a QImage
        (Alpha8), opaque where the layer shows, as much as the mask's
        opacity lets it. None outside the mask's time."""
        if self.mask is None or not self.covers(frame):
            return None
        amount = self._opacity(frame)
        live = self.live
        if live is not None:
            # Its shapes as they stand then, where their keys move
            # (video_layer_builtin.steps_at).
            from subtitld.modules import video_layer_builtin
            live = video_layer_builtin.steps_at(self.mask, live, frame / self.rate - float(self.mask.get('start', 0)))
            marker = ('live', width, height, self._placed(frame), amount) + \
                ((repr(live),) if live is not self.live else ())
        else:
            marker = (('made', frame, width, height) if self.key else self._drawn_key(frame, width, height)) + (amount,)
        with self.lock:
            if marker in self.kept:
                self.kept.move_to_end(marker)
                return self.kept[marker]
        if self.live is not None:
            from subtitld.modules import video_layer_builtin
            from PySide6.QtGui import QImage
            image = video_layer_builtin.live_image(live, width, height).convertToFormat(QImage.Format_Alpha8)
        else:
            image = self._made(frame, width, height) if self.key else self._drawn(frame, width, height)
        image = self._laid(image, frame, width, height)
        feather = float(self.link.get('feather') or 0) * height / REFERENCE_HEIGHT
        if feather >= 0.5:
            image = soften(image, feather)
        if self.link.get('invert'):
            image.invertPixels(image.InvertMode.InvertRgba)
        if amount < 1.0:
            image = video_layer_place.fade(image, amount) or self._blank(width, height)
        with self.lock:
            self.kept[marker] = image
            while len(self.kept) > MATTES_KEPT:
                self.kept.popitem(last=False)
        return image

    def _blank(self, width, height):
        from PySide6.QtGui import QImage
        image = QImage(int(width), int(height), QImage.Format_Alpha8)
        image.fill(0)
        return image

    def _laid(self, image, frame, width, height):
        """The matte made where the mask was made, carried where it is laid
        at `frame` (moved, sized, turned)."""
        placed = placement_at(self.mask, frame / self.rate)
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


def soften(image, radius):
    """An Alpha8 QImage blurred by about `radius` pixels (three box blurs,
    close to a Gaussian), for a feathered edge."""
    import numpy
    from PySide6.QtGui import QImage
    width, height, line = image.width(), image.height(), image.bytesPerLine()
    if width <= 0 or height <= 0:
        return image
    data = numpy.frombuffer(image.constBits(), numpy.uint8, count=line * height).reshape(height, line)[:, :width]
    values = data.astype(numpy.float32)
    # Three box blurs of side 2r+1 make a Gaussian of about sigma r; r from the radius asked.
    side = max(1, int(round(radius * 0.8)))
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
