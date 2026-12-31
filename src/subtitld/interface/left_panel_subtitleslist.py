from PySide6.QtWidgets import QMenu, QComboBox, QVBoxLayout, QWidget, QHBoxLayout, QSplitter, QPushButton, QListView, QStyledItemDelegate, QFrame, QLabel, QTextEdit, QSizePolicy, QLineEdit, QStyle, QDialog, QListWidget, QListWidgetItem, QAbstractScrollArea, QGraphicsOpacityEffect
from PySide6.QtCore import Qt, QAbstractListModel, QRect, QMargins, QSize, Signal, QPoint, QPropertyAnimation, QEasingCurve, QObject, QEvent
from PySide6.QtGui import QColor, QFontMetrics, QFont, QPainter, QPainterPath, QPixmap

from subtitld.interface import theme
from subtitld.interface import memory_ui
from subtitld.interface import utils
from subtitld.interface import left_panel
from subtitld.interface import preview_panel
from subtitld.interface import review_marks
from subtitld.interface import spelling_highlighter
from subtitld.interface import subtitle_text_editor
from subtitld.interface import timed_text_strip
from subtitld.interface import editor_selector
from subtitld.interface.editor_selector import EditorSelector
from subtitld.interface.overflow_bar import OverflowBar
from subtitld.interface.title_panel import TitlePanel
from subtitld.interface.video_layer_panel import VideoLayerPanel
from subtitld.interface.title_slots_panel import TitleSlotsPanel
from subtitld.interface import word_alignment
from subtitld.interface.translation import _

from subtitld.modules import collab_service
from subtitld.modules import cue_kinds
from subtitld.modules import session
from subtitld.modules import markup
from subtitld.modules import subtitles
from subtitld.modules import history
from subtitld.modules import utils as modules_utils
from subtitld.modules import quality_check
from subtitld.modules import segment as segments
from subtitld.modules import spelling
from subtitld.modules.segment import set_text, text_of


class _TextEditHistoryFilter(QObject):
    """Pushes one undo snapshot per editing session on the bound text edit.
    Heuristic: snapshot on the first keystroke after the editor gains focus
    (so a focus-only click doesn't waste a slot, and a continuous typing
    burst stays as a single undo entry until the user moves focus elsewhere
    and comes back). Also marks the document as unsaved on first edit since
    the textedit handlers mutate `selected['text']` directly without going
    through the `subtitles.change_subtitle_text` helper."""

    def __init__(self, window, textedit):
        super().__init__(textedit)
        self._window = window
        self._textedit = textedit
        self._needs_snapshot = True

    def eventFilter(self, obj, event):
        et = event.type()
        if obj is self._textedit:
            if et == QEvent.FocusIn:
                self._needs_snapshot = True
            elif et in (QEvent.KeyPress, QEvent.InputMethod) and self._needs_snapshot:
                if self._textedit.isReadOnly():
                    return False
                history.history_append()
                session.set_unsaved(True)
                self._needs_snapshot = False
        return False



# Room for a mark's or a title's label above its text in the list.
KIND_LABEL_HEIGHT = 14
# The titles' colour in the list, as the timeline's default title boxes.
TITLE_COLOR = '#ff8f7ad6'
# The video layers' colour in the list.
VIDEO_COLOR = '#ff3fa6a0'


def kind_color(segment, for_text=False):
    """The colour a mark (its category's), a title or a video layer is
    flagged in."""
    if cue_kinds.kind_of(segment) == cue_kinds.MARK:
        color = QColor(cue_kinds.category(segment.get('category'))['color'])
    elif cue_kinds.kind_of(segment) == cue_kinds.VIDEO:
        color = QColor(VIDEO_COLOR)
    else:
        color = QColor(TITLE_COLOR)
    if not for_text:
        color.setAlpha(200)
    return color


def kind_label(segment):
    """What a mark, a title or a video layer is called in the list: its
    category, "Title", "Video layer 2"."""
    if cue_kinds.kind_of(segment) == cue_kinds.MARK:
        return cue_kinds.display_name(segment.get('category'), _)
    if cue_kinds.kind_of(segment) == cue_kinds.VIDEO:
        return _('subtitles_panel_widget_qlistwidget.video_layer').format(layer=cue_kinds.layer_of(segment))
    return _('subtitles_panel_widget_qlistwidget.title')


def paint_kind_glyph(painter, rect, kind):
    """A flag for a mark, a T for a title, a strip of film for a video
    layer, in the middle of the number's column at the row's top."""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor('#ffffff'))
    x, y = rect.center().x() - 5, rect.y() + 10
    path = QPainterPath()
    if kind == cue_kinds.MARK:
        path.addRect(x, y, 1.5, 12)
        path.moveTo(x + 1.5, y)
        path.lineTo(x + 10, y)
        path.lineTo(x + 8, y + 3)
        path.lineTo(x + 10, y + 6)
        path.lineTo(x + 1.5, y + 6)
        path.closeSubpath()
    elif kind == cue_kinds.VIDEO:
        # A frame of film: its outline, with a hole on each side.
        path.addRect(x - 1, y, 12, 11)
        inner = QPainterPath()
        inner.addRect(x + 2, y + 2, 6, 7)
        for hole_y in (y + 2, y + 6):
            inner.addRect(x, hole_y, 1, 2)
            inner.addRect(x + 9, hole_y, 1, 2)
        path = path.subtracted(inner)
    else:
        path.addRect(x, y, 10, 2)
        path.addRect(x + 4, y, 2, 11)
    painter.drawPath(path)
    painter.restore()


TEXT_ALIGNMENTS = {
    'left' : Qt.AlignLeft,
    'center' : Qt.AlignHCenter,
    'right' : Qt.AlignRight
}

class subtitles_panel_qlistwidget(QListView):
    def __init__(widget, parent=None):
        super(subtitles_panel_qlistwidget, widget).__init__(parent)

        class model(QAbstractListModel):
            def __init__(self, *args, subs=None, **kwargs):
                super(model, self).__init__(*args, **kwargs)
                # self.subtitles = subs or []

            def data(self, index, role):
                if role == Qt.DisplayRole:
                    return session.SUBTITLE.segments[index.row()] #['text']
            
            # def translated_data(self, index, role):
            #     if role == Qt.DisplayRole:
            #         return session.SUBTITLE.segments[index.row()].get('translations', {}).get(session.CONFIG['translation'].get('engine_options', {}).get('target_language', 'en-us'), '')

                # if role == Qt.DecorationRole:
                #     status, _ = session.SUBTITLE.segments[index.row()]
                #     if status:
                #         return tick

            def get_index(self, subtitle):
                index = session.SUBTITLE.segments.index(subtitle)
                return self.index(index)

            def number(self, row):
                """A subtitle's number counts subtitles alone, as an export
                numbers them; a mark or a title has none."""
                segments = session.SUBTITLE.segments
                key = (id(segments), len(segments), tuple(cue_kinds.kind_of(s) for s in segments)) \
                    if len(segments) < 5000 else (id(segments), len(segments))
                if getattr(self, '_numbers_for', None) != key:
                    numbers, count = [], 0
                    for segment in segments:
                        if cue_kinds.kind_of(segment) == cue_kinds.SUBTITLE:
                            count += 1
                            numbers.append(count)
                        else:
                            numbers.append(None)
                    self._numbers_for, self._numbers = key, numbers
                return self._numbers[row] if row < len(self._numbers) else None

            def rowCount(self, _):
                return len(session.SUBTITLE.segments)

        class delegate(QStyledItemDelegate):
            def __init__(self, parent=None):
                super(delegate, self).__init__(parent)

            def get_number_width(self, index):
                number_width = QFontMetrics(QFont('Montserrat', 8)).horizontalAdvance((len(str(index.model().rowCount(index)))) * '8')
                return number_width

            def get_text_height(self, option, index):
                row_text = markup.plain(text_of(index.data(Qt.DisplayRole)))
                # A mark's or a title's label above its text.
                label = KIND_LABEL_HEIGHT if cue_kinds.kind_of(index.data(Qt.DisplayRole)) != cue_kinds.SUBTITLE else 0
                width = option.rect.width()
                if session.CONFIG['translation'].get('engine_options', {}).get('show_translations', False):
                    translated_text = markup.plain(index.data(Qt.DisplayRole).get('translations', {}).get(session.CONFIG['translation'].get('engine_options', {}).get('target_language', 'en-us'), ''))
                    height_o = QFontMetrics(QFont('Montserrat', 10)).boundingRect(QRect(0, 0, (width/2) - (20 + 10 + self.get_number_width(index) + 10 + 10), 100), Qt.TextWordWrap, row_text).height()
                    height_t = QFontMetrics(QFont('Montserrat', 10)).boundingRect(QRect(width/2, 0, (width/2) - (20 + 10 + self.get_number_width(index) + 10 + 10), 100), Qt.TextWordWrap, translated_text).height()
                    height = max(height_o, height_t)
                else:
                    height = QFontMetrics(QFont('Montserrat', 10)).boundingRect(QRect(0, 0, width - (20 + 10 + self.get_number_width(index) + 10 + 10), 100), Qt.TextWordWrap, row_text).height()
                return height + label

            def paint(self, painter, option, index):
                segment = index.data(Qt.DisplayRole)
                row_text = markup.plain(text_of(segment))
                number_width = self.get_number_width(index)
                

                if option.state & QStyle.State_Selected:
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(theme.color(QColor(session.CONFIG.get('subtitle_list', {}).get('background_color', '#802e3e4c'))))
                    painter.drawRect(option.rect)
                    # painter.setBrush(QColor('#55d43f'))
                    # painter.drawRect(QRect(0, option.rect.y(), 20, option.rect.height()))

                sub_is_ok = True
                if quality_check.enabled():
                    sub_is_ok = quality_check.approved(session.SUBTITLE.segments[index.row()])

                painter.setPen(Qt.NoPen)
                painter.setBrush(theme.color(QColor(session.CONFIG.get('subtitle_list', {}).get('number_background_color', '#aa2e3e4c') if sub_is_ok else session.CONFIG.get('subtitle_list', {}).get('number_background_warning_color', '#aa9e1a1a'))))

                number_rect = QRect(0, option.rect.y(), 10 + number_width + 10, option.rect.height())
                text_rect = QRect(number_rect.right(), option.rect.y(), option.rect.width() - number_rect.right(), option.rect.height())

                kind = cue_kinds.kind_of(segment)
                if kind != cue_kinds.SUBTITLE:
                    # A mark in its category's colour, a title in the titles'.
                    painter.setBrush(kind_color(segment))
                painter.drawRect(number_rect)

                painter.setPen(theme.ink(QColor(session.CONFIG.get('subtitle_list', {}).get('number_color', '#ffffff') if sub_is_ok else session.CONFIG.get('subtitle_list', {}).get('number_warning_color', '#ffffff'))))

                if kind != cue_kinds.SUBTITLE:
                    paint_kind_glyph(painter, number_rect, kind)
                else:
                    number_rect = number_rect.marginsRemoved(QMargins(10, 10, 10, 10))
                    painter.setFont(QFont('Montserrat', 8))
                    painter.drawText(number_rect, 0, str(index.model().number(index.row()) or ''))

                painter.setPen(Qt.NoPen)
                painter.setBrush(theme.color(QColor(session.CONFIG.get('subtitle_list', {}).get('text_background_color', '#102e3e4c') if sub_is_ok else session.CONFIG.get('subtitle_list', {}).get('text_background_warning_color', '#109e1a1a'))))

                painter.drawRect(text_rect)

                if kind == cue_kinds.SUBTITLE:
                    # Review (interface.review_marks): each text's state a bar at its left, the open notes a
                    # badge at the top right.
                    review_marks.paint_state_bar(painter, text_rect, segment, '')
                    if session.CONFIG['translation'].get('engine_options', {}).get('show_translations', False):
                        target = session.CONFIG['translation'].get('engine_options', {}).get('target_language', 'en-us')
                        half = QRect(text_rect.x() + int(text_rect.width() * .5), text_rect.y(),
                                     text_rect.width() - int(text_rect.width() * .5), text_rect.height())
                        review_marks.paint_state_bar(painter, half, segment, target)
                    review_marks.paint_note_badge(painter, text_rect, segment)
                    painter.setPen(Qt.NoPen)

                if kind != cue_kinds.SUBTITLE:
                    # What it is, above its text: the mark's category, "Title".
                    label_rect = QRect(text_rect.x() + 10, text_rect.y() + 6, text_rect.width() - 20, KIND_LABEL_HEIGHT)
                    painter.setPen(theme.ink(kind_color(segment, for_text=True)))
                    label_font = QFont('Montserrat', 7)
                    label_font.setBold(True)
                    label_font.setCapitalization(QFont.AllUppercase)
                    painter.setFont(label_font)
                    painter.drawText(label_rect, Qt.AlignLeft | Qt.AlignTop, kind_label(segment))
                    text_rect = text_rect.adjusted(0, KIND_LABEL_HEIGHT, 0, 0)

                painter.setPen(theme.ink(QColor(session.CONFIG.get('subtitle_list', {}).get('text_color', '#ffffff') if sub_is_ok else session.CONFIG.get('subtitle_list', {}).get('text_warning_color', '#9e1a1a'))))
                painter.setFont(QFont('Montserrat', 10))

                qalignment = TEXT_ALIGNMENTS[session.CONFIG['default_values'].get('subtitle_alignment', 'left')]

                if session.CONFIG['translation'].get('engine_options', {}).get('show_translations', False):
                    original_rect = text_rect.marginsRemoved(QMargins(0, 0, text_rect.width()*.5, 0))
                    original_rect = original_rect.marginsRemoved(QMargins(10, 10, 10, 10))
                    painter.drawText(original_rect, qalignment | Qt.AlignTop | Qt.TextWordWrap, row_text)
                    translated_rect = text_rect.marginsRemoved(QMargins(text_rect.width()*.5, 0, 0, 0))
                    painter.setPen(theme.ink(QColor(session.CONFIG.get('subtitle_list', {}).get('text_warning_color', '#0dffffff'))))
                    painter.drawLine(translated_rect.topLeft(), translated_rect.bottomLeft())
                    painter.setPen(theme.ink(QColor(session.CONFIG.get('subtitle_list', {}).get('text_color', '#ffffff') if sub_is_ok else session.CONFIG.get('subtitle_list', {}).get('text_warning_color', '#9e1a1a'))))
                    translated_rect = translated_rect.marginsRemoved(QMargins(10, 10, 10, 10))
                    translated_text = markup.plain(segment.get('translations', {}).get(session.CONFIG['translation'].get('engine_options', {}).get('target_language', 'en-us'), ''))
                    painter.drawText(translated_rect, qalignment | Qt.AlignTop | Qt.TextWordWrap, translated_text)   
                else:
                    original_rect = text_rect.marginsRemoved(QMargins(10, 10, 10, 10))
                    painter.drawText(original_rect, qalignment | Qt.AlignTop | Qt.TextWordWrap, row_text)

            def sizeHint(self, option, index):
                width = option.rect.width()
                height = self.get_text_height(option, index) + 20
                return QSize(width, height)

        widget.model = model()
        widget.delegate = delegate()
        widget.setViewMode(QListView.ListMode)
        widget.setObjectName('subtitles_panel_qlistwidget')
        widget.setContentsMargins(QMargins(0, 0, 0, 0))
        widget.setSpacing(0)
        widget.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        widget.setFocusPolicy(Qt.NoFocus)
        widget.setModel(widget.model)
        widget.setItemDelegate(widget.delegate)
        widget.clicked.connect(lambda index: widget.item_selected(index))
        # Right-click: a subtitle made a title or a title a subtitle, and the
        # subtitle's Review menu (interface.review_marks).
        widget.setContextMenuPolicy(Qt.CustomContextMenu)
        widget.customContextMenuRequested.connect(lambda point: widget.review_menu(point))

    def review_menu(widget, point):
        index = widget.indexAt(point)
        if not index.isValid():
            return
        cue = session.SUBTITLE.segments[index.row()]
        if cue_kinds.kind_of(cue) not in cue_kinds.TEXT_KINDS:
            return
        from subtitld.interface import playercontrols
        menu = QMenu(widget)
        playercontrols.add_turn_actions(menu, widget.window(), cue)
        if review_marks.is_reviewed(cue):
            menu.addSeparator()
            review_marks.add_menu(menu, widget.window(), cue)
        menu.exec(widget.viewport().mapToGlobal(point))

    def resizeEvent(widget, event):
        widget.model.layoutChanged.emit()
        event.accept()
    
    def showEvent(widget, event):
        widget.update_content()
        event.accept()
    
    def update_content(widget):
        current_sub = subtitles.subtitle_under_current_position()
        index = session.SUBTITLE.segments.index(current_sub) if current_sub else 0
        if current_sub and not (widget.verticalScrollBar().value() + widget.verticalScrollBar().pageStep() > index > widget.verticalScrollBar().value()):
            widget.verticalScrollBar().setValue(index - 1)

        widget.model.layoutChanged.emit()

        if session.SUBTITLE.selected is not None:
            widget.setCurrentIndex(widget.model.get_index(session.SUBTITLE.selected))

        # widget.update_properties_widget(widget.window())
    
    def item_selected(widget, index):
        session.SUBTITLE.selected = session.SUBTITLE.segments[index.row()]
        update(widget.window())
        # The timeline shows the selection: a seek repaints it, but a cue
        # the playhead is already on (a mark with no end, at its start)
        # takes none.
        timeline_widget = getattr(widget.window(), 'timeline_widget', None)
        if timeline_widget is not None:
            timeline_widget.update()

