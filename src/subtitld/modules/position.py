"""Where a subtitle sits, beyond the nine places.

USF says it with a <position>: an alignment, a horizontal and a vertical
margin, what those are measured against, and rotations about the three
axes. Subtitld already keeps the alignment — the nine places, 7 8 9 across
the top to 1 2 3 across the bottom — as an {\\anN} code at the start of the
text (modules.markup), where every format reads it from. The rest is a
subtitle's 'position':

    {'h': '10%', 'v': '20%', 'relative_to': 'video',
     'rotate': {'x': 0, 'y': 0, 'z': 45}}

Every key is optional and a subtitle with nothing to say has no 'position'
at all, so a file, a project and a wire message that never place a subtitle
precisely look exactly as they did before this existed.

A margin is the distance from the edge the text is aligned to: a subtitle
at the bottom with a vertical margin of 20% sits a fifth of the picture up
from the bottom. Against a middle alignment it moves the text from the
middle. It is written as USF writes it, a number for pixels of a 1080-tall
picture or a number with "%" for part of it, so a file read and written
again says what it said.

`relative_to` is 'video' or 'window', USF's two. Subtitld draws subtitles
on the picture, where the two are the same thing; the value is kept so a
file that says 'window' still says it after a round trip.

Rotations are degrees, counter-clockwise about each axis, as USF and ASS
both count them.

The margins may move (modules.keyframes): each has keys of its own, under
the paths 'position.h' and 'position.v', so a subtitle can slide in and
out. What 'position' holds is then the base place, what a format with no
animation writes; at(segment, into) is where it stands at a moment.
Changing the nine-place alignment takes the margins' keys away with the
margins, as they would be counted from another edge.

The rotation in the picture's plane (about z, the one Subtitld offers) may
turn as well, under the path 'position.rotate.z': an angle, so 0 to 720
turns twice round. Its keys are not the alignment's, and stay when the
alignment changes.

A subtitle written down the picture, in columns, as Japanese and Chinese
may be, says so as its 'writing': 'vertical-rl', columns from the right,
or 'vertical-lr', from the left, as CSS names them (TTML's tts:writingMode
tbrl and tblr, WebVTT's vertical:rl and lr). Its keypad still says where
it sits on the picture — a column against the right edge is a 6 — so every
format and the preview place it as they place any other; a subtitle
written across has no 'writing'.
"""

import re
from typing import NamedTuple

from subtitld.modules import keyframes
# Opacity, scale and the turn may move too: registered with position, which
# every place that draws or keys a subtitle reads.
from subtitld.modules import appearance  # noqa: F401

AXES = ('x', 'y', 'z')
RELATIVE_TO = ('video', 'window')
WRITING_MODES = ('vertical-rl', 'vertical-lr')

_LENGTH = re.compile(r'^\s*(-?\d+(?:\.\d+)?)\s*(%?)\s*$')

# The keyframe paths of the margins, each a length with keys of its own; a
# title's margins (modules.title_themes) move as a subtitle's do.
MARGIN_PATHS = {'h': 'position.h', 'v': 'position.v'}
keyframes.register(MARGIN_PATHS['h'], keyframes.LENGTH, cues=('subtitle', 'title'), label='formatting.position_horizontal')
keyframes.register(MARGIN_PATHS['v'], keyframes.LENGTH, cues=('subtitle', 'title'), label='formatting.position_vertical')
# The keyframe path of the rotation in the picture's plane.
ROTATION_PATH = 'position.rotate.z'
keyframes.register(ROTATION_PATH, keyframes.ANGLE, cues=('subtitle',), label='formatting.position_rotation', default=0.0)

# The picture a pixel margin is counted in: the stage the renderer draws on
# and the lengths a style's settings are written in.
PICTURE_HEIGHT = 1080.0


class Place(NamedTuple):
    """A subtitle's position, with '' and 0 for what it does not say."""

    h: str = ''
    v: str = ''
    relative_to: str = ''
    rotate: tuple = (0.0, 0.0, 0.0)          # degrees about x, y and z

    def any(self):
        return self != NOWHERE

    def turned(self):
        return any(self.rotate)


NOWHERE = Place()


def length(value):
    """(number, unit) for a margin as USF writes it, unit '%' or 'px';
    None when it is not a length."""
    found = _LENGTH.match(str(value or ''))
    if not found:
        return None
    return float(found.group(1)), ('%' if found.group(2) else 'px')


