"""Remove green screen's settings (modules.video_layer_key), in its section
of a video layer's pile (interface.video_layer_pile): KeyEditor, and the
picture of the file its colour is picked from with a click (ScreenPicker).

Added, the screen's colour is found in the Video it works on (`found_in`).
A slider being dragged shows in the preview at once (`previewing`) and is
kept once let go (`changed`), one step to undo. Show what is kept is only
looked at: never kept, and over when its section closes or is left.
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QCheckBox, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget

from subtitld.interface import utils
from subtitld.interface.translation import _
from subtitld.interface.video_layer_fill import ask_color, paint
from subtitld.modules import video_layer_key, video_layer_media

SLIDERS = ('strength', 'softness', 'spill')
PICTURE = (640, 400)        # the picker's, at most
AROUND = 3                  # pixels around the one clicked its colour is the middle of


def frame_of(settings, into=None, most=PICTURE):
    """A frame of the file with its screen, `most` at most: the one showing
    `into` seconds from the layer's start, else one a third of the way in;
    a null QImage when it cannot be read."""
    from subtitld.modules import video_layer_builtin
    width, height = int(settings.get('width') or 0), int(settings.get('height') or 0)
    if width <= 0 or height <= 0:
        from PySide6.QtGui import QImage
        return QImage()
    _x, _y, w, h = video_layer_builtin.fitted(width, height, (0, 0) + tuple(most))
    at = video_layer_media.clip_time(into, settings) if into is not None else None
    return video_layer_media.first_frame(settings, (max(2, int(w) // 2 * 2), max(2, int(h) // 2 * 2)), at=at)


def found_in(video, into=None):
    """The colour of the screen in the file of a Video's settings, or None."""
    return video_layer_key.guess(frame_of(video, into, (320, 320))) if video else None


