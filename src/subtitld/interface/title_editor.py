"""The title editor: a title or subtitle theme (modules.themes) made or
changed in its HTML and CSS, with what it draws beside it as it is typed.

Two views of the one file (TITLE_EDITOR_PLAN.md), beside the preview, its
time and sample content to try: Design, its layers and what the one selected
looks like (title_design), with handles on the preview to move, size and
turn it (title_canvas), and under both the timeline of what moves (title_timeline);
and Code, with the problems of the file and their
lines. While the code is broken the preview keeps the last version that
worked, and it cannot be saved.

A change in Design is an edit of the code (modules.theme_design), so there
is one text and one undo. While a value is still changing the preview tries
it (`attempt`), without the theme being loaded again; it is written when
the mouse is let go, or a moment after the last key. While the time shown is
in an animation of a property, a change of it is a key there; anywhere else
it is the layer's own look, which the title has in its middle.

The file is changed only where the person changes it: what they do not touch
keeps its bytes. Its long data: URLs (pictures, fonts) are shown as
`data:image/png;[1: 84 KB]` and put back on the way out (modules.theme_doc).

Opened from:

- a title (edit_title): what is saved is a new version for that title alone,
  carried by the project (themes.add_local). The theme it came from, and the
  other titles drawn with it, stay as they are.
- a card of the Interface panel (edit_theme), or New title there: what is
  saved is one of the user's own themes (themes.save_own); one of theirs is
  changed in its place, any other is left as it is and a new one made.
"""

import logging
import re
import time
from dataclasses import replace

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QKeySequence, QShortcut, QTextCursor, QTextDocument
from PySide6.QtWidgets import (QCheckBox, QComboBox, QCompleter, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QPlainTextEdit, QPushButton, QSlider, QSplitter, QTabWidget, QVBoxLayout, QWidget)

from subtitld.interface import animation_dialog, theme, title_pen, title_share, utils
from subtitld.interface.left_panel_plaintext import DEFAULT_FONT, DEFAULT_SIZE, DEFAULT_THEME, Editor, Highlighter
from subtitld.interface.subtitle_style_panel import _text
from subtitld.interface.title_canvas import SHAPES, Canvas
from subtitld.interface.title_design import DesignPanel
from subtitld.interface.title_timeline import Timeline
from subtitld.interface.translation import _
from subtitld.modules import (history, plaintext, session, subtitle_styles, theme_design, theme_doc, theme_drawing, theme_effects, theme_motion,
                              theme_moves, theme_path, theme_share, theme_store, themes, title_themes)
from subtitld.modules.segment import Segment, text_of

log = logging.getLogger(__name__)

CHECK_DELAY_MS = 300
FRAME_MS = 40
STARTER = session.PATH_SUBTITLD / 'themes' / 'starter.title'
# Texts to try a design with: none is written in the file.
SAMPLES = (('short', 'Ana'),
           ('long', 'Maximiliana Alexandrovna Featherstonehaugh-Cholmondeley'),
           ('lines', 'Maria Souza\nand the whole team'),
           ('arabic', 'مرحبا بكم في البرنامج'),
           ('japanese', '東京からの最新ニュース'))
# What the panel changes for a property that goes by another name in an animation.
ALIAS = {'background': 'background-color'}
TRIED_MS = 500                  # a value tried is written this long after the last change of it
ASK_MS = 30                     # where the elements are is asked for this long after what moves them
ANSWER_S = 1.5                  # an answer later than this is not waited for


# --- the code ------------------------------------------------------------------------------------------

class CodeHighlighter(Highlighter):
    """HTML with the CSS and the JSON in it, a line at a time: the state says
    which of them a line starts in."""

    HTML, TAG, HTML_COMMENT, CSS, CSS_COMMENT, JSON = range(6)
    LONGEST = 5000              # characters: a longer line is left plain
    _TAG_PART = re.compile(r'(?P<end>/?>)|(?P<name>(?<=<)/?[\w-]+|(?<=</)[\w-]+)|(?P<string>"[^"]*"?|\'[^\']*\'?)|(?P<key>[\w:-]+)')
    _CSS_PART = re.compile(
        r'(?P<comment>/\*.*?(?:\*/|$))|(?P<string>"(?:[^"\\]|\\.)*"?|\'(?:[^\'\\]|\\.)*\'?)|(?P<at>@[\w-]+)'
        r'|(?P<var>--[\w-]+)|(?P<key>[\w-]+(?=\s*:\s))|(?P<number>#[0-9a-fA-F]{3,8}\b|(?<![\w-])-?\.?\d[\w.]*%?)'
        r'|(?P<mark>[{}();:,])')

    def highlightBlock(self, text):
        state = max(self.previousBlockState(), self.HTML)
        if len(text) > self.LONGEST:
            self.setCurrentBlockState(state)
            return
        i = 0
        while i < len(text):
            state, i = getattr(self, ('_html', '_tag', '_html_comment', '_css', '_css_comment', '_json_part')[state])(text, i)
        self.setCurrentBlockState(state)

    def _until(self, text, i, word, inside, after, colour):
        end = text.find(word, i)
        stop = len(text) if end < 0 else end + len(word)
        self.setFormat(i, stop - i, self.formats[colour])
        return (inside if end < 0 else after), stop

    def _html_comment(self, text, i):
        return self._until(text, i, '-->', self.HTML_COMMENT, self.HTML, 'comment_value')

    def _css_comment(self, text, i):
        return self._until(text, i, '*/', self.CSS_COMMENT, self.CSS, 'comment_value')

    def _html(self, text, i):
        at = text.find('<', i)
        if at < 0:
            return self.HTML, len(text)
        if text.startswith('<!--', at):
            self.setFormat(at, 4, self.formats['comment_value'])
            return self.HTML_COMMENT, at + 4
        self.setFormat(at, 1, self.formats['punctuation'])
        self.inside = None
        return self.TAG, at + 1

    inside = None               # the tag being read, when what follows it is not HTML

    def _tag(self, text, i):
        for match in self._TAG_PART.finditer(text, i):
            kind = match.lastgroup
            colour = {'end': 'punctuation', 'name': 'speaker', 'string': 'text', 'key': 'comment_key'}[kind]
            self.setFormat(match.start(), len(match.group()), self.formats[colour])
            if kind == 'name' and match.group() in ('style', 'script'):
                self.inside = match.group()
            elif kind == 'end':
                after = {'style': self.CSS, 'script': self.JSON}.get(self.inside, self.HTML)
                self.inside = None
                return after, match.end()
        return self.TAG, len(text)

    def _css(self, text, i):
        end = text.find('</style', i)
        stop = len(text) if end < 0 else end
        for match in self._CSS_PART.finditer(text, i, stop):
            kind = match.lastgroup
            if kind == 'comment' and (len(match.group()) < 4 or not match.group().endswith('*/')):
                self.setFormat(match.start(), stop - match.start(), self.formats['comment_value'])
                return self.CSS_COMMENT, stop
            colour = {'comment': 'comment_value', 'string': 'translation', 'at': 'speaker', 'var': 'timing',
                      'key': 'comment_key', 'number': 'index', 'mark': 'punctuation'}[kind]
            self.setFormat(match.start(), len(match.group()), self.formats[colour])
        return (self.CSS if end < 0 else self.HTML), stop

    def _json_part(self, text, i):
        end = text.find('</script', i)
        stop = len(text) if end < 0 else end
        self._json(text[:stop])
        return (self.JSON if end < 0 else self.HTML), stop


