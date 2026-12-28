"""The title editor: a title or subtitle theme (modules.themes) made or
changed in its HTML and CSS, with what it draws beside it as it is typed.

The first of its views (TITLE_EDITOR_PLAN.md): the code, with the preview,
its time, sample content to try, and the problems of the file with their
lines. While the code is broken the preview keeps the last version that
worked, and it cannot be saved.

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

from PySide6.QtCore import QEventLoop, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QKeySequence, QPainter, QShortcut, QTextCursor, QTextDocument
from PySide6.QtWidgets import (QCheckBox, QComboBox, QCompleter, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QPlainTextEdit, QPushButton, QSizePolicy, QSlider, QSplitter, QVBoxLayout,
                               QWidget)

from subtitld.interface import animation_dialog, subtitle_renderer, theme, utils
from subtitld.interface.left_panel_plaintext import DEFAULT_FONT, DEFAULT_SIZE, DEFAULT_THEME, Editor, Highlighter
from subtitld.interface.translation import _
from subtitld.modules import history, plaintext, session, subtitle_styles, theme_doc, theme_store, themes, title_themes
from subtitld.modules.segment import Segment, text_of

log = logging.getLogger(__name__)

CHECK_DELAY_MS = 300
FRAME_MS = 40
STARTER = session.PATH_SUBTITLD / 'themes' / 'starter.title'
SHAPES = ((16, 9), (9, 16), (1, 1))
# Texts to try a design with: none is written in the file.
SAMPLES = (('short', 'Ana'),
           ('long', 'Maximiliana Alexandrovna Featherstonehaugh-Cholmondeley'),
           ('lines', 'Maria Souza\nand the whole team'),
           ('arabic', 'مرحبا بكم في البرنامج'),
           ('japanese', '東京からの最新ニュース'))
PICTURE = (640, 360)            # a card's picture
PICTURE_WAIT = 4.0              # seconds its frame may take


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


# --- the preview ---------------------------------------------------------------------------------------

class Preview(QWidget):
    """What the theme draws at one moment, by the renderer the video's own
    preview uses, over a frame of the video (or a checked ground)."""

    def __init__(self, background=None, parent=None):
        super().__init__(parent)
        self.setObjectName('title_editor_preview')
        self.setMinimumSize(320, 200)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.background = background
        self.shape = SHAPES[0]
        self.cue = None
        self.at = 0.0
        self.playing = False
        self.renderer = None
        if subtitle_renderer.available():
            self.renderer = subtitle_renderer.SubtitleRenderer(self, disk_cache=None)
            self.renderer.layer_ready.connect(self.update)

    def close_renderer(self):
        if self.renderer is not None:
            renderer, self.renderer = self.renderer, None
            renderer.close()

    def picture_rect(self):
        width, height = self.shape
        scale = min(self.width() / width, self.height() / height)
        return QRectF((self.width() - width * scale) / 2, (self.height() - height * scale) / 2, width * scale, height * scale)

    def show_cue(self, cue):
        self.cue = cue
        if self.renderer is not None:
            self.renderer.style_id = None if cue is None or cue.get('kind') == 'title' else themes.DRAFT
        self.update()

    def draw(self, painter, area, layers):
        """The ground and `layers` in `area`."""
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        painter.save()
        painter.setClipRect(area)
        if self.background is not None and not self.background.isNull():
            size = self.background.size()
            scale = max(area.width() / size.width(), area.height() / size.height())
            width, height = size.width() * scale, size.height() * scale
            painter.drawImage(QRectF(area.center().x() - width / 2, area.center().y() - height / 2, width, height),
                              self.background)
        else:
            step = max(8.0, area.height() / 14)
            painter.fillRect(area, QColor('#4a5058'))
            for row in range(int(area.height() / step) + 1):
                for column in range(row % 2, int(area.width() / step) + 1, 2):
                    painter.fillRect(QRectF(area.x() + column * step, area.y() + row * step, step, step), QColor('#59606a'))
        for place, image in layers:
            painter.drawImage(QRectF(area.x() + place.x() * area.width(), area.y() + place.y() * area.height(),
                                     place.width() * area.width(), place.height() * area.height()), image)
        painter.restore()

    def paintEvent(self, _event):
        area = self.picture_rect()
        layers = []
        if self.renderer is not None and self.cue is not None and area.width() >= 16:
            ratio = self.devicePixelRatioF()
            self.renderer.set_size(area.width() * ratio, area.height() * ratio)
            layers = self.renderer.layers([self.cue], self.at, moving=self.playing, rate=1.0 if self.playing else 0.0)
            if self.playing:
                self.renderer.prefetch([self.cue], self.at, rate=1.0)
        painter = QPainter(self)
        self.draw(painter, area, layers)
        if self.renderer is None:
            painter.setPen(QColor('#ffffff'))
            painter.drawText(area, Qt.AlignCenter | Qt.TextWordWrap, _('title_editor.no_preview'))
        painter.end()

    def still(self, at):
        """The picture of `at` seconds, for a theme's card, 16:9; None when it
        does not come in time."""
        if self.renderer is None or self.cue is None:
            return None
        renderer = self.renderer
        was, renderer.size = renderer.size, PICTURE
        renderer.pending_size = None
        renderer.size_timer.stop()
        self.setUpdatesEnabled(False)       # its paints would ask for its own size again
        try:
            layers = []
            deadline = time.monotonic() + PICTURE_WAIT
            while time.monotonic() < deadline:
                rendered = renderer.stats['hits']
                layers = renderer.layers([self.cue], at)
                if renderer.stats['hits'] > rendered:
                    break
                loop = QEventLoop()
                QTimer.singleShot(20, loop.quit)
                loop.exec(QEventLoop.ExcludeUserInputEvents)
            else:
                return None
            image = QImage(*PICTURE, QImage.Format_RGB32)
            painter = QPainter(image)
            self.draw(painter, QRectF(0, 0, *PICTURE), layers)
            painter.end()
            return image
        finally:
            renderer.size = was
            self.setUpdatesEnabled(True)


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
        head.addWidget(self.name_edit, 2)
        head.addWidget(self.find_edit, 1)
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
        column.addWidget(self.code, 1)
        column.addWidget(self.status)
        column.addWidget(self.problems)

        self.preview = Preview(background)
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
        splitter.setSizes([620, 560])
        self.content.layout().addWidget(splitter)
        self.accept_button.setText(_('title_editor.save'))
        # Enter in a field is the field's, not Save.
        for button in (self.accept_button, self.reject_button, self.play_button):
            button.setAutoDefault(False)
            button.setDefault(False)

        self.check_timer = QTimer(self, singleShot=True, interval=CHECK_DELAY_MS)
        self.check_timer.timeout.connect(self.check)
        self.play_timer = QTimer(self, interval=FRAME_MS)
        self.play_timer.timeout.connect(self._tick)
        QShortcut(QKeySequence.Find, self, activated=self._find)
        QShortcut(QKeySequence.FindNext, self, activated=self.find_next)
        self.finished.connect(self._closed)
        self._show_play()
        screen = (window or self).screen().availableGeometry()
        self.resize(min(1240, screen.width() - 40), min(720, screen.height() - 60))
        self.check()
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
        self.check_timer.start()

    def check(self):
        """Read what is in the editor: its problems beside it, and the
        preview drawn from it when it works."""
        self.check_timer.stop()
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
        if self.ok:
            self.theme = read
            if not self.name_edit.hasFocus():
                self.name_edit.setText(read.name)
            themes.set_draft(read, self.settings)
            self._show()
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
        if not self.ok or self.theme is None or not name or name == self.theme.name:
            if self.theme is not None:
                self.name_edit.setText(self.theme.name)
            return
        before = self.code.text()
        after = theme_doc.set_manifest(before, 'name', name)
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

    def _to_line(self, line):
        self.code.setTextCursor(self.code.cursor_at(line, 1))
        self.code.centerCursor()
        self.code.setFocus()

    def _find(self):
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
        self.preview.shape = tuple(self.shape_box.currentData())
        self.preview.update()

    def _scrubbed(self, value):
        self.preview.at = value / 1000
        self.time_label.setText(f'{value / 1000:.2f} / {self.length():.2f} s')
        self.preview.update()

    def _show_play(self):
        on = self.play_button.isChecked()
        self.play_button.setIcon(theme.icon('pause_icon.svg' if on else 'play_icon.svg'))
        self.play_button.setText(_('keyframes.pause' if on else 'keyframes.play'))

    def _set_playing(self, on):
        self.preview.playing = on
        self._show_play()
        self._played = time.monotonic() - (0 if self.slider.value() >= self.slider.maximum() else self.slider.value() / 1000)
        self.play_timer.start() if on else self.play_timer.stop()
        self.preview.update()

    def _tick(self):
        at = (time.monotonic() - self._played) % self.length()
        self.slider.setValue(int(at * 1000))

    # --- Save and Cancel -----------------------------------------------------------
    def accept(self):
        if self.check_timer.isActive():
            self.check()
        if self.name_edit.hasFocus():
            self._rename()
        if not self.ok:
            return
        self.play_button.setChecked(False)
        self.result_html = self.text()
        self.picture = self.preview.still(self._middle())
        super().accept()

    def reject(self):
        """Closed without saving; asked first when that loses something."""
        if self.changed() and not ask(self, _('title_editor.discard_title'), _('title_editor.discard'),
                                      _('title_editor.discard_yes')):
            return
        super().reject()

    def _closed(self, _result):
        self.check_timer.stop()
        self.play_timer.stop()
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


def _named(theme, name):
    """A theme's file under a name of its own, for a version of it."""
    return theme_doc.set_manifest(theme.html, 'name', _('title_editor.edited_name').format(name=name))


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
    if not own and in_use:
        if found.kind == 'subtitle':
            for key, value in settings.items():
                field = made.field(key)
                if field is not None and subtitle_styles.coerce(field, value) is not None:
                    subtitle_styles.set_value(key, value, made.id)
        theme_store.use_file(made.id)
    return made.id


def new_title(window=None):
    """New title: one of the user's own, begun from a simple lower third.
    Its id, or None."""
    html = theme_doc.set_manifest(STARTER.read_text(encoding='utf-8'), 'name', _('title_editor.new_name'))
    editor = TitleEditor(html, 'title', background=_background(window), window=window, new=True)
    editor.set_scope(_('title_editor.scope_new'))
    return _save(editor).id if animation_dialog.run(editor, window) else None


def _save(editor, theme_id=None):
    made = themes.save_own(editor.result_html, theme_id)
    if editor.picture is not None:
        editor.picture.save(str(made.path.with_suffix('.png')), 'PNG')
    return made
