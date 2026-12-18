"""Shapes kept as SVG (VIDEO_LAYERS_PLAN.md, Shapes): the document of a
Shapes effect, read into the shapes Subtitld edits and written back.

The document is stretched over the whole picture: its viewBox is the
picture, whatever the picture's size (a document Subtitld starts is
`viewBox="0 0 1000 1000" preserveAspectRatio="none"`; one written by hand
keeps its own, drawn as its preserveAspectRatio says).

Each element at its top level is one shape, drawn first to last:

- **Basic forms** Subtitld edits on the preview: a <rect>, <ellipse>,
  <circle> or <polygon> with no transform and a plain fill. A shape is
  {'kind': 'rect' | 'ellipse' | 'polygon', 'x', 'y', 'w', 'h' (its box,
  0..1 of the picture), 'points' (a polygon's, 0..1 of its box), 'color'
  ('#AARRGGBB'), 'softness', 'xml'}. Its other attributes (a stroke,
  rounded corners) are kept as they were.
- **Drawings**: an SVG file brought in, as a <g subtitld:box="x y w h"
  subtitld:viewbox="..."> whose transform lays the file's own viewBox on
  its box; kind 'drawing', its box moved and resized like a form's.
- **Anything else** (a path, a group, text): drawn as it is, kind 'other',
  not edited (it can be taken away).

<defs>, <style> and the like are no shapes: kept, and given to every
shape drawn. Filters and other effects are drawn as far as Qt's SVG
renderer draws them, or not at all.

**Softness** (the edge softened, pixels of a 1080-line picture) is
Subtitld's own: the `subtitld:softness` attribute, not an SVG filter, so
other programs draw the shape with a hard edge.

What comes in is checked first (modules.timeline_svg.check: no DOCTYPE,
scripts, images or links outside it, not too big); a document that fails
is read as no shapes.
"""

import copy
import re
from functools import lru_cache
from xml.etree import ElementTree

SVG = 'http://www.w3.org/2000/svg'
OWN = 'https://subtitld.org/ns/shapes'
ElementTree.register_namespace('', SVG)
ElementTree.register_namespace('subtitld', OWN)

