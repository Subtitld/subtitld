"""The animation dialog: a cue's keys fine-tuned on a graph, as Blender's
graph editor draws them.

Each property the cue animates that is a number, an angle or a length (a
subtitle's margins) is a curve of its value over the cue's time, in its own
colour, listed on the left where it can be hidden. Keys are dots on it. A
selected key shows its handles: where the curve leaves it toward the next
key and where it comes in from the one before. Handles of a segment eased
'free' (modules.keyframes) are the curve's own; those of another ease draw
the curve that ease makes, and dragging one turns the segment free, the
curve unchanged until it moves. A key's two handles stay in line while one
is dragged, unless Alt is held.

On the graph: a click selects a key (Shift adds to the selection), a drag
moves the selected keys in time and value (on the cue's grid of frames;
Shift keeps the move to one axis), a drag on nothing selects the keys it
encloses, a double-click puts a key on the nearest curve there. Delete
takes the selected keys away, Home shows every key, Ctrl+A selects them
all. The wheel zooms in time (with Ctrl, in value); Shift+wheel or a
middle drag moves the view. The ruler along the bottom moves the playhead.

On the right, the selected key: its time (counted from the cue's start or
back from its end), its value, how it travels into the next key, and its
handles.

What changes shows in the preview at once. OK keeps it, as one step to
undo; Cancel puts the cue's animation back as it was.

It is a window kept above the main one, not a modal dialog: GNOME attaches
a modal dialog to its window, centred and fixed, and this one is meant to
be moved aside to watch the preview. The main window is disabled while it
is open instead, which is what being modal kept safe.
"""

import copy
import math

from PySide6.QtCore import QEventLoop, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QMenu, QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from subtitld.interface import keyframe_widgets, theme, utils
from subtitld.interface.translation import _
from subtitld.modules import history, keyframes, session

# Curve colours, a property each in the order the cue animates them: as
# Blender colours X, Y and Z, then more.
CURVE_COLORS = ('#ef5d57', '#7ccf5a', '#5aa2ef', '#e5c23a', '#c77ae0', '#4fd1c5')
# The eases offered, as the menu names them; FREE first, as Blender's Bezier.
EASES = (keyframes.FREE, keyframes.LINEAR, keyframes.HOLD, 'ease', 'ease-in', 'ease-out', 'ease-in-out')
EASE_WORDS = {keyframes.FREE: 'keyframes.ease_free', keyframes.LINEAR: 'keyframes.ease_linear',
              keyframes.HOLD: 'keyframes.ease_hold', 'ease': 'keyframes.ease_ease', 'ease-in': 'keyframes.ease_in',
              'ease-out': 'keyframes.ease_out', 'ease-in-out': 'keyframes.ease_in_out'}
UNITS = {keyframes.LENGTH: ' %', keyframes.ANGLE: ' °', keyframes.NUMBER: ''}

KEY_RADIUS = 4.5
HANDLE_RADIUS = 3.5
GRAB = 7.0                     # how near a key or handle the mouse takes it
RULER = 22                     # the time ruler's height, along the bottom
SCALE = 46                     # the value scale's width, along the left


def graphable(path):
    """Whether the graph draws `path`: a registered number, angle or length."""
    found = keyframes.registered(path)
    return found is not None and found.type in (keyframes.NUMBER, keyframes.ANGLE, keyframes.LENGTH)


def label_of(path):
    found = keyframes.registered(path)
    return _(found.label) if found and found.label else path


def _nice_step(span, pixels, least):
    """A round step (1, 2 or 5 times a power of ten) at least `least`
    pixels apart across `pixels` for `span` units."""
    if span <= 0 or pixels <= 0:
        return 1.0
    raw = span * least / pixels
    power = 10 ** math.floor(math.log10(raw))
    for factor in (1, 2, 5, 10):
        if factor * power >= raw:
            return factor * power
    return 10 * power


def _number(value):
    text = f'{value:.3f}'.rstrip('0').rstrip('.')
    return '0' if text in ('-0', '') else text