def load(self):
    tab_name = 'subtitles'
    
    left_panel_subtitles_panel = left_panel.left_panel(
        parent=self,
        tab_name=tab_name,
        update_callback=update,
        translate_callback=translate
    )
    
    left_panel_subtitles_panel.layout().setContentsMargins(0, 0, 0, 0)


    self.subtitles_panel_empty_state = QWidget()
    self.subtitles_panel_empty_state.setObjectName('subtitles_panel_empty_state')
    self.subtitles_panel_empty_state.setLayout(QVBoxLayout())
    self.subtitles_panel_empty_state.layout().setAlignment(Qt.AlignCenter)
    self.subtitles_panel_empty_state.layout().setSpacing(12)

    self.subtitles_panel_empty_state_label = QLabel()
    self.subtitles_panel_empty_state_label.setObjectName('subtitles_panel_empty_state_label')
    self.subtitles_panel_empty_state_label.setAlignment(Qt.AlignCenter)
    self.subtitles_panel_empty_state_label.setWordWrap(True)
    self.subtitles_panel_empty_state.layout().addWidget(self.subtitles_panel_empty_state_label)

    self.subtitles_panel_empty_state_button = QPushButton()
    self.subtitles_panel_empty_state_button.setObjectName('subtitles_panel_empty_state_button')
    self.subtitles_panel_empty_state_button.setProperty('class', 'primary')
    self.subtitles_panel_empty_state_button.setIcon(theme.icon('add_subtitle_icon.svg'))
    self.subtitles_panel_empty_state_button.setIconSize(QSize(20, 20))
    self.subtitles_panel_empty_state_button.setFixedSize(40, 40)
    self.subtitles_panel_empty_state_button.clicked.connect(lambda: subtitles_panel_empty_state_button_clicked(self))
    self.subtitles_panel_empty_state.layout().addWidget(self.subtitles_panel_empty_state_button, 0, Qt.AlignCenter)

    left_panel_subtitles_panel.layout().addWidget(self.subtitles_panel_empty_state)

    self.subtitles_panel_simplelist_qsplitter = QSplitter(Qt.Vertical)
    self.subtitles_panel_simplelist_qsplitter.setObjectName('subtitles_panel_simplelist_qsplitter')
    subtitles_panel_simplelist_qsplitter = self.subtitles_panel_simplelist_qsplitter

    self.subtitles_panel_qlistwidget = subtitles_panel_qlistwidget()
    subtitles_panel_simplelist_qsplitter.addWidget(self.subtitles_panel_qlistwidget)

    self.left_panel_subtitleslist_bottom_panel = QWidget()
    self.left_panel_subtitleslist_bottom_panel.setObjectName('left_panel_subtitleslist_bottom_panel')
    self.left_panel_subtitleslist_bottom_panel.setLayout(QVBoxLayout())
    self.left_panel_subtitleslist_bottom_panel.layout().setContentsMargins(0, 0, 0, 0)
    self.left_panel_subtitleslist_bottom_panel.layout().setSpacing(0)
    subtitles_panel_simplelist_qsplitter.addWidget(self.left_panel_subtitleslist_bottom_panel)
    # Nothing is selected on launch — start hidden so the first paint can't
    # flash an editor for a subtitle that isn't there. reconcile_visibility()
    # brings it back the moment there is a selection.
    self.left_panel_subtitleslist_bottom_panel.setVisible(False)

    # In a shared project, someone else typing in the selected subtitle (refresh_lock).
    self.left_panel_subtitleslist_locked_notice = QLabel()
    self.left_panel_subtitleslist_locked_notice.setObjectName('left_panel_subtitleslist_locked_notice')
    self.left_panel_subtitleslist_locked_notice.setWordWrap(True)
    self.left_panel_subtitleslist_locked_notice.setVisible(False)
    self.left_panel_subtitleslist_bottom_panel.layout().addWidget(self.left_panel_subtitleslist_locked_notice)

    # A cue shorter than its theme's animation (intro and outro): cut short
    # where it is drawn (modules.themes).
    self.left_panel_subtitleslist_animation_notice = QLabel()
    self.left_panel_subtitleslist_animation_notice.setObjectName('left_panel_subtitleslist_animation_notice')
    self.left_panel_subtitleslist_animation_notice.setWordWrap(True)
    self.left_panel_subtitleslist_animation_notice.setVisible(False)
    self.left_panel_subtitleslist_bottom_panel.layout().addWidget(self.left_panel_subtitleslist_animation_notice)

    self.left_panel_subtitleslist_textedit = QTextEdit()
    self.left_panel_subtitleslist_textedit.setObjectName('left_panel_subtitleslist_textedit')
    self.left_panel_subtitleslist_textedit.setAcceptRichText(False)
    self.left_panel_subtitleslist_textedit.textChanged.connect(lambda: left_panel_subtitleslist_textedit_changed(self))
    self.left_panel_subtitleslist_textedit.installEventFilter(_TextEditHistoryFilter(self, self.left_panel_subtitleslist_textedit))
    self.left_panel_subtitleslist_bottom_panel.layout().addWidget(self.left_panel_subtitleslist_textedit)
    # Misspelled words underlined, in the subtitles' language, and the
    # glossary's terms (modules.glossary), their translations a click away.
    self.left_panel_subtitleslist_textedit_spelling = spelling_highlighter.attach(
        self.left_panel_subtitleslist_textedit, spelling.subtitle_language, glossary_terms=True,
        insert_translation=_translation_inserter(self))

    # A title's other parts, under its text: one field for each slot of its
    # theme (a role, a logo, a list of names).
    self.left_panel_subtitleslist_title_slots = TitleSlotsPanel(lambda: session.SUBTITLE.selected)
    self.left_panel_subtitleslist_title_slots.setVisible(False)
    self.left_panel_subtitleslist_title_slots.changed.connect(lambda: title_changed(self, slots=False))
    self.left_panel_subtitleslist_bottom_panel.layout().addWidget(self.left_panel_subtitleslist_title_slots)

    # Italic, bold, underline, strikeout, colour and position, under the text
    # they format (subtitle_text_editor).
    self.left_panel_subtitleslist_formatting_bar = subtitle_text_editor.FormattingBar(
        self.left_panel_subtitleslist_textedit, segment=lambda: session.SUBTITLE.selected,
        language=lambda: session.SUBTITLE.language,
        aligner=(word_alignment.available, lambda: align_selected(self)))
    self.left_panel_subtitleslist_formatting_bar.changed.connect(lambda: left_panel_subtitleslist_textedit_changed(self))

    # A subtitle timed piece by piece: its pieces, in place of the text
    # above, to type in, cut, join and time.
    self.left_panel_subtitleslist_timed_text = timed_text_strip.TimedTextStrip(lambda: session.SUBTITLE.selected)
    self.left_panel_subtitleslist_timed_text.changed.connect(lambda: timed_text_changed(self))
    self.left_panel_subtitleslist_bottom_panel.layout().addWidget(self.left_panel_subtitleslist_timed_text)

    self.left_panel_subtitleslist_translation_textedit = QTextEdit()
    self.left_panel_subtitleslist_translation_textedit.setObjectName('left_panel_subtitleslist_translation_textedit')
    self.left_panel_subtitleslist_translation_textedit.setAcceptRichText(False)
    self.left_panel_subtitleslist_translation_textedit.textChanged.connect(lambda: left_panel_subtitleslist_translation_textedit_changed(self))
    self.left_panel_subtitleslist_translation_textedit.installEventFilter(_TextEditHistoryFilter(self, self.left_panel_subtitleslist_translation_textedit))
    self.left_panel_subtitleslist_bottom_panel.layout().addWidget(self.left_panel_subtitleslist_translation_textedit)
    # And in the translation's.
    self.left_panel_subtitleslist_translation_textedit_spelling = spelling_highlighter.attach(
        self.left_panel_subtitleslist_translation_textedit, spelling.translation_language)
    # Under it, what the translation memory suggests (Ctrl+1, 2, 3 take one).
    self.left_panel_subtitleslist_memory_strip = memory_ui.MemoryStrip(self.left_panel_subtitleslist_translation_textedit)
    self.left_panel_subtitleslist_bottom_panel.layout().addWidget(self.left_panel_subtitleslist_memory_strip)
    memory_ui.listen(lambda: self.left_panel_subtitleslist_memory_strip.refresh())
    # The quality check's spelling answers arrive after the list and the
    # timeline are drawn: they are drawn again then.
    spelling_highlighter.answers().arrived.connect(lambda _language: _spelling_answered(self))

    # The quality check's badges, on a line of their own; under them the
    # formatting, then what the cue is (its theme, a mark's category) and
    # whose (the speaker).
    self.left_panel_subtitleslist_badges_line = QHBoxLayout()
    self.left_panel_subtitleslist_badges_line.setContentsMargins(0, 0, 0, 0)
    self.left_panel_subtitleslist_badges_line.setSpacing(0)
    self.left_panel_subtitleslist_bottom_panel.layout().addLayout(self.left_panel_subtitleslist_badges_line)

    self.left_panel_subtitleslist_textedit_bottom_line = QHBoxLayout()
    self.left_panel_subtitleslist_textedit_bottom_line.setContentsMargins(0, 0, 0, 0)
    self.left_panel_subtitleslist_textedit_bottom_line.setSpacing(0)
    self.left_panel_subtitleslist_bottom_panel.layout().addLayout(self.left_panel_subtitleslist_textedit_bottom_line)
    # The formatting, as many of its buttons as the line has room for
    # beside the theme's and the speaker's choices, the rest behind "…".
    self.left_panel_subtitleslist_formatting_row = OverflowBar(self.left_panel_subtitleslist_formatting_bar)
    self.left_panel_subtitleslist_textedit_bottom_line.addWidget(self.left_panel_subtitleslist_formatting_row, 1,
                                                                 Qt.AlignBottom)

    self.properties_information = QWidget()
    self.properties_information.setObjectName('properties_information')
    self.properties_information.setSizePolicy(QSizePolicy(QSizePolicy.Minimum, QSizePolicy.Maximum))
    self.properties_information.setLayout(QVBoxLayout())
    self.properties_information.layout().setContentsMargins(5, 5, 5, 5)
    self.properties_information.layout().setSpacing(5)

    self.properties_information_stats = QFrame()
    self.properties_information_stats.setObjectName('properties_information')
    self.properties_information_stats.setLayout(QHBoxLayout())
    self.properties_information_stats.layout().setContentsMargins(0, 0, 0, 0)
    self.properties_information_stats.layout().setSpacing(5)

    self.properties_information_word_counter = QLabel()
    self.properties_information_word_counter.setAlignment(Qt.AlignCenter)
    self.properties_information_word_counter.setObjectName('properties_information_word_counter')
    self.properties_information_stats.layout().addWidget(self.properties_information_word_counter)

    self.properties_information_stats.layout().addSpacing(-5)

    self.properties_information_wpm = QLabel()
    self.properties_information_wpm.setAlignment(Qt.AlignCenter)
    self.properties_information_wpm.setObjectName('properties_information_wpm')
    self.properties_information_stats.layout().addWidget(self.properties_information_wpm)

    self.properties_information_character_counter = QLabel()
    self.properties_information_character_counter.setAlignment(Qt.AlignCenter)
    self.properties_information_character_counter.setObjectName('properties_information_character_counter')
    self.properties_information_stats.layout().addWidget(self.properties_information_character_counter)

    self.properties_information_stats.layout().addSpacing(-5)

    self.properties_information_cps = QLabel()
    self.properties_information_cps.setAlignment(Qt.AlignCenter)
    self.properties_information_cps.setObjectName('properties_information_cps')
    self.properties_information_stats.layout().addWidget(self.properties_information_cps)

    self.properties_information_sub_duration = QLabel()
    self.properties_information_sub_duration.setAlignment(Qt.AlignCenter)
    self.properties_information_sub_duration.setObjectName('properties_information_sub_duration')
    self.properties_information_stats.layout().addWidget(self.properties_information_sub_duration)

    self.properties_information_number_of_lines = QLabel()
    self.properties_information_number_of_lines.setAlignment(Qt.AlignCenter)
    self.properties_information_number_of_lines.setObjectName('properties_information_number_of_lines')
    self.properties_information_stats.layout().addWidget(self.properties_information_number_of_lines)

    self.properties_information_stats.layout().addSpacing(-5)

    self.properties_information_cpl = QLabel()
    self.properties_information_cpl.setAlignment(Qt.AlignCenter)
    self.properties_information_cpl.setObjectName('properties_information_cpl')
    self.properties_information_stats.layout().addWidget(self.properties_information_cpl)

    self.properties_information.layout().addWidget(self.properties_information_stats)

    # self.properties_information_reason = QLabel()
    # self.properties_information_reason.setObjectName('properties_information_reason')
    # self.properties_information.layout().addWidget(self.properties_information_reason)

    self.left_panel_subtitleslist_badges_line.addWidget(self.properties_information, 1, Qt.AlignLeft | Qt.AlignBottom)
    # Same reasoning as the bottom panel above: no selection on launch, and
    # the stats are opt-in via quality_check.show_statistics anyway.
    self.properties_information.setVisible(False)

    # self.subtitles_panel_simplelist_qsplitter.addWidget(self.subtitles_panel_simplelist_widget)

    # self.subtitles_panel_simplelist_properties = QFrame()
    # self.subtitles_panel_simplelist_properties.setLayout(QVBoxLayout())
    # self.subtitles_panel_simplelist_properties.layout().setContentsMargins(20, 0, 0, 0)
    # self.subtitles_panel_simplelist_properties.layout().setSpacing(0)

    # self.subtitles_panel_simplelist_left_panel_subtitleslist_textedit_line = QHBoxLayout()
    # self.subtitles_panel_simplelist_left_panel_subtitleslist_textedit_line.setContentsMargins(0, 0, 0, 0)
    # self.subtitles_panel_simplelist_left_panel_subtitleslist_textedit_line.setSpacing(0)

    # self.subtitles_panel_simplelist_properties.layout().addLayout(self.subtitles_panel_simplelist_left_panel_subtitleslist_textedit_line, 1)

    # self.subtitles_panel_simplelist_qsplitter.addWidget(self.subtitles_panel_simplelist_properties)

    
    self.left_panel_subtitleslist_regenerate_dub_button = QPushButton()
    self.left_panel_subtitleslist_regenerate_dub_button.setObjectName('left_panel_subtitleslist_regenerate_dub_button')
    self.left_panel_subtitleslist_regenerate_dub_button.setFixedHeight(36)
    self.left_panel_subtitleslist_regenerate_dub_button.setIconSize(QSize(16, 16))
    self.left_panel_subtitleslist_regenerate_dub_button.setCursor(Qt.PointingHandCursor)
    self.left_panel_subtitleslist_regenerate_dub_button.setVisible(False)
    self.left_panel_subtitleslist_regenerate_dub_button.clicked.connect(lambda: regenerate_dub_for_selected(self))
    self.left_panel_subtitleslist_textedit_bottom_line.addWidget(self.left_panel_subtitleslist_regenerate_dub_button, 0, Qt.AlignRight | Qt.AlignBottom)

    # A mark's category (modules.cue_kinds), where a subtitle has its speaker.
    self.left_panel_subtitleslist_mark_category_selector = EditorSelector()
    self.left_panel_subtitleslist_mark_category_selector.setObjectName('left_panel_subtitleslist_mark_category')
    self.left_panel_subtitleslist_mark_category_selector.setVisible(False)
    self.left_panel_subtitleslist_mark_category = self.left_panel_subtitleslist_mark_category_selector.combobox
    self.left_panel_subtitleslist_mark_category.activated.connect(lambda _index: mark_category_chosen(self))
    self.left_panel_subtitleslist_textedit_bottom_line.addWidget(self.left_panel_subtitleslist_mark_category_selector, 0, Qt.AlignRight | Qt.AlignBottom)

    # A title's theme, and before it the buttons to its design and its
    # settings, buttons as the formatting's are.
    self.left_panel_subtitleslist_title_panel = TitlePanel(lambda: session.SUBTITLE.selected)
    self.left_panel_subtitleslist_title_panel.setVisible(False)
    self.left_panel_subtitleslist_title_panel.changed.connect(lambda: title_changed(self))
    self.left_panel_subtitleslist_title_panel.settings_button.setVisible(False)
    self.left_panel_subtitleslist_title_panel.design_button.setVisible(False)
    self.left_panel_subtitleslist_textedit_bottom_line.addWidget(self.left_panel_subtitleslist_title_panel.design_button, 0,
                                                                 Qt.AlignRight | Qt.AlignBottom)
    self.left_panel_subtitleslist_textedit_bottom_line.addSpacing(4)
    self.left_panel_subtitleslist_textedit_bottom_line.addWidget(self.left_panel_subtitleslist_title_panel.settings_button, 0,
                                                                 Qt.AlignRight | Qt.AlignBottom)
    self.left_panel_subtitleslist_textedit_bottom_line.addSpacing(4)
    self.left_panel_subtitleslist_textedit_bottom_line.addWidget(self.left_panel_subtitleslist_title_panel, 0, Qt.AlignRight | Qt.AlignBottom)

    # A video layer's choices (interface.video_layer_panel): in the text
    # box's place, which a video layer does not have; its type and layer on
    # this line, at its right.
    self.left_panel_subtitleslist_video_layer_panel = VideoLayerPanel(lambda: session.SUBTITLE.selected)
    self.left_panel_subtitleslist_video_layer_panel.setVisible(False)
    self.left_panel_subtitleslist_video_layer_panel.changed.connect(lambda: video_layer_changed(self))
    text_layout = self.left_panel_subtitleslist_bottom_panel.layout()
    text_layout.insertWidget(text_layout.indexOf(self.left_panel_subtitleslist_textedit) + 1,
                             self.left_panel_subtitleslist_video_layer_panel)
    self.left_panel_subtitleslist_textedit_bottom_line.addWidget(self.left_panel_subtitleslist_video_layer_panel.strip, 0,
                                                                 Qt.AlignRight | Qt.AlignBottom)
    # A picture layer's mask, at the line's left.
    self.left_panel_subtitleslist_textedit_bottom_line.insertWidget(
        0, self.left_panel_subtitleslist_video_layer_panel.mask_box, 0, Qt.AlignLeft | Qt.AlignBottom)

    # A subtitle's theme, right before its speaker: one strip with it. The
    # project's, or one of its own (modules.subtitle_styles).
    self.left_panel_subtitleslist_subtitle_theme = EditorSelector()
    self.left_panel_subtitleslist_subtitle_theme.setObjectName('left_panel_subtitleslist_subtitle_theme')
    self.left_panel_subtitleslist_subtitle_theme.combobox.activated.connect(lambda _index: subtitle_theme_chosen(self))
    self.left_panel_subtitleslist_textedit_bottom_line.addWidget(self.left_panel_subtitleslist_subtitle_theme, 0, Qt.AlignRight | Qt.AlignBottom)

    self.left_panel_subtitleslist_speaker_selector = SpeakerSelector()
    self.left_panel_subtitleslist_speaker_selector.setObjectName('left_panel_subtitleslist_speaker_selector')
    # It goes on from the subtitle's theme, one strip with it.
    EditorSelector.join(self.left_panel_subtitleslist_speaker_selector, True)
    self.left_panel_subtitleslist_textedit_bottom_line.addWidget(self.left_panel_subtitleslist_speaker_selector, 0, Qt.AlignRight | Qt.AlignBottom)

    # self.left_panel_subtitleslist_textedit.layout().addLayout(self.left_panel_subtitleslist_textedit_bottom_line)
    
    # self.left_panel_subtitleslist_bottom_panel.layout().addWidget(self.left_panel_subtitleslist_textedit)

    self.subtitles_panel_simplelist_left_panel_subtitleslist_textedit_timings_row = QHBoxLayout()
    self.subtitles_panel_simplelist_left_panel_subtitleslist_textedit_timings_row.setObjectName('subtitles_panel_simplelist_left_panel_subtitleslist_textedit_timings_row')
    self.subtitles_panel_simplelist_left_panel_subtitleslist_textedit_timings_row.setContentsMargins(0, 0, 0, 0)
    self.subtitles_panel_simplelist_left_panel_subtitleslist_textedit_timings_row.setSpacing(0)

    self.subtitles_panel_simplelist_properties_start_timing_label = QLabel()
    self.subtitles_panel_simplelist_properties_start_timing_label.setObjectName('subtitles_panel_simplelist_properties_start_timing_label')
    self.subtitles_panel_simplelist_properties_start_timing_label.setProperty('class', 'properties_timing_labels')
    self.subtitles_panel_simplelist_properties_start_timing_label.setAlignment(Qt.AlignLeft)
    # self.subtitles_panel_simplelist_properties_start_timing_label.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Maximum))
    # self.subtitles_panel_simplelist_left_panel_subtitleslist_textedit_timings_row.addWidget(self.subtitles_panel_simplelist_properties_start_timing_label)

    self.subtitles_panel_simplelist_properties_start_timing_qlineedit = QLineEdit()
    self.subtitles_panel_simplelist_properties_start_timing_qlineedit.setProperty('class', 'qlineedit_timings')
    self.subtitles_panel_simplelist_properties_start_timing_qlineedit.setObjectName('subtitles_panel_simplelist_properties_start_timing_qlineedit')
    # self.subtitles_panel_simplelist_properties_start_timing_qlineedit.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Maximum))
    self.subtitles_panel_simplelist_properties_start_timing_qlineedit.setLayout(QVBoxLayout())
    self.subtitles_panel_simplelist_properties_start_timing_qlineedit.layout().setContentsMargins(0, 0, 0, 0)
    self.subtitles_panel_simplelist_properties_start_timing_qlineedit.layout().setSpacing(0)
    self.subtitles_panel_simplelist_properties_start_timing_qlineedit.layout().addWidget(self.subtitles_panel_simplelist_properties_start_timing_label, 0, Qt.AlignLeft | Qt.AlignTop)    
    # self.subtitles_panel_simplelist_properties_start_timing_qlineedit.textEdited.connect(lambda: subtitles_panel_simplelist_properties_start_timing_qlineedit_text_edited(self))
    self.subtitles_panel_simplelist_left_panel_subtitleslist_textedit_timings_row.addWidget(self.subtitles_panel_simplelist_properties_start_timing_qlineedit, 1)

    self.subtitles_panel_simplelist_properties_duration_timing_label_row = QWidget()
    self.subtitles_panel_simplelist_properties_duration_timing_label_row.setLayout(QHBoxLayout())
    # self.subtitles_panel_simplelist_properties_duration_timing_label_row.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Maximum))
    self.subtitles_panel_simplelist_properties_duration_timing_label_row.layout().setContentsMargins(0, 0, 0, 0)
    self.subtitles_panel_simplelist_properties_duration_timing_label_row.layout().setSpacing(0)

    self.subtitles_panel_simplelist_properties_duration_timing_label = QLabel()
    self.subtitles_panel_simplelist_properties_duration_timing_label.setObjectName('subtitles_panel_simplelist_properties_duration_timing_label')
    self.subtitles_panel_simplelist_properties_duration_timing_label.setProperty('class', 'properties_timing_labels')
    # self.subtitles_panel_simplelist_properties_duration_timing_label.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Maximum))
    self.subtitles_panel_simplelist_properties_duration_timing_label.setAlignment(Qt.AlignCenter)
    self.subtitles_panel_simplelist_properties_duration_timing_label_row.layout().addWidget(self.subtitles_panel_simplelist_properties_duration_timing_label, 0, Qt.AlignTop)
    
    self.subtitles_panel_simplelist_properties_duration_timing_lock_button = QPushButton()
    self.subtitles_panel_simplelist_properties_duration_timing_lock_button.setObjectName('subtitles_panel_simplelist_properties_duration_timing_lock_button')
    self.subtitles_panel_simplelist_properties_duration_timing_lock_button.setCheckable(True)
    self.subtitles_panel_simplelist_properties_duration_timing_lock_button.setFixedSize(QSize(20, 16))
    self.subtitles_panel_simplelist_properties_duration_timing_label_row.layout().addWidget(self.subtitles_panel_simplelist_properties_duration_timing_lock_button, 0, Qt.AlignTop)
    
    self.subtitles_panel_simplelist_properties_duration_timing_qlineedit = QLineEdit()
    self.subtitles_panel_simplelist_properties_duration_timing_qlineedit.setProperty('class', 'qlineedit_timings')
    self.subtitles_panel_simplelist_properties_duration_timing_qlineedit.setObjectName('subtitles_panel_simplelist_properties_duration_timing_qlineedit')
    # self.subtitles_panel_simplelist_properties_duration_timing_qlineedit.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Maximum))
    self.subtitles_panel_simplelist_properties_duration_timing_qlineedit.setLayout(QVBoxLayout())
    self.subtitles_panel_simplelist_properties_duration_timing_qlineedit.setAlignment(Qt.AlignCenter)
    self.subtitles_panel_simplelist_properties_duration_timing_qlineedit.layout().setContentsMargins(0, 0, 0, 0)
    self.subtitles_panel_simplelist_properties_duration_timing_qlineedit.layout().setSpacing(0)
    self.subtitles_panel_simplelist_properties_duration_timing_qlineedit.layout().addWidget(self.subtitles_panel_simplelist_properties_duration_timing_label_row, 0, Qt.AlignCenter | Qt.AlignTop)
    # self.subtitles_panel_simplelist_properties_duration_timing_qlineedit.textEdited.connect(lambda: subtitles_panel_simplelist_properties_duration_timing_qlineedit_text_edited(self))
    self.subtitles_panel_simplelist_left_panel_subtitleslist_textedit_timings_row.addWidget(self.subtitles_panel_simplelist_properties_duration_timing_qlineedit, 1)

    self.subtitles_panel_simplelist_properties_ending_timing_label = QLabel()
    self.subtitles_panel_simplelist_properties_ending_timing_label.setObjectName('subtitles_panel_simplelist_properties_ending_timing_label')
    self.subtitles_panel_simplelist_properties_ending_timing_label.setProperty('class', 'properties_timing_labels')
    self.subtitles_panel_simplelist_properties_ending_timing_label.setAlignment(Qt.AlignRight)
    # self.subtitles_panel_simplelist_properties_ending_timing_label.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Maximum))
    # self.subtitles_panel_simplelist_left_panel_subtitleslist_textedit_timings_row.addWidget(self.subtitles_panel_simplelist_properties_ending_timing_label)

    self.subtitles_panel_simplelist_properties_ending_timing_qlineedit = QLineEdit()
    self.subtitles_panel_simplelist_properties_ending_timing_qlineedit.setProperty('class', 'qlineedit_timings')
    self.subtitles_panel_simplelist_properties_ending_timing_qlineedit.setObjectName('subtitles_panel_simplelist_properties_ending_timing_qlineedit')
    # self.subtitles_panel_simplelist_properties_ending_timing_qlineedit.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Maximum))
    self.subtitles_panel_simplelist_properties_ending_timing_qlineedit.setLayout(QVBoxLayout())
    self.subtitles_panel_simplelist_properties_ending_timing_qlineedit.setAlignment(Qt.AlignRight)
    self.subtitles_panel_simplelist_properties_ending_timing_qlineedit.layout().setContentsMargins(0, 0, 0, 0)
    self.subtitles_panel_simplelist_properties_ending_timing_qlineedit.layout().setSpacing(0)
    self.subtitles_panel_simplelist_properties_ending_timing_qlineedit.layout().addWidget(self.subtitles_panel_simplelist_properties_ending_timing_label, 0, Qt.AlignRight | Qt.AlignTop)
    # self.subtitles_panel_simplelist_properties_ending_timing_qlineedit.textEdited.connect(lambda: subtitles_panel_simplelist_properties_ending_timing_qlineedit_text_edited(self))
    self.subtitles_panel_simplelist_left_panel_subtitleslist_textedit_timings_row.addWidget(self.subtitles_panel_simplelist_properties_ending_timing_qlineedit, 1)

    self.subtitles_panel_simplelist_properties_duration_timing_lock_button.raise_()
    self.subtitles_panel_simplelist_properties_duration_timing_lock_button.setToolTip(_('left_panel_subtitleslist.lock_duration'))
    self.subtitles_panel_simplelist_properties_duration_timing_lock_button.setAccessibleName(_('left_panel_subtitleslist.lock_duration'))
    # Typed times (timing_edited): Enter or leaving the field.
    for which, field in (('start', self.subtitles_panel_simplelist_properties_start_timing_qlineedit),
                         ('duration', self.subtitles_panel_simplelist_properties_duration_timing_qlineedit),
                         ('end', self.subtitles_panel_simplelist_properties_ending_timing_qlineedit)):
        field.editingFinished.connect(lambda which=which: timing_edited(self, which))

    self.left_panel_subtitleslist_bottom_panel.layout().addLayout(self.subtitles_panel_simplelist_left_panel_subtitleslist_textedit_timings_row)

    subtitles_panel_simplelist_qsplitter.setSizes([subtitles_panel_simplelist_qsplitter.height()*.8, subtitles_panel_simplelist_qsplitter.height()*.2])

    left_panel_subtitles_panel.layout().addWidget(subtitles_panel_simplelist_qsplitter)


    self.left_panel_subtitleslist_new_name_dialog = new_speaker_name_dialog(self)