SIDE = 1000.0           # a new document's viewBox side
RECT, ELLIPSE, POLYGON, DRAWING, OTHER = 'rect', 'ellipse', 'polygon', 'drawing', 'other'
FORMS = (RECT, ELLIPSE, POLYGON)
EDITED_BOX = (RECT, ELLIPSE, POLYGON, DRAWING)      # kinds whose box is moved and resized
_NOT_SHAPES = {'defs', 'style', 'title', 'desc', 'metadata', 'namedview', 'sodipodi:namedview'}
_NUMBER = re.compile(r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?')


def _local(tag):
    return str(tag).rsplit('}', 1)[-1]


def _number(value, default=0.0):
    found = _NUMBER.match(str(value or '').strip())
    try:
        return float(found.group(0)) if found else default
    except ValueError:
        return default


def _fmt(value):
    text = f'{value:.3f}'.rstrip('0').rstrip('.')
    return text if text not in ('', '-0') else '0'


def empty():
    return (f'<svg xmlns="{SVG}" xmlns:subtitld="{OWN}" viewBox="0 0 {_fmt(SIDE)} {_fmt(SIDE)}" '
            f'preserveAspectRatio="none"/>')


# --------------------------------------------------------------------------- #
# Reading                                                                     #
# --------------------------------------------------------------------------- #
def _checked_root(text):
    """The document's root element, or None when it is not one Subtitld draws."""
    if not isinstance(text, str) or not text.strip():
        return None
    data = text.encode('utf-8')
    try:
        from subtitld.modules import timeline_svg
        timeline_svg.check(data)
    except Exception:       # ShapeError, or Qt not there to ask
        return None
    try:
        return ElementTree.fromstring(data)
    except ElementTree.ParseError:
        return None


def view_box(root):
    """(x, y, width, height) of a root <svg>'s viewBox (its width and height
    when it has none; SIDE square when it has neither)."""
    numbers = [_number(part, None) for part in re.split(r'[\s,]+', (root.get('viewBox') or '').strip()) if part]
    if len(numbers) == 4 and None not in numbers and numbers[2] > 0 and numbers[3] > 0:
        return tuple(numbers)
    width, height = _number(root.get('width'), 0.0), _number(root.get('height'), 0.0)
    if width > 0 and height > 0:
        return 0.0, 0.0, width, height
    return 0.0, 0.0, SIDE, SIDE


def _style(element):
    out = {}
    for part in (element.get('style') or '').split(';'):
        if ':' in part:
            key, value = part.split(':', 1)
            out[key.strip().lower()] = value.strip()
    return out


def _fill(element):
    """'#AARRGGBB' of a plain fill, or None (none, a gradient, currentColor...)."""
    from PySide6.QtGui import QColor
    style = _style(element)
    value = style.get('fill', element.get('fill', 'black')).strip()
    if not value or value.lower() in ('none', 'currentcolor', 'inherit', 'transparent') or 'url(' in value.lower():
        return None
    color = QColor(value)
    if not color.isValid():
        return None
    alpha = color.alphaF()
    for name in ('fill-opacity', 'opacity'):
        raw = style.get(name, element.get(name))
        if raw is not None:
            alpha *= min(max(_number(raw, 1.0), 0.0), 1.0)
    color.setAlphaF(alpha)
    return color.name(QColor.HexArgb)


def _softness(element):
    return min(max(_number(element.get(f'{{{OWN}}}softness'), 0.0), 0.0), 200.0)


def _shape_of(element, box):
    """An element at the top level as a shape (see above)."""
    vx, vy, vw, vh = box
    tag = _local(element.tag)
    xml = ElementTree.tostring(element, encoding='unicode')
    if tag == 'g' and element.get(f'{{{OWN}}}box'):
        numbers = [_number(part) for part in element.get(f'{{{OWN}}}box').split()]
        if len(numbers) == 4:
            x, y, w, h = numbers
            return {'kind': DRAWING, 'x': x, 'y': y, 'w': w, 'h': h, 'softness': _softness(element), 'xml': xml}
    color = _fill(element)
    plain = color is not None and not element.get('transform') and 'transform' not in _style(element)
    shape = None
    if plain and tag == 'rect':
        shape = {'kind': RECT, 'x': (_number(element.get('x')) - vx) / vw, 'y': (_number(element.get('y')) - vy) / vh,
                 'w': _number(element.get('width')) / vw, 'h': _number(element.get('height')) / vh}
    elif plain and tag in ('ellipse', 'circle'):
        rx = _number(element.get('r' if tag == 'circle' else 'rx'))
        ry = _number(element.get('r' if tag == 'circle' else 'ry'))
        cx, cy = _number(element.get('cx')), _number(element.get('cy'))
        shape = {'kind': ELLIPSE, 'x': (cx - rx - vx) / vw, 'y': (cy - ry - vy) / vh, 'w': 2 * rx / vw, 'h': 2 * ry / vh}
    elif plain and tag == 'polygon':
        numbers = [float(n) for n in _NUMBER.findall(element.get('points') or '')]
        points = [((numbers[i] - vx) / vw, (numbers[i + 1] - vy) / vh) for i in range(0, len(numbers) - 1, 2)]
        if len(points) >= 3:
            xs, ys = [p[0] for p in points], [p[1] for p in points]
            x, y, w, h = min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)
            shape = {'kind': POLYGON, 'x': x, 'y': y, 'w': w, 'h': h,
                     'points': [[round((px - x) / w, 4) if w else 0.0, round((py - y) / h, 4) if h else 0.0]
                                for px, py in points]}
    if shape is None or shape['w'] <= 0 or shape['h'] <= 0:
        return {'kind': OTHER, 'softness': _softness(element), 'xml': xml}
    shape.update(color=color, softness=_softness(element), xml=xml)
    for key in ('x', 'y', 'w', 'h'):
        shape[key] = round(shape[key], 4)
    return shape


@lru_cache(maxsize=64)
def _read(text):
    root = _checked_root(text)
    if root is None:
        return None, ()
    box = view_box(root)
    shapes = tuple(_shape_of(element, box) for element in root
                   if _local(element.tag).lower() not in _NOT_SHAPES and not str(element.tag).startswith('{http://'
                                                                                                             'sodipodi'))
    return root, shapes


