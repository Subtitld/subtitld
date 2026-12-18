"""Shapes' settings (modules.video_layer_builtin), in its section of a video
layer's pile (interface.video_layer_pile): its shapes, one line each (its
number, kind, colour and edge softness, and a button that takes it away),
a button that adds one and one that brings in an SVG file. The shapes are
an SVG document (modules.video_layer_svg): a rectangle, ellipse or polygon
has all of its line; a drawing brought in has its softness; anything else
in the document only its name and the button that takes it away.

One shape is selected (its number pressed). While its section is open and
the video paused, the preview (interface.video_layer_region) shows the
shapes outlined, the selected one with handles: dragged inside, it moves;
by a handle, it is resized; dragged where there is no shape, it is drawn
there again; a press on another shape selects that one. A polygon's points
have handles too, and a double-click adds or takes away one, as on a mask.
While a shape is dragged the preview draws it where it is (`previewing`);
let go, it is kept, one undo step.

`editing(layer)` gives the open editor of `layer`'s Shapes, if any, for
the preview.
"""

import weakref

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QButtonGroup, QComboBox, QDoubleSpinBox, QFileDialog, QHBoxLayout, QLabel, QMessageBox, \
    QPushButton, QVBoxLayout, QWidget

from subtitld.interface.translation import _
from subtitld.interface.video_layer_fill import _color_button, ask_color, paint
from subtitld.modules import session, video_layer_builtin as builtin, video_layer_chain, video_layer_svg

_KIND_NAMES = ((builtin.RECT, 'video_layer.shapes.rect'), (builtin.ELLIPSE, 'video_layer.shapes.ellipse'),
               (builtin.POLYGON, 'video_layer.shapes.polygon'))
_selected = {}          # pile entry uid -> the shape selected (kept while the section is built again)
_editors = []           # weak references to the editors made


def editing(layer):
    """The Shapes editor shown for `layer` (its section open), the last one
    whose shape was picked first; None when there is none."""
    if not isinstance(layer, dict):
        return None
    found = None
    for ref in list(_editors):
        editor = ref()
        if editor is None:
            _editors.remove(ref)
            continue
        try:
            shown = editor.isVisible()
        except RuntimeError:            # its widget is gone
            _editors.remove(ref)
            continue
        if shown and editor.cue_id == layer.get('id'):
            if found is None or editor.picked_at > found.picked_at:
                found = editor
    return found


_picks = [0]


