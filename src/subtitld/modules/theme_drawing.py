"""Drawings, gradients, masks and ways in a theme file, for the title editor:
what theme_path and theme_effects have values for, found in a
theme_design.Design and written in it.

- A drawing of the pen's is an <svg> with one <path>, its points in pixels of
  the svg's own box: with no viewBox, so its line is as wide whatever its
  size. How it is painted (fill, stroke) is the svg's CSS, which the path
  inherits; `pathLength` 1 with a dash as long makes stroke-dashoffset how
  much of the line is not drawn yet. Another <svg> is a picture: placed and
  sized, not drawn on.
- A gradient is the background-image of what has a box, a gradient element of
  its own in a drawing, and in a text the --fill of its letters: Chromium does
  not paint a text's background through letters that move, so each paints its
  part (subtitle_styles/host.js says where it is).
- A way is the CSS offset-path. It sets off from where the layer is, so that
  0% of it is the layer's own place: it comes in along it backwards, and
  leaves along it.

Like theme_design's gestures, what may be tried on the preview comes as
changes, [(n, property, value)]; `d` is the property of a path's points.
"""

import re

from subtitld.modules import theme_effects, theme_path
from subtitld.modules.theme_design import DRAWING, _back, _times, as_px, css_color, number, px

PEN = '<svg ID NAME><path d="{d}" pathLength="1"/></svg>'
LINE, ACCENT = '#ffffff', '#e5a823'
# A way to begin with: in from the left, over a hill.
WAY = theme_path.parse('M 0 0 C -80 -200 -320 -240 -480 -40')


# --- drawings ------------------------------------------------------------

def path_number(design, n):
    """The number of the <path> of a drawing the pen can change; -1: none."""
    if not 0 <= n < len(design.elements) or design.elements[n].tag != 'svg' or 'viewbox' in design.elements[n].attrs:
        return -1
    drawn = [child for child in design.elements[n].children if child.tag != 'defs']
    if len(drawn) != 1 or drawn[0].tag != 'path' or 'transform' in drawn[0].attrs:
        return -1
    return design.number_of(drawn[0]) if theme_path.parse(drawn[0].attrs.get('d')) else -1


def path(design, n):
    child = path_number(design, n)
    return theme_path.parse(design.elements[child].attrs.get('d')) if child >= 0 else None


def _box_of(drawn):
    """(the path from its box's corner, the corner, its width and height)."""
    left, top, right, bottom = theme_path.bounds(drawn)
    return theme_path.moved(drawn, -left, -top), (left, top), max(1.0, right - left), max(1.0, bottom - top)


def add(design, drawn, name, parent, boxes):
    """A drawing more, `drawn` (a Path) where it is on the stage. Its number."""
    own, (left, top), width, height = _box_of(drawn)
    # A closed one is a surface, an open one a line.
    looks = [('fill', ACCENT), ('stroke', LINE), ('stroke-width', '0')] if drawn.closed else \
        [('fill', 'none'), ('stroke', LINE), ('stroke-width', '8px')]
    n = design.add(PEN.format(d=theme_path.text(own)), name, [
        ('width', px(width)), ('height', px(height)), ('overflow', 'visible'), *looks, ('stroke-linecap', 'round'),
        ('stroke-linejoin', 'round'), ('stroke-dasharray', '1')], parent, boxes)
    holder = (boxes or {}).get(parent)
    whole = design.manifest().get('ignores_position') is True
    design._put(n, {'c': [left + width / 2, top + height / 2], 'w': width, 'h': height}, holder if parent >= 0 else None,
                design._in_line(None, boxes) if parent < 0 and not whole else None)
    return n