class GraphView(QWidget):
    """The curves, their keys and handles, and the rulers."""

    selection_changed = Signal()

    def __init__(self, dialog):
        super().__init__(dialog)
        self.dialog = dialog
        self.setObjectName('animation_graph')
        self.setMinimumSize(520, 300)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.view = [0.0, 1.0, 0.0, 1.0]        # first, last second; lowest, highest value
        self.selected = set()                   # (path, index into the clean track)
        self.hidden = set()
        self._drag = None
        self._playhead = None
        timer = QTimer(self)
        timer.timeout.connect(self._follow_playhead)
        timer.start(80)

    # --- what is drawn --------------------------------------------------------
    @property
    def cue(self):
        return self.dialog.cue

    def paths(self):
        return self.dialog.paths()

    def shown(self):
        return [path for path in self.paths() if path not in self.hidden]

    def kind(self, path):
        return keyframes.registered(path).type

    def track(self, path):
        return (keyframes.of(self.cue) or {}).get(path, [])

    def duration(self):
        return max(float(self.cue['end']) - float(self.cue['start']), 0.0)

    def key_point(self, path, index):
        """(seconds, scalar) of a key."""
        key = self.track(path)[index]
        return keyframes.key_time(key, self.duration()), keyframes.scalar(self.kind(path), key['value'])

    def order(self, path):
        """The track's indices in time order."""
        track, duration = self.track(path), self.duration()
        return sorted(range(len(track)), key=lambda index: keyframes.key_time(track[index], duration))

    def neighbours(self, path, index):
        """(index before, index after) `index` in time, None where there is none."""
        order = self.order(path)
        place = order.index(index)
        return (order[place - 1] if place > 0 else None), (order[place + 1] if place + 1 < len(order) else None)

    def segment_handles(self, path, first, second):
        """(out point, in point, free) in (seconds, scalar) of the segment
        from key `first` to key `second`."""
        track, kind = self.track(path), self.kind(path)
        a, b = track[first], track[second]
        ta, tb = keyframes.key_time(a, self.duration()), keyframes.key_time(b, self.duration())
        if a.get('ease') == keyframes.FREE:
            points = keyframes.free_controls(kind, a, b, ta, tb)
            return points[1], points[2], True
        out, into = keyframes.css_handles(kind, a, b, ta, tb)
        va, vb = keyframes.scalar(kind, a['value']), keyframes.scalar(kind, b['value'])
        return (ta + out['t'], va + out['v']), (tb + into['t'], vb + into['v']), False

    def handles(self):
        """[(path, index, 'hout' or 'hin', point, free)] of the selected keys."""
        found = []
        for path, index in sorted(self.selected):
            if path in self.hidden or index >= len(self.track(path)):
                continue
            before, after = self.neighbours(path, index)
            if after is not None:
                out, _into, free = self.segment_handles(path, index, after)
                found.append((path, index, 'hout', out, free))
            if before is not None:
                _out, into, free = self.segment_handles(path, before, index)
                found.append((path, index, 'hin', into, free))
        return found

    # --- the view -------------------------------------------------------------
    def plot(self):
        return QRectF(SCALE, 6, max(10, self.width() - SCALE - 6), max(10, self.height() - RULER - 6))

    def to_screen(self, t, v):
        first, last, low, high = self.view
        plot = self.plot()
        return QPointF(plot.left() + (t - first) / (last - first) * plot.width(),
                       plot.top() + (high - v) / (high - low) * plot.height())

    def to_graph(self, point):
        first, last, low, high = self.view
        plot = self.plot()
        return (first + (point.x() - plot.left()) / plot.width() * (last - first),
                high - (point.y() - plot.top()) / plot.height() * (high - low))

    def frame_all(self):
        """Every key and the whole cue in view, with room around."""
        duration = self.duration()
        times, values = [0.0, duration], []
        for path in self.shown() or self.paths():
            kind = self.kind(path)
            for key in self.track(path):
                times.append(keyframes.key_time(key, duration))
            for step in range(81):
                at = duration * step / 80.0
                values.append(keyframes.scalar(kind, keyframes.value_at(self.cue, path, at)))
            for _path, _index, _name, point, _free in self.handles():
                values.append(point[1])
        values = [value for value in values if value is not None] or [0.0]
        first, last = min(times), max(times)
        low, high = min(values), max(values)
        if high - low < 1e-6:
            low, high = low - 5, high + 5
        pad_t, pad_v = (last - first or 1.0) * 0.06, (high - low) * 0.12
        self.view = [first - pad_t, last + pad_t, low - pad_v, high + pad_v]
        self.update()

    def _follow_playhead(self):
        at = keyframe_widgets.playhead() - float(self.cue['start'])
        if at != self._playhead:
            self._playhead = at
            self.update()

    # --- painting ---------------------------------------------------------------
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        plot = self.plot()
        ink = theme.ink(QColor('#c8d3dc'))
        faint = QColor(ink)
        faint.setAlpha(28)
        painter.fillRect(self.rect(), theme.surface(QColor('#1b2329')))
        painter.fillRect(plot, theme.surface(QColor('#222c33')))
        first, last, low, high = self.view
        duration = self.duration()
        # Outside the cue: darker.
        outside = theme.surface(QColor('#161c21'))
        left, right = self.to_screen(0, 0).x(), self.to_screen(duration, 0).x()
        painter.fillRect(QRectF(plot.left(), plot.top(), max(0, left - plot.left()), plot.height()), outside)
        painter.fillRect(QRectF(right, plot.top(), max(0, plot.right() - right), plot.height()), outside)
        font = QFont(self.font())
        font.setPointSizeF(max(7.0, font.pointSizeF() - 1))
        painter.setFont(font)
        # The grid and its numbers.
        step = _nice_step(last - first, plot.width(), 70)
        t = math.ceil(first / step) * step
        while t <= last:
            x = self.to_screen(t, 0).x()
            painter.setPen(QPen(faint, 1))
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            painter.setPen(ink)
            painter.drawText(QRectF(x - 40, plot.bottom() + 3, 80, RULER - 4), Qt.AlignCenter, _number(t) + ' s')
            t += step
        step = _nice_step(high - low, plot.height(), 34)
        v = math.ceil(low / step) * step
        while v <= high:
            y = self.to_screen(0, v).y()
            painter.setPen(QPen(faint, 1))
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            painter.setPen(ink)
            painter.drawText(QRectF(0, y - 8, SCALE - 6, 16), Qt.AlignRight | Qt.AlignVCenter, _number(v))
            v += step
        painter.save()
        painter.setClipRect(plot)
        # The curves.
        for path in self.shown():
            kind, color = self.kind(path), QColor(self.dialog.color(path))
            curve = QPainterPath()
            columns = int(plot.width())
            for column in range(columns + 1):
                at = first + (last - first) * column / max(columns, 1)
                value = keyframes.scalar(kind, keyframes.value_at(self.cue, path, min(max(at, 0.0), duration)))
                point = self.to_screen(at, value)
                curve.moveTo(point) if column == 0 else curve.lineTo(point)
            painter.setPen(QPen(color, 2 if path == self.dialog.active else 1.4))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(curve)
        # The handles of the selected keys.
        for path, index, _name, point, free in self.handles():
            key_point = self.to_screen(*self.key_point(path, index))
            handle = self.to_screen(*point)
            pen = QPen(ink, 1, Qt.SolidLine if free else Qt.DashLine)
            painter.setPen(pen)
            painter.drawLine(key_point, handle)
            painter.setBrush(theme.ink(QColor('#ffffff')) if free else Qt.NoBrush)
            painter.drawEllipse(handle, HANDLE_RADIUS, HANDLE_RADIUS)
        # The keys.
        for path in self.shown():
            color = QColor(self.dialog.color(path))
            for index in range(len(self.track(path))):
                point = self.to_screen(*self.key_point(path, index))
                chosen = (path, index) in self.selected
                painter.setPen(QPen(QColor('#000000'), 1.2))
                painter.setBrush(QColor('#ffb340') if chosen else color.darker(110))
                painter.drawEllipse(point, KEY_RADIUS + (1 if chosen else 0), KEY_RADIUS + (1 if chosen else 0))
        # The playhead.
        if self._playhead is not None:
            x = self.to_screen(self._playhead, 0).x()
            painter.setPen(QPen(QColor('#4f8fe6'), 1.6))
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
        if self._drag and self._drag['what'] == 'box':
            rect = QRectF(self._drag['origin'], self._drag['at']).normalized()
            painter.setPen(QPen(ink, 1, Qt.DashLine))
            fill = QColor(ink)
            fill.setAlpha(24)
            painter.setBrush(fill)
            painter.drawRect(rect)
        painter.restore()
        if self._playhead is not None:
            x = self.to_screen(self._playhead, 0).x()
            if plot.left() <= x <= plot.right():
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor('#4f8fe6'))
                painter.drawRoundedRect(QRectF(x - 24, plot.bottom() + 2, 48, RULER - 4), 3, 3)
                painter.setPen(QColor('#ffffff'))
                painter.drawText(QRectF(x - 24, plot.bottom() + 2, 48, RULER - 4), Qt.AlignCenter,
                                 _number(self._playhead))
        painter.end()

    # --- finding what is under the mouse -------------------------------------
    def handle_at(self, point):
        for path, index, name, place, _free in self.handles():
            handle = self.to_screen(*place)
            if (handle - self.to_screen(*self.key_point(path, index))).manhattanLength() <= KEY_RADIUS + 2:
                continue            # one on its key (an ease-out's start): the key is what is taken
            if (handle - point).manhattanLength() <= GRAB:
                return path, index, name
        return None

    def key_at(self, point):
        best = None
        for path in self.shown():
            for index in range(len(self.track(path))):
                distance = (self.to_screen(*self.key_point(path, index)) - point).manhattanLength()
                if distance <= GRAB and (best is None or distance < best[0]):
                    best = (distance, path, index)
        return best[1:] if best else None

    def nearest_curve(self, point):
        """The shown path whose curve passes nearest `point`, or None."""
        at, _value = self.to_graph(point)
        at = min(max(at, 0.0), self.duration())
        best = None
        for path in self.shown():
            value = keyframes.scalar(self.kind(path), keyframes.value_at(self.cue, path, at))
            distance = abs(self.to_screen(at, value).y() - point.y())
            if best is None or distance < best[0]:
                best = (distance, path)
        return best[1] if best else None

    # --- the mouse --------------------------------------------------------------
    def snap(self, seconds):
        """`seconds` from the cue's start on its grid of frames, as keys are put."""
        fps = keyframe_widgets.frame_rate()
        start = float(self.cue['start'])
        return round(round((start + seconds) * fps) / fps - start, 6)

    def mousePressEvent(self, event):
        point = event.position()
        self.setFocus()
        if event.button() == Qt.MiddleButton:
            self._drag = {'what': 'pan', 'origin': point, 'view': list(self.view)}
            return
        if event.button() == Qt.RightButton:
            found = self.key_at(point)
            if found and found not in self.selected:
                self.selected = {found}
                self.selection_changed.emit()
            self.dialog.context_menu(self.mapToGlobal(point.toPoint()))
            return
        if event.button() != Qt.LeftButton:
            return
        if point.y() > self.plot().bottom():
            self._drag = {'what': 'scrub'}
            self._scrub(point)
            return
        handle = self.handle_at(point)
        if handle is not None:
            self._drag = {'what': 'handle', 'handle': handle, 'origin': point, 'started': False}
            return
        found = self.key_at(point)
        if found is not None:
            if event.modifiers() & Qt.ShiftModifier:
                self.selected ^= {found}
            elif found not in self.selected:
                self.selected = {found}
            self.dialog.active = found[0]
            self.selection_changed.emit()
            self.update()
            self._drag = {'what': 'keys', 'origin': point, 'started': False, 'chosen': set(self.selected),
                          'tracks': {path: copy.deepcopy(self.track(path)) for path in self.paths()}}
            return
        if not event.modifiers() & Qt.ShiftModifier:
            self.selected = set()
            self.selection_changed.emit()
        self._drag = {'what': 'box', 'origin': point, 'at': point, 'base': set(self.selected)}
        self.update()

    def mouseMoveEvent(self, event):
        drag, point = self._drag, event.position()
        if drag is None:
            over = self.handle_at(point) or self.key_at(point)
            self.setCursor(Qt.PointingHandCursor if over else Qt.ArrowCursor)
            return
        if drag['what'] == 'pan':
            first, last, low, high = drag['view']
            plot = self.plot()
            dt = (point.x() - drag['origin'].x()) / plot.width() * (last - first)
            dv = (point.y() - drag['origin'].y()) / plot.height() * (high - low)
            self.view = [first - dt, last - dt, low + dv, high + dv]
            self.update()
        elif drag['what'] == 'scrub':
            self._scrub(point)
        elif drag['what'] == 'box':
            drag['at'] = point
            rect = QRectF(drag['origin'], point).normalized()
            inside = {(path, index) for path in self.shown() for index in range(len(self.track(path)))
                      if rect.contains(self.to_screen(*self.key_point(path, index)))}
            self.selected = drag['base'] | inside
            self.selection_changed.emit()
            self.update()
        elif drag['what'] == 'keys':
            if not drag['started'] and (point - drag['origin']).manhattanLength() < 3:
                return
            drag['started'] = True
            self._move_keys(drag, point, event.modifiers())
        elif drag['what'] == 'handle':
            if not drag['started'] and (point - drag['origin']).manhattanLength() < 2:
                return
            drag['started'] = True
            self._move_handle(drag['handle'], point, bool(event.modifiers() & Qt.AltModifier))

    def mouseReleaseEvent(self, event):
        if self._drag and self._drag['what'] == 'box':
            self._drag = None
            self.update()
            return
        self._drag = None

    def mouseDoubleClickEvent(self, event):
        point = event.position()
        if event.button() != Qt.LeftButton or not self.plot().contains(point) or self.key_at(point):
            return
        path = self.nearest_curve(point)
        if path is None:
            return
        at, value = self.to_graph(point)
        at = min(max(self.snap(at), 0.0), self.duration())
        self.dialog.add_key(path, at, value)

    def wheelEvent(self, event):
        steps = event.angleDelta().y() / 120.0 or event.angleDelta().x() / 120.0
        if not steps:
            return
        first, last, low, high = self.view
        at, value = self.to_graph(event.position())
        if event.modifiers() & Qt.ShiftModifier:
            shift = (last - first) * 0.1 * steps
            self.view = [first - shift, last - shift, low, high]
        elif event.modifiers() & Qt.ControlModifier:
            factor = 0.85 ** steps
            self.view = [first, last, value - (value - low) * factor, value + (high - value) * factor]
        else:
            factor = 0.85 ** steps
            self.view = [at - (at - first) * factor, at + (last - at) * factor, low, high]
        self.update()
        event.accept()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Delete, Qt.Key_Backspace, Qt.Key_X):
            self.dialog.delete_keys()
        elif event.key() == Qt.Key_Home:
            self.frame_all()
        elif event.key() == Qt.Key_A and event.modifiers() & Qt.ControlModifier:
            self.selected = {(path, index) for path in self.shown() for index in range(len(self.track(path)))}
            self.selection_changed.emit()
            self.update()
        else:
            super().keyPressEvent(event)

    def _scrub(self, point):
        at = min(max(self.to_graph(point)[0], 0.0), self.duration())
        self.dialog.seek(at)

    # --- moving -------------------------------------------------------------------
    def _move_keys(self, drag, point, modifiers):
        first, last, low, high = self.view
        plot = self.plot()
        dx, dy = point.x() - drag['origin'].x(), point.y() - drag['origin'].y()
        if modifiers & Qt.ShiftModifier:
            dx, dy = (dx, 0) if abs(dx) >= abs(dy) else (0, dy)
        dt = dx / plot.width() * (last - first)
        dv = -dy / plot.height() * (high - low)
        duration = self.duration()
        moved = set()
        for path, original in drag['tracks'].items():
            chosen = [index for (p, index) in drag['chosen'] if p == path and index < len(original)]
            if not chosen:
                continue
            kind = self.kind(path)
            keys = copy.deepcopy(original)
            for index in chosen:
                key = keys[index]
                at = self.snap(keyframes.key_time(original[index], duration) + dt)
                at = min(max(at, 0.0), duration) if key.get('from') == keyframes.FROM_END else max(at, 0.0)
                key['t'] = round(duration - at, 6) if key.get('from') == keyframes.FROM_END else at
                amount = keyframes.scalar(kind, original[index]['value']) + dv
                key['value'] = keyframes.from_scalar(kind, amount, (original[index]['value'],))
                key['_moving'] = True
            self.dialog.write_track(path, keys)
            for index, key in enumerate(self.track(path)):
                for other in keys:
                    if other.get('_moving') and other.get('from') == key.get('from') and \
                            abs(other['t'] - key['t']) < 1e-6:
                        moved.add((path, index))
        self.selected = moved
        self.selection_changed.emit()
        self.update()

    def _move_handle(self, handle, point, broken):
        path, index, name = handle
        kind, duration = self.kind(path), self.duration()
        track = copy.deepcopy(self.track(path))
        before, after = self.neighbours(path, index)
        first, second = (index, after) if name == 'hout' else (before, index)
        self.dialog.make_free(track, kind, first, second)
        key = track[index]
        key_time = keyframes.key_time(key, duration)
        key_value = keyframes.scalar(kind, key['value'])
        at, value = self.to_graph(point)
        offset = {'t': at - key_time, 'v': value - key_value}
        key[name] = offset
        other_name = 'hin' if name == 'hout' else 'hout'
        other_segment = (before, index) if name == 'hout' else (index, after)
        if not broken and None not in other_segment and track[other_segment[0]].get('ease') == keyframes.FREE:
            # Kept in line, on the screen, its own length kept.
            other = track[index].get(other_name)
            if other is None:
                span = abs(keyframes.key_time(track[other_segment[1]], duration) -
                           keyframes.key_time(track[other_segment[0]], duration))
                other = {'t': (span if other_name == 'hout' else -span) / 3.0, 'v': 0.0}
            origin = self.to_screen(key_time, key_value)
            here = self.to_screen(key_time + offset['t'], key_value + offset['v']) - origin
            there = self.to_screen(key_time + other['t'], key_value + other['v']) - origin
            length, reach = math.hypot(here.x(), here.y()), math.hypot(there.x(), there.y())
            if length > 1e-6:
                mirrored = QPointF(origin.x() - here.x() / length * reach, origin.y() - here.y() / length * reach)
                t, v = self.to_graph(mirrored)
                track[index][other_name] = {'t': t - key_time, 'v': v - key_value}
        self.dialog.write_track(path, track)
        self.update()


