"""The Review panel: notes on subtitles and their review states
(modules.review, REVIEW_PLAN.md).

At the top, the track reviewed (the subtitles, or a translation) and how
far the review is. Then the selected subtitle: its text, where words can
be selected to quote them in a note, its state with the buttons that set
it, its notes, each thread with its answers, and the box to write a note
or an answer. Under it, the way through the project: the previous and
next subtitle with an open note or changes asked, the next one not
approved, approve and go to the next; and the list of subtitles the
filter picks, in time order. Picking one goes to it.

Every change is one undo step, and in a shared project is sent as the
edits are (modules.review.can_write() says whether the project's server
takes them; when it does not, the panel only shows them).
"""

import html

from PySide6.QtCore import QDateTime, QEvent, QLocale, QObject, Qt, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QInputDialog, QLabel,
                               QListWidget, QListWidgetItem, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea,
                               QVBoxLayout, QWidget)

from subtitld.interface import left_panel, review_marks, spelling_highlighter
from subtitld.interface.translation import _
from subtitld.modules import collab_state, history, review, session, utils
from subtitld.modules.shortcuts import shortcut

FILTERS = ('attention', 'not_approved', 'changes', 'notes', 'reviewed')
STATE_BUTTONS = ((review.REVIEW, 'review.set.review'), (review.CHANGES, 'review.set.changes'),
                 (review.APPROVED, 'review.set.approve'))
STATE_COLORS = review_marks.STATE_COLORS


