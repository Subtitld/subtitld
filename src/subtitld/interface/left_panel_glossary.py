"""The Glossary and memory panel (TM_GLOSSARY_PLAN.md): the user's
glossaries, the ones the project uses ticked, and the terms of the one
picked, to write, change and remove (terms of the ticked glossaries are
underlined in the subtitles' text and checked in the translation by the
quality check's glossary rule); then the translation memory: what it holds,
its settings, filling the exact matches, and taking a project or everything
out of it.
"""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QFileDialog, QFrame, QMenu, QScrollArea, QSpinBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
                               QWidget)

from subtitld.interface import glossary_ui, left_panel, memory_ui, utils
from subtitld.interface.translation import _
from subtitld.modules import glossary, session
from subtitld.modules import translation_memory as tm


def _widget_label(text=''):
    label = QLabel(text)
    label.setProperty('class', 'widget_label')
    return label


def _units_label(text=''):
    label = QLabel(text)
    label.setProperty('class', 'units_label')
    label.setWordWrap(True)
    label.setTextFormat(Qt.PlainText)
    return label


def _button(action):
    button = QPushButton()
    button.clicked.connect(action)
    return button


def load(self):
    panel = left_panel.left_panel(parent=self, tab_name='glossary', update_callback=update, translate_callback=translate)
    self.left_panel_glossary_panel = panel
    page = QWidget()
    page.setProperty('class', 'transparent_panel')
    page.setLayout(QVBoxLayout())
    page.layout().setContentsMargins(0, 0, 0, 0)
    page.layout().setSpacing(8)
    # Glossaries, terms and the memory are taller than a short window.
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    scroll.setProperty('class', 'transparent_panel')
    scroll.setWidget(page)
    panel.layout().addWidget(scroll)

    self.glossary_list_label = _widget_label()
    page.layout().addWidget(self.glossary_list_label)
    self.glossary_list_hint = _units_label()
    page.layout().addWidget(self.glossary_list_hint)
    self.glossary_list = QListWidget()
    self.glossary_list.setObjectName('glossary_list')
    self.glossary_list.setSelectionMode(QAbstractItemView.SingleSelection)
    self.glossary_list.setMinimumHeight(60)
    self.glossary_list.setMaximumHeight(110)
    self.glossary_list.itemChanged.connect(lambda item: _ticked(self, item))
    self.glossary_list.currentItemChanged.connect(lambda *_args: refresh_terms(self))
    page.layout().addWidget(self.glossary_list)

    self.glossary_new = _button(lambda: _new(self))
    self.glossary_edit = _button(lambda: _edit(self))
    self.glossary_delete = _button(lambda: _delete(self))
    self.glossary_import = _button(lambda: _import(self))
    self.glossary_export = _button(lambda: _export(self))
    self.glossary_keep = _button(lambda: _keep(self))
    for buttons in ((self.glossary_new, self.glossary_edit, self.glossary_delete),
                    (self.glossary_import, self.glossary_export, self.glossary_keep)):
        row = QHBoxLayout()
        row.setSpacing(5)
        for button in buttons:
            row.addWidget(button)
        row.addStretch()
        page.layout().addLayout(row)

    self.glossary_terms_label = _widget_label()
    page.layout().addWidget(self.glossary_terms_label)
    self.glossary_search = QLineEdit()
    self.glossary_search.setClearButtonEnabled(True)
    self.glossary_search.textChanged.connect(lambda _text: refresh_terms(self))
    page.layout().addWidget(self.glossary_search)
    self.glossary_terms = QTableWidget(0, 3)
    self.glossary_terms.setObjectName('glossary_terms')
    self.glossary_terms.setSelectionBehavior(QAbstractItemView.SelectRows)
    self.glossary_terms.setSelectionMode(QAbstractItemView.SingleSelection)
    self.glossary_terms.setEditTriggers(QAbstractItemView.NoEditTriggers)
    self.glossary_terms.verticalHeader().setVisible(False)
    self.glossary_terms.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
    self.glossary_terms.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
    self.glossary_terms.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
    self.glossary_terms.cellDoubleClicked.connect(lambda _row, _column: _edit_term(self))
    self.glossary_terms.itemSelectionChanged.connect(lambda: _buttons(self))
    self.glossary_terms.setMinimumHeight(140)
    page.layout().addWidget(self.glossary_terms, 1)
    self.glossary_terms_empty = _units_label()
    page.layout().addWidget(self.glossary_terms_empty)

    row = QHBoxLayout()
    row.setSpacing(5)
    self.glossary_add_term = _button(lambda: _add_term(self))
    self.glossary_edit_term = _button(lambda: _edit_term(self))
    self.glossary_remove_term = _button(lambda: _remove_term(self))
    for button in (self.glossary_add_term, self.glossary_edit_term, self.glossary_remove_term):
        row.addWidget(button)
    row.addStretch()
    page.layout().addLayout(row)
    self.glossary_count = _units_label()
    page.layout().addWidget(self.glossary_count)

    # -- the translation memory ---------------------------------------------- #
    line = QFrame()
    line.setFrameShape(QFrame.HLine)
    line.setProperty('class', 'separator')
    page.layout().addWidget(line)
    self.memory_label = _widget_label()
    page.layout().addWidget(self.memory_label)
    self.memory_stats = _units_label()
    page.layout().addWidget(self.memory_stats)
    self.memory_enabled = QCheckBox()
    self.memory_enabled.toggled.connect(lambda on: _memory_setting(self, 'enabled', on))
    page.layout().addWidget(self.memory_enabled)
    self.memory_approved_only = QCheckBox()
    self.memory_approved_only.toggled.connect(lambda on: _memory_setting(self, 'approved_only', on))
    page.layout().addWidget(self.memory_approved_only)
    row = QHBoxLayout()
    row.setSpacing(5)
    self.memory_threshold_label = _units_label()
    row.addWidget(self.memory_threshold_label)
    self.memory_threshold = QSpinBox()
    self.memory_threshold.setRange(50, 100)
    self.memory_threshold.setSuffix('%')
    self.memory_threshold.valueChanged.connect(lambda value: _memory_setting(self, 'threshold', int(value)))
    row.addWidget(self.memory_threshold)
    row.addStretch()
    page.layout().addLayout(row)
    self.memory_fill = _button(lambda: _memory_fill(self))
    self.memory_add = _button(lambda: _memory_add(self))
    self.memory_remove_project = _button(lambda: _memory_remove_project(self))
    self.memory_clear = _button(lambda: _memory_clear(self))
    self.memory_import = _button(lambda: _memory_import(self))
    self.memory_export = _button(lambda: _memory_export(self))
    self.memory_remove_import = QPushButton()
    self.memory_remove_import.setMenu(QMenu(self.memory_remove_import))
    self.memory_remove_import.menu().aboutToShow.connect(lambda: _imports_menu(self))
    for buttons in ((self.memory_fill, self.memory_add), (self.memory_import, self.memory_export),
                    (self.memory_remove_project, self.memory_remove_import), (self.memory_clear,)):
        row = QHBoxLayout()
        row.setSpacing(5)
        for button in buttons:
            row.addWidget(button)
        row.addStretch()
        page.layout().addLayout(row)
    self.memory_said = _units_label()
    page.layout().addWidget(self.memory_said)
    memory_ui.listen(lambda: refresh_memory(self))

    glossary_ui.listen(lambda window: refresh(window) if window is self else None)


