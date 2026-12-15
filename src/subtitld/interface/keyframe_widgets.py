"""What the interface shares for keyframes (modules.keyframes): the key
button any property's field puts beside it, the diamonds the timeline draws
on an animated cue, and going to the previous or next key.

The key button (KeyframeButton) is for one property of the cue a panel
shows. It says where the playhead stands: a hollow diamond, dim, while the
cue does not animate the property; outlined in the key colour when it does
but no key is under the playhead; filled when one is. Clicked, it puts a
key at the playhead, holding the value the property has there (its base
value, for the first key, which starts the animation), or takes away the
key that is there. Its menu takes the whole animation away, the base value
kept. Each click is one step to undo.

A field that edits a property starts a step to undo (history.history_append)
and calls keyframes.edit_value with the playhead's time
(KeyframeButton.time_in): a key there while the cue animates it, its base
value while it does not; then refreshes its button.

A key is put on the cue's own grid of frames, as the preview draws it
(keyframes.time_in), so the key is reached on the frame the playhead shows.
"""

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QMenu, QToolButton

from subtitld.interface.translation import _
from subtitld.modules import history, keyframes, session

# The colour of a key: as editors draw them, amber, on dark and light alike.
KEY_COLOR = QColor('#e5a823')
ICON_SIZE = 14

OFF = 'off'          # the cue does not animate the property
BETWEEN = 'between'  # it does; no key under the playhead
ON_KEY = 'on_key'    # a key is under the playhead


def frame_rate():
    """The frames a second keys are put on: the video's, else 25."""
    try:
        return float((session.VIDEO or {}).get('framerate') or 0) or 25.0
    except (AttributeError, TypeError, ValueError):
        return 25.0


def playhead():
    """The playhead, in seconds of the video."""
    return float(getattr(session.SUBTITLE, 'position', None) or 0.0)


def diamond(center, size):
    """A diamond `size` across, standing on its point, around `center`."""
    half = size / 2.0
    path = QPainterPath(QPointF(center.x(), center.y() - half))
    path.lineTo(center.x() + half, center.y())
    path.lineTo(center.x(), center.y() + half)
    path.lineTo(center.x() - half, center.y())
    path.closeSubpath()
    return path