def subtitles_panel_empty_state_button_clicked(self):
    """Add the project's first subtitle at 5s with the configured default
    duration, select it, and refresh the timeline + panel so the empty-state
    UI is replaced by the regular subtitle list."""
    duration = session.CONFIG['default_new_subtitle_duration']
    subtitles.add_subtitle(position=5.0, duration=duration)
    from subtitld.interface import playercontrols
    playercontrols.show_kind(self, cue_kinds.SUBTITLE)
    if session.SUBTITLE.segments:
        session.SUBTITLE.selected = session.SUBTITLE.segments[0]
    self.timeline_widget.update()
    update(self)
    session.set_unsaved()


def align_selected(self):
    """Time the selected subtitle's words against the audio; say so if it
    cannot be done."""
    def done(ok, message):
        if not ok:
            dialog = utils.SimpleDialog(self, title=_('timed_text.align_failed'))
            dialog.content.layout().addWidget(QLabel(str(message)))
            dialog.reject_button.setVisible(False)
            dialog.exec()
    word_alignment.align(self, session.SUBTITLE.selected, on_done=done)


def timed_text_changed(self):
    """The selected subtitle's pieces were typed in, cut, joined or timed."""
    session.set_unsaved(True)
    if session.SUBTITLE.selected:
        # The editor, hidden, keeps its words for the formatting bar to format.
        self.left_panel_subtitleslist_textedit.blockSignals(True)
        subtitle_text_editor.set_text(self.left_panel_subtitleslist_textedit, session.SUBTITLE.selected.text())
        self.left_panel_subtitleslist_textedit.blockSignals(False)
        show_text_or_pieces(self)
        self.subtitles_panel_qlistwidget.viewport().update()
    self.left_panel_subtitleslist_formatting_bar.refresh()
    self.timeline_widget.update()
    self.preview_panel_player.update()


