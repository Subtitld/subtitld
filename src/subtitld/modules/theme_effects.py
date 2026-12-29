"""What a layer of a theme is painted with and seen through, as the values CSS
has for them, for the title editor: gradients (background-image, or an SVG
gradient in a drawing), `filter` and `mask-image`.

Each has a way to read a value into numbers and one to write it. What is
written another way than these write it is not read (None): the editor shows
that it is there and leaves it alone.
"""

import math
import re
from dataclasses import dataclass, replace
from urllib.parse import quote, unquote

from subtitld.modules import theme_path
from subtitld.modules.theme_design import css_color, hex_color, split_top

# --- gradients -----------------------------------------------------------

LINEAR, RADIAL = 'linear', 'radial'
_SIDES = {'to top': 0, 'to right': 90, 'to bottom': 180, 'to left': 270}


@dataclass(frozen=True)
class Gradient:
    kind: str = LINEAR
    angle: float = 90.0                 # as CSS counts: 0 up, 90 to the right
    stops: tuple = ()                   # ((colour as written, 0 to 1), …), in order


def _number(value, places=1):
    return f'{round(value, places) + 0:g}'


def gradient(value):
    """The Gradient of a `linear-gradient()` or `radial-gradient()`; None for
    any other value, and for more than one."""
    found = re.fullmatch(r'(linear|radial)-gradient\((.*)\)', (value or '').strip(), re.S)
    if not found or len(split_top(value)) > 1:
        return None
    parts = [re.sub(r'\s+', ' ', part.strip()) for part in split_top(found.group(2))]
    angle = 180.0 if found.group(1) == LINEAR else 90.0
    if found.group(1) == LINEAR:
        turned = re.fullmatch(r'(-?[\d.]+)deg', parts[0]) if parts else None
        if turned or parts and parts[0] in _SIDES:
            angle = float(turned.group(1)) if turned else float(_SIDES[parts[0]])
            parts = parts[1:]
    elif parts and re.match(r'(?:circle|ellipse|closest-|farthest-|at )', parts[0]):
        if parts[0] not in ('ellipse', 'farthest-corner', 'ellipse farthest-corner', 'at 50% 50%', 'at center',
                            'ellipse at 50% 50%', 'ellipse at center'):
            return None
        parts = parts[1:]
    stops = []
    for part in parts:
        pieces = split_top(part, ' ')
        at = re.fullmatch(r'(-?[\d.]+)%', pieces[-1]) if len(pieces) == 2 else None
        if len(pieces) > 2 or len(pieces) == 2 and not at or not re.match(r'#|[a-zA-Z]', pieces[0]):
            return None
        stops.append((pieces[0], float(at.group(1)) / 100 if at else None))
    if len(stops) < 2:
        return None
    return Gradient(found.group(1), angle, _spread(stops))


def _spread(stops):
    """Stops with a place each: those with none, evenly between."""
    places = [at for _color, at in stops]
    places[0] = 0.0 if places[0] is None else places[0]
    places[-1] = 1.0 if places[-1] is None else places[-1]
    for i in range(1, len(places)):
        if places[i] is None:
            on = next(k for k in range(i, len(places)) if places[k] is not None)
            places[i] = places[i - 1] + (places[on] - places[i - 1]) / (on - i + 1)
        places[i] = max(places[i], places[i - 1])
    return tuple((color, at) for (color, _at), at in zip(stops, places))


def css_gradient(one):
    stops = ', '.join(f'{color} {_number(at * 100)}%' for color, at in one.stops)
    return f'linear-gradient({_number(one.angle)}deg, {stops})' if one.kind == LINEAR else f'radial-gradient({stops})'


def svg_gradient(one, id_):
    """The element of a drawing's gradient. It counts in shares of the box of
    what it fills, so an angle is that of a square one."""
    stops = ''.join(f'<stop offset="{_number(at, 4)}" stop-color="{color}"/>' for color, at in one.stops)
    if one.kind == RADIAL:
        return f'<radialGradient id="{id_}">{stops}</radialGradient>'
    across, down = math.sin(math.radians(one.angle)), -math.cos(math.radians(one.angle))
    long = (abs(across) + abs(down)) / 2
    ends = {'x1': 0.5 - across * long, 'y1': 0.5 - down * long, 'x2': 0.5 + across * long, 'y2': 0.5 + down * long}
    return f'<linearGradient id="{id_}" ' + ' '.join(f'{name}="{_number(at, 4)}"' for name, at in ends.items()) \
        + f'>{stops}</linearGradient>'


