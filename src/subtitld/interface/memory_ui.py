"""The translation memory (modules.translation_memory) in the interface: the
strip of suggestions under the translation's editor, the keys that take
one (Ctrl+1, Ctrl+2, Ctrl+3), filling the exact matches, and the project
put into the memory each time it is saved.
"""

import html
import threading

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from subtitld.interface.translation import _
from subtitld.modules import cue_kinds, history, markup, session, spelling
from subtitld.modules import translation_memory as tm
from subtitld.modules.quality_check import presets, textfit
from subtitld.modules.segment import text_of
from subtitld.modules.shortcuts import shortcut

KEYS = ('Ctrl+1', 'Ctrl+2', 'Ctrl+3')


def target_language():
    return spelling.translation_language()


def translations_shown():
    options = ((session.CONFIG or {}).get('translation') or {}).get('engine_options') or {}
    return bool(options.get('show_translations'))


def fit(text, track=None):
    """A memory's translation as plain text, broken into lines for `track`
    (the translation shown) as its quality preset wants; as it is when its
    words can't fit."""
    plain = ' '.join(markup.plain(str(text or '')).split())
    track = track or target_language()
    try:
        limits = presets.limits(track)
        rules = presets.resolved(track)
        fitted = textfit.rebreak(plain, limits['characters'], limits['lines'], track,
                                 bool((rules.get('line_length') or {}).get('half_width')),
                                 prefer_one_line='join_lines' in rules)
    except Exception:
        fitted = None
    return fitted or plain


def _source_html(item):
    """The memory's original, the words that differ from this one marked."""
    if not item['differences']:
        return html.escape(tm.normal(item['source']))
    return ''.join(f'<span style="color:#e0a14a; text-decoration:underline">{html.escape(word)}</span>'
                   if differs else html.escape(word) for word, differs in item['differences'])


class _Row(QFrame):
    clicked = Signal(int)

    def __init__(self, index):
        super().__init__()
        self.index = index
        self.setObjectName('memory_strip_row')
        self.setCursor(Qt.PointingHandCursor)
        self.setLayout(QHBoxLayout())
        self.layout().setContentsMargins(6, 3, 6, 3)
        self.layout().setSpacing(8)
        self.score = QLabel()
        self.score.setObjectName('memory_strip_score')
        self.score.setFixedWidth(42)
        self.score.setAlignment(Qt.AlignRight | Qt.AlignTop)
        self.layout().addWidget(self.score)
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.text.setTextFormat(Qt.RichText)
        self.layout().addWidget(self.text, 1)
        self.key = QLabel()
        self.key.setProperty('class', 'units_label')
        self.key.setAlignment(Qt.AlignRight | Qt.AlignTop)
        self.layout().addWidget(self.key)

    def show_item(self, item):
        self.score.setText(f'{item["score"]}%')
        where = item['project'] or (_('memory.imported') if item['origin'] == tm.TMX else '')
        small = _source_html(item) + (f' · {html.escape(where)}' if where else '')
        self.text.setText(f'{html.escape(fit(item["target"]))}<br><span style="font-size:small; opacity:.75">'
                          f'{small}</span>')
        self.key.setText(KEYS[self.index])
        self.setToolTip(_('memory.use_hint').format(key=KEYS[self.index]))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.index)
            event.accept()
            return
        super().mousePressEvent(event)


