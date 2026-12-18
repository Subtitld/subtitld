"""The quality check's panel: which preset each track is checked by, its
rules and values, the problems found and their fixes, and spelling.

The preset picker lists the presets for the track's language first. Its
variants (children's programmes, SDH, ...) are check boxes under it, and
a card draws what the preset asks (interface.quality_preset_card).
Changing a value makes the track's preset the project's own, "custom",
which can be saved as a preset of the user's, exported, or imported back.
Its subtitld.cc button opens, under it, the presets people share there,
for the track's language, to install and check by (interface.preset_browser).

The problems are listed in time order. Picking one goes to its subtitle;
Fix fixes it; Fix all shows what fixing every one that has a fix would
change, each change can be left out, and the rest is one undo step.
"""

import os

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QAbstractItemView, QAbstractSpinBox, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog,
                               QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from subtitld.interface import left_panel, preset_browser
from subtitld.interface import spelling_highlighter
from subtitld.interface import utils as interface_utils
from subtitld.interface.quality_preset_card import PresetCard
from subtitld.interface.translation import _
from subtitld.modules import quality_check, session, spelling, utils
from subtitld.modules.quality_check import presets, store


def load(self):
    tab_name = 'qualitycheck'

    panel = left_panel.left_panel(parent=self, tab_name=tab_name, update_callback=update, translate_callback=translate)
    self.left_panel_qualitycheck_panel = panel

    scroll = QScrollArea()
    scroll.setObjectName('left_panel_qualitycheck_panel_scroll')
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QScrollArea.NoFrame)
    # Texts wrap to the panel's width: never a sideways scroll.
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    panel.layout().addWidget(scroll)

    page = QWidget()
    page.setProperty('class', 'transparent_panel')
    page.setObjectName('left_panel_qualitycheck_panel_widget')
    page.setLayout(QVBoxLayout())
    page.layout().setContentsMargins(0, 0, 0, 0)
    page.layout().setSpacing(10)
    scroll.setWidget(page)
    self.left_panel_qualitycheck_panel_widget = page

    self.global_panel_tabwidget_show_statistics_checkbox = QCheckBox()
    self.global_panel_tabwidget_show_statistics_checkbox.clicked.connect(lambda: _save_switches(self))
    page.layout().addWidget(self.global_panel_tabwidget_show_statistics_checkbox)

    group = QGroupBox()
    group.setCheckable(True)
    group.setLayout(QVBoxLayout())
    group.layout().setContentsMargins(0, 0, 0, 0)
    group.layout().setSpacing(12)
    group.clicked.connect(lambda: _save_switches(self))
    self.global_panel_tabwidget_quality_enable_groupbox = group
    page.layout().addWidget(group)

    # -- what it is checked by ---------------------------------------------- #
    self.qc_track_label = _widget_label()
    self.qc_track = QComboBox()
    self.qc_track.activated.connect(lambda _index: refresh_preset(self))
    group.layout().addLayout(_column(self.qc_track_label, self.qc_track))

    self.qc_preset_label = _widget_label()
    self.qc_preset = QComboBox()
    self.qc_preset.setMinimumWidth(220)
    self.qc_preset.activated.connect(lambda index: _preset_picked(self, index))
    group.layout().addLayout(_column(self.qc_preset_label, self.qc_preset))

    self.qc_variants = QWidget()
    self.qc_variants.setLayout(QVBoxLayout())
    self.qc_variants.layout().setContentsMargins(0, 0, 0, 0)
    self.qc_variants.layout().setSpacing(6)
    group.layout().addWidget(self.qc_variants)

    self.qc_card = PresetCard()
    group.layout().addWidget(self.qc_card)

    self.qc_source = QLabel()
    self.qc_source.setProperty('class', 'units_label')
    self.qc_source.setOpenExternalLinks(True)
    self.qc_source.setWordWrap(True)
    group.layout().addWidget(self.qc_source)

    self.qc_save_as = QPushButton()
    self.qc_save_as.clicked.connect(lambda: _save_as(self))
    self.qc_import = QPushButton()
    self.qc_import.clicked.connect(lambda: _import(self))
    self.qc_export = QPushButton()
    self.qc_export.clicked.connect(lambda: _export(self))
    self.qc_delete = QPushButton()
    self.qc_delete.clicked.connect(lambda: _delete(self))
    group.layout().addLayout(_button_grid(self.qc_save_as, self.qc_import, self.qc_export, self.qc_delete))

    # -- presets on subtitld.cc: a section that opens in the panel, as a
    # speaker card's Dubbing does ------------------------------------------ #
    self.qc_store_section = _store_section()
    self.qc_store_section.setObjectName('qc_store_section')
    self.qc_store_section.expanded_changed.connect(lambda on: _store_show(self, on))
    self.qc_store = preset_browser.PresetBrowser(lambda: _current_track(self))
    self.qc_store.heading.hide()        # the section's header names it
    self.qc_store.installed.connect(lambda: (refresh_preset(self), _refresh_views(self)))
    self.qc_store.used.connect(lambda: (refresh_preset(self), _refresh_views(self)))
    self.qc_store_section.set_content(self.qc_store)
    # Its footer, as a dialog's: the gallery on the light tab at the right,
    # as the dialog's main button.
    footer = QWidget()
    footer.setObjectName('dialog_bottom')
    footer.setLayout(QHBoxLayout())
    footer.layout().setContentsMargins(0, 0, 0, 0)
    footer.layout().setSpacing(0)
    footer.layout().addStretch()
    tab = QWidget()
    tab.setObjectName('dialog_bottom_right')
    tab.setAttribute(Qt.WA_StyledBackground, True)
    tab.setLayout(QHBoxLayout())
    tab.layout().setContentsMargins(24, 0, 5, 0)     # the slant, and the rounded cap
    gallery = self.qc_store.gallery
    gallery.parentWidget().layout().removeWidget(gallery)
    gallery.setProperty('class', 'accept_button')
    tab.layout().addWidget(gallery)
    footer.layout().addWidget(tab)
    self.qc_store_section.set_content(footer)
    # At the top, before the picker: after the track only, which it follows.
    group.layout().insertWidget(1, self.qc_store_section)
    self.qc_store_show = lambda on: _store_show(self, on)

    # -- the rules ---------------------------------------------------------- #
    self.qc_rules_label = _widget_label()
    group.layout().addWidget(self.qc_rules_label)
    self.qc_rules = QWidget()
    self.qc_rules.setLayout(QVBoxLayout())
    self.qc_rules.layout().setContentsMargins(0, 0, 0, 0)
    self.qc_rules.layout().setSpacing(6)
    group.layout().addWidget(self.qc_rules)
    self.qc_rule_widgets = {}

    # -- the problems ------------------------------------------------------- #
    self.qc_problems_label = _widget_label()
    group.layout().addWidget(self.qc_problems_label)
    self.qc_summary = QLabel()
    self.qc_summary.setProperty('class', 'units_label')
    group.layout().addWidget(self.qc_summary)
    self.qc_previous = QPushButton()
    self.qc_previous.clicked.connect(lambda: go_to_problem(self, -1))
    self.qc_next = QPushButton()
    self.qc_next.clicked.connect(lambda: go_to_problem(self, 1))
    self.qc_fix = QPushButton()
    self.qc_fix.clicked.connect(lambda: _fix_selected(self))
    self.qc_fix_all = QPushButton()
    self.qc_fix_all.clicked.connect(lambda: fix_all(self))
    # The problem picked, written as a note on its subtitle (the Review panel).
    self.qc_note = QPushButton()
    self.qc_note.clicked.connect(lambda: _note_selected(self))
    group.layout().addLayout(_button_grid(self.qc_previous, self.qc_next, self.qc_fix, self.qc_fix_all, self.qc_note))
    self.qc_list = QListWidget()
    self.qc_list.setMinimumHeight(220)
    self.qc_list.setSelectionMode(QAbstractItemView.SingleSelection)
    self.qc_list.setWordWrap(True)
    self.qc_list.currentItemChanged.connect(lambda item, _old: _problem_picked(self, item))
    self.qc_list.itemDoubleClicked.connect(lambda _item: _fix_selected(self))
    group.layout().addWidget(self.qc_list)

    # Sentences, so they wrap: in German this one alone was wider than the
    # panel and pushed everything above it past its right edge.
    row, self.left_panel_qualitycheck_break_text_when_sending_text_to_adjacent_checkbox = _wrapping_check('')
    self.left_panel_qualitycheck_break_text_when_sending_text_to_adjacent_checkbox.clicked.connect(
        lambda: _save_switches(self))
    page.layout().addWidget(row)

    # -- spelling as the user types, and the dictionaries ------------------- #
    page.layout().addSpacing(10)
    self.left_panel_qualitycheck_spelling_label = _widget_label()
    page.layout().addWidget(self.left_panel_qualitycheck_spelling_label)
    row, self.left_panel_qualitycheck_spelling_typing_checkbox = _wrapping_check('')
    self.left_panel_qualitycheck_spelling_typing_checkbox.clicked.connect(spelling_highlighter.set_enabled)
    page.layout().addWidget(row)
    self.left_panel_qualitycheck_spelling_dictionaries = []
    for language in (spelling.subtitle_language, spelling.translation_language):
        line = QHBoxLayout()
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(5)
        label = QLabel()
        label.setProperty('class', 'units_label')
        label.setWordWrap(True)
        line.addWidget(label, 1)
        button = QPushButton()
        button.clicked.connect(lambda _checked=False, language=language: (spelling.download_async(language()),
                                                                           update_spelling(self)))
        line.addWidget(button, 0, Qt.AlignRight)
        page.layout().addLayout(line)
        self.left_panel_qualitycheck_spelling_dictionaries.append((language, label, button))
    spelling_highlighter.answers().arrived.connect(lambda _language: (update_spelling(self), schedule_problems(self)))

    page.layout().addStretch()

    self.qc_problems = []
    self.qc_problems_timer = QTimer(self)
    self.qc_problems_timer.setSingleShot(True)
    self.qc_problems_timer.setInterval(400)
    self.qc_problems_timer.timeout.connect(lambda: refresh_problems(self))
    session._document_change_callbacks.append(lambda: schedule_problems(self))
    session._document_loaded_callbacks.append(lambda: (refresh_preset(self), schedule_problems(self)))