class AnimationDialog(utils.SimpleDialog):
    """The graph of a cue's animation, its keys fine-tuned; live, OK or Cancel."""

    def __init__(self, cue, window=None, path=None, at=None, parent=None):
        super().__init__(parent, title=_('keyframes.dialog_title'))
        self.setObjectName('animation_dialog')
        self.cue = cue
        self.host = window
        self.original = copy.deepcopy(cue.get('animation'))
        self.was_unsaved = session.UNSAVED
        self.step = None
        paths = self.paths()
        self._colors = {}
        for name in paths:
            self.color(name)
        self.active = path if path in paths else (paths[0] if paths else None)

        body = QWidget()
        row = QHBoxLayout(body)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        self.channels = QListWidget()
        self.channels.setObjectName('animation_channels')
        self.channels.setFixedWidth(170)
        for name in paths:
            item = QListWidgetItem(label_of(name))
            item.setData(Qt.UserRole, name)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked)
            item.setForeground(QColor(self.color(name)))
            self.channels.addItem(item)
        self.channels.itemChanged.connect(self._channel_shown)
        self.channels.currentItemChanged.connect(self._channel_chosen)
        row.addWidget(self.channels)

        middle = QVBoxLayout()
        middle.setSpacing(4)
        self.graph = GraphView(self)
        self.graph.selection_changed.connect(self._show_key)
        middle.addWidget(self.graph, 1)
        tools = QHBoxLayout()
        self.frame_button = QPushButton(_('keyframes.frame_all'))
        self.frame_button.setObjectName('animation_frame_all')
        self.frame_button.clicked.connect(self.graph.frame_all)
        tools.addWidget(self.frame_button)
        hint = QLabel(_('keyframes.graph_help'))
        hint.setWordWrap(True)
        hint.setObjectName('animation_hint')
        tools.addWidget(hint, 1)
        middle.addLayout(tools)
        row.addLayout(middle, 1)

        side = QWidget()
        side.setObjectName('animation_key')
        side.setFixedWidth(230)
        form = QFormLayout(side)
        form.setContentsMargins(0, 0, 0, 0)
        self.key_title = QLabel()
        self.key_title.setWordWrap(True)
        form.addRow(self.key_title)
        self.time_spin = self._spin(' s', 3)
        self.time_spin.setRange(0, 100000)
        self.time_spin.valueChanged.connect(self._set_time)
        form.addRow(_('keyframes.time'), self.time_spin)
        self.from_end = QCheckBox(_('keyframes.from_end'))
        self.from_end.toggled.connect(self._set_from_end)
        form.addRow(self.from_end)
        self.value_spin = self._spin('', 2)
        self.value_spin.setRange(-100000, 100000)
        self.value_spin.valueChanged.connect(self._set_value)
        form.addRow(_('keyframes.value'), self.value_spin)
        self.ease_box = QComboBox()
        self.ease_box.setObjectName('animation_ease')
        for ease in EASES:
            self.ease_box.addItem(_(EASE_WORDS[ease]), ease)
        self.ease_box.activated.connect(lambda _index: self.set_ease(self.ease_box.currentData()))
        form.addRow(_('keyframes.ease'), self.ease_box)
        self.handle_spins = {}
        for name, word in (('hin', 'keyframes.handle_in'), ('hout', 'keyframes.handle_out')):
            form.addRow(QLabel(_(word)))
            for part, suffix in (('t', ' s'), ('v', '')):
                spin = self._spin(suffix, 3)
                spin.setRange(-100000, 100000)
                spin.valueChanged.connect(lambda _value, n=name, p=part: self._set_handle(n, p))
                self.handle_spins[(name, part)] = spin
                form.addRow(_('keyframes.time') if part == 't' else _('keyframes.value'), spin)
        row.addWidget(side)
        self.content.layout().addWidget(body)
        self.resize(1040, 520)

        if at is not None and self.active:
            # The key double-clicked (or at the playhead), selected.
            for index, key in enumerate(self.graph.track(self.active)):
                if abs(keyframes.key_time(key, self.graph.duration()) - at) < 1e-4:
                    self.graph.selected = {(self.active, index)}
        for index in range(self.channels.count()):
            if self.channels.item(index).data(Qt.UserRole) == self.active:
                self.channels.setCurrentRow(index)
        self.graph.frame_all()
        self._show_key()

    @staticmethod
    def _spin(suffix, decimals):
        spin = QDoubleSpinBox()
        spin.setDecimals(decimals)
        spin.setSuffix(suffix)
        spin.setKeyboardTracking(False)
        return spin

    # --- the cue ----------------------------------------------------------------
    def paths(self):
        return [path for path in (keyframes.of(self.cue) or {}) if graphable(path)]

    def color(self, path):
        """A property's colour: by its place among those animated when the
        dialog opened, so it keeps it while keys come and go."""
        if path not in self._colors:
            self._colors[path] = CURVE_COLORS[len(self._colors) % len(CURVE_COLORS)]
        return self._colors[path]

    def write_track(self, path, keys):
        """The cue's track of `path` made `keys`, live: the first change of
        the dialog starts its step to undo."""
        keys = [{name: item for name, item in key.items() if not name.startswith('_')} for key in keys]
        if self.step is None:
            history.history_append()
            self.step = history.top_snapshot()
        keyframes.store(self.cue, keyframes.set_track(keyframes.of(self.cue), path, keys))
        session.set_unsaved(True)
        self._redraw_host()

    def _redraw_host(self):
        timeline = getattr(self.host, 'timeline_widget', None)
        if timeline is not None:
            timeline.update()

    def seek(self, at):
        player = getattr(self.host, 'preview_panel_player', None)
        moment = float(self.cue['start']) + at
        if player is not None:
            player.set_position(moment)
        else:
            session.SUBTITLE.position = moment
        self.graph.update()

    def make_free(self, track, kind, first, second):
        """The segment from key `first` to key `second` of `track` (changed in
        place) eased free, drawing the curve its ease drew."""
        if first is None or second is None or track[first].get('ease') == keyframes.FREE:
            return
        duration = self.graph.duration()
        out, into = keyframes.css_handles(kind, track[first], track[second], keyframes.key_time(track[first], duration),
                                          keyframes.key_time(track[second], duration))
        track[first]['ease'] = keyframes.FREE
        track[first]['hout'], track[second]['hin'] = out, into

    def add_key(self, path, at, value):
        kind = self.graph.kind(path)
        track = copy.deepcopy(self.graph.track(path))
        duration = self.graph.duration()
        before = [key for key in track if keyframes.key_time(key, duration) <= at]
        key = {'t': at, 'value': keyframes.from_scalar(kind, value, [k['value'] for k in track])}
        if before:
            ease = max(before, key=lambda k: keyframes.key_time(k, duration)).get('ease')
            if ease:
                key['ease'] = ease
        track.append(key)
        self.write_track(path, track)
        for index, found in enumerate(self.graph.track(path)):
            if found.get('from') != keyframes.FROM_END and abs(found['t'] - at) < 1e-6:
                self.graph.selected = {(path, index)}
        self.active = path
        self._show_key()
        self.graph.update()

    def delete_keys(self):
        for path in self.paths():
            chosen = {index for (p, index) in self.graph.selected if p == path}
            if chosen:
                self.write_track(path, [key for index, key in enumerate(self.graph.track(path)) if index not in chosen])
        self.graph.selected = set()
        self._refresh_channels()
        self._show_key()
        self.graph.update()

    def set_ease(self, ease):
        """Each selected key's way into its next key `ease`; turned free, the
        curve kept as it was."""
        for path in self.paths():
            chosen = [index for (p, index) in self.graph.selected if p == path]
            if not chosen:
                continue
            kind = self.graph.kind(path)
            track = copy.deepcopy(self.graph.track(path))
            for index in chosen:
                _before, after = self.graph.neighbours(path, index)
                if ease == keyframes.FREE:
                    self.make_free(track, kind, index, after)
                    track[index]['ease'] = keyframes.FREE
                    continue
                if track[index].get('ease') == keyframes.FREE:
                    track[index].pop('hout', None)
                    if after is not None:
                        track[after].pop('hin', None)
                track[index].pop('ease', None)
                if ease and ease != keyframes.LINEAR:
                    track[index]['ease'] = ease
            self.write_track(path, track)
        self._show_key()
        self.graph.update()

    def context_menu(self, where):
        menu = QMenu(self)
        chosen = bool(self.graph.selected)
        for ease in EASES:
            action = menu.addAction(_(EASE_WORDS[ease]))
            action.setEnabled(chosen)
            action.triggered.connect(lambda _checked=False, e=ease: self.set_ease(e))
        menu.addSeparator()
        action = menu.addAction(_('keyframes.delete_keys'))
        action.setEnabled(chosen)
        action.triggered.connect(self.delete_keys)
        menu.addAction(_('keyframes.frame_all'), self.graph.frame_all)
        menu.exec(where)

    # --- the channels ---------------------------------------------------------
    def _refresh_channels(self):
        present = set(self.paths())
        for index in reversed(range(self.channels.count())):
            if self.channels.item(index).data(Qt.UserRole) not in present:
                self.channels.takeItem(index)

    def _channel_shown(self, item):
        path = item.data(Qt.UserRole)
        if item.checkState() == Qt.Checked:
            self.graph.hidden.discard(path)
        else:
            self.graph.hidden.add(path)
            self.graph.selected = {chosen for chosen in self.graph.selected if chosen[0] != path}
            self._show_key()
        self.graph.update()

    def _channel_chosen(self, item, _previous=None):
        if item is not None:
            self.active = item.data(Qt.UserRole)
            self.graph.update()

    # --- the selected key -----------------------------------------------------
    def _one(self):
        """(path, index) of the one key selected, or None."""
        return next(iter(self.graph.selected)) if len(self.graph.selected) == 1 else None

    def _show_key(self):
        one = self._one()
        widgets = [self.time_spin, self.from_end, self.value_spin] + list(self.handle_spins.values())
        for widget in widgets:
            widget.blockSignals(True)
        self.ease_box.blockSignals(True)
        count = len(self.graph.selected)
        self.ease_box.setEnabled(count > 0)
        for widget in widgets:
            widget.setEnabled(one is not None)
        if one is None:
            self.key_title.setText(_('keyframes.no_key') if not count else _('keyframes.keys_selected').format(count=count))
            eases = {self.graph.track(p)[i].get('ease') or keyframes.LINEAR for p, i in self.graph.selected
                     if i < len(self.graph.track(p))}
            if len(eases) == 1:
                self._show_ease(eases.pop())
        else:
            path, index = one
            kind = self.graph.kind(path)
            key = self.graph.track(path)[index]
            self.key_title.setText(label_of(path))
            self.time_spin.setSingleStep(1.0 / keyframe_widgets.frame_rate())
            self.time_spin.setValue(key['t'])
            self.from_end.setChecked(key.get('from') == keyframes.FROM_END)
            self.value_spin.setSuffix(UNITS.get(kind, ''))
            self.value_spin.setValue(keyframes.scalar(kind, key['value']))
            self._show_ease(key.get('ease') or keyframes.LINEAR)
            before, after = self.graph.neighbours(path, index)
            for name, neighbour in (('hin', before), ('hout', after)):
                spins = self.handle_spins[(name, 't')], self.handle_spins[(name, 'v')]
                if neighbour is None:
                    for spin in spins:
                        spin.setEnabled(False)
                        spin.setValue(0)
                    continue
                first, second = (neighbour, index) if name == 'hin' else (index, neighbour)
                out, into, _free = self.graph.segment_handles(path, first, second)
                place = into if name == 'hin' else out
                key_time, key_value = self.graph.key_point(path, index)
                spins[0].setValue(place[0] - key_time)
                spins[1].setSuffix(UNITS.get(kind, ''))
                spins[1].setValue(place[1] - key_value)
        for widget in widgets:
            widget.blockSignals(False)
        self.ease_box.blockSignals(False)

    def _show_ease(self, ease):
        index = self.ease_box.findData(ease)
        if index < 0:
            # One the menu does not offer (a curve of its own, steps): said as it is.
            self.ease_box.addItem(_('keyframes.ease_other').format(ease=ease), ease)
            index = self.ease_box.count() - 1
        self.ease_box.setCurrentIndex(index)

    def _edit_one(self, change):
        """The one selected key changed by `change(track, index, kind)`; the
        selection follows it to its place in time."""
        one = self._one()
        if one is None:
            return
        path, index = one
        track = copy.deepcopy(self.graph.track(path))
        change(track, index, self.graph.kind(path))
        track[index]['_edited'] = True
        marker = dict(track[index])
        self.write_track(path, track)
        for found, key in enumerate(self.graph.track(path)):
            if key.get('from') == marker.get('from') and abs(key['t'] - marker['t']) < 1e-6:
                self.graph.selected = {(path, found)}
        self.graph.update()
        self._show_key()

    def _set_time(self, value):
        def change(track, index, _kind):
            track[index]['t'] = round(value, 6)
        self._edit_one(change)

    def _set_from_end(self, on):
        duration = self.graph.duration()

        def change(track, index, _kind):
            at = keyframes.key_time(track[index], duration)
            track[index].pop('from', None)
            if on:
                track[index]['from'] = keyframes.FROM_END
                track[index]['t'] = round(max(duration - at, 0.0), 6)
            else:
                track[index]['t'] = round(at, 6)
        self._edit_one(change)

    def _set_value(self, value):
        def change(track, index, kind):
            track[index]['value'] = keyframes.from_scalar(kind, value, (track[index]['value'],))
        self._edit_one(change)

    def _set_handle(self, name, part):
        one = self._one()
        if one is None:
            return
        path, index = one
        before, after = self.graph.neighbours(path, index)

        def change(track, index, kind):
            first, second = (before, index) if name == 'hin' else (index, after)
            if None in (first, second):
                return
            self.make_free(track, kind, first, second)
            handle = dict(track[index].get(name) or {'t': 0.0, 'v': 0.0})
            handle[part] = self.handle_spins[(name, part)].value()
            track[index][name] = handle
        self._edit_one(change)

    def _restyle(self, _name=None):
        try:
            if self.host is not None:
                self.setStyleSheet(self.host.styleSheet())
        except RuntimeError:
            pass

    # --- OK and Cancel --------------------------------------------------------
    def accept(self):
        self._redraw_host()
        super().accept()

    def reject(self):
        """The cue's animation as it was before the dialog, and no step to undo."""
        if self.step is not None:
            keyframes.store(self.cue, copy.deepcopy(self.original))
            session.capture_changes()
            if history.top_snapshot() is self.step:
                history.ALL_HISTORY.pop()
            session.set_unsaved(self.was_unsaved)
            self.step = None
            self._redraw_host()
        super().reject()