# --------------------------------------------------------------------------- #
# Showing                                                                      #
# --------------------------------------------------------------------------- #
def _entries():
    """(glossary, in the library, used by the project) for each one to list."""
    library = glossary.library()
    used = {item['id']: item for item in glossary.project_glossaries()}
    # One the project uses is shown as the project has it: a collaborator may have changed it.
    found = [(used.get(item['id'], item), True, item['id'] in used)
             for item in sorted(library.values(), key=lambda g: g['name'].lower())]
    found += [(item, False, True) for item_id, item in used.items() if item_id not in library]
    return found


def selected(self):
    """(glossary, in the library) picked in the list, or (None, False)."""
    item = self.glossary_list.currentItem()
    if item is None:
        return None, False
    glossary_id, mine = item.data(Qt.UserRole)
    if mine:
        return glossary.editable(glossary_id), True
    return next((g for g in glossary.project_glossaries() if g['id'] == glossary_id), None), False


def refresh(self):
    current = self.glossary_list.currentItem().data(Qt.UserRole) if self.glossary_list.currentItem() else None
    blocked = self.glossary_list.blockSignals(True)
    self.glossary_list.clear()
    for item, mine, used in _entries():
        details = [glossary_ui.pair_name(item)]
        if item['client']:
            details.append(item['client'])
        details.append(_('glossary.terms_count').format(count=len(item['terms'])))
        if not mine:
            details.append(_('glossary.not_in_library'))
        row = QListWidgetItem(f'{item["name"]}\n{" · ".join(details)}')
        row.setData(Qt.UserRole, (item['id'], mine))
        row.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
        row.setCheckState(Qt.Checked if used else Qt.Unchecked)
        self.glossary_list.addItem(row)
        if (item['id'], mine) == current:
            self.glossary_list.setCurrentItem(row)
    if self.glossary_list.currentItem() is None and self.glossary_list.count():
        self.glossary_list.setCurrentRow(0)
    self.glossary_list.blockSignals(blocked)
    self.glossary_list_hint.setText(_('glossary.hint'))
    refresh_terms(self)
    refresh_memory(self)


