"""How review shows outside its panel (modules.review): a subtitle's state
as a bar in the state's colour and its open notes as a badge with their
count, in the subtitles list and on the timeline; the first open note when
the pointer is over a subtitle on the timeline; and a Review menu on a
subtitle, in the list's and the timeline's right-click menus.

The timeline shows the track the Review panel was last set to
(CONFIG['review']['track']); the list, each text it shows its own.
"""

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainterPath

from subtitld.interface import theme
from subtitld.interface.translation import _
from subtitld.modules import cue_kinds, history, review, session

# The marks' To-do, Note and Comment colours.
STATE_COLORS = {review.REVIEW: '#e5a823', review.CHANGES: '#e0574f', review.APPROVED: '#7fc77a'}
BADGE_COLOR = '#4fa3e0'


def track():
    """The track the timeline shows the review of: the Review panel's, while
    the project has it."""
    picked = str(((session.CONFIG or {}).get('review') or {}).get('track') or '')
    if picked and not any(picked in (cue.get('translations') or {}) for cue in session.SUBTITLE.segments):
        return ''
    return picked


def remember_track(value):
    if isinstance(session.CONFIG, dict):
        session.CONFIG.setdefault('review', {})['track'] = value or ''


def is_reviewed(cue):
    return isinstance(cue, dict) and cue_kinds.kind_of(cue) == cue_kinds.SUBTITLE


def open_count(cue):
    """Open threads of `cue`, every track."""
    return len(review.open_threads(cue)) if is_reviewed(cue) else 0


def paint_state_bar(painter, rect, cue, track_value='', vertical=True, thickness=3):
    """`cue`'s state in `track_value` as a bar along the left edge of `rect`
    (or its bottom, not vertical). Nothing for no state."""
    state = review.state_of(cue, track_value) if is_reviewed(cue) else review.NONE
    if state not in STATE_COLORS:
        return
    if vertical:
        bar = QRectF(rect.left(), rect.top(), thickness, rect.height())
    else:
        bar = QRectF(rect.left(), rect.bottom() - thickness + 1, rect.width(), thickness)
    painter.save()
    painter.setPen(Qt.NoPen)
    painter.setBrush(theme.color(QColor(STATE_COLORS[state])))
    painter.drawRect(bar)
    painter.restore()


def paint_note_badge(painter, rect, cue, margin=4):
    """`cue`'s open notes as a small bubble with their count, in the top
    right corner of `rect`. Nothing for none. Returns its rect, or None."""
    count = open_count(cue)
    if not count:
        return None
    font = QFont('Montserrat', 7)
    font.setBold(True)
    text = str(count) if count < 100 else '99+'
    width = max(14, QFontMetrics(font).horizontalAdvance(text) + 8)
    height = 12
    if rect.width() < width + 2 * margin or rect.height() < height + 2:
        return None
    badge = QRectF(rect.right() - width - margin, rect.top() + margin, width, height)
    path = QPainterPath()
    path.addRoundedRect(badge, 3, 3)
    tail = QPainterPath()
    tail.moveTo(badge.left() + 3, badge.bottom() - 1)
    tail.lineTo(badge.left() + 3, badge.bottom() + 3)
    tail.lineTo(badge.left() + 7, badge.bottom() - 1)
    tail.closeSubpath()
    painter.save()
    painter.setRenderHint(painter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(BADGE_COLOR))
    painter.drawPath(path.united(tail))
    painter.setPen(QColor('#ffffff'))
    painter.setFont(font)
    painter.drawText(badge, Qt.AlignCenter, text)
    painter.restore()
    return badge


def tooltip(cue, track_value=None):
    """What the pointer over `cue` says of its review: its state and its
    first open note, or '' for nothing."""
    if not is_reviewed(cue):
        return ''
    track_value = track() if track_value is None else track_value
    lines = []
    state = review.state_of(cue, track_value)
    if state:
        lines.append(_(f'review.state.{state}'))
    threads = review.open_threads(cue)
    if threads:
        _thread_id, first, answers = threads[0]
        author = first.get('author_name') or first.get('author') or ''
        text = str(first.get('text') or '')
        lines.append(f'{author}: {text[:200]}' + ('…' if len(text) > 200 else ''))
        more = len(threads) - 1
        if more:
            lines.append(_('review.more_notes').format(count=more))
    return '\n'.join(lines)


def add_menu(menu, window, cue):
    """A Review submenu in `menu` for `cue`: write a note on it, or set its
    state in the track the timeline shows."""
    if not is_reviewed(cue):
        return None
    sub = menu.addMenu(_('review.menu'))
    can = review.can_write()
    note = sub.addAction(_('review.menu.add_note'))
    note.setEnabled(can)
    note.triggered.connect(lambda: write_note(window, cue))
    sub.addSeparator()
    current = review.state_of(cue, track())
    for state in (review.NONE, review.REVIEW, review.CHANGES, review.APPROVED):
        action = sub.addAction(_(f'review.state.{state or "none"}'))
        action.setCheckable(True)
        action.setChecked(current == state)
        action.setEnabled(can)
        action.triggered.connect(lambda _checked=False, state=state: set_state(window, cue, state))
    return sub


def set_state(window, cue, state):
    """Set `cue`'s state in the timeline's track, as one undo step."""
    if not review.can_write() or not is_reviewed(cue):
        return
    history.history_append(session.SUBTITLE.segments)
    review.set_state(cue, state, track())
    session.set_unsaved()
    refresh_views(window)


def write_note(window, cue=None):
    """Open the Review panel on `cue` (the selected subtitle by default),
    its note box ready to type in."""
    from subtitld.interface import left_panel, left_panel_review
    cue = cue or session.SUBTITLE.selected
    if not is_reviewed(cue):
        return
    session.SUBTITLE.selected = cue
    left_panel.show_panel(window, 'review')
    left_panel_review.refresh(window)
    if hasattr(window, 'review_note'):
        window.review_note.setFocus()


def refresh_views(window):
    from subtitld.interface import left_panel, left_panel_subtitleslist
    for update in (lambda: left_panel_subtitleslist.update(window), lambda: left_panel.update(window)):
        try:
            update()
        except (AttributeError, RuntimeError):
            pass
    widget = getattr(window, 'timeline_widget', None)
    if widget is not None:
        widget.update()