def as_percent(value, picture=None):
    """A margin as a percentage of the picture, or None.

    `picture` is how many pixels the picture measures along that axis, for
    a margin written in pixels; without it a pixel margin is taken against
    a 1080-tall picture, which is what a style's lengths are written in.
    """
    found = length(value)
    if found is None:
        return None
    amount, unit = found
    if unit == '%':
        return amount
    return amount * 100.0 / float(picture or PICTURE_HEIGHT)


def _rotation(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def of(segment):
    """The Place a subtitle holds; NOWHERE when it holds none."""
    held = segment.get('position') if isinstance(segment, dict) else None
    if not isinstance(held, dict):
        return NOWHERE
    turns = held.get('rotate') if isinstance(held.get('rotate'), dict) else {}
    relative = str(held.get('relative_to') or '').strip().lower()
    return Place(
        h=str(held.get('h') or '').strip() if length(held.get('h')) else '',
        v=str(held.get('v') or '').strip() if length(held.get('v')) else '',
        relative_to=relative if relative in RELATIVE_TO else '',
        rotate=tuple(_rotation(turns.get(axis)) for axis in AXES))


def writing(segment):
    """One of WRITING_MODES for a subtitle written down the picture, '' for
    one written across."""
    held = segment.get('writing') if isinstance(segment, dict) else None
    return held if held in WRITING_MODES else ''


def store(segment, place):
    """Put `place` on a subtitle, or take its 'position' away when the
    place says nothing. Returns the subtitle."""
    held = {}
    if place.h:
        held['h'] = place.h
    if place.v:
        held['v'] = place.v
    if place.relative_to in RELATIVE_TO:
        held['relative_to'] = place.relative_to
    if place.turned():
        held['rotate'] = {axis: turn for axis, turn in zip(AXES, place.rotate) if turn}
    if held:
        segment['position'] = held
    else:
        segment.pop('position', None)
    return segment


def from_usf(attributes):
    """The Place a USF <position> or <text> gives, by its attribute names."""
    def attribute(name):
        value = attributes.get(name)
        return '' if value is None else str(value)

    margins = {}
    for key, name in (('h', 'horizontal-margin'), ('v', 'vertical-margin')):
        margins[key] = attribute(name).strip() if length(attribute(name)) else ''
    relative = attribute('relative-to').strip().lower()
    return Place(
        h=margins['h'], v=margins['v'],
        relative_to=relative if relative in RELATIVE_TO else '',
        rotate=tuple(_rotation(attributes.get(f'rotate-{axis}')) for axis in AXES))


def to_usf(place):
    """{attribute: value} for a USF <position>, without the alignment,
    which the text's own code says."""
    attributes = {}
    if place.h:
        attributes['horizontal-margin'] = place.h
    if place.v:
        attributes['vertical-margin'] = place.v
    if place.relative_to in RELATIVE_TO:
        # USF writes them capitalised, as its examples do.
        attributes['relative-to'] = place.relative_to.capitalize()
    for axis, turn in zip(AXES, place.rotate):
        if turn:
            attributes[f'rotate-{axis}'] = _number(turn)
    return attributes


def _number(value):
    """A number as a file writes it: 45, not 45.0."""
    return str(int(value)) if float(value).is_integer() else str(float(value))


# -- Placing by hand ---------------------------------------------------------
#
# The preview moves a subtitle by dragging it, and the formatting bar sets
# its margins as numbers. Both work in percentages of the picture: of its
# width across, of its height up and down, as the renderer draws them.

def _column(keypad):
    """0 left, 1 centre, 2 right."""
    return (keypad - 1) % 3


def _row(keypad):
    """0 bottom, 1 middle, 2 top."""
    return (keypad - 1) // 3


def margins(place, keypad, safe=(0.1, 0.1)):
    """(across, up-or-down) percentages a subtitle at `keypad` sits by: its
    own margins, else where the title-safe area (`safe`, fractions of the
    width and height) puts it — 0 for a centred axis, which the safe area
    does not move."""
    across = as_percent(place.h)
    if across is None:
        across = 0.0 if _column(keypad) == 1 else safe[0] * 100
    down = as_percent(place.v)
    if down is None:
        down = 0.0 if _row(keypad) == 1 else safe[1] * 100
    return across, down


def percent(value):
    """A margin as a file writes it: '12.5%', '0%'."""
    value = round(float(value), 1)
    return _number(0.0 if value == 0 else value) + '%'


def dragged(place, keypad, dx, dy, safe=(0.1, 0.1)):
    """`place` moved by `dx` and `dy` (fractions of the picture's width and
    height, right and down) for a subtitle at `keypad`: the margin on each
    axis it moved along, from the edge it is aligned to, kept on the
    picture."""
    across, down = margins(place, keypad, safe)
    h, v = place.h, place.v
    if dx:
        column = _column(keypad)
        across += dx * 100 * (-1 if column == 2 else 1)
        h = percent(max(-50.0, min(50.0, across)) if column == 1 else max(0.0, min(100.0, across)))
    if dy:
        row = _row(keypad)
        down += dy * 100 * (-1 if row == 0 else 1)
        v = percent(max(-50.0, min(50.0, down)) if row == 1 else max(0.0, min(100.0, down)))
    return place._replace(h=h, v=v)


def safe_area():
    """The title-safe area the preview places subtitles by, as the settings
    have it: fractions of the width and height."""
    from subtitld.modules import session
    player = session.CONFIG.get('videoplayer') or {}
    return player.get('safe_margin_title_x', 10) / 100, player.get('safe_margin_title_y', 10) / 100


def exported(segment, keypad):
    """The Place a subtitle at `keypad` is written with in a format that has
    margins and no x and y: its margins with its offset (modules.appearance)
    added, as near as a margin on the picture gets. A subtitle not moved has
    its own margins, as they are."""
    x, y = appearance.offset(segment)
    place = of(segment)
    return dragged(place, keypad, x / 100, y / 100, safe_area()) if x or y else place


# -- Margins that move -------------------------------------------------------

def at(segment, into):
    """The Place a subtitle stands at `into` seconds from its start: its
    margins worked out from their keys, if they move."""
    if not keyframes.animates(segment):
        return of(segment)
    return of(keyframes.resolved(segment, into))


def moves(segment):
    """Whether a subtitle's margins have keys."""
    return any(keyframes.animates(segment, path) for path in MARGIN_PATHS.values())


def turns(segment):
    """Whether a subtitle's rotation has keys."""
    return keyframes.animates(segment, ROTATION_PATH)


def drop_rotation_keys(segment):
    """The keys of a subtitle's rotation taken away; other keys stay."""
    animation = keyframes.of(segment)
    if animation and ROTATION_PATH in animation:
        keyframes.store(segment, keyframes.remove_track(animation, ROTATION_PATH))
    return segment


def set_rotation(segment, degrees, into):
    """A subtitle's rotation set to `degrees` with the playhead `into`
    seconds from its start: a key there when it turns (only if it changed),
    its base rotation when it does not."""
    if turns(segment):
        if abs(float(degrees) - at(segment, into).rotate[2]) > 1e-6:
            keyframes.edit_value(segment, ROTATION_PATH, into, float(degrees))
        return segment
    base = of(segment)
    store(segment, base._replace(rotate=base.rotate[:2] + (float(degrees),)))
    return segment


def drop_margin_keys(segment):
    """The keys of a subtitle's margins taken away; other keys stay."""
    animation = keyframes.of(segment)
    if not animation:
        return segment
    for path in MARGIN_PATHS.values():
        if path in (animation or {}):
            animation = keyframes.remove_track(animation, path)
    keyframes.store(segment, animation)
    return segment


def set_margins(segment, place, into):
    """A subtitle's margins set to `place`'s with the playhead `into` seconds
    from its start: a key there for a margin that moves (only one that
    changed), its base value for one that does not. The rest of `place`
    (relative_to, rotation) is the base's; a rotation that turns keeps its
    own base, as `place` holds where it has turned to."""
    now = at(segment, into)
    base = of(segment)
    for axis, path in MARGIN_PATHS.items():
        value = getattr(place, axis)
        if keyframes.animates(segment, path):
            if value and value != getattr(now, axis):
                keyframes.edit_value(segment, path, into, value)
        else:
            base = base._replace(**{axis: value})
    store(segment, base._replace(relative_to=place.relative_to,
                                 rotate=base.rotate if turns(segment) else place.rotate))
    return segment