def show_text_or_pieces(self):
    """A subtitle timed piece by piece shows its pieces, which its words are
    typed in, not its text; a video layer, its choices in its place."""
    selected = session.SUBTITLE.selected
    self.left_panel_subtitleslist_textedit.setVisible(
        not (isinstance(selected, dict) and (segments.timed_pieces(selected)
                                             or cue_kinds.kind_of(selected) == cue_kinds.VIDEO)))


def _spelling_answered(self):
    if (session.CONFIG.get('quality_check') or {}).get('enabled', False):
        self.subtitles_panel_qlistwidget.viewport().update()
        timeline_widget = getattr(self, 'timeline_widget', None)
        if timeline_widget is not None:
            timeline_widget.update()


def left_panel_subtitleslist_textedit_changed(self):
    if session.SUBTITLE.selected:
        text = subtitle_text_editor.text(self.left_panel_subtitleslist_textedit)
        if cue_kinds.kind_of(session.SUBTITLE.selected) == cue_kinds.MARK:
            # A mark's text is plain: no formatting.
            text = markup.plain(text)
        if text == session.SUBTITLE.selected.text():
            # Not typed: the spelling's underlines drawn again tell the
            # editor its text changed all the same.
            return
        set_text(session.SUBTITLE.selected, text)
        self.left_panel_subtitleslist_timed_text.refresh()
        show_text_or_pieces(self)
        self.left_panel_subtitleslist_memory_strip.refresh()
        # In a shared project, the others leave this text be while it is typed in.
        collab_service.typing(session.SUBTITLE.selected.get('id'))
        session.set_unsaved(True)
    self.timeline_widget.update()
    self.preview_panel_player.update()


