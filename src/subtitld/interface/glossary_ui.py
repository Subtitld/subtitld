"""What the glossaries (modules.glossary) look like in the interface: a
term's tooltip, the dialog a term is written in, adding a term from the
subtitle's text, and the dialog a glossary is made in.
"""

import html

from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QLabel, QLineEdit, QWidget

from subtitld.interface import spelling_highlighter, utils
from subtitld.interface import translation
from subtitld.interface.translation import _
from subtitld.modules import glossary, session, spelling

SEPARATOR = ';'


def listed(words):
    return f'{SEPARATOR} '.join(words)


def unlisted(text):
    return [word.strip() for word in str(text or '').split(SEPARATOR) if word.strip()]


def language_name(code):
    """A language's name; for a main language only ('en'), its name without
    a country ('English' of 'English (USA)')."""
    code = glossary.normal_language(code)
    if code in ('', '*'):
        return _('glossary.any_language')
    names = {glossary.normal_language(value): translation.language_name(value) for value in session.LANGUAGE_DICT_LIST.values()}
    if code in names:
        return names[code]
    for value, name in sorted(names.items()):
        if value.split('-')[0] == code:
            return name.split(' (')[0]
    return code


def pair_name(item):
    """'English → Portuguese (Brazil)' for a glossary's languages."""
    return f'{language_name(item["source_language"])} → {language_name(item["target_language"])}'


def tooltip(found):
    """A tooltip for the terms `found` ([(term, glossary)]), as rich text."""
    parts = []
    for term, item in found:
        lines = [f'<b>{html.escape(term["source"])}</b> → {html.escape(listed(term["targets"])) or "—"}']
        if term['forbidden']:
            lines.append(html.escape(_('glossary.tooltip_not').format(words=listed(term['forbidden']))))
        if term['note']:
            lines.append(f'<i>{html.escape(term["note"])}</i>')
        lines.append(f'<span style="opacity:.7">{html.escape(item["name"])}</span>')
        parts.append('<br>'.join(lines))
    return '<hr>'.join(parts)


def project_entries():
    """The project's terms for its subtitles' language and the translation's."""
    return glossary.entries_for(spelling.subtitle_language(), spelling.translation_language())


def terms_at(text, offset):
    """The project's terms in `text` whose words take in `offset`."""
    return [(term, item) for start, end, term, item in glossary.find_terms(text, project_entries())
            if start <= offset <= end]


class TermDialog(utils.SimpleDialog):
    """A term written or changed: its words, translations, forbidden
    translations, note, case and whole words; with `choices`, the glossary
    it goes in too."""

    def __init__(self, parent, term=None, choices=None, title=''):
        super().__init__(parent, title=title or _('glossary.term_title'))
        term = dict(term or {})
        self.term_id = term.get('id') or ''
        form = QWidget()
        form.setLayout(QFormLayout())
        form.layout().setContentsMargins(14, 12, 14, 12)
        self.content.layout().addWidget(form)
        self.choice = None
        if choices:
            self.choice = QComboBox()
            for item in choices:
                self.choice.addItem(f'{item["name"]} · {pair_name(item)}', item['id'])
            form.layout().addRow(_('glossary.glossary'), self.choice)
        self.source = QLineEdit(term.get('source') or '')
        self.targets = QLineEdit(listed(term.get('targets') or []))
        self.forbidden = QLineEdit(listed(term.get('forbidden') or []))
        self.note = QLineEdit(term.get('note') or '')
        self.case = QCheckBox(_('glossary.match_case'))
        self.case.setChecked(bool(term.get('case', False)))
        self.whole_word = QCheckBox(_('glossary.whole_words'))
        self.whole_word.setChecked(bool(term.get('whole_word', True)))
        form.layout().addRow(_('glossary.term'), self.source)
        form.layout().addRow(_('glossary.translations'), self.targets)
        form.layout().addRow(_('glossary.forbidden'), self.forbidden)
        form.layout().addRow(_('glossary.note'), self.note)
        form.layout().addRow('', self.case)
        form.layout().addRow('', self.whole_word)
        hint = QLabel(_('glossary.term_hint'))
        hint.setProperty('class', 'units_label')
        hint.setWordWrap(True)
        form.layout().addRow(hint)
        self.setMinimumWidth(460)
        self.retranslate()
        (self.targets if self.source.text() else self.source).setFocus()

    def value(self):
        return {'id': self.term_id or glossary.new_id(), 'source': self.source.text(),
                'targets': unlisted(self.targets.text()), 'forbidden': unlisted(self.forbidden.text()),
                'note': self.note.text(), 'case': self.case.isChecked(), 'whole_word': self.whole_word.isChecked()}

    def chosen(self):
        return self.choice.currentData() if self.choice is not None else None