def load(self):
    panel = left_panel.left_panel(parent=self, tab_name='review', update_callback=update, translate_callback=translate)
    self.left_panel_review_panel = panel

    scroll = QScrollArea()
    scroll.setObjectName('left_panel_review_panel_scroll')
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QScrollArea.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    panel.layout().addWidget(scroll)

    page = QWidget()
    page.setProperty('class', 'transparent_panel')
    page.setLayout(QVBoxLayout())
    page.layout().setContentsMargins(0, 0, 0, 0)
    page.layout().setSpacing(10)
    scroll.setWidget(page)

    self.review_blocked = _units_label()
    self.review_blocked.hide()
    page.layout().addWidget(self.review_blocked)

    # -- the track and how far it is ---------------------------------------- #
    self.review_track_label = _widget_label()
    self.review_track = QComboBox()
    self.review_track.activated.connect(lambda _index: (review_marks.remember_track(current_track(self)),
                                                        refresh(self), _refresh_views(self)))
    page.layout().addWidget(self.review_track_label)
    page.layout().addWidget(self.review_track)
    self.review_progress = QProgressBar()
    self.review_progress.setTextVisible(False)
    self.review_progress.setFixedHeight(6)
    page.layout().addWidget(self.review_progress)
    self.review_summary = _units_label()
    page.layout().addWidget(self.review_summary)

    # -- the selected subtitle ---------------------------------------------- #
    self.review_selected_label = _widget_label()
    page.layout().addWidget(self.review_selected_label)
    self.review_selected_title = _units_label()
    page.layout().addWidget(self.review_selected_title)
    self.review_text = QPlainTextEdit()
    self.review_text.setObjectName('review_text')
    self.review_text.setReadOnly(True)
    self.review_text.setFixedHeight(64)
    self.review_text.selectionChanged.connect(lambda: _quote_changed(self))
    page.layout().addWidget(self.review_text)

    states = QHBoxLayout()
    states.setContentsMargins(0, 0, 0, 0)
    states.setSpacing(5)
    self.review_state_buttons = {}
    for state, _key in STATE_BUTTONS:
        button = QPushButton()
        button.setCheckable(True)
        button.setProperty('review_state', state)
        button.clicked.connect(lambda checked, state=state: _set_state(self, state if checked else review.NONE))
        states.addWidget(button)
        self.review_state_buttons[state] = button
    states.addStretch()
    page.layout().addLayout(states)
    self.review_state_info = _units_label()
    page.layout().addWidget(self.review_state_info)

    self.review_threads = QWidget()
    self.review_threads.setLayout(QVBoxLayout())
    self.review_threads.layout().setContentsMargins(0, 0, 0, 0)
    self.review_threads.layout().setSpacing(6)
    page.layout().addWidget(self.review_threads)

    self.review_note = QPlainTextEdit()
    self.review_note.setObjectName('review_note')
    self.review_note.setFixedHeight(64)
    self.review_note.textChanged.connect(lambda: _note_changed(self))
    page.layout().addWidget(self.review_note)
    self.review_quote = _units_label()
    page.layout().addWidget(self.review_quote)
    buttons = QHBoxLayout()
    buttons.setContentsMargins(0, 0, 0, 0)
    buttons.setSpacing(5)
    self.review_add = QPushButton()
    self.review_add.clicked.connect(lambda: _add_note(self))
    self.review_cancel_reply = QPushButton()
    self.review_cancel_reply.clicked.connect(lambda: _reply_to(self, None))
    buttons.addWidget(self.review_add)
    buttons.addWidget(self.review_cancel_reply)
    buttons.addStretch()
    page.layout().addLayout(buttons)

    # -- through the project ------------------------------------------------ #
    page.layout().addSpacing(6)
    self.review_go_label = _widget_label()
    page.layout().addWidget(self.review_go_label)
    self.review_previous = QPushButton()
    self.review_previous.clicked.connect(lambda: go_to_next(self, backwards=True))
    self.review_next = QPushButton()
    self.review_next.clicked.connect(lambda: go_to_next(self))
    self.review_next_unapproved = QPushButton()
    self.review_next_unapproved.clicked.connect(lambda: go_to_next(self, test=review.not_approved))
    self.review_approve_next = QPushButton()
    self.review_approve_next.clicked.connect(lambda: approve_and_next(self))
    self.review_go_grid = QGridLayout()
    self.review_go_grid.setContentsMargins(0, 0, 0, 0)
    self.review_go_grid.setSpacing(5)
    self.review_go_columns = 0
    page.layout().addLayout(self.review_go_grid)
    # Two to a row while they fit, else one: in many languages they are long.
    self.review_go_watch = _Resized(lambda: _arrange_go(self), page)
    page.installEventFilter(self.review_go_watch)

    self.review_filter_label = _widget_label()
    page.layout().addWidget(self.review_filter_label)
    self.review_filter = QComboBox()
    self.review_filter.activated.connect(lambda _index: refresh_list(self))
    page.layout().addWidget(self.review_filter)
    self.review_list = QListWidget()
    self.review_list.setObjectName('review_list')
    self.review_list.setMinimumHeight(200)
    self.review_list.setWordWrap(True)
    self.review_list.setSelectionMode(QAbstractItemView.SingleSelection)
    self.review_list.itemClicked.connect(lambda item: _go_to(self, item.data(Qt.UserRole)))
    page.layout().addWidget(self.review_list)

    # -- the project's setting ---------------------------------------------- #
    self.review_approve_check = QCheckBox()
    self.review_approve_check.clicked.connect(
        lambda on: (review_marks.set_approve_needs_check(self, on), refresh(self)))
    page.layout().addWidget(self.review_approve_check)
    page.layout().addStretch()

    self.review_reply = None          # the thread the box answers, or None for a new note
    self.review_quote_span = None     # (start, end) in the track's text of the words selected
    self.review_shown = None          # (the subtitle's ID, track) the selected part shows

    # Edits anywhere, a collaborator's included, and a new project: shown again, a moment later.
    self.review_timer = QTimer(self)
    self.review_timer.setSingleShot(True)
    self.review_timer.setInterval(300)
    self.review_timer.timeout.connect(lambda: refresh(self) if panel.isVisible() else None)
    session._document_change_callbacks.append(self.review_timer.start)
    session._document_loaded_callbacks.append(self.review_timer.start)
    # The selection changes in many places, none of which says so: looked at while the panel is shown.
    self.review_watch = QTimer(self)
    self.review_watch.setInterval(250)
    self.review_watch.timeout.connect(lambda: _watch_selection(self))
    self.review_watch.start()


