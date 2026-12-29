"""How a subtitle, or a title, is drawn as a whole, beyond where it sits: how opaque it
is, how big, how far it is moved and how it is turned.

    {'start': 12.0, 'end': 15.0, 'text': '...',
     'opacity': 0.5,                       # 0 to 1; 1 when it says none
     'scale': 1.5,                         # times its size; 1 when it says none
     'offset': {'x': 12.5, 'y': -4},       # percent of the picture; 0 when it says none
     'position': {'rotate': {'z': 45}}}    # degrees, counter-clockwise

Opacity and scale are the subtitle's own fields, kept only when they are
not 1, so a subtitle that never fades or grows looks as it always did. The
turn is position's (modules.position): degrees about the z axis,
counter-clockwise as USF and ASS count them.

The offset moves the subtitle from where its place and margins
(modules.position) put it, its middle carried right by x percent of the
picture's width and down by y percent of its height, as a title's own move
is (modules.title_themes). It does not change what it is moved from: a
subtitle aligned to the top with a margin of 10% and an offset of y 5% sits
where that margin puts it, 5% lower. Each axis is kept only when it is not
0, and 'offset' only when either is.

Each may move (modules.keyframes), with keys of its own under these paths,
and so be driven by a motion track (modules.tracking). A scale is drawn
about the subtitle's middle, as is a turn; the offset carries that middle,
so it is the anchor of all three.

A title has the opacity and the offset, on top of what its theme draws, and
keys on them; its turn and size are its own (modules.title_themes).

Pure Python, standard library only, with nothing from Qt.
"""

import math

from subtitld.modules import keyframes

OPACITY = 'opacity'
SCALE = 'scale'
ROTATION = 'position.rotate.z'
X = 'offset.x'
Y = 'offset.y'
PATHS = (OPACITY, SCALE, ROTATION, X, Y)

OPACITY_RANGE = (0.0, 1.0)
SCALE_RANGE = (0.05, 10.0)
# Off the picture and back: up to twice its width or height either way.
OFFSET_RANGE = (-200.0, 200.0)
# Each of the subtitle's own numbers: (range, the value it is when it says none).
_OWN = {OPACITY: (OPACITY_RANGE, 1.0), SCALE: (SCALE_RANGE, 1.0), X: (OFFSET_RANGE, 0.0), Y: (OFFSET_RANGE, 0.0)}

# A video element's opacity is this one too (modules.video_layer_place).
keyframes.register(OPACITY, keyframes.NUMBER, cues=('subtitle', 'title', 'video'), clamp=OPACITY_RANGE,
                   label='formatting.position_opacity', default=1.0)
keyframes.register(SCALE, keyframes.NUMBER, cues=('subtitle',), clamp=SCALE_RANGE,
                   label='formatting.position_scale', default=1.0)
keyframes.register(ROTATION, keyframes.ANGLE, cues=('subtitle',), label='formatting.position_rotation', default=0.0)
keyframes.register(X, keyframes.NUMBER, cues=('subtitle', 'title'), clamp=OFFSET_RANGE,
                   label='formatting.position_x', default=0.0)
keyframes.register(Y, keyframes.NUMBER, cues=('subtitle', 'title'), clamp=OFFSET_RANGE,
                   label='formatting.position_y', default=0.0)


def _number(value, default, limits):
    if isinstance(value, bool):
        return default
    try:
        value = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(value):
        return default
    return min(max(value, limits[0]), limits[1])


def opacity(segment):
    """How opaque `segment` is, 0 to 1."""
    held = segment.get(OPACITY) if isinstance(segment, dict) else None
    return _number(held, 1.0, OPACITY_RANGE)


def scale(segment):
    """How many times its size `segment` is drawn."""
    held = segment.get(SCALE) if isinstance(segment, dict) else None
    return _number(held, 1.0, SCALE_RANGE)


def offset(segment):
    """(x, y): how far `segment`'s middle is moved, in percent of the
    picture's width and height, right and down."""
    held = segment.get('offset') if isinstance(segment, dict) else None
    held = held if isinstance(held, dict) else {}
    return tuple(_number(held.get(axis), 0.0, OFFSET_RANGE) for axis in ('x', 'y'))


def moved(segment):
    """Whether `segment` is moved, sized or turned from where and how its
    place and style draw it, at its base or by keys: what the preview
    shows the picture it is drawn on for."""
    return offset(segment) != (0.0, 0.0) or scale(segment) != 1.0 \
        or any(keyframes.animates(segment, path) for path in (X, Y, SCALE))


def store(segment, key, value):
    """Set `segment`'s opacity, scale or offset on one axis (`key`, one of
    OPACITY, SCALE, X, Y), kept only when it is not what it is when it says
    none."""
    limits, default = _OWN[key]
    value = round(_number(value, default, limits), 4)
    if key in (X, Y):
        held = segment.get('offset') if isinstance(segment.get('offset'), dict) else {}
        held = {axis: amount for axis, amount in held.items() if axis in ('x', 'y')}
        axis = key.split('.')[1]
        if abs(value - default) < 1e-9:
            held.pop(axis, None)
        else:
            held[axis] = value
        if held:
            segment['offset'] = held
        else:
            segment.pop('offset', None)
        return segment
    if abs(value - default) < 1e-9:
        segment.pop(key, None)
    else:
        segment[key] = value
    return segment