def of_svg(element):
    """The Gradient of a drawing's element (theme_doc.Element); None when it
    has what this does not write."""
    stops = [(child.attrs.get('stop-color') or '', child.attrs.get('offset') or '0') for child in element.children]
    if len(stops) < 2 or {'gradienttransform', 'href', 'xlink:href', 'spreadmethod'} & set(element.attrs) or \
            any(child.tag != 'stop' or not child.attrs.get('stop-color') for child in element.children):
        return None

    def share(text):
        return float(text.rstrip('%')) / (100 if text.endswith('%') else 1)
    try:
        stops = tuple((color, share(at)) for color, at in stops)
        if element.tag == 'radialgradient':
            return Gradient(RADIAL, 90.0, stops)
        x1, y1, x2, y2 = (share(element.attrs.get(name) or usual) for name, usual in
                          (('x1', '0'), ('y1', '0'), ('x2', '1'), ('y2', '0')))
    except ValueError:
        return None
    return Gradient(LINEAR, round(math.degrees(math.atan2(x2 - x1, -(y2 - y1))), 1) % 360, stops)


def color_at(one, share):
    """The colour ("#aarrggbb") a gradient has at a share of its way; its
    colours as the page gives them."""
    found = [(hex_color(color) or '#ff808080', at) for color, at in one.stops]
    if share <= found[0][1]:
        return found[0][0]
    for (a, start), (b, end) in zip(found, found[1:]):
        if share <= end:
            by = (share - start) / max(1e-6, end - start)
            return '#' + ''.join(f'{round(int(a[i:i + 2], 16) + (int(b[i:i + 2], 16) - int(a[i:i + 2], 16)) * by):02x}'
                                 for i in (1, 3, 5, 7))
    return found[-1][0]


def with_stops(one, stops):
    """The gradient with other stops, in order of their places."""
    return replace(one, stops=tuple(sorted(((color, max(0.0, min(1.0, at))) for color, at in stops), key=lambda stop: stop[1])))


# --- filters -------------------------------------------------------------

# Each filter: what it is with nothing done, its least and most, and its unit.
# In shares (1 is 100%) but blur and hue-rotate.
FILTERS = {'blur': (0, 0, 200, 'px'), 'brightness': (1, 0, 5, '%'), 'contrast': (1, 0, 5, '%'), 'saturate': (1, 0, 5, '%'),
           'hue-rotate': (0, -360, 360, 'deg'), 'grayscale': (0, 0, 1, '%'), 'sepia': (0, 0, 1, '%'), 'invert': (0, 0, 1, '%'),
           'drop-shadow': None}
NO_SHADOW = ((0.0, 0.0, 0.0), '#00000000')
_CALL = re.compile(r'([\w-]+)\(((?:[^()]|\([^()]*\))*)\)')


def filters(value):
    """[(a filter's name, its number, or ((x, y, blur), "#aarrggbb") for a
    drop-shadow)] of a `filter`, in its order; [] for none, None for one with
    something else in it."""
    value = (value or '').strip()
    if value in ('', 'none'):
        return []
    found = []
    for name, inside in _CALL.findall(value):
        if name not in FILTERS or name in (one for one, _amount in found):
            return None
        inside = inside.strip()
        if name == 'drop-shadow':
            shadow = _shadow(inside)
            if shadow is None:
                return None
            found.append((name, shadow))
            continue
        number = re.fullmatch(r'(-?(?:\d+\.?\d*|\.\d+))(px|deg|%)?', inside)
        if not number:
            return None
        amount = float(number.group(1)) / (100 if number.group(2) == '%' else 1)
        found.append((name, amount))
    return found if not _CALL.sub('', value).strip() else None


def _shadow(text):
    """((x, y, blur), its colour) of what is in a drop-shadow()."""
    color, lengths = None, []
    for part in split_top(text, ' '):
        found = re.fullmatch(r'(-?(?:\d+\.?\d*|\.\d+))(?:px)?', part)
        if found:
            lengths.append(float(found.group(1)))
        else:
            color = hex_color(part) or ('#00000000' if part == 'transparent' else None)
            if color is None:
                return None
    return ((*lengths, 0.0)[:3], color or '#ff000000') if len(lengths) in (2, 3) else None


def nothing(name):
    """What a filter is with nothing done."""
    return NO_SHADOW if name == 'drop-shadow' else FILTERS[name][0]


def css_filters(found):
    def say(name, amount):
        if name == 'drop-shadow':
            return ' '.join(f'{_number(one)}px' if one else '0' for one in amount[0]) + ' ' + css_color(amount[1])
        return _number(amount, 3) + {'blur': 'px', 'hue-rotate': 'deg'}.get(name, '')
    return ' '.join(f'{name}({say(name, amount)})' for name, amount in found) or 'none'


def even(values, own=None):
    """`filter` values with the same filters in the same order, so that one
    turns into the next: what one has none of is as `own` has it, or does
    nothing. As they are when one of them is not understood."""
    read = [filters(value) for value in values]
    if None in read:
        return list(values)
    usual = dict(filters(own) or [])
    names = list(dict.fromkeys(name for one in read for name, _amount in one))
    return [css_filters([(name, dict(one).get(name, usual.get(name, nothing(name)))) for name in names]) for one in read]


# --- masks ---------------------------------------------------------------

ELLIPSE, ROUNDED, DIAMOND, STAR, DRAWN = 'ellipse', 'rounded', 'diamond', 'star', 'drawn'
FADES = {'left': 270, 'right': 90, 'top': 0, 'bottom': 180}
_IMAGE = re.compile(r'''url\(\s*(["']?)data:image/svg\+xml,(.*?)\1\s*\)''', re.S)