class ScreenPicture(QWidget):
    """The file's picture; `picked('#rrggbb')` where it is clicked. (No
    QLabel: a SimpleDialog of labels alone is one of text, and as narrow.)"""

    picked = Signal(str)

    def __init__(self, image, parent=None):
        super().__init__(parent)
        self.setObjectName('video_layer_key_picture')
        self.image = image
        self.setFixedSize(image.size())
        self.setCursor(Qt.CrossCursor)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.drawImage(0, 0, self.image)
        painter.end()

    def color_at(self, x, y):
        """The middle colour of the pixels around one: a screen has noise."""
        near = [self.image.pixelColor(column, row)
                for row in range(max(0, y - AROUND), min(self.image.height(), y + AROUND + 1))
                for column in range(max(0, x - AROUND), min(self.image.width(), x + AROUND + 1))]
        if not near:
            return None
        middle = [sorted(getattr(color, part)() for color in near)[len(near) // 2] for part in ('red', 'green', 'blue')]
        return QColor(*middle).name()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            color = self.color_at(int(event.position().x()), int(event.position().y()))
            if color:
                self.picked.emit(color)


class ScreenPicker(utils.SimpleDialog):
    """Click the screen: `color` is then its colour."""

    def __init__(self, parent, image):
        super().__init__(parent, title=_('video_layer.key.pick_title'))
        self.setObjectName('video_layer_key_picker')
        self.color = None
        self.picture = ScreenPicture(image)
        self.picture.picked.connect(self._picked)
        self.content.layout().addWidget(self.picture, 0, Qt.AlignHCenter)
        # All of it, on a small screen too (Qt opens a dialog at two thirds of the screen's width at most).
        margins = self.content.layout().contentsMargins()
        self.setMinimumWidth(image.width() + margins.left() + margins.right() + 2)
        self.accept_button.hide()
        self.reject_button.setText(_('title_bar.close'))

    def _picked(self, color):
        self.color = color
        self.accept()


def ask_screen(parent, settings, into=None):
    """The colour clicked in the file's picture, or None."""
    image = frame_of(settings, into)
    if image.isNull():
        return None
    picker = ScreenPicker(parent.window(), image)
    try:
        return picker.color if picker.exec() else None
    finally:
        picker.deleteLater()


class KeyEditor(QWidget):
    """`video()` gives the settings of the Video it works on, or None;
    `into()`, how far the playhead is into the layer, in seconds, or None.
    `changed(settings)` after a change, `previewing(settings)` while one is
    tried, `preview_ended` when that ends with nothing kept."""

    changed = Signal(dict)
    previewing = Signal(dict)
    preview_ended = Signal()

    def __init__(self, settings, video=None, into=None, parent=None):
        super().__init__(parent)
        self.setObjectName('video_layer_key')
        self.settings = video_layer_key.clean(settings or {})
        self.settings.pop('matte', None)
        self.video, self.into = video or (lambda: None), into or (lambda: None)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 8)
        layout.setSpacing(6)
        self.controls = QWidget()
        grid = QGridLayout(self.controls)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)
        label = QLabel(_('video_layer.key.color'))
        label.setProperty('class', 'widget_label')
        grid.addWidget(label, 0, 0)
        line = QHBoxLayout()
        line.setSpacing(4)
        self.color = QPushButton(objectName='video_layer_key_color')
        self.color.setProperty('class', 'color_pick_button')
        self.color.setFixedWidth(56)
        self.color.setAccessibleName(_('video_layer.key.color'))
        self.color.setToolTip(_('video_layer.key.color'))
        self.color.clicked.connect(self._ask_color)
        self.pick_button = QPushButton(_('video_layer.key.pick'), objectName='video_layer_key_pick')
        self.pick_button.setToolTip(_('video_layer.key.pick_tip'))
        self.pick_button.clicked.connect(self._pick)
        self.find_button = QPushButton(_('video_layer.key.find'), objectName='video_layer_key_find')
        self.find_button.setToolTip(_('video_layer.key.find_tip'))
        self.find_button.clicked.connect(self._find)
        for button in (self.color, self.pick_button, self.find_button):
            button.setCursor(Qt.PointingHandCursor)
            line.addWidget(button)
        line.addStretch(1)
        grid.addLayout(line, 0, 1, 1, 2)
        self.sliders, self.numbers = {}, {}
        for row, name in enumerate(SLIDERS, 1):
            label = QLabel(_(f'video_layer.key.{name}'))
            label.setProperty('class', 'widget_label')
            slider = QSlider(Qt.Horizontal, objectName=f'video_layer_key_{name}')
            slider.setRange(0, 100)
            slider.setPageStep(10)
            slider.setAccessibleName(_(f'video_layer.key.{name}'))
            number = QLabel()
            number.setMinimumWidth(28)
            number.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            for widget in (label, slider):
                widget.setToolTip(_(f'video_layer.key.{name}_tip'))
            slider.valueChanged.connect(lambda value, name=name: self._slid(name, value))
            slider.sliderReleased.connect(lambda name=name: self._set(**{name: float(self.sliders[name].value())}))
            grid.addWidget(label, row, 0)
            grid.addWidget(slider, row, 1)
            grid.addWidget(number, row, 2)
            self.sliders[name], self.numbers[name] = slider, number
        self.matte_box = QCheckBox(_('video_layer.key.matte'), objectName='video_layer_key_matte')
        self.matte_box.setToolTip(_('video_layer.key.matte_tip'))
        self.matte_box.toggled.connect(self._look)
        grid.addWidget(self.matte_box, len(SLIDERS) + 1, 0, 1, 3)
        layout.addWidget(self.controls)
        self.note = QLabel(objectName='video_layer_key_note')
        self.note.setWordWrap(True)
        self.note.hide()
        layout.addWidget(self.note)
        if not video_layer_key.available():
            self._say('video_layer.key.needs_engine')
            self.controls.setEnabled(False)
        elif self.video() is None:
            self._say('video_layer.key.no_video')
            self.controls.setEnabled(False)
        self._show()

    def _say(self, words=''):
        self.note.setText(_(words) if words else '')
        self.note.setVisible(bool(words))

    def say_not_found(self):
        """No screen was found in the file: its colour is to be picked."""
        self._say('video_layer.key.not_found')

    def _show(self):
        paint(self.color, self.settings['color'])
        for name, slider in self.sliders.items():
            slider.blockSignals(True)
            slider.setValue(int(round(self.settings[name])))
            slider.blockSignals(False)
            self.numbers[name].setText(str(slider.value()))

    # ------------------------------------------------------------ changing
    def _set(self, **change):
        settings = video_layer_key.clean(dict(self.settings, **change))
        if settings != self.settings:
            self.settings = settings
            self.changed.emit(dict(settings))
            self._show()
        self._try()

    def _try(self, **change):
        """`change` shown, not kept; with none, the settings as they are kept."""
        looking = self.matte_box.isChecked()
        if change or looking:
            self.previewing.emit(video_layer_key.clean(dict(self.settings, matte=looking, **change)))
        else:
            self.preview_ended.emit()

    def _look(self, _on):
        self._try()

    def _slid(self, name, value):
        self.numbers[name].setText(str(value))
        if self.sliders[name].isSliderDown():
            self._try(**{name: float(value)})
        else:                                   # by the keyboard or the wheel: each step is one
            self._set(**{name: float(value)})

    def _find(self):
        color = found_in(self.video(), self.into())
        if color:
            self._say()
            self._set(color=color)
        else:
            self.say_not_found()

    def _pick(self):
        video = self.video()
        color = ask_screen(self, video, self.into()) if video else None
        if color:
            self._say()
            self._set(color=color)

    def _ask_color(self):
        before = self.settings['color']

        def trying(name):
            paint(self.color, name)
            self._try(color=QColor(name).name())
        color = ask_color(before, self, trying)
        if color and QColor(color).name() != before:
            self._set(color=QColor(color).name())
        else:
            paint(self.color, before)
            self._try()

    def _stop_looking(self):
        if self.matte_box.isChecked():
            self.matte_box.blockSignals(True)
            self.matte_box.setChecked(False)
            self.matte_box.blockSignals(False)
            self.preview_ended.emit()

    def hideEvent(self, event):
        super().hideEvent(event)
        # Its section closed, or another layer picked. (Not the window put away.)
        if not event.spontaneous():
            self._stop_looking()