def edit(cue, window=None, path=None, at=None):
    """Open the animation dialog on `cue`, `path` chosen and the key `at`
    seconds into it selected. Whether OK kept its changes."""
    if cue is None or not any(graphable(found) for found in (keyframes.of(cue) or {})):
        return False
    dialog = AnimationDialog(cue, window, path, at)
    return run(dialog, window)


def run(dialog, window=None):
    """Show `dialog` above `window`, movable, and wait for OK or Cancel,
    `window` disabled meanwhile. Whether it was OK."""
    dialog.setWindowModality(Qt.NonModal)
    if window is not None:
        # The look is the main window's stylesheet, which a window of its
        # own does not inherit.
        dialog.setStyleSheet(window.styleSheet())
        theme.notifier.changed.connect(dialog._restyle)
        dialog.winId()
        window_handle, own = window.windowHandle(), dialog.windowHandle()
        if window_handle is not None and own is not None:
            own.setTransientParent(window_handle)       # above it, on its screen, not attached
        middle = window.frameGeometry().center()
        dialog.move(middle.x() - dialog.width() // 2, middle.y() - dialog.height() // 2)
        window.setEnabled(False)
    loop = QEventLoop()
    dialog.finished.connect(loop.quit)
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    try:
        loop.exec()
    finally:
        if window is not None:
            window.setEnabled(True)
            try:
                theme.notifier.changed.disconnect(dialog._restyle)
            except (RuntimeError, TypeError):
                pass
    return dialog.result() == AnimationDialog.Accepted
