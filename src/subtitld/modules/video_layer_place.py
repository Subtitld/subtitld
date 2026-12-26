"""Where a video layer is laid: its region's x, y, width and height, and a
turn, each of which may move (VIDEO_LAYERS_PLAN.md, Placement; KEYFRAMES_PLAN.md).

A picture layer or a mask is made for its region (`region`, fractions of
the picture; the whole picture when it has none), and is laid where it
was made unless its placement says otherwise:

    'region.x', 'region.y', 'region.w', 'region.h'
             numbers, fractions of the picture; their base values are
             the region's own, and keys move or size it over time
    'rotation'
             an angle in degrees, clockwise, about the region's centre; a
             cue keeps it only when it is not 0
    'opacity'
             0 to 1, how much of what it lays shows (a mask: how much of
             its matte); a cue keeps it only when it is not 1. The same
             path as a subtitle's (modules.appearance)

Moving a layer does not make it again: what its render (or a live pile, or
a drawn mask's shape) made for its region is carried to the region it has
at that moment, sized to it and turned about its centre, where its patches
are laid (`Placement`), before a mask they show through. A drawn mask is
drawn where its region is, turned. Its render key and those of the layers
above say the placement (`signature`), as they read what it laid.

Its opacity fades what it lays as it is laid (`fade`), after it is moved
and before its mask; a mask's fades its matte. Its render key and those of
the layers above say it too.

A guide has no placement: it is never drawn.

Files from before this kept a mask's keyed region as one 'region' track of
rects; `adopt` splits it into the four.

The values are Qt-free; the transform is made with Qt where a picture is
laid.
"""

import copy
import math

from subtitld.modules import appearance, cue_kinds, keyframes

X, Y, W, H = 'region.x', 'region.y', 'region.w', 'region.h'
ROTATION = 'rotation'
OPACITY = appearance.OPACITY      # registered there, for subtitles and video elements
REGION_PATHS = (X, Y, W, H)
PATHS = REGION_PATHS + (ROTATION,)
_AXES = {X: 'x', Y: 'y', W: 'w', H: 'h'}
WHOLE = {'x': 0.0, 'y': 0.0, 'w': 1.0, 'h': 1.0}
MIN_SIDE = 0.001
# How far a key may take a region: off the picture, and up to four times its size.
POSITION_RANGE = (-4.0, 5.0)
SIZE_RANGE = (MIN_SIDE, 4.0)
ROTATION_RANGE = (-3600.0, 3600.0)

for _path, _low_high, _default, _label in ((X, POSITION_RANGE, 0.0, 'video_layer.place_x'),
                                          (Y, POSITION_RANGE, 0.0, 'video_layer.place_y'),
                                          (W, SIZE_RANGE, 1.0, 'video_layer.place_w'),
                                          (H, SIZE_RANGE, 1.0, 'video_layer.place_h')):
    keyframes.register(_path, keyframes.NUMBER, cues=(cue_kinds.VIDEO,), clamp=_low_high, label=_label,
                       default=_default)
keyframes.register(ROTATION, keyframes.ANGLE, cues=(cue_kinds.VIDEO,), clamp=ROTATION_RANGE,
                   label='video_layer.place_rotation', default=0.0)


def placeable(cue):
    """Whether `cue` has a placement: a video layer that is not a guide."""
    return isinstance(cue, dict) and cue_kinds.kind_of(cue) == cue_kinds.VIDEO and not cue_kinds.is_guide(cue)


def clean_rect(rect):
    """{'x', 'y', 'w', 'h'} of finite numbers with a size, anywhere (not
    held inside the picture, as a placed region may leave it); None for
    none."""
    if not isinstance(rect, dict):
        return None
    try:
        found = {axis: float(rect[axis]) for axis in ('x', 'y', 'w', 'h')}
    except (KeyError, TypeError, ValueError):
        return None
    if not all(math.isfinite(value) for value in found.values()) or found['w'] <= 0 or found['h'] <= 0:
        return None
    return {axis: round(value, 6) for axis, value in found.items()}


def base_region(cue):
    """The region `cue` is made for: its own, else the whole picture."""
    return cue_kinds.clean_region(cue.get('region')) or dict(WHOLE)


