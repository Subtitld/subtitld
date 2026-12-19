"""Subtitld's own video layer effects (VIDEO_LAYERS_PLAN.md, Effect piles).

They are named 'subtitld/<effect>' and made here, in the app, without an
add-on: each gives a layer's frames as patches, the way an add-on's
`video.patch` does (modules.video_layer_render).

**Fill** ('subtitld/fill') covers the whole picture, whatever the layer's
region, with a colour or a gradient. Its settings:

    {'kind': 'color' | 'linear' | 'radial',
     'color': '#AARRGGBB',                       # kind 'color'
     'stops': [[0.0, '#AARRGGBB'], ...],         # a gradient's, two or more, 0..1 along it
     'angle': 0.0,                               # linear: degrees, 0 left to right, 90 top to bottom
     'center': [0.5, 0.5], 'radius': 1.0}        # radial: 0..1 of the picture; 1 reaches its corners

Colours may be see-through. It does not read the picture, so a pile with
only it is made without decoding the video.

**Shapes** ('subtitld/shapes') draws shapes over the picture. Its
settings are one SVG document, {'svg': '<svg ...>'}
(modules.video_layer_svg): its rectangles, ellipses and polygons are
edited on the preview (interface.video_layer_region), each a solid colour
with an edge softness of Subtitld's own; anything else in it, an SVG file
brought in included, is drawn as it is. On a mask, where they are is
where the layers through it show. It reads no picture either. (Settings
from before, {'shapes': [...]}, are read as that document.)

**Image** ('subtitld/image') lays a picture file from the computer over
the video, in the layer's region (the whole picture when it has none),
as large as it fits there without changing its shape, in its middle. The
picture is kept in the project, as the canvas's is (modules.canvas), so it
opens the same where the file is not, and a co-editor has it. Its
settings:

    {'data': '<base64 of the PNG or JPEG>', 'name': 'logo.png',
     'width': 400, 'height': 200}                 # the picture's own size, in pixels

A picture larger than PICTURE_MAX_SIDE a side, or PICTURE_MAX_BYTES, is
made smaller when it is brought in (`image_from_file`). What it is drawn from, and what goes into
render keys and the preview's own keys, is its light form (`light`): the
picture named by its content's digest, not carried, as it is megabytes.

**Live**: a pile whose effects switched on are all of LIVE (they read no
picture and are quick to draw) is drawn by the preview itself, straight
from its settings (`live_image`), so a change shows at once; its render is
still made, for the layers above that read it and for exports. While a
control is being dragged, `preview(uid, settings)` gives the settings
shown before they are kept (`end_preview(uid)`).
"""

import base64
import hashlib
import math
import threading
from collections import OrderedDict

FILL = 'subtitld/fill'
COLOR, LINEAR, RADIAL = 'color', 'linear', 'radial'
KINDS = (COLOR, LINEAR, RADIAL)
DEFAULT_COLOR = '#ff000000'
DEFAULT_STOPS = [[0.0, '#ff000000'], [1.0, '#ffffffff']]


def _color(value, default):
    from PySide6.QtGui import QColor
    color = QColor(str(value or ''))
    return color.name(QColor.HexArgb) if color.isValid() else default


def _number(value, default, low=None, high=None):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number:
        return default
    if low is not None:
        number = max(low, number)
    if high is not None:
        number = min(high, number)
    return number


def clean_stops(stops):
    """A gradient's stops, [[position 0..1, '#AARRGGBB'], ...], in order, two
    or more (the default black to white when there are not)."""
    out = []
    for stop in stops if isinstance(stops, (list, tuple)) else ():
        try:
            position, color = stop
        except (TypeError, ValueError):
            continue
        position = _number(position, None, 0.0, 1.0)
        if position is None:
            continue
        out.append([round(position, 4), _color(color, DEFAULT_COLOR)])
    out.sort(key=lambda stop: stop[0])
    return out if len(out) >= 2 else [list(stop) for stop in DEFAULT_STOPS]