class MemoryStrip(QWidget):
    """Up to three suggestions from the memory for the selected subtitle's
    translation; one clicked (or its key pressed) becomes the translation."""

    def __init__(self, translation_box):
        super().__init__()
        self.setObjectName('memory_strip')
        self.translation_box = translation_box
        self.matches = []
        self._shown_for = None
        self.setLayout(QVBoxLayout())
        self.layout().setContentsMargins(0, 2, 0, 2)
        self.layout().setSpacing(2)
        self.rows = []
        for index in range(len(KEYS)):
            row = _Row(index)
            row.clicked.connect(self.apply)
            row.hide()
            self.layout().addWidget(row)
            self.rows.append(row)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self._look_up)
        self.hide()

    def refresh(self):
        """Look again, a moment from now (typing calls this at each key)."""
        self._timer.start()

    def _wanted(self):
        cue = session.SUBTITLE.selected
        if not isinstance(cue, dict) or cue_kinds.kind_of(cue) != cue_kinds.SUBTITLE:
            return None
        if not translations_shown() or not tm.settings()['enabled']:
            return None
        return cue

    def _look_up(self):
        cue = self._wanted()
        found = []
        if cue is not None:
            key = (id(cue), text_of(cue), target_language(), tm.revision(), tm.settings()['threshold'])
            if key == self._shown_for:
                return
            self._shown_for = key
            try:
                found = tm.matches(text_of(cue), session.SUBTITLE.language or 'en', target_language(),
                                   tm.previous_original(session.SUBTITLE.segments, cue), tm.project_name())
            except Exception:
                found = []
        else:
            self._shown_for = None
        self.matches = found
        for index, row in enumerate(self.rows):
            if index < len(found):
                row.show_item(found[index])
                row.show()
            else:
                row.hide()
        self.setVisible(bool(found))

    def apply(self, index):
        """Suggestion `index` becomes the selected subtitle's translation."""
        if index >= len(self.matches) or self._wanted() is None or self.translation_box.isReadOnly():
            return False
        history.history_append()
        self.translation_box.setPlainText(fit(self.matches[index]['target']))
        self.translation_box.setFocus()
        cursor = self.translation_box.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.translation_box.setTextCursor(cursor)
        return True


def fill_exact(window):
    """Every subtitle without a translation in the shown language given its
    exact match from the memory, as one undo step. How many."""
    history.history_append()
    filled = tm.fill_exact(session.SUBTITLE.segments, session.SUBTITLE.language or 'en', target_language(),
                           tm.project_name(), fit=fit)
    if filled:
        session.set_unsaved(True)
        for name in ('timeline_widget', 'subtitles_panel_qlistwidget'):
            widget = getattr(window, name, None)
            if widget is not None:
                widget.update()
        if hasattr(window, 'subtitles_panel_qlistwidget'):
            from subtitld.interface import left_panel_subtitleslist
            left_panel_subtitleslist.update(window)
    return len(filled)


# --------------------------------------------------------------------------- #
# Saving into the memory                                                       #
# --------------------------------------------------------------------------- #
_listeners = []


def listen(callback):
    """`callback()` on the GUI thread's next turn after units were added."""
    _listeners.append(callback)


def _notify():
    for callback in list(_listeners):
        QTimer.singleShot(0, callback)


def _saved():
    """The project was saved: its translations go into the memory, off the
    GUI thread."""
    if not tm.settings()['enabled'] or not session.SUBTITLE.segments:
        return
    try:
        source_lang = session.SUBTITLE.language or 'en'
        client = next((item.get('client') for item in (session.SUBTITLE.glossaries or []) if item.get('client')), '')
        units = tm.project_units(session.SUBTITLE.segments, source_lang, tm.project_name(), client)
    except Exception:
        return
    if not units:
        return

    def work():
        try:
            tm.add(units)
        except Exception:
            return
        _notify()

    threading.Thread(target=work, name='translation-memory-save', daemon=True).start()


session._save_success_callbacks.append(_saved)


# --------------------------------------------------------------------------- #
# Keys (the keyboard panel lists them; each can be changed there)              #
# --------------------------------------------------------------------------- #
def _use(window, index):
    strip = getattr(window, 'left_panel_subtitleslist_memory_strip', None)
    if strip is not None:
        strip._look_up()
        strip.apply(index)


@shortcut('memory_use_1', 'shortcuts.memory_use_1', [KEYS[0]])
def memory_use_1(self):
    _use(self, 0)


@shortcut('memory_use_2', 'shortcuts.memory_use_2', [KEYS[1]])
def memory_use_2(self):
    _use(self, 1)


@shortcut('memory_use_3', 'shortcuts.memory_use_3', [KEYS[2]])
def memory_use_3(self):
    _use(self, 2)


# --------------------------------------------------------------------------- #
# TMX in and out (modules/tmx_memory.py)                                      #
# --------------------------------------------------------------------------- #
def _say(parent, title, text):
    from subtitld.interface import utils
    dialog = utils.SimpleDialog(parent, title=title)
    label = QLabel(text)
    label.setWordWrap(True)
    dialog.content.layout().addWidget(label)
    dialog.exec()