# --------------------------------------------------------------------------- #
# Small builders                                                               #
# --------------------------------------------------------------------------- #
def _widget_label(text=''):
    label = QLabel(text)
    label.setProperty('class', 'widget_label')
    return label


def _column(label, control):
    column = QVBoxLayout()
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(2)
    column.addWidget(label, 0, Qt.AlignLeft)
    column.addWidget(control, 0, Qt.AlignLeft)
    return column


def _text(key, fallback):
    translated = _(key)
    return fallback if translated == key else translated


def variant_label(name):
    return _text(f'quality_check.variant.{name}', name.replace('_', ' '))


def rule_label(rule_id):
    return _text(f'quality_check.rule.{rule_id}', rule_id.replace('_', ' '))


def param_label(rule_id, key):
    return _text(f'quality_check.param.{rule_id}.{key}', key.replace('_', ' '))


def _current_track(self):
    track = self.qc_track.currentData() if self.qc_track.count() else None
    return track or presets.ORIGINAL


def _refresh_views(self):
    """Paint the subtitles again: the list, the timelines and the stats."""
    quality_check.invalidate()
    from subtitld.interface import left_panel_subtitleslist
    try:
        left_panel_subtitleslist.update(self)
    except (AttributeError, RuntimeError):
        pass
    for name in ('timeline_widget',):
        widget = getattr(self, name, None)
        if widget is not None:
            widget.update()
    vtimeline = getattr(self, 'vtimeline_panel', None)
    if vtimeline is not None and hasattr(vtimeline, 'canvas'):
        vtimeline.canvas.update()
    schedule_problems(self)