def shapes(text):
    """The shapes of a document (see above), first to last; [] for one that
    is not one Subtitld draws."""
    return [copy.deepcopy(shape) for shape in _read(text)[1]]


def valid(text):
    return _read(text)[0] is not None


# --------------------------------------------------------------------------- #
# Writing                                                                     #
# --------------------------------------------------------------------------- #
def _element(xml, tag):
    element = None
    if xml:
        try:
            element = ElementTree.fromstring(xml)
        except ElementTree.ParseError:
            element = None
    if element is None or _local(element.tag) != tag:
        attributes = dict(element.attrib) if element is not None else {}
        element = ElementTree.Element(f'{{{SVG}}}{tag}', attributes)
    return element


def _drop_style(element, *names):
    style = _style(element)
    if not style:
        return
    kept = '; '.join(f'{key}: {value}' for key, value in style.items() if key not in names)
    if kept:
        element.set('style', kept)
    else:
        element.attrib.pop('style', None)


def _set_softness(element, softness):
    if softness and softness >= 0.5:
        element.set(f'{{{OWN}}}softness', _fmt(softness))
    else:
        element.attrib.pop(f'{{{OWN}}}softness', None)


def _form(shape, box):
    """A basic form (cleaned) as its element, its other attributes kept."""
    from PySide6.QtGui import QColor
    vx, vy, vw, vh = box
    kind = shape['kind']
    x, y, w, h = vx + shape['x'] * vw, vy + shape['y'] * vh, shape['w'] * vw, shape['h'] * vh
    tag = {RECT: 'rect', ELLIPSE: 'ellipse', POLYGON: 'polygon'}[kind]
    element = _element(shape.get('xml'), tag)
    for name in ('x', 'y', 'width', 'height', 'cx', 'cy', 'r', 'rx', 'ry', 'points', 'fill', 'fill-opacity'):
        if not (kind == RECT and name in ('rx', 'ry')):
            element.attrib.pop(name, None)
    _drop_style(element, 'fill', 'fill-opacity')
    if kind == RECT:
        element.set('x', _fmt(x))
        element.set('y', _fmt(y))
        element.set('width', _fmt(w))
        element.set('height', _fmt(h))
    elif kind == ELLIPSE:
        element.set('cx', _fmt(x + w / 2))
        element.set('cy', _fmt(y + h / 2))
        element.set('rx', _fmt(w / 2))
        element.set('ry', _fmt(h / 2))
    else:
        element.set('points', ' '.join(f'{_fmt(x + px * w)},{_fmt(y + py * h)}' for px, py in shape['points']))
    color = QColor(shape['color'])
    element.set('fill', color.name(QColor.HexRgb))
    if color.alpha() < 255:
        element.set('fill-opacity', _fmt(color.alphaF()))
    _set_softness(element, shape.get('softness'))
    return element


def _drawing(shape, box):
    """A drawing's group, its transform laying its own viewBox on its box."""
    vx, vy, vw, vh = box
    element = _element(shape.get('xml'), 'g')
    own = [_number(part) for part in (element.get(f'{{{OWN}}}viewbox') or '').split()]
    if len(own) != 4 or own[2] <= 0 or own[3] <= 0:
        own = [0.0, 0.0, SIDE, SIDE]
    ox, oy, ow, oh = own
    x, y, w, h = shape['x'], shape['y'], shape['w'], shape['h']
    element.set(f'{{{OWN}}}box', ' '.join(_fmt(n) for n in (x, y, w, h)))
    element.set('transform', f'translate({_fmt(vx + x * vw)} {_fmt(vy + y * vh)}) '
                             f'scale({w * vw / ow:.6g} {h * vh / oh:.6g}) translate({_fmt(-ox)} {_fmt(-oy)})')
    _set_softness(element, shape.get('softness'))
    return element