def refresh_terms(self):
    item, mine = selected(self)
    terms = list(item['terms']) if item else []
    wanted = self.glossary_search.text().strip().lower()
    if wanted:
        terms = [term for term in terms if wanted in ' '.join(
            [term['source'], *term['targets'], *term['forbidden'], term['note']]).lower()]
    terms.sort(key=lambda term: (term['source'] or '~').lower())
    self.glossary_terms.setRowCount(len(terms))
    for row, term in enumerate(terms):
        source = term['source'] or _('glossary.never_use')
        cells = (source, glossary_ui.listed(term['targets']) or
                 _('glossary.tooltip_not').format(words=glossary_ui.listed(term['forbidden'])), term['note'])
        for column, text in enumerate(cells):
            cell = QTableWidgetItem(text)
            cell.setData(Qt.UserRole, term['id'])
            cell.setToolTip(glossary_ui.tooltip([(term, item)]))
            self.glossary_terms.setItem(row, column, cell)
    self.glossary_terms_empty.setVisible(not item or not item['terms'])
    self.glossary_terms_empty.setText(_('glossary.no_terms') if item else _('glossary.no_glossaries'))
    self.glossary_count.setText(_('glossary.terms_shown').format(shown=len(terms), count=len(item['terms']))
                                if item and wanted else '')
    _buttons(self)


def _buttons(self):
    item, mine = selected(self)
    term = _current_term_id(self)
    # In a shared project, a reviewer's or viewer's glossaries are the project's as they are.
    mine = mine and (glossary_ui.can_edit() or not glossary.uses(item['id']))
    self.glossary_edit.setEnabled(bool(item) and mine)
    self.glossary_export.setEnabled(bool(item))
    self.glossary_delete.setEnabled(bool(item) and mine)
    self.glossary_keep.setVisible(bool(item) and not mine)
    self.glossary_add_term.setEnabled(bool(item) and mine)
    self.glossary_edit_term.setEnabled(bool(item) and mine and bool(term))
    self.glossary_remove_term.setEnabled(bool(item) and mine and bool(term))


def _current_term_id(self):
    rows = self.glossary_terms.selectionModel().selectedRows() if self.glossary_terms.selectionModel() else []
    if not rows:
        return None
    cell = self.glossary_terms.item(rows[0].row(), 0)
    return cell.data(Qt.UserRole) if cell else None


def update(self):
    refresh(self)


def show(self):
    refresh(self)


# --------------------------------------------------------------------------- #
# Doing                                                                        #
# --------------------------------------------------------------------------- #
def _changed(self, unsaved=False):
    if unsaved:
        session.set_unsaved(True)
    glossary_ui.changed(self)


def _ticked(self, row):
    glossary_id, mine = row.data(Qt.UserRole)
    if not glossary_ui.can_edit():
        QTimer.singleShot(0, lambda: refresh(self))
        return
    if row.checkState() == Qt.Checked:
        changed = glossary.attach(glossary_id) if mine else False
    else:
        changed = glossary.detach(glossary_id)
    if changed:
        _changed(self, unsaved=True)


def _select(self, glossary_id):
    for index in range(self.glossary_list.count()):
        if self.glossary_list.item(index).data(Qt.UserRole)[0] == glossary_id:
            self.glossary_list.setCurrentRow(index)
            return


def _new(self):
    glossary_id = glossary_ui.new_glossary(self)
    if glossary_id:
        _changed(self)
        _select(self, glossary_id)


def _edit(self):
    item, mine = selected(self)
    if not item or not mine:
        return
    dialog = glossary_ui.GlossaryDialog(self, item, title=_('glossary.edit_title'))
    if dialog.exec():
        item.update(dialog.value())
        glossary.save(item)
        _changed(self, unsaved=glossary.uses(item['id']))


def _keep(self):
    """The project's glossary that isn't in the library, added to it."""
    item, mine = selected(self)
    if item and not mine:
        glossary.install(item)
        _changed(self)
        _select(self, item['id'])


def _delete(self):
    item, mine = selected(self)
    if not item or not mine:
        return
    dialog = utils.SimpleDialog(self, title=_('glossary.delete_title'))
    dialog.content.layout().addWidget(QLabel(_('glossary.delete_question').format(name=item['name'])))
    if dialog.exec():
        glossary.delete(item['id'])
        _changed(self)


