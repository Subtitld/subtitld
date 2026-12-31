"""What the interface shares for keyframes (modules.keyframes): the key
button any property's field puts beside it, the keys the timeline draws on
an animated cue, and going to the previous or next key.

The timeline draws keys as its look says (paint_keys): a timeline theme
sets their shape, size, place and colours, or leaves Subtitld's defaults.

The key button (KeyframeButton) is for one property of the cue a panel
shows. It says where the playhead stands: a hollow diamond, dim, while the
cue does not animate the property; outlined in the key colour when it does
but no key is under the playhead; filled when one is. Clicked, it puts a
key at the playhead, holding the value the property has there (its base
value, for the first key, which starts the animation), or takes away the
key that is there. Its menu opens the animation dialog
(interface.animation_dialog) on the property, or takes the whole animation
away, the base value kept. Each click is one step to undo. A double-click
on a key the timeline draws opens the dialog on that key (key_under).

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
from subtitld.modules import cue_kinds, history, keyframes, session, timeline_svg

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

    def edit(self):
        """The animation dialog on this property, the key at the playhead
        selected."""
        cue = self.cue()
        if cue is None or not keyframes.animates(cue, self.path):
            return
        edit_animation(self.window(), cue, self.path, self.time_in(cue))
        self.refresh()
        self.changed.emit()

    def _menu(self, point):
        menu = QMenu(self)
        action = menu.addAction(_('keyframes.edit_animation'))
        action.setEnabled(self.state != OFF)
        action.triggered.connect(self.edit)
        action = menu.addAction(_('keyframes.remove_animation'))
        action.setEnabled(self.state != OFF)
        action.triggered.connect(self.remove_animation)
        self.add_fade_actions(menu)
        self.add_link_actions(menu)
        menu.exec(self.mapToGlobal(point))

    def add_fade_actions(self, menu):
        """Fade in, Fade out, Fade in and out: opacity's alone
        (modules.appearance.fade)."""
        from subtitld.modules import appearance
        if self.path != appearance.OPACITY:
            return []
        menu.addSeparator()
        actions = []
        for which, text in ((appearance.FADE_IN, 'keyframes.fade_in'), (appearance.FADE_OUT, 'keyframes.fade_out'),
                            (appearance.FADE_BOTH, 'keyframes.fade_both')):
            action = menu.addAction(_(text))
            action.setEnabled(self.cue() is not None)
            action.triggered.connect(lambda _checked=False, which=which: self.fade(which))
            actions.append(action)
        return actions

    def fade(self, which):
        """Opacity keys making the cue fade in, out or both, one step to undo."""
        from subtitld.modules import appearance
        cue = self.cue()
        if cue is None:
            return
        history.history_append()
        appearance.fade(cue, which, base=self._value() if self._value is not None and
                        not keyframes.animates(cue, self.path) else None)
        self.refresh()
        self.changed.emit()

    def add_link_actions(self, menu):
        """Link to a guide… (under the playhead), and Unlink from the guide
        when the value is linked to one (interface.motion_tracking)."""
        from subtitld.interface import motion_tracking
        from subtitld.modules import tracking
        cue = self.cue()
        if not motion_tracking.linkable(cue, self.path):
            return []
        menu.addSeparator()
        offered = motion_tracking.guides_for(cue, self.path, playhead())
        linked = tracking.linked(cue, self.path)[0] is not None
        link = menu.addAction(_('keyframes.change_link' if linked else 'keyframes.link_guide') if offered
                              else _('keyframes.no_guide_here'))
        link.setEnabled(bool(offered))
        link.triggered.connect(self.link)
        actions = [link]
        if linked:
            unlink = menu.addAction(_('keyframes.unlink_guide'))
            unlink.triggered.connect(self.unlink)
            actions.append(unlink)
        return actions

    def link(self):
        from subtitld.interface import motion_tracking
        cue = self.cue()
        if cue is not None and motion_tracking.link_property(self, cue, self.path, playhead()):
            self.refresh()
            self.changed.emit()

    def unlink(self):
        from subtitld.interface import motion_tracking
        cue = self.cue()
        if cue is not None and motion_tracking.unlink_property(self, cue, self.path):
            self.refresh()
            self.changed.emit()


def edit_animation(window, cue, path=None, at=None):
    """The animation dialog (interface.animation_dialog) on `cue`, `path`
    chosen and its key `at` seconds in selected. Whether OK kept changes."""
    from subtitld.interface import animation_dialog
    return animation_dialog.edit(cue, main_window(window), path, at)


def main_window(widget):
    """The window with the timeline and the preview `widget` is in (a key
    button sits in a menu, a window of its own), or None."""
    while widget is not None:
        if hasattr(widget, 'timeline_widget'):
            return widget
        widget = widget.parentWidget()
    from PySide6.QtWidgets import QApplication
    return next((top for top in QApplication.topLevelWidgets() if hasattr(top, 'timeline_widget')), None)


# -- The timeline --------------------------------------------------------------
#
# How keys look on the timeline is the look's (modules.timeline_style, the
# box look's "keyframes" settings), so every timeline theme draws them, its
# own way where it says one.

# Room kept under keys along a box's bottom: the review state's bar
# (interface.review_marks) is drawn there.
UNDER_KEYS = 3 + 2
SHAPES = ('diamond', 'circle', 'square', 'tick')


def key_shape(shape, center, size):
    """The path of a key drawn as `shape` (SHAPES), `size` across, around
    `center`."""
    half = size / 2.0
    if shape == 'circle':
        path = QPainterPath()
        path.addEllipse(center, half, half)
        return path
    if shape == 'square':
        path = QPainterPath()
        side = size * 0.8
        path.addRect(QRectF(center.x() - side / 2, center.y() - side / 2, side, side))
        return path
    if shape == 'tick':
        path = QPainterPath()
        path.addRect(QRectF(center.x() - 1.0, center.y() - half, 2.0, size))
        return path
    return diamond(center, size)


def key_colors(box):
    """(colour, colour on the selected box) keys are drawn in, as the box
    look `box` says."""
    if box['key_color_from'] == 'own':
        return box.color('key_color'), box.color('selected_key_color')
    return box.color('text_color'), box.color('selected_text_color')


def key_center_y(box, rect):
    """Where keys sit across `rect`, a box, as the look `box` says."""
    size = box['key_size']
    if box['key_position'] == 'top':
        return rect.top() + size / 2.0 + 2
    if box['key_position'] == 'middle':
        return rect.center().y()
    return rect.bottom() - size / 2.0 - UNDER_KEYS


def paint_keys(painter, rect, cue, box, selected=False, scale=1.0):
    """The keys of `cue` (each time once) on its box `rect`, which spans its
    time, as the box look `box` draws them: hollow, filled on the selected
    box; its SVG, when it has one, in place of the shape."""
    if not box['show_keys']:
        return
    times = keyframes.key_times(cue)
    length = float(cue['end']) - float(cue['start'])
    size = float(box['key_size'])
    if not times or length <= 0 or rect.width() < size + 4 or rect.height() < size + 2:
        return
    color = key_colors(box)[1 if selected else 0]
    y = key_center_y(box, rect)
    image = None
    if box['key_svg']:
        width = size * timeline_svg.aspect(box['key_svg'])
        image = timeline_svg.image(box['key_svg'], width, size, color.name(QColor.HexRgb), scale)
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setClipRect(rect, Qt.IntersectClip)
    line = QPen(color, 1.6)
    line.setJoinStyle(Qt.MiterJoin)
    inset = (image.width() / image.devicePixelRatio() if image is not None else size) / 2.0 + 2
    for at in times:
        if at > length + keyframes.EPSILON:
            continue                    # past the end: kept, never reached
        x = rect.left() + rect.width() * min(max(at / length, 0.0), 1.0)
        x = min(max(x, rect.left() + inset), rect.right() - inset)
        if image is not None:
            if timeline_svg.takes_color(box['key_svg']):
                painter.setOpacity(color.alphaF())
            painter.drawPixmap(QPointF(x - (inset - 2), y - size / 2.0), image)
            continue
        shape = key_shape(box['key_shape'], QPointF(x, y), size)
        if box['key_shape'] == 'tick' or selected:
            painter.setPen(Qt.NoPen if box['key_shape'] == 'tick' else line)
            painter.setBrush(color)
        else:
            painter.setPen(line)
            painter.setBrush(Qt.NoBrush)
        painter.drawPath(shape)
    painter.restore()


def key_under(widget, point):
    """(cue, seconds into it) of the key the timeline `widget` draws under
    `point`, or None."""
    from subtitld.modules import timeline_style
    look = timeline_style.current()
    for cue in session.SUBTITLE.segments:
        if not cue.get('animation') or not cue_kinds.shown(cue_kinds.kind_of(cue)):
            continue
        rect = widget.box_rect(cue)
        box = look.box(timeline_style.kind_of(cue))
        if not box['show_keys'] or not rect.adjusted(-6, -6, 6, 6).contains(point):
            continue
        size = float(box['key_size'])
        if abs(point.y() - key_center_y(box, rect)) > size / 2.0 + 3:
            continue
        length = float(cue['end']) - float(cue['start'])
        inset = size / 2.0 + 2
        for at in keyframes.key_times(cue):
            if length <= 0 or at > length + keyframes.EPSILON:
                continue
            x = rect.left() + rect.width() * min(max(at / length, 0.0), 1.0)
            x = min(max(x, rect.left() + inset), rect.right() - inset)
            if abs(point.x() - x) <= size / 2.0 + 3:
                return cue, at
    return None


def keys_rect(box, rect):
    """Where paint_keys draws on `rect`, to repaint it."""
    size = float(box['key_size'])
    y = key_center_y(box, rect)
    return QRectF(rect.left(), y - size / 2.0 - 2, rect.width(), size + 4)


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
