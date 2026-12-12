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
        for callback in list(_listeners):
            QTimer.singleShot(0, callback)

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