class CodeEditor(Editor):
    """The app's text editor (line numbers, problems beside them) for a theme
    file: its own colours, words offered as they are typed, and the
    indentation kept from line to line."""

    _WORD = re.compile(r'(?:--|\.|@)?[\w-]*$')

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.highlighter.setDocument(None)
        self.highlighter = CodeHighlighter(self.document())
        config = session.CONFIG.get('plaintext_panel') if isinstance(session.CONFIG, dict) else None
        config = config if isinstance(config, dict) else {}
        self.set_appearance(config.get('font_family') or DEFAULT_FONT, config.get('font_size') or DEFAULT_SIZE,
                            config.get('theme') or DEFAULT_THEME)
        self.completer = QCompleter([], self)
        self.completer.setWidget(self)
        self.completer.setCaseSensitivity(Qt.CaseInsensitive)
        self.completer.activated.connect(self.complete)

    def set_appearance(self, family, size, theme_name):
        super().set_appearance(family, size, theme_name)
        if theme_name == DEFAULT_THEME and theme.is_light():
            # Code is full of marks and read by its lines: the light look's are too faint for that.
            self.theme = {**self.theme, 'punctuation': '#5d7285', 'index': '#4b56b0', 'gutter_text': '#74899b', 'gutter_current': '#24384a'}
            self.highlighter.set_theme(self.theme)

    def set_words(self, words):
        self.completer.model().setStringList(sorted(set(words)))

    def text(self):
        """What is in it. Not toPlainText(): that makes plain spaces of the
        no-break ones."""
        return self.document().toRawText().replace('\u2029', '\n').replace('\u2028', '\n')

    def _typed(self):
        cursor = self.textCursor()
        return self._WORD.search(cursor.block().text()[:cursor.positionInBlock()]).group()

    def complete(self, word):
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.Left, QTextCursor.KeepAnchor, len(self._typed()))
        cursor.insertText(word)
        self.setTextCursor(cursor)

    def offer(self, asked=False):
        typed = self._typed()
        popup = self.completer.popup()
        if not asked and not re.match(r'(--|\.|@|data-|theme-)\w', typed):
            popup.hide()
            return
        self.completer.setCompletionPrefix(typed)
        if not self.completer.completionCount() or self.completer.currentCompletion() == typed:
            popup.hide()
            return
        popup.setCurrentIndex(self.completer.completionModel().index(0, 0))
        area = self.cursorRect()
        area.translate(self.viewportMargins().left(), 0)
        area.setWidth(popup.sizeHintForColumn(0) + popup.verticalScrollBar().sizeHint().width() + 12)
        self.completer.complete(area)

    def keyPressEvent(self, event):
        key, plain = event.key(), event.modifiers() in (Qt.NoModifier, Qt.ShiftModifier)
        if self.completer.popup().isVisible() and key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Tab, Qt.Key_Escape):
            event.ignore()              # the list's
            return
        if key == Qt.Key_Space and event.modifiers() == Qt.ControlModifier:
            self.offer(asked=True)
            return
        if key in (Qt.Key_Return, Qt.Key_Enter) and plain:
            cursor = self.textCursor()
            before = cursor.block().text()[:cursor.positionInBlock()]
            deeper = '  ' if before.rstrip().endswith('{') else ''
            cursor.insertText('\n' + re.match(r'\s*', before).group() + deeper)
            self.setTextCursor(cursor)
            self.ensureCursorVisible()
            return
        if key == Qt.Key_Tab and plain and not self.textCursor().hasSelection():
            self.insertPlainText('  ')
            return
        super().keyPressEvent(event)
        if event.text() and event.text().isprintable():
            self.offer()
        else:
            self.completer.popup().hide()


def words(theme):
    """What the code editor offers: Subtitld's own names, and the theme's."""
    found = ['--i', '--lines', '--words', '--chars', '--items', '--slot-image', '--stage-width', '--stage-height',
             '--safe-left', '--safe-right', '--safe-top', '--safe-bottom', '--cue-duration', '--cue-time',
             '.line', '.word', '.char', '.theme-out', 'data-slot', 'data-item', 'data-empty', '@keyframes']
    if theme is not None:
        found += ['--' + field['key'].replace('_', '-') for field in theme.fields]
        found += [f'data-slot="{slot["key"]}"' for slot in theme.slots]
        if theme.kind == 'subtitle':
            found += ['.cue', '--k-at', '--k-start', '--k-length', '--k-for', 'data-timed']
    return found


# --- the window ----------------------------------------------------------------------------------------

class _Problem:
    """A problem as the editor marks it (left_panel_plaintext.Editor.set_issues)."""

    def __init__(self, line, message, severity, text):
        self.line, self.message, self.severity = line, message, severity
        self.column = len(text) - len(text.lstrip()) + 1
        self.length = min(200, max(1, len(text.strip())))