def mark_category_chosen(self):
    """The selected mark goes to the category picked."""
    selected = session.SUBTITLE.selected
    category_id = self.left_panel_subtitleslist_mark_category.currentData()
    if not isinstance(selected, dict) or cue_kinds.kind_of(selected) != cue_kinds.MARK or not category_id \
            or selected.get('category') == category_id:
        return
    history.history_append()
    selected['category'] = category_id
    session.CONFIG.setdefault('marks', {})['last_category'] = category_id
    session.set_unsaved(True)
    self.subtitles_panel_qlistwidget.update_content()
    self.timeline_widget.update()


def title_changed(self, slots=True):
    """The selected title's theme, settings or slots changed: drawn again
    (and its slots' fields, when what it shows of them may have)."""
    session.set_unsaved(True)
    if slots:
        self.left_panel_subtitleslist_title_slots.refresh()
    self.timeline_widget.update()
    self.preview_panel_player.update()


def show_timing(self):
    """The selected cue's start, duration and end in their fields."""
    cue = session.SUBTITLE.selected
    if not isinstance(cue, dict):
        return
    self.subtitles_panel_simplelist_properties_start_timing_qlineedit.setText(modules_utils.get_timeline_time_str(cue['start'], ms=True))
    self.subtitles_panel_simplelist_properties_duration_timing_qlineedit.setText(modules_utils.get_timeline_time_str((cue['end'] - cue['start']), ms=True))
    self.subtitles_panel_simplelist_properties_ending_timing_qlineedit.setText(modules_utils.get_timeline_time_str(cue['end'], ms=True))


def new_times(start, end, which, value, keep_duration):
    """The (start, end) a cue takes when `which` ('start', 'duration' or
    'end') is typed as `value` seconds; None when that is no cue's.
    A start keeps the end, or with `keep_duration` the length (the cue
    moves); an end keeps the start, or with `keep_duration` the length;
    a duration moves the end."""
    duration = end - start
    if which == 'start':
        found = (value, value + duration) if keep_duration else (value, end)
    elif which == 'duration':
        found = (start, start + value)
    else:
        found = (value - duration, value) if keep_duration else (start, value)
    found = (round(found[0], 3), round(found[1], 3))
    if found[0] < 0 or found[1] - found[0] < 0.001:
        return None
    return found


def timing_edited(self, which):
    """A start, duration or end typed in its field and let go: the selected
    cue takes it as one undo step, as a drag on the timeline does. What is
    not a time, or not a cue's, gives the field back its value."""
    cue = session.SUBTITLE.selected
    fields = {'start': self.subtitles_panel_simplelist_properties_start_timing_qlineedit,
              'duration': self.subtitles_panel_simplelist_properties_duration_timing_qlineedit,
              'end': self.subtitles_panel_simplelist_properties_ending_timing_qlineedit}
    if not isinstance(cue, dict) or fields[which].isReadOnly():
        return
    value = modules_utils.parse_timeline_time_str(fields[which].text())
    found = None
    if value is not None and not cue.get('locked'):
        keep = self.subtitles_panel_simplelist_properties_duration_timing_lock_button.isChecked()
        found = new_times(cue['start'], cue['end'], which, value, keep)
    if found is None or found == (round(cue['start'], 3), round(cue['end'], 3)):
        show_timing(self)
        return
    start, end = found
    history.history_append(session.SUBTITLE.segments)
    if round(end - start, 3) == round(cue['end'] - cue['start'], 3):
        subtitles.move_subtitle(selected_subtitle=cue, absolute_time=start, record=False)
        cue['end'] = end
    else:
        if start != round(cue['start'], 3):
            subtitles.move_start_subtitle(selected_subtitle=cue, absolute_time=start, record=False)
        if end != round(cue['end'], 3):
            subtitles.move_end_subtitle(selected_subtitle=cue, absolute_time=end, record=False)
    # The list is in start order (subtitles._insert); a cue typed past
    # another takes its place.
    starts = [item['start'] for item in session.SUBTITLE.segments]
    if starts != sorted(starts):
        session.SUBTITLE.segments.sort(key=lambda item: item['start'])
    session.set_unsaved(True)
    update(self)
    self.subtitles_panel_qlistwidget.update_content()
    self.timeline_widget._apply_geometry()
    self.timeline_widget.update()
    _update_preview(self)


def brings_playhead(cue):
    """Whether selecting `cue` while paused brings the playhead into it, when
    it is outside: a subtitle, mark or title does, so its text shows; a video
    element leaves the playhead where it is."""
    return cue_kinds.kind_of(cue) != cue_kinds.VIDEO


def video_layer_changed(self, panel=False):
    """The selected video layer's layer, effect or region changed."""
    session.set_unsaved(True)
    if panel:
        self.left_panel_subtitleslist_video_layer_panel.refresh()
    self.subtitles_panel_qlistwidget.update_content()
    self.timeline_widget._apply_geometry()
    self.timeline_widget.update()
    _update_preview(self)


def _update_preview(self):
    item = getattr(getattr(self, 'preview_panel_player', None), '_graphics_video_item', None)
    if item is not None:
        item.update()


def show_kind_controls(self):
    """What the editor offers for the kind of cue selected: a subtitle its
    formatting, speaker and dub; a mark (plain text) its category; a
    title what its theme lets it change (left_panel_title)."""
    selected = session.SUBTITLE.selected
    kind = cue_kinds.kind_of(selected) if isinstance(selected, dict) else cue_kinds.SUBTITLE
    is_subtitle = kind == cue_kinds.SUBTITLE
    # Marks and titles have no formatting; their choices take the line's right.
    self.left_panel_subtitleslist_formatting_bar.setVisible(is_subtitle)
    self.left_panel_subtitleslist_formatting_row.more.setToolTip(_('subtitles_panel_widget_qlistwidget.formatting'))
    self.left_panel_subtitleslist_formatting_row.more.setAccessibleName(_('subtitles_panel_widget_qlistwidget.formatting'))
    if is_subtitle:
        self.left_panel_subtitleslist_formatting_row.relayout()
    else:
        self.left_panel_subtitleslist_formatting_row.more.hide()
    self.left_panel_subtitleslist_speaker_selector.setVisible(is_subtitle)
    self.left_panel_subtitleslist_subtitle_theme.setVisible(is_subtitle)
    if is_subtitle:
        refresh_subtitle_theme(self)
    self.left_panel_subtitleslist_title_panel.setVisible(kind == cue_kinds.TITLE)
    self.left_panel_subtitleslist_title_panel.settings_button.setVisible(kind == cue_kinds.TITLE)
    self.left_panel_subtitleslist_title_panel.design_button.setVisible(kind == cue_kinds.TITLE)
    if kind == cue_kinds.TITLE:
        self.left_panel_subtitleslist_title_panel.refresh()
        self.left_panel_subtitleslist_title_slots.refresh()
    else:
        self.left_panel_subtitleslist_title_slots.setVisible(False)
    combo = self.left_panel_subtitleslist_mark_category
    self.left_panel_subtitleslist_mark_category_selector.setVisible(kind == cue_kinds.MARK)
    self.left_panel_subtitleslist_mark_category_selector.setLabel(_('timeline.mark_category'))
    if kind == cue_kinds.MARK:
        combo.blockSignals(True)
        combo.clear()
        known = cue_kinds.categories()
        for category_id in known:
            combo.addItem(_color_swatch(cue_kinds.category(category_id)['color']),
                          cue_kinds.display_name(category_id, _), category_id)
        current = selected.get('category') or cue_kinds.DEFAULT_CATEGORY
        if current not in known:
            # A category this computer does not know: shown as the project has it.
            combo.addItem(_color_swatch(cue_kinds.category(current)['color']), cue_kinds.display_name(current, _), current)
        combo.setCurrentIndex(combo.findData(current))
        combo.blockSignals(False)
        self.left_panel_subtitleslist_mark_category_selector.fit()
    self.left_panel_subtitleslist_video_layer_panel.setVisible(kind == cue_kinds.VIDEO)
    if kind == cue_kinds.VIDEO:
        self.left_panel_subtitleslist_video_layer_panel.refresh()
    show_text_or_pieces(self)
    # The region of a video layer selected (or no longer) on the picture.
    _update_preview(self)
    if not is_subtitle:
        self.left_panel_subtitleslist_regenerate_dub_button.setVisible(False)
        self.properties_information.setVisible(False)


