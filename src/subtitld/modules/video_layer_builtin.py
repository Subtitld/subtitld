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
"""

import math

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


def patches(effect_id, settings, width, height, first, end):
    """[(frame, (x, y, w, h), bytes, codec)] of Subtitld's own effect
    `effect_id` for frames `first` up to `end` of a `width` x `height` picture."""
    if effect_id == FILL:
        data = png(fill_image(settings, width, height))
        return [(frame, (0, 0, int(width), int(height)), data, 'png') for frame in range(first, end)]
    raise ValueError(f'{effect_id} is not one of Subtitld\'s effects')


def effects():
    """Subtitld's own effects (video_layer_effects.Effect), in the order they are offered."""
    from subtitld.modules.video_layer_effects import Effect
    from subtitld.interface.translation import _
    return [Effect(id=FILL, name=_('video_layer.effect.fill'), needs_region=False, builtin=True,
                   reads_picture=False)]