# --------------------------------------------------------------------------- #
# Showing                                                                      #
# --------------------------------------------------------------------------- #
def show(self):
    update(self)


def hide(self):
    pass


def update(self):
    config = session.CONFIG['quality_check']
    self.global_panel_tabwidget_show_statistics_checkbox.setChecked(config.get('show_statistics', False))
    self.global_panel_tabwidget_quality_enable_groupbox.setChecked(config.get('enabled', False))
    self.left_panel_qualitycheck_break_text_when_sending_text_to_adjacent_checkbox.setChecked(
        config.get('break_text_when_sending_text_to_adjacent', False))
    refresh_tracks(self)
    refresh_preset(self)
    refresh_problems(self)
    update_spelling(self)


def refresh_tracks(self):
    current = _current_track(self)
    self.qc_track.blockSignals(True)
    self.qc_track.clear()
    for track in quality_check.tracks():
        language = spelling_highlighter.language_name(presets.track_language(track or presets.ORIGINAL))
        key = 'quality_check.track.translation' if track else 'quality_check.track.subtitles'
        self.qc_track.addItem(_(key).format(language=language), track or presets.ORIGINAL)
    index = self.qc_track.findData(current)
    self.qc_track.setCurrentIndex(max(0, index))
    self.qc_track.blockSignals(False)
    shown = self.qc_track.count() > 1
    self.qc_track.setVisible(shown)
    self.qc_track_label.setVisible(shown)


def preset_name(preset):
    if preset['id'] == presets.CUSTOM_ID:
        based = preset.get('based_on_name')
        return _('quality_check.custom_based_on').format(name=based) if based else _('quality_check.custom')
    return preset['name']


