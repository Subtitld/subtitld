"""The Design side of the title editor (interface/title_editor.py): the
theme's layers, and what the one selected looks like.

Everything here reads the file as it is (modules.theme_design.Design) and
what the page says of its elements (`editor.canvas.boxes`), and asks the
editor for changes: `editor.attempt` tries one on the preview while a value
is still being changed and writes it a moment later, `editor.change` writes
at once. Both end as text in the code, a step of its undo each.
"""

import re

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFileDialog, QFrame,
                               QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu, QPlainTextEdit, QPushButton,
                               QScrollArea, QSplitter, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from subtitld.interface import keyframe_widgets, theme
from subtitld.interface.subtitle_style_panel import field_control, paint_color
from subtitld.interface.title_effects import EffectRows
from subtitld.interface.translation import _
from subtitld.modules import theme_design, theme_motion, title_themes

NAME, SEEN, LOCK = range(3)
NEW = {
    'text': ('<p ID NAME>{text}</p>', [('margin', '0'), ('font-family', '"Montserrat"'), ('font-size', '48px'),
                                       ('font-weight', '600'), ('line-height', '1.2'), ('color', '#ffffff')]),
    'rectangle': ('<div ID NAME></div>', [('width', '320px'), ('height', '120px'), ('background', '#e5a823')]),
    'ellipse': ('<div ID NAME></div>', [('width', '160px'), ('height', '160px'), ('background', '#e5a823'),
                                        ('border-radius', '50%')]),
    'line': ('<div ID NAME></div>', [('width', '400px'), ('height', '6px'), ('background', '#e5a823')]),
}
# Words the rest of Subtitld has already.
WORDS = {'text': 'export_dialog.text', 'image': 'video_layer.effect.image', 'picture': 'video_layer.effect.image',
         'rectangle': 'video_layer.shapes.rect', 'ellipse': 'video_layer.shapes.ellipse', 'line': 'title_design.new_line'}
WHERE = ('left', 'center', 'right', 'top', 'middle', 'bottom')
WEIGHTS = (100, 200, 300, 400, 500, 600, 700, 800, 900)


