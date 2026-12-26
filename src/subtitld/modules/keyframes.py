"""Keyframes: values that change over a cue's time.

A cue that animates something holds an `animation` dict: one track per
animated property, named by the property's path in the cue, each track a
list of keys.

    {'start': 12.0, 'end': 15.0, 'text': '...',
     'position': {'h': '10%', 'v': '8%'},
     'animation': {
         'position.v': [
             {'t': 0.0, 'value': '-20%', 'ease': 'ease-out'},
             {'t': 0.4, 'value': '8%'}],
         'region': [
             {'t': 0.0, 'value': {'x': 0.1, 'y': 0.8, 'w': 0.3, 'h': 0.1},
              'out': {'x': 0.2, 'y': -0.3}},
             {'t': 2.0, 'value': {'x': 0.5, 'y': 0.7, 'w': 0.3, 'h': 0.1}}]}}

A key says:

    t        seconds, counted from the cue's start; with 'from': 'end',
             counted back from its end, so a slide-out stays the last
             half second however long the cue is. Moving the cue moves its
             keys; making it longer or shorter moves only those counted
             from the end. A key that falls past the end is kept and still
             shapes the motion toward it, it is only never reached.
    value    the property's value there, of the property's type (TYPES).
    ease     how the value travels from this key to the next (EASES):
             'linear' when it says none.
    out, in  handles for a point or a rect: the path leaves this key toward
             its point plus 'out', and reaches it from its point plus 'in',
             so a point can travel along a curve and not only in a line.
    hout, hin
             handles of a number, an angle or a length in time and value,
             as a graph editor draws them ({'t': seconds, 'v': amount};
             a length's amount in percent of the picture): with the ease
             'free', the value travels from this key to the next along the
             bezier from this key, toward it plus this key's 'hout', from
             the next key plus its 'hin', to the next key. Unlike a CSS
             ease, which is scaled between the two keys' values, they can
             make a value wander between two keys that hold the same one.
             'hout' goes forward in time and 'hin' back, never past the
             other key; one not said is a third of the way, level.

Before the first key the property holds the first key's value, after the
last the last key's; a track of one key is a constant. The property's own
field on the cue ('position.v' above) is its base value: what a cue that
does not animate it holds, what a format with no animation writes.

A cue with nothing animated has no 'animation' at all, so files, projects
and wire messages of cues that never animate look exactly as they did
before this existed.

What a path may hold, and so how it is worked out between keys, is said by
registering it (`register`): the places that animate something register
their properties once. A path nobody registered (a newer app's) is kept
as it came, but not worked out.

Pure Python, standard library only, with nothing from Qt: the preview, the
export, the command line and video layer renders all ask it for a cue as it
stands at a time (`resolved`), and none of them needs to know about keys.
"""

from collections import OrderedDict
import copy
import threading
import math
import re
from typing import NamedTuple

# -- Value types ---------------------------------------------------------------

NUMBER = 'number'        # 0.5
ANGLE = 'angle'          # degrees, no wrapping: 0 to 720 turns twice
LENGTH = 'length'        # '10%' of the picture, or '24' pixels of a 1080-tall one
POINT = 'point'          # {'x', 'y'}, fractions of the picture
RECT = 'rect'            # {'x', 'y', 'w', 'h'}, fractions of the picture
COLOR = 'color'          # '#aarrggbb'
DISCRETE = 'discrete'    # anything else: holds until the next key
TYPES = (NUMBER, ANGLE, LENGTH, POINT, RECT, COLOR, DISCRETE)

# The picture a length in pixels is counted in, as modules.position counts it.
PICTURE_HEIGHT = 1080.0
# Width over height of the picture a motion path is measured on, when the
# caller does not say: an even speed along a curve is even on the screen,
# where a fraction of the width is longer than one of the height.
ASPECT = 16 / 9

FROM_START = 'start'
FROM_END = 'end'

_COORDS = {POINT: ('x', 'y'), RECT: ('x', 'y', 'w', 'h')}
_SCALAR = (NUMBER, ANGLE, LENGTH)       # the types with handles in time and value
_LENGTH = re.compile(r'^\s*(-?\d+(?:\.\d+)?)\s*(%?)\s*$')
_COLOR = re.compile(r'^#([0-9a-fA-F]{6}|[0-9a-fA-F]{8})$')
# Times closer than this are the same time.
EPSILON = 1e-6


# -- Registry ------------------------------------------------------------------

class Property(NamedTuple):
    path: str
    type: str
    cues: tuple = ()          # the cue kinds that may animate it; () for any
    clamp: tuple = None       # (lowest, highest) a number may reach
    label: str = ''
    default: object = None    # what a cue that does not say it holds


_REGISTRY = {}
# Paths with a '*' for a part of their own (a shape's number, say), each
# standing for every path that has anything there: 'shapes.*.*.color'.
WILDCARD = '*'
_PATTERNS = {}


def register(path, type, cues=(), clamp=None, label='', default=None):
    """Say that `path` may be animated and holds values of `type`, and
    `default` where a cue does not say it. Registering a path again
    replaces what it said. A part of `path` that is WILDCARD stands for any
    one part: the path is a pattern, which `registered` matches the paths
    of cues against, and which `properties` does not list (it is not a
    property a cue can be offered, only a family of them)."""
    if type not in TYPES:
        raise ValueError(f'unknown keyframe type {type!r}')
    if not path or any(not part for part in str(path).split('.')):
        raise ValueError(f'bad property path {path!r}')
    found = Property(str(path), type, tuple(cues or ()), tuple(clamp) if clamp else None, label, default)
    (_PATTERNS if WILDCARD in found.path.split('.') else _REGISTRY)[found.path] = found
    return found


def unregister(path):
    _REGISTRY.pop(path, None)
    _PATTERNS.pop(path, None)


def _matches(pattern, path):
    wanted, parts = pattern.split('.'), path.split('.')
    return len(wanted) == len(parts) and all(want == WILDCARD or want == part for want, part in zip(wanted, parts))


