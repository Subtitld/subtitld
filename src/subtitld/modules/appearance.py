"""How a subtitle is drawn as a whole, beyond where it sits: how opaque it
is, how big, and how it is turned.

    {'start': 12.0, 'end': 15.0, 'text': '...',
     'opacity': 0.5,                       # 0 to 1; 1 when it says none
     'scale': 1.5,                         # times its size; 1 when it says none
     'position': {'rotate': {'z': 45}}}    # degrees, counter-clockwise

Opacity and scale are the subtitle's own fields, kept only when they are
not 1, so a subtitle that never fades or grows looks as it always did. The
turn is position's (modules.position): degrees about the z axis,
counter-clockwise as USF and ASS count them.

Each may move (modules.keyframes), with keys of its own under these paths,
and so be driven by a motion track (modules.tracking). A scale is drawn
about the subtitle's middle, as is a turn.

Pure Python, standard library only, with nothing from Qt.
"""

import math

from subtitld.modules import keyframes

OPACITY = 'opacity'
SCALE = 'scale'
ROTATION = 'position.rotate.z'
PATHS = (OPACITY, SCALE, ROTATION)

OPACITY_RANGE = (0.0, 1.0)
SCALE_RANGE = (0.05, 10.0)

# A video element's opacity is this one too (modules.video_layer_place).
keyframes.register(OPACITY, keyframes.NUMBER, cues=('subtitle', 'video'), clamp=OPACITY_RANGE,
                   label='formatting.position_opacity', default=1.0)
keyframes.register(SCALE, keyframes.NUMBER, cues=('subtitle',), clamp=SCALE_RANGE,
                   label='formatting.position_scale', default=1.0)
keyframes.register(ROTATION, keyframes.ANGLE, cues=('subtitle',), label='formatting.position_rotation', default=0.0)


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


def store(segment, key, value):
    """Set `segment`'s opacity or scale (`key`), kept only when not 1."""
    limits = OPACITY_RANGE if key == OPACITY else SCALE_RANGE
    value = round(_number(value, 1.0, limits), 4)
    if abs(value - 1.0) < 1e-9:
        segment.pop(key, None)
    else:
        segment[key] = value
    return segment


def drawn(segment):
    """{'opacity', 'scale'} as the renderer draws `segment` (as it stands at
    a moment: keyframes.resolved), or None when both are 1."""
    found = {'opacity': opacity(segment), 'scale': scale(segment)}
    return None if found == {'opacity': 1.0, 'scale': 1.0} else found


def animates(segment):
    """Whether any of the three has keys."""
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