def fill_settings(settings):
    """Fill's settings, cleaned, every one there."""
    settings = settings if isinstance(settings, dict) else {}
    kind = settings.get('kind') if settings.get('kind') in KINDS else COLOR
    center = settings.get('center')
    if not (isinstance(center, (list, tuple)) and len(center) == 2):
        center = [0.5, 0.5]
    return {'kind': kind, 'color': _color(settings.get('color'), DEFAULT_COLOR),
            'stops': clean_stops(settings.get('stops')),
            'angle': round(_number(settings.get('angle'), 0.0) % 360.0, 3),
            'center': [round(_number(center[0], 0.5, 0.0, 1.0), 4), round(_number(center[1], 0.5, 0.0, 1.0), 4)],
            'radius': round(_number(settings.get('radius'), 1.0, 0.01, 4.0), 4)}


def brush(settings, width, height):
    """The QBrush Fill paints a `width` x `height` picture with."""
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QBrush, QColor, QLinearGradient, QRadialGradient
    settings = fill_settings(settings)
    if settings['kind'] == COLOR:
        return QBrush(QColor(settings['color']))
    if settings['kind'] == LINEAR:
        angle = math.radians(settings['angle'])
        dx, dy = math.cos(angle), math.sin(angle)
        # Along the angle, from the picture's first corner to its last.
        half = (abs(dx) * width + abs(dy) * height) / 2
        middle = QPointF(width / 2, height / 2)
        gradient = QLinearGradient(middle - QPointF(dx * half, dy * half), middle + QPointF(dx * half, dy * half))
    else:
        center = QPointF(settings['center'][0] * width, settings['center'][1] * height)
        gradient = QRadialGradient(center, settings['radius'] * math.hypot(width, height) / 2)
    for position, color in settings['stops']:
        gradient.setColorAt(position, QColor(color))
    return QBrush(gradient)


SHAPES = 'subtitld/shapes'
RECT, ELLIPSE, POLYGON = 'rect', 'ellipse', 'polygon'
SHAPE_KINDS = (RECT, ELLIPSE, POLYGON)
SHAPE_COLOR = '#ffffffff'
MAX_SOFTNESS = 200.0
REFERENCE_HEIGHT = 1080.0
DEFAULT_POINTS = [[0.5, 0.0], [1.0, 1.0], [0.0, 1.0]]


def new_shape(kind=RECT, color=SHAPE_COLOR, offset=0):
    """A shape in the middle of the picture (`offset` more shapes before it: a little lower and to the right)."""
    shift = min(0.3, 0.04 * offset)
    return clean_shape({'kind': kind, 'x': 0.3 + shift, 'y': 0.3 + shift, 'w': 0.4, 'h': 0.4, 'color': color})


def clean_points(points):
    out = []
    for point in points if isinstance(points, (list, tuple)) else ():
        try:
            x, y = point
        except (TypeError, ValueError):
            continue
        x, y = _number(x, None, 0.0, 1.0), _number(y, None, 0.0, 1.0)
        if x is not None and y is not None:
            out.append([round(x, 4), round(y, 4)])
    return out if len(out) >= 3 else [list(point) for point in DEFAULT_POINTS]


def clean_shape(shape):
    """One shape, cleaned (its box kept inside the picture, at least 1% of it)."""
    shape = shape if isinstance(shape, dict) else {}
    kind = shape.get('kind') if shape.get('kind') in SHAPE_KINDS else RECT
    w = _number(shape.get('w'), 0.4, 0.01, 1.0)
    h = _number(shape.get('h'), 0.4, 0.01, 1.0)
    x = _number(shape.get('x'), 0.3, 0.0, 1.0 - w)
    y = _number(shape.get('y'), 0.3, 0.0, 1.0 - h)
    out = {'kind': kind, 'x': round(x, 4), 'y': round(y, 4), 'w': round(w, 4), 'h': round(h, 4),
           'color': _color(shape.get('color'), SHAPE_COLOR),
           'softness': round(_number(shape.get('softness'), 0.0, 0.0, MAX_SOFTNESS), 2)}
    if kind == POLYGON:
        out['points'] = clean_points(shape.get('points'))
    return out