def registered(path):
    """The Property `path` was registered as, or None: its own, else that of
    the first pattern it matches (with `path` as its path)."""
    found = _REGISTRY.get(path)
    if found is not None or not isinstance(path, str):
        return found
    for pattern, family in _PATTERNS.items():
        if _matches(pattern, path):
            return family._replace(path=path)
    return None


def properties(cue_kind=None):
    """The registered properties, those a cue of `cue_kind` may animate when
    given, in the order they were registered (patterns aside)."""
    return [found for found in _REGISTRY.values()
            if cue_kind is None or not found.cues or cue_kind in found.cues]


# -- Easing --------------------------------------------------------------------
#
# CSS's timing functions, so what Python works out and what a browser would
# draw agree. An ease takes the progress between two keys (0 to 1) and
# gives the share of the way the value has gone, which a bezier may take
# past 0 or 1 for a bounce.

LINEAR = 'linear'
HOLD = 'hold'
FREE = 'free'           # the handles of the two keys shape it (hout, hin)
_NAMED_BEZIERS = {
    'ease': (0.25, 0.1, 0.25, 1.0),
    'ease-in': (0.42, 0.0, 1.0, 1.0),
    'ease-out': (0.0, 0.0, 0.58, 1.0),
    'ease-in-out': (0.42, 0.0, 0.58, 1.0),
}
_NAMED_STEPS = {'step-start': (1, 'jump-start'), 'step-end': (1, 'jump-end')}
STEP_POSITIONS = ('jump-start', 'jump-end', 'jump-none', 'jump-both', 'start', 'end')
EASES = (LINEAR, HOLD, FREE) + tuple(_NAMED_BEZIERS) + tuple(_NAMED_STEPS)   # and cubic-bezier(...), steps(...)

_NUMBER = r'\s*(-?\d*\.?\d+(?:[eE][-+]?\d+)?)\s*'
_BEZIER = re.compile(r'^cubic-bezier\(' + ','.join([_NUMBER] * 4) + r'\)$')
_STEPS = re.compile(r'^steps\(\s*(\d+)\s*(?:,\s*([a-z-]+)\s*)?\)$')


def _coordinate(u, a, b):
    """One coordinate of a unit cubic bezier (0 to 1, control points a, b) at
    its parameter u."""
    return ((1 - 3 * b + 3 * a) * u + (3 * b - 6 * a)) * u * u + 3 * a * u


def _solve(x, x1, x2):
    """The parameter at which a unit bezier with controls x1, x2 reaches x."""
    def slope(u):
        return 3 * (1 - 3 * x2 + 3 * x1) * u * u + 2 * (3 * x2 - 6 * x1) * u + 3 * x1

    u = x
    for _ in range(8):                          # Newton, quick where it holds
        error = _coordinate(u, x1, x2) - x
        if abs(error) < 1e-9:
            return u
        d = slope(u)
        if abs(d) < 1e-6:
            break
        u -= error / d
    low, high = 0.0, 1.0                        # bisection, where it does not
    u = x
    for _ in range(80):
        value = _coordinate(u, x1, x2)
        if abs(value - x) < 1e-9:
            return u
        if value < x:
            low = u
        else:
            high = u
        u = (low + high) / 2
    return u


def _bezier(x1, y1, x2, y2):
    """CSS's cubic-bezier(x1, y1, x2, y2) as a function of progress."""
    def ease(progress):
        if progress <= 0:
            return 0.0
        if progress >= 1:
            return 1.0
        return _coordinate(_solve(progress, x1, x2), y1, y2)
    return ease


def _steps(count, position):
    """CSS's steps(count, position) as a function of progress."""
    if position == 'start':
        position = 'jump-start'
    elif position == 'end':
        position = 'jump-end'
    jumps = count + 1 if position == 'jump-both' else count - 1 if position == 'jump-none' else count

    def ease(progress):
        step = math.floor(progress * count)
        if position in ('jump-start', 'jump-both'):
            step += 1
        if progress >= 0 and step < 0:
            step = 0
        if progress <= 1 and step > jumps:
            step = jumps
        return step / jumps
    return ease


def _linear(progress):
    return min(max(progress, 0.0), 1.0)


def _hold(progress):
    return 1.0 if progress >= 1 else 0.0


def clean_ease(text):
    """`text` as an ease is written, or '' when it is none (or 'linear',
    which a key need not say)."""
    if not isinstance(text, str):
        return ''
    text = re.sub(r'\s+', ' ', text.strip().lower())
    if text in EASES:
        return '' if text == LINEAR else text
    found = _BEZIER.match(text)
    if found:
        x1, y1, x2, y2 = (float(value) for value in found.groups())
        if 0 <= x1 <= 1 and 0 <= x2 <= 1:
            return f'cubic-bezier({_number(x1)}, {_number(y1)}, {_number(x2)}, {_number(y2)})'
        return ''
    found = _STEPS.match(text)
    if found:
        count, place = int(found.group(1)), found.group(2) or 'jump-end'
        if place in STEP_POSITIONS and count >= (2 if place == 'jump-none' else 1):
            return f'steps({count}, {place})' if place != 'jump-end' else f'steps({count})'
    return ''


def ease_function(text):
    """The function an ease names; linear for one it does not."""
    text = clean_ease(text)
    if not text:
        return _linear
    if text == HOLD:
        return _hold
    if text == FREE:
        return _linear              # its handles shape it, where a type has them
    if text in _NAMED_BEZIERS:
        return _bezier(*_NAMED_BEZIERS[text])
    if text in _NAMED_STEPS:
        return _steps(*_NAMED_STEPS[text])
    found = _BEZIER.match(text)
    if found:
        return _bezier(*(float(value) for value in found.groups()))
    found = _STEPS.match(text)
    return _steps(int(found.group(1)), found.group(2) or 'jump-end')


# -- Values --------------------------------------------------------------------

def _number(value):
    """A number as a file writes it: 45, not 45.0, and no float dust."""
    value = round(float(value), 6)
    if value == 0:
        value = 0.0
    return str(int(value)) if value.is_integer() else repr(value)