def refresh_subtitle_theme(self):
    """The selected subtitle's theme: the project's (the first item), or
    one of its own."""
    from subtitld.interface.subtitle_style_panel import style_name
    from subtitld.modules import subtitle_styles
    selector = self.left_panel_subtitleslist_subtitle_theme
    selector.setLabel(_('subtitles_panel_widget_qlistwidget.theme'))
    combo = selector.combobox
    combo.blockSignals(True)
    combo.clear()
    styles = subtitle_styles.available()
    combo.addItem(_('subtitles_panel_widget_qlistwidget.project_theme').format(name=style_name(subtitle_styles.get())), '')
    for style in styles.values():
        combo.addItem(style_name(style), style.id)
    selected = session.SUBTITLE.selected
    own = selected.get('theme') if isinstance(selected, dict) else None
    combo.setCurrentIndex(max(0, combo.findData(own if own in styles else '')))
    combo.blockSignals(False)
    selector.fit()


def subtitle_theme_chosen(self):
    """The selected subtitle drawn with the theme picked: its own, or the
    project's again."""
    selected = session.SUBTITLE.selected
    if not isinstance(selected, dict) or not cue_kinds.is_subtitle(selected):
        return
    theme_id = self.left_panel_subtitleslist_subtitle_theme.combobox.currentData() or None
    if (selected.get('theme') or None) == theme_id:
        return
    history.history_append()
    if theme_id:
        selected['theme'] = theme_id
    else:
        selected.pop('theme', None)
    session.set_unsaved(True)
    self.preview_panel_player.update()


def _color_swatch(color):
    from PySide6.QtGui import QIcon
    pixmap = QPixmap(12, 12)
    pixmap.fill(QColor(color))
    return QIcon(pixmap)


def refresh_animation_notice(self):
    """Say so when the selected cue is shorter than its theme's animation."""
    from subtitld.modules import themes
    selected = session.SUBTITLE.selected
    needed = themes.too_short(selected) if isinstance(selected, dict) else None
    notice = self.left_panel_subtitleslist_animation_notice
    notice.setVisible(needed is not None)
    if needed is not None:
        notice.setText(_('subtitles_panel_widget_qlistwidget.animation_too_short').format(seconds=f'{needed:g}'))


def refresh_lock(self):
    """In a shared project, a subtitle someone else is typing in can't be typed in here until they stop; and
    a reviewer or a viewer doesn't change text at all (collab_state.role)."""
    from subtitld.modules import collab_state
    selected = session.SUBTITLE.selected
    holder = collab_service.locked_by(selected.get('id')) if isinstance(selected, dict) else None
    role = collab_state.role()
    barred = not collab_state.may('edit')
    self.left_panel_subtitleslist_textedit.setReadOnly(bool(holder) or barred)
    self.left_panel_subtitleslist_translation_textedit.setReadOnly(barred)
    self.left_panel_subtitleslist_formatting_bar.setEnabled(not holder and not barred)
    self.left_panel_subtitleslist_timed_text.setEnabled(not holder and not barred)
    # Times: not for a reviewer or a viewer, nor for a locked cue.
    fixed = barred or bool(isinstance(selected, dict) and selected.get('locked'))
    for field in (self.subtitles_panel_simplelist_properties_start_timing_qlineedit,
                  self.subtitles_panel_simplelist_properties_duration_timing_qlineedit,
                  self.subtitles_panel_simplelist_properties_ending_timing_qlineedit):
        field.setReadOnly(fixed)
    self.left_panel_subtitleslist_locked_notice.setVisible(bool(holder) or barred)
    if holder:
        self.left_panel_subtitleslist_locked_notice.setText(_('collab.typing_here').format(handle=holder.get('handle', '')))
    elif barred:
        self.left_panel_subtitleslist_locked_notice.setText(_(f'collab.role_note.{role}'))


def _translation_inserter(self):
    """What puts a glossary term's translation where the translation's
    cursor is, as one undo step; `.can()` whether it can now."""
    def insert(text):
        if not insert.can():
            return
        box = self.left_panel_subtitleslist_translation_textedit
        history.history_append()
        cursor = box.textCursor()
        cursor.beginEditBlock()
        cursor.insertText(text)
        cursor.endEditBlock()
        box.setFocus()

    def can():
        box = self.left_panel_subtitleslist_translation_textedit
        return bool(session.SUBTITLE.selected) and box.isVisible() and not box.isReadOnly()

    insert.can = can
    return insert


def left_panel_subtitleslist_translation_textedit_changed(self):
    if session.SUBTITLE.selected:
        if not 'translations' in session.SUBTITLE.selected:
            session.SUBTITLE.selected['translations'] = {}
        target = session.CONFIG['translation'].get('engine_options', {}).get('target_language', 'en-us')
        if session.SUBTITLE.selected['translations'].get(target, '') == self.left_panel_subtitleslist_translation_textedit.toPlainText():
            # Not typed: the spelling's underlines drawn again.
            return
        session.SUBTITLE.selected['translations'][session.CONFIG['translation'].get('engine_options', {}).get('target_language', 'en-us')] = self.left_panel_subtitleslist_translation_textedit.toPlainText()
        session.set_unsaved(True)
    self.timeline_widget.update()
    self.preview_panel_player.update()


def reconcile_visibility(self):
    """Put the panel's state-dependent widgets into their settled
    configuration. Cheap — pure visibility, no content work.

    Split out of `update()` so `left_panel.show()` can run it *before*
    starting the slide-in. `update()` itself is deferred until the animation
    finishes (its layout invalidation would otherwise override the
    animation's position — see the comment there), which used to mean the
    panel slid in wearing its build-time defaults: the "no subtitles yet"
    empty state on top of a populated list, plus the editor and properties
    panels for a selection that does not exist. A second later `update()`
    corrected all four at once and the panel visibly reflowed. Deciding
    visibility up front means what slides in is already what settles.
    """
    has_segments = bool(session.SUBTITLE.segments)
    has_selection = bool(session.SUBTITLE.selected)
    self.subtitles_panel_empty_state.setVisible(not has_segments)
    self.subtitles_panel_simplelist_qsplitter.setVisible(has_segments)
    self.left_panel_subtitleslist_bottom_panel.setVisible(has_selection)
    self.properties_information.setVisible(
        has_selection and session.CONFIG.get('quality_check', {}).get('show_statistics', False)
        and cue_kinds.is_subtitle(session.SUBTITLE.selected))


def update(self):
    self.subtitles_panel_qlistwidget.update_content()

    reconcile_visibility(self)
    # The subtitles' or the translation's language may have changed.
    spelling_highlighter.refresh()

    if session.SUBTITLE.selected is None:
        self.subtitles_panel_qlistwidget.clearSelection()
    else:
        # Block textChanged while we sync the editor to the model — otherwise
        # the textedit_changed handler fires and would (a) mark the document
        # unsaved on a no-op refresh and (b) overwrite `selected['text']`
        # with the same value but at the wrong moment in flow.
        self.left_panel_subtitleslist_textedit.blockSignals(True)
        subtitle_text_editor.set_text(self.left_panel_subtitleslist_textedit, session.SUBTITLE.selected.text())
        self.left_panel_subtitleslist_textedit.blockSignals(False)
        self.left_panel_subtitleslist_formatting_bar.refresh()
        self.left_panel_subtitleslist_timed_text.refresh()
        show_text_or_pieces(self)

        # A video layer has no translation: its panel has the box's room.
        self.left_panel_subtitleslist_translation_textedit.setVisible(
            session.CONFIG['translation'].get('engine_options', {}).get('show_translations', False)
            and cue_kinds.kind_of(session.SUBTITLE.selected) != cue_kinds.VIDEO)
        self.left_panel_subtitleslist_translation_textedit.blockSignals(True)
        self.left_panel_subtitleslist_translation_textedit.setPlainText(session.SUBTITLE.selected.get('translations', {}).get(session.CONFIG['translation'].get('engine_options', {}).get('target_language', 'en-us'), ''))
        self.left_panel_subtitleslist_translation_textedit.blockSignals(False)
        self.left_panel_subtitleslist_memory_strip.refresh()

        # setAlignment edits the document, so it emits textChanged as well:
        # unblocked, it would write the text back, add an empty translation
        # and mark the project unsaved just for selecting a subtitle.
        qalignment = TEXT_ALIGNMENTS[session.CONFIG['default_values'].get('subtitle_alignment', 'left')]
        for textedit in (self.left_panel_subtitleslist_textedit, self.left_panel_subtitleslist_translation_textedit):
            textedit.blockSignals(True)
            textedit.setAlignment(qalignment)
            textedit.blockSignals(False)

        if self.preview_panel_player.is_paused() and brings_playhead(session.SUBTITLE.selected):
            position = session.SUBTITLE.position or 0
            outside = position > session.SUBTITLE.selected['end'] or position < session.SUBTITLE.selected['start']
            if outside:
                position = session.SUBTITLE.selected['start'] + ((session.SUBTITLE.selected['end'] - session.SUBTITLE.selected['start']) / 2)
            # The seek starts the repeat over, so the new stretch comes after it.
            self.preview_panel_player.set_position(position, keep_repeat=not outside)
            if outside and session.CONFIG.get('repeat_activated', False):
                duration = session.CONFIG.get('playback_repeat_duration', 10.0)
                times = session.CONFIG.get('playback_repeat_times', 1)
                session.REPEAT_DURATION_BUFFER = [[position, position + duration] for _ in range(times)]
        
        self.left_panel_subtitleslist_speaker_selector.set_current_speaker(session.SUBTITLE.selected.get('speaker', 'A'))

        dubbing_enabled = bool(session.CONFIG.get('dubbing', {}).get('enabled', False))
        has_dub = bool(session.SUBTITLE.selected.get('dubbing'))
        self.left_panel_subtitleslist_regenerate_dub_button.setVisible(dubbing_enabled and has_dub)
        show_kind_controls(self)

        show_timing(self)
        refresh_animation_notice(self)
                
        show_statistics = session.CONFIG.get('quality_check', {}).get('show_statistics', False) \
            and cue_kinds.is_subtitle(session.SUBTITLE.selected)
        quality_check_enabled = session.CONFIG.get('quality_check', {}).get('enabled', False)

        if show_statistics:
            sel = session.SUBTITLE.selected
            duration = sel['end'] - sel['start']
            # Counted as the text reads, without its formatting tags.
            sel_text = markup.plain(text_of(sel))
            n_words = len(sel_text.replace('\n', ' ').split(' '))
            n_char = len(sel_text.replace('\n', '').replace(' ', ''))

            self.properties_information_word_counter.setText(str(n_words))
            self.properties_information_wpm.setText(str(int(n_words / (duration / 60))) if duration > 0 else '0')
            self.properties_information_character_counter.setText(str(n_char))
            self.properties_information_cps.setText(str(int(n_char / duration)) if duration > 0 else '0')
            self.properties_information_sub_duration.setText(str(round(duration, 3)))
            self.properties_information_number_of_lines.setText(str(int(len(sel_text.split('\n')))))
            self.properties_information_cpl.setText(str(int(n_char / len(sel_text.split('\n')))) if len(sel_text.split('\n')) > 0 else '0')

            stat_badges = (
                self.properties_information_word_counter,
                self.properties_information_wpm,
                self.properties_information_character_counter,
                self.properties_information_cps,
                self.properties_information_sub_duration,
                self.properties_information_number_of_lines,
                self.properties_information_cpl,
            )

            if quality_check_enabled:
                issues = quality_check.stats_failed(sel)

                ok_solid = theme.css('#5a55d43f')
                ok_soft = theme.css('#3355d43f')
                bad_solid = theme.css('#a09e1a1a')
                bad_soft = theme.css('#7a9e1a1a')
                badge_text = theme.css('#ffffff')

                self.properties_information_word_counter.setStyleSheet('QLabel#properties_information_word_counter { background-color: ' + (ok_solid if 'wpm' not in issues else bad_solid) + '; color: ' + badge_text + '; }')
                self.properties_information_wpm.setStyleSheet('QLabel#properties_information_wpm { background-color: ' + (ok_soft if 'wpm' not in issues else bad_soft) + '; color: ' + badge_text + '; }')
                self.properties_information_character_counter.setStyleSheet('QLabel#properties_information_character_counter { background-color: ' + (ok_solid if 'cps' not in issues else bad_solid) + '; color: ' + badge_text + '; }')
                self.properties_information_cps.setStyleSheet('QLabel#properties_information_cps { background-color: ' + (ok_soft if 'cps' not in issues else bad_soft) + '; color: ' + badge_text + '; }')
                self.properties_information_sub_duration.setStyleSheet('QLabel#properties_information_sub_duration { background-color: ' + (ok_solid if 'duration' not in issues else bad_solid) + '; color: ' + badge_text + '; }')
                self.properties_information_number_of_lines.setStyleSheet('QLabel#properties_information_number_of_lines { background-color: ' + (ok_solid if 'number_of_lines' not in issues else bad_solid) + '; color: ' + badge_text + '; }')
                self.properties_information_cpl.setStyleSheet('QLabel#properties_information_cpl { background-color: ' + (ok_soft if 'cpl' not in issues else bad_soft) + '; color: ' + badge_text + '; }')

                # What the badges in red are about, in words.
                reasons = [quality_check.message(issue) for issue in quality_check.issues_for(sel)
                           if issue.stat and not issue.track]
                self.properties_information.setToolTip('\n'.join(reasons))
            else:
                for badge in stat_badges:
                    badge.setStyleSheet('')
                    badge.style().unpolish(badge)
                    badge.style().polish(badge)
                    badge.update()
                self.properties_information.setToolTip('')

            # self.properties_information_reason.setVisible(bool(reasons))
            # self.properties_information_reason.setText('\n'.join(reasons))

            # self.properties_information_issues.setVisible(bool(issues))
            # self.properties_information_issues.setText('\n'.join(issues))

    # def update_properties_widget(self):
    # """Function to update properties panel widgets"""
    #  update(self)
    # self.subtitles_panel_simplelist_properties.setVisible(bool(session.SUBTITLE.selected))
    

    # if not self.left_panel_subtitleslist_textedit.hasFocus():
    #     self.left_panel_subtitleslist_textedit.setText(text)
    # self.properties_information_stats.setVisible(bool(session.SUBTITLE.selected) and session.CONFIG.get('quality_check', {}).get('show_statistics', False))

    # Selection drives the per-subtitle dubbing controls; refresh the
    # dubbing panel so its voice/rate/pitch reflect the new selection.
    # Imported lazily to avoid the circular import (dubbing → subtitleslist).
    if hasattr(self, 'global_panel_dubbing_tabwidget'):
        from subtitld.interface import left_panel_dubbing
        left_panel_dubbing.update(self)

    # Mirror the subtitle's speaker as a visual selection in the speakers
    # panel — gives a quick "which speaker said this?" hint without forcing
    # the user to switch panels.
    if hasattr(self, 'left_panel_speakers_list'):
        from subtitld.interface import left_panel_speakers
        left_panel_speakers.highlight_speaker_for_selection(self)
    refresh_lock(self)