def redrawn(design, n, boxes, drawn):
    """Changes that give a drawing the points of `drawn`, from the corner its
    box has now; the box goes round them, and what was drawn stays put."""
    own, (left, top), width, height = _box_of(drawn)
    box = boxes[n]
    home, base = box['home'], box['base']
    wider, taller = width - home['w'], height - home['h']
    middle = left + width / 2 - home['w'] / 2, top + height / 2 - home['h'] / 2
    turned = _back(home['p'], (home['m'][0], home['m'][1])), _back(home['p'], (home['m'][2], home['m'][3]))
    want = _times((*turned[0], *turned[1]), middle)
    grows = design.grows(n, base)
    return [(path_number(design, n), 'd', theme_path.css(own)), (n, 'width', px(width)), (n, 'height', px(height))] + \
        design._shift(n, base, want[0] - grows[0] * wider / 2, want[1] - grows[1] * taller / 2)


def followed(design, changes, boxes):
    """Changes with those that go with them: the points of a drawing, and
    where the way of a layer that turns sets off, with its size."""
    out = list(changes)
    done = {(n, name) for n, name, _value in changes}
    sized = {}
    for n, name, value in changes:
        if name in ('width', 'height') and value is not None and as_px(value):
            sized.setdefault(n, {})[name] = as_px(value)
    for n, size in sized.items():
        home = (boxes.get(n) or {}).get('home')
        if not home or not home['w'] or not home['h']:
            continue
        width, height = size.get('width', home['w']), size.get('height', home['h'])
        child, drawn = path_number(design, n), path(design, n)
        if drawn is not None and (child, 'd') not in done:
            left, top, right, bottom = theme_path.bounds(drawn)
            # From what is drawn, not from the page's rounding of the box.
            by = width / (right - left) if right - left > 0.5 else 1, height / (bottom - top) if bottom - top > 0.5 else 1
            out.append((child, 'd', theme_path.css(theme_path.scaled(drawn, *by))))
        way = way_of(design, n)
        if way is not None and way.nodes[0].at != (0.0, 0.0) and (n, 'offset-path') not in done:
            x, y = way.nodes[0].at
            out.append((n, 'offset-path', theme_path.css(theme_path.moved(way, width / 2 - x, height / 2 - y))))
    return out


# --- what it is painted with ---------------------------------------------

def _painted(design, n):
    """The gradient element a drawing is filled by; None: it is not, or by one
    that is not its own."""
    found = re.fullmatch(r'url\(\s*["\']?#([\w-]+)["\']?\s*\)', design.declared(n, 'fill'))
    element = design.elements[n]
    return next((e for e in design.elements if found and e.attrs.get('id') == found.group(1) and
                 e.tag in ('lineargradient', 'radialgradient') and element.start < e.start < element.end), None)


def gradient(design, n, kind, base=None):
    """The Gradient a layer is filled with; `kind`: the layer's. None: none."""
    if kind == DRAWING:
        element = _painted(design, n)
        return theme_effects.of_svg(element) if element is not None else None
    if kind == 'letters':
        return theme_effects.gradient(design.declared(n, '--fill'))
    said = design.declared(n, 'background-image') or design.declared(n, 'background')
    return theme_effects.gradient(said) or theme_effects.gradient((base or {}).get('background-image'))


def _letters(design, n):
    """The selector of what paints a text's gradient: the smallest pieces the
    page cuts it into, or the text when it is not cut."""
    id_ = design.ensure_id(n)
    return f'#{id_}:not(:has(.word)), #{id_} .word:not(:has(.char)), #{id_} .char'


def set_gradient(design, n, kind, one):
    """A layer filled with a gradient; None: with its plain colour again."""
    if kind == DRAWING:
        _fill_drawing(design, n, one)
    elif kind == 'letters':
        selector = _letters(design, n)
        if one is None:
            for name in ('--fill', '-webkit-text-fill-color'):
                design.set(n, name, None)
            design._cut([(r.start, r.body_end + 1) for r in design.doc.rules if r.prelude == selector])
            return
        design.set(n, '--fill', theme_effects.css_gradient(one))
        design.set(n, '-webkit-text-fill-color', 'transparent')
        if not any(r.prelude == selector for r in design.doc.rules):
            design.add_rule(selector, [
                ('background', 'var(--fill) calc(-1 * var(--at-x, 0px)) calc(-1 * var(--at-y, 0px)) / '
                               'var(--text-width, 100%) var(--text-height, 100%)'), ('background-clip', 'text')])
    elif one is None:
        design.set(n, 'background-image', None)
        if theme_effects.gradient(design.declared(n, 'background-image') or design.declared(n, 'background')):
            design.set(n, 'background-image', 'none')
    else:
        design.set(n, 'background-image', theme_effects.css_gradient(one))