class ImportDialog(QWidget):
    """The languages to import a TMX's pairs in: from one of the file's
    languages to another, or to every other one."""

    def __init__(self, parent, found):
        from PySide6.QtWidgets import QComboBox, QGridLayout
        from subtitld.interface import glossary_ui, utils
        self.dialog = utils.SimpleDialog(parent, title=_('memory.import_title'))
        super().__init__()
        self.setLayout(QGridLayout())
        self.layout().setContentsMargins(0, 0, 0, 0)
        intro = QLabel(_('memory.import_found').format(units=found['units'], languages=', '.join(
            glossary_ui.language_name(code) for code in found['languages'])))
        intro.setWordWrap(True)
        self.layout().addWidget(intro, 0, 0, 1, 2)
        self.source, self.target = QComboBox(), QComboBox()
        for code in found['languages']:
            self.source.addItem(f'{glossary_ui.language_name(code)} ({code})', code)
        self.target.addItem(_('memory.every_language'), '')
        for code in found['languages']:
            self.target.addItem(f'{glossary_ui.language_name(code)} ({code})', code)
        source = found['source'] or (session.SUBTITLE.language if session.SUBTITLE else '') or ''
        index = next((i for i, code in enumerate(found['languages'])
                      if code == tm.language(source)), None)
        if index is None:
            index = next((i for i, code in enumerate(found['languages'])
                          if tm.main_language(code) == tm.main_language(source)), 0)
        self.source.setCurrentIndex(index)
        wanted = target_language() if translations_shown() else ''
        for i, code in enumerate(found['languages']):
            if wanted and tm.main_language(code) == tm.main_language(wanted):
                self.target.setCurrentIndex(i + 1)
                break
        self.layout().addWidget(QLabel(_('memory.import_from')), 1, 0)
        self.layout().addWidget(self.source, 1, 1)
        self.layout().addWidget(QLabel(_('memory.import_to')), 2, 0)
        self.layout().addWidget(self.target, 2, 1)
        self.dialog.content.layout().addWidget(self)

    def exec(self):
        return self.dialog.exec()

    def value(self):
        return self.source.currentData(), self.target.currentData()


def import_tmx(parent, path=None):
    """Import a TMX file (asked for when `path` is None) into the memory,
    its languages asked. How many pairs were new, or None when nothing was
    imported."""
    from PySide6.QtWidgets import QApplication, QFileDialog
    from subtitld.modules import tmx_memory
    if not path:
        path = QFileDialog.getOpenFileName(parent=parent, caption=_('memory.import_title'),
                                           filter=_('memory.tmx_filter') + ' (*.tmx)')[0]
        if not path:
            return None
    try:
        found = tmx_memory.file_info(path)
    except (OSError, ValueError) as error:
        _say(parent, _('memory.import_title'), _('memory.import_failed').format(error=str(error)))
        return None
    if found['timed'] or len(found['languages']) < 2:
        _say(parent, _('memory.import_title'), _('memory.import_timed') if found['timed']
             else _('memory.import_nothing'))
        return None
    dialog = ImportDialog(parent, found)
    if not dialog.exec():
        return None
    source, target = dialog.value()
    QApplication.setOverrideCursor(Qt.WaitCursor)
    try:
        new, read = tmx_memory.import_file(path, source, target)
    except Exception as error:
        QApplication.restoreOverrideCursor()
        _say(parent, _('memory.import_title'), _('memory.import_failed').format(error=str(error)))
        return None
    QApplication.restoreOverrideCursor()
    _notify()
    _say(parent, _('memory.import_title'), _('memory.imported_count').format(read=read, new=new))
    return new


def export_tmx(parent):
    """Write the whole memory to a TMX file the user picks. How many pairs,
    or None."""
    from PySide6.QtWidgets import QFileDialog
    from subtitld import __version__
    from subtitld.modules import tmx_memory
    path = QFileDialog.getSaveFileName(parent=parent, caption=_('memory.export_title'),
                                       dir='translation-memory.tmx',
                                       filter=_('memory.tmx_filter') + ' (*.tmx)')[0]
    if not path:
        return None
    if not path.lower().endswith('.tmx'):
        path += '.tmx'
    try:
        return tmx_memory.export_file(path, version=__version__)
    except OSError as error:
        _say(parent, _('memory.export_title'), _('memory.export_failed').format(error=error.strerror or error))
        return None