def show(self):
    update(self)


def hide(self):
    pass


def _changed(self, selection):
    if session.SUBTITLE.selected:
        history.history_append()
        session.SUBTITLE.selected['speaker'] = self.left_panel_subtitleslist_speaker_selector.currentText()
        session.set_unsaved(True)


def regenerate_dub_for_selected(self):
    """Regenerate the dub for the currently-selected subtitle, re-rolling
    the *existing take* with its own engine/voice/rate/pitch — not whatever
    the dubbing-panel combobox currently points at. Only meaningful when
    the subtitle already has a dub take; the button is only visible in
    that case.

    The latest clip is the source of truth: `dubbing[0].engine` picks the
    provider, `dubbing[0].voice/rate/pitch` populate the request. Falls
    back to per-subtitle / speaker / panel-currently-selected settings
    only when the clip is missing fields (legacy projects), or when the
    add-on that produced the clip is no longer installed."""
    import secrets
    selected = session.SUBTITLE.selected
    if not selected or not selected.get('dubbing'):
        return

    from subtitld.modules import addons
    from subtitld.modules import clone_ref
    from subtitld.modules.addons.provider import TASK_TTS_SYNTHESIZE
    from subtitld.interface.left_panel_dubbing import _project_tts_language, _resolve_voice_speaker, _stable_seed_for_speaker, _voices_clone_first

    speaker_name = selected.get('speaker', 'A')
    speaker_dubbing = session.SPEAKERS.get(speaker_name, {}).get('dubbing', {})
    overrides = selected.get('dubbing_options', {})
    last_dub = (selected.get('dubbing') or [{}])[0]

    # Engine: prefer the existing clip's recorded engine so "regenerate"
    # is faithful to the take it replaces. Fall back to the dubbing-panel
    # selection (and then edge-tts) only when that engine has been
    # uninstalled — without this, a project saved with qwen3-tts and
    # opened on a machine without the addon would silently fail.
    manager = addons.get_manager()
    available = manager.providers_for_task(TASK_TTS_SYNTHESIZE)
    available_by_id = {p.id: p for p in available}

    last_engine = last_dub.get('engine', '')
    # `dubbing_options.engine` is pinned by the speaker-panel batch
    # generators (see _GenericTTSSpeakerPanel / _EdgeTTSSpeakerPanel
    # `generate_all_speeches_button_clicked`) so a partial-failure recovery
    # picks the right provider even on subtitles whose first generation
    # attempt never produced a dub.
    override_engine = overrides.get('engine', '')
    panel_engine = session.CONFIG.get('dubbing', {}).get('selected_engine', 'edge-tts')
    provider = (available_by_id.get(last_engine)
                or available_by_id.get(override_engine)
                or available_by_id.get(panel_engine)
                or available_by_id.get('edge-tts'))
    if provider is None:
        return

    # Voice: clip wins, but only if it belongs to the resolved provider
    # (i.e. we didn't have to fall back because the original engine is
    # gone — in that case the saved voice id is meaningless). Then
    # per-subtitle override / speaker default, again gated on the provider
    # match. Final fallback is the provider's first voice (clone-first).
    voice_id = ''
    if last_dub.get('engine') == provider.id:
        voice_id = (last_dub.get('voice', '')
                    or overrides.get('voice', '')
                    or speaker_dubbing.get('voice', ''))
    if not voice_id:
        provider_voices = _voices_clone_first(provider.list_voices())
        if provider_voices:
            voice_id = provider_voices[0].get('id', '')
    if not voice_id:
        # Provider has no voices at all — bail rather than dispatch a
        # request the addon will reject. Unlock the subtitle so the UI
        # doesn't get stuck.
        selected['locked'] = False
        self.timeline_widget.update()
        return

    # Rate / pitch: clip's recorded values first (whether or not the
    # engine matches — these are scalar parameters, not engine-specific
    # tokens). Then per-subtitle override, speaker default, and finally 0.
    # A fitted take's `rate` is the fit's stretch, not the take's own rate:
    # read that from the un-fitted original kept behind it, and have the new
    # take stretched by the same fit instead of fitted to the subtitle again.
    rate_source = last_dub
    fit_rate = None
    if last_dub.get('fitted'):
        fit_rate = int(last_dub.get('rate', 0) or 0)
        original_uid = str(last_dub.get('uid', '')).removesuffix('_fit')
        rate_source = next((dub for dub in selected['dubbing'][1:]
                            if isinstance(dub, dict) and not dub.get('fitted')
                            and dub.get('uid') == original_uid), {})
    rate = rate_source.get('rate',
                           overrides.get('rate',
                                         speaker_dubbing.get('rate', 0)))
    pitch = last_dub.get('pitch',
                          overrides.get('pitch',
                                        speaker_dubbing.get('pitch', 0)))

    selected['locked'] = True
    request = {
        'uid': secrets.token_hex(4),
        'text': text_of(selected),
        'speaker': speaker_name,
        'start': selected['start'],
        'end': selected['end'],
        'voice': voice_id,
        # Multilingual providers (Coqui XTTS, Qwen3-TTS) need the
        # project language to drive the model's text-frontend. Edge
        # ignores it (voice already encodes language). Language is a
        # project-level setting, not stored per-clip — pull from the
        # project regardless of which engine produced the original.
        'language': _project_tts_language(),
        'rate': rate,
        'pitch': pitch,
        # The speaker's seed, as the dubbing panel sends it: regenerating a
        # line here must not change the speaker's voice.
        'seed': _stable_seed_for_speaker(speaker_name),
    }
    if fit_rate is not None:
        request['fit_rate'] = fit_rate
    # The speaker inside a multi-speaker voice: the take's, so regenerating
    # keeps the same speaker; then the line's and the speaker's choices.
    voice_speaker = _resolve_voice_speaker(provider, voice_id, last_dub, overrides, speaker_dubbing)
    if voice_speaker:
        request['voice_speaker'] = voice_speaker
    # Clone voices (xtts-clone, qwen3-clone, f5-clone) need a reference
    # WAV — auto-extract from the speaker's source audio. Mirrors the
    # dubbing-panel behaviour at `generate_speech_button_clicked`.
    # Also forward `voice_ref_text` (the subtitle text on those spans):
    # without it, the clone-capable engines fall back to "x-vector only"
    # mode and bleed their training-set accent into the output (most
    # noticeably an English accent on Portuguese / Italian / Spanish
    # clones with the qwen3 model).
    def send():
        if needs_ref:
            ref_path, ref_text = clone_ref.extract_speaker_reference_with_text(speaker_name, max_seconds)
            if ref_path:
                request['voice_ref_audio'] = ref_path
                # `skip_ref_text` per-addon opt-out — same gate as the two
                # call sites in `left_panel_dubbing.py`. Keep these three
                # paths byte-for-byte aligned: a divergence here means the
                # user's Configure setting only applies to *some* of the
                # buttons they click, which would be a confusing bug.
                if ref_text and not clone_ref.should_skip_ref_text(provider.id):
                    request['voice_ref_text'] = ref_text
        from subtitld.interface import playercontrols
        playercontrols.show_kind(self, cue_kinds.AUDIO_CLIP)
        provider.generate_speeches([request])
        self.timeline_widget.update()

    needs_ref = clone_ref.voice_id_requires_ref_audio(provider, voice_id)
    # The longest reference the voice takes, when it takes less than usual.
    max_seconds = clone_ref.ref_max_seconds(provider, voice_id) if needs_ref else None
    # The reference's words may have to be heard first (`clone_ref.when_ready`).
    if needs_ref:
        clone_ref.when_ready(speaker_name, send, max_seconds)
    else:
        send()


def on_clicked(self):
    new_name = None
    if self.left_panel_speakers_new_name_dialog.exec() == QDialog.Accepted:
        new_name = self.left_panel_speakers_new_name_dialog.name
        history.history_append()
        session.SUBTITLE.selected['speaker'] = new_name
        session.SPEAKERS[new_name] = {}
        session.set_unsaved(True)
        self.left_panel_subtitleslist_speaker_selector.update_list(self)
        update(self)


def translate(self):
    self.subtitles_panel_simplelist_properties_start_timing_label.setText(_('left_panel_subtitleslist.start'))
    self.subtitles_panel_simplelist_properties_duration_timing_label.setText(_('left_panel_subtitleslist.duration'))
    self.subtitles_panel_simplelist_properties_ending_timing_label.setText(_('left_panel_subtitleslist.end'))
    self.left_panel_subtitleslist_speaker_selector.label.setText(_('left_panel_subtitleslist.speaker'))
    self.subtitles_panel_simplelist_properties_duration_timing_lock_button.setToolTip(_('left_panel_subtitleslist.lock_duration'))
    self.subtitles_panel_simplelist_properties_duration_timing_lock_button.setAccessibleName(_('left_panel_subtitleslist.lock_duration'))
    self.left_panel_subtitleslist_formatting_bar.retranslate()
    self.left_panel_subtitleslist_timed_text.retranslate()
    self.left_panel_subtitleslist_video_layer_panel.retranslate()
    self.left_panel_subtitleslist_regenerate_dub_button.setToolTip(_('left_panel_subtitleslist.regenerate_dub_tooltip'))
    self.subtitles_panel_empty_state_label.setText(_('left_panel_subtitleslist.empty_state_label'))
    self.subtitles_panel_empty_state_button.setToolTip(_('left_panel_subtitleslist.empty_state_button'))

    self.left_panel_subtitleslist_new_name_dialog.set_title(_('subtitles_panel_widget_speakers.new_speaker'))
    self.left_panel_subtitleslist_new_name_dialog.input_label.setText(_('subtitles_panel_widget_speakers.enter_speaker_name'))
    self.left_panel_subtitleslist_new_name_dialog.retranslate()