def _fill_drawing(design, n, one):
    element = _painted(design, n)
    if one is None:
        color = element.children[0].attrs.get('stop-color') if element is not None and element.children else ACCENT
        if element is not None:
            start, end = element.start, design._after(element)
            holder = element.parent
            if holder.tag == 'defs' and len(holder.children) == 1:
                start, end = holder.start, design._after(holder)
            design._replace(start, end, '')
        design.set(n, 'fill', color or ACCENT)
        return
    if element is not None:
        design._replace(element.start, design._after(element), theme_effects.svg_gradient(one, element.attrs['id']))
        return
    own = design.free_id(design.ensure_id(n) + '-fill')
    at = design.elements[n].tag_end
    design._replace(at, at, f'<defs>{theme_effects.svg_gradient(one, own)}</defs>')
    design.set(n, 'fill', f'url(#{own})')


def first_gradient(color):
    """A gradient to begin with, from the colour that is there."""
    color = color if color and int(color[1:3], 16) else '#ffe5a823'
    dark = '#' + color[1:3] + ''.join(f'{round(int(color[i:i + 2], 16) * 0.35):02x}' for i in (3, 5, 7))
    return theme_effects.Gradient(theme_effects.LINEAR, 90.0, ((css_color(color), 0.0), (css_color(dark), 1.0)))


# --- masks ---------------------------------------------------------------

def set_mask(design, n, one):
    if one is not None:
        design.set(n, 'mask-image', theme_effects.css_mask(one))
        if one.kind not in theme_effects.FADES:
            design.set(n, 'mask-size', '100% 100%')
        return
    for name in ('mask-image', 'mask-size'):
        design.set(n, name, None)
    if design.declared(n, 'mask-image') not in ('', 'none') or design.declared(n, 'mask'):
        design.set(n, 'mask-image', 'none')


# --- ways ----------------------------------------------------------------

def way_of(design, n):
    """The Path a layer may move along; None: none this can change."""
    found = theme_path.of_css(design.declared(n, 'offset-path'))
    return found if found is not None and len(found.nodes) > 1 else None


def turns(design, n):
    """Whether a layer turns as its way does."""
    return 'auto' in design.declared(n, 'offset-rotate') or way_of(design, n) is not None and not design.declared(n, 'offset-rotate')


def way_changes(design, n, box, way, turning):
    """Changes that give a layer a way, from where it is. One that turns does
    so about its middle; a text, whose size is not the same in each title,
    about the corner that is."""
    sure = turning and all(as_px(design.declared(n, name)) for name in ('width', 'height'))
    start = (box['home']['w'] / 2, box['home']['h'] / 2) if sure else (0.0, 0.0)
    way = theme_path.moved(way, start[0] - way.nodes[0].at[0], start[1] - way.nodes[0].at[1])
    angle = -theme_path.start_angle(way)
    return [(n, 'offset-path', theme_path.css(way)), (n, 'offset-anchor', 'auto' if sure else '0 0'),
            (n, 'offset-rotate', f'auto {number(angle)}deg' if turning else '0deg')]


def start_way(design, n, way=WAY):
    """A way to begin with, for a layer that has none."""
    for one in way_changes(design, n, None, way, False):
        design.set(*one)


def drop_way(design, n):
    for name in ('offset-path', 'offset-anchor', 'offset-rotate', 'offset-distance'):
        design.set(n, name, None)
    if design.declared(n, 'offset-path') not in ('', 'none'):
        design.set(n, 'offset-path', 'none')

