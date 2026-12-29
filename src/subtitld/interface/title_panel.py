"""The selected title's theme (modules.title_themes), in the subtitles
panel's editor where a subtitle has its speaker, and its settings, in a
dialog the button beside it opens; another opens its design in the title
editor (interface/title_editor.py).

The theme is picked from those there are, and becomes the one new titles
get; that one is also chosen in the Interface panel's Titles tab, among
the title themes' cards (interface/html_theme_browser.py). In the
dialog each of the theme's fields gets the control its type asks for
(subtitle_style_panel.field_control); a bool other fields are
`visible_if` is a group that can be switched off, those fields inside it.
Then, for any theme, the title's margins from the edge it is placed at, how
far it is moved from there across and down, and how opaque it is, as a
subtitle's position menu has them (modules.position, modules.appearance):
numbers in percent, read and set at the playhead, each with a key button so
it can move (modules.keyframes). Last, a group switched off at first that
turns and sizes the title as a whole (title_themes.TRANSFORM_FIELDS; it moves
it too, for a title made when that was where a title was moved). A change is
the title's own: what it sets apart from the theme's defaults; Reset
takes them all back to the theme's, and the title where its theme puts it.

Labels come from the locale files when they have
`title_themes.<theme id>.<key>` (`.name` for the theme's own name,
`.<key>.<value>` for an option), from the manifest otherwise.
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractSpinBox, QDoubleSpinBox, QFrame, QGridLayout, QGroupBox, QLabel,
                               QPushButton, QScrollArea, QVBoxLayout, QWidget)

from subtitld.interface import keyframe_widgets, theme, utils
from subtitld.interface.editor_selector import EditorSelector
from subtitld.interface.subtitle_style_panel import _text, field_control
from subtitld.interface.translation import _
from subtitld.modules import appearance, history, keyframes, position, session, themes, title_themes

COLUMNS = 2
# The margins' rows: the spin box's key, the axis (modules.position).
MARGIN_AXES = {'horizontal': 'h', 'vertical': 'v'}
# The rows of how it is drawn: the property (modules.appearance), what one of
# the row's units is of it, and the row's limits.
DRAWN = {'x': (appearance.X, 1.0, appearance.OFFSET_RANGE), 'y': (appearance.Y, 1.0, appearance.OFFSET_RANGE),
         'opacity': (appearance.OPACITY, 100.0, (0, 100))}


def theme_name(theme):
    return _text(f'title_themes.{theme.id}.name', theme.name)


def field_label(theme, field):
    return _text(f'title_themes.{theme.id}.{field["key"]}', field.get('label') or field['key'])


def option_label(theme, field, option):
    return _text(f'title_themes.{theme.id}.{field["key"]}.{option["value"]}', option.get('label') or str(option['value']))


class TitleSettingsDialog(utils.SimpleDialog):
    """A title's settings, as its theme offers them; `changed` after each.
    Reset takes them back to the theme's own."""

    changed = Signal()

    def __init__(self, title, parent=None):
        theme = title_themes.of(title)
        super().__init__(parent, title=_('theme_store.options_title').format(name=theme_name(theme)))
        self.setObjectName('title_settings_dialog')
        self.title = title
        self.fields_widget = None
        self.margin_spins, self.margin_keys = {}, {}
        self.reject_button.setText(_('timeline_style.reset_options'))
        self.reject_button.clicked.disconnect()
        self.reject_button.clicked.connect(self.reset)
        self.accept_button.setText(_('theme_store.close'))
        # The fields scroll, the dialog no taller than most of the screen.
        self.scroll = QScrollArea()
        self.scroll.setObjectName('title_settings_scroll')
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # The dialog's own ground behind the fields, not the scroll area's.
        self.scroll.setStyleSheet('QScrollArea#title_settings_scroll { background: transparent; }')
        self.scroll.viewport().setAutoFillBackground(False)
        self.content.layout().addWidget(self.scroll)
        self.build()

    def build(self):
        if self.fields_widget is not None:
            self.fields_widget.setParent(None)
            self.fields_widget.deleteLater()
        self.fields_widget = QWidget()
        self.fields_widget.setProperty('class', 'transparent_panel')
        self.fields_widget.setAutoFillBackground(False)
        self.fields_widget.setLayout(QVBoxLayout())
        self.fields_widget.layout().setContentsMargins(0, 6, 0, 6)
        self.fields_widget.layout().setSpacing(10)
        theme = title_themes.of(self.title)
        values = title_themes.values(self.title)
        switches = {f.get('visible_if') for f in theme.fields if f.get('visible_if')}
        loose = [f for f in theme.fields if f['key'] not in switches and not f.get('visible_if')]
        if loose:
            self.fields_widget.layout().addWidget(self._group(theme, None, loose, values))
        for field in theme.fields:
            if field['key'] in switches:
                inside = [f for f in theme.fields if f.get('visible_if') == field['key']]
                self.fields_widget.layout().addWidget(self._group(theme, field, inside, values))
        self.fields_widget.layout().addWidget(self._margins_group())
        self.fields_widget.layout().addWidget(self._transform_group())
        self.scroll.setWidget(self.fields_widget)
        if self.isVisible():
            self.fit()

    def fit(self):
        """As wide as the fields, as tall as they are up to half the screen.
        Measured once they have the stylesheet's fonts and padding (shown):
        before, they measure narrower than they draw, and the right of them
        is cut off."""
        self.fields_widget.ensurePolished()
        self.fields_widget.layout().activate()
        hint = self.fields_widget.sizeHint()
        frame = self.scroll.frameWidth() * 2
        self.scroll.setMinimumWidth(hint.width() + self.scroll.verticalScrollBar().sizeHint().width() + frame)
        screen = self.screen().availableGeometry().height() if self.screen() else 900
        self.scroll.setMinimumHeight(min(hint.height() + frame, int(screen * 0.5)))
        self.layout().activate()
        self.adjustSize()

    def showEvent(self, event):
        super().showEvent(event)
        self.fit()

    def _group(self, theme, switch, fields, values):
        group = QGroupBox(field_label(theme, switch) if switch else '')
        # The stylesheet's padding is the group's only inset; with no title
        # it needs no room on top for one.
        group.setProperty('untitled', switch is None)
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(10)
        group.setLayout(grid)
        if switch is not None:
            group.setCheckable(True)
            group.setChecked(values[switch['key']])
            group.toggled.connect(lambda on, key=switch['key']: self._set(key, on))
        for number, field in enumerate(fields):
            column, _control = field_control(field, values[field['key']], field_label(theme, field),
                                             lambda option, field=field: option_label(theme, field, option),
                                             self._set, self)
            grid.addLayout(column, number // COLUMNS, number % COLUMNS, Qt.AlignLeft | Qt.AlignTop)
        grid.setColumnStretch(COLUMNS, 1)
        return group

    # --- place and opacity, as a subtitle's (modules.position, modules.appearance)
    def _margins_group(self):
        """The title's margins from the edge it is placed at, how far it is
        moved from there and how opaque it is, at the playhead, each with
        its key button."""
        group = QGroupBox(_('title_panel.place'))
        group.setObjectName('title_margins_group')
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(10)
        group.setLayout(grid)
        self.margin_spins, self.margin_keys = {}, {}
        for row, key in enumerate((*MARGIN_AXES, *DRAWN)):
            label = QLabel(_(f'formatting.position_{key}'))
            spin = QDoubleSpinBox()
            spin.setObjectName(f'title_margin_{key}')
            spin.setDecimals(1)
            spin.setSingleStep(5 if key == 'opacity' else 0.5)
            if key in DRAWN:
                spin.setRange(*DRAWN[key][2])
            spin.setSuffix(' %')
            spin.setKeyboardTracking(False)
            spin.setCorrectionMode(QAbstractSpinBox.CorrectToNearestValue)
            spin.setToolTip(_(f'formatting.position_{key}_tip'))
            spin.valueChanged.connect(lambda _value=0, k=key: self._set_margin(k))
            label.setBuddy(spin)
            if key in DRAWN:
                button = keyframe_widgets.KeyframeButton(DRAWN[key][0], lambda: self.title)
            else:
                button = keyframe_widgets.KeyframeButton(position.MARGIN_PATHS[MARGIN_AXES[key]], lambda: self.title,
                                                         value=lambda k=key: self._margin_now(k))
            button.changed.connect(self._margin_keys_changed)
            grid.addWidget(label, row, 0)
            grid.addWidget(spin, row, 1)
            grid.addWidget(button, row, 2)
            self.margin_spins[key], self.margin_keys[key] = spin, button
        grid.setColumnStretch(3, 1)
        self._show_margins()
        return group

    @staticmethod
    def _safe():
        player = session.CONFIG.get('videoplayer', {})
        return player.get('safe_margin_title_x', 10) / 100, player.get('safe_margin_title_y', 10) / 100

    def _into(self):
        """Seconds into the title the playhead is, on its grid of frames."""
        return keyframes.time_in(self.title, keyframe_widgets.playhead(), keyframe_widgets.frame_rate())

    def _margins(self):
        """(across, up-or-down) percentages the title stands at, at the playhead."""
        return position.margins(position.at(self.title, self._into()), title_themes.keypad(self.title), self._safe())

    def _margin_now(self, key):
        """A margin as the title shows it at the playhead, as a file writes
        it: what a first key holds."""
        across, down = self._margins()
        return position.percent(across if key == 'horizontal' else down)

    def _show_margins(self):
        """The margin numbers as the title stands at the playhead; a centred
        axis runs either way from the middle, one at an edge only inwards."""
        if not self.margin_spins:
            return
        keypad = title_themes.keypad(self.title)
        across, down = self._margins()
        for key, value, centred in (('horizontal', across, keypad in (2, 5, 8)),
                                    ('vertical', down, keypad in (4, 5, 6))):
            spin = self.margin_spins[key]
            spin.blockSignals(True)
            spin.setRange(-50, 50) if centred else spin.setRange(0, 100)
            spin.setValue(value)
            spin.blockSignals(False)
        for key, (path, unit, _limits) in DRAWN.items():
            spin = self.margin_spins[key]
            spin.blockSignals(True)
            spin.setValue(keyframes.value_at(self.title, path, self._into()) * unit)
            spin.blockSignals(False)
        for button in self.margin_keys.values():
            button.refresh()

    def _set_margin(self, key):
        """A number typed: at the playhead, a key there for one that moves."""
        history.history_append()
        into, value = self._into(), self.margin_spins[key].value()
        if key in DRAWN:
            path, unit, _limits = DRAWN[key]
            if keyframes.animates(self.title, path):
                keyframes.edit_value(self.title, path, into, value / unit)
            else:
                appearance.store(self.title, path, value / unit)
        else:
            place = position.at(self.title, into)
            place = place._replace(**{MARGIN_AXES[key]: position.percent(value)})
            position.set_margins(self.title, place, into)
        self.margin_keys[key].refresh()
        self.changed.emit()

    def _margin_keys_changed(self):
        self._show_margins()
        session.set_unsaved(True)
        self.changed.emit()

    def _drop_margins(self):
        """The title back where its placement puts it: margins and their keys gone."""
        position.store(self.title, position.of(self.title)._replace(h='', v=''))
        position.drop_margin_keys(self.title)

    def _drop_drawn(self):
        """The title not moved and fully opaque, and their keys gone."""
        for path, _unit, _limits in DRAWN.values():
            appearance.store(self.title, path, 1.0 if path == appearance.OPACITY else 0.0)
        appearance.drop_keys(self.title)

    def _transform_group(self):
        """The title turned and sized as a whole, whatever its theme; moved
        too, where it is by these numbers already."""
        values = title_themes.transform_values(self.title)
        group = QGroupBox(_('title_panel.transform'))
        group.setObjectName('title_transform_group')
        group.setCheckable(True)
        group.setChecked(values['on'])
        group.toggled.connect(lambda on: self._set_transform('on', on))
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(10)
        group.setLayout(grid)
        shown = [field for field in title_themes.TRANSFORM_FIELDS
                 if field['key'] not in ('x', 'y') or values[field['key']] != field['default']]
        for number, field in enumerate(shown):
            column, _control = field_control(field, values[field['key']], _(f'title_panel.transform_{field["key"]}'),
                                             lambda option: str(option), self._set_transform, self)
            grid.addLayout(column, number // COLUMNS, number % COLUMNS, Qt.AlignLeft | Qt.AlignTop)
        grid.setColumnStretch(COLUMNS, 1)
        return group

    def _set_transform(self, key, value):
        history.history_append()
        try:
            value = title_themes.set_transform(self.title, key, value)
        except (KeyError, ValueError):
            return None
        self.changed.emit()
        return value

    def _set(self, key, value):
        history.history_append()
        try:
            value = title_themes.set_value(self.title, key, value)
        except (KeyError, ValueError):
            return None
        if key == 'placement':
            # Margins kept would be counted from another edge now.
            self._drop_margins()
            self._show_margins()
        self.changed.emit()
        return value

    def reset(self):
        placed = position.of(self.title)
        if self.title.get('title_settings') or self.title.get('title_transform') or placed.h or placed.v \
                or position.moves(self.title) or appearance.drawn(self.title) or appearance.animates(self.title):
            history.history_append()
            self.title['title_settings'] = {}
            self.title.pop('title_transform', None)
            self._drop_margins()
            self._drop_drawn()
            self.build()
            self.changed.emit()


class TitlePanel(EditorSelector):
    """A title's theme, picked from a list beside the speaker's place, and
    the button to its settings (`settings_button`, placed by whoever places
    the panel). `title` gives the title shown (the selected
    one); `changed` after a change to it."""

    changed = Signal()

    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.setObjectName('title_panel')
        self.title = title
        self.combobox.activated.connect(self._picked)
        # Its settings, behind an icon (the theme cards' options).
        # Not inside the selector: its place sets it where it goes (beside it,
        # a button as the formatting's are).
        self.settings_button = QPushButton()
        self.settings_button.setObjectName('title_panel_settings_button')
        self.settings_button.setProperty('class', 'subtitle_formatting_button')
        self.settings_button.setIcon(theme.icon('theme_card_options.svg'))
        self.settings_button.clicked.connect(self.open_settings)
        self.dialog = None
        # Its design, in the title editor (interface/title_editor.py).
        self.design_button = QPushButton()
        self.design_button.setObjectName('title_panel_design_button')
        self.design_button.setProperty('class', 'subtitle_formatting_button')
        self.design_button.setIcon(theme.icon('theme_card_edit.svg'))
        self.design_button.clicked.connect(self.open_design)

    def refresh(self, force=False):
        """Show the selected title's theme."""
        title = self.title()
        if not isinstance(title, dict):
            return
        current = title_themes.of(title)
        self.setLabel(_('title_panel.theme'))
        self.settings_button.setToolTip(_('title_panel.settings'))
        self.settings_button.setAccessibleName(_('title_panel.settings'))
        self.design_button.setToolTip(_('title_editor.edit_design'))
        self.design_button.setAccessibleName(_('title_editor.edit_design'))
        self.design_button.setEnabled(current.file is not None)
        self.combobox.blockSignals(True)
        self.combobox.clear()
        for available in title_themes.available().values():
            # A version made for one title is that title's alone.
            if available.id.startswith(themes.LOCAL) and available.id != current.id:
                continue
            self.combobox.addItem(theme_name(available), available.id)
        self.combobox.setCurrentIndex(self.combobox.findData(current.id))
        self.combobox.blockSignals(False)
        self.fit()

    def open_settings(self):
        title = self.title()
        if not isinstance(title, dict):
            return
        self.dialog = TitleSettingsDialog(title, self.window())
        self.dialog.changed.connect(self.changed.emit)
        self.dialog.exec()

    def open_design(self):
        from subtitld.interface import title_editor
        title = self.title()
        if isinstance(title, dict) and title_editor.edit_title(title, self.window()):
            self.refresh()
            self.changed.emit()

    def _picked(self, index):
        title = self.title()
        theme_id = self.combobox.itemData(index)
        if not isinstance(title, dict) or not theme_id or theme_id == title_themes.of(title).id:
            return
        history.history_append()
        title['title_theme'] = theme_id
        # The theme picked is the one the next title gets.
        title_themes.set_current(theme_id)
        self.refresh()
        self.changed.emit()
