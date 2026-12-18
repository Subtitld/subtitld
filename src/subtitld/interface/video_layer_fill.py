"""Fill's settings (modules.video_layer_builtin), in its section of a video
layer's pile (interface.video_layer_pile): a colour, or a gradient, linear
(its angle) or radial (its centre and size), of any number of colours.

A gradient's colours are stops on a bar (`GradientBar`): a click on the bar
adds one there (the colour the gradient has there), dragging one moves it,
dragging it well off the bar takes it away (two are always kept),
double-clicking one picks its colour, as does the colour button beside the
bar for the one selected.

While a stop is dragged, or a colour tried in the colour dialog,
`previewing(settings)` gives what the preview shows before anything is
kept; `preview_ended` when it is let go or the dialog cancelled (a kept
change comes as `changed`).
"""

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QColorDialog, QComboBox, QDoubleSpinBox, QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout, QWidget)

from subtitld.interface import theme
from subtitld.interface.translation import _
from subtitld.modules import video_layer_builtin as builtin

BAR_HEIGHT = 18
HANDLE = 10
TEAR_OFF = 30       # pixels off the bar a stop is dragged to take it away


def _checkers(painter, rect, size=6):
    painter.save()
    painter.setClipRect(rect)
    painter.fillRect(rect, QColor('#cfd6dc'))
    dark = QColor('#9aa4ad')
    y, row = rect.top(), 0
    while y < rect.bottom():
        x = rect.left() + (size if row % 2 else 0)
        while x < rect.right():
            painter.fillRect(QRectF(x, y, size, size), dark)
            x += 2 * size
        y += size
        row += 1
    painter.restore()


def interpolated(stops, position):
    """The colour a gradient of `stops` has at `position` (0..1)."""
    stops = sorted(stops, key=lambda stop: stop[0])
    if position <= stops[0][0]:
        return QColor(stops[0][1])
    for (left, left_color), (right, right_color) in zip(stops, stops[1:]):
        if left <= position <= right:
            share = 0.0 if right == left else (position - left) / (right - left)
            a, b = QColor(left_color), QColor(right_color)
            return QColor.fromRgbF(*(a_part + (b_part - a_part) * share for a_part, b_part in
                                     zip(a.getRgbF(), b.getRgbF())))
    return QColor(stops[-1][1])


def ask_color(initial, parent, trying):
    """The colour dialog, from `initial`; `trying(color name)` as the colour
    in it changes. The colour picked ('#AARRGGBB'), or None when cancelled."""
    dialog = QColorDialog(QColor(initial), parent)
    dialog.setOption(QColorDialog.ShowAlphaChannel)
    dialog.currentColorChanged.connect(lambda color: color.isValid() and trying(color.name(QColor.HexArgb)))
    if dialog.exec() and dialog.selectedColor().isValid():
        return dialog.selectedColor().name(QColor.HexArgb)
    return None


