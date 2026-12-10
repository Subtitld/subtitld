"""The canvas an audio file is shown with, drawn (modules.canvas): a gradient
of its colour, and over it the picture it shows, whole and centred, or, with
no picture, Subtitld's sound mark (four rounded bars), faint in the middle,
saying there is sound here and no picture. The preview draws it under the
subtitles, a .usfx's thumbnail takes it as the video's frame, and an exported
video is made of it (modules.burned_video)."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter

from subtitld.modules import canvas as canvas_module

_cache = {'key': None, 'image': None}

# The sound mark (graphics/cloud_wave_mark.svg), in its own 14-unit box:
# each bar's left edge, top and height; all 1.8 wide, fully rounded.
_MARK_BARS = ((1.1, 4.0, 6.0), (4.1, 1.5, 11.0), (7.1, 3.0, 8.0), (10.1, 5.0, 4.0))
_MARK_BOX = 14.0
_MARK_BAR_WIDTH = 1.8
# The mark's size, a share of the canvas's shorter side, and how much it shows.
_MARK_SHARE = 0.22
_MARK_OPACITY = 0.16


def _picture(data):
    image = QImage()
    if data:
        image.loadFromData(data)
    return image


def _gradient(painter, rect, color):
    """The canvas's colour as a soft gradient: lighter at the top left, deeper
    at the bottom right."""
    base = QColor(color)
    gradient = QLinearGradient(QPointF(rect.left(), rect.top()), QPointF(rect.right(), rect.bottom()))
    gradient.setColorAt(0.0, base.lighter(150))
    gradient.setColorAt(0.55, base)
    gradient.setColorAt(1.0, base.darker(170))
    painter.fillRect(rect, gradient)


def _mark(painter, rect):
    """The sound mark, faint, in the middle of `rect`."""
    side = min(rect.width(), rect.height()) * _MARK_SHARE
    unit = side / _MARK_BOX
    left = rect.center().x() - side / 2.0
    top = rect.center().y() - side / 2.0
    painter.save()
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(255, 255, 255))
    painter.setOpacity(_MARK_OPACITY)
    radius = _MARK_BAR_WIDTH * unit / 2.0
    for x, y, height in _MARK_BARS:
        painter.drawRoundedRect(QRectF(left + x * unit, top + y * unit, _MARK_BAR_WIDTH * unit, height * unit),
                                radius, radius)
    painter.restore()


def image(canvas, video=None):
    """The canvas as a QImage its own size. The last one drawn is kept, as
    the preview asks for it at every frame."""
    picture = canvas_module.shown_picture(canvas, video)
    key = (int(canvas['width']), int(canvas['height']), canvas['color'], hash(picture))
    if _cache['key'] == key and _cache['image'] is not None:
        return _cache['image']
    drawn = QImage(int(canvas['width']), int(canvas['height']), QImage.Format_RGB32)
    rect = QRectF(0, 0, drawn.width(), drawn.height())
    painter = QPainter(drawn)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    _gradient(painter, rect, canvas['color'])
    shown = _picture(picture)
    if shown.isNull():
        _mark(painter, rect)
    else:
        scale = min(drawn.width() / shown.width(), drawn.height() / shown.height())
        width, height = shown.width() * scale, shown.height() * scale
        painter.drawImage(QRectF((drawn.width() - width) / 2.0, (drawn.height() - height) / 2.0, width, height),
                          shown)
    painter.end()
    _cache['key'], _cache['image'] = key, drawn
    return drawn


def save_png(canvas, path, video=None):
    """Write the canvas to `path` as a PNG (for FFmpeg to make a video of)."""
    if not image(canvas, video).save(str(path), 'PNG'):
        raise RuntimeError('Could not write the canvas picture')
    return path


def picture_bytes(path):
    """A picture file chosen for a canvas, as the bytes a project keeps: as
    it is, or, larger than canvas.PICTURE_MAX_SIDE a side, made that size
    (as PNG, or JPEG for a photo). None if it is not a picture."""
    shown = QImage(str(path))
    if shown.isNull():
        return None
    limit = canvas_module.PICTURE_MAX_SIDE
    if max(shown.width(), shown.height()) <= limit:
        with open(path, 'rb') as handle:
            data = handle.read()
        if data[:8] == b'\x89PNG\r\n\x1a\n' or data[:3] == b'\xff\xd8\xff':
            return data
    else:
        shown = shown.scaled(limit, limit, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    if shown.hasAlphaChannel():
        shown.save(buffer, 'PNG')
    else:
        shown.save(buffer, 'JPEG', 92)
    buffer.close()
    return bytes(data)