def shapes_settings(settings):
    """Shapes' settings, cleaned: {'svg': its document} (a document that is
    not one Subtitld draws is no shapes; the list of shapes from before is
    written as one)."""
    from subtitld.modules import video_layer_svg
    settings = settings if isinstance(settings, dict) else {}
    text = settings.get('svg')
    if isinstance(text, str) and video_layer_svg.valid(text):
        return {'svg': text}
    old = settings.get('shapes')
    old = [clean_shape(shape) for shape in old] if isinstance(old, (list, tuple)) else []
    return {'svg': video_layer_svg.write(None, old)}


def shapes_of(settings):
    """Shapes' shapes (modules.video_layer_svg), first to last."""
    from subtitld.modules import video_layer_svg
    return video_layer_svg.shapes(shapes_settings(settings)['svg'])


def with_shapes(settings, shapes):
    """Shapes' settings with `shapes` as its shapes: basic forms cleaned,
    the rest kept as it is."""
    from subtitld.modules import video_layer_svg
    cleaned = [dict(clean_shape(shape), xml=shape.get('xml')) if shape.get('kind') in SHAPE_KINDS else dict(shape)
               for shape in shapes]
    for shape in cleaned:
        if shape.get('kind') == video_layer_svg.DRAWING:
            for key, low in (('w', 0.01), ('h', 0.01)):
                shape[key] = round(min(max(float(shape[key]), low), 1.0), 4)
            shape['x'] = round(min(max(float(shape['x']), 0.0), 1.0 - shape['w']), 4)
            shape['y'] = round(min(max(float(shape['y']), 0.0), 1.0 - shape['h']), 4)
            shape['softness'] = round(_number(shape.get('softness'), 0.0, 0.0, MAX_SOFTNESS), 2)
    return {'svg': video_layer_svg.write(shapes_settings(settings)['svg'], cleaned)}


def paint_shapes(painter, settings, width, height):
    """Shapes drawn with `painter` on a `width` x `height` picture, first to last."""
    from subtitld.modules import video_layer_svg
    video_layer_svg.paint(painter, shapes_settings(settings)['svg'], width, height)