class GradientBar(QWidget):
    """A gradient's stops on a bar. `changed(stops)` after an edit is let
    go; `selected_changed(index)` when another stop is selected;
    `previewing(stops)` while one is dragged or its colour tried,
    `preview_ended` when that ends with nothing kept."""

    changed = Signal(list)
    selected_changed = Signal(int)
    previewing = Signal(list)
    preview_ended = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.stops = [list(stop) for stop in builtin.DEFAULT_STOPS]
        self.selected = 0
        self.dragging = None        # index being dragged
        self.torn = False
        self.setMinimumWidth(140)
        self.setFixedHeight(BAR_HEIGHT + HANDLE + 4)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(_('video_layer.fill.stops_hint'))
        self.setAccessibleName(_('video_layer.fill.stops'))

    def set_stops(self, stops):
        self.stops = [list(stop) for stop in builtin.clean_stops(stops)]
        self.selected = min(self.selected, len(self.stops) - 1)
        self.update()

    def _bar(self):
        return QRectF(HANDLE / 2, 0, max(1.0, self.width() - HANDLE), BAR_HEIGHT)

    def _x(self, position):
        bar = self._bar()
        return bar.left() + position * bar.width()

    def _position(self, x):
        bar = self._bar()
        return min(1.0, max(0.0, (x - bar.left()) / bar.width()))

    def _stop_at(self, point):
        for index in sorted(range(len(self.stops)), key=lambda i: i != self.selected):
            if abs(self._x(self.stops[index][0]) - point.x()) <= HANDLE / 2 + 2 and point.y() >= BAR_HEIGHT - 4:
                return index
        return None

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        bar = self._bar()
        _checkers(painter, bar)
        gradient = QLinearGradient(bar.topLeft(), bar.topRight())
        for position, color in self.stops:
            gradient.setColorAt(position, QColor(color))
        painter.fillRect(bar, QBrush(gradient))
        painter.setPen(QPen(theme.color(QColor(0, 0, 0, 90)), 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(bar.adjusted(0.5, 0.5, -0.5, -0.5))
        for index, (position, color) in enumerate(self.stops):
            if index == self.dragging and self.torn:
                continue
            x = self._x(position)
            path = QPainterPath(QPointF(x, BAR_HEIGHT - 3))
            path.lineTo(x + HANDLE / 2, BAR_HEIGHT + 3)
            path.lineTo(x + HANDLE / 2, BAR_HEIGHT + HANDLE + 2)
            path.lineTo(x - HANDLE / 2, BAR_HEIGHT + HANDLE + 2)
            path.lineTo(x - HANDLE / 2, BAR_HEIGHT + 3)
            path.closeSubpath()
            painter.setBrush(QColor(color))
            selected = index == self.selected
            painter.setPen(QPen(QColor('#ffffff') if selected else QColor('#20262b'), 2 if selected else 1))
            painter.drawPath(path)
        painter.end()

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        point = event.position()
        index = self._stop_at(point)
        if index is None:
            if point.y() > BAR_HEIGHT + 2:
                return
            position = round(self._position(point.x()), 4)
            self.stops.append([position, interpolated(self.stops, position).name(QColor.HexArgb)])
            self.stops.sort(key=lambda stop: stop[0])
            index = next(i for i, stop in enumerate(self.stops) if stop[0] == position)
            self._select(index)
            self.update()
            self.changed.emit(self.value())
            return
        self._select(index)
        self.dragging, self.torn = index, False
        self.update()

    def mouseMoveEvent(self, event):
        if self.dragging is None:
            return
        point = event.position()
        self.torn = len(self.stops) > 2 and abs(point.y() - (BAR_HEIGHT + HANDLE / 2)) > TEAR_OFF
        self.stops[self.dragging][0] = round(self._position(point.x()), 4)
        self.update()
        shown = [list(stop) for index, stop in enumerate(self.stops) if not (self.torn and index == self.dragging)]
        self.previewing.emit(sorted(shown, key=lambda stop: stop[0]))

    def mouseReleaseEvent(self, event):
        if self.dragging is None:
            return
        index, torn = self.dragging, self.torn
        self.dragging, self.torn = None, False
        moving = self.stops[index]
        if torn:
            del self.stops[index]
            self._select(max(0, index - 1))
        else:
            self.stops.sort(key=lambda stop: stop[0])
            self._select(next(i for i, stop in enumerate(self.stops) if stop is moving))
        self.update()
        self.changed.emit(self.value())

    def mouseDoubleClickEvent(self, event):
        index = self._stop_at(event.position())
        if index is not None:
            self._select(index)
            self.pick_color()

    def _select(self, index):
        if index != self.selected:
            self.selected = index
            self.selected_changed.emit(index)

    def selected_color(self):
        return self.stops[self.selected][1] if self.stops else builtin.DEFAULT_COLOR

    def pick_color(self):
        index, before = self.selected, self.selected_color()

        def trying(name):
            self.stops[index][1] = name
            self.update()
            self.previewing.emit(self.value())
        color = ask_color(before, self, trying)
        self.stops[index][1] = color or before
        self.update()
        self.selected_changed.emit(self.selected)
        if color and color != before:
            self.changed.emit(self.value())
        else:
            self.preview_ended.emit()

    def value(self):
        return [list(stop) for stop in self.stops]


def _color_button(value, label):
    button = QPushButton()
    button.setProperty('class', 'color_pick_button')
    button.setFixedWidth(56)
    button.setAccessibleName(label)
    button.setToolTip(label)
    paint(button, value)
    return button


def paint(button, value):
    button.setStyleSheet('QPushButton { background-color: ' + QColor(value).name(QColor.HexArgb) + ' }')


def _labelled(label, control, unit=None):
    column = QVBoxLayout()
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(2)
    title = QLabel(label)
    title.setProperty('class', 'widget_label')
    column.addWidget(title)
    line = QHBoxLayout()
    line.setContentsMargins(0, 0, 0, 0)
    line.setSpacing(4)
    line.addWidget(control)
    if unit:
        line.addWidget(QLabel(unit))
    line.addStretch(1)
    column.addLayout(line)
    return column


class FillEditor(QWidget):
    """Fill's settings; `changed(settings)` after each change;
    `previewing(settings)` and `preview_ended` as GradientBar's."""

    changed = Signal(dict)
    previewing = Signal(dict)
    preview_ended = Signal()

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = builtin.fill_settings(settings)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 8)
        layout.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.kind = QComboBox()
        for kind, key in ((builtin.COLOR, 'video_layer.fill.color'), (builtin.LINEAR, 'video_layer.fill.linear'),
                          (builtin.RADIAL, 'video_layer.fill.radial')):
            self.kind.addItem(_(key), kind)
        self.kind.setAccessibleName(_('video_layer.fill.kind'))
        self.kind.activated.connect(lambda index: self._set(kind=self.kind.itemData(index)))
        top.addLayout(_labelled(_('video_layer.fill.kind'), self.kind))
        self.color = _color_button(self.settings['color'], _('video_layer.fill.color'))
        self.color.clicked.connect(self._pick_color)
        self.color_column = QWidget()
        self.color_column.setLayout(_labelled(_('video_layer.fill.color'), self.color))
        top.addWidget(self.color_column)
        top.addStretch(1)
        layout.addLayout(top)

        self.gradient = QWidget()
        gradient = QVBoxLayout(self.gradient)
        gradient.setContentsMargins(0, 0, 0, 0)
        gradient.setSpacing(6)
        stops_line = QHBoxLayout()
        stops_line.setSpacing(6)
        self.bar = GradientBar()
        self.bar.changed.connect(lambda stops: self._set(stops=stops))
        self.bar.previewing.connect(lambda stops: self._preview(stops=stops))
        self.bar.preview_ended.connect(self.preview_ended)
        self.bar.selected_changed.connect(lambda _index: paint(self.stop_color, self.bar.selected_color()))
        stops_line.addWidget(self.bar, 1)
        self.stop_color = _color_button(self.bar.selected_color(), _('video_layer.fill.stop_color'))
        self.stop_color.clicked.connect(self.bar.pick_color)
        stops_line.addWidget(self.stop_color, 0, Qt.AlignTop)
        gradient.addLayout(_labelled_widget(_('video_layer.fill.stops'), stops_line))

        numbers = QHBoxLayout()
        numbers.setSpacing(8)
        self.angle = self._number(0, 360, 1, ' °', 'angle')
        self.angle_column = QWidget()
        self.angle_column.setLayout(_labelled(_('video_layer.fill.angle'), self.angle))
        numbers.addWidget(self.angle_column)
        self.center_x = self._number(0, 100, 1, ' %', 'center_x')
        self.center_y = self._number(0, 100, 1, ' %', 'center_y')
        self.radius = self._number(1, 400, 1, ' %', 'radius')
        self.radial_columns = []
        for control, key in ((self.center_x, 'video_layer.fill.center_x'), (self.center_y, 'video_layer.fill.center_y'),
                             (self.radius, 'video_layer.fill.radius')):
            column = QWidget()
            column.setLayout(_labelled(_(key), control))
            numbers.addWidget(column)
            self.radial_columns.append(column)
        numbers.addStretch(1)
        gradient.addLayout(numbers)
        layout.addWidget(self.gradient)
        self.show_settings()

    def _number(self, low, high, step, suffix, name):
        box = QDoubleSpinBox()
        box.setDecimals(0)
        box.setRange(low, high)
        box.setSingleStep(step)
        box.setSuffix(suffix)
        box.setKeyboardTracking(False)
        box.setObjectName(f'video_layer_fill_{name}')
        box.valueChanged.connect(lambda _value: self._numbers_changed())
        return box

    def show_settings(self):
        settings = self.settings
        for widget in (self.kind, self.angle, self.center_x, self.center_y, self.radius):
            widget.blockSignals(True)
        self.kind.setCurrentIndex(max(0, self.kind.findData(settings['kind'])))
        self.angle.setValue(settings['angle'])
        self.center_x.setValue(settings['center'][0] * 100)
        self.center_y.setValue(settings['center'][1] * 100)
        self.radius.setValue(settings['radius'] * 100)
        for widget in (self.kind, self.angle, self.center_x, self.center_y, self.radius):
            widget.blockSignals(False)
        paint(self.color, settings['color'])
        self.bar.set_stops(settings['stops'])
        paint(self.stop_color, self.bar.selected_color())
        solid = settings['kind'] == builtin.COLOR
        self.color_column.setVisible(solid)
        self.gradient.setVisible(not solid)
        self.angle_column.setVisible(settings['kind'] == builtin.LINEAR)
        for column in self.radial_columns:
            column.setVisible(settings['kind'] == builtin.RADIAL)

    def _numbers_changed(self):
        self._set(angle=self.angle.value(), center=[self.center_x.value() / 100, self.center_y.value() / 100],
                  radius=self.radius.value() / 100)

    def _pick_color(self):
        before = self.settings['color']

        def trying(name):
            paint(self.color, name)
            self._preview(color=name)
        color = ask_color(before, self, trying)
        paint(self.color, color or before)
        if color and color != before:
            self._set(color=color)
        else:
            self.preview_ended.emit()

    def _preview(self, **change):
        self.previewing.emit(builtin.fill_settings(dict(self.settings, **change)))

    def _set(self, **change):
        settings = builtin.fill_settings(dict(self.settings, **change))
        if settings == self.settings:
            return
        self.settings = settings
        self.show_settings()
        self.changed.emit(dict(settings))


def _labelled_widget(label, inner):
    column = QVBoxLayout()
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(2)
    title = QLabel(label)
    title.setProperty('class', 'widget_label')
    column.addWidget(title)
    column.addLayout(inner)
    return column