def _finite(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _length(value):
    """(number, '%' or 'px') of a length, or None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return (float(value), 'px') if math.isfinite(value) else None
    found = _LENGTH.match(value) if isinstance(value, str) else None
    if not found:
        return None
    return float(found.group(1)), ('%' if found.group(2) else 'px')


def _write_length(amount, unit):
    return _number(amount) + ('%' if unit == '%' else '')


def _rgba(text):
    """(a, r, g, b) of '#aarrggbb' or '#rrggbb', 0 to 255."""
    digits = text[1:]
    if len(digits) == 6:
        digits = 'ff' + digits
    return tuple(int(digits[index:index + 2], 16) for index in range(0, 8, 2))


def _write_color(channels):
    return '#' + ''.join(f'{min(max(int(round(channel)), 0), 255):02x}' for channel in channels)


def clean_value(kind, value):
    """`value` as a property of type `kind` holds it, or None when it cannot
    be one."""
    if kind in (NUMBER, ANGLE):
        if isinstance(value, bool):
            return None
        found = _finite(value)
        return None if found is None else (int(found) if found.is_integer() else found)
    if kind == LENGTH:
        found = _length(value)
        return None if found is None else _write_length(*found)
    if kind in _COORDS:
        if not isinstance(value, dict):
            return None
        held = {}
        for coordinate in _COORDS[kind]:
            found = _finite(value.get(coordinate)) if not isinstance(value.get(coordinate), bool) else None
            if found is None:
                return None
            held[coordinate] = round(found, 6)
        return held
    if kind == COLOR:
        if not isinstance(value, str) or not _COLOR.match(value.strip()):
            return None
        return _write_color(_rgba(value.strip()))
    return copy.deepcopy(value)


def _blend(kind, a, b, share):
    """The value `share` of the way from `a` to `b` (both clean)."""
    if kind == DISCRETE:
        return copy.deepcopy(b if share >= 1 else a)
    if kind in (NUMBER, ANGLE):
        found = a + (b - a) * share
        return round(found, 6)
    if kind == LENGTH:
        (x, unit_a), (y, unit_b) = _length(a), _length(b)
        if unit_a == unit_b:
            return _write_length(x + (y - x) * share, unit_a)
        x, y = (amount * 100.0 / PICTURE_HEIGHT if unit == 'px' else amount
                for amount, unit in ((x, unit_a), (y, unit_b)))
        return _write_length(x + (y - x) * share, '%')
    if kind in _COORDS:
        return {coordinate: round(a[coordinate] + (b[coordinate] - a[coordinate]) * share, 6)
                for coordinate in _COORDS[kind]}
    if kind == COLOR:
        # Premultiplied, so a colour fading to transparent does not pass
        # through the transparent end's colour on the way.
        first, second = _rgba(a), _rgba(b)
        alpha = first[0] + (second[0] - first[0]) * share
        if alpha <= 0:
            return _write_color((0, 0, 0, 0))
        channels = [alpha]
        for index in (1, 2, 3):
            first_p, second_p = first[index] * first[0], second[index] * second[0]
            channels.append((first_p + (second_p - first_p) * share) / alpha)
        return _write_color(channels)
    return copy.deepcopy(b if share >= 1 else a)


def _clamped(found, value):
    if found.clamp and found.type in (NUMBER, ANGLE) and isinstance(value, (int, float)):
        low, high = found.clamp
        return min(max(value, low), high)
    return value


# -- Motion paths --------------------------------------------------------------

def _handle(value):
    """{'x', 'y'} of a handle, or None for none (or one of no length)."""
    if not isinstance(value, dict):
        return None
    x, y = _finite(value.get('x')), _finite(value.get('y'))
    if x is None or y is None or (not x and not y):
        return None
    return {'x': round(x, 6), 'y': round(y, 6)}


def _time_handle(value, sign):
    """{'t', 'v'} of a handle in time and value, its time forward (`sign` 1)
    or back (-1), or None for none."""
    if not isinstance(value, dict):
        return None
    t, v = _finite(value.get('t')), _finite(value.get('v'))
    if t is None or v is None:
        return None
    t = max(t, 0.0) if sign > 0 else min(t, 0.0)
    return {'t': round(t, 6), 'v': round(v, 6)}


def scalar(kind, value):
    """A number, angle or length as one number: a length in percent of the
    picture (pixels of a 1080-tall one). None for anything else."""
    if kind == LENGTH:
        found = _length(value)
        if found is None:
            return None
        amount, unit = found
        return amount * 100.0 / PICTURE_HEIGHT if unit == 'px' else amount
    if kind in (NUMBER, ANGLE) and isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def from_scalar(kind, amount, like=()):
    """`amount` as a value of `kind`, scalar() turned round: a length in
    percent, or in pixels when every value in `like` is in pixels."""
    if kind == LENGTH:
        units = [(_length(value) or (0, '%'))[1] for value in like]
        if units and all(unit == 'px' for unit in units):
            return _write_length(round(amount * PICTURE_HEIGHT / 100.0, 4), 'px')
        return _write_length(round(amount, 4), '%')
    return round(amount, 6)


def free_controls(kind, first, second, first_time, second_time):
    """The four points (seconds, scalar) of the bezier a free ease draws
    from `first` (at `first_time`) to `second`: its handles kept inside the
    span, as the curve must go forward in time."""
    span = max(second_time - first_time, EPSILON)
    a, b = scalar(kind, first['value']), scalar(kind, second['value'])
    out = first.get('hout') or {'t': span / 3.0, 'v': 0.0}
    into = second.get('hin') or {'t': -span / 3.0, 'v': 0.0}
    out_t = min(max(out['t'], 0.0), span)
    in_t = min(max(into['t'], -span), 0.0)
    return ((first_time, a), (first_time + out_t, a + out['v']),
            (second_time + in_t, b + into['v']), (second_time, b))


def _free_at(points, at):
    """The value of the bezier `points` (seconds, scalar) at `at` seconds."""
    (t0, v0), (t1, v1), (t2, v2), (t3, v3) = points
    span = t3 - t0
    if span <= EPSILON:
        return v3
    u = _solve((at - t0) / span, (t1 - t0) / span, (t2 - t0) / span)
    w = 1 - u
    return w * w * w * v0 + 3 * w * w * u * v1 + 3 * w * u * u * v2 + u * u * u * v3


def css_handles(kind, first, second, first_time, second_time):
    """(first's 'hout', second's 'hin') that draw the curve `first`'s ease
    draws now, for a graph editor turning it into a free one; level thirds
    for an ease no bezier draws (a hold, steps)."""
    span = second_time - first_time
    a, b = scalar(kind, first['value']), scalar(kind, second['value'])
    ease = clean_ease(first.get('ease'))
    if ease == FREE:
        points = free_controls(kind, first, second, first_time, second_time)
        return ({'t': round(points[1][0] - first_time, 6), 'v': round(points[1][1] - a, 6)},
                {'t': round(points[2][0] - second_time, 6), 'v': round(points[2][1] - b, 6)})
    controls = (1 / 3, 1 / 3, 2 / 3, 2 / 3) if not ease else _bezier_of(ease)
    if controls is None:
        return {'t': round(span / 3, 6), 'v': 0.0}, {'t': round(-span / 3, 6), 'v': 0.0}
    x1, y1, x2, y2 = controls
    change = b - a
    return ({'t': round(x1 * span, 6), 'v': round(y1 * change, 6)},
            {'t': round((x2 - 1) * span, 6), 'v': round((y2 - 1) * change, 6)})


_PATH_SAMPLES = 48


class _Path:
    """The curve between two points with handles, walked by its length."""

    def __init__(self, start, out, into, end, aspect):
        self.points = [start, (start[0] + out[0], start[1] + out[1]),
                       (end[0] + into[0], end[1] + into[1]), end]
        self.aspect = aspect
        self.lengths = [0.0]
        previous = start
        for index in range(1, _PATH_SAMPLES + 1):
            here = self.at(index / _PATH_SAMPLES)
            self.lengths.append(self.lengths[-1] + self._distance(previous, here))
            previous = here

    def _distance(self, a, b):
        return math.hypot((b[0] - a[0]) * self.aspect, b[1] - a[1])

    def at(self, u):
        p0, p1, p2, p3 = self.points
        v = 1 - u
        return tuple(v * v * v * p0[i] + 3 * v * v * u * p1[i] + 3 * v * u * u * p2[i] + u * u * u * p3[i]
                     for i in (0, 1))

    def _tangent(self, u):
        """The way the curve heads at its start (u 0) or end (u 1). Where a
        key has no handle the bezier's own tangent there is nil, so the way
        is toward the nearest control point that is somewhere else."""
        p0, p1, p2, p3 = self.points
        if u <= 0:
            pairs = ((p0, p1), (p0, p2), (p0, p3))
        else:
            pairs = ((p2, p3), (p1, p3), (p0, p3))
        for a, b in pairs:
            way = (b[0] - a[0], b[1] - a[1])
            if way[0] or way[1]:
                return way
        return (0.0, 0.0)

    def walked(self, share):
        """The point `share` of the curve's length along it; past either end
        (a bezier ease's bounce), on along the curve's direction there."""
        total = self.lengths[-1]
        if total <= 0:
            return self.points[0] if share < 1 else self.points[3]
        if share < 0 or share > 1:
            u = 0.0 if share < 0 else 1.0
            end = self.points[0] if share < 0 else self.points[3]
            dx, dy = self._tangent(u)
            size = math.hypot(dx * self.aspect, dy)
            if size <= 0:
                return end
            beyond = (share if share < 0 else share - 1) * total / size
            return end[0] + dx * beyond, end[1] + dy * beyond
        return self.at(self.parameter(share))

    def parameter(self, share):
        """The bezier's own parameter where `share` (0 to 1) of the curve's
        length has been walked."""
        wanted = share * self.lengths[-1]
        low, high = 0, _PATH_SAMPLES
        while high - low > 1:
            middle = (low + high) // 2
            if self.lengths[middle] < wanted:
                low = middle
            else:
                high = middle
        span = self.lengths[high] - self.lengths[low]
        part = 0.0 if span <= 0 else (wanted - self.lengths[low]) / span
        return (low + part) / _PATH_SAMPLES


# -- Keys and tracks -----------------------------------------------------------

def _clean_key(key, kind):
    """A key as a track holds it, or None when it is not one. `kind` is the
    property's type, None for a path nobody registered."""
    if not isinstance(key, dict) or 'value' not in key:
        return None
    t = _finite(key.get('t'))
    if t is None or t < 0:
        return None
    value = key['value'] if kind is None else clean_value(kind, key['value'])
    if value is None:
        return None
    held = {'t': round(t, 6), 'value': value}
    if key.get('from') == FROM_END:
        held['from'] = FROM_END
    if kind is None:
        # A newer app's: kept as it came, but for what this one cleans.
        for name, item in key.items():
            if name not in ('t', 'value', 'from', 'ease'):
                held[name] = copy.deepcopy(item)
    ease = clean_ease(key.get('ease'))
    if ease:
        held['ease'] = ease
    if kind in _COORDS:
        for name in ('out', 'in'):
            found = _handle(key.get(name))
            if found:
                held[name] = found
    if kind in _SCALAR:
        for name, sign in (('hout', 1), ('hin', -1)):
            found = _time_handle(key.get(name), sign)
            if found:
                held[name] = found
    return held


def _order(key):
    """Where a key sorts in a track: those from the start by time, then
    those from the end, the furthest from the end first."""
    return (0, key['t']) if key.get('from') != FROM_END else (1, -key['t'])


def _same_time(a, b):
    return a.get('from') == b.get('from') and abs(a['t'] - b['t']) < EPSILON


def clean_track(keys, kind=None):
    """`keys` as a track holds them: clean, in order, one key a time (the
    later in the list wins); [] when none is a key."""
    if not isinstance(keys, list):
        return []
    held = []
    for key in keys:
        found = _clean_key(key, kind)
        if found is None:
            continue
        held = [other for other in held if not _same_time(other, found)]
        held.append(found)
    return sorted(held, key=_order)


def _type_of(path):
    found = registered(path)
    return found.type if found else None


def clean(animation):
    """An `animation` dict as a cue holds it, or None when it animates
    nothing."""
    if not isinstance(animation, dict):
        return None
    held = {}
    for path, keys in animation.items():
        if not isinstance(path, str) or not path or any(not part for part in path.split('.')):
            continue
        track = clean_track(keys, _type_of(path))
        if track:
            held[path] = track
    return held or None


def of(cue):
    """The clean animation a cue holds, or None: the caller's own copy."""
    return clean(cue.get('animation')) if isinstance(cue, dict) else None


# A cue's animation is asked for many times a frame while the video plays
# (whether it moves, where it is, what its render key is), and cleaning it
# reads every key: a layer following a guide has hundreds. The clean copy is
# kept for as long as the cue holds the same animation: store() puts a new
# dict on the cue, so the dict it holds and the lists in it say when it
# changed.
_HELD = OrderedDict()       # id(animation) -> (the animation, its stamp, its clean copy)
_HELD_KEPT = 512
_held_lock = threading.Lock()


def _stamp(animation):
    return tuple((path, id(keys), len(keys) if isinstance(keys, list) else -1) for path, keys in animation.items())


def kept(cue):
    """`of(cue)`, kept (see above): for reading only. What it gives is
    shared with every other caller and must not be changed; `of()` gives a
    copy to change."""
    animation = cue.get('animation') if isinstance(cue, dict) else None
    if not isinstance(animation, dict):
        return None
    stamp = _stamp(animation)
    with _held_lock:
        found = _HELD.get(id(animation))
        if found is not None and found[0] is animation and found[1] == stamp:
            _HELD.move_to_end(id(animation))
            return found[2]
    cleaned = clean(animation)
    with _held_lock:
        _HELD[id(animation)] = (animation, stamp, cleaned)
        while len(_HELD) > _HELD_KEPT:
            _HELD.popitem(last=False)
    return cleaned


def store(cue, animation):
    """Put `animation` on a cue, or take it away when it animates nothing.
    Returns the cue."""
    found = clean(animation)
    if found:
        cue['animation'] = found
    else:
        cue.pop('animation', None)
    return cue


def _duration(cue):
    try:
        return max(0.0, float(cue.get('end', 0)) - float(cue.get('start', 0)))
    except (TypeError, ValueError):
        return 0.0


def key_time(key, duration):
    """Seconds from the cue's start a key falls at, in a cue that lasts
    `duration` seconds."""
    return duration - key['t'] if key.get('from') == FROM_END else key['t']


def _timed(track, duration):
    """(seconds from the start, key) for each key, in time order; keys at the
    same time stay in the track's order."""
    return sorted(((key_time(key, duration), key) for key in track), key=lambda pair: pair[0])


# -- Reading -------------------------------------------------------------------

def get_path(cue, path, default=None):
    """What `cue` holds at the dotted `path`, or `default`."""
    here = cue
    for part in path.split('.'):
        if not isinstance(here, dict) or part not in here:
            return default
        here = here[part]
    return here


def set_path(cue, path, value):
    """Put `value` at the dotted `path` of `cue`, making the dicts on the
    way. Returns the cue."""
    parts = path.split('.')
    here = cue
    for part in parts[:-1]:
        if not isinstance(here.get(part), dict):
            here[part] = {}
        here = here[part]
    here[parts[-1]] = value
    return cue


def track_value(track, kind, at, duration, aspect=ASPECT):
    """The value a clean `track` of type `kind` holds `at` seconds into a cue
    lasting `duration` seconds."""
    timed = _timed(track, duration)
    if at <= timed[0][0]:
        return copy.deepcopy(timed[0][1]['value'])
    # On a key (times closer than EPSILON are the same time): its value, the
    # last one's where two fall there.
    on = [key for time, key in timed if abs(time - at) <= EPSILON]
    if on:
        return copy.deepcopy(on[-1]['value'])
    if at >= timed[-1][0]:
        return copy.deepcopy(timed[-1][1]['value'])
    for (first_time, first), (second_time, second) in zip(timed, timed[1:]):
        if first_time <= at < second_time:
            break
    if kind is None or kind == DISCRETE:
        # Held until the next key, whatever the ease: a bouncing ease would
        # otherwise switch it early.
        return copy.deepcopy(first['value'])
    if kind in _SCALAR and first.get('ease') == FREE:
        points = free_controls(kind, first, second, first_time, second_time)
        return from_scalar(kind, _free_at(points, at), (first['value'], second['value']))
    span = second_time - first_time
    progress = (at - first_time) / span if span > 0 else 1.0
    share = ease_function(first.get('ease'))(progress)
    a, b = first['value'], second['value']
    if kind in _COORDS and (first.get('out') or second.get('in')):
        out, into = first.get('out') or {'x': 0, 'y': 0}, second.get('in') or {'x': 0, 'y': 0}
        path = _Path((a['x'], a['y']), (out['x'], out['y']), (into['x'], into['y']), (b['x'], b['y']), aspect)
        x, y = path.walked(share)
        found = _blend(kind, a, b, share)
        found['x'], found['y'] = round(x, 6), round(y, 6)
        return found
    return _blend(kind, a, b, share)


def animates(cue, path=None):
    """Whether `cue` animates `path`, or anything when no path is given."""
    found = kept(cue)
    return bool(found) if path is None else bool(found and path in found)


def value_at(cue, path, at, aspect=ASPECT):
    """The value of `path` `at` seconds into `cue`: its base value when the
    cue does not animate it (its registered default when the cue does not
    say it), or nobody registered the path."""
    found = kept(cue)
    kind = _type_of(path)
    if not found or path not in found or kind is None:
        held = get_path(cue, path)
        if held is None and registered(path) is not None:
            held = registered(path).default
        return copy.deepcopy(held)
    value = track_value(found[path], kind, at, _duration(cue), aspect)
    return _clamped(registered(path), value)


def sample(cue, path, times, aspect=ASPECT):
    """[value_at(cue, path, t) for t in times]."""
    return [value_at(cue, path, at, aspect) for at in times]


def resolved(cue, at, aspect=ASPECT):
    """A copy of `cue` as it stands `at` seconds into it: every registered
    property it animates set to its value then, and no 'animation'. What the
    renderer, the export and a video layer's render read. Asked for every
    frame painted: the keys, which a tracked cue has hundreds of, are read
    as they are kept, and not copied only to be dropped."""
    found = kept(cue)
    held = base(cue)
    if not found:
        return held
    for path in found:
        if registered(path):
            set_path(held, path, value_at(cue, path, at, aspect))
    return held


def base(cue):
    """A copy of `cue` without its animation: its base values, what a picture
    that cannot move (or a format with no animation) shows."""
    held = copy.copy(cue)           # the kind of dict it is (a Segment stays one), its values not copied yet
    held.pop('animation', None)
    return copy.deepcopy(held)      # and the keys, which may be hundreds, never copied


def motion(cue):
    """(jumps, spans) of what the registered properties of `cue` do, in
    seconds from its start and inside it: the times a value changes at
    once (a hold or a discrete value reaching its next key), and the spans
    it changes through (merged, in order). What a renderer needs to draw a
    picture a frame only while something moves, and one picture between."""
    found = of(cue)
    if not found:
        return [], []
    duration = _duration(cue)
    jumps, spans = set(), []
    for path, track in found.items():
        kind = _type_of(path)
        if kind is None:
            continue
        timed = _timed(track, duration)
        for (first_time, first), (second_time, second) in zip(timed, timed[1:]):
            changes = first['value'] != second['value']
            curved = (kind in _COORDS and (first.get('out') or second.get('in'))) or \
                (kind in _SCALAR and first.get('ease') == FREE and
                 any((handle or {}).get('v') for handle in (first.get('hout'), second.get('hin'))))
            if second_time - first_time <= EPSILON:
                if changes and 0 < first_time < duration:
                    jumps.add(round(second_time, 6))
                continue
            if kind == DISCRETE or first.get('ease') == HOLD:
                if changes and 0 < second_time < duration:
                    jumps.add(round(second_time, 6))
            elif changes or curved:
                begin, end = max(0.0, first_time), min(duration, second_time)
                if end > begin + EPSILON:
                    spans.append((round(begin, 6), round(end, 6)))
    merged = []
    for begin, end in sorted(spans):
        if merged and begin <= merged[-1][1] + EPSILON:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((begin, end))
    return sorted(jumps), merged


def moves(cue):
    """Whether what `cue` shows changes while it shows: a registered property
    of it that moves or jumps inside it."""
    jumps, spans = motion(cue)
    return bool(jumps or spans)


def key_times(cue, path=None):
    """The seconds from the cue's start its keys fall at, of `path` or of
    every track, in order, each once: where the timeline draws diamonds and
    where 'next key' jumps."""
    found = of(cue)
    if not found:
        return []
    duration = _duration(cue)
    times = []
    for name, track in found.items():
        if path is None or name == path:
            times.extend(key_time(key, duration) for key in track)
    held = []
    for at in sorted(times):
        if not held or at - held[-1] >= EPSILON:
            held.append(round(at, 6))
    return held


def key_at(cue, path, at, tolerance=EPSILON):
    """The key of `path` that falls `at` seconds into the cue, or None."""
    found = of(cue)
    if not found or path not in found:
        return None
    duration = _duration(cue)
    for key in found[path]:
        if abs(key_time(key, duration) - at) <= tolerance:
            return copy.deepcopy(key)
    return None


# -- Editing -------------------------------------------------------------------
#
# Each returns a new animation dict (or None for one that animates nothing)
# and leaves the one it was given alone, so an edit is one change to the
# cue's 'animation': one step to undo, one change to send a co-editor.

def set_key(animation, path, t, value, ease=None, from_end=False, handles=None):
    """`animation` with a key of `path` at `t` (seconds from the start, or
    back from the end with `from_end`) holding `value`. A key already there
    is replaced, keeping its ease and handles unless new ones are given
    ('' takes an ease away; {'out': None} a handle)."""
    held = clean(animation) or {}
    track = held.get(path, [])
    key = {'t': t, 'value': value}
    if from_end:
        key['from'] = FROM_END
    existing = next((other for other in track if _same_time(other, _clean_key(key, None) or key)), None)
    if existing:
        for name in ('ease', 'out', 'in', 'hout', 'hin'):
            if name in existing:
                key[name] = existing[name]
    if ease is not None:
        key['ease'] = ease
    for name, handle in (handles or {}).items():
        if name in ('out', 'in', 'hout', 'hin'):
            key[name] = handle
    if _clean_key(key, _type_of(path)) is None:
        raise ValueError(f'not a key of {path!r}: {key!r}')
    held[path] = track + [key]
    return clean(held)


def remove_key(animation, path, t, from_end=False):
    """`animation` without the key of `path` at `t`."""
    held = clean(animation) or {}
    probe = {'t': round(float(t), 6)}
    if from_end:
        probe['from'] = FROM_END
    if path in held:
        held[path] = [key for key in held[path] if not _same_time(key, probe)]
    return clean(held)


def move_key(animation, path, t, new_t, from_end=False, new_from_end=None):
    """`animation` with the key of `path` at `t` moved to `new_t`, counted
    from the end when `new_from_end` (or, when None, as it was counted). A
    key already at the new time is replaced."""
    held = clean(animation) or {}
    probe = {'t': round(float(t), 6)}
    if from_end:
        probe['from'] = FROM_END
    track = held.get(path, [])
    moving = next((key for key in track if _same_time(key, probe)), None)
    if moving is None:
        return clean(held)
    rest = [key for key in track if key is not moving]
    moved = dict(moving, t=new_t)
    if new_from_end is not None:
        moved.pop('from', None)
        if new_from_end:
            moved['from'] = FROM_END
    held[path] = rest + [moved]
    return clean(held)


def set_track(animation, path, keys):
    """`animation` with the track of `path` made of `keys` (none: taken
    away): what a graph editor writes, every key at once."""
    held = clean(animation) or {}
    held[path] = copy.deepcopy(list(keys or []))
    if not held[path]:
        held.pop(path)
    return clean(held)


def remove_track(animation, path):
    """`animation` without its track of `path`."""
    held = clean(animation) or {}
    held.pop(path, None)
    return clean(held)


# -- Cutting and joining -------------------------------------------------------
#
# A cue cut in two, or two cues joined, should move just as it did. Each half
# of a cut gets a key at the cut holding the value there, so neither half
# falls back to its base value, and the ease and the curve between the keys
# either side of the cut are cut there too (a CSS bezier cut in two is two
# CSS beziers), so the motion carries on across the cut unchanged. Steps
# cannot be cut exactly: each half keeps the steps, counted over its own
# part.

def _lerp(a, b, u):
    return (a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u)


def _casteljau(points, u):
    """The two cubic beziers `points` makes, cut at its parameter `u`."""
    p0, p1, p2, p3 = points
    a, b, c = _lerp(p0, p1, u), _lerp(p1, p2, u), _lerp(p2, p3, u)
    d, e = _lerp(a, b, u), _lerp(b, c, u)
    m = _lerp(d, e, u)
    return (p0, a, d, m), (m, e, c, p3)


def _bezier_of(ease):
    """(x1, y1, x2, y2) of a clean ease that is a bezier, or None."""
    if ease in _NAMED_BEZIERS:
        return _NAMED_BEZIERS[ease]
    found = _BEZIER.match(ease or '')
    return tuple(float(value) for value in found.groups()) if found else None


def _write_bezier(points):
    (_, a, b, _) = points
    return clean_ease('cubic-bezier({}, {}, {}, {})'.format(*(_number(min(max(a[0], 0), 1)), _number(a[1]),
                                                              _number(min(max(b[0], 0), 1)), _number(b[1]))))


def _cut_ease(ease, progress):
    """(the first part's ease, the second's, the share of the way the value
    has gone at the cut) for an ease cut at `progress`."""
    share = ease_function(ease)(progress)
    if not ease:
        return '', '', progress
    if ease == HOLD:
        return HOLD, HOLD, 0.0
    controls = _bezier_of(ease)
    if controls is None:                        # steps: kept, not exact
        return ease, ease, share
    x1, y1, x2, y2 = controls
    u = _solve(progress, x1, x2)
    left, right = _casteljau(((0.0, 0.0), (x1, y1), (x2, y2), (1.0, 1.0)), u)
    mx, my = left[3]
    if not (EPSILON < mx < 1 - EPSILON) or abs(my) < EPSILON or abs(1 - my) < EPSILON:
        return ease, ease, share             # a bounce that turns at the cut
    first = [((x / mx), (y / my)) for x, y in left]
    second = [((x - mx) / (1 - mx), (y - my) / (1 - my)) for x, y in right]
    return _write_bezier(first), _write_bezier(second), my


def _handle_of(point, key_point):
    found = _handle({'x': point[0] - key_point[0], 'y': point[1] - key_point[1]})
    return found


def _cut_free(kind, before, after, before_time, after_time, at, closing, opening):
    """A free ease from `before` to `after` cut `at` seconds in: the curve cut
    in two exactly (de Casteljau), the keys either side and the two at the
    cut (`closing`, `opening`, changed in place) given its handles."""
    points = free_controls(kind, before, after, before_time, after_time)
    span = points[3][0] - points[0][0]
    u = _solve((at - points[0][0]) / span, (points[1][0] - points[0][0]) / span,
               (points[2][0] - points[0][0]) / span) if span > EPSILON else 1.0
    left, right = _casteljau(points, u)
    cut = left[3]
    value = from_scalar(kind, cut[1], (before['value'], after['value']))
    closing['value'], opening['value'] = value, copy.deepcopy(value)
    opening['ease'] = FREE
    for key, name, handle, origin in ((before, 'hout', left[1], left[0]), (closing, 'hin', left[2], cut),
                                      (opening, 'hout', right[1], cut), (after, 'hin', right[2], right[3])):
        key[name] = {'t': round(handle[0] - origin[0], 6), 'v': round(handle[1] - origin[1], 6)}


def _split_track(track, kind, at, duration, aspect=ASPECT):
    """(the keys before `at`, the keys from it) of a clean track, for a cue
    lasting `duration` cut `at` seconds in: the first counted from the
    start; the second from the cut, but for those counted from the end,
    which it shares. Each part has a key at the cut, when the track's type
    is known."""
    timed = _timed(track, duration)
    first, second = [], []
    for time, key in timed:
        if time < at - EPSILON:
            first.append(dict(key, t=round(time, 6)))
            first[-1].pop('from', None)
        elif time > at + EPSILON:
            if key.get('from') == FROM_END:
                second.append(copy.deepcopy(key))
            else:
                second.append(dict(key, t=round(time - at, 6)))
    if kind is None:
        return first, second
    on = next((key for time, key in timed if abs(time - at) <= EPSILON), None)
    if on is not None:
        closing = {name: copy.deepcopy(item) for name, item in on.items() if name in ('value', 'in', 'hin')}
        opening = {name: copy.deepcopy(item) for name, item in on.items() if name in ('value', 'ease', 'out', 'hout')}
    else:
        value = track_value(track, kind, at, duration, aspect)
        closing, opening = {'value': value}, {'value': copy.deepcopy(value)}
        if first and second and kind != DISCRETE:
            before, after = first[-1], second[0]
            before_time = before['t']
            after_time = key_time(after, duration - at) + at
            span = after_time - before_time
            progress = (at - before_time) / span if span > 0 else 1.0
            if kind in _SCALAR and before.get('ease') == FREE:
                _cut_free(kind, before, after, before_time, after_time, at, closing, opening)
                first.append(dict(closing, t=round(at, 6)))
                second.insert(0, dict(opening, t=0.0))
                return first, second
            left, right, share = _cut_ease(before.get('ease', ''), progress)
            for key, ease in ((before, left), (opening, right)):
                key.pop('ease', None)
                if ease:
                    key['ease'] = ease
            if kind in _COORDS and (before.get('out') or after.get('in')) and 0 <= share <= 1:
                a, b = before['value'], after['value']
                out = before.get('out') or {'x': 0, 'y': 0}
                into = after.get('in') or {'x': 0, 'y': 0}
                path = _Path((a['x'], a['y']), (out['x'], out['y']), (into['x'], into['y']), (b['x'], b['y']),
                             aspect)
                left_curve, right_curve = _casteljau(path.points, path.parameter(share))
                cut = left_curve[3]
                for key in (closing, opening):
                    key['value']['x'], key['value']['y'] = round(cut[0], 6), round(cut[1], 6)
                for key, name, handle in ((before, 'out', _handle_of(left_curve[1], left_curve[0])),
                                          (closing, 'in', _handle_of(left_curve[2], cut)),
                                          (opening, 'out', _handle_of(right_curve[1], cut)),
                                          (after, 'in', _handle_of(right_curve[2], right_curve[3]))):
                    key.pop(name, None)
                    if handle:
                        key[name] = handle
    first.append(dict(closing, t=round(at, 6)))
    second.insert(0, dict(opening, t=0.0))
    return first, second


def split(cue, at, aspect=ASPECT):
    """(the first half's animation, the second's) of a cue cut `at` seconds
    into it, None for a half that animates nothing. The first half keeps the
    cue's start and the second its end: each half's keys count from those."""
    found = of(cue)
    if not found:
        return None, None
    duration = _duration(cue)
    first, second = {}, {}
    for path, track in found.items():
        first[path], second[path] = _split_track(track, _type_of(path), at, duration, aspect)
    return clean(first), clean(second)


def join(first_cue, second_cue, aspect=ASPECT):
    """The animation of the cue that joining `first_cue` and the later
    `second_cue` makes, from the first's start to the second's end, or None.

    Each part moves as it did. A property only one of the two animates
    holds, in the other part, that cue's own base value when it has one. In
    the gap between the two the value of the first's end is held."""
    first_found, second_found = of(first_cue) or {}, of(second_cue) or {}
    if not first_found and not second_found:
        return None
    first_duration, second_duration = _duration(first_cue), _duration(second_cue)
    try:
        offset = float(second_cue.get('start', 0)) - float(first_cue.get('start', 0))
    except (TypeError, ValueError):
        offset = first_duration
    joined = {}
    for path in list(first_found) + [path for path in second_found if path not in first_found]:
        kind = _type_of(path)

        def part(found, cue, duration, side):
            """The keys of one part: its track cut at its end (the first's)
            or its start (the second's), or its base value held."""
            if path in found:
                return _split_track(found[path], kind, duration if side == 0 else 0.0, duration, aspect)[side]
            base = clean_value(kind, get_path(cue, path)) if kind else None
            return [{'t': 0.0, 'value': base}] if base is not None else []

        head = part(first_found, first_cue, first_duration, 0)
        tail = part(second_found, second_cue, second_duration, 1)
        if head and tail and kind not in (None, DISCRETE):
            # Held across the gap; the second part starts where it started.
            closing = max(head, key=lambda key: key['t'])
            if closing['t'] < first_duration - EPSILON:
                closing = dict(closing, t=round(first_duration, 6))
                closing.pop('in', None)
                closing.pop('hin', None)
                head.append(closing)
            closing['ease'] = HOLD
            closing.pop('out', None)
            closing.pop('hout', None)
        for key in tail:
            if key.get('from') != FROM_END:
                key['t'] = round(key['t'] + offset, 6)
        if head and tail and kind not in (None, DISCRETE) and tail[0].get('from') != FROM_END \
                and abs(tail[0]['t'] - closing['t']) < EPSILON:
            # The two meet with no gap (a cut joined again): one key there,
            # the second's, reached as the first part reached its end.
            head.remove(closing)
            for name in ('in', 'hin'):
                if name in closing and name not in tail[0]:
                    tail[0][name] = closing[name]
        joined[path] = head + tail
    return clean(joined)


# -- What the interface asks ---------------------------------------------------

def time_in(cue, seconds, fps=None):
    """Seconds from `cue`'s start that the moment `seconds` of the video is,
    kept inside the cue: on the cue's own grid of frames at `fps`, as the
    preview draws it, so a key put at the playhead is reached on the frame
    the playhead shows."""
    into = float(seconds) - float(cue.get('start', 0))
    if fps:
        into = math.floor(into * float(fps) + 1e-6) / float(fps)
    return round(min(max(into, 0.0), _duration(cue)), 6)


def edit_value(cue, path, at, value):
    """A property's field set to `value` with the playhead `at` seconds into
    `cue`: a key there when the cue animates the property (a new key, or the
    one there changed), else its base value. Returns the cue."""
    if animates(cue, path):
        found = of(cue)
        key = key_at(cue, path, at)
        from_end = bool(key and key.get('from') == FROM_END)
        t = key['t'] if key else at
        store(cue, set_key(found, path, t, value, from_end=from_end))
    else:
        set_path(cue, path, value)
    return cue


def adjacent_key(cue, into, path=None, backwards=False):
    """Seconds from `cue`'s start of its next key after `into` (or, with
    `backwards`, its last one before), of `path` or of any track; None when
    there is none."""
    times = key_times(cue, path)
    if backwards:
        before = [at for at in times if at < into - EPSILON]
        return before[-1] if before else None
    after = [at for at in times if at > into + EPSILON]
    return after[0] if after else None