class TitleEditor(utils.SimpleDialog):
    """The window. `html` is the theme's file as it is; `result_html`, after
    Save, as it was left. `cue`: the title it is opened from, whose texts,
    pictures and settings it is shown with."""

    checked = Signal()

    def __init__(self, html, kind='title', cue=None, settings=None, background=None, window=None, new=False, parent=None):
        super().__init__(parent, title=_('title_editor.title' if kind == 'title' else 'title_editor.title_subtitle'))
        self.setObjectName('title_editor')
        self.host = window
        self.kind = kind
        self.source = cue
        self.settings = dict(settings or {})
        self.new = new
        self.html = html                # the file, while the code has it as it came
        self.result_html = None
        self.theme = None               # the last version that worked
        self.ok = False                 # whether what is in the editor works
        self.newline = '\r\n' if '\r\n' in html and '\n' not in html.replace('\r\n', '') else '\n'
        folded, self.kept = theme_doc.fold(html)
        self.make_resizable()

        self.name_edit = QLineEdit()
        self.name_edit.setObjectName('title_editor_name')
        self.name_edit.editingFinished.connect(self._rename)
        self.find_edit = QLineEdit()
        self.find_edit.setObjectName('title_editor_find')
        self.find_edit.setPlaceholderText(_('title_editor.find'))
        self.find_edit.setAccessibleName(_('title_editor.find'))
        self.find_edit.setClearButtonEnabled(True)
        self.find_edit.returnPressed.connect(self.find_next)
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(self._label('title_editor.name'))
        head.addWidget(self.name_edit, 1)
        self.share_button = QPushButton(_('title_share.share'))
        self.share_button.setObjectName('title_editor_share')
        self.share_button.setToolTip(_('title_share.share_tip'))
        self.share_button.clicked.connect(self.share)
        head.addWidget(self.share_button)
        self.code = CodeEditor()
        self.code.setPlainText(folded)
        self.start = self.code.text()
        self.code.textChanged.connect(self._typed)
        self.code.marker_clicked.connect(self._to_line)
        self.problems = QListWidget()
        self.problems.setObjectName('title_editor_problems')
        self.problems.setFrameShape(QFrame.NoFrame)
        self.problems.setWordWrap(True)
        self.problems.setMaximumHeight(110)
        self.problems.itemClicked.connect(lambda item: self._to_line(item.data(Qt.UserRole)))
        self.status = QLabel()
        self.status.setObjectName('title_editor_status')
        self.status.setWordWrap(True)
        left = QWidget()
        column = QVBoxLayout(left)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        column.addLayout(head)
        code = QWidget()
        inner = QVBoxLayout(code)
        inner.setContentsMargins(0, 6, 0, 0)
        inner.setSpacing(6)
        inner.addWidget(self.find_edit)
        inner.addWidget(self.code, 1)
        self.views = QTabWidget()
        self.views.setObjectName('title_editor_views')
        column.addWidget(self.views, 1)
        column.addWidget(self.status)
        column.addWidget(self.problems)

        self.preview = Canvas(background)
        self.pen_of = None              # (what the pen draws, the layer it is of or -1)
        self.chosen = []                # the elements selected, by number (modules.theme_design)
        self.pending = None             # a value being tried: {'source', 'changes', 'apply'}
        self.start_boxes = None         # what the page said of the elements when a drag began
        self.nudged = (0, 0)
        self.version = 0                # of the draft: an answer about one before is no use
        self.asked_at = None            # when the page was asked where its elements are
        self._design = None
        self._motion = None
        self.panel = DesignPanel(self)
        self.timeline = Timeline(self)
        self.play_until = None          # the moment to stop at, when only a part is played
        self.no_layers = QLabel(_('title_design.no_layers'))
        self.no_layers.setWordWrap(True)
        self.no_layers.setAlignment(Qt.AlignTop)
        design = QWidget()
        inner = QVBoxLayout(design)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.addWidget(self.panel, 1)
        inner.addWidget(self.no_layers, 1)
        self.no_layers.hide()
        self.views.addTab(design, _('title_editor.view_design'))
        self.views.addTab(code, _('title_editor.view_code'))
        self.views.currentChanged.connect(self._view_changed)
        self.preview.selected.connect(self.choose)
        self.preview.dragged.connect(self._dragged)
        self.preview.nudged.connect(self._nudge)
        self.preview.opened.connect(self._opened)
        self.preview.asked.connect(self._asked)
        self.preview.resized.connect(lambda: self.ask_boxes(300))
        if self.preview.renderer is not None:
            self.preview.renderer.inspected.connect(self._inspected)
            self.preview.renderer.layer_ready.connect(self.timeline.show_cost)
        self.try_timer = QTimer(self, singleShot=True, interval=TRIED_MS)
        self.try_timer.timeout.connect(self.flush)
        self.ask_timer = QTimer(self, singleShot=True)
        self.ask_timer.timeout.connect(self._ask_boxes)
        self.cursor_timer = QTimer(self, singleShot=True, interval=150)
        self.cursor_timer.timeout.connect(self._cursor_to_layer)
        self.code.cursorPositionChanged.connect(lambda: self.views.currentIndex() == 1 and self.cursor_timer.start())
        self.play_button = QPushButton()
        self.play_button.setObjectName('title_editor_play')
        self.play_button.setCheckable(True)
        self.play_button.toggled.connect(self._set_playing)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setObjectName('title_editor_time')
        self.slider.setAccessibleName(_('title_editor.time'))
        self.slider.valueChanged.connect(self._scrubbed)
        self.time_label = QLabel()
        self.time_label.setProperty('class', 'units_label')
        self.time_label.setMinimumWidth(90)
        self.shape_box = QComboBox()
        self.shape_box.setObjectName('title_editor_shape')
        self.shape_box.setAccessibleName(_('title_editor.shape'))
        self.shape_box.setToolTip(_('title_editor.shape'))
        for shape in SHAPES:
            self.shape_box.addItem(f'{shape[0]}:{shape[1]}', shape)
        self.shape_box.currentIndexChanged.connect(self._shape_chosen)
        transport = QHBoxLayout()
        transport.setSpacing(8)
        transport.addWidget(self.play_button)
        transport.addWidget(self.slider, 1)
        transport.addWidget(self.time_label)
        transport.addWidget(self.shape_box)
        self.sample_box = QComboBox()
        self.sample_box.setObjectName('title_editor_sample')
        own = text_of(cue) if cue is not None else ''
        self.own_text = own or (_('title_editor.sample_text') if kind == 'title' else _('title_editor.sample_subtitle'))
        self.sample_box.addItem(_('title_editor.sample_own' if own else 'title_editor.sample_usual'), self.own_text)
        for key, text in SAMPLES:
            self.sample_box.addItem(_(f'title_editor.sample_{key}'), text)
        self.sample_box.currentIndexChanged.connect(lambda _index: self._show())
        self.empty_check = QCheckBox(_('title_editor.empty_slots'))
        self.empty_check.setObjectName('title_editor_empty')
        if kind != 'title':
            self.empty_check.hide()     # (shown before it has a parent, it would be a window)
        self.empty_check.toggled.connect(lambda _on: self._show())
        sample = QHBoxLayout()
        sample.setSpacing(8)
        sample.addWidget(self._label('title_editor.sample'))
        sample.addWidget(self.sample_box, 1)
        sample.addWidget(self.empty_check)
        self.safe_check = QCheckBox(_('title_editor.safe_area'))
        self.safe_check.setObjectName('title_editor_safe')
        self.safe_check.toggled.connect(self._show_safe)
        sample.addWidget(self.safe_check)
        self.scope = QLabel()
        self.scope.setObjectName('title_editor_scope')
        self.scope.setProperty('class', 'units_label')
        self.scope.setWordWrap(True)
        right = QWidget()
        column = QVBoxLayout(right)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        column.addWidget(self.preview, 1)
        column.addLayout(transport)
        column.addLayout(sample)
        column.addWidget(self.scope)

        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(12)
        splitter.setSizes([470, 730])
        splitter.setStretchFactor(1, 1)
        stack = QSplitter(Qt.Vertical)
        stack.addWidget(splitter)
        stack.addWidget(self.timeline)
        stack.setChildrenCollapsible(False)
        stack.setHandleWidth(12)
        stack.setSizes([560, 190])
        stack.setStretchFactor(0, 1)
        self.content.layout().addWidget(stack)
        self.accept_button.setText(_('title_editor.save'))
        # Enter in a field is the field's, not Save.
        for button in (self.accept_button, self.reject_button, self.play_button, self.share_button):
            button.setAutoDefault(False)
            button.setDefault(False)

        self.check_timer = QTimer(self, singleShot=True, interval=CHECK_DELAY_MS)
        self.check_timer.timeout.connect(self.check)
        self.play_timer = QTimer(self, interval=FRAME_MS)
        self.play_timer.timeout.connect(self._tick)
        QShortcut(QKeySequence.Undo, self, activated=self.undo)
        QShortcut(QKeySequence.Redo, self, activated=self.redo)
        QShortcut(QKeySequence.Find, self, activated=self._find)
        QShortcut(QKeySequence.FindNext, self, activated=self.find_next)
        self.finished.connect(self._closed)
        self._show_play()
        screen = (window or self).screen().availableGeometry()
        self.resize(min(1240, screen.width() - 40), min(880, screen.height() - 60))
        self.check()
        if self.theme is not None and not self.has_layers():
            self.views.setCurrentIndex(1)
        self.slider.setValue(int(self._middle() * 1000))

    @staticmethod
    def _label(word):
        label = QLabel(_(word))
        label.setProperty('class', 'widget_label')
        return label

    _restyle = animation_dialog.AnimationDialog._restyle

    def set_scope(self, text):
        """What saving does, said under the preview."""
        self.scope.setText(text)

    # --- the file ---------------------------------------------------------------
    def changed(self):
        return self.code.text() != self.start

    def text(self):
        """The whole file as the code has it."""
        if not self.changed():
            return self.html
        return theme_doc.unfold(self.code.text(), self.kept).replace('\n', self.newline)

    def _typed(self):
        self.ok = False                 # until it is checked
        self.accept_button.setEnabled(False)
        self.share_button.setEnabled(False)
        self.check_timer.start()

    def check(self):
        """Read what is in the editor: its problems beside it, and the
        preview drawn from it when it works."""
        self.check_timer.stop()
        before = self._design
        text = self.text()
        lines = self.code.text().split('\n')
        found, read = [], None
        try:
            read = themes.parse(text)
        except themes.ThemeError as error:
            found = theme_doc.located(text, error.problems)
        if read is not None:
            place = theme_doc.Doc(text).manifest()
            if read.kind != self.kind:
                found.append((self._manifest_line(text, place, 'kind'), _('title_editor.other_kind')))
            if not themes.is_new_enough(read):
                found.append((self._manifest_line(text, place, 'min_subtitld'),
                              _('title_editor.newer').format(version=read.min_subtitld)))
        issues = [_Problem(line, message, plaintext.ERROR, lines[min(line, len(lines)) - 1]) for line, message in found]
        self.ok = not issues
        issues += [_Problem(line, _(f'title_editor.warning_{code}').replace('{name}', name), plaintext.WARNING,
                            lines[min(line, len(lines)) - 1]) for line, code, name in theme_doc.warnings(text)]
        self.code.set_issues(issues)
        self.problems.clear()
        for issue in issues:
            item = QListWidgetItem(_('title_editor.at_line').format(line=issue.line, problem=issue.message))
            item.setData(Qt.UserRole, issue.line)
            item.setForeground(QColor(self.code.theme['error' if issue.severity == plaintext.ERROR else 'warning']))
            self.problems.addItem(item)
        self.problems.setVisible(bool(issues))
        self.status.setText(_('title_editor.works' if self.ok else 'title_editor.broken'))
        self.accept_button.setEnabled(self.ok)
        self.accept_button.setToolTip('' if self.ok else _('title_editor.broken'))
        self.name_edit.setEnabled(self.ok)
        self.share_button.setEnabled(self.ok)
        if self.ok:
            self.theme = read
            if not self.name_edit.hasFocus():
                self.name_edit.setText(read.name)
            # The preview's copy has its elements numbered, for the page to say where each is.
            themes.set_draft(replace(read, html=theme_design.marked(text)) if read.slotted else read, self.settings)
            self.version += 1
            self._keep_chosen(before)
            self._show()
            self.panel.refresh()
            self.timeline.refresh()
            self.redraw()
        self.panel.setEnabled(self.ok)
        self.panel.setVisible(self.theme is None or self.has_layers())
        self.no_layers.setVisible(self.theme is not None and not self.has_layers())
        self._show_timeline()
        self._show_active()
        self.code.set_words(words(self.theme))
        self.checked.emit()

    @staticmethod
    def _manifest_line(text, place, key):
        found = re.compile(rf'"{key}"\s*:').search(text, *place)
        return text.count('\n', 0, found.start() if found else place[0]) + 1

    def _rename(self):
        """The name typed above the code, into the manifest: a step of the
        code's own undo."""
        name = self.name_edit.text().strip()
        self.flush()
        if not self.ok or self.theme is None or not name or name == self.theme.name:
            if self.theme is not None:
                self.name_edit.setText(self.theme.name)
            return
        self._write(theme_doc.set_manifest(self.code.text(), 'name', name))

    def _write(self, after):
        """The code made `after`: what differs replaced, a step of its undo."""
        before = self.code.text()
        after, self.kept = theme_doc.fold(after, self.kept)
        if after == before:
            return
        first = next((n for n, (a, b) in enumerate(zip(before, after)) if a != b), min(len(before), len(after)))
        last = 0
        while last < min(len(before), len(after)) - first and before[-1 - last] == after[-1 - last]:
            last += 1
        cursor = QTextCursor(self.code.document())
        # Qt counts UTF-16 units, Python characters.
        cursor.setPosition(_units(before[:first]))
        cursor.setPosition(_units(before[:len(before) - last]), QTextCursor.KeepAnchor)
        cursor.insertText(after[first:len(after) - last])
        self.check()

    # --- Design: changes of the code ------------------------------------------------
    def has_layers(self):
        """Whether the theme's markup is what is drawn, its texts in it."""
        return self.theme is not None and self.theme.slotted

    def design(self):
        """The code as layers: the last that worked, not to be changed."""
        if self._design is None or self.ok and self._design.source != self.code.text():
            self._design = theme_design.Design(self.code.text(), self._attributes())
            self._design.source = self._design.text
        return self._design

    def motion(self):
        """What moves in it, read once for each version; not to be changed."""
        design = self.design()
        if self._motion is None or self._motion.design is not design:
            self._motion = theme_motion.Motion(design)
        return self._motion

    def _attributes(self):
        """What the page's root has of the settings (data-…), for its rules."""
        found = {}
        for one in self.theme.fields if self.theme is not None else ():
            value = self.settings.get(one['key'], one['default'])
            if one['type'] in ('bool', 'select'):
                found['data-' + one['key'].replace('_', '-')] = ('1' if value else '0') if one['type'] == 'bool' else str(value)
        return found

    def _keep_chosen(self, before):
        """The same layers selected, hidden and locked in the file as it is
        now, `before` it was changed."""
        self._design = None
        design = self.design()
        if before is None or before is design:
            return
        old, new = before.layers(), design.layers()
        if len(before.elements) == len(design.elements):
            now = {a.key: b for a, b in zip(old, new)} if len(old) == len(new) else {}
        else:
            by_key = {layer.key: layer for layer in new if ':' not in layer.key}
            now = {layer.key: by_key[layer.key] for layer in old if layer.key in by_key}
        keys = {layer.n: layer.key for layer in old}
        self.chosen = [now[keys[n]].n for n in self.chosen if keys.get(n) in now]
        for kept in (self.panel.hidden, self.panel.locked):
            here = {now[key].key for key in kept if key in now}
            kept.clear()
            kept.update(here)

    def change(self, does):
        """`does(design)` on the code, at once: a step of its undo. The layers
        it gives, if it gives a list, are selected."""
        self.flush()
        if self.check_timer.isActive():
            self.check()
        if not self.ok or not self.has_layers():
            return
        design = theme_design.Design(self.code.text(), self._attributes())
        try:
            chosen = does(design)
        except Exception:               # CSS this does not know how to change: the code is still there
            log.warning('the title editor could not make a change', exc_info=True)
            self.say(_('title_design.not_changed'))
            self.redraw()
            return
        if design.text != self.code.text():
            self._write(design.text)
            self.check()
        else:
            themes.set_draft(replace(self.theme, html=theme_design.marked(self.text())), self.settings)
            self._show()
            self.redraw()
        if isinstance(chosen, list):
            self.choose(chosen)

    def attempt(self, changes, source, apply=None):
        """`changes` tried on the preview, and written a moment later; more of
        the same `source` meanwhile take their place. `apply(design)` writes
        them another way than as they are."""
        if self.pending is not None and self.pending['source'] != source:
            self.flush()
        if not self.ok:
            return
        changes = theme_drawing.followed(self.design(), changes, self.preview.boxes)
        # The keys these are, while the time shown is the one they were made at.
        keyed = {one[:2]: self.moment(*one[:2]) for one in changes if self.keyed(*one[:2])}
        self.pending = {'source': source, 'changes': changes, 'keyed': keyed,
                        'apply': apply or (lambda design: self._write_changes(design, changes, keyed))}
        self.try_timer.start()
        self.redraw()

    def flush(self):
        """What is being tried, written now."""
        self.try_timer.stop()
        pending, self.pending = self.pending, None
        self.nudged = (0, 0)
        if pending is None:
            return
        boxes = self._settled(pending['changes'], pending['keyed'])
        self.change(lambda design: pending['apply'](design) and None)
        self.preview.boxes = boxes
        self.panel.show_properties()

    def _write_changes(self, design, changes, keyed):
        """Each change where it goes: a key of what is moving at the moment
        shown (`keyed`: {(layer, property): that moment}), else the layer's
        own look."""
        motion = theme_motion.Motion(design)
        motion.apply([one for one in changes if one[:2] not in keyed])
        for n, name, value in changes:
            if (n, name) in keyed:
                moment = keyed[n, name]
                name = ALIAS.get(name, name)
                track = next(t for t in motion.of(n, moment[0], name=name) if not t.locked)
                motion.add_key(track, moment[1], {name: value}, self.look(n))

    # --- Design: what moves -----------------------------------------------------------
    def middle(self):
        """How long the middle of the sample is, in milliseconds."""
        return max(1.0, self.length() * 1000 - sum(self.motion().lengths().values()))

    def in_track(self, track):
        """The time shown in a track of the middle's own; None outside it."""
        if self.theme is None or self.moment() is not None:
            return None
        return self.motion().time_in(track, max(0, self.preview.at * 1000 - self.motion().lengths()[theme_motion.IN]), self.middle())

    def moment(self, n=None, name=None):
        """('in' or 'out', milliseconds into it) of the time shown; None in the
        middle, but for a property of a layer that moves there: ('mid', the
        time in what moves it)."""
        if self.theme is None:
            return None
        timing = self.theme.timing or {}
        now, leaves = round(self.preview.at * 1000), round(self.length() * 1000) - timing.get('outro', 0)
        if now < timing.get('intro', 0):
            return theme_motion.IN, now
        if timing.get('outro', 0) and now >= leaves:
            return theme_motion.OUT, now - leaves
        track = next(iter(self.motion().of(n, theme_motion.MID, name=ALIAS.get(name, name))), None) if n is not None else None
        time = self.in_track(track) if track is not None else None
        return (theme_motion.MID, time) if time is not None else None

    def keyed(self, n, name):
        """Whether changing a property now is a key of an animation it has: at
        the moment shown it is on its way, not at its own look. In the middle,
        only on a key itself: a layer put elsewhere there takes what it does
        along."""
        moment = self.moment(n, name)
        if moment is None or not self.ok:
            return False
        found = [t for t in self.motion().of(n, moment[0], name=ALIAS.get(name, name)) if not t.locked]
        if moment[0] == theme_motion.MID:
            return bool(found) and self._key_at(found[0], moment[1], ALIAS.get(name, name)) >= 0
        return bool(found) and (moment[1] < round(found[0].end) if moment[0] == theme_motion.IN else moment[1] > round(found[0].start))

    def _key_at(self, track, time, name):
        """The key of a property a track has at a time, -1 for none."""
        by = theme_motion.NEAR / self.middle() * 100 if track.kind == theme_motion.DRIFT else None
        near = self.motion().key_near(track, time, by)
        return near if near >= 0 and name in track.keys[near].values else -1

    def look(self, n):
        """A layer's own look: its properties with nothing moving."""
        base = (self.preview.boxes.get(n) or {}).get('base', {})
        return {name: theme_motion.PLAIN.get(name, value) if value in ('none', 'normal') else value for name, value in base.items()}

    def seen(self, n):
        """What the page says of a layer, with what moves as it is at the
        moment shown."""
        box = self.preview.boxes.get(n)
        if box is None or not box.get('now'):
            return box
        now = {name: value for name, value in box['now'].items() if self.keyed(n, name)}
        if not now:
            return box
        home = {**box['home'], 'c': box['at']['c']} if 'translate' in now else box['home']
        return {**box, 'base': {**box['base'], **now}, 'home': home}

    def moves(self, n, boxes, dx, dy):
        """Changes that move a layer by (dx, dy) on the stage: its key's place
        while it is on its way, else its own."""
        if self.keyed(n, 'translate'):
            now = boxes[n].get('now', {}).get('translate') or boxes[n]['base'].get('translate')
            return [(n, 'translate', theme_design.moved_by(now, *theme_design._back(boxes[n]['home']['p'], (dx, dy))))]
        return self.design().move(n, boxes, dx, dy)

    def key_state(self, n, name):
        """'' for a property that does not move, 'track' for one that does,
        'key' with a key of it at the moment shown."""
        found = self.motion().of(n, name=name)
        moment = self.moment(n, name)
        for track in found:
            if moment and track.part == moment[0] and not track.locked and self._key_at(track, moment[1], name) >= 0:
                return 'key'
        return 'track' if found else ''

    def toggle_key(self, n, name, part=None):
        """A key of a property at the moment shown, put or taken out; `part`:
        a new animation for the whole of the intro or the outro, or a loop for
        the middle."""
        self.flush()
        moment, lengths = self.moment(n, name), self.motion().lengths()
        if part is None and moment is None:
            return
        own = self.look(n).get(name, theme_motion.PLAIN.get(name, ''))
        value = {**self.look(n), **{k: v for k, v in (self.seen(n) or {}).get('base', {}).items() if v != 'none'}}.get(name, own)
        whole = part is not None
        part, time = (part, None) if whole else moment
        now = (self.preview.boxes.get(n) or {}).get('now') or {}
        if part == theme_motion.MID and not whole and now.get(name, 'none') != 'none':
            value = now[name]           # as it is on its way
        made = []

        def does(design):
            motion = theme_motion.Motion(design)
            track = next(iter(motion.of(n, part, name=name)), None)
            if track is not None and whole:
                made[:] = [track.id, self._first_key(track)]
                return
            if track is not None:
                near = motion.key_near(track, time)
                if near >= 0 and name in track.keys[near].values:
                    track, near = motion.remove_key(track, near), -1
                else:
                    track, near = motion.add_key(track, time, {name: value}, self.look(n))
                made[:] = [track.id if track else None, near]
                return
            if part == theme_motion.MID:
                track = motion.add(n, part, (name,), [(0, {}, 'ease-in-out'), (50, {name: value}, 'ease-in-out')], 1000)
                made[:] = [track.id, 1]
                return
            length = lengths[part] or 500
            if part == theme_motion.IN:
                start = time if time and length - time >= 50 else 0
                keys, lasts = [(0, {name: value}, 'ease-out')], length - start
            else:
                start, lasts = 0, time if time and time >= 50 else length
                keys = [(0, {}, 'ease-in'), (100, {name: value}, '')]
            track = motion.add(n, part, (name,), keys, lasts, start)
            made[:] = [track.id, self._first_key(track)]
        self.change(does)
        if made:
            self.timeline.select(*made)
            if whole and self.timeline.chosen_key():
                self.timeline.show_key(self.timeline.chosen_track(), self.timeline.chosen_key().time)

    @staticmethod
    def _first_key(track):
        """The key an animation is about: where an intro starts, where an outro
        ends, the first of the middle's that says something."""
        if track.part == theme_motion.MID:
            return next(i for i, key in enumerate(track.keys) if key.values)
        return 0 if track.part == theme_motion.IN else len(track.keys) - 1

    def cost(self):
        """(pictures, seconds) an export of the sample takes, about; None while
        that is not known."""
        renderer, cue = self.preview.renderer, self.preview.cue
        if renderer is None or cue is None or renderer.size is None or self.theme is None or not self.theme.timing:
            return None
        moves = renderer.moves_of(cue, self.preview.at)
        if moves is None:
            return None
        lengths = self.motion().lengths()
        pictures = theme_moves.pictures(moves, lengths[theme_motion.IN], lengths[theme_motion.OUT], self.length() * 1000, renderer.frame_rate())
        # By how long one takes here, and how much of the picture it covers:
        # measured on six titles, 40 to 275 ms each in Full HD.
        place = (renderer.cache.get(renderer.last.get(id(cue))) or (None,))[0]
        covers = place.width() * place.height() if place is not None else 1.0
        return pictures, pictures * renderer.wait * (0.9 + 2.3 * covers)

    def count(self, n, each):
        """How many lines, words or letters the sample puts in an element."""
        element, slot = self.design().elements[n], None
        while element is not None and slot is None:
            slot, element = element.attrs.get('data-slot'), element.parent
        text = self.sample_box.currentData() if slot == 'main' else self._slots().get(slot) if self.kind == 'title' else ''
        texts = text if isinstance(text, list) else [text or '']
        found = [{theme_motion.LINE: one.count('\n') + 1, theme_motion.WORD: len(one.split()),
                  theme_motion.CHAR: len(''.join(one.split()))}.get(each, 1) for one in map(str, texts)]
        return max(1, max(found, default=1))

    def show_time(self, seconds):
        self.play_button.setChecked(False)
        self.slider.setValue(round(seconds * 1000))

    def play_once(self, start, seconds):
        """A part of it played, and then the middle again."""
        self.play_button.setChecked(False)
        self.slider.setValue(round(start * 1000))
        self.play_until = start + seconds
        self.play_button.setChecked(True)

    def _show_timeline(self):
        self.timeline.setVisible(self.theme is not None and self.has_layers() and self.views.currentIndex() == 0)
        self.timeline.setEnabled(self.ok)

    def _settled(self, changes, keyed=()):
        """The boxes with `changes` made, until the page says what they are."""
        preview = self.preview
        boxes = {n: {**box, 'base': dict(box['base'])} for n, box in preview.boxes.items()}
        for n, name, value in changes:
            if n in boxes and (n, name) in keyed:
                boxes[n]['now'] = {**boxes[n].get('now', {}), ALIAS.get(name, name): value}
            elif n in boxes:
                boxes[n]['base'][name] = value
        for n, at in preview.live.items():
            if n in boxes:
                was, home = boxes[n]['at'], boxes[n]['home']
                home = {**home, 'c': [home['c'][k] + at['c'][k] - was['c'][k] for k in (0, 1)]}
                if was['m'] == home['m']:
                    home.update(w=at['w'], h=at['h'], m=at['m'])
                boxes[n].update(at=at, home=home)
        return boxes

    def undo(self):
        self._drop_tried()
        self.code.undo()
        self.check()

    def redo(self):
        self._drop_tried()
        self.code.redo()
        self.check()

    def _drop_tried(self):
        self.try_timer.stop()
        self.pending = None
        self.nudged = (0, 0)

    def say(self, text):
        self.status.setText(text)

    # --- Design: what is selected ------------------------------------------------------
    def choose(self, numbers, more=False):
        self.flush()
        if more:
            numbers = [n for n in self.chosen if n not in numbers] + [n for n in numbers if n not in self.chosen]
        self.chosen = [n for n in numbers if any(layer.n == n for layer in self.preview.layers)]
        if self.pen_of is not None and self.pen_of[1] not in (-1, *self.chosen[:1]):
            self.preview.pen.leave()
        self._show_way()
        chosen = self.timeline.selected[0]
        if chosen and self.timeline.layer_of(chosen[0]) not in self.chosen:
            self.timeline.selected = (None, -1)
        self.panel.show_chosen()
        self.timeline.refresh()

    def apart(self):
        """The layers selected that may be moved, without those that go with
        another of them."""
        parents = {layer.n: layer.parent for layer in self.preview.layers}

        def carried(n):
            n = parents.get(n, -1)
            while n >= 0:
                if n in self.chosen:
                    return True
                n = parents.get(n, -1)
            return False
        return [n for n in self.chosen if n not in self.preview.locked and not carried(n)]

    def _opened(self, n):
        """An element pressed twice: its text, to type."""
        self.views.setCurrentIndex(0)
        self.choose([n])
        if theme_drawing.path(self.design(), n) is not None:
            self.edit_points('shape', n)
            return
        text = self.panel.findChild(QPlainTextEdit, 'title_design_text')
        if text is not None:
            text.setFocus()
            text.selectAll()

    def _asked(self, what):
        if what == 'none':
            self.choose([])
        elif what == 'remove':
            self.panel.remove()
        elif what == 'duplicate':
            self.panel.duplicate()

    def _view_changed(self, index):
        self.flush()
        self._show_timeline()
        if self.pen_of is not None:
            self.preview.pen.leave()
        if index == 1 and self.chosen and self.ok:
            element = self.design().elements[self.chosen[-1]]
            self.cursor_timer.stop()
            self.code.setTextCursor(self.code.cursor_at(self.design().doc.line(element.start), 1))
            self.code.centerCursor()
            self.cursor_timer.stop()

    def _cursor_to_layer(self):
        """The layer the cursor of the code is in, or in a rule of, selected."""
        if self.views.currentIndex() != 1 or not self.ok or not self.has_layers():
            return
        text, design = self.code.text(), self.design()
        at = len(text.encode('utf-16-le')[:2 * self.code.textCursor().position()].decode('utf-16-le', 'ignore'))
        found = [layer.n for layer in design.layers()
                 if design.elements[layer.n].start <= at <= max(design.elements[layer.n].end, design.elements[layer.n].tag_end)]
        if not found:
            rule = next((r for r in design.doc.rules if r.start <= at <= r.body_end and not r.prelude.startswith('@')), None)
            one = design.matched(theme_design.split_top(rule.prelude)[0]) if rule else None
            found = list(one) if one and len(one) == 1 else []
        if found and self.chosen != found[-1:]:
            self.chosen = found[-1:]
            self.panel.show_chosen()

    # --- Design: the pen ----------------------------------------------------------------
    def after_change(self, does):
        """Something to do once the change being made is written."""
        QTimer.singleShot(0, self, does)

    def _in_box(self, n):
        """(a place in a layer's own box on the stage, and back): two
        functions, for the layer as it is with nothing moving."""
        home = self.preview.boxes[n]['home']
        middle = home['w'] / 2, home['h'] / 2

        def out(point):
            x, y = theme_design._times(home['m'], (point[0] - middle[0], point[1] - middle[1]))
            return home['c'][0] + x, home['c'][1] + y

        def back(point):
            x, y = theme_design._back(home['m'], (point[0] - home['c'][0], point[1] - home['c'][1]))
            return x + middle[0], y + middle[1]
        return out, back

    def pen_path(self, what, n):
        """A drawing's points ('shape'), a mask's or a way's, on the stage;
        None when there are none to hold."""
        design, box = self.design(), self.preview.boxes.get(n)
        if box is None:
            return None
        if what == 'mask':
            mask = self.panel._mask(design, n, box)
            path = theme_effects.fitted(theme_effects.replace(mask, kind=theme_effects.DRAWN), box['home']['w'], box['home']['h']).path \
                if mask is not None and mask.path is not None else None
        else:
            path = theme_drawing.path(design, n) if what == 'shape' else theme_drawing.way_of(design, n)
        return theme_path.changed(path, self._in_box(n)[0]) if path is not None else None

    def _show_way(self):
        """The path the layer selected moves along, on the picture."""
        one = self.chosen[0] if len(self.chosen) == 1 and self.has_layers() else -1
        self.preview.way = self.pen_path('way', one) if one >= 0 else None
        self.preview.update()

    def draw(self, what, n=-1):
        """The pen, to draw: a drawing more ('shape'), or the mask or the way
        of layer `n`."""
        self.flush()
        if not self.ok or not self.has_layers() or what != 'shape' and n not in self.preview.boxes:
            return
        path = None
        if what == 'way':
            start = theme_path.Path((theme_path.Node(self._way_start(n)),))
            path = theme_path.changed(start, self._in_box(n)[0])
        self._take_pen(what, n, title_pen.Pen(self.preview, path, True, 1 if what == 'way' else 0, what != 'way'))

    def _way_start(self, n):
        way = theme_drawing.way_of(self.design(), n)
        return way.nodes[0].at if way is not None else (0.0, 0.0)

    def edit_points(self, what, n):
        self.flush()
        self.choose([n])
        path = self.pen_path(what, n) if self.ok else None
        if path is None:
            return
        self._take_pen(what, n, title_pen.Pen(self.preview, path, False, 1 if what == 'way' else 0))

    def _take_pen(self, what, n, pen):
        if self.pen_of is not None:
            self.preview.pen.leave()
        self.play_button.setChecked(False)
        if not self.in_middle():
            self.show_time(self._middle())      # where the layers are as they are
        self.preview.pen, self.pen_of = pen, (what, n)
        pen.tried.connect(self._pen_tried)
        pen.done.connect(self._pen_done)
        pen.left.connect(self._pen_left)
        self.say(_('title_effects.pen_draw' if pen.drawing else 'title_effects.pen_points'))
        self.preview.hover = -1
        self.preview.setFocus()
        self.preview.update()

    def _pen_left(self):
        if self.preview.pen is not None:
            self.preview.pen.deleteLater()
        self.preview.pen = self.pen_of = None
        self.preview.setCursor(Qt.ArrowCursor)
        self.say(_('title_editor.works' if self.ok else 'title_editor.broken'))
        self._show_way()

    def _pen_changes(self, path, trying=False):
        what, n = self.pen_of
        design, box = self.design(), self.preview.boxes[n]
        own = theme_path.changed(path, self._in_box(n)[1])
        if what == 'shape':
            return [(theme_drawing.path_number(design, n), 'd', theme_path.css(own))] if trying else \
                theme_drawing.redrawn(design, n, self.preview.boxes, own)
        if what == 'way':
            turning = theme_drawing.way_of(design, n) is not None and theme_drawing.turns(design, n)
            return theme_drawing.way_changes(design, n, box, own, turning)
        mask = self.panel._mask(design, n, box)
        return [(n, 'mask-image', theme_effects.css_mask(theme_effects.Mask(
            theme_effects.DRAWN, own, max(1.0, box['home']['w']), max(1.0, box['home']['h']),
            mask.soft if mask is not None and mask.path is not None else 0.0, mask is not None and mask.out)))]

    def _pen_tried(self, path):
        self.attempt(self._pen_changes(path, True), ('pen', *self.pen_of))
        self.try_timer.stop()           # not while the mouse is down

    def _pen_done(self, path):
        what, n = self.pen_of
        self._drop_tried()
        if what == 'shape' and n < 0:
            self.pen_of = (what, -1)
            self.change(lambda design: [theme_drawing.add(design, path, _('title_effects.drawing'), self.panel._holder(design),
                                                          self.preview.boxes)])
            return
        changes = self._pen_changes(path)
        if what == 'mask':
            changes.append((n, 'mask-size', '100% 100%'))
        box, (out, back) = self.preview.boxes[n], self._in_box(n)
        self.change(lambda design: theme_motion.Motion(design).apply(changes))
        if what == 'shape':
            # Its box goes round what it is now: known before the page says it.
            left, top, right, bottom = theme_path.bounds(theme_path.changed(path, back))
            home = {**box['home'], 'c': list(out(((left + right) / 2, (top + bottom) / 2))), 'w': max(1.0, right - left),
                    'h': max(1.0, bottom - top)}
            self.preview.boxes = {**self.preview.boxes, n: {**box, 'home': home, 'at': dict(home)}}

    def _follow_pen(self):
        """The points held as the file has them, when something else changed it."""
        self._show_way()
        pen = self.preview.pen
        if pen is None or pen.drawing or pen.held is not None:
            return
        path = self.pen_path(*self.pen_of) if self.chosen == [self.pen_of[1]] else None
        if path is None:
            pen.leave()
            return
        if len(path.nodes) != len(pen.path.nodes):
            pen.chosen = -1
        pen.path = path

    # --- Design: the mouse and the arrows --------------------------------------------------
    def _gesture(self, what, data, boxes):
        design = self.design()
        numbers = [n for n in self.apart() if n in boxes]
        if what == 'move':
            return [one for n in numbers for one in self.moves(n, boxes, *data)]
        if not numbers:
            return []
        n = numbers[0]
        if what == 'turn':
            return design.turn(n, {n: self.seen(n) or boxes[n]}, data)
        layer = design.layer(n)
        handle, dx, dy, keep = data
        # A picture keeps its shape at its corners; Shift is the other way.
        ratio = bool(handle[0] and handle[1]) and keep != (layer.kind == theme_design.IMAGE)
        return design.resize(n, boxes, handle, dx, dy, ratio, layer.kind == theme_design.TEXT)

    def _dragged(self, what, data, done):
        if self.start_boxes is None:
            self.flush()
            self.start_boxes = self.preview.boxes
        try:
            changes = self._gesture(what, data, self.start_boxes)
        except (KeyError, ValueError, StopIteration):
            log.warning('the title editor could not follow the mouse', exc_info=True)
            changes = []
        self.attempt(changes, ('drag', what))
        self.try_timer.stop()           # not while the mouse is down
        if done:
            self.start_boxes = None
            self.flush()

    def _nudge(self, dx, dy):
        if self.pending is None or self.pending['source'] != 'nudge':
            self.flush()
        x, y = self.nudged[0] + dx, self.nudged[1] + dy
        self.attempt(self._gesture('move', (x, y), self.preview.boxes), 'nudge')
        self.nudged = (x, y)

    # --- Design: where everything is ---------------------------------------------------------
    def redraw(self):
        """The preview with what is being tried, and what is hidden, on it."""
        if self.preview.renderer is None:
            return
        pending = self.pending or {'changes': (), 'keyed': ()}
        tried = [[*one, True] if one[:2] in pending['keyed'] else list(one) for one in pending['changes'] if one[2] is not None]
        self.preview.renderer.patch = tried + [[n, 'visibility', 'hidden'] for n in self.panel.hidden_numbers()] or None
        self.preview.update()
        self.ask_boxes()

    def ask_boxes(self, wait=ASK_MS):
        if not self.ask_timer.isActive() or wait > ASK_MS:
            self.ask_timer.start(wait)

    def _ask_boxes(self):
        preview = self.preview
        if preview.renderer is None or preview.cue is None or not self.has_layers() or preview.playing:
            return
        if preview.renderer.size is None or preview.renderer.pending_size is not None or                 self.asked_at is not None and time.monotonic() - self.asked_at < ANSWER_S:
            self.ask_timer.start(60)
            return
        self.asked_at = time.monotonic()
        preview.renderer.inspect(preview.cue, preview.at, (self.version, self.pending is not None))

    def _inspected(self, token, answer):
        self.asked_at = None
        version, tried = token
        if answer is None or version != self.version:
            return
        boxes = {int(n): box for n, box in answer.items()}
        if tried:
            if self.pending is not None:
                self.preview.live = {n: box['at'] for n, box in boxes.items()}
                self.preview.update()
        elif self.pending is None and self.start_boxes is None:
            self.preview.set_boxes(boxes)
            self._follow_pen()
            self.panel.show_properties()

    def _show_active(self):
        self.preview.active = self.ok and self.has_layers() and not self.preview.playing
        self.preview.update()

    def _show_safe(self, on):
        self.preview.show_safe = on
        self.preview.update()

    def in_middle(self):
        """Whether the moment shown is after the intro and before the outro."""
        timing = (self.theme.timing if self.theme is not None else None) or {}
        return timing.get('intro', 0) / 1000 <= self.preview.at <= self.length() - timing.get('outro', 0) / 1000

    # --- the code's own lines -------------------------------------------------------------------
    def _to_line(self, line):
        self.views.setCurrentIndex(1)
        self.code.setTextCursor(self.code.cursor_at(line, 1))
        self.code.centerCursor()
        self.code.setFocus()

    def _find(self):
        self.views.setCurrentIndex(1)
        self.find_edit.setFocus()
        self.find_edit.selectAll()

    def find_next(self):
        wanted = self.find_edit.text()
        if wanted and not self.code.find(wanted):
            # From the top again.
            was = self.code.textCursor()
            self.code.moveCursor(QTextCursor.Start)
            if not self.code.find(wanted, QTextDocument.FindFlags()):
                self.code.setTextCursor(was)

    # --- the preview -------------------------------------------------------------
    def length(self):
        """How long the sample shows, in seconds: the title's own time, long
        enough for the intro, the outro and a while between."""
        timing = (self.theme.timing if self.theme is not None else None) or {}
        moving = (timing.get('intro', 0) + timing.get('outro', 0)) / 1000
        own = float(self.source['end']) - float(self.source['start']) if self.source is not None else 0.0
        return max(own, moving) if own else max(4.0, moving + 1.5)

    def _middle(self):
        timing = (self.theme.timing if self.theme is not None else None) or {}
        intro, outro = timing.get('intro', 0) / 1000, timing.get('outro', 0) / 1000
        return intro + max(0.0, self.length() - intro - outro) / 2

    def _slots(self):
        """What goes in the title's other slots: its own, else samples."""
        if self.empty_check.isChecked():
            return {slot['key']: [] if slot['type'] == 'list' else '' for slot in self.theme.slots if slot['key'] != 'main'}
        if self.source is not None:
            return dict(self.source.get('title_slots') or {})
        from subtitld.modules import theme_check
        found = {}
        for slot in self.theme.slots:
            if slot['key'] == 'main':
                continue
            if slot['type'] == 'image':
                found[slot['key']] = theme_check._sample_image()
            elif slot['type'] == 'list':
                found[slot['key']] = slot.get('default') or theme_check.SAMPLE_LIST
            else:
                found[slot['key']] = slot.get('default') or slot.get('placeholder') or slot['label']
        return found

    def _show(self):
        """The sample as the draft draws it."""
        if self.theme is None:
            return
        cue = {'start': 0.0, 'end': self.length(), 'text': self.sample_box.currentData()}
        if self.kind == 'title':
            cue.update(kind='title', title_theme=themes.DRAFT, title_slots=self._slots(), title_settings=dict(self.settings))
        self.slider.setRange(0, int(self.length() * 1000) - 1)
        self.preview.show_cue(Segment(cue))
        self._scrubbed(self.slider.value())

    def _shape_chosen(self, _index):
        self.flush()
        self.preview.shape = tuple(self.shape_box.currentData())
        self.preview.update()
        self.ask_boxes(300)

    def _scrubbed(self, value):
        if self.pending is not None and value != round(self.preview.at * 1000):
            self.flush()                # it was of the moment before
        self.preview.at = value / 1000
        self.timeline.view.update()
        self.time_label.setText(f'{value / 1000:.2f} / {self.length():.2f} s')
        self.preview.update()
        self.ask_boxes()

    def _show_play(self):
        on = self.play_button.isChecked()
        self.play_button.setIcon(theme.icon('pause_icon.svg' if on else 'play_icon.svg'))
        self.play_button.setText(_('keyframes.pause' if on else 'keyframes.play'))

    def _set_playing(self, on):
        self.flush()
        self.preview.playing = on
        self._show_active()
        self.ask_boxes()
        self._show_play()
        if not on:
            self.play_until = None
        self._played = time.monotonic() - (0 if self.slider.value() >= self.slider.maximum() else self.slider.value() / 1000)
        self.play_timer.start() if on else self.play_timer.stop()
        self.preview.update()

    def _tick(self):
        at = time.monotonic() - self._played
        if self.play_until is not None and at >= self.play_until:
            self.play_button.setChecked(False)
            self.slider.setValue(int(self._middle() * 1000))
            return
        self.slider.setValue(int(at % self.length() * 1000))

    # --- Save and Cancel -----------------------------------------------------------
    def _settle_code(self):
        """What is still being typed or tried, in the code and checked."""
        self.flush()
        if self.check_timer.isActive():
            self.check()
        if self.name_edit.hasFocus():
            self._rename()

    def accept(self):
        self._settle_code()
        if not self.ok:
            return
        self.play_button.setChecked(False)
        self.result_html = self.text()
        if self.preview.renderer is not None:
            self.preview.renderer.patch = None      # hidden while designing: it is there all the same
        self.picture = self.preview.still(self._middle())
        super().accept()

    def share(self):
        """The design as it is now, sent to subtitld.cc; once published, the
        code says as what, so the next time it is its next version."""
        self._settle_code()
        if not self.ok:
            return
        self.play_button.setChecked(False)
        published = title_share.share(self.text(), self)
        if published:
            self._write(published.replace('\r\n', '\n'))

    def reject(self):
        """Closed without saving; asked first when that loses something."""
        self.flush()
        if self.changed() and not ask(self, _('title_editor.discard_title'), _('title_editor.discard'),
                                      _('title_editor.discard_yes')):
            return
        super().reject()

    def _closed(self, _result):
        for timer in (self.check_timer, self.play_timer, self.try_timer, self.ask_timer, self.cursor_timer):
            timer.stop()
        self.preview.close_renderer()
        themes.set_draft(None)