def rotation(cue):
    """The turn a cue holds, in degrees (0 when it says none)."""
    try:
        value = float(cue.get(ROTATION) or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return value if math.isfinite(value) else 0.0


def set_rotation(cue, value):
    """The cue's own turn: kept only when it is not 0."""
    value = round(min(max(float(value), ROTATION_RANGE[0]), ROTATION_RANGE[1]), 4)
    if abs(value) < 1e-9:
        cue.pop(ROTATION, None)
    else:
        cue[ROTATION] = value
    return cue


def opacity(cue):
    """How opaque a cue says it is, 0 to 1 (1 when it says none)."""
    return appearance.opacity(cue)


def opacity_at(cue, into):
    """How opaque `cue` is `into` seconds from its start, 0 to 1."""
    if keyframes.animates(cue, OPACITY):
        try:
            found = float(keyframes.value_at(cue, OPACITY, into))
        except (TypeError, ValueError):
            return opacity(cue)
        return min(max(found, 0.0), 1.0) if math.isfinite(found) else opacity(cue)
    return opacity(cue)


def fades(cue):
    """Whether what the cue lays is ever less than opaque."""
    return placeable(cue) and (keyframes.animates(cue, OPACITY) or opacity(cue) < 1.0 - 1e-9)


def animates(cue):
    """Whether any of the placement moves."""
    return any(keyframes.animates(cue, path) for path in PATHS)


def moves(cue):
    """Whether the cue may be laid anywhere but where it was made: its
    placement moves, or it is turned."""
    return placeable(cue) and (animates(cue) or abs(rotation(cue)) > 1e-9)


def region_at(cue, into):
    """The region `cue` is laid at `into` seconds from its start, not held
    inside the picture; its own (else the whole picture) where nothing
    moves it."""
    base = base_region(cue)
    if not animates(cue):
        return base
    out = {}
    for path, axis in _AXES.items():
        found = keyframes.value_at(cue, path, into) if keyframes.animates(cue, path) else base[axis]
        try:
            out[axis] = float(found)
        except (TypeError, ValueError):
            out[axis] = base[axis]
    out['w'], out['h'] = max(MIN_SIDE, out['w']), max(MIN_SIDE, out['h'])
    return {axis: round(value, 6) for axis, value in out.items()}


def rotation_at(cue, into):
    """The turn `cue` has `into` seconds from its start, in degrees."""
    if keyframes.animates(cue, ROTATION):
        found = keyframes.scalar(keyframes.ANGLE, keyframes.value_at(cue, ROTATION, into))
        return float(found or 0.0)
    return rotation(cue)


def value_at(cue, path, into):
    """One of the placement's values `into` seconds from the cue's start, as
    a number."""
    if path == ROTATION:
        return rotation_at(cue, into)
    if path == OPACITY:
        return opacity_at(cue, into)
    return region_at(cue, into)[_AXES[path]]


def set_value(cue, path, into, value):
    """One of the placement's values set with the playhead `into` seconds
    from the cue's start: a key there when it moves, else the base value
    (the region's own, held inside the picture; the whole picture's first
    when it has none)."""
    if keyframes.animates(cue, path):
        low, high = keyframes.registered(path).clamp
        keyframes.edit_value(cue, path, into, round(min(max(float(value), low), high), 6))
    elif path == ROTATION:
        set_rotation(cue, value)
    elif path == OPACITY:
        appearance.store(cue, OPACITY, value)
    else:
        region = base_region(cue)
        region[_AXES[path]] = float(value)
        if path in (X, Y):
            # Moving it keeps its size, as far as the picture allows.
            size = 'w' if path == X else 'h'
            region[_AXES[path]] = min(max(float(value), 0.0), 1.0 - min(region[size], 1.0))
        cue['region'] = cue_kinds.clean_region(region) or cue.get('region')
    return cue


def placement_at(cue, into):
    """(made, laid, turn): the region the cue was made for, the region it is
    laid at `into` seconds from its start and its turn there; None where it
    is laid as it was made, as is one made where its selection is on each
    frame (modules.video_layer_effects.selects)."""
    if not moves(cue) or _selects(cue):
        return None
    made, laid, turn = base_region(cue), region_at(cue, into), rotation_at(cue, into)
    if abs(turn) < 1e-9 and all(abs(made[axis] - laid[axis]) < 1e-9 for axis in made):
        return None
    return made, laid, turn


def _selects(cue):
    from subtitld.modules import video_layer_effects
    return video_layer_effects.selects(cue)


def selection_at(cue, into, width, height):
    """The polygon (four (x, y) pixel corners) of `cue`'s region laid
    `into` seconds from its start and turned, on a `width` x `height`
    picture: what an effect working on a selection works on there."""
    laid, turn = region_at(cue, into), math.radians(rotation_at(cue, into))
    cx, cy = (laid['x'] + laid['w'] / 2) * width, (laid['y'] + laid['h'] / 2) * height
    hw, hh = laid['w'] * width / 2, laid['h'] * height / 2
    cos, sin = math.cos(turn), math.sin(turn)
    return [(cx + dx * cos - dy * sin, cy + dx * sin + dy * cos) for dx, dy in ((-hw, -hh), (hw, -hh), (hw, hh),
                                                                              (-hw, hh))]


def signature(cue):
    """What decides where and how a cue's patches are laid, for the render
    keys of the layers above it; None when they are laid where they were
    made, opaque."""
    moved, faded = moves(cue), fades(cue)
    if not moved and not faded:
        return None
    animation = keyframes.kept(cue) or {}     # read, never changed
    out = {'rotation': rotation(cue), 'keys': {path: animation[path] for path in PATHS if path in animation}}
    if faded:
        # Only when it fades: the keys of layers over one that only moves stay as they were.
        out['opacity'] = opacity(cue)
        if OPACITY in animation:
            out['keys'][OPACITY] = animation[OPACITY]
    return out


def reach(cue):
    """The region a cue may cover: its own, or None (anywhere) when it
    moves, as `cue_kinds.below` asks."""
    return None if moves(cue) else cue.get('region')


def drop(cue):
    """The placement's keys and turn taken away; the region stays. Returns the cue."""
    animation = keyframes.of(cue) or {}
    for path in PATHS:
        animation = keyframes.remove_track(animation, path) or {}
    keyframes.store(cue, animation)
    cue.pop(ROTATION, None)
    return cue


def adopt(cue):
    """A cue from before the placement: its 'region' track (rects) split into
    the four region values' tracks, each key's ease kept. Returns the cue."""
    animation = cue.get('animation')
    if not isinstance(animation, dict) or not isinstance(animation.get('region'), list):
        return cue
    animation = copy.deepcopy(animation)
    rects = animation.pop('region')
    tracks = {path: [] for path in REGION_PATHS}
    for key in rects:
        if not isinstance(key, dict):
            continue
        rect = clean_rect(key.get('value'))
        if rect is None:
            continue
        for path, axis in _AXES.items():
            made = {'t': key.get('t'), 'value': rect[axis]}
            for field in ('ease', 'from'):
                if field in key:
                    made[field] = key[field]
            tracks[path].append(made)
    for path, keys in tracks.items():
        if keys:
            animation[path] = keys
    keyframes.store(cue, animation)
    return cue


# -- Laying a picture where it is placed (Qt) ----------------------------------

def transform(placed, width, height):
    """The QTransform taking a `width` x `height` picture's pixels where the
    layer was made to where it is laid (`placed`, from `placement_at`)."""
    from PySide6.QtGui import QTransform
    made, laid, turn = placed
    out = QTransform()
    out.translate((laid['x'] + laid['w'] / 2) * width, (laid['y'] + laid['h'] / 2) * height)
    out.rotate(turn)
    out.scale(laid['w'] / made['w'], laid['h'] / made['h'])
    out.translate(-(made['x'] + made['w'] / 2) * width, -(made['y'] + made['h'] / 2) * height)
    return out


def fade(picture, amount):
    """`picture` (a QImage) as it shows at `amount` opacity, 0 to 1: the
    same when opaque, None when it shows nothing. An Alpha8 picture (a
    matte) stays one."""
    if picture is None or amount >= 1.0 - 1e-6:
        return picture
    if amount <= 1e-6:
        return None
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage, QPainter
    alpha = picture.format() == QImage.Format_Alpha8
    out = QImage(picture.width(), picture.height(), QImage.Format_Alpha8 if alpha else QImage.Format_ARGB32_Premultiplied)
    out.fill(0 if alpha else Qt.transparent)
    painter = QPainter(out)
    painter.setOpacity(float(amount))
    painter.drawImage(0, 0, picture)
    painter.end()
    return out


def lay(picture, x, y, placed, width, height):
    """(QImage, x, y): `picture`, laid at `x`, `y` of a `width` x `height`
    picture, carried where `placed` says: a new image at its new place (a
    whole number of pixels); the same when `placed` is None. (None, x, y)
    when none of it falls on the picture."""
    if placed is None:
        return picture, x, y
    from PySide6.QtCore import QRect, QRectF, Qt
    from PySide6.QtGui import QImage, QPainter
    moved = transform(placed, width, height)
    bounds = moved.mapRect(QRectF(x, y, picture.width(), picture.height())).toAlignedRect() \
        .intersected(QRect(0, 0, int(width), int(height)))
    if bounds.isEmpty():
        return None, x, y
    out = QImage(bounds.width(), bounds.height(), QImage.Format_ARGB32_Premultiplied)
    out.fill(Qt.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.translate(-bounds.x(), -bounds.y())
    painter.setTransform(moved, True)
    painter.drawImage(QRectF(x, y, picture.width(), picture.height()), picture)
    painter.end()
    return out, bounds.x(), bounds.y()


class Placement:
    """Where and how opaque a layer's patches are laid frame by frame, from
    a copy of the cue taken now (a render being made goes on while the
    project changes)."""

    def __init__(self, cue, rate):
        self.cue = {key: copy.deepcopy(cue.get(key)) for key in ('start', 'end', 'region', 'animation', ROTATION,
                                                                   OPACITY, 'kind', 'role')}
        self.rate = float(rate)
        self.selects = _selects(cue)

    def _into(self, frame):
        return int(frame) / self.rate - float(self.cue.get('start') or 0.0)

    def at(self, frame):
        return None if self.selects else placement_at(self.cue, self._into(frame))

    def opacity(self, frame):
        return opacity_at(self.cue, self._into(frame))

    def lay(self, picture, x, y, frame, width, height):
        picture, x, y = lay(picture, x, y, self.at(frame), width, height)
        return fade(picture, self.opacity(frame)), x, y


def placement_for(cue, rate):
    """A Placement for `cue`, or None when it is laid where it was made,
    opaque."""
    return Placement(cue, rate) if moves(cue) or fades(cue) else None