class SpeakerSelector(QWidget):
    def __init__(self, parent=None):
        super(SpeakerSelector, self).__init__(parent)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed))
        # Slanted, as tall as the editor's other choices beside it (editor_selector).
        self.setFixedHeight(editor_selector.HEIGHT)
        self.setLayout(QHBoxLayout())
        self.layout().setContentsMargins(editor_selector.INSET, 0, 0, 0)
        self.layout().setSpacing(0)

        self.left_container = QVBoxLayout()
        self.left_container.setContentsMargins(0, 0, 0, 0)
        self.left_container.setSpacing(0)
        
        self.top_line = QHBoxLayout()
        self.top_line.setContentsMargins(0, 0, 0, 0)
        self.top_line.setSpacing(0)

        self.label = QLabel()
        self.label.setObjectName('label')
        self.label.setProperty('class', 'properties_timing_labels')
        self.label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.label.setFixedHeight(editor_selector.LABEL_HEIGHT)
        self.label.setSizePolicy(QSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed))
        self.top_line.addWidget(self.label, 1)

        self.add_button = QPushButton()
        self.add_button.setObjectName('add_button')
        self.add_button.setFixedSize(20, 14)
        self.add_button.setIcon(theme.icon('plus_icon.svg'))
        self.add_button.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Maximum))
        self.add_button.clicked.connect(lambda: self.add_button_clicked())
        # self.add_button.opacity = QGraphicsOpacityEffect()
        # self.add_button.setGraphicsEffect(self.add_button.opacity)
        # self.add_button.opacity.setOpacity(0)   
        self.top_line.addWidget(self.add_button, 0, Qt.AlignRight | Qt.AlignTop)

        self.left_container.layout().addLayout(self.top_line)

        class SelectorButton(QWidget):
            clicked = Signal()
            def __init__(widget, parent=None):
                super().__init__(parent)
                widget.setObjectName('speaker_selector_button')
                widget.setAttribute(Qt.WA_StyledBackground, True)
                widget.setSizePolicy(QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum))
                widget.setLayout(QHBoxLayout())
                widget.layout().setContentsMargins(0, 0, 2, 0)
                widget.layout().setSpacing(0)

            def mouseReleaseEvent(widget, event):
                if event.button() == Qt.LeftButton:
                    widget.clicked.emit()
                    return
                return super().mouseReleaseEvent(event)

        self.selector_button = SelectorButton()
        self.selector_button.clicked.connect(lambda: self.selector_button_clicked())

        self.selector_button_label = QLabel()
        self.selector_button_label.setObjectName('selector_button_label')
        self.selector_button_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.selector_button_label.setSizePolicy(QSizePolicy(QSizePolicy.Minimum, QSizePolicy.Minimum))
        self.selector_button.layout().addWidget(self.selector_button_label, 1, Qt.AlignLeft | Qt.AlignVCenter)

        self.selector_button_icon = QLabel()
        self.selector_button_icon.setObjectName('selector_button_icon')
        self.selector_button_icon.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
        self.selector_button_icon.setPixmap(theme.pixmap('combobox_down_arrow.svg', 16, 16))
        theme.notifier.changed.connect(self._look_changed)
        self.selector_button.layout().addWidget(self.selector_button_icon, 0)

        self.left_container.layout().addWidget(self.selector_button, 1)

        self.layout().addLayout(self.left_container, 1)

        # class SquareLabel(QLabel):
        #     def __init__(self, *args, **kwargs):
        #         super().__init__(*args, **kwargs)
        #         self.setScaledContents(True)
        #         self.setSizePolicy(QSizePolicy(QSizePolicy.Minimum, QSizePolicy.Minimum))

        #     def sizeHint(self):
        #         size = super().sizeHint()
        #         size.setWidth(size.height())
        #         return size

        #     def resizeEvent(self, event):
        #         size = event.size().height()
        #         self.setFixedSize(size, size)
        #         super().resizeEvent(event)

        self.image = QLabel()
        self.image.setObjectName('speaker_selector_image')
        self.image.setFixedSize(36, 36)
        self.image.setScaledContents(True)
        self.image.setSizePolicy(QSizePolicy(QSizePolicy.Minimum, QSizePolicy.Minimum))
        self.layout().addWidget(self.image, 0)

        class list(QWidget):
            def __init__(widget, parent=None):
                super().__init__(parent)
                widget.setObjectName('speaker_selector_list')
                widget.setWindowFlags(Qt.Popup | Qt.FramelessWindowHint)
                widget.setAttribute(Qt.WA_TranslucentBackground)
                widget.setAttribute(Qt.WA_StyledBackground, True)
                # widget.setAttribute(Qt.WA_TransparentForMouseEvents, True)
                # widget.setFocusPolicy(Qt.NoFocus)
                widget.setLayout(QVBoxLayout())
                widget.layout().setContentsMargins(0, 0, 0, 0)
                widget.layout().setSpacing(0)

                widget.list_widget = QListWidget()
                widget.list_widget.setObjectName('speaker_selector_list_widget')
                widget.list_widget.setFocusPolicy(Qt.NoFocus)
                widget.list_widget.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
                widget.list_widget.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
                widget.list_widget.setSizeAdjustPolicy(QAbstractScrollArea.AdjustToContents)
                widget.list_widget.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
                widget.list_widget.setMaximumHeight(400)
                widget.list_widget.itemClicked.connect(lambda item: widget.parent().speaker_selected(item))
                widget.layout().addWidget(widget.list_widget)
                
            def set_position(widget, point):
                widget.adjustSize()
                
                x = point.x() - (widget.width() / 2)
                if x < 0:
                    x = 0
                elif x + widget.width() > widget.window().screen().geometry().width():
                    x = widget.window().screen().geometry().width() - widget.width()

                widget.move(int(x), point.y() + 20)

            def showEvent(widget, event):
                widget.list_widget.clear()
                widget.list_widget.setMinimumWidth(widget.parent().width())
                for speaker_name, speaker_data in session.SPEAKERS.items():
                    item = QListWidgetItem()
                    wdg = QWidget()
                    wdg.setLayout(QHBoxLayout())
                    wdg.layout().setContentsMargins(6, 0, 0, 0)
                    wdg.layout().setSpacing(5)
                    wdg.setProperty('speaker_name', speaker_name)
                    label = QLabel(speaker_name)
                    label.setObjectName('speaker_selector_list_item_label')
                    label.setSizePolicy(QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum))
                    wdg.layout().addWidget(label, 1)
                    icon_label = QLabel()
                    icon_label.setObjectName('speaker_selector_list_item_icon')
                    icon_label.setFixedSize(36, 36)
                    icon_label.setScaledContents(True)
                    icon_label.setSizePolicy(QSizePolicy(QSizePolicy.Minimum, QSizePolicy.Minimum))
                    if speaker_data.get('image', None):
                        icon_label.setPixmap(QPixmap.fromImage(speaker_data['image']).scaled(36, 36))
                    else:
                        icon_label.setPixmap(theme.pixmap('unknown_speaker.svg', 36, 36))
                        if not self.window().left_panel_speakers_image_test_thread.isRunning():
                            self.window().left_panel_speakers_image_test_thread.name = speaker_name
                            self.window().left_panel_speakers_image_test_thread.start()
                    wdg.layout().addWidget(icon_label, 0)
                    item.setSizeHint(wdg.sizeHint())
                    widget.list_widget.addItem(item)
                    widget.list_widget.setItemWidget(item, wdg)
                    # pixmap = QPixmap(str(session.PATH_SUBTITLD_GRAPHICS / 'unknown_speaker.svg')).scaled(32, 32)
                    # if session.SPEAKERS[speaker_name].get('image', None):
                    #     pixmap = QPixmap.fromImage(session.SPEAKERS[speaker_name]['image']).scaled(32, 32)
                    # icon = QIcon(pixmap)
                    # item.setIcon(icon)
                    # widget.list_widget.addItem(item)

                widget.adjustSize()

                pos = widget.parent().mapToGlobal(QPoint(0, 0))
                x, y = pos.x(), pos.y()
                x += widget.parent().width()
                y += widget.parent().height() / 2

                x -= widget.width() + 1
                y -= widget.height() / 2

                widget.move(int(x), int(y))

                return super().showEvent(event)

        self.selector_list = list(parent=self)
        self.selector_list.hide()

    ## start animation on mouse hover:
    def paintEvent(self, event):
        editor_selector.paint_slant(self, getattr(self, 'joined', False))

    def enterEvent(self, event):
        # self.add_button.opacity.setOpacity(1)  
        super().enterEvent(event)

    def leaveEvent(self, event):
        # self.add_button.opacity.setOpacity(0)  
        super().leaveEvent(event)

    def speaker_selected(self, item):
        speaker = self.selector_list.list_widget.itemWidget(item).property('speaker_name')
        history.history_append()
        session.SUBTITLE.selected['speaker'] = speaker
        session.set_unsaved(True)
        self.set_current_speaker(speaker)
        self.selector_list.hide()

    def _look_changed(self, _name):
        self.selector_button_icon.setPixmap(theme.pixmap('combobox_down_arrow.svg', 16, 16))
        speaker_name = self.selector_button_label.text()
        if not session.SPEAKERS.get(speaker_name, {}).get('image', None):
            self.image.setPixmap(QPixmap(theme.graphic('unknown_speaker.svg')))

    def set_current_speaker(self, speaker_name):
        self.selector_button_label.setText(speaker_name)
        if session.SPEAKERS.get(speaker_name, {}).get('image', None):
            self.image.setPixmap(QPixmap.fromImage(session.SPEAKERS[speaker_name]['image']))
        else:
            self.image.setPixmap(QPixmap(theme.graphic('unknown_speaker.svg')))
            if not self.window().left_panel_speakers_image_test_thread.isRunning():
                self.window().left_panel_speakers_image_test_thread.name = speaker_name
                self.window().left_panel_speakers_image_test_thread.start()

    def selector_button_clicked(self):
        if self.selector_list.isVisible():
            self.selector_list.hide()
        else:
            self.selector_list.show()

    def add_button_clicked(self):
        new_name = None
        self.window().left_panel_subtitleslist_new_name_dialog.input.setText('')
        value = self.window().left_panel_subtitleslist_new_name_dialog.exec_and_get_values()
        
        if value:
            new_name = value.strip()
        else:
            pass
        
        subtitles_names = [subtitle.get('speaker', 'A') for subtitle in session.SUBTITLE.segments]
        if new_name and new_name not in session.SPEAKERS and not new_name in subtitles_names:
            history.history_append()
            session.SUBTITLE.selected['speaker'] = new_name
            session.SPEAKERS[new_name] = {}
            session.set_unsaved(True)
            self.set_current_speaker(new_name)


class new_speaker_name_dialog(utils.SimpleDialog):
    def __init__(self, parent=None, title=''):
        super().__init__(parent, title)

        self.input_line = QWidget()
        self.input_line.setLayout(QHBoxLayout())
        self.input_line.layout().setContentsMargins(0, 0, 0, 0)

        self.input_label = QLabel()
        self.input_line.layout().addWidget(self.input_label)

        self.input = QLineEdit()
        self.input_line.layout().addWidget(self.input)

        self.content.layout().addWidget(self.input_line)


    def exec_and_get_values(self):
        if self.exec() == QDialog.Accepted:
            return self.input.text()
        return None