def refresh_preset(self):
    """The picker, variants, card and rules of the track picked."""
    track = _current_track(self)
    preset, variants, _own = presets.selection(track)
    language = presets.track_language(track)

    self.qc_preset.blockSignals(True)
    self.qc_preset.clear()
    if preset['id'] == presets.CUSTOM_ID:
        self.qc_preset.addItem(preset_name(preset), presets.CUSTOM_ID)
        self.qc_preset.insertSeparator(self.qc_preset.count())
    fitting = presets.for_language(language)
    good = [p for p, fit in fitting if fit >= 1]
    general = [p for p, fit in fitting if fit == 0.5]
    others = [p for p, fit in fitting if fit == 0]
    for block in (good, general, others):
        if not block:
            continue
        if self.qc_preset.count() and self.qc_preset.itemData(self.qc_preset.count() - 1) is not None:
            self.qc_preset.insertSeparator(self.qc_preset.count())
        for item in sorted(block, key=lambda p: p['name'].lower()):
            self.qc_preset.addItem(item['name'], item['id'])
    self.qc_preset.setCurrentIndex(max(0, self.qc_preset.findData(preset['id'])))
    self.qc_preset.blockSignals(False)

    layout = self.qc_variants.layout()
    while layout.count():
        widget = layout.takeAt(0).widget()
        if widget is not None:
            widget.setParent(None)
            widget.deleteLater()
    for name in presets.variant_ids(preset):
        row, box = _wrapping_check(variant_label(name))
        box.setChecked(name in variants)
        box.toggled.connect(lambda _on, self=self: _variants_changed(self))
        box.setProperty('variant', name)
        layout.addWidget(row)
    self.qc_variants.setVisible(bool(presets.variant_ids(preset)))

    self.qc_card.set_rules(presets.apply_variants(preset, variants), language)
    source = preset.get('source') or ''
    parts = []
    if preset.get('author'):
        parts.append(_('quality_check.by').format(author=preset['author']))
    if source:
        parts.append(f'<a href="{source}">{_("quality_check.source")}</a>')
    self.qc_source.setText(' · '.join(parts))
    self.qc_source.setVisible(bool(parts))
    self.qc_delete.setVisible(preset['id'] in presets.user_presets())
    _build_rules(self, track, presets.apply_variants(preset, variants))
    if self.qc_store.isVisible():
        self.qc_store.track_changed()


def _build_rules(self, track, rules):
    layout = self.qc_rules.layout()
    while layout.count():
        widget = layout.takeAt(0).widget()
        if widget is not None:
            widget.setParent(None)
            widget.deleteLater()
    self.qc_rule_widgets = {}
    for rule_id, rule in quality_check.RULES.items():
        if track != presets.ORIGINAL and rule.kind == 'timing':
            continue
        box = QGroupBox(rule_label(rule_id))
        box.setCheckable(True)
        box.setChecked(rule_id in rules)
        box.setLayout(QGridLayout())
        box.layout().setContentsMargins(10, 6, 10, 6)
        box.layout().setHorizontalSpacing(10)
        box.layout().setVerticalSpacing(4)
        # The label wraps in what the controls leave it.
        box.layout().setColumnStretch(0, 1)
        box.toggled.connect(lambda on, rule_id=rule_id: _rule_toggled(self, rule_id, on))
        values = rules.get(rule_id) or rule.defaults()
        row = 0
        for param in rule.params:
            control = _param_control(self, rule_id, param, values.get(param.key, param.default))
            if param.type == 'bool':
                box.layout().addWidget(control, row, 0, 1, 2)
            else:
                label = QLabel(param_label(rule_id, param.key))
                label.setProperty('class', 'units_label')
                label.setWordWrap(True)
                box.layout().addWidget(label, row, 0)
                box.layout().addWidget(control, row, 1, Qt.AlignLeft)
            row += 1
        if not rule.params:
            box.layout().addWidget(_hint(_text(f'quality_check.rule_hint.{rule_id}', '')), 0, 0)
        layout.addWidget(box)
        self.qc_rule_widgets[rule_id] = box
    # Laid out now, not at the next pass: the page in its scroll area would
    # otherwise be shown squeezed to the old height for a moment.
    self.left_panel_qualitycheck_panel_widget.layout().activate()


def _hint(text):
    label = QLabel(text)
    label.setProperty('class', 'units_label')
    label.setWordWrap(True)
    return label