def _import(self):
    path = QFileDialog.getOpenFileName(parent=self, caption=_('glossary.import_title'), filter=';;'.join((
        _('glossary.any_glossary_filter') + ' (*.json *.csv *.tsv *.tbx)', _('glossary.file_filter') + ' (*.json)',
        _('glossary.csv_filter') + ' (*.csv *.tsv)', _('glossary.tbx_filter') + ' (*.tbx)')))[0]
    if not path:
        return
    project = session.SUBTITLE.language if session.SUBTITLE else None
    target = memory_ui.target_language() if memory_ui.translations_shown() else None
    try:
        glossary_id = glossary.import_file(path, project, target)
    except (OSError, ValueError) as error:
        dialog = utils.SimpleDialog(self, title=_('glossary.import_title'))
        dialog.content.layout().addWidget(QLabel(_('glossary.import_failed').format(error=str(error))))
        dialog.exec()
        return
    _changed(self)
    _select(self, glossary_id)
    imported = glossary.get(glossary_id)
    if imported and '*' in (imported['source_language'], imported['target_language']):
        # A CSV without a header naming them: its languages and name, said now.
        _edit(self)


def _export(self):
    item, _mine = selected(self)
    if not item:
        return
    filters = {_('glossary.file_filter') + ' (*.json)': '.json', _('glossary.csv_filter') + ' (*.csv)': '.csv',
               _('glossary.tsv_filter') + ' (*.tsv)': '.tsv', _('glossary.tbx_filter') + ' (*.tbx)': '.tbx'}
    path, picked = QFileDialog.getSaveFileName(parent=self, caption=_('glossary.export_title'),
                                               dir=f'{item["id"]}.json', filter=';;'.join(filters))
    if path:
        extension = filters.get(picked, '.json')
        if not path.lower().endswith(tuple(filters.values())):
            path += extension
        elif extension != '.json' and path.lower().endswith('.json'):
            path = path[:-5] + extension
        try:
            glossary.export(item, path)
        except OSError as error:
            dialog = utils.SimpleDialog(self, title=_('glossary.export_title'))
            dialog.content.layout().addWidget(QLabel(str(error.strerror or error)))
            dialog.exec()


def _add_term(self):
    item, mine = selected(self)
    if not item or not mine:
        return
    dialog = glossary_ui.TermDialog(self, {}, title=_('glossary.add_title'))
    if dialog.exec() and glossary.set_term(item, dialog.value()) is not None:
        glossary.save(item)
        _changed(self, unsaved=glossary.uses(item['id']))


def _edit_term(self):
    item, mine = selected(self)
    term_id = _current_term_id(self)
    term = next((term for term in (item or {}).get('terms', []) if term['id'] == term_id), None)
    if not term or not mine:
        return
    dialog = glossary_ui.TermDialog(self, term)
    if dialog.exec() and glossary.set_term(item, dialog.value()) is not None:
        glossary.save(item)
        _changed(self, unsaved=glossary.uses(item['id']))


def _remove_term(self):
    item, mine = selected(self)
    term_id = _current_term_id(self)
    if not item or not mine or not term_id:
        return
    glossary.remove_term(item, term_id)
    glossary.save(item)
    _changed(self, unsaved=glossary.uses(item['id']))


# --------------------------------------------------------------------------- #
# The translation memory                                                       #
# --------------------------------------------------------------------------- #
def refresh_memory(self):
    try:
        stats = tm.stats()
        here = tm.project_count(tm.project_name()) if tm.project_name() else 0
    except Exception as error:
        self.memory_stats.setText(_('memory.unavailable').format(error=str(error)))
        return
    if stats['units']:
        pairs = ', '.join(f'{glossary_ui.language_name(source)} → {glossary_ui.language_name(target)} ({count})'
                          for source, target, count in stats['pairs'][:4])
        text = _('memory.stats').format(units=stats['units'], projects=stats['projects'], pairs=pairs)
    else:
        text = _('memory.empty')
    self.memory_stats.setText(text)
    settings = tm.settings()
    for widget, value in ((self.memory_enabled, settings['enabled']),
                          (self.memory_approved_only, settings['approved_only'])):
        blocked = widget.blockSignals(True)
        widget.setChecked(value)
        widget.blockSignals(blocked)
    blocked = self.memory_threshold.blockSignals(True)
    self.memory_threshold.setValue(settings['threshold'])
    self.memory_threshold.blockSignals(blocked)
    self.memory_remove_project.setEnabled(bool(here))
    self.memory_remove_project.setToolTip(_('memory.remove_project_hint').format(count=here))
    self.memory_clear.setEnabled(bool(stats['units']))
    self.memory_export.setEnabled(bool(stats['units']))
    self.memory_remove_import.setEnabled(bool(stats['imports']))
    self.memory_fill.setEnabled(bool(stats['units']) and memory_ui.translations_shown())
    self.memory_fill.setToolTip(_('memory.fill_hint') if memory_ui.translations_shown()
                                else _('memory.show_translations_first'))