@dataclass(frozen=True)
class Mask:
    """What is seen of a layer: a shape in its box (`width` by `height`, as it
    was when it was drawn: it goes with the box), or one that fades out to a
    side."""
    kind: str
    path: theme_path.Path = None
    width: float = 100.0
    height: float = 100.0
    soft: float = 0.0                   # how far the edge fades, px; for a fade, the share of the box it takes
    out: bool = False                   # what is in the shape is what is not seen


def shape(kind, width, height, soft=0.0):
    """The path of a ready-made shape, in from the edge by what it fades."""
    inset = min(soft, min(width, height) / 3)
    if kind == ELLIPSE:
        return theme_path.ellipse(width, height, inset)
    if kind == DIAMOND:
        return theme_path.star(width, height, 4, 1, inset)
    if kind == STAR:
        return theme_path.star(width, height, 5, 0.45, inset)
    round_ = min(width, height) * 0.2
    left, top, right, bottom = inset, inset, width - inset, height - inset
    k = round_ * 0.4477
    node = theme_path.Node
    return theme_path.Path((
        node((left + round_, top), before=(left + k, top)), node((right - round_, top), after=(right - k, top)),
        node((right, top + round_), before=(right, top + k)), node((right, bottom - round_), after=(right, bottom - k)),
        node((right - round_, bottom), before=(right - k, bottom)), node((left + round_, bottom), after=(left + k, bottom)),
        node((left, bottom - round_), before=(left, bottom - k)), node((left, top + round_), after=(left, top + k))), True)


def css_mask(one):
    """The `mask-image`. A shape is a picture drawn in the value itself, which
    any version of Subtitld that reads themes can show."""
    if one.kind in FADES:
        # From where it is whole to the side it is gone at.
        return f'linear-gradient({FADES[one.kind]}deg, #000 {_number(100 - one.soft * 100)}%, transparent 100%)'
    width, height, d = max(1.0, one.width), max(1.0, one.height), theme_path.text(one.path)
    if one.out:
        d = f'M -{_number(width)} -{_number(height)} H {_number(width * 2)} V {_number(height * 2)} H -{_number(width)} Z ' + d
    blur = f"<filter id='s' x='-1' y='-1' width='3' height='3'><feGaussianBlur stdDeviation='{_number(one.soft / 2)}'/></filter>" \
        if one.soft else ''
    image = f"<svg xmlns='http://www.w3.org/2000/svg' id='{one.kind}' viewBox='0 0 {_number(width)} {_number(height)}' " \
        f"preserveAspectRatio='none'>{blur}<path fill-rule='evenodd' d='{d}'" + (" filter='url(#s)'" if one.soft else '') + '/></svg>'
    return 'url("data:image/svg+xml,' + quote(image, safe=" =:/'.,-") + '")'


def mask(value):
    """The Mask of a `mask-image`; None for any other value."""
    value = (value or '').strip()
    fade = gradient(value)
    if fade is not None and len(fade.stops) == 2 and fade.kind == LINEAR and fade.stops[1][1] == 1.0 and \
            fade.angle in FADES.values() and (hex_color(fade.stops[0][0]) == '#ff000000' or fade.stops[0][0] == '#000') and \
            (fade.stops[1][0] == 'transparent' or hex_color(fade.stops[1][0]) == '#00000000'):
        return Mask(next(side for side, angle in FADES.items() if angle == fade.angle), soft=round(1 - fade.stops[0][1], 4))
    found = _IMAGE.fullmatch(value)
    if not found:
        return None
    image = unquote(found.group(2))
    kind, box, d = (re.search(pattern, image) for pattern in (
        r"<svg [^>]*id='(\w+)'", r"viewBox='0 0 ([\d.]+) ([\d.]+)'", r"<path [^>]*\bd='([^']*)'"))
    if not (kind and box and d) or kind.group(1) not in (ELLIPSE, ROUNDED, DIAMOND, STAR, DRAWN):
        return None
    words, out = d.group(1), False
    around = re.match(r'M -[\d.]+ -[\d.]+ H [\d.]+ V [\d.]+ H -[\d.]+ Z ', words)
    if around:
        words, out = words[around.end():], True
    path = theme_path.parse(words)
    soft = re.search(r"stdDeviation='([\d.]+)'", image)
    if path is None:
        return None
    return Mask(kind.group(1), path, float(box.group(1)), float(box.group(2)), float(soft.group(1)) * 2 if soft else 0.0, out)


def fitted(one, width, height):
    """A mask as it is on a box of this size: a ready-made shape made for it,
    a drawn one stretched to it."""
    if one.kind in FADES:
        return one
    if one.kind == DRAWN:
        path = theme_path.scaled(one.path, width / max(1e-6, one.width), height / max(1e-6, one.height))
    else:
        path = shape(one.kind, width, height, one.soft)
    return replace(one, path=path, width=width, height=height)