def write(text, shapes_list):
    """The document `text` with `shapes_list` as its shapes, in that order
    (its viewBox, <defs> and the like kept). A new document when `text` is
    not one."""
    root = _read(text)[0]
    root = copy.deepcopy(root) if root is not None else ElementTree.fromstring(empty())
    box = view_box(root)
    kept = [element for element in root
            if _local(element.tag).lower() in _NOT_SHAPES or str(element.tag).startswith('{http://sodipodi')]
    for element in list(root):
        root.remove(element)
    for element in kept:
        root.append(element)
    for shape in shapes_list:
        kind = shape.get('kind')
        if kind in FORMS:
            root.append(_form(shape, box))
        elif kind == DRAWING:
            root.append(_drawing(shape, box))
        else:
            element = _element(shape.get('xml'), 'g') if shape.get('xml') else None
            if element is not None:
                _set_softness(element, shape.get('softness'))
                root.append(element)
    return ElementTree.tostring(root, encoding='unicode')


def drawing(data, box):
    """An SVG file brought in (bytes) as a drawing shape on `box` (x, y, w,
    h of the picture). timeline_svg.ShapeError when it is refused."""
    from subtitld.modules import timeline_svg
    timeline_svg.check(data)
    root = ElementTree.fromstring(data)
    ox, oy, ow, oh = view_box(root)
    group = ElementTree.Element(f'{{{SVG}}}g', {f'{{{OWN}}}viewbox': ' '.join(_fmt(n) for n in (ox, oy, ow, oh))})
    for element in root:
        if _local(element.tag).lower() in ('title', 'metadata', 'namedview') or \
                str(element.tag).startswith('{http://sodipodi'):
            continue
        group.append(element)
    x, y, w, h = box
    return {'kind': DRAWING, 'x': x, 'y': y, 'w': w, 'h': h, 'softness': 0.0,
            'xml': ElementTree.tostring(group, encoding='unicode')}


def natural_aspect(data):
    """Width over height of an SVG file's own viewBox."""
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError:
        return 1.0
    _x, _y, width, height = view_box(root)
    return width / height if height else 1.0


# --------------------------------------------------------------------------- #
# Drawing                                                                     #
# --------------------------------------------------------------------------- #
@lru_cache(maxsize=256)
def _renderer(text, index):
    """A QSvgRenderer of the document's shape `index` alone (with its defs
    and styles), or None."""
    from PySide6.QtCore import QByteArray
    from PySide6.QtSvg import QSvgRenderer
    root = _read(text)[0]
    if root is None:
        return None
    single = copy.deepcopy(root)
    position = -1
    for element in list(single):
        if _local(element.tag).lower() in _NOT_SHAPES or str(element.tag).startswith('{http://sodipodi'):
            continue
        position += 1
        if position != index:
            single.remove(element)
    renderer = QSvgRenderer(QByteArray(ElementTree.tostring(single, encoding='utf-8')))
    if not renderer.isValid():
        return None
    from PySide6.QtCore import Qt
    aspect = (root.get('preserveAspectRatio') or 'xMidYMid').strip().lower()
    renderer.setAspectRatioMode(Qt.IgnoreAspectRatio if aspect.startswith('none') else Qt.KeepAspectRatio)
    return renderer


def paint(painter, text, width, height):
    """The document's shapes drawn with `painter` on a `width` x `height` picture."""
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor, QImage, QPainter
    for index, shape in enumerate(_read(text)[1]):
        renderer = _renderer(text, index)
        if renderer is None:
            continue
        softness = float(shape.get('softness') or 0) * height / 1080.0
        if softness < 0.5:
            renderer.render(painter, QRectF(0, 0, width, height))
            continue
        from subtitld.modules.video_layer_masks import soften
        drawn = QImage(int(width), int(height), QImage.Format_ARGB32_Premultiplied)
        drawn.fill(0)
        inner = QPainter(drawn)
        inner.setRenderHint(QPainter.Antialiasing)
        renderer.render(inner, QRectF(0, 0, width, height))
        inner.end()
        alpha = soften(drawn.convertToFormat(QImage.Format_Alpha8), softness)
        if shape.get('color'):
            # One colour: it fades out past its edge too.
            drawn.fill(QColor(shape['color']))
        inner = QPainter(drawn)
        inner.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        inner.drawImage(0, 0, alpha)
        inner.end()
        painter.drawImage(0, 0, drawn)