class LayerTree(QTreeWidget):
    """The layers, in the file's order: a group's inside it."""

    dropped = Signal(int, int, int)     # an element, the group it goes in (-1: none), the one it goes before (-1: last)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('title_editor_layers')
        self.setAccessibleName(_('title_design.layers'))
        self.setColumnCount(3)
        self.setHeaderHidden(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setIndentation(14)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.header().setStretchLastSection(False)
        self.header().setMinimumSectionSize(20)
        self.header().setSectionResizeMode(NAME, QHeaderView.Stretch)
        for column in (SEEN, LOCK):
            self.header().setSectionResizeMode(column, QHeaderView.Fixed)
            self.setColumnWidth(column, 26)
        self.setIconSize(QSize(14, 14))
        self.items = {}

    def dropEvent(self, event):
        moving = [item for item in self.selectedItems() if item.data(NAME, Qt.UserRole) is not None]
        target = self.itemAt(event.position().toPoint())
        where = self.dropIndicatorPosition()
        event.setDropAction(Qt.IgnoreAction)        # the file moves it, and the list follows
        event.accept()
        if len(moving) != 1:
            return
        n = moving[0].data(NAME, Qt.UserRole)
        if target is None or where == QAbstractItemView.OnViewport:
            self.dropped.emit(n, -1, -1)
        elif where == QAbstractItemView.OnItem:
            if target.data(NAME, Qt.UserRole + 1) == theme_design.GROUP:
                self.dropped.emit(n, target.data(NAME, Qt.UserRole), -1)
        else:
            holder = target.parent() or self.invisibleRootItem()
            at = holder.indexOfChild(target) + (where == QAbstractItemView.BelowItem)
            ahead = holder.child(at).data(NAME, Qt.UserRole) if at < holder.childCount() else -1
            self.dropped.emit(n, holder.data(NAME, Qt.UserRole) if target.parent() else -1, ahead)


def kind_name(kind):
    return _(WORDS.get(kind, f'title_design.kind_{kind}'))


def layer_name(design, layer):
    """What a layer is called: its name, else its slot's, else what it is."""
    if layer.name:
        return layer.name
    if layer.slot:
        found = next((s for s in design.manifest().get('slots') or [] if isinstance(s, dict) and s.get('key') == layer.slot), {})
        return str(found.get('label') or layer.slot)
    element = design.elements[layer.n]
    own = element.attrs.get('id') or (element.attrs.get('class') or '').split(' ')[0]
    return own.replace('-', ' ').replace('_', ' ').capitalize() if own else kind_name(layer.kind)


class DesignPanel(EffectRows, QWidget):
    def __init__(self, editor):
        super().__init__(editor)
        self.setObjectName('title_editor_design')
        self.editor = editor
        self.hidden = set()             # layers out of sight while designing, by key: not in the file
        self.locked = set()
        self.filling = False
        self.controls = {}
        self.signature = None
        self.add_button = QPushButton(_('title_design.add'))
        self.add_button.setObjectName('title_design_add')
        self.add_menu = QMenu(self.add_button)
        for kind in NEW:
            self.add_menu.addAction(kind_name(kind), lambda kind=kind: self.add(kind))
        self.add_menu.addAction(kind_name('picture') + '…', self.add_picture)
        self.add_menu.addSeparator()
        self.add_menu.addAction(theme.icon('title_pen.svg'), _('title_effects.pen'), lambda: self.editor.draw('shape'))
        self.add_button.setMenu(self.add_menu)
        self.layer_button = QPushButton(_('title_design.layer'))
        self.layer_button.setObjectName('title_design_layer')
        self.layer_menu = QMenu(self.layer_button)
        self.actions_ = {}
        for name, does in (('duplicate', self.duplicate), ('group', self.group), ('ungroup', self.ungroup),
                           ('earlier', lambda: self.step(-1)), ('later', lambda: self.step(1)), ('remove', self.remove)):
            self.actions_[name] = self.layer_menu.addAction(
                _('playercontrols.remove' if name == 'remove' else f'title_design.{name}'), does)
        self.layer_button.setMenu(self.layer_menu)
        for button in (self.add_button, self.layer_button):
            button.setAutoDefault(False)
        head = QHBoxLayout()
        head.setSpacing(6)
        head.addWidget(self.add_button)
        head.addWidget(self.layer_button)
        head.addStretch(1)
        self.align_buttons = {}
        for where in WHERE:
            button = QToolButton()
            button.setObjectName('title_design_align')
            button.setIcon(theme.icon(f'title_align_{where}.svg'))
            button.setIconSize(QSize(16, 16))
            button.setToolTip(_(f'title_design.align_{where}'))
            button.setAccessibleName(_(f'title_design.align_{where}'))
            button.clicked.connect(lambda _on=False, where=where: self.align(where))
            head.addWidget(button)
            self.align_buttons[where] = button
        head.setSpacing(4)
        self.tree = LayerTree()
        self.tree.itemSelectionChanged.connect(self._picked)
        self.tree.itemClicked.connect(self._clicked)
        self.tree.itemChanged.connect(self._renamed)
        self.tree.dropped.connect(self._dropped)
        self.tree.customContextMenuRequested.connect(
            lambda point: self.layer_menu.exec(self.tree.viewport().mapToGlobal(point)))
        self.area = QScrollArea()
        self.area.setObjectName('title_design_properties')
        self.area.setWidgetResizable(True)
        self.area.setFrameShape(QFrame.NoFrame)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        top = QWidget()
        column = QVBoxLayout(top)
        column.setContentsMargins(0, 6, 0, 0)
        column.setSpacing(6)
        column.addLayout(head)
        column.addWidget(self.tree, 1)
        splitter = QSplitter(Qt.Vertical)
        splitter.addWidget(top)
        splitter.addWidget(self.area)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(10)
        splitter.setSizes([200, 330])
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(splitter)

    # --- the layers ------------------------------------------------------------
    @property
    def canvas(self):
        return self.editor.preview

    def refresh(self):
        """The layers and the properties, from the file as it is."""
        design = self.editor.design()
        layers = design.layers()
        self.filling = True
        try:
            scrolled = self.tree.verticalScrollBar().value()
            closed = {item.data(NAME, Qt.UserRole + 2) for item in self.tree.items.values() if not item.isExpanded()
                      and item.childCount()}
            self.tree.clear()
            self.tree.items = {}
            for layer in layers:
                item = QTreeWidgetItem(self.tree.items.get(layer.parent, self.tree.invisibleRootItem()))
                item.setText(NAME, layer_name(design, layer))
                item.setData(NAME, Qt.UserRole, layer.n)
                item.setData(NAME, Qt.UserRole + 1, layer.kind)
                item.setData(NAME, Qt.UserRole + 2, layer.key)
                item.setToolTip(NAME, kind_name(layer.kind))
                item.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled | Qt.ItemIsEditable | Qt.ItemIsDragEnabled
                              | (Qt.ItemIsDropEnabled if layer.kind == theme_design.GROUP else Qt.NoItemFlags))
                self._mark(item, layer.key)
                self.tree.items[layer.n] = item
            for item in self.tree.items.values():
                item.setExpanded(item.data(NAME, Qt.UserRole + 2) not in closed)
            self.tree.verticalScrollBar().setValue(scrolled)
        finally:
            self.filling = False
        self.canvas.layers = layers
        self.canvas.locked = {layer.n for layer in layers if layer.key in self.locked}
        self.show_chosen()

    def _mark(self, item, key):
        seen, locked = key not in self.hidden, key in self.locked
        item.setIcon(SEEN, theme.icon('left_panel_speakers_panel_content_item_'
                                      f'{"visible" if seen else "hidden"}_icon.svg'))
        item.setToolTip(SEEN, _('title_design.seen'))
        item.setIcon(LOCK, theme.icon(f'title_lock_{"on" if locked else "off"}.svg'))
        item.setToolTip(LOCK, _('title_design.locked'))

    def hidden_numbers(self):
        return [layer.n for layer in self.canvas.layers if layer.key in self.hidden]

    def show_chosen(self):
        """What is selected, in the list, on the canvas and in the properties."""
        chosen = self.editor.chosen
        self.filling = True
        try:
            self.tree.clearSelection()
            for n in chosen:
                item = self.tree.items.get(n)
                if item is not None:
                    item.setSelected(True)
            if chosen and chosen[-1] in self.tree.items:
                self.tree.setCurrentItem(self.tree.items[chosen[-1]], NAME,
                                         self.tree.selectionModel().SelectionFlag.NoUpdate)
                self.tree.scrollToItem(self.tree.items[chosen[-1]])
        finally:
            self.filling = False
        self.canvas.set_chosen(chosen)
        design = self.editor.design()
        layer = design.layer(chosen[0]) if len(chosen) == 1 else None
        self.actions_['duplicate'].setEnabled(layer is not None and self.may_copy(design, layer.n))
        self.actions_['group'].setEnabled(bool(chosen))
        self.actions_['ungroup'].setEnabled(layer is not None and layer.kind == theme_design.GROUP)
        for name in ('earlier', 'later'):
            self.actions_[name].setEnabled(layer is not None)
        self.actions_['remove'].setEnabled(bool(chosen) and all(design.can_remove(n) for n in chosen))
        self.layer_button.setEnabled(bool(chosen))
        for button in self.align_buttons.values():
            button.setEnabled(bool(chosen))
        self.show_properties()

    def may_copy(self, design, n):
        """A subtitle theme has one text, the subtitle's."""
        element = design.elements[n]
        return self.editor.kind == 'title' or not any(
            'data-slot' in e.attrs and element.start <= e.start < max(element.end, element.tag_end) for e in design.elements)

    def _picked(self):
        if not self.filling:
            self.editor.choose([item.data(NAME, Qt.UserRole) for item in self.tree.selectedItems()])

    def _clicked(self, item, column):
        kept = {SEEN: self.hidden, LOCK: self.locked}.get(column)
        if kept is None:
            return
        key = item.data(NAME, Qt.UserRole + 2)
        kept.symmetric_difference_update({key})
        self.filling = True
        self._mark(item, key)
        self.filling = False
        self.canvas.locked = {layer.n for layer in self.canvas.layers if layer.key in self.locked}
        self.editor.redraw()

    def _renamed(self, item, column):
        if self.filling or column != NAME:
            return
        name, n = item.text(NAME).strip(), item.data(NAME, Qt.UserRole)
        # Once Qt has put its field away: the list is made again.
        QTimer.singleShot(0, lambda: self.editor.change(lambda design: design.set_attribute(n, 'data-name', name))
                          if name else self.refresh())

    def _dropped(self, n, parent, before):
        QTimer.singleShot(0, lambda: self.editor.change(lambda design: [design.move_to(n, parent, before, self.canvas.boxes)]))

    # --- what the Layer menu does --------------------------------------------------
    def _holder(self, design):
        """Where something new goes: in the group selected, else beside what is."""
        chosen = self.editor.chosen
        layer = design.layer(chosen[0]) if chosen else None
        if layer is None:
            return -1
        return layer.n if layer.kind == theme_design.GROUP else layer.parent

    def add(self, kind, markup=None, declarations=None, name=None):
        name = name or kind_name(kind)
        if markup is None:
            markup, declarations = NEW[kind]
            markup = markup.format(text=_('title_design.new_text'))
        self.editor.change(lambda design: [design.add(markup, name, list(declarations), self._holder(design),
                                                      self.canvas.boxes)])

    def choose_picture(self):
        """(data: URL, width, height) of a picture file; None when there is none."""
        kinds = ' '.join(f'*{suffix}' for suffix in sorted(title_themes.IMAGE_TYPES))
        path, _filter = QFileDialog.getOpenFileName(self.window(), _('title_slots.choose_image'), '',
                                                    f'{_("title_slots.pictures")} ({kinds})')
        if not path:
            return None
        try:
            url = title_themes.image_data_url(path)
        except (OSError, ValueError) as error:
            self.editor.say(_('title_slots.image_problem').format(reason=error))
            return None
        from PySide6.QtGui import QImageReader
        size = QImageReader(path).size()
        return url, max(1, size.width()), max(1, size.height())

    def add_picture(self):
        found = self.choose_picture()
        if found is None:
            return
        url, width, height = found
        small = min(1.0, 480 / width, 360 / height)
        self.add('picture', f'<img ID NAME alt="" src="{url}">',
                 [('width', theme_design.px(width * small)), ('height', theme_design.px(height * small)),
                  ('object-fit', 'contain')])

    def duplicate(self):
        if self.actions_['duplicate'].isEnabled():
            self.editor.change(lambda design: [design.duplicate(self.editor.chosen[0])])

    def remove(self):
        if not self.actions_['remove'].isEnabled():
            return

        def does(design):
            # The last first: the numbers before it stay. One in another goes with it.
            for n in sorted(self.editor.chosen, reverse=True):
                design.remove(n)
            return []
        self.editor.change(does)

    def group(self):
        def does(design):
            made = design.group(self.editor.chosen, self.canvas.boxes, _('title_design.kind_group'))
            if made < 0:
                self.editor.say(_('title_design.group_apart'))
                return self.editor.chosen
            return [made]
        self.editor.change(does)

    def ungroup(self):
        self.editor.change(lambda design: design.ungroup(self.editor.chosen[0], self.canvas.boxes))

    def step(self, by):
        self.editor.change(lambda design: [design.step(self.editor.chosen[0], by, self.canvas.boxes)])

    def align(self, where):
        def does(design):
            numbers = [n for n in self.editor.apart() if n in self.canvas.boxes]
            theme_motion.Motion(design).apply(design.align(numbers, self.canvas.boxes, where, self.canvas.safe_area()))
        self.editor.change(does)

    # --- the properties ----------------------------------------------------------------
    def show_properties(self):
        """The controls for what is selected: made again when it is something
        else, only their values otherwise, so a field being typed in stays."""
        design = self.editor.design()
        chosen = self.editor.chosen
        layer = design.layer(chosen[0]) if len(chosen) == 1 else None
        box = self.canvas.boxes.get(layer.n) if layer else None
        parent = self.canvas.boxes.get(box.get('parent', -1)) if box else None
        cut = self._cut_by(box)
        signature = (tuple(chosen), cut, layer.kind if layer else '', layer.slot if layer else '', box is not None,
                     box and box['base']['position'], box and box['base']['display'], parent is not None,
                     tuple(sorted(box['held'])) if box else (), self.effects_of(design, layer, box) if box else (),
                     tuple(bool(design.setting(layer.n, name)) for name in theme_design.BINDABLE) if layer else
                     tuple((f['key'], f.get('type'), design.can_remove_field(f['key'])) for f in design.fields()),
                     design.manifest().get('ignores_position') is True)
        if signature != self.signature:
            # A field being left says so as it goes: heard before, not after.
            self.signature = signature
            self.controls = {}
            page = QWidget()
            page.setObjectName('title_design_page')
            self.grid = QGridLayout(page)
            self.grid.setContentsMargins(0, 4, 8, 8)
            self.grid.setHorizontalSpacing(10)
            self.grid.setVerticalSpacing(6)
            self.grid.setColumnStretch(1, 1)
            self.row = 0
            if len(chosen) > 1:
                self._note(_('title_design.many').format(count=len(chosen)))
            elif layer is None:
                self._title_page(design)
            elif box is None:
                self._note(_('title_design.not_drawn'))
                self._slot_rows(design, layer)
            else:
                if cut >= 0:
                    self._note(_('title_design.cut_by').format(name=layer_name(design, design.layer(cut))))
                self._layer_page(design, layer, box, parent)
            self.grid.setRowStretch(self.row, 1)
            old = self.area.takeWidget()
            self.area.setWidget(page)
            if old is not None:
                old.deleteLater()
        self.filling = True
        try:
            for control, (read, fill) in self.controls.items():
                if not self._typing(control):
                    fill(read(design, self.editor.seen(layer.n) if layer else None))
        finally:
            self.filling = False

    def _cut_by(self, box):
        """The group that cuts off a part of what is selected; -1: none."""
        boxes = self.canvas.boxes
        around = boxes.get(box['parent']) if box else None
        while around is not None:
            if around['base']['overflow'] != 'visible' or around['base'].get('clip-path', 'none') != 'none':
                mine, its = theme_design.bounds(box['home']), theme_design.bounds(around['home'])
                if mine[0] < its[0] - 2 or mine[1] < its[1] - 2 or mine[2] > its[2] + 2 or mine[3] > its[3] + 2:
                    return around['n']
            around = boxes.get(around['parent'])
        return -1

    @staticmethod
    def _typing(control):
        focus = control.window().focusWidget()
        return focus is not None and (focus is control or control.isAncestorOf(focus)) and \
            isinstance(control, (QPlainTextEdit, QLineEdit)) and control.window().isActiveWindow()

    def _note(self, text):
        label = QLabel(text)
        label.setProperty('class', 'units_label')
        label.setWordWrap(True)
        self.grid.addWidget(label, self.row, 0, 1, 3)
        self.row += 1

    def _heading(self, text):
        label = QLabel(text)
        label.setProperty('class', 'widget_label')
        label.setObjectName('title_design_heading')
        self.grid.addWidget(label, self.row, 0, 1, 3)
        self.row += 1

    def _row(self, label, control, name=None, value=None, layer=None, tip='', moves=''):
        """A line: what it is, the control, and for what can be a setting the
        button that makes it one."""
        text = QLabel(label)
        text.setProperty('class', 'units_label')
        self.grid.addWidget(text, self.row, 0)
        self.grid.addWidget(control, self.row, 1)
        for one in [control] if not control.layout() else control.findChildren(QWidget):
            one.setAccessibleName(one.accessibleName() or label)
        if tip:
            control.setToolTip(tip)
        if name in theme_design.BINDABLE:
            button = QToolButton()
            button.setObjectName('title_design_setting')
            button.setCheckable(True)
            button.setIcon(theme.icon('theme_card_options.svg'))
            button.setAccessibleName(_('title_design.let_change'))
            button.clicked.connect(lambda on: self._bind(layer, name, label, value, on))
            self.grid.addWidget(button, self.row, 2)

            def fill(key):
                button.setChecked(bool(key))
                field_ = next((f for f in self.editor.design().fields() if f['key'] == key), {})
                button.setToolTip(_('title_design.is_setting').format(name=field_.get('label', key)) if key
                                  else _('title_design.let_change'))
            self.controls[button] = (lambda design, _box: design.setting(layer.n, name), fill)
        if moves and layer is not None:
            self.grid.addWidget(self._key_button(layer, moves, label), self.row, 3)
        self.row += 1
        return control

    def _key_button(self, layer, name, label):
        """The button that puts a key of a property at the moment shown, or
        takes it out; in the middle it asks which way it moves."""
        button = QToolButton()
        button.setObjectName('title_design_key')
        button.setProperty('moves', name)
        button.setIconSize(QSize(keyframe_widgets.ICON_SIZE, keyframe_widgets.ICON_SIZE))

        def pressed():
            if self.editor.moment(layer.n, name) is not None:
                self.editor.toggle_key(layer.n, name)
                return
            menu = QMenu(button)
            for part, word in (('in', 'title_timeline.animate_in'), ('mid', 'title_timeline.repeat'), ('out', 'title_timeline.animate_out')):
                menu.addAction(_(word), lambda part=part: self.editor.toggle_key(layer.n, name, part))
            menu.exec(button.mapToGlobal(button.rect().bottomLeft()))
        button.clicked.connect(pressed)

        def fill(state):
            shown = {'': keyframe_widgets.OFF, 'track': keyframe_widgets.BETWEEN, 'key': keyframe_widgets.ON_KEY}[state]
            button.setIcon(keyframe_widgets._icon(shown, theme.ink('#c6d6e2'), self.devicePixelRatioF()))
            tip = _({'': 'keyframes.animate', 'track': 'keyframes.add_key', 'key': 'keyframes.remove_key'}[state]
                    if self.editor.moment(layer.n, name) is not None else 'title_timeline.animate_tip')
            button.setToolTip(tip)
            button.setAccessibleName(f'{label}: {tip}')
        self.controls[button] = (lambda _design, _box: self.editor.key_state(layer.n, name), fill)
        return button

    def _beside(self):
        """The last line's control put on the line before it."""
        self.row -= 1
        label, control = (self.grid.itemAtPosition(self.row, column).widget() for column in (0, 1))
        first = self.grid.itemAtPosition(self.row - 1, 1).widget()
        pair = QWidget()
        line = QHBoxLayout(pair)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(8)
        for widget, stretch in ((first, 1), (label, 0), (control, 1)):
            self.grid.removeWidget(widget)
            line.addWidget(widget, stretch)
        self.grid.addWidget(pair, self.row - 1, 1)

    def _bind(self, layer, name, label, value, on):
        """A property made a setting people can change, or not one any more."""
        design = self.editor.design()
        now = value(self.canvas.boxes[layer.n]['base'])
        if on:
            if len(design.fields()) >= 48:
                self.editor.say(_('title_design.too_many'))
                self.signature = None
                self.show_properties()
                return
            called = f'{layer_name(design, layer)}: {label.lower()}'
            self.editor.change(lambda design: design.bind(layer.n, name, called, now) and None)
            return
        key = design.setting(layer.n, name)

        def does(design):
            field_ = next(f for f in design.fields() if f['key'] == key)
            design.set(layer.n, name, design.css_of(field_, self.editor.settings.get(key, field_['default'])))
            if not re.search(rf'var\(\s*--{re.escape(key.replace("_", "-"))}\s*[,)]', design.text):
                design.remove_field(key)
        self.editor.change(does)

    # Each kind of control: made, filled from the page, and what it changes.
    def _number(self, label, read, write, low=-9999, high=9999, step=1, unit='px', decimals=1, name=None, layer=None, tip='', moves=''):
        """`read(base, box)` is its value; `write(value)` the changes, which
        may come with where they move the element's box."""
        spin = QDoubleSpinBox()
        spin.setRange(low, high)
        spin.setDecimals(decimals)
        spin.setSingleStep(step)
        spin.setKeyboardTracking(False)
        spin.setButtonSymbols(QDoubleSpinBox.NoButtons)
        if unit:
            spin.setSuffix(f' {unit}')

        def changed(value):
            if self.filling:
                return
            changes = write(value)
            if changes is not None:             # (None: it saw to it itself)
                self._try(layer, name, label, value, changes)
        spin.valueChanged.connect(changed)
        self.controls[spin] = (lambda _design, box: read(box['base'], box) if box else 0, spin.setValue)
        self._row(label, spin, name, lambda base: self._as(name, read(base, self.canvas.boxes[layer.n])), layer, tip, moves)
        return spin

    @staticmethod
    def _as(name, value):
        return int(round(value)) if theme_design.BINDABLE.get(name, ('',))[0] == 'int' else round(value, 2)

    def _try(self, layer, name, label, value, changes):
        """A value tried: into the setting it comes from, when it does."""
        key = self.editor.design().setting(layer.n, name) if name else ''
        if key and not any(self.editor.keyed(*one[:2]) for one in changes):
            value = self._as(name, value) if isinstance(value, float) else value
            self.editor.attempt(changes, (layer.n, label), lambda design: self._set_default(design, key, value))
        else:
            self.editor.attempt(changes, (layer.n, label))

    def _set_default(self, design, key, value):
        design.set_default(key, value)
        self.editor.settings.pop(key, None)     # the title's own value of it, which would hide the change

    def _color(self, label, name, layer, css=None):
        button = QPushButton()
        button.setProperty('class', 'color_pick_button')
        button.setFixedWidth(80)
        button.setAutoDefault(False)
        css = css or name

        def fill(value):
            button.setProperty('color_value', value)
            paint_color(button, value)

        def read(base):
            return theme_design.hex_color(base.get(name)) or '#00000000'

        def pick():
            found = QColorDialog.getColor(QColor(button.property('color_value')), self, options=QColorDialog.ShowAlphaChannel)
            if found.isValid():
                value = found.name(QColor.HexArgb)
                fill(value)
                self._try(layer, name, label, value, [(layer.n, css, theme_design.css_color(value))])
        button.clicked.connect(pick)
        self.controls[button] = (lambda _design, box: read(box['base']) if box else '#00000000', fill)
        self._row(label, button, name, read, layer, moves=name)
        return button

    def _choice(self, label, options, read, write, layer=None, tip=''):
        """`options`: [(value, what it is called)]; `write(value, design)` changes the file."""
        combo = QComboBox()
        for value, text in options:
            combo.addItem(text, value)
        combo.activated.connect(lambda _index: self.editor.change(lambda design: write(combo.currentData(), design)))
        self.controls[combo] = (lambda design, box: read(design, box) if box or layer is None else None,
                                lambda value: combo.setCurrentIndex(combo.findData(value)))
        self._row(label, combo, tip=tip)
        return combo

    def _line(self, label, read, write, limit=0):
        edit = QLineEdit()
        if limit:
            edit.setMaxLength(limit)

        def done():
            if edit.isModified():
                edit.setModified(False)
                self.editor.change(lambda design: write(design, edit.text().strip()))
        edit.editingFinished.connect(done)
        self.controls[edit] = (lambda design, _box: read(design), edit.setText)
        self._row(label, edit)
        return edit

    def _check(self, label, read, write, tip=''):
        check = QCheckBox(label)
        check.setToolTip(tip)
        check.clicked.connect(lambda on: self.editor.change(lambda design: write(design, on)))
        self.controls[check] = (lambda design, box: read(design, box), check.setChecked)
        self.grid.addWidget(check, self.row, 0, 1, 3)
        self.row += 1
        return check

    # --- a layer ---------------------------------------------------------------------------
    def _layer_page(self, design, layer, box, parent):
        n = layer.n
        if box['held']:
            shown = {'translate', 'rotate', 'scale', 'opacity', 'color', 'background-color'} & set(box['held'])
            if shown and self.editor.in_middle():
                self._note(_('title_design.held'))
        if layer.kind == theme_design.TEXT:
            self._text_rows(design, layer)
        elif layer.kind in (theme_design.IMAGE, theme_design.LIST):
            self._picture_rows(design, layer)
        self._place_rows(design, layer, box, parent)
        if layer.kind == theme_design.TEXT or layer.kind == theme_design.LIST:
            self._type_rows(layer)
        if layer.kind == theme_design.GROUP:
            self._group_rows(layer)
        if layer.kind == theme_design.DRAWING:
            self._drawing_rows(design, layer)
        else:
            self._look_rows(layer)
        self._effect_rows(layer)
        self._mask_rows(layer)
        self._way_rows(layer)

    def _slot_rows(self, design, layer):
        """Whether people fill it in, and what it is called where they do."""
        if self.editor.kind != 'title':
            return
        if layer.slot != 'main' and layer.kind in (theme_design.TEXT, theme_design.IMAGE, theme_design.SHAPE):
            def write(design, on):
                if on and len(design.manifest().get('slots') or []) >= 24:
                    self.editor.say(_('title_design.too_many'))
                    self.signature = None
                elif on:
                    design.make_slot(layer.n, layer_name(design, layer))
                else:
                    design.drop_slot(layer.n)
            check = self._check(_('title_design.fill_in'),
                                lambda design, _box: bool(layer.slot), write, _('title_design.fill_in_tip'))
            check.setObjectName('title_design_slot')
        if layer.slot:
            def slot(design):
                return next((s for s in design.manifest().get('slots') or [] if s.get('key') == layer.slot), {})
            self._line(_('title_design.asked_as'), lambda design: str(slot(design).get('label') or layer.slot),
                       lambda design, text: text and design.set_item('slots', layer.slot, 'label', text), 80)

    def _text_rows(self, design, layer):
        n = layer.n
        if layer.slot == 'main':
            self._note(_('title_design.main_text' if self.editor.kind == 'title' else 'title_design.main_subtitle'))
        else:
            edit = QPlainTextEdit()
            edit.setObjectName('title_design_text')
            edit.setFixedHeight(58)
            edit.setTabChangesFocus(True)

            def read(design, _box):
                if layer.slot:
                    found = next((s for s in design.manifest().get('slots') or [] if s.get('key') == layer.slot), {})
                    return str(found.get('default') or '')
                return design.words(n)

            def write(design):
                text = edit.toPlainText()
                design.set_words(n, text)
                if layer.slot:
                    design.set_item('slots', layer.slot, 'default', text or None)
            edit.textChanged.connect(lambda: self.filling or self.editor.attempt([], (n, 'words'), write))
            self.controls[edit] = (read, lambda text: edit.toPlainText() == text or edit.setPlainText(text))
            self._row(_('title_design.usual_text' if layer.slot else 'export_dialog.text'), edit)
        self._slot_rows(design, layer)

    def _picture_rows(self, design, layer):
        if design.elements[layer.n].tag == 'img':
            button = QPushButton(_('title_design.replace') + '…')
            button.setObjectName('title_design_replace')
            button.setAutoDefault(False)

            def replace():
                found = self.choose_picture()
                if found:
                    self.editor.change(lambda design: design.set_attribute(layer.n, 'src', found[0]))
            button.clicked.connect(replace)
            self._row(kind_name('image'), button)
            self._choice(_('title_design.fit'), [(one, _(f'title_design.fit_{one}')) for one in ('contain', 'cover', 'fill')],
                         lambda _design, box: box['base']['object-fit'],
                         lambda value, design: design.set(layer.n, 'object-fit', value), layer)
        self._slot_rows(design, layer)

    def _place_rows(self, design, layer, box, parent):
        n, boxes = layer.n, self.canvas.boxes
        self._heading(_('title_design.place'))

        def moved(axis):
            def write(value):
                now = boxes_now()['home']
                by = value - (now['c'][axis] - now['wh'[axis]] / 2)
                return self.editor.moves(n, self.canvas.boxes, *((by, 0) if not axis else (0, by)))
            return write

        def boxes_now():
            return self.editor.seen(n)

        def sized(axis):
            def write(value):
                changes = [(n, ('width', 'height')[axis], theme_design.px(max(1, value - self._around(axis, boxes_now()))))]
                if boxes_now()['base']['display'] == 'inline':
                    changes.append((n, 'display', 'inline-block'))
                if parent and 'flex' in parent['base']['display'] and box['base']['position'] != 'absolute':
                    changes.append((n, 'flex-shrink', '0'))
                return changes
            return write
        self._number(_('video_layer.place_x'), lambda _base, box: box['home']['c'][0] - box['home']['w'] / 2, moved(0),
                     layer=layer, moves='translate')
        self._number(_('video_layer.place_y'), lambda _base, box: box['home']['c'][1] - box['home']['h'] / 2, moved(1),
                     layer=layer)
        self._beside()
        self._number(_('video_layer.place_w'), lambda _base, box: box['home']['w'], sized(0), 1, layer=layer)
        self._number(_('video_layer.place_h'), lambda _base, box: box['home']['h'], sized(1), 1, layer=layer)
        self._beside()
        fits = self._check(_('title_design.fits'),
                           lambda design, _box: all(design.declared(n, one) in ('', 'auto', 'fit-content')
                                                    for one in ('width', 'height')),
                           lambda design, on: [design.set(n, one, None if on else theme_design.px(
                               max(1, boxes_now()['home'][one[0]] - self._around(axis, boxes_now()))))
                               for axis, one in enumerate(('width', 'height'))])
        fits.setVisible(layer.kind in (theme_design.TEXT, theme_design.GROUP, theme_design.LIST))
        self._number(_('video_layer.place_rotation'),
                     lambda base, _box: float((re.fullmatch(r'(-?[\d.]+)deg', base['rotate']) or [0, 0])[1]),
                     lambda value: [(n, 'rotate', f'{theme_design.number(value)}deg')], -360, 360, unit='°', layer=layer,
                     moves='rotate')
        self._number(_('title_timeline.scale'), lambda base, _box: self._scale(base['scale']) * 100,
                     lambda value: [(n, 'scale', f'{value / 100:g}')], 0, 1000, 5, '%', 0, layer=layer, moves='scale')
        self._number(_('video_layer.place_opacity'), lambda base, _box: float(base['opacity']) * 100,
                     lambda value: [(n, 'opacity', f'{value / 100:g}')], 0, 100, 5, '%', 0, layer=layer,
                     moves='opacity')
        whole = design.manifest().get('ignores_position') is True
        if parent is None and not whole:
            return
        free = box['base']['position'] in ('absolute', 'fixed')
        self._choice(_('title_design.position'), [(False, _('title_design.in_line')), (True, _('title_design.by_itself'))],
                     lambda _design, box: box['base']['position'] in ('absolute', 'fixed'),
                     lambda value, design: design.place_free(n, self.canvas.boxes, self.canvas.stage()) if value
                     else design.place_in_line(n), layer)
        if free:
            self._choice(_('title_design.held_across'),
                         [('left', _('units.left')), ('center', _('units.center')), ('right', _('units.right'))],
                         lambda design, _box: design.held(n)[0],
                         lambda value, design: design.place_free(n, self.canvas.boxes, self.canvas.stage(), value,
                                                                 design.held(n)[1]), layer, _('title_design.held_tip'))
            self._choice(_('title_design.held_down'),
                         [('top', _('formatting.position_top')), ('middle', _('formatting.position_middle')),
                          ('bottom', _('units.bottom'))],
                         lambda design, _box: design.held(n)[1],
                         lambda value, design: design.place_free(n, self.canvas.boxes, self.canvas.stage(),
                                                                 design.held(n)[0], value), layer, _('title_design.held_tip'))

    @staticmethod
    def _scale(text):
        try:
            return float(text.split(' ')[0])
        except ValueError:
            return 1.0

    @staticmethod
    def _around(axis, box):
        """How much of its size is not its `width`: its padding and border."""
        known = theme_design.as_px(box['base'][('width', 'height')[axis]])
        return 0 if known is None else max(0, box['home']['wh'[axis]] - known)

    def _type_rows(self, layer):
        n = layer.n
        self._heading(_('title_design.type'))
        field_ = {'key': 'font', 'type': 'font'}

        def family(base):
            return theme_design.split_top(base['font-family'])[0].strip('"\'') if base['font-family'] else ''
        column, combo = field_control(field_, 'Montserrat', None, None, lambda _key, value: self._try(
            layer, 'font-family', _('units.font'), value, [(n, 'font-family', theme_design.css_string(value))]) or value)
        holder = QWidget()
        holder.setLayout(column)

        def fill(value):
            if combo.findText(value) < 0:
                combo.addItem(value)
            combo.setCurrentText(value)
        self.controls[combo] = (lambda _design, box: family(box['base']) if box else 'Montserrat', fill)
        self._row(_('units.font'), holder, 'font-family', family, layer)

        def pixels(name):
            return lambda base, _box: theme_design.as_px(base[name]) or 0
        self._number(_('units.size'), pixels('font-size'), lambda value: [(n, 'font-size', theme_design.px(value))], 4, 400,
                     name='font-size', layer=layer, moves='font-size')
        self._choice(_('title_design.weight'), [(str(w), str(w)) for w in WEIGHTS],
                     lambda _design, box: box['base']['font-weight'],
                     lambda value, design: design.set(n, 'font-weight', value), layer)
        if 'letters' in self._fills(layer):
            self._gradient_rows(layer, 'letters', lambda: self._color(_('units.color'), 'color', layer))
        else:
            self._color(_('units.color'), 'color', layer)
        def outlined(value):
            # Half of a letter's stroke is under it: what shows is the other half.
            base = self.canvas.boxes[n]['base']
            changes = [(n, '-webkit-text-stroke-width', theme_design.px(value * 2)), (n, 'paint-order', 'stroke fill')]
            if not theme_design.as_px(base['-webkit-text-stroke-width']):
                changes.append((n, '-webkit-text-stroke-color', '#000000'))
            return changes
        self._number(_('title_design.outline'), lambda base, _box: (theme_design.as_px(base['-webkit-text-stroke-width']) or 0) / 2,
                     outlined, 0, 60, 0.5, layer=layer)
        self._color(_('title_design.outline_color'), '-webkit-text-stroke-color', layer)
        self._choice(_('title_design.text_align'),
                     [('left', _('units.left')), ('center', _('units.center')), ('right', _('units.right'))],
                     lambda _design, box: {'start': 'left', 'end': 'right'}.get(box['base']['text-align'], box['base']['text-align']),
                     lambda value, design: design.set(n, 'text-align', value), layer)
        self._number(_('title_design.line_height'),
                     lambda base, _box: (theme_design.as_px(base['line-height']) or 1.2 * (theme_design.as_px(base['font-size']) or 1))
                     / (theme_design.as_px(base['font-size']) or 1),
                     lambda value: [(n, 'line-height', f'{value:g}')], 0.5, 4, 0.05, '', 2, layer=layer)
        self._number(_('title_design.letter_spacing'), pixels('letter-spacing'),
                     lambda value: [(n, 'letter-spacing', theme_design.px(value))], -50, 200, 0.5, layer=layer,
                     moves='letter-spacing')
        self._number(_('title_design.widest'), pixels('max-width'),
                     lambda value: [(n, 'max-width', theme_design.px(value) if value else 'none')], 0, 4000, 10, layer=layer,
                     tip=_('title_design.widest_tip'))

        def too_long(_design, box):
            if 'nowrap' not in box['base']['white-space'] and box['base']['white-space'] != 'pre':
                return 'wrap'
            return 'cut' if 'hidden' in box['base']['overflow'] or 'clip' in box['base']['overflow'] else 'line'

        def write(value, design):
            for name, css in {'wrap': (('white-space', 'normal'), ('overflow', 'visible')),
                              'line': (('white-space', 'nowrap'), ('overflow', 'visible')),
                              'cut': (('white-space', 'nowrap'), ('overflow', 'hidden'))}[value]:
                design.set(n, name, css)
        self._choice(_('title_design.too_long'), [(one, _(f'title_design.too_long_{one}')) for one in ('wrap', 'line', 'cut')],
                     too_long, write, layer)

    def _group_rows(self, layer):
        n = layer.n
        self._heading(_('title_design.inside'))

        def arranged(_design, box):
            return ('column' if 'column' in box['base']['flex-direction'] else 'row') if 'flex' in box['base']['display'] else 'block'

        def write(value, design):
            design.set(n, 'display', 'block' if value == 'block' else 'flex')
            if value != 'block':
                design.set(n, 'flex-direction', value)
        self._choice(_('title_design.arranged'), [(one, _(f'title_design.arranged_{one}')) for one in ('block', 'row', 'column')],
                     arranged, write, layer)
        if 'flex' in self.canvas.boxes[n]['base']['display']:
            across = {'normal': 'stretch', 'start': 'flex-start', 'end': 'flex-end'}
            self._choice(_('title_design.lined_up'),
                         [(one, _(f'title_design.lined_up_{word}')) for one, word in
                          (('flex-start', 'start'), ('center', 'middle'), ('flex-end', 'end'), ('stretch', 'stretch'))],
                         lambda _design, box: across.get(box['base']['align-items'], box['base']['align-items']),
                         lambda value, design: design.set(n, 'align-items', value), layer)
            self._number(_('title_design.gap'),
                         lambda base, _box: theme_design.as_px(base['gap'].split(' ')[0]) or 0,
                         lambda value: [(n, 'gap', theme_design.px(value))], 0, 400, name='gap', layer=layer)

    def _look_rows(self, layer):
        n = layer.n
        self._heading(_('title_design.look'))
        if 'box' in self._fills(layer):
            self._gradient_rows(layer, 'box', lambda: self._color(_('title_design.fill'), 'background-color', layer, 'background'))
        elif layer.kind != theme_design.IMAGE and self._gradient(self.editor.design(), layer, 'letters') is None:
            self._color(_('title_design.fill'), 'background-color', layer, 'background')

        def pixels(name):
            return lambda base, _box: theme_design.as_px(base[name].split(' ')[0]) or 0
        if '%' not in self.canvas.boxes[n]['base']['border-radius']:       # an ellipse is one by its corners
            self._number(_('title_design.corners'), pixels('border-radius'),
                         lambda value: [(n, 'border-radius', theme_design.px(value))], 0, 540, name='border-radius',
                         layer=layer, moves='border-radius')
        self._number(_('title_design.border'),
                     lambda base, _box: theme_design.as_px(base['border-width'].split(' ')[0]) or 0,
                     lambda value: [(n, 'border-width', theme_design.px(value))] + (
                         [(n, 'border-style', 'solid')] if 'none' in self.canvas.boxes[n]['base']['border-style'] else []),
                     0, 100, name='border-width', layer=layer)
        self._color(_('title_design.border_color'), 'border-color', layer)
        if layer.kind in (theme_design.TEXT, theme_design.GROUP, theme_design.LIST):
            for label, sides in (('padding_across', ('left', 'right')), ('padding_down', ('top', 'bottom'))):
                self._number(_(f'title_design.{label}'), pixels(f'padding-{sides[0]}'),
                             lambda value, sides=sides: [(n, f'padding-{side}', theme_design.px(value)) for side in sides],
                             0, 500, layer=layer)
            self._beside()

    # --- the title as a whole ------------------------------------------------------------------
    def _title_page(self, design):
        self._note(_('title_design.nothing_chosen'))
        if self.editor.kind == 'title':
            self._check(_('title_design.whole_picture'),
                        lambda design, _box: design.manifest().get('ignores_position') is True,
                        lambda design, on: design.cover_picture(on, self.canvas.boxes, self.canvas.stage()),
                        _('title_design.whole_picture_tip'))
        fields = design.fields()
        self._heading(_('title_design.settings'))
        if not fields:
            self._note(_('title_design.no_settings'))
        for field_ in fields:
            self._setting_row(field_, design.can_remove_field(field_['key']))

    def _setting_row(self, field_, removable):
        key = field_['key']
        label = QLineEdit(str(field_.get('label') or key))
        label.setAccessibleName(_('title_design.setting_name'))

        def renamed():
            if label.isModified() and label.text().strip():
                label.setModified(False)
                self.editor.change(lambda design: design.set_item('fields', key, 'label', label.text().strip()))
        label.editingFinished.connect(renamed)
        self.controls[label] = (lambda design, _box: str(next((f for f in design.fields() if f['key'] == key), {}).get('label')
                                                         or key), label.setText)
        options = {'options': [o if isinstance(o, dict) else {'value': o, 'label': str(o)} for o in field_['options']]} \
            if field_.get('options') else {}

        def save(_key, value):
            if not self.filling:
                self.editor.attempt([], ('setting', key), lambda design: self._set_default(design, key, value))
            return value
        read = theme_value(self.editor, key, field_['default'])
        column, control = field_control({**field_, **options}, read, None,
                                        lambda option: str(option.get('label') or option['value']), save, self)
        control.setAccessibleName(str(field_.get('label') or key))
        if isinstance(control, QCheckBox):
            control.setText('')
        if isinstance(control, QPushButton):
            control.setAutoDefault(False)
        holder = QWidget()
        holder.setLayout(column)

        def fill(value):
            if isinstance(control, QCheckBox):
                control.setChecked(bool(value))
            elif isinstance(control, QComboBox):
                control.setCurrentIndex(max(0, control.findData(value) if field_['type'] == 'select' else control.findText(value)))
            elif isinstance(control, QLineEdit):
                control.setText(value)
            elif isinstance(control, QPushButton):
                control.setProperty('color_value', value)
                paint_color(control, value)
            else:
                control.setValue(value)
        self.controls[control] = (lambda design, _box: theme_value(self.editor, key, next(
            (f['default'] for f in design.fields() if f['key'] == key), field_['default'])), fill)
        self.grid.addWidget(label, self.row, 0)
        self.grid.addWidget(holder, self.row, 1)
        if removable:
            button = QToolButton()
            button.setObjectName('title_design_drop')
            button.setIcon(theme.icon('addon_card_remove.svg'))
            button.setToolTip(_('title_design.drop_setting'))
            button.setAccessibleName(_('title_design.drop_setting'))
            button.clicked.connect(lambda _on=False: self.editor.change(lambda design: design.remove_field(key) and None))
            self.grid.addWidget(button, self.row, 2)
        self.row += 1


def theme_value(editor, key, default):
    """A setting as the preview draws it: the title's own, else the theme's."""
    return editor.settings.get(key, default)