class GlossaryDialog(utils.SimpleDialog):
    """A glossary made or renamed: its name, client and languages."""

    def __init__(self, parent, item=None, title=''):
        super().__init__(parent, title=title or _('glossary.new_title'))
        item = dict(item or {})
        form = QWidget()
        form.setLayout(QFormLayout())
        form.layout().setContentsMargins(14, 12, 14, 12)
        self.content.layout().addWidget(form)
        self.name = QLineEdit(item.get('name') or '')
        self.client = QLineEdit(item.get('client') or '')
        self.source = self._languages(item.get('source_language') or spelling.subtitle_language())
        self.target = self._languages(item.get('target_language') or spelling.translation_language())
        form.layout().addRow(_('glossary.name'), self.name)
        form.layout().addRow(_('glossary.client'), self.client)
        form.layout().addRow(_('glossary.source_language'), self.source)
        form.layout().addRow(_('glossary.target_language'), self.target)
        self.setMinimumWidth(420)
        self.retranslate()
        self.name.setFocus()

    @staticmethod
    def _languages(selected):
        box = QComboBox()
        box.addItem(_('glossary.any_language'), '*')
        for name, code in translation.languages():
            box.addItem(name, glossary.normal_language(code))
        index = box.findData(glossary.normal_language(selected))
        if index < 0 and '-' in str(selected):
            index = box.findData(glossary.normal_language(selected).split('-')[0])
        box.setCurrentIndex(max(0, index))
        return box

    def value(self):
        return {'name': self.name.text().strip() or _('glossary.untitled'), 'client': self.client.text().strip(),
                'source_language': self.source.currentData(), 'target_language': self.target.currentData()}


def can_edit():
    """Whether this person may change the project's glossaries: always,
    unless the project is shared and their role there does not edit
    (a reviewer, a viewer)."""
    from subtitld.modules import collab_state, docops
    role = collab_state.role() if collab_state.shared() else None
    return role is None or docops.may(role, 'edit')


def _writable():
    """The project's glossaries the user has in their library, for the
    subtitles' and the translation's languages, as the project has them."""
    library = glossary.library()
    return [item for item in glossary.project_glossaries() if item['id'] in library
            and glossary.languages_match(item['source_language'], spelling.subtitle_language())
            and glossary.languages_match(item['target_language'], spelling.translation_language())]


def new_glossary(window, attach=True):
    """Ask for a new glossary and make it (the project then uses it). Its id, or None."""
    dialog = GlossaryDialog(window)
    if not dialog.exec():
        return None
    values = dialog.value()
    glossary_id = glossary.create(values['name'], values['source_language'], values['target_language'],
                                  client=values['client'])
    if attach and session.SUBTITLE.segments is not None:
        glossary.attach(glossary_id)
        session.set_unsaved(True)
    return glossary_id


def add_term(window, words=''):
    """Write a new term (its words `words`) into one of the project's
    glossaries; one is made first when the project has none to write in.
    Whether a term was added."""
    if not can_edit():
        return False
    choices = _writable()
    if not choices:
        if new_glossary(window) is None:
            return False
        choices = _writable()
        if not choices:
            return False
    dialog = TermDialog(window, {'source': ' '.join(str(words or '').split())}, choices=choices,
                        title=_('glossary.add_title'))
    if not dialog.exec():
        return False
    item = glossary.editable(dialog.chosen())
    if item is None or glossary.set_term(item, dialog.value()) is None:
        return False
    glossary.save(item)
    session.set_unsaved(True)
    changed(window)
    return True


_listeners = []


def listen(callback):
    """`callback(window)` when a glossary or the project's choice of them changed here."""
    _listeners.append(callback)


def changed(window):
    """Everything that shows the glossaries shown again."""
    spelling_highlighter.refresh()
    from subtitld.modules import quality_check
    quality_check.invalidate()
    for callback in list(_listeners):
        callback(window)
    # The quality check's marks on the timeline and in the list.
    for name in ('timeline_widget', 'subtitles_panel_qlistwidget'):
        widget = getattr(window, name, None)
        if widget is not None and hasattr(widget, 'update'):
            widget.update()