def drawn(segment):
    """{'opacity', 'scale', 'x', 'y'} as the renderer draws `segment` (as it
    stands at a moment: keyframes.resolved), or None when it is drawn as
    its place and style draw it."""
    x, y = offset(segment)
    found = {'opacity': opacity(segment), 'scale': scale(segment), 'x': x, 'y': y}
    return None if found == {'opacity': 1.0, 'scale': 1.0, 'x': 0.0, 'y': 0.0} else found


def animates(segment):
    """Whether any of them has keys."""
    return any(keyframes.animates(segment, path) for path in PATHS)


def drop_keys(segment, paths=PATHS):
    """The keys of `paths` taken away; other keys stay."""
    animation = keyframes.of(segment)
    if not animation or not any(path in animation for path in paths):
        return segment
    for path in paths:
        if animation and path in animation:
            animation = keyframes.remove_track(animation, path)
    keyframes.store(segment, animation)
    return segment


# -- Fades ------------------------------------------------------------------------
#
# A fade is opacity keys: from nothing at the cue's start up to how opaque it
# is (fade in), and down to nothing at its end (fade out), the fade-out's
# keys counted back from the end so it stays at the end when the cue is made
# longer or shorter. Keys of the cue's own inside a fade's span give way to it.

FADE_IN, FADE_OUT, FADE_BOTH = 'in', 'out', 'both'
FADE_SECONDS = 0.5


def fade(cue, which, seconds=FADE_SECONDS, base=None):
    """`cue` (a subtitle or a video element) fading in, out or both
    (`which`) over `seconds`, at most half the cue each for both, all of it
    for one; `base`, how opaque it is between (what the opacity is there
    now when not given). Returns the cue."""
    duration = keyframes._duration(cue)
    if duration <= 0:
        return cue
    ins, outs = which in (FADE_IN, FADE_BOTH), which in (FADE_OUT, FADE_BOTH)
    seconds = max(0.0, min(float(seconds), duration / 2.0 if ins and outs else duration))
    if seconds <= 0:
        return cue

    def held(at):
        if base is not None:
            return _number(base, 1.0, OPACITY_RANGE)
        found = keyframes.value_at(cue, OPACITY, at)
        found = _number(found if found is not None else opacity(cue), 1.0, OPACITY_RANGE)
        # Already faded out there: fade to fully opaque instead.
        return found if found > 0.01 else 1.0

    level_in, level_out = held(seconds), held(duration - seconds)
    animation = keyframes.of(cue)
    for key in list((animation or {}).get(OPACITY, [])):
        at = keyframes.key_time(key, duration)
        if (ins and at < seconds - keyframes.EPSILON) or (outs and at > duration - seconds + keyframes.EPSILON):
            animation = keyframes.remove_key(animation, OPACITY, key['t'], from_end=key.get('from') == keyframes.FROM_END)
    if ins:
        animation = keyframes.set_key(animation, OPACITY, 0.0, 0.0)
        animation = keyframes.set_key(animation, OPACITY, seconds, level_in)
    if outs:
        animation = keyframes.set_key(animation, OPACITY, seconds, level_out, from_end=True)
        animation = keyframes.set_key(animation, OPACITY, 0.0, 0.0, from_end=True)
    keyframes.store(cue, animation)
    return cue


def offset_moves(segment):
    """Whether its offset has keys."""
    return any(keyframes.animates(segment, path) for path in (X, Y))


def set_offset(segment, x, y, into):
    """`segment` moved to (x, y) with the playhead `into` seconds from its
    start: a key there for an axis that moves (only one that changed), its
    base value for one that does not."""
    for path, value in ((X, x), (Y, y)):
        if keyframes.animates(segment, path):
            if abs(float(value) - float(keyframes.value_at(segment, path, into) or 0.0)) > 1e-6:
                keyframes.edit_value(segment, path, into, float(value))
        else:
            store(segment, path, value)
    return segment


def picture_frame(segment, middle, aspect):
    """The picture as `segment` (as it stands at a moment) is drawn on it:
    its four corners, clockwise from the top left, in fractions of the
    picture, once its offset, scale and turn are put on the picture about
    the subtitle's middle (`middle`, fractions, where the subtitle is drawn,
    moved). None when the subtitle is neither moved nor sized, where the
    picture it is drawn on is the picture itself.

    `aspect` is the picture's width over its height, for the turn."""
    x, y = offset(segment)
    size = scale(segment)
    if (x, y) == (0.0, 0.0) and size == 1.0:
        return None
    turn = math.radians(_number(keyframes.get_path(segment, ROTATION), 0.0, (-1e9, 1e9)))
    cos, sin = math.cos(turn), math.sin(turn)
    # In units of the picture's height, so a turn keeps its angles.
    mx, my = middle[0] * aspect, middle[1]
    ax, ay = mx - x / 100 * aspect, my - y / 100
    corners = []
    for px, py in ((0.0, 0.0), (aspect, 0.0), (aspect, 1.0), (0.0, 1.0)):
        dx, dy = (px - ax) * size, (py - ay) * size
        # Counter-clockwise on a screen whose y runs down.
        corners.append(((mx + dx * cos + dy * sin) / aspect, my - dx * sin + dy * cos))
    return corners