def _icon(state, ink, ratio):
    """The button's diamond for `state`, in `ink` where it is not a key's."""
    pixmap = QPixmap(int(ICON_SIZE * ratio), int(ICON_SIZE * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    shape = diamond(QPointF(ICON_SIZE / 2.0, ICON_SIZE / 2.0), ICON_SIZE - 3)
    if state == OFF:
        faint = QColor(ink)
        faint.setAlphaF(0.55)
        painter.setPen(QPen(faint, 1.2))
        painter.setBrush(Qt.NoBrush)
    elif state == BETWEEN:
        painter.setPen(QPen(KEY_COLOR, 1.6))
        painter.setBrush(Qt.NoBrush)
    else:
        painter.setPen(QPen(KEY_COLOR.darker(130), 1.0))
        painter.setBrush(KEY_COLOR)
    painter.drawPath(shape)
    painter.end()
    return QIcon(pixmap)


class KeyframeButton(QToolButton):
    """The key button of the property at `path` of the cue `cue()` gives
    (None for none). `value()`, when given, is the value the property shows
    when the cue holds none of its own (a style's default, say): the first
    key holds it. `changed` after each change to the cue; call `refresh`
    when the playhead or the cue changes."""

    changed = Signal()

    def __init__(self, path, cue, value=None, parent=None):
        super().__init__(parent)
        self.path = path
        self._cue = cue
        self._value = value
        self.state = OFF
        self.setObjectName('keyframe_button')
        self.setAutoRaise(True)
        self.setIconSize(QSize(ICON_SIZE, ICON_SIZE))
        self.setFocusPolicy(Qt.TabFocus)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.clicked.connect(self.toggle)
        self.customContextMenuRequested.connect(self._menu)
        self.refresh()

    def cue(self):
        try:
            return self._cue()
        except (AttributeError, RuntimeError, TypeError):
            return None

    def time_in(self, cue=None):
        """Seconds into the cue the playhead is, on its grid of frames."""
        cue = cue if cue is not None else self.cue()
        return keyframes.time_in(cue, playhead(), frame_rate()) if cue is not None else 0.0

    def state_of(self, cue):
        if cue is None or not keyframes.animates(cue, self.path):
            return OFF
        return ON_KEY if keyframes.key_at(cue, self.path, self.time_in(cue)) else BETWEEN

    def refresh(self):
        cue = self.cue()
        self.state = self.state_of(cue)
        self.setEnabled(cue is not None)
        self.setIcon(_icon(self.state, self.palette().color(QPalette.ButtonText), self.devicePixelRatioF()))
        self.setToolTip(_({OFF: 'keyframes.animate', BETWEEN: 'keyframes.add_key',
                           ON_KEY: 'keyframes.remove_key'}[self.state]))
        self.setAccessibleName(self.toolTip())

    def _value_at(self, cue, at):
        """What the property shows `at` seconds into the cue."""
        found = keyframes.value_at(cue, self.path, at)
        if found is None and self._value is not None:
            found = self._value()
        return found

    def toggle(self):
        """A key at the playhead, or the key there taken away."""
        cue = self.cue()
        if cue is None:
            return
        at = self.time_in(cue)
        key = keyframes.key_at(cue, self.path, at)
        if key is not None:
            history.history_append()
            keyframes.store(cue, keyframes.remove_key(cue.get('animation'), self.path, key['t'],
                                                      from_end=key.get('from') == keyframes.FROM_END))
        else:
            value = self._value_at(cue, at)
            if value is None:
                return          # nothing to hold: the panel knows no value for it
            try:
                animation = keyframes.set_key(cue.get('animation'), self.path, at, value)
            except ValueError:
                return
            history.history_append()
            keyframes.store(cue, animation)
        self.refresh()
        self.changed.emit()

    def remove_animation(self):
        """The property's keys taken away; its base value stays."""
        cue = self.cue()
        if cue is None or not keyframes.animates(cue, self.path):
            return
        history.history_append()
        keyframes.store(cue, keyframes.remove_track(cue.get('animation'), self.path))
        self.refresh()
        self.changed.emit()

    def _menu(self, point):
        menu = QMenu(self)
        action = menu.addAction(_('keyframes.remove_animation'))
        action.setEnabled(self.state != OFF)
        action.triggered.connect(self.remove_animation)
        menu.exec(self.mapToGlobal(point))


# -- The timeline --------------------------------------------------------------

def paint_diamonds(painter, rect, cue, selected=False, size=9.0):
    """The keys of `cue` (each time once) as diamonds along the bottom of its
    box `rect`, which spans its time: amber with a dark rim, so they read on
    a light box and a dark one; filled on the selected cue."""
    times = keyframes.key_times(cue)
    if not times:
        return
    length = float(cue['end']) - float(cue['start'])
    inset = size / 2.0 + 2
    if length <= 0 or rect.width() < inset * 2:
        return
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setClipRect(rect)
    rim = QPen(QColor(0, 0, 0, 150), 3.2)
    rim.setJoinStyle(Qt.MiterJoin)
    line = QPen(KEY_COLOR, 1.6)
    line.setJoinStyle(Qt.MiterJoin)
    y = rect.bottom() - inset
    for at in times:
        if at > length + keyframes.EPSILON:
            continue                    # past the end: kept, never reached
        x = rect.left() + rect.width() * min(max(at / length, 0.0), 1.0)
        x = min(max(x, rect.left() + inset), rect.right() - inset)
        shape = diamond(QPointF(x, y), size)
        painter.setPen(rim)
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(shape)
        painter.setPen(line)
        painter.setBrush(KEY_COLOR if selected else Qt.NoBrush)
        painter.drawPath(shape)
    painter.restore()


def diamonds_rect(rect, size=9.0):
    """Where paint_diamonds draws in `rect`, to repaint it."""
    return QRectF(rect.left(), rect.bottom() - size - 4, rect.width(), size + 4)


# -- Going to a key ------------------------------------------------------------

def next_key_time(segments, selected, at, backwards=False):
    """The time of the video of the next key after `at` (or, `backwards`, the
    last before): of the selected cue when it animates anything, else of
    any cue. None when there is none."""
    cues = [selected] if selected is not None and keyframes.animates(selected) else \
        [cue for cue in segments or () if keyframes.animates(cue)]
    found = []
    for cue in cues:
        start = float(cue['start'])
        length = float(cue['end']) - start
        for into in keyframes.key_times(cue):
            if into <= length + keyframes.EPSILON:
                found.append(start + into)
    if backwards:
        before = [time for time in found if time < at - 0.5 / frame_rate()]
        return max(before) if before else None
    after = [time for time in found if time > at + 0.5 / frame_rate()]
    return min(after) if after else None


def go_to_key(window, backwards=False):
    """Move the playhead to the next key (or the previous one)."""
    target = next_key_time(session.SUBTITLE.segments, session.SUBTITLE.selected, playhead(), backwards)
    if target is None:
        return None
    # A hair past the key, so the frame shown is the key's.
    target += 1e-4
    try:
        window.preview_panel_player.set_position(target)
    except (AttributeError, RuntimeError, TypeError):
        session.SUBTITLE.position = target
    widget = getattr(window, 'timeline_widget', None)
    if widget is not None:
        widget.update()
    return target