def _refresh_strip(self):
    strip = getattr(self, 'left_panel_subtitleslist_memory_strip', None)
    if strip is not None:
        strip._shown_for = None
        strip.refresh()


def _memory_setting(self, key, value):
    tm.set_setting(key, value)
    _refresh_strip(self)


def _memory_fill(self):
    count = memory_ui.fill_exact(self)
    self.memory_said.setText(_('memory.filled').format(count=count))


def _memory_add(self):
    count = tm.add_project()
    self.memory_said.setText(_('memory.added').format(count=count))
    refresh_memory(self)
    _refresh_strip(self)


def _ask(self, title, question):
    dialog = utils.SimpleDialog(self, title=title)
    dialog.content.layout().addWidget(QLabel(question))
    return bool(dialog.exec())


def _memory_remove_project(self):
    name = tm.project_name()
    if name and _ask(self, _('memory.remove_project'), _('memory.remove_project_question').format(
            count=tm.project_count(name), name=name)):
        count = tm.remove_project(name)
        self.memory_said.setText(_('memory.removed').format(count=count))
        refresh_memory(self)


def _memory_clear(self):
    if _ask(self, _('memory.clear'), _('memory.clear_question').format(count=tm.stats()['units'])):
        count = tm.clear()
        self.memory_said.setText(_('memory.removed').format(count=count))
        refresh_memory(self)


def _memory_import(self):
    new = memory_ui.import_tmx(self)
    if new is not None:
        self.memory_said.setText(_('memory.added').format(count=new))
        refresh_memory(self)
        _refresh_strip(self)


def _memory_export(self):
    count = memory_ui.export_tmx(self)
    if count is not None:
        self.memory_said.setText(_('memory.exported').format(count=count))


def _imports_menu(self):
    menu = self.memory_remove_import.menu()
    menu.clear()
    for name, count in tm.stats()['imports']:
        menu.addAction(f'{name} ({count})').triggered.connect(
            lambda _checked=False, name=name, count=count: _memory_remove_import(self, name, count))


def _memory_remove_import(self, name, count):
    if _ask(self, _('memory.remove_import'), _('memory.remove_import_question').format(count=count, name=name)):
        removed = tm.remove_batch(name)
        self.memory_said.setText(_('memory.removed').format(count=removed))
        refresh_memory(self)
        _refresh_strip(self)


def translate(self):
    self.glossary_list_label.setText(_('glossary.glossaries'))
    self.glossary_new.setText(_('glossary.new'))
    self.glossary_edit.setText(_('glossary.edit'))
    self.glossary_import.setText(_('glossary.import'))
    self.glossary_export.setText(_('glossary.export'))
    self.glossary_delete.setText(_('glossary.delete'))
    self.glossary_keep.setText(_('glossary.keep'))
    self.glossary_keep.setToolTip(_('glossary.keep_hint'))
    self.glossary_terms_label.setText(_('glossary.terms'))
    self.glossary_search.setPlaceholderText(_('glossary.search'))
    self.glossary_terms.setHorizontalHeaderLabels([_('glossary.term'), _('glossary.translations'), _('glossary.note')])
    self.glossary_add_term.setText(_('glossary.add_term'))
    self.glossary_edit_term.setText(_('glossary.edit_term'))
    self.glossary_remove_term.setText(_('glossary.remove_term'))
    self.memory_label.setText(_('memory.title'))
    self.memory_enabled.setText(_('memory.enabled'))
    self.memory_approved_only.setText(_('memory.approved_only'))
    self.memory_approved_only.setToolTip(_('memory.approved_only_hint'))
    self.memory_threshold_label.setText(_('memory.threshold'))
    self.memory_fill.setText(_('memory.fill'))
    self.memory_add.setText(_('memory.add_project'))
    self.memory_add.setToolTip(_('memory.add_project_hint'))
    self.memory_remove_project.setText(_('memory.remove_project'))
    self.memory_clear.setText(_('memory.clear'))
    self.memory_import.setText(_('memory.import'))
    self.memory_export.setText(_('memory.export'))
    self.memory_remove_import.setText(_('memory.remove_import'))
    refresh(self)