def _units(text):
    return len(text.encode('utf-16-le')) // 2


def ask(parent, title, text, yes):
    """A question with `yes` on its button; whether it was pressed."""
    dialog = utils.SimpleDialog(parent, title=title)
    if parent is not None:
        dialog.setStyleSheet(parent.styleSheet())
    dialog.content.layout().addWidget(QLabel(text))
    dialog.accept_button.setText(yes)
    return bool(dialog.exec())


# --- opening it ----------------------------------------------------------------------------------------

def _background(window):
    """The video's frame on screen, to see the design over it."""
    player = getattr(window, 'preview_panel_player', None)
    try:
        return player.current_frame() if player is not None else None
    except Exception:               # no frame is a plainer ground, not a reason not to open
        log.warning('no frame of the video for the title editor', exc_info=True)
        return None


def _worded(html, theme_id):
    """One of Subtitld's own titles with its settings and layers named in the
    language of the interface: a copy of it is no longer the one whose words
    the locale files have."""
    html = theme_doc.relabelled(html, lambda key, label: _text(f'title_themes.{theme_id}.{key}', label))
    design = theme_design.Design(html)
    for n in range(len(design.elements)):
        name = design.elements[n].attrs.get('data-name')
        if name:
            said = _text('title_layers.' + re.sub(r'\W+', '_', name.lower()), name)
            if said != name:
                design.set_attribute(n, 'data-name', said)
    return design.text