def _button_grid(*buttons):
    """Buttons two to a row: four in one row are wider than the panel
    in many languages."""
    grid = QGridLayout()
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setSpacing(5)
    for index, button in enumerate(buttons):
        # A last button on its own takes both columns: alone in the first,
        # a long one ("Record as a note") widened it past the panel.
        span = 2 if index == len(buttons) - 1 and index % 2 == 0 else 1
        grid.addWidget(button, index // 2, index % 2, 1, span)
    grid.setColumnStretch(2, 1)
    return grid


def _wrapping_check(text):
    """A check box whose text wraps, as a QCheckBox's own can't: a long
    translation would otherwise widen the whole panel. Clicking the text
    ticks the box, as with a QCheckBox."""
    row = QWidget()
    row.setLayout(QHBoxLayout())
    row.layout().setContentsMargins(0, 0, 0, 0)
    row.layout().setSpacing(2)
    box = QCheckBox()
    box.setAccessibleName(text)
    label = QLabel(text)
    label.setProperty('class', 'check_label')
    label.setWordWrap(True)
    # A click on the text ticks the box as a click on the box does (clicked
    # too, which is what the panel's switches listen to).
    label.mousePressEvent = lambda event: box.click() if box.isEnabled() else None
    # Its text can change with the interface's language: _set_check_text.
    box.text_label = label
    row.layout().addWidget(box, 0, Qt.AlignTop)
    row.layout().addWidget(label, 1)
    return row, box


def _set_check_text(box, text):
    """The text of a check box _wrapping_check made."""
    box.text_label.setText(text)
    box.setAccessibleName(text)


def _param_control(self, rule_id, param, value):
    track = _current_track(self)
    if param.type == 'bool':
        row, control = _wrapping_check(param_label(rule_id, param.key))
        control.setChecked(bool(value))
        control.toggled.connect(lambda on: _set_value(self, track, rule_id, param.key, on))
        return row
    if param.type in ('int', 'number'):
        control = QSpinBox() if param.type == 'int' else QDoubleSpinBox()
        if param.type == 'number':
            control.setDecimals(1)
        control.setRange(int(param.minimum) if param.type == 'int' else param.minimum,
                         int(param.maximum) if param.type == 'int' else param.maximum)
        control.setCorrectionMode(QAbstractSpinBox.CorrectToNearestValue)
        control.setValue(value or 0)
        control.setSpecialValueText(_('quality_check.off'))
        control.editingFinished.connect(lambda: _set_value(self, track, rule_id, param.key, control.value()))
        return control
    # A time: a number and its unit, frames or seconds.
    holder = QWidget()
    holder.setLayout(QHBoxLayout())
    holder.layout().setContentsMargins(0, 0, 0, 0)
    holder.layout().setSpacing(4)
    unit = QComboBox()
    unit.addItem(_('units.frames'), 'frames')
    unit.addItem(_('units.seconds'), 'seconds')
    number = QDoubleSpinBox()
    # Kept readable when a long label beside them wants the room.
    number.setMinimumWidth(64)
    unit.setMinimumWidth(92)
    number.setCorrectionMode(QAbstractSpinBox.CorrectToNearestValue)
    number.setSpecialValueText(_('quality_check.off'))

    def show_in(chosen, amount):
        number.blockSignals(True)
        number.setDecimals(0 if chosen == 'frames' else 3)
        number.setRange(0, param.maximum * 300 if chosen == 'frames' else param.maximum)
        number.setValue(amount)
        number.blockSignals(False)

    in_frames = isinstance(value, dict) and 'frames' in value
    unit.setCurrentIndex(0 if in_frames else 1)
    show_in('frames' if in_frames else 'seconds', float((value or {}).get('frames' if in_frames else 'seconds') or 0))
    shown = {'unit': unit.currentData()}

    def save():
        chosen = unit.currentData()
        amount = number.value()
        if chosen != shown['unit']:
            # The same time in the other unit, at the video's frame rate.
            fps = quality_check.frame_rate()
            amount = amount * fps if chosen == 'frames' else amount / fps
            shown['unit'] = chosen
            show_in(chosen, amount)
        amount = int(round(amount)) if chosen == 'frames' else round(amount, 3)
        _set_value(self, track, rule_id, param.key, {chosen: amount})
    number.editingFinished.connect(save)
    unit.activated.connect(lambda _index: save())
    holder.layout().addWidget(number)
    holder.layout().addWidget(unit)
    return holder


# --------------------------------------------------------------------------- #
# Changes                                                                      #
# --------------------------------------------------------------------------- #
def _save_switches(self):
    config = session.CONFIG['quality_check']
    config['show_statistics'] = self.global_panel_tabwidget_show_statistics_checkbox.isChecked()
    config['enabled'] = self.global_panel_tabwidget_quality_enable_groupbox.isChecked()
    config['break_text_when_sending_text_to_adjacent'] = \
        self.left_panel_qualitycheck_break_text_when_sending_text_to_adjacent_checkbox.isChecked()
    _refresh_views(self)


def _store_section():
    """The speaker card's collapsible section, saying when it opens or
    closes, its corners rounded as it stands alone in the panel."""
    # Imported here: left_panel_speakers imports left_panel, which imports
    # this module.
    from subtitld.interface.left_panel_speakers import CollapsibleSection

    class StoreSection(CollapsibleSection):
        expanded_changed = Signal(bool)

        def set_expanded(self, expanded):
            changed = bool(expanded) != self.is_expanded()
            super().set_expanded(expanded)
            # Its header's corners follow it (stylesheet: #qc_store_section).
            self.header.style().unpolish(self.header)
            self.header.style().polish(self.header)
            if changed:
                self.expanded_changed.emit(bool(expanded))

    return StoreSection()


def _store_show(self, on):
    """The presets on subtitld.cc, under the picker, or not."""
    if self.qc_store_section.is_expanded() != on:
        self.qc_store_section.set_expanded(on)       # comes back here
        return
    if on and self.qc_store.share_id is None:
        self.qc_store.track_changed()


def _preset_picked(self, index):
    preset_id = self.qc_preset.itemData(index)
    if not preset_id or preset_id == presets.CUSTOM_ID:
        return
    presets.choose(_current_track(self), preset_id)
    refresh_preset(self)
    _refresh_views(self)


def _variants_changed(self):
    picked = []
    for box in self.qc_variants.findChildren(QCheckBox):
        if box.isChecked():
            picked.append(box.property('variant'))
    presets.set_variants(_current_track(self), picked)
    QTimer.singleShot(0, lambda: (refresh_preset(self), _refresh_views(self)))


def _rule_toggled(self, rule_id, on):
    presets.set_rule(_current_track(self), rule_id, on)
    # Rebuilt after the click is over: the box that was clicked goes.
    QTimer.singleShot(0, lambda: (refresh_preset(self), _refresh_views(self)))


def _set_value(self, track, rule_id, key, value):
    preset, variants, _own = presets.selection(track)
    if (presets.apply_variants(preset, variants).get(rule_id) or {}).get(key) == value:
        return
    presets.set_value(track, rule_id, key, value)
    QTimer.singleShot(0, lambda: (refresh_preset(self), _refresh_views(self)))


def _message(self, title, text):
    dialog = interface_utils.SimpleDialog(self, title=title)
    dialog.content.layout().addWidget(QLabel(text))
    dialog.reject_button.hide()
    dialog.retranslate()
    dialog.exec()


def _save_as(self):
    track = _current_track(self)
    preset, _variants, _own = presets.selection(track)
    dialog = interface_utils.SimpleDialog(self, title=_('quality_check.save_as_title'))
    field = QLineEdit(preset_name(preset) if preset['id'] != presets.CUSTOM_ID else preset.get('based_on_name') or '')
    field.selectAll()
    dialog.content.layout().setContentsMargins(15, 15, 15, 15)
    dialog.content.layout().addWidget(_widget_label(_('quality_check.preset_name')))
    dialog.content.layout().addWidget(field)
    dialog.retranslate()
    if dialog.exec() and field.text().strip():
        presets.save_as(track, field.text().strip())
        refresh_preset(self)
        _refresh_views(self)


def _import(self):
    path = QFileDialog.getOpenFileName(parent=self, caption=_('quality_check.import_title'),
                                       dir=os.path.expanduser('~'), filter=_('quality_check.file_filter'))[0]
    if not path:
        return
    try:
        preset_id = presets.import_file(path)
    except (OSError, ValueError) as error:
        _message(self, _('quality_check.import_title'), _('quality_check.import_failed').format(error=error))
        return
    presets.choose(_current_track(self), preset_id)
    refresh_preset(self)
    _refresh_views(self)


def _export(self):
    track = _current_track(self)
    preset, _variants, _own = presets.selection(track)
    name = presets._slug(preset_name(preset)) + '.json'
    path = QFileDialog.getSaveFileName(parent=self, caption=_('quality_check.export_title'),
                                       dir=os.path.join(os.path.expanduser('~'), name),
                                       filter=_('quality_check.file_filter'))[0]
    if not path:
        return
    try:
        presets.export(track, path)
    except (OSError, ValueError) as error:
        _message(self, _('quality_check.export_title'), _('quality_check.export_failed').format(error=error))


def _delete(self):
    track = _current_track(self)
    preset, _variants, _own = presets.selection(track)
    dialog = interface_utils.SimpleDialog(self, title=_('quality_check.delete_title'))
    dialog.content.layout().addWidget(QLabel(_('quality_check.delete_question').format(name=preset['name'])))
    dialog.retranslate()
    if dialog.exec():
        presets.delete(preset['id'])
        store.forget(preset['id'])
        quality = getattr(session.SUBTITLE, 'quality', None) or {}
        (quality.get('tracks') or {}).pop(track, None)
        presets.changed()
        refresh_preset(self)
        _refresh_views(self)


# --------------------------------------------------------------------------- #
# The problems                                                                 #
# --------------------------------------------------------------------------- #
def schedule_problems(self):
    if getattr(self, 'qc_problems_timer', None) is not None:
        self.qc_problems_timer.start()


def _problem_text(issue):
    number = ''
    try:
        number = f'#{session.SUBTITLE.segments.index(issue.cue) + 1}  '
    except ValueError:
        pass
    return f'{number}{utils.get_timeline_time_str(issue.cue["start"], ms=True)}  {quality_check.message(issue)}'


def refresh_problems(self):
    """List the project's problems again, keeping the one picked."""
    if not self.left_panel_qualitycheck_panel.isVisible() and self.qc_list.count():
        return
    picked = self.qc_list.currentItem()
    picked_key = picked.data(Qt.UserRole).key() if picked is not None else None
    on = quality_check.enabled() and bool(session.SUBTITLE.segments)
    self.qc_problems = quality_check.report() if on else []
    self.qc_list.blockSignals(True)
    self.qc_list.clear()
    for issue in self.qc_problems:
        item = QListWidgetItem(_problem_text(issue))
        item.setData(Qt.UserRole, issue)
        if issue.severity == quality_check.WARNING:
            item.setForeground(self.qc_list.palette().placeholderText())
        self.qc_list.addItem(item)
        if picked_key is not None and issue.key() == picked_key:
            self.qc_list.setCurrentItem(item)
    self.qc_list.blockSignals(False)
    errors = sum(1 for issue in self.qc_problems if issue.severity == quality_check.ERROR)
    warnings = len(self.qc_problems) - errors
    cues = len({id(issue.cue) for issue in self.qc_problems})
    self.qc_summary.setText(_('quality_check.summary').format(errors=errors, warnings=warnings, subtitles=cues)
                            if self.qc_problems else _('quality_check.no_problems'))
    for button in (self.qc_previous, self.qc_next, self.qc_fix_all):
        button.setEnabled(bool(self.qc_problems))
    _update_fix_button(self)


def _update_fix_button(self):
    item = self.qc_list.currentItem()
    issue = item.data(Qt.UserRole) if item is not None else None
    self.qc_fix.setEnabled(issue is not None and quality_check.fix_for(issue) is not None)
    if hasattr(self, 'qc_note'):
        from subtitld.modules import review
        self.qc_note.setEnabled(issue is not None and review.can_write())


def _go_to(self, cue):
    session.SUBTITLE.selected = cue
    try:
        self.preview_panel_player.set_position(float(cue.get('start', 0.0)))
    except (AttributeError, RuntimeError, TypeError):
        pass
    try:
        from subtitld.interface import left_panel_subtitleslist
        left_panel_subtitleslist.update(self)
        qlist = self.subtitles_panel_qlistwidget
        qlist.scrollTo(qlist.model.get_index(cue), QAbstractItemView.EnsureVisible)
    except (AttributeError, RuntimeError, ValueError, ImportError):
        pass
    widget = getattr(self, 'timeline_widget', None)
    if widget is not None:
        widget.update()


def _problem_picked(self, item):
    _update_fix_button(self)
    if item is not None:
        _go_to(self, item.data(Qt.UserRole).cue)


def go_to_problem(self, step):
    """The next (1) or previous (-1) problem from the playhead."""
    if not self.qc_problems:
        return
    position = float(getattr(session.SUBTITLE, 'position', None) or 0.0)
    selected = session.SUBTITLE.selected
    starts = [issue.cue['start'] for issue in self.qc_problems]
    current = self.qc_list.currentRow()
    if current >= 0 and self.qc_problems[current].cue is selected:
        row = current + step
    elif step > 0:
        row = next((index for index, start in enumerate(starts) if start > position + 1e-3), 0)
    else:
        row = next((index for index in range(len(starts) - 1, -1, -1) if starts[index] < position - 1e-3),
                   len(starts) - 1)
    self.qc_list.setCurrentRow(row % len(self.qc_problems))


def _note_selected(self):
    item = self.qc_list.currentItem()
    if item is None:
        return
    from subtitld.interface import review_marks
    review_marks.note_issue(self, item.data(Qt.UserRole))


def _fix_selected(self):
    item = self.qc_list.currentItem()
    if item is None:
        return
    if quality_check.apply_fix(item.data(Qt.UserRole)):
        _refresh_views(self)
        refresh_problems(self)


def fix_all(self):
    """Show what fixing every problem would change; make what is kept."""
    plan = quality_check.plan_all()
    if not plan:
        _message(self, _('quality_check.fix_all_title'), _('quality_check.nothing_to_fix'))
        return
    dialog = interface_utils.SimpleDialog(self, title=_('quality_check.fix_all_title'))
    dialog.setMinimumWidth(560)
    dialog.make_resizable()
    content = dialog.content.layout()
    content.setContentsMargins(15, 15, 15, 15)
    intro = QLabel(_('quality_check.fix_all_intro').format(count=len(plan)))
    intro.setWordWrap(True)
    content.addWidget(intro)
    changes = QListWidget()
    changes.setMinimumHeight(360)
    changes.setWordWrap(True)
    for change in plan:
        item = QListWidgetItem(_change_text(change))
        item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
        item.setCheckState(Qt.Checked)
        item.setData(Qt.UserRole, change)
        changes.addItem(item)
    content.addWidget(changes)
    dialog.retranslate()
    dialog.accept_button.setText(_('quality_check.fix_all_apply'))
    if not dialog.exec():
        return
    kept = [changes.item(index).data(Qt.UserRole) for index in range(changes.count())
            if changes.item(index).checkState() == Qt.Checked]
    if quality_check.apply_changes(kept):
        _refresh_views(self)
        refresh_problems(self)


def _change_text(change):
    lines = []
    number = ''
    try:
        number = f'#{session.SUBTITLE.segments.index(change.cue) + 1}  '
    except ValueError:
        pass
    lines.append(number + utils.get_timeline_time_str(change.before['start'], ms=True))
    for key in ('start', 'end'):
        if key in change.after:
            lines.append(_(f'quality_check.change.{key}').format(
                before=utils.get_timeline_time_str(change.before[key], ms=True),
                after=utils.get_timeline_time_str(change.after[key], ms=True)))
    for key, value in change.after.items():
        if key == 'text' or key.startswith('translation:'):
            lines.append(_('quality_check.change.text').format(before=change.before[key].replace('\n', ' / '),
                                                               after=value.replace('\n', ' / ')))
    reasons = list(dict.fromkeys(quality_check.message(issue) for issue in change.reasons))
    if reasons:
        lines.append(_('quality_check.change.because').format(reasons='; '.join(reasons)))
    return '\n'.join(lines)


# --------------------------------------------------------------------------- #
# Spelling                                                                     #
# --------------------------------------------------------------------------- #
def update_spelling(self):
    """Checking as the user types, and each dictionary's state."""
    self.left_panel_qualitycheck_spelling_typing_checkbox.setChecked(spelling.enabled())
    show_translations = session.CONFIG['translation'].get('engine_options', {}).get('show_translations', False)
    for index, (language, label, button) in enumerate(self.left_panel_qualitycheck_spelling_dictionaries):
        code = language()
        visible = index == 0 or show_translations
        name = spelling_highlighter.language_name(code)
        status = spelling.status(code)
        text = {spelling.READY: 'spelling.dictionary', spelling.AVAILABLE: 'spelling.dictionary',
                spelling.LOADING: 'spelling.loading', spelling.DOWNLOADING: 'spelling.downloading',
                spelling.FAILED: 'spelling.failed', spelling.UNSUPPORTED: 'spelling.unsupported',
                spelling.DOWNLOADABLE: 'spelling.missing'}[status]
        label.setText(_(text).format(language=name) + (
            '\n' + _('spelling.download_failed').format(language=name, error=spelling.download_error(code))
            if status == spelling.DOWNLOADABLE and spelling.download_error(code) else ''))
        label.setVisible(visible)
        size, licence = spelling.download_size(code)
        button.setText(_('spelling.download_button').format(size=spelling_highlighter.file_size(size)))
        button.setToolTip(licence)
        button.setVisible(visible and status == spelling.DOWNLOADABLE)


def translate(self):
    self.global_panel_tabwidget_show_statistics_checkbox.setText(_('qualitycontrol.show_statistics'))
    self.global_panel_tabwidget_quality_enable_groupbox.setTitle(_('qualitycontrol.quality_check'))
    _set_check_text(self.left_panel_qualitycheck_break_text_when_sending_text_to_adjacent_checkbox,
                    _('qualitycontrol.break_text_when_sending_text_to_adjacent'))
    self.left_panel_qualitycheck_spelling_label.setText(_('spelling.title'))
    _set_check_text(self.left_panel_qualitycheck_spelling_typing_checkbox, _('spelling.check_while_typing'))
    self.qc_track_label.setText(_('quality_check.track'))
    self.qc_preset_label.setText(_('quality_check.preset'))
    self.qc_save_as.setText(_('quality_check.save_as'))
    self.qc_import.setText(_('quality_check.import'))
    self.qc_export.setText(_('quality_check.export'))
    self.qc_delete.setText(_('quality_check.delete'))
    self.qc_store_section.set_title(_('preset_store.title'))
    self.qc_store.translate()
    self.qc_rules_label.setText(_('quality_check.rules'))
    self.qc_problems_label.setText(_('quality_check.problems'))
    self.qc_previous.setText(_('quality_check.previous'))
    self.qc_next.setText(_('quality_check.next'))
    self.qc_fix.setText(_('quality_check.fix'))
    self.qc_fix_all.setText(_('quality_check.fix_all'))
    self.qc_note.setText(_('quality_check.note_this'))
    if hasattr(self, 'qc_preset'):
        refresh_tracks(self)
        refresh_preset(self)