# --------------------------------------------------------------------------- #
# Small builders                                                               #
# --------------------------------------------------------------------------- #
def _widget_label(text=''):
    label = QLabel(text)
    label.setProperty('class', 'widget_label')
    return label


def _units_label(text=''):
    label = QLabel(text)
    label.setProperty('class', 'units_label')
    label.setWordWrap(True)
    # Names and notes are people's words: never read as HTML.
    label.setTextFormat(Qt.PlainText)
    return label


def _small_button(text, action):
    button = QPushButton(text)
    button.clicked.connect(action)
    return button


def when(stamp):
    """A note's time ('2026-12-10T14:05:40Z'), in the person's time zone and
    their language's short date."""
    moment = QDateTime.fromString(str(stamp or ''), Qt.ISODate)
    if not moment.isValid():
        return ''
    return QLocale().toString(moment.toLocalTime(), QLocale.ShortFormat)


def state_name(state):
    return _(f'review.state.{state or "none"}')


def track_name(track):
    if track:
        return _('quality_check.track.translation').format(language=spelling_highlighter.language_name(track))
    language = getattr(session.SUBTITLE, 'language', None) or ''
    return _('quality_check.track.subtitles').format(language=spelling_highlighter.language_name(language))


def _number(cue):
    try:
        return f'#{session.SUBTITLE.segments.index(cue) + 1}'
    except ValueError:
        return ''


# --------------------------------------------------------------------------- #
# Showing                                                                      #
# --------------------------------------------------------------------------- #
def current_track(self):
    return self.review_track.currentData() or '' if self.review_track.count() else ''


def update(self):
    refresh(self)


class _Resized(QObject):
    """Calls `then` when the widget it watches changes size."""

    def __init__(self, then, parent=None):
        super().__init__(parent)
        self.then = then

    def eventFilter(self, _watched, event):
        if event.type() == QEvent.Resize:
            self.then()
        return False