def _named(theme, name):
    """A theme's file under a name of its own, for a version of it."""
    html = _worded(theme.html, theme.id) if theme.builtin and theme.kind == 'title' else theme_share.copied(theme)
    return theme_doc.set_manifest(html, 'name', _('title_editor.edited_name').format(name=name))


def edit_title(title, window=None):
    """"Edit design" on a title: a version of its theme for it alone.
    Whether it was saved."""
    look = title_themes.of(title)
    if look.file is None:               # one in a folder of its own, no file to open
        return False
    from subtitld.interface.title_panel import theme_name
    # A version made for a title keeps its name each time it is changed.
    html = look.file.html if look.id.startswith(themes.LOCAL) else _named(look.file, theme_name(look))
    editor = TitleEditor(html, 'title', cue=title, settings=title.get('title_settings'), background=_background(window),
                         window=window)
    editor.set_scope(_('title_editor.scope_title'))
    if not animation_dialog.run(editor, window) or not editor.changed():
        return False
    made = themes.add_local(editor.result_html)
    history.history_append()
    title['title_theme'] = made.id
    # Settings changed in the design are what the design has them as, not what the title had.
    if title.get('title_settings'):
        title['title_settings'] = {key: value for key, value in title['title_settings'].items() if key in editor.settings}
    session.set_unsaved(True)
    return True


