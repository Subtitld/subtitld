"""Misspelled words underlined in a text editor, and the right-click menu
that offers what they may have been meant to be (modules.spelling).

The underline is a QSyntaxHighlighter's: drawn over the text, it is not in
the document's formats, so what the editor turns back into tags
(subtitle_text_editor) is the same with it or without it. The answers come
from the spelling worker; when it has new ones, the editors checking that
language are highlighted again.
"""

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QAction, QColor, QSyntaxHighlighter, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QMenu

from subtitld.interface.translation import _
from subtitld.modules import history, session, spelling


class _Answers(QObject):
    """Brings the worker's news to the GUI thread."""
    arrived = Signal(str)


_answers = None


def answers():
    """The signal the spelling worker's news arrives by, on the GUI thread."""
    global _answers
    if _answers is None:
        _answers = _Answers()
        spelling.listen(_answers.arrived.emit)
    return _answers


def language_name(language):
    names = {code: name for name, code in session.LANGUAGE_DICT_LIST.items()}
    return names.get(language, language)


def file_size(size):
    return f'{size / 1048576:.1f} MB' if size >= 1048576 else f'{max(1, round(size / 1024))} KB'


class SpellingHighlighter(QSyntaxHighlighter):
    """Underlines the words of `textedit` that `language()`'s dictionary
    does not know, and gives it the spelling menu on right-click."""

    def __init__(self, textedit, language):
        super().__init__(textedit.document())
        self.textedit = textedit
        self.language = language
        self._shown = None
        self._format = QTextCharFormat()
        self._format.setUnderlineStyle(QTextCharFormat.SpellCheckUnderline)
        self._format.setUnderlineColor(QColor('#e0524a'))
        answers().arrived.connect(self._arrived)
        textedit.setContextMenuPolicy(Qt.CustomContextMenu)
        textedit.customContextMenuRequested.connect(self._menu)

    def highlightBlock(self, text):
        if not spelling.enabled() or not text:
            return
        for start, end, _word in spelling.misspelled(self.language(), text):
            self.setFormat(start, end - start, self._format)

    def redo(self):
        """Highlights the text again. A highlighter's redrawing tells the
        editor its text changed, though it did not: the editor is not told."""
        self._shown = (spelling.enabled(), self.language())
        blocked = self.textedit.blockSignals(True)
        try:
            self.rehighlight()
        finally:
            self.textedit.blockSignals(blocked)

    def refresh(self):
        """Highlights again when the language or the setting changed."""
        if self._shown != (spelling.enabled(), self.language()):
            self.redo()

    def _arrived(self, language):
        if spelling.enabled() and language == spelling.normal_language(self.language()):
            self.redo()

    def _word_at(self, position):
        """(cursor over the word, word) at the point clicked, or (None, '')."""
        cursor = self.textedit.cursorForPosition(position)
        block, offset = cursor.block(), cursor.positionInBlock()
        for start, end, word in spelling.words(block.text()):
            if start <= offset <= end:
                found = QTextCursor(block)
                found.setPosition(block.position() + start)
                found.setPosition(block.position() + end, QTextCursor.KeepAnchor)
                return found, word
        return None, ''

    def _menu(self, position):
        menu = self.textedit.createStandardContextMenu(position)
        language = spelling.normal_language(self.language())
        first = menu.actions()[0] if menu.actions() else None
        cursor, word = self._word_at(position)
        editable = not self.textedit.isReadOnly()
        if spelling.enabled() and word and editable:
            if spelling.known(language, word) is False:
                self._suggestions(menu, first, language, cursor, word)
            elif word in spelling.personal_words(language):
                remove = QAction(_('spelling.remove_from_dictionary').format(word=word), menu)
                remove.triggered.connect(lambda: (spelling.remove_word(language, word), self.redo()))
                menu.insertAction(first, remove)
                menu.insertSeparator(first)
        menu.addSeparator()
        self._dictionary_actions(menu, language)
        menu.exec(self.textedit.viewport().mapToGlobal(position))
        menu.deleteLater()

    def _suggestions(self, menu, before, language, cursor, word):
        """The suggestions for `word` at the top of `menu`, filled in when
        they are found if they are not yet, then Add to dictionary and Ignore."""
        placeholder = QAction(_('spelling.looking_for_suggestions'), menu)
        placeholder.setEnabled(False)
        menu.insertAction(before, placeholder)
        added = []

        def fill(_language=None):
            found = spelling.suggestions(language, word)
            if found is None or placeholder in added:
                return
            added.append(placeholder)
            if not found:
                placeholder.setText(_('spelling.no_suggestions'))
                return
            menu.removeAction(placeholder)
            for suggestion in found:
                action = QAction(suggestion, menu)
                font = action.font()
                font.setBold(True)
                action.setFont(font)
                action.triggered.connect(lambda _checked=False, text=suggestion: self._replace(cursor, text))
                menu.insertAction(above, action)

        add = QAction(_('spelling.add_to_dictionary'), menu)
        add.triggered.connect(lambda: (spelling.add_word(language, word), self.redo()))
        ignore = QAction(_('spelling.ignore'), menu)
        ignore.triggered.connect(lambda: (spelling.ignore(language, word), self.redo()))
        separator = menu.insertSeparator(before)
        menu.insertActions(separator, [add, ignore])
        above = menu.insertSeparator(add)
        fill()
        if placeholder not in added:
            answers().arrived.connect(fill)
            menu.aboutToHide.connect(lambda: answers().arrived.disconnect(fill))

    def _replace(self, cursor, text):
        """Puts `text` where the misspelled word is, as one undo step."""
        history.history_append()
        session.set_unsaved(True)
        cursor.beginEditBlock()
        cursor.insertText(text)
        cursor.endEditBlock()

    def _dictionary_actions(self, menu, language):
        """Checking on or off, and the dictionary checked with."""
        toggle = QAction(_('spelling.check_spelling'), menu)
        toggle.setCheckable(True)
        toggle.setChecked(spelling.enabled())
        toggle.toggled.connect(set_enabled)
        menu.addAction(toggle)
        if not spelling.enabled():
            return
        status, name = spelling.status(language), language_name(language)
        if status == spelling.DOWNLOADABLE:
            size, licence = spelling.download_size(language)
            if spelling.download_error(language):
                failed = QAction(_('spelling.download_failed').format(language=name, error=spelling.download_error(language)), menu)
                failed.setEnabled(False)
                menu.addAction(failed)
            download = QAction(_('spelling.download').format(language=name, size=file_size(size), licence=licence), menu)
            download.triggered.connect(lambda: spelling.download_async(language))
            menu.addAction(download)
            return
        text = {spelling.READY: 'spelling.dictionary', spelling.AVAILABLE: 'spelling.dictionary',
                spelling.LOADING: 'spelling.loading', spelling.DOWNLOADING: 'spelling.downloading',
                spelling.FAILED: 'spelling.failed', spelling.UNSUPPORTED: 'spelling.unsupported'}[status]
        state = QAction(_(text).format(language=name), menu)
        state.setEnabled(False)
        menu.addAction(state)


_highlighters = []


def attach(textedit, language):
    """Spell checks `textedit` in `language()`."""
    highlighter = SpellingHighlighter(textedit, language)
    _highlighters.append(highlighter)
    return highlighter


def refresh():
    """Every editor highlighted again where its language or the setting changed."""
    for highlighter in _highlighters:
        highlighter.refresh()


def set_enabled(on):
    """Turns checking as the user types on or off."""
    if not isinstance(session.CONFIG.get('spelling'), dict):
        session.CONFIG['spelling'] = {}
    session.CONFIG['spelling']['enabled'] = bool(on)
    refresh()