def _arrange_go(self):
    """The Go to buttons two to a row when two of the widest fit the
    panel's width, else one to a row."""
    buttons = (self.review_previous, self.review_next, self.review_next_unapproved, self.review_approve_next)
    room = self.review_go_watch.parent().width()
    widest = max(button.sizeHint().width() for button in buttons)
    columns = 2 if not room or 2 * widest + self.review_go_grid.spacing() <= room else 1
    if columns == self.review_go_columns:
        return
    self.review_go_columns = columns
    grid = self.review_go_grid
    for button in buttons:
        grid.removeWidget(button)
    for column in range(3):
        grid.setColumnStretch(column, 0)
    for index, button in enumerate(buttons):
        grid.addWidget(button, index // columns, index % columns)
    grid.setColumnStretch(columns, 1)


def refresh(self):
    """Show the project again: tracks, progress, the selected subtitle and
    the list."""
    refresh_tracks(self)
    can = review.can_write()
    # Why some of it can't be done here: a server without notes, or this person's role in the shared project.
    role = collab_state.role()
    supported = collab_state.supports(review.FEATURE)
    if not supported:
        self.review_blocked.setText(_('review.blocked'))
    elif role in ('viewer', 'reviewer', 'editor'):
        self.review_blocked.setText(_(f'collab.role_note.{role}'))
    self.review_blocked.setVisible(not supported or role in ('viewer', 'reviewer', 'editor'))
    track = current_track(self)
    counts = review.progress(session.SUBTITLE.segments, track)
    self.review_progress.setRange(0, max(1, counts['total']))
    self.review_progress.setValue(counts[review.APPROVED])
    self.review_summary.setText(_('review.progress').format(
        approved=counts[review.APPROVED], total=counts['total'], changes=counts[review.CHANGES],
        notes=counts['open_notes']) if counts['total'] else _('review.progress.empty'))
    refresh_selected(self)
    refresh_list(self)
    for button in (self.review_previous, self.review_next):
        button.setEnabled(bool(counts['open_notes'] or counts[review.CHANGES]))
    self.review_next_unapproved.setEnabled(counts[review.APPROVED] < counts['total'])
    self.review_approve_check.setChecked(bool(review.settings().get('approve_needs_check')))
    self.review_approve_check.setEnabled(can and collab_state.may('settings'))


def refresh_tracks(self):
    current = current_track(self) if self.review_track.count() else review_marks.track()
    found = review.tracks(session.SUBTITLE.segments)
    if [self.review_track.itemData(index) for index in range(self.review_track.count())] != found:
        self.review_track.blockSignals(True)
        self.review_track.clear()
        for track in found:
            self.review_track.addItem(track_name(track), track)
        self.review_track.blockSignals(False)
    self.review_track.setCurrentIndex(max(0, self.review_track.findData(current)))
    shown = self.review_track.count() > 1
    self.review_track.setVisible(shown)
    self.review_track_label.setVisible(shown)


def _selected():
    cue = session.SUBTITLE.selected
    return cue if cue and cue in review.reviewed(session.SUBTITLE.segments) else None


def _watch_selection(self):
    if not self.left_panel_review_panel.isVisible():
        return
    cue = _selected()
    if (cue.get('id') if cue else None, current_track(self)) != self.review_shown:
        refresh_selected(self)


def refresh_selected(self):
    """The selected subtitle: its text, state and notes."""
    cue = _selected()
    track = current_track(self)
    shown = (cue.get('id') if cue else None, track)
    if shown != self.review_shown:
        # Another subtitle: an answer or a quote being written was the last one's.
        self.review_reply = None
        self.review_quote_span = None
        self.review_shown = shown
    can = review.can_write()
    has = cue is not None
    for widget in (self.review_text, self.review_note):
        widget.setVisible(has)
    for state, button in self.review_state_buttons.items():
        button.setVisible(has)
        button.setEnabled(review.may_set(state))
    self.review_add.setVisible(has)
    self.review_note.setReadOnly(not can)
    self.review_quote.setVisible(has)
    self.review_state_info.setVisible(has)
    self.review_approve_next.setEnabled(has and review.may_set(review.APPROVED))
    _clear(self.review_threads)
    if not has:
        self.review_selected_title.setText(_('review.none_selected'))
        self.review_cancel_reply.hide()
        return
    self.review_selected_title.setText(f'{_number(cue)}  {utils.get_timeline_time_str(cue["start"], ms=True)}')
    words, _places = review.visible(review.track_text(cue, track))
    if self.review_text.toPlainText() != words:
        self.review_text.blockSignals(True)
        self.review_text.setPlainText(words)
        self.review_text.blockSignals(False)
    state = review.state_of(cue, track)
    for value, button in self.review_state_buttons.items():
        button.setChecked(state == value)
    entry = review.states(cue).get(track) or {}
    if review.edited_since_approved(cue, track):
        info = _('review.edited_since').format(name=entry.get('by_name') or entry.get('by') or '')
    elif state:
        info = _('review.state_by').format(state=state_name(state), name=entry.get('by_name') or entry.get('by') or '',
                                           time=when(entry.get('at')))
    else:
        info = state_name(state)
    self.review_state_info.setText(info)
    threads = review.threads(cue, track)
    if not threads:
        self.review_threads.layout().addWidget(_units_label(_('review.no_notes')))
    for thread_id, first, answers in threads:
        self.review_threads.layout().addWidget(_thread_card(self, cue, thread_id, first, answers, can))
    if self.review_reply and self.review_reply not in review.notes(cue):
        self.review_reply = None
    _note_changed(self)


def _clear(widget):
    while widget.layout().count():
        item = widget.layout().takeAt(0)
        child = item.widget()
        if child is not None:
            # Hidden now (a button of it may be the one being clicked), gone when the event loop gets to it.
            child.hide()
            child.deleteLater()


def _note_card(self, cue, note_id, note, can, thread=False):
    card = QFrame()
    card.setObjectName('review_note_card')
    card.setLayout(QVBoxLayout())
    card.layout().setContentsMargins(0 if thread else 18, 0, 0, 0)
    card.layout().setSpacing(2)
    head = f'{note.get("author_name") or note.get("author") or ""} · {when(note.get("at"))}'
    if note.get('edited_at'):
        head += f' · {_("review.edited")}'
    card.layout().addWidget(_units_label(head))
    if thread and note.get('quote'):
        span = review.quote_span(cue, note)
        quote = QLabel(f'“{note["quote"]}”' if span else f'<s>“{html.escape(note["quote"])}”</s>')
        quote.setTextFormat(Qt.PlainText if span else Qt.RichText)
        quote.setToolTip('' if span else _('review.quote_gone'))
        quote.setProperty('class', 'units_label')
        quote.setStyleSheet('font-style: italic')
        quote.setWordWrap(True)
        card.layout().addWidget(quote)
    text = QLabel(note.get('text') or '')
    text.setTextFormat(Qt.PlainText)
    text.setWordWrap(True)
    text.setTextInteractionFlags(Qt.TextSelectableByMouse)
    card.layout().addWidget(text)
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(4)
    if thread and can:
        row.addWidget(_small_button(_('review.reply'), lambda: _reply_to(self, note_id)))
        resolved = note.get('resolved')
        row.addWidget(_small_button(_('review.reopen') if resolved else _('review.resolve'),
                                    lambda: _edit(self, lambda: review.resolve(cue, note_id, not resolved))))
    if can and review.is_mine(note):
        row.addWidget(_small_button(_('review.edit'), lambda: _edit_note(self, cue, note_id)))
        row.addWidget(_small_button(_('review.delete'), lambda: _edit(self, lambda: review.delete_note(cue, note_id))))
    row.addStretch()
    card.layout().addLayout(row)
    return card


def _thread_card(self, cue, thread_id, first, answers, can):
    card = QFrame()
    card.setObjectName('review_thread')
    card.setProperty('resolved', bool(first.get('resolved')))
    card.setLayout(QVBoxLayout())
    card.layout().setContentsMargins(0, 0, 0, 0)
    card.layout().setSpacing(6)
    if first.get('resolved'):
        card.layout().addWidget(_units_label(_('review.resolved_by').format(name=first.get('resolved_by') or '')))
    card.layout().addWidget(_note_card(self, cue, thread_id, first, can, thread=True))
    for note_id, note in answers:
        card.layout().addWidget(_note_card(self, cue, note_id, note, can))
    if first.get('resolved'):
        effect_widgets = card.findChildren(QLabel)
        for label in effect_widgets:
            label.setEnabled(False)
    return card


def refresh_list(self):
    """The subtitles the filter picks."""
    track = current_track(self)
    picked = self.review_filter.currentData() or FILTERS[0]
    tests = {
        'attention': review.needs_attention,
        'not_approved': review.not_approved,
        'changes': lambda cue, track: review.state_of(cue, track) == review.CHANGES,
        'notes': lambda cue, track: bool(review.threads(cue, track)),
        'reviewed': lambda cue, track: bool(review.threads(cue, track)) or bool(review.state_of(cue, track)),
    }
    test = tests.get(picked, review.needs_attention)
    selected = _selected()
    self.review_list.clear()
    for cue in review.reviewed(session.SUBTITLE.segments):
        if not test(cue, track):
            continue
        state = review.state_of(cue, track)
        words = review.visible(review.track_text(cue, track))[0].replace('\n', ' / ')
        line = f'{_number(cue)}  {utils.get_timeline_time_str(cue["start"], ms=True)}  {state_name(state)}'
        open_count = len(review.open_threads(cue, track))
        if open_count:
            line += '  · ' + _('review.open_notes').format(count=open_count)
        item = QListWidgetItem(f'{line}\n{words[:120]}')
        item.setData(Qt.UserRole, cue)
        if state in STATE_COLORS:
            item.setData(Qt.DecorationRole, _swatch(STATE_COLORS[state]))
        self.review_list.addItem(item)
        if cue is selected:
            self.review_list.setCurrentItem(item)
    if not self.review_list.count():
        item = QListWidgetItem(_('review.list_empty'))
        item.setFlags(Qt.NoItemFlags)
        self.review_list.addItem(item)


def _swatch(color):
    from PySide6.QtGui import QColor, QPixmap
    pixmap = QPixmap(4, 28)
    pixmap.fill(QColor(color))
    return pixmap


# --------------------------------------------------------------------------- #
# Changing                                                                     #
# --------------------------------------------------------------------------- #
def _edit(self, change):
    """Make `change` to the project as one undo step, then show it."""
    if not review.can_write():
        return None
    history.history_append(session.SUBTITLE.segments)
    result = change()
    session.set_unsaved()
    _refresh_views(self)
    refresh(self)
    return result


def _refresh_views(self):
    from subtitld.interface import left_panel_subtitleslist
    try:
        left_panel_subtitleslist.update(self)
    except (AttributeError, RuntimeError):
        pass
    widget = getattr(self, 'timeline_widget', None)
    if widget is not None:
        widget.update()


def _set_state(self, state):
    cue = _selected()
    if cue is not None and review.may_set(state):
        track = current_track(self)
        if state == review.APPROVED and not review_marks.may_approve(self, cue, track):
            refresh_selected(self)      # the button back as it was
            return
        _edit(self, lambda: review.set_state(cue, state, track))


def _reply_to(self, note_id):
    self.review_reply = note_id
    self.review_note.setFocus()
    _note_changed(self)


def _quote_changed(self):
    cue = _selected()
    cursor = self.review_text.textCursor()
    self.review_quote_span = None
    if cue is not None and cursor.hasSelection():
        self.review_quote_span = review.quote_from_visible(review.track_text(cue, current_track(self)),
                                                           cursor.selectionStart(), cursor.selectionEnd())
    _note_changed(self)


def _note_changed(self):
    replying = bool(self.review_reply)
    self.review_note.setPlaceholderText(_('review.reply_placeholder') if replying else _('review.note_placeholder'))
    self.review_add.setText(_('review.send_reply') if replying else _('review.add_note'))
    self.review_cancel_reply.setVisible(replying and _selected() is not None)
    self.review_add.setEnabled(review.can_write() and bool(self.review_note.toPlainText().strip()))
    cue = _selected()
    if replying or cue is None:
        self.review_quote.setText('')
    elif self.review_quote_span:
        start, end = self.review_quote_span
        self.review_quote.setText(_('review.quoting').format(
            words=review.track_text(cue, current_track(self))[start:end]))
    else:
        self.review_quote.setText(_('review.quote_hint'))


def _add_note(self):
    cue = _selected()
    text = self.review_note.toPlainText().strip()
    if cue is None or not text:
        return
    track, reply, quote = current_track(self), self.review_reply, self.review_quote_span
    self.review_reply = None
    self.review_quote_span = None
    self.review_note.clear()
    _edit(self, lambda: review.add_note(cue, text, track=track, reply_to=reply, quote=quote))


def _edit_note(self, cue, note_id):
    note = review.notes(cue).get(note_id)
    if note is None:
        return
    text, ok = QInputDialog.getMultiLineText(self, _('review.edit_title'), '', note.get('text') or '')
    if ok and text.strip() and text != note.get('text'):
        _edit(self, lambda: review.edit_note(cue, note_id, text.strip()))


# --------------------------------------------------------------------------- #
# Going through the project                                                    #
# --------------------------------------------------------------------------- #
def _go_to(self, cue):
    if not isinstance(cue, dict):
        return
    from subtitld.interface import left_panel_qualitycheck
    # As the quality check's problems do: select it, move the playhead, show it in the list.
    left_panel_qualitycheck._go_to(self, cue)
    refresh_selected(self)
    refresh_list(self)


def go_to_next(self, test=review.needs_attention, backwards=False):
    selected = _selected()
    after = selected['start'] if selected else float(getattr(session.SUBTITLE, 'position', None) or 0.0)
    cue = review.next_cue(session.SUBTITLE.segments, after, current_track(self), test=test, backwards=backwards)
    if cue is not None:
        _go_to(self, cue)


def approve_and_next(self):
    cue = _selected()
    if cue is None:
        return
    track = current_track(self)
    if review.state_of(cue, track) != review.APPROVED:
        if not review.may_set(review.APPROVED) or not review_marks.may_approve(self, cue, track):
            return
        _edit(self, lambda: review.set_state(cue, review.APPROVED, track))
    following = review.next_cue(session.SUBTITLE.segments, cue['start'], track, test=review.not_approved)
    if following is not None and following is not cue:
        _go_to(self, following)


# --------------------------------------------------------------------------- #
# Words                                                                        #
# --------------------------------------------------------------------------- #
def translate(self):
    self.review_track_label.setText(_('review.track'))
    self.review_selected_label.setText(_('review.selected'))
    for state, key in STATE_BUTTONS:
        self.review_state_buttons[state].setText(_(key))
    self.review_cancel_reply.setText(_('review.cancel'))
    self.review_approve_check.setText(_('review.approve_needs_check'))
    self.review_go_label.setText(_('review.go'))
    self.review_previous.setText(_('review.previous'))
    self.review_next.setText(_('review.next'))
    self.review_next_unapproved.setText(_('review.next_unapproved'))
    self.review_approve_next.setText(_('review.approve_next'))
    self.review_go_columns = 0
    _arrange_go(self)
    self.review_filter_label.setText(_('review.filter'))
    current = self.review_filter.currentData()
    self.review_filter.clear()
    for name in FILTERS:
        self.review_filter.addItem(_(f'review.filter.{name}'), name)
    self.review_filter.setCurrentIndex(max(0, self.review_filter.findData(current)))
    self.review_track.clear()     # named again on the next refresh
    _note_changed(self)
    refresh(self)


# --------------------------------------------------------------------------- #
# Keys (the keyboard panel lists them; each can be changed there)              #
# --------------------------------------------------------------------------- #
def _shown(window):
    """Bring the Review panel up, for a key that works in it."""
    if not window.left_panel_review_panel.isVisible():
        left_panel.show_panel(window, 'review')
    refresh(window)


@shortcut('review_next', 'shortcuts.review_next', ['N'])
def review_next(self):
    _shown(self)
    go_to_next(self)


@shortcut('review_previous', 'shortcuts.review_previous', ['Shift+N'])
def review_previous(self):
    _shown(self)
    go_to_next(self, backwards=True)


@shortcut('review_next_unapproved', 'shortcuts.review_next_unapproved', ['Alt+N'])
def review_next_unapproved(self):
    _shown(self)
    go_to_next(self, test=review.not_approved)


@shortcut('review_approve_next', 'shortcuts.review_approve_next', ['A'])
def review_approve_next(self):
    _shown(self)
    approve_and_next(self)


@shortcut('review_add_note', 'shortcuts.review_add_note', ['R'])
def review_add_note(self):
    review_marks.write_note(self)


@shortcut('review_ask_changes', 'shortcuts.review_ask_changes', ['Shift+R'])
def review_ask_changes(self):
    """Ask for changes in the selected subtitle and write why."""
    review_marks.write_note(self)
    if _selected() is not None and review.state_of(_selected(), current_track(self)) != review.CHANGES:
        _set_state(self, review.CHANGES)
    self.review_note.setFocus()