def edit_theme(theme_id, window=None):
    """The card's pencil: one of the user's own changed in its place, or a
    new one made from any other. The id of what was saved, or None."""
    from subtitld.interface.html_theme_browser import theme_label
    found = themes.available().get(theme_id)
    if found is None:
        return None
    own = found.id.startswith(themes.OWN) and not found.carried
    settings = subtitle_styles.values(found.id) if found.kind == 'subtitle' else None
    editor = TitleEditor(found.html if own else _named(found, theme_label(found)), found.kind, settings=settings,
                         background=_background(window), window=window)
    editor.set_scope(_('title_editor.scope_own' if own else 'title_editor.scope_new'))
    if not animation_dialog.run(editor, window) or not editor.changed():
        return None
    in_use = theme_store.file_in_use(found.id)
    made = _save(editor, found.id if own else None)
    if own and found.kind == 'subtitle':
        # Settings changed in the design are what the design has them as.
        for key in settings.keys() - editor.settings.keys():
            if made.field(key) is not None:
                subtitle_styles.set_value(key, made.field(key)['default'], made.id)
    if not own and in_use:
        if found.kind == 'subtitle':
            for key, value in editor.settings.items():
                field = made.field(key)
                if field is not None and subtitle_styles.coerce(field, value) is not None:
                    subtitle_styles.set_value(key, value, made.id)
        theme_store.use_file(made.id)
    return made.id


def new_title(window=None):
    """New title: one of the user's own, begun from a simple lower third.
    Its id, or None."""
    html = theme_doc.set_manifest(_worded(STARTER.read_text(encoding='utf-8'), 'subtitld.lower_third'), 'name', _('title_editor.new_name'))
    editor = TitleEditor(html, 'title', background=_background(window), window=window, new=True)
    editor.set_scope(_('title_editor.scope_new'))
    return _save(editor).id if animation_dialog.run(editor, window) else None


def share_theme(theme_id, window=None):
    """Share on the card of one of the user's own themes. Whether it was
    published."""
    html = title_share.share(themes.available()[theme_id].html, window)
    if html is None:
        return False
    themes.save_own(html, theme_id)
    return True


def _save(editor, theme_id=None):
    made = themes.save_own(editor.result_html, theme_id)
    if editor.picture is not None:
        editor.picture.save(str(made.path.with_suffix('.png')), 'PNG')
    return made