def fill_image(settings, width, height):
    """Fill's picture: a QImage (ARGB32) the picture's size."""
    from PySide6.QtGui import QImage, QPainter
    image = QImage(max(1, int(width)), max(1, int(height)), QImage.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    painter.fillRect(image.rect(), brush(settings, image.width(), image.height()))
    painter.end()
    return image


def png(image):
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    image.save(buffer, 'PNG')
    buffer.close()
    return bytes(data)


IMAGE = 'subtitld/image'
# A picture kept in a project is not larger than this a side (as a canvas's).
PICTURE_MAX_SIDE = 3840
# Nor larger than this, in bytes: its base64 stays under the 10 MB a text of a project's XML may have.
PICTURE_MAX_BYTES = 6_000_000
_digests = OrderedDict()     # base64 text -> its digest (the text kept: its hash is worked out once)
_pictures = OrderedDict()    # digest -> base64 text, for picture() of a light form
_decoded = OrderedDict()     # digest -> QImage
_pictures_lock = threading.Lock()   # the preview's threads draw masks too
TEXTS_KEPT = 64              # only references to the project's own texts
PICTURES_KEPT = 6            # decoded, a 4K picture is 33 MB


def _keep(cache, key, value, most):
    cache[key] = value
    cache.move_to_end(key)
    while len(cache) > most:
        cache.popitem(last=False)
    return value


def digest(data):
    """The digest of an Image's picture (its base64 text), '' for none."""
    if not isinstance(data, str) or not data:
        return ''
    with _pictures_lock:
        found = _digests.get(data)
        if found is None:
            found = hashlib.sha256(data.encode('ascii', 'replace')).hexdigest()[:32]
        _keep(_digests, data, found, TEXTS_KEPT)
        _keep(_pictures, found, data, TEXTS_KEPT)
    return found


def image_settings(settings):
    """Image's settings, cleaned: its picture, its file's name and its size."""
    settings = settings if isinstance(settings, dict) else {}
    data = settings.get('data')
    out = {'data': data if isinstance(data, str) else '', 'name': str(settings.get('name') or '')[:255]}
    for key in ('width', 'height'):
        try:
            out[key] = max(0, int(settings.get(key) or 0))
        except (TypeError, ValueError):
            out[key] = 0
    return out


def light(effect_id, settings):
    """`settings` as keys and comparisons take them: an Image's picture by
    its digest (`'image'`), not carried; any other effect's as they are."""
    if effect_id != IMAGE or not isinstance(settings, dict) or 'data' not in settings:
        return settings
    out = {key: value for key, value in settings.items() if key != 'data'}
    out['image'] = digest(settings.get('data'))
    return out


def picture(settings):
    """An Image's picture, a QImage (null when it has none or it cannot be
    read), from its settings or their light form."""
    from PySide6.QtGui import QImage
    settings = settings if isinstance(settings, dict) else {}
    key = settings.get('image') if 'data' not in settings else digest(settings.get('data'))
    if not key:
        return QImage()
    with _pictures_lock:
        if key in _decoded:
            _decoded.move_to_end(key)
            return _decoded[key]
        data = settings.get('data') if 'data' in settings else _pictures.get(key)
    image = QImage()
    if data:
        try:
            image = QImage.fromData(base64.b64decode(data))
        except ValueError:
            image = QImage()
    if image.isNull():
        return image
    with _pictures_lock:
        return _keep(_decoded, key, image, PICTURES_KEPT)


def image_from_file(path):
    """(settings, '') for Image from the picture file at `path`, or (None,
    why not). A picture larger than PICTURE_MAX_SIDE a side is made that
    large; one that is not PNG or JPEG is kept as PNG."""
    import os
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImageIOHandler, QImageReader
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)       # a photo's EXIF turn
    found = bytes(reader.format()).decode('ascii', 'replace').lower()
    image = reader.read()
    if image.isNull():
        return None, reader.errorString() or 'not a picture'
    name = os.path.basename(str(path))
    # A photo turned by its EXIF is kept turned: its own bytes would show it as it was taken.
    turned = reader.transformation() != QImageIOHandler.TransformationNone
    if max(image.width(), image.height()) > PICTURE_MAX_SIDE:
        image = image.scaled(PICTURE_MAX_SIDE, PICTURE_MAX_SIDE, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        data = _encode(image, found)
    elif found in ('png', 'jpeg', 'jpg') and not turned:
        try:
            with open(path, 'rb') as source:
                data = source.read()
        except OSError as error:
            return None, str(error)
    else:
        data = _encode(image, found)
    # A project's XML reader takes no text longer than 10 MB: smaller until it fits.
    while len(data) > PICTURE_MAX_BYTES and min(image.width(), image.height()) > 16:
        image = image.scaled(int(image.width() * 0.8), int(image.height() * 0.8), Qt.KeepAspectRatio,
                             Qt.SmoothTransformation)
        data = _encode(image, found)
    return image_settings({'data': base64.b64encode(data).decode('ascii'), 'name': name,
                           'width': image.width(), 'height': image.height()}), ''


def _encode(image, found):
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    if found in ('jpeg', 'jpg') and not image.hasAlphaChannel():
        image.save(buffer, 'JPEG', 92)
    else:
        image.save(buffer, 'PNG')
    buffer.close()
    return bytes(data)


def fitted(width, height, box):
    """(x, y, w, h): a `width` x `height` picture as large as it fits in
    `box` (x, y, w, h) without changing its shape, in its middle."""
    bx, by, bw, bh = box
    if width <= 0 or height <= 0 or bw <= 0 or bh <= 0:
        return bx, by, bw, bh
    scale = min(bw / width, bh / height)
    w, h = width * scale, height * scale
    return bx + (bw - w) / 2, by + (bh - h) / 2, w, h


def natural_region(width, height, picture_width, picture_height, most=0.9):
    """The region (0..1 of a `picture_width` x `picture_height` video) a
    `width` x `height` picture takes at its own size, in the middle; made
    smaller to `most` of the video's width and height when it is larger."""
    if width <= 0 or height <= 0 or picture_width <= 0 or picture_height <= 0:
        return None
    scale = min(1.0, most * picture_width / width, most * picture_height / height)
    w, h = width * scale / picture_width, height * scale / picture_height
    return {'x': round((1 - w) / 2, 6), 'y': round((1 - h) / 2, 6), 'w': round(w, 6), 'h': round(h, 6)}


def paint_image(painter, settings, width, height):
    """Image's picture drawn with `painter` on a `width` x `height` picture,
    in its settings' 'region' (0..1; the whole picture without one)."""
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QPainter
    image = picture(settings)
    if image.isNull():
        return
    region = settings.get('region') if isinstance(settings, dict) else None
    if isinstance(region, dict):
        box = (region['x'] * width, region['y'] * height, region['w'] * width, region['h'] * height)
    else:
        box = (0.0, 0.0, float(width), float(height))
    x, y, w, h = fitted(image.width(), image.height(), box)
    painter.save()
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
    painter.drawImage(QRectF(x, y, w, h), image)
    painter.restore()


def with_region(effect_id, settings, region):
    """`settings` with the layer's region where the effect is drawn in it (Image)."""
    if effect_id != IMAGE:
        return settings
    from subtitld.modules import cue_kinds
    return dict(settings or {}, region=cue_kinds.clean_region(region))


def patches(effect_id, settings, width, height, first, end, region=None):
    """[(frame, (x, y, w, h), bytes, codec)] of Subtitld's own effect
    `effect_id` for frames `first` up to `end` of a `width` x `height`
    picture; `region`, the layer's, for one drawn in it (Image)."""
    if effect_id in LIVE:
        settings = with_region(effect_id, settings, region)
        data = png(live_image([(effect_id, settings)], width, height))
        return [(frame, (0, 0, int(width), int(height)), data, 'png') for frame in range(first, end)]
    raise ValueError(f'{effect_id} is not one of Subtitld\'s effects')


LIVE = (FILL, SHAPES, IMAGE)
_previewing = {}


def preview(uid, settings):
    """Pile entry `uid` is shown with `settings` until end_preview(uid) (a
    control being dragged: nothing kept yet)."""
    _previewing[str(uid)] = dict(settings)


def end_preview(uid=None):
    if uid is None:
        _previewing.clear()
    else:
        _previewing.pop(str(uid), None)


def live(cue):
    """Whether the preview draws `cue`'s pile itself (see above)."""
    from subtitld.modules import video_layer_chain
    items = video_layer_chain.active(cue)
    return bool(items) and all(item['id'] in LIVE for item in items)


def live_settings(cue, previews=True):
    """[(effect id, settings)] the preview draws `cue` with, previews
    included (`previews`): each in its light form (an Image's picture by its
    digest, with the layer's region), so they are quick to compare."""
    from subtitld.modules import video_layer_chain
    out = []
    for item in video_layer_chain.active(cue):
        settings = (_previewing if previews else {}).get(str(item.get('uid')), item.get('settings'))
        settings = with_region(item['id'], light(item['id'], settings), cue.get('region'))
        out.append((item['id'], settings))
    return out


def live_image(steps, width, height):
    """A live pile's picture (`steps`: live_settings()), each effect over
    the one before: a QImage (ARGB32 premultiplied) the picture's size."""
    from PySide6.QtGui import QImage, QPainter
    image = QImage(max(1, int(width)), max(1, int(height)), QImage.Format_ARGB32_Premultiplied)
    image.fill(0)
    painter = QPainter(image)
    for effect_id, settings in steps:
        if effect_id == FILL:
            painter.fillRect(image.rect(), brush(settings, image.width(), image.height()))
        elif effect_id == SHAPES:
            paint_shapes(painter, settings, image.width(), image.height())
        elif effect_id == IMAGE:
            paint_image(painter, settings, image.width(), image.height())
    painter.end()
    return image


def effects():
    """Subtitld's own effects (video_layer_effects.Effect), in the order they are offered."""
    from subtitld.modules.video_layer_effects import Effect
    from subtitld.interface.translation import _
    return [Effect(id=FILL, name=_('video_layer.effect.fill'), needs_region=False, builtin=True,
                   reads_picture=False),
            Effect(id=SHAPES, name=_('video_layer.effect.shapes'), needs_region=False, builtin=True,
                   reads_picture=False),
            Effect(id=IMAGE, name=_('video_layer.effect.image'), needs_region=False, builtin=True,
                   reads_picture=False)]