class ShapesEditor(QWidget):
    """Shapes' settings; `changed(settings)` after each change kept,
    `previewing(settings)` while a shape is dragged on the preview,
    `preview_ended` when that ends with nothing kept."""

    changed = Signal(dict)
    previewing = Signal(dict)
    preview_ended = Signal()

    def __init__(self, settings, uid='', cue_id='', parent=None):
        super().__init__(parent)
        self.setObjectName('video_layer_shapes')
        self.settings = builtin.shapes_settings(settings)
        self.items = builtin.shapes_of(self.settings)
        self.uid, self.cue_id = str(uid), cue_id
        _picks[0] += 1
        self.picked_at = _picks[0]
        _editors.append(weakref.ref(self))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 8)
        layout.setSpacing(6)
        self.rows = QVBoxLayout()
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(4)
        layout.addLayout(self.rows)
        line = QHBoxLayout()
        line.setSpacing(6)
        self.add_button = QPushButton('+  ' + _('video_layer.shapes.add'))
        self.add_button.setObjectName('video_layer_shapes_add')
        self.add_button.clicked.connect(self.add)
        line.addWidget(self.add_button)
        self.import_button = QPushButton(_('video_layer.shapes.import'))
        self.import_button.setObjectName('video_layer_shapes_import')
        self.import_button.setToolTip(_('video_layer.shapes.import_tip'))
        self.import_button.clicked.connect(self.ask_import)
        line.addWidget(self.import_button)
        line.addStretch(1)
        layout.addLayout(line)
        self.hint = QLabel(_('video_layer.shapes.hint'))
        self.hint.setWordWrap(True)
        self.hint.setObjectName('video_layer_shapes_hint')
        layout.addWidget(self.hint)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.group.idClicked.connect(self.select)
        self._build()

    # ------------------------------------------------------------ the lines
    @property
    def selected(self):
        count = len(self.items)
        index = _selected.get(self.uid, 0)
        return min(max(index, 0), count - 1) if count else -1

    def editable(self, index):
        """Whether shape `index` is moved and resized on the preview."""
        return 0 <= index < len(self.items) and self.items[index]['kind'] in video_layer_svg.EDITED_BOX

    def _build(self):
        while self.rows.count():
            item = self.rows.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
        for button in self.group.buttons():
            self.group.removeButton(button)
        self.lines = []
        from PySide6.QtCore import QSize
        from subtitld.interface.left_panel_audio import _fx_icon
        for index, shape in enumerate(self.items):
            row = QWidget()
            row.setObjectName('video_layer_shape_row')
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(6)
            number = QPushButton(str(index + 1))
            number.setObjectName('video_layer_shape_number')
            number.setCheckable(True)
            number.setFixedWidth(28)
            number.setToolTip(_('video_layer.shapes.select'))
            number.setAccessibleName(_('video_layer.shapes.select') + f' {index + 1}')
            self.group.addButton(number, index)
            line.addWidget(number)
            found = {'row': row, 'number': number, 'kind': None, 'color': None, 'softness': None}
            if shape['kind'] in builtin.SHAPE_KINDS:
                kind = QComboBox()
                for value, key in _KIND_NAMES:
                    kind.addItem(_(key), value)
                kind.setCurrentIndex(max(0, kind.findData(shape['kind'])))
                kind.setAccessibleName(_('video_layer.shapes.kind'))
                kind.activated.connect(lambda _i, index=index, box=kind: self._set_shape(index, kind=box.currentData()))
                line.addWidget(kind)
                color = _color_button(shape['color'], _('video_layer.shapes.color'))
                color.clicked.connect(lambda _checked=False, index=index: self._pick_color(index))
                line.addWidget(color)
                found.update(kind=kind, color=color)
            else:
                name = QLabel(_('video_layer.shapes.drawing') if shape['kind'] == video_layer_svg.DRAWING
                              else _('video_layer.shapes.other'))
                name.setObjectName('video_layer_shape_name')
                if shape['kind'] != video_layer_svg.DRAWING:
                    name.setToolTip(_('video_layer.shapes.other_tip'))
                    number.setEnabled(False)
                line.addWidget(name)
            if shape['kind'] != video_layer_svg.OTHER:
                softness = QDoubleSpinBox()
                softness.setDecimals(0)
                softness.setRange(0, builtin.MAX_SOFTNESS)
                softness.setSuffix(' px')
                softness.setKeyboardTracking(False)
                softness.setValue(shape.get('softness') or 0)
                softness.setToolTip(_('video_layer.shapes.softness'))
                softness.setAccessibleName(_('video_layer.shapes.softness'))
                softness.valueChanged.connect(lambda value, index=index: self._set_shape(index, softness=value))
                line.addWidget(softness)
                found['softness'] = softness
            line.addStretch(1)
            remove = QPushButton()
            remove.setObjectName('audio_fx_icon_button')
            remove.setIcon(_fx_icon('remove'))
            remove.setIconSize(QSize(12, 12))
            remove.setFixedSize(20, 20)
            remove.setToolTip(_('video_layer.shapes.remove'))
            remove.setAccessibleName(_('video_layer.shapes.remove'))
            remove.clicked.connect(lambda _checked=False, index=index: self.remove(index))
            line.addWidget(remove)
            self.rows.addWidget(row)
            self.lines.append(found)
        if self.editable(self.selected):
            self.group.button(self.selected).setChecked(True)

    # ---------------------------------------------------------- the changes
    def _sync(self):
        """Its settings as the layer has them now (an undo, a co-editor), lines built again when they differ."""
        segments = session.SUBTITLE.segments if session.SUBTITLE is not None else []
        cue = next((item for item in segments if isinstance(item, dict) and item.get('id') == self.cue_id), None)
        entry = video_layer_chain.entry(cue, self.uid) if cue is not None and self.cue_id else None
        if entry is not None:
            stored = builtin.shapes_settings(entry.get('settings'))
            if stored != self.settings:
                self.settings = stored
                self.items = builtin.shapes_of(stored)
                self._build()

    def select(self, index):
        """Shape `index` is the one the preview edits."""
        if not self.editable(index):
            return
        _selected[self.uid] = index
        _picks[0] += 1
        self.picked_at = _picks[0]
        button = self.group.button(index)
        if button is not None and not button.isChecked():
            button.setChecked(True)
        self._repaint_preview()

    def add(self):
        self._sync()
        self.items.append(builtin.new_shape(offset=len(self.items)))
        _selected[self.uid] = len(self.items) - 1
        self._keep()

    def ask_import(self):
        path, _filter = QFileDialog.getOpenFileName(self, _('video_layer.shapes.import'), '', 'SVG (*.svg)')
        if path:
            error = self.import_file(path)
            if error:
                QMessageBox.warning(self, _('video_layer.shapes.import'),
                                    _('video_layer.shapes.import_failed') + '\n' + error)

    def import_file(self, path):
        """Bring in the SVG file at `path` as a drawing, in the middle of the
        picture at its own shape; '' or why it was not."""
        from subtitld.modules import timeline_svg
        try:
            with open(path, 'rb') as source:
                data = source.read(timeline_svg.MAX_BYTES + 1)
            ratio = video_layer_svg.natural_aspect(data) / _picture_aspect()
            w, h = (0.5, 0.5 / ratio) if ratio >= 1 else (0.5 * ratio, 0.5)
            shape = video_layer_svg.drawing(data, (round((1 - w) / 2, 4), round((1 - h) / 2, 4), round(w, 4),
                                                    round(h, 4)))
        except (OSError, timeline_svg.ShapeError) as error:
            return str(error)
        self._sync()
        self.items.append(shape)
        _selected[self.uid] = len(self.items) - 1
        self._keep()
        return ''

    def remove(self, index):
        self._sync()
        if 0 <= index < len(self.items):
            del self.items[index]
            if _selected.get(self.uid, 0) >= index:
                _selected[self.uid] = max(0, _selected.get(self.uid, 0) - 1)
            self._keep()

    def _set_shape(self, index, **change):
        self._sync()
        if not 0 <= index < len(self.items):
            return
        shape = dict(self.items[index], **change)
        if shape == self.items[index]:
            return
        self.items[index] = shape
        if self.editable(index):
            _selected[self.uid] = index
        self._keep()

    def _pick_color(self, index):
        self._sync()
        before = self.items[index]['color']
        button = self.lines[index]['color']

        def trying(name):
            paint(button, name)
            self.try_shape(index, dict(self.items[index], color=name))
        color = ask_color(before, self, trying)
        paint(button, color or before)
        if color and color != before:
            self._set_shape(index, color=color)
        else:
            self.preview_ended.emit()

    def _keep(self):
        self.settings = builtin.with_shapes(self.settings, self.items)
        self.items = builtin.shapes_of(self.settings)
        self._build()
        self.changed.emit(dict(self.settings))

    # ------------------------------------------------- from the preview
    def shapes(self):
        """The shapes as they stand (a drag shown on the preview included)."""
        self._sync()
        shown = builtin._previewing.get(self.uid)
        return builtin.shapes_of(shown) if shown is not None else [dict(item) for item in self.items]

    def try_shape(self, index, shape):
        """Shape `index` shown as `shape` on the preview, not kept yet."""
        self._sync()
        items = [dict(item) for item in self.items]
        if 0 <= index < len(items):
            items[index] = shape
            self.previewing.emit(builtin.with_shapes(self.settings, items))

    def keep_shape(self, index, shape):
        """Shape `index` is `shape` (one undo step); False when it was already."""
        self._sync()
        if not 0 <= index < len(self.items):
            self.preview_ended.emit()
            return False
        before = builtin.with_shapes(self.settings, self.items)
        items = [dict(item) for item in self.items]
        items[index] = shape
        if builtin.with_shapes(self.settings, items) == before:
            self.preview_ended.emit()
            return False
        self.items = items
        self._keep()
        return True

    def end_try(self):
        self.preview_ended.emit()

    def _repaint_preview(self):
        from subtitld.interface import video_layer_patches
        video_layer_patches.live.changed.emit()


def _picture_aspect():
    """Width over height of the open video's picture (16:9 when not known)."""
    from subtitld.modules import video_layers
    video = session.VIDEO if isinstance(session.VIDEO, dict) else {}
    try:
        width, height = video_layers.picture_size(video.get('filepath')) if video.get('filepath') else (0, 0)
    except Exception:
        width, height = 0, 0
    return width / height if width > 0 and height > 0 else 16 / 9
