"""The timeline of the title editor (interface/title_editor.py): when each
layer of the title moves, as it comes in and as it goes.

`View` draws a row for each property that moves: its bar, from its first key
to its last, and the keys. The intro and the outro are in scale; the middle
between them, where the title stands as its layers are, takes a fixed strip
however long the title lasts. What moves there has the whole strip: one round
of what repeats, or the way of what goes once. `KeyPanel` has the one selected in numbers, with
the curve it goes on by. Everything is read from the code and changed in it by
modules.theme_motion, a step of the editor's undo each.

With the mouse: a key dragged changes its moment, a bar the whole of it, the
line where the intro ends or the outro starts their length; the ruler moves
the time shown. Double-click a bar for a key more; Delete takes one out.
Dragging holds to tens of milliseconds, the time shown and other keys; Shift
lets go of them.
"""

import logging
import re

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QColorDialog, QComboBox, QDoubleSpinBox, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMenu,
                               QPushButton, QScrollArea, QSizePolicy, QSpinBox, QToolTip, QVBoxLayout, QWidget)

from subtitld.interface import keyframe_widgets, theme
from subtitld.interface.subtitle_style_panel import paint_color
from subtitld.interface.translation import _
from subtitld.modules import theme_design, theme_drawing, theme_effects, theme_motion
from subtitld.modules.theme_motion import CHAR, DRIFT, IN, LINE, LOOP, MID, OUT, WHOLE, WORD

log = logging.getLogger(__name__)

NAMES = 170                     # the width of the names' column
RULER, ROW = 24, 22
MIDDLE, MOVING = 90, 220        # the strip of the middle, and with something moving in it
KEY = 5.0                       # half a key's width
GRAB = 7
SNAP = 6                        # pixels
BAR, STAGGER = '#f0c060', '#a08040'
# What each property is called: the words the properties beside it have.
PROPERTIES = {'translate': 'title_timeline.place', 'scale': 'title_timeline.scale', 'rotate': 'video_layer.place_rotation',
              'opacity': 'video_layer.place_opacity', 'color': 'units.color', 'background-color': 'title_design.fill',
              'font-size': 'units.size', 'letter-spacing': 'title_design.letter_spacing',
              'border-radius': 'title_design.corners', 'border-color': 'title_design.border_color',
              'clip-path': 'title_timeline.wipe', 'transform': 'title_timeline.movement', 'filter': 'title_effects.effects',
              'stroke-dashoffset': 'title_effects.drawn', 'offset-distance': 'title_effects.along', 'fill': 'title_design.fill',
              'stroke': 'title_effects.line_color', 'stroke-width': 'title_effects.line_width', 'fill-opacity': 'title_effects.fill_seen'}
EASES = ('linear', 'ease', 'ease-in', 'ease-out', 'ease-in-out')
EASE_WORDS = {'linear': 'keyframes.ease_linear', 'ease': 'keyframes.ease_ease', 'ease-in': 'keyframes.ease_in',
              'ease-out': 'keyframes.ease_out', 'ease-in-out': 'keyframes.ease_in_out'}
HOLD = 'steps(1, end)'
OVER = 'cubic-bezier(0.3, 1.6, 0.5, 1)'
SOFT = 'cubic-bezier(0.2, 0.8, 0.2, 1)'


def property_name(name):
    return _(PROPERTIES[name]) if name in PROPERTIES else name


def track_name(track):
    names = ', '.join(property_name(name) for name in track.names) or track.name
    each = {LINE: 'title_timeline.by_line', WORD: 'title_timeline.by_word', CHAR: 'title_timeline.by_char'}.get(track.each)
    return f'{names} ({_(each).lower()})' if each else f'{names} (::{track.each})' if track.each else names


def same_ease(one, other):
    return one == other or theme_motion.bezier_of(one) is not None and theme_motion.bezier_of(one) == theme_motion.bezier_of(other)


class View(QWidget):
    """The ruler and the rows."""

    def __init__(self, timeline):
        super().__init__()
        self.timeline = timeline
        self.setObjectName('title_timeline_view')
        self.setAccessibleName(_('title_timeline.title'))
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        font = self.font()
        font.setPixelSize(11)
        self.setFont(font)
        self.rows = []                  # [('layer', n, name) or ('track', name, {part: track})]
        self.drag = None

    # --- where everything is ------------------------------------------------------
    def strip(self):
        """The width of the middle."""
        if self.drag and self.drag.get('strip'):
            return self.drag['strip']
        moving = any(track.part == MID for row in self.rows if row[0] == 'track' for track in row[2].values())
        return max(MIDDLE, min(MOVING, (self.width() - NAMES) * 0.45)) if moving else MIDDLE

    def set_rows(self, rows):
        self.rows = rows
        self.setMinimumHeight(RULER + ROW * len(rows) + 8)
        self.update()

    def scale(self):
        """(pixels to a millisecond, where the intro, the middle and the outro
        begin)."""
        if self.drag and self.drag.get('scale'):
            return self.drag['scale']
        lengths = self.timeline.lengths()
        strip = self.strip()
        room = max(60, self.width() - NAMES - strip - 26)
        by = room / max(200, lengths[IN] + lengths[OUT])
        return by, NAMES + 8, NAMES + 8 + lengths[IN] * by, NAMES + 8 + lengths[IN] * by + strip

    def by_of(self, track):
        """Pixels to a unit of a track's own time."""
        return self.strip() / max(1, track.length) if track.part == MID else self.scale()[0]

    def x_of(self, track, time):
        _by, start, middle, leaves = self.scale()
        return {IN: start, MID: middle, OUT: leaves}[track.part] + time * self.by_of(track)

    def x_at(self, seconds):
        """Where a moment of the whole title is."""
        lengths, whole = self.timeline.lengths(), self.timeline.editor.length() * 1000
        by, start, middle, leaves = self.scale()
        time = seconds * 1000
        if time <= lengths[IN]:
            return start + time * by
        if time >= whole - lengths[OUT]:
            return leaves + (time - whole + lengths[OUT]) * by
        return middle + self.strip() * (time - lengths[IN]) / max(1, whole - lengths[IN] - lengths[OUT])

    def seconds_at(self, x):
        lengths, whole = self.timeline.lengths(), self.timeline.editor.length() * 1000
        by, start, middle, leaves = self.scale()
        if x <= middle:
            time = max(0, (x - start) / by)
        elif x >= leaves:
            time = whole - lengths[OUT] + (x - leaves) / by
        else:
            time = lengths[IN] + (x - middle) / self.strip() * (whole - lengths[IN] - lengths[OUT])
        return max(0, min(whole, time)) / 1000

    def above(self):
        """How far the rows are scrolled: the ruler stays in sight."""
        return self.timeline.area.verticalScrollBar().value()

    def row_top(self, index):
        return RULER + 4 + ROW * index

    def _times(self, track):
        """A track's keys, as the drag has them."""
        if self.drag and self.drag.get('track') == track.id and self.drag.get('times'):
            return self.drag['times']
        return [key.time for key in track.keys]

    def under(self, point):
        """(what, …) under the mouse: ('edge', part), ('ruler',), ('key',
        track, index), ('bar', track), ('name', row), ('row', row) or None."""
        x, y = point.x(), point.y()
        lengths = self.timeline.lengths()
        if y - self.above() <= RULER + 2:
            if self.timeline.can_change():
                for part, at in ((IN, self.scale()[2]), (OUT, self.scale()[3])):
                    if abs(x - at) <= GRAB - 2 and (lengths[part] or self.timeline.tracks()):
                        return 'edge', part
            return ('ruler',) if x > NAMES else None
        row = int((y - RULER - 4) // ROW)
        if not 0 <= row < len(self.rows):
            return None
        if x < NAMES:
            return 'name', row
        if self.rows[row][0] == 'track':
            near = []
            for track in self.rows[row][2].values():
                near += [(abs(self.x_of(track, t) - x), track, i) for i, t in enumerate(self._times(track))]
            near = [one for one in near if one[0] <= GRAB]
            if near:
                # Of two on top of each other, the one selected, else the nearer.
                chosen = [one for one in near if self.timeline.selected == (one[1].id, one[2])]
                _far, track, index = (chosen or sorted(near, key=lambda one: one[0]))[0]
                return 'key', track, index
            for track in self.rows[row][2].values():
                if self.x_of(track, track.begin) <= x <= self.x_of(track, self._tail(track)):
                    return 'bar', track
        return 'row', row

    def _tail(self, track):
        return max(track.end, track.last_end(self.timeline.editor.count(track.n, track.each)) if track.step else 0)

    # --- drawing ---------------------------------------------------------------------
    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        lengths, chosen = self.timeline.lengths(), self.timeline.editor.chosen
        by, start, middle, leaves = self.scale()
        right, height = leaves + lengths[OUT] * by, self.height()
        painter.fillRect(self.rect(), theme.color('#161e25'))
        dim, bright = theme.ink('#9fb3c4'), theme.ink('#e4eef6')
        line = theme.color(QColor(255, 255, 255, 26))
        painter.fillRect(QRectF(start, 0, middle - start, height), theme.color(QColor(255, 255, 255, 10)))
        painter.fillRect(QRectF(leaves, 0, right - leaves, height), theme.color(QColor(255, 255, 255, 10)))
        metrics = QFontMetrics(self.font())
        for index, row in enumerate(self.rows):
            top = self.row_top(index)
            box = QRectF(0, top, self.width(), ROW)
            if row[0] == 'layer':
                if row[1] in chosen:
                    painter.fillRect(box, theme.color(QColor(184, 206, 224, 41)))
                painter.setPen(bright)
                painter.drawText(QRectF(8, top, NAMES - 12, ROW), Qt.AlignVCenter,
                                 metrics.elidedText(row[2], Qt.ElideRight, NAMES - 14))
                continue
            painter.setPen(dim)
            painter.drawText(QRectF(22, top, NAMES - 26, ROW), Qt.AlignVCenter, metrics.elidedText(row[1], Qt.ElideRight, NAMES - 28))
            painter.setPen(QPen(line, 1))
            painter.drawLine(QPointF(NAMES, top + ROW), QPointF(self.width(), top + ROW))
            for track in row[2].values():
                self._paint_track(painter, track, top + ROW / 2)
        painter.setPen(QPen(theme.color(QColor(255, 255, 255, 70)), 1))
        for x in (middle, leaves):
            painter.drawLine(QPointF(x, 0), QPointF(x, height))
        painter.setPen(QPen(line, 1))
        painter.drawLine(QPointF(NAMES, 0), QPointF(NAMES, height))
        # The ruler, over what is scrolled under it.
        painter.save()
        painter.translate(0, self.above())
        painter.fillRect(QRectF(0, 0, self.width(), RULER), theme.color('#161e25'))
        painter.setPen(dim)
        for word, a, b in (('title_timeline.intro', start, middle), ('title_timeline.middle', middle, leaves),
                           ('title_timeline.outro', leaves, right)):
            if b - a > 20:
                painter.drawText(QRectF(a + 5, 0, b - a - 8, RULER - 4), Qt.AlignVCenter | (Qt.AlignHCenter if a == middle else Qt.AlignLeft),
                                 metrics.elidedText(_(word), Qt.ElideRight, int(b - a - 8)))
        # A tick each tenth of a second, a taller one each half.
        painter.setPen(QPen(line, 1))
        for a, length in ((start, lengths[IN]), (leaves, lengths[OUT])):
            step = next(s for s in (100, 500, 1000, 5000, 60000) if s * by >= 5 or s == 60000)
            for k in range(int(length // step) + 1):
                tall = k * step % 500 == 0
                painter.drawLine(QPointF(a + k * step * by, RULER - (7 if tall else 4)), QPointF(a + k * step * by, RULER))
        painter.drawLine(QPointF(0, RULER), QPointF(self.width(), RULER))
        painter.restore()
        x = self.x_at(self.timeline.editor.preview.at)
        painter.setPen(QPen(theme.color('#e8505a'), 1.4))
        top = self.above()
        painter.drawLine(QPointF(x, top + 4), QPointF(x, height))
        painter.setBrush(theme.color('#e8505a'))
        painter.drawPolygon([QPointF(x - 5, top + 2), QPointF(x + 5, top + 2), QPointF(x, top + 9)])

    def _paint_track(self, painter, track, y):
        times = self._times(track)
        chosen_track, chosen_key = self.timeline.selected
        mine = chosen_track == track.id
        color = QColor('#7d8b97') if track.locked else QColor(BAR)
        a, b = self.x_of(track, times[0]), self.x_of(track, times[-1])
        if track.part == MID:
            # Where the time shown is in it, and how long a round takes.
            now = self.timeline.editor.in_track(track)
            painter.setPen(QPen(theme.color('#e8505a'), 1.4))
            if now is not None and track.kind == LOOP:
                painter.drawLine(QPointF(a + now * self.by_of(track), y - 8), QPointF(a + now * self.by_of(track), y + 8))
        if track.step and not track.locked:
            tail = self.x_of(track, times[-1] + self._tail(track) - track.end)
            painter.setPen(Qt.NoPen)
            faint = QColor(color)
            faint.setAlpha(60)
            painter.setBrush(faint)
            painter.drawRoundedRect(QRectF(a, y - 4, max(2, tail - a), 8), 3, 3)
        faint = QColor(color)
        faint.setAlpha(230 if mine else 150)
        painter.setPen(Qt.NoPen)
        painter.setBrush(faint)
        painter.drawRoundedRect(QRectF(a, y - 3, max(2, b - a), 6), 3, 3)
        if track.locked:
            return
        for index, (key, time) in enumerate(zip(track.keys, times)):
            x = self.x_of(track, time)
            path = QPainterPath()
            size = KEY + (1.5 if mine and index == chosen_key else 0)
            path.addPolygon([QPointF(x, y - size), QPointF(x + size, y), QPointF(x, y + size), QPointF(x - size, y)])
            path.closeSubpath()
            painter.setPen(QPen(theme.color('#0e151b') if key.values else color, 1.2))
            painter.setBrush(QColor('#ffffff') if mine and index == chosen_key else color if key.values else theme.color('#161e25'))
            painter.drawPath(path)

    # --- the mouse --------------------------------------------------------------------
    def mousePressEvent(self, event):
        found = self.under(event.position())
        if event.button() != Qt.LeftButton or found is None:
            if found is None and event.button() == Qt.LeftButton:
                self.timeline.select(None)
            return
        editor, what = self.timeline.editor, found[0]
        if what in ('ruler', 'row'):
            if what == 'row':
                self.timeline.select(None)
            if what == 'row' and self.rows[found[1]][0] == 'track':
                editor.choose([self.timeline.layer_of(next(iter(self.rows[found[1]][2].values())).n)])
            elif what == 'ruler':
                self.drag = {'what': 'time'}
                editor.show_time(self.seconds_at(event.position().x()))
        elif what == 'name':
            row = self.rows[found[1]]
            if row[0] == 'layer':
                editor.choose([row[1]])
                self.timeline.select(None)
            else:
                track = next(iter(row[2].values()))
                self.timeline.select(track.id, -1)
        elif what == 'edge':
            self.drag = {'what': 'edge', 'part': found[1], 'from': event.position().x(), 'scale': self.scale(),
                         'was': self.timeline.lengths()[found[1]]}
        else:
            track = found[1]
            self.timeline.select(track.id, found[2] if what == 'key' else -1)
            if self.timeline.can_change() and not track.locked:
                self.drag = {'what': what, 'track': track.id, 'index': found[2] if what == 'key' else -1, 'part': track.part,
                             'kind': track.kind, 'by': self.by_of(track), 'strip': self.strip(), 'from': event.position().x(), 'was': [key.time for key in track.keys], 'moved': False}
        self.update()

    def mouseMoveEvent(self, event):
        x = event.position().x()
        if self.drag is None:
            found = self.under(event.position())
            what = found[0] if found else ''
            self.setCursor(Qt.SizeHorCursor if what in ('edge', 'key') and self.timeline.can_change() else Qt.ArrowCursor)
            self.setToolTip(self.timeline.tip(found))
            return
        drag = self.drag
        if drag['what'] == 'time':
            self.timeline.editor.show_time(self.seconds_at(x))
            return
        if not drag.get('moved') and abs(x - drag['from']) < 3:
            return
        drag['moved'] = True
        if not drag.get('scale'):
            drag['scale'] = self.scale()
        by = (x - drag['from']) / drag.get('by', drag['scale'][0])
        free = bool(event.modifiers() & Qt.ShiftModifier)
        if drag['what'] == 'edge':
            value = drag['was'] + (by if drag['part'] == IN else -by)
            drag['length'] = max(0, value if free else round(value / 10) * 10)
            said = drag['length']
        else:
            was, index = drag['was'], drag['index']
            fixed = drag['part'] == MID and (index <= 0 or drag['kind'] == DRIFT and index == len(was) - 1)
            if fixed:
                said = was[max(0, index)]       # a round has no other start, a drift goes from end to end
            elif index < 0:
                moved = max(-was[0], by)
                by = moved if free else self._held(was[0] + moved, drag) - was[0]
                drag['times'] = [t + by for t in was]
                said = drag['times'][0]
            else:
                low = was[index - 1] + 1 if index else 0
                high = was[index + 1] - 1 if index + 1 < len(was) else theme_motion.MOST
                at = max(low, min(high, was[index] + by))
                at = at if free else max(low, min(high, self._held(at, drag)))
                drag['times'] = [*was[:index], at, *was[index + 1:]]
                said = at
        QToolTip.showText(event.globalPosition().toPoint(), f'{round(said)} {"%" if drag.get("kind") == DRIFT else "ms"}', self)
        self.update()

    def _held(self, time, drag):
        """A moment held to what is near it: the time shown, another key, the
        part's own ends; else to tens of milliseconds."""
        reach = SNAP / drag['by']
        part, moment = drag['part'], self.timeline.editor.moment()
        if part == MID:
            track = self.timeline.editor.motion().track(drag['track'])
            now = self.timeline.editor.in_track(track) if track else None
            if now is not None and abs(now - time) <= reach:
                return now
            return round(time) if drag['kind'] == DRIFT else round(time / 10) * 10
        near = [0, self.timeline.lengths()[part]] + ([moment[1]] if moment and moment[0] == part else [])
        near += [key.time for track in self.timeline.tracks() if track.part == part and track.id != drag['track'] and not track.locked
                 for key in track.keys]
        best = min(near, key=lambda t: abs(t - time))
        return best if abs(best - time) <= reach else round(time / 10) * 10

    def mouseReleaseEvent(self, event):
        drag, self.drag = self.drag, None
        if drag is None or event.button() != Qt.LeftButton:
            return
        if drag['what'] == 'edge' and 'length' in drag:
            self.timeline.set_length(drag['part'], drag['length'])
        elif drag.get('times'):
            times = drag['times']
            self.timeline.edit(lambda motion, track: motion.set_times(track, times), drag['track'], drag['index'])
        self.update()

    def mouseDoubleClickEvent(self, event):
        found = self.under(event.position())
        if found and found[0] == 'bar' and not found[1].locked and self.timeline.can_change():
            self.drag = None
            track = found[1]
            time = (event.position().x() - self.x_of(track, 0)) / self.by_of(track)
            self.timeline.add_key(track, round(time) if track.kind == DRIFT else round(time / 10) * 10)
        elif found and found[0] == 'key':
            track = found[1]
            self.timeline.show_key(track, track.keys[found[2]].time)

    def contextMenuEvent(self, event):
        found = self.under(QPointF(event.pos()))
        if found and found[0] in ('key', 'bar') and not found[1].locked:
            self.timeline.select(found[1].id, found[2] if found[0] == 'key' else -1)
            self.timeline.menu(found[1], found[2] if found[0] == 'key' else -1).exec(event.globalPos())

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key_Delete, Qt.Key_Backspace):
            self.timeline.remove()
        elif key == Qt.Key_Space:
            self.timeline.editor.play_button.toggle()
        elif key in (Qt.Key_Left, Qt.Key_Right):
            by = (10 if event.modifiers() & Qt.ShiftModifier == Qt.NoModifier else 100) * (1 if key == Qt.Key_Right else -1)
            if not self.timeline.nudge(by):
                self.timeline.editor.show_time(self.timeline.editor.preview.at + by / 1000)
        else:
            super().keyPressEvent(event)


class Curve(QWidget):
    """How a key goes on to the next: its curve, with the two handles that
    bend it. Beyond the top and the bottom it goes past the value and back."""

    changed = Signal(tuple)             # the four numbers, when the mouse is let go

    def __init__(self):
        super().__init__()
        self.setObjectName('title_timeline_curve')
        self.setAccessibleName(_('keyframes.ease'))
        self.setFixedHeight(96)
        self.setMinimumWidth(120)
        self.setMouseTracking(True)
        self.ease = 'linear'
        self.numbers = (0, 0, 1, 1)
        self.held = None

    def set_ease(self, ease):
        self.ease = ease
        self.numbers = theme_motion.bezier_of(ease)
        self.held = None
        self.setVisible(self.numbers is not None)
        self.update()

    def _spot(self, x, y):
        across, down = self.width() - 24, self.height() / 2
        return QPointF(12 + x * across, self.height() * 0.75 - y * down)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), theme.color('#161e25'))
        if self.numbers is None:
            return
        painter.setPen(QPen(theme.color(QColor(255, 255, 255, 30)), 1))
        for y in (0, 1):
            painter.drawLine(self._spot(0, y), self._spot(1, y))
        a, b = self._spot(*self.numbers[:2]), self._spot(*self.numbers[2:])
        painter.setPen(QPen(theme.ink('#9fb3c4'), 1))
        painter.drawLine(self._spot(0, 0), a)
        painter.drawLine(self._spot(1, 1), b)
        path = QPainterPath(self._spot(0, 0))
        path.cubicTo(a, b, self._spot(1, 1))
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(BAR), 2))
        painter.drawPath(path)
        painter.setPen(Qt.NoPen)
        painter.setBrush(theme.ink('#e4eef6'))
        for spot in (a, b):
            painter.drawEllipse(spot, 4, 4)

    def mousePressEvent(self, event):
        if self.numbers is None or event.button() != Qt.LeftButton:
            return
        spots = [self._spot(*self.numbers[:2]), self._spot(*self.numbers[2:])]
        far = [(spot - event.position()).manhattanLength() for spot in spots]
        if min(far) <= 16:
            self.held = far.index(min(far))

    def mouseMoveEvent(self, event):
        if self.held is None:
            return
        x = max(0.0, min(1.0, (event.position().x() - 12) / max(1, self.width() - 24)))
        y = max(-0.5, min(1.5, (self.height() * 0.75 - event.position().y()) / (self.height() / 2)))
        numbers = list(self.numbers)
        numbers[self.held * 2:self.held * 2 + 2] = [round(x, 2), round(y, 2)]
        self.numbers = tuple(numbers)
        self.update()

    def mouseReleaseEvent(self, _event):
        if self.held is not None:
            self.held = None
            self.changed.emit(self.numbers)


class KeyPanel(QScrollArea):
    """The key or the track selected, in numbers."""

    def __init__(self, timeline):
        super().__init__()
        self.timeline = timeline
        self.setObjectName('title_design_properties')
        self.setFixedWidth(286)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFrameShape(QScrollArea.NoFrame)
        self.signature = None
        self.fills = []
        self.filling = False

    def refresh(self):
        track, index = self.timeline.chosen_track(), self.timeline.selected[1]
        key = track.keys[index] if track and 0 <= index < len(track.keys) else None
        last = track is not None and index == len(track.keys) - 1
        signature = (track and (track.n, track.part, track.each, track.names, bool(track.locked), bool(track.step), track.place), index, last,
                     key and tuple((name, _shape(name, key.values.get(name, ''))) for name in track.names), bool(key and key.values),
                     track is None and bool(self.timeline.tracks()))
        if signature != self.signature:
            self.signature, self.fills = signature, []
            page = QWidget()
            page.setObjectName('title_design_page')
            self.grid = QGridLayout(page)
            self.grid.setContentsMargins(8, 2, 8, 6)
            self.grid.setHorizontalSpacing(10)
            self.grid.setVerticalSpacing(6)
            self.grid.setColumnStretch(1, 1)
            self._fill_page(track, key, index, last)
            self.grid.setRowStretch(self.grid.rowCount(), 1)
            old = self.takeWidget()
            self.setWidget(page)
            if old is not None:
                old.deleteLater()
        self.filling = True
        try:
            for fill in self.fills:
                fill(track, key)
        finally:
            self.filling = False

    def _fill_page(self, track, key, index, last):
        if track is None:
            self._note(_('title_timeline.none_selected' if self.timeline.tracks() else 'title_timeline.empty'))
            return
        heading = QLabel(f'{self.timeline.name_of(track.n)}: {track_name(track)}')
        heading.setProperty('class', 'widget_label')
        heading.setWordWrap(True)
        self.grid.addWidget(heading, 0, 0, 1, 2)
        if track.locked:
            self._note(_('title_timeline.locked_loop' if track.locked == 'loop' else 'title_timeline.locked'))
            button = QPushButton(_('title_timeline.show_code'))
            button.setAutoDefault(False)
            button.clicked.connect(lambda: self.timeline.show_code())
            self.grid.addWidget(button, self.grid.rowCount(), 0, 1, 2)
            return
        if key is None and track.part == MID:
            self._note(_('title_timeline.drift_note' if track.kind == DRIFT else 'title_timeline.loop_note'))
            if track.kind == LOOP:
                self._time(_('title_timeline.round'), lambda track, _key: track.length, self.timeline.set_lasting, 20)
                self._time(_('title_timeline.starts'), lambda track, _key: track.start, self.timeline.set_from,
                           -self.timeline.lengths()[IN])
                if track.each:
                    self._time(_('title_timeline.between'), lambda track, _key: track.step,
                               lambda value: self.timeline.edit(lambda motion, track: motion.set_step(track, value)))
            return
        if key is None:
            self._time(_('title_timeline.starts'), lambda track, _key: track.start, self.timeline.set_start)
            self._time(_('title_timeline.lasts'), lambda track, _key: track.length, self.timeline.set_lasting, 1)
            if track.each:
                self._time(_('title_timeline.between'), lambda track, _key: track.step,
                           lambda value: self.timeline.edit(lambda motion, track: motion.set_step(track, value)))
            return
        drift = track.kind == DRIFT
        if not (track.part == MID and index == 0 or drift and last):
            self._time(_('keyframes.time'), lambda _track, key: key.time, self.timeline.set_key_time, unit='%' if drift else 'ms')
        if key.values:
            for name in track.names:
                if name in key.values:
                    self._value(name, key.values[name])
        else:
            self._note(_('title_timeline.own_look'))
        if not last:
            self._ease(track, index)

    def _note(self, text):
        label = QLabel(text)
        label.setProperty('class', 'units_label')
        label.setWordWrap(True)
        self.grid.addWidget(label, self.grid.rowCount(), 0, 1, 2)

    def _line(self, label, control):
        text = QLabel(label)
        text.setProperty('class', 'units_label')
        row = self.grid.rowCount()
        self.grid.addWidget(text, row, 0)
        self.grid.addWidget(control, row, 1)
        control.setAccessibleName(label)
        return control

    def _time(self, label, read, write, low=0, unit='ms'):
        spin = QSpinBox()
        spin.setRange(low, theme_motion.MOST if unit == 'ms' else 100)
        spin.setSingleStep(10 if unit == 'ms' else 1)
        spin.setSuffix(f' {unit}')
        spin.setKeyboardTracking(False)
        spin.setButtonSymbols(QSpinBox.NoButtons)
        spin.valueChanged.connect(lambda value: self.filling or write(value))
        self.fills.append(lambda track, key: spin.setValue(round(read(track, key))))
        return self._line(label, spin)

    def _number(self, label, read, write, low, high, unit, decimals=1, step=1):
        spin = QDoubleSpinBox()
        spin.setRange(low, high)
        spin.setDecimals(decimals)
        spin.setSingleStep(step)
        spin.setSuffix(f' {unit}')
        spin.setKeyboardTracking(False)
        spin.setButtonSymbols(QDoubleSpinBox.NoButtons)
        spin.valueChanged.connect(lambda value: self.filling or write(value))
        self.fills.append(lambda _track, key: spin.setValue(read(key)))
        return self._line(label, spin)

    def _value(self, name, value):
        """The controls of a key's value, by what kind it is."""
        def write(text):
            self.timeline.set_value(name, text)
        kind = _shape(name, value)
        if kind == 'place':
            unit = _unit(value)

            def part(key, axis):
                return _lengths(key.values.get(name, '0 0'))[axis]
            for axis, word in enumerate(('video_layer.place_x', 'video_layer.place_y')):
                def moved(number, axis=axis):
                    pair = list(_lengths(self.timeline.chosen_key().values.get(name, '0 0')))
                    pair[axis] = number
                    write(' '.join(f'{one:g}{unit}' if one else '0' for one in pair))
                self._number(_(word), lambda key, axis=axis: part(key, axis), moved, -9999, 9999, unit, 1 if unit == 'px' else 2,
                             1 if unit == 'px' else 0.1)
        elif kind == 'angle':
            self._number(property_name(name), lambda key: float(key.values.get(name, '0').removesuffix('deg')),
                         lambda number: write(f'{number:g}deg'), -3600, 3600, '°')
        elif kind == 'share':
            self._number(property_name(name), lambda key: float(key.values.get(name, '1')) * 100,
                         lambda number: write(f'{number / 100:g}'), 0 if 'opacity' in name else -1000, 100 if 'opacity' in name else 1000, '%',
                         0, 5)
        elif kind == 'drawn':
            self._number(property_name(name), lambda key: 100 * (1 - float(key.values.get(name, '0').removesuffix('px'))),
                         lambda number: write(f'{round(1 - number / 100, 3):g}'), 0, 100, '%', 0, 5)
        elif kind == 'way':
            self._number(property_name(name), lambda key: float(key.values.get(name, '0%').rstrip('%')),
                         lambda number: write(f'{number:g}%'), 0, 100, '%', 0, 5)
        elif kind.startswith('filters'):
            self._filters(name, value, write)
        elif kind == 'length':
            self._number(property_name(name), lambda key: theme_design.as_px(key.values.get(name, '0')) or 0,
                         lambda number: write(theme_design.px(number)), -999, 999, 'px')
        elif kind == 'color':
            button = QPushButton()
            button.setProperty('class', 'color_pick_button')
            button.setFixedWidth(80)
            button.setAutoDefault(False)

            def fill(_track, key):
                shown = theme_design.hex_color(key.values.get(name, '')) or '#00000000'
                button.setProperty('color_value', shown)
                paint_color(button, shown)

            def pick():
                found = QColorDialog.getColor(QColor(button.property('color_value')), self, options=QColorDialog.ShowAlphaChannel)
                if found.isValid():
                    write(theme_design.css_color(found.name(QColor.HexArgb)))
            button.clicked.connect(pick)
            self.fills.append(fill)
            self._line(property_name(name), button)
        else:
            edit = QLineEdit()

            def done():
                if edit.isModified() and edit.text().strip():
                    edit.setModified(False)
                    write(edit.text().strip().rstrip(';'))
            edit.editingFinished.connect(done)
            self.fills.append(lambda _track, key: edit.isModified() or edit.setText(key.values.get(name, '')))
            self._line(property_name(name), edit)

    def _filters(self, name, value, write):
        """A number for each filter a key has; a shadow is as the layer's is."""
        for one, _amount in theme_effects.filters(value):
            usual, low, high, unit = theme_effects.FILTERS[one] or (0, 0, 200, 'px')
            by, shadow = 100 if unit == '%' else 1, one == 'drop-shadow'

            def read(key, one=one, by=by, shadow=shadow, usual=usual):
                found = dict(theme_effects.filters(key.values.get(name, '')) or []).get(one)
                return (found[0][2] if shadow else found) * by if found is not None else usual * by

            def changed(number, one=one, by=by, shadow=shadow):
                found = theme_effects.filters(self.timeline.chosen_key().values.get(name, '')) or []
                write(theme_effects.css_filters([(other, amount if other != one else ((*amount[0][:2], number), amount[1]) if shadow
                                                  else number / by) for other, amount in found]))
            self._number(_(f'title_effects.{one.replace("-", "_")}'), read, changed, low * by, high * by, '°' if unit == 'deg' else unit,
                         1 if unit == 'px' else 0, 5 if unit == '%' else 1)

    def _ease(self, track, index):
        combo = QComboBox()
        combo.setObjectName('title_timeline_ease')
        for ease in EASES:
            combo.addItem(_(EASE_WORDS[ease]), ease)
        combo.addItem(_('title_timeline.ease_soft'), SOFT)
        combo.addItem(_('title_timeline.ease_over'), OVER)
        combo.addItem(_('keyframes.ease_hold'), HOLD)
        curve = Curve()

        def fill(track, _key):
            ease = track.ease_of(index)
            place = next((i for i in range(combo.count()) if same_ease(combo.itemData(i), ease)), -1)
            while combo.count() > len(EASES) + 3:
                combo.removeItem(combo.count() - 1)
            if place < 0 or place >= combo.count():
                combo.addItem(_('title_timeline.ease_own'), ease)
                place = combo.count() - 1
            combo.setCurrentIndex(place)
            curve.set_ease(ease)

        def write(ease):
            self.timeline.edit(lambda motion, track: motion.set_ease(track, index, ease))
        combo.activated.connect(lambda _index: write(combo.currentData()))
        curve.changed.connect(lambda numbers: write(theme_motion.css_bezier(numbers)))
        self.fills.append(fill)
        self._line(_('keyframes.ease'), combo)
        self.grid.addWidget(curve, self.grid.rowCount(), 0, 1, 2)


_LENGTH = re.compile(r'(-?(?:\d+\.?\d*|\.\d+))(px|em|%)?')


def _lengths(text):
    found = [_LENGTH.fullmatch(one) for one in theme_design.split_top(text if text != 'none' else '0 0', ' ')]
    return [float(one.group(1)) if one else 0.0 for one in found][:2] + [0.0] * (2 - min(2, len(found)))


def _unit(text):
    return next((one.group(2) for one in map(_LENGTH.fullmatch, theme_design.split_top(text, ' ')) if one and one.group(2)), 'px')


def _shape(name, text):
    """What kind of control a value takes; '': its text."""
    if name == 'translate':
        found = [_LENGTH.fullmatch(one) for one in theme_design.split_top(text if text != 'none' else '0 0', ' ')]
        units = {one.group(2) for one in found if one and one.group(2)}
        return 'place' if found and all(found) and len(found) <= 2 and len(units) <= 1 \
            and all(one.group(2) or float(one.group(1)) == 0 for one in found) else ''
    if name == 'rotate':
        return 'angle' if re.fullmatch(r'-?(?:\d+\.?\d*|\.\d+)deg|0', text) else ''
    if name == 'filter':
        found = theme_effects.filters(text)
        return 'filters ' + ' '.join(one for one, _amount in found) if found else ''
    if name == 'stroke-dashoffset':
        return 'drawn' if re.fullmatch(r'-?(?:\d+\.?\d*|\.\d+)(?:px)?', text) else ''
    if name == 'offset-distance':
        return 'way' if re.fullmatch(r'-?(?:\d+\.?\d*|\.\d+)%', text) else ''
    if name in ('opacity', 'scale', 'fill-opacity'):
        return 'share' if re.fullmatch(r'-?(?:\d+\.?\d*|\.\d+)', text) else ''
    if theme_design.hex_color(text):
        return 'color'
    return 'length' if name in PROPERTIES and theme_design.as_px(text) is not None else ''


class Timeline(QWidget):
    """The whole of it: the ready-made animations and the lengths above, the
    rows, and the key selected beside them."""

    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self.setObjectName('title_timeline')
        self.selected = (None, -1)              # (a track's id or None, a key's place in it or -1)
        self.in_button = QPushButton(_('title_timeline.animate_in'))
        self.middle_button = QPushButton(_('title_timeline.animate_middle'))
        self.out_button = QPushButton(_('title_timeline.animate_out'))
        head = QHBoxLayout()
        head.setSpacing(8)
        for button, part, name in ((self.in_button, IN, 'title_timeline_in'), (self.middle_button, MID, 'title_timeline_middle'),
                                   (self.out_button, OUT, 'title_timeline_out')):
            button.setObjectName(name)
            button.setAutoDefault(False)
            menu = QMenu(button)
            menu.aboutToShow.connect(lambda menu=menu, part=part: self._offer(menu, part))
            button.setMenu(menu)
            head.addWidget(button)
        # What an export will have to draw.
        self.cost = QLabel()
        self.cost.setObjectName('title_timeline_cost')
        self.cost.setProperty('class', 'units_label')
        self.cost.setToolTip(_('title_timeline.cost_tip'))
        head.addStretch(1)
        head.addWidget(self.cost)
        head.addSpacing(10)
        self.spins = {}
        for part, word in ((IN, 'title_timeline.intro'), (OUT, 'title_timeline.outro')):
            label = QLabel(_(word))
            label.setProperty('class', 'units_label')
            spin = QSpinBox()
            spin.setObjectName(f'title_timeline_{part}_length')
            spin.setRange(0, theme_motion.MOST)
            spin.setSingleStep(50)
            spin.setSuffix(' ms')
            spin.setKeyboardTracking(False)
            spin.setButtonSymbols(QSpinBox.NoButtons)
            spin.setFixedWidth(84)
            spin.setAccessibleName(_(word))
            spin.valueChanged.connect(lambda value, part=part: self.filling or self.set_length(part, value))
            self.spins[part] = spin
            head.addWidget(label)
            head.addWidget(spin)
        self.filling = False
        self.view = View(self)
        self.shown = None               # the layers scrolled to
        area = self.area = QScrollArea()
        area.setObjectName('title_timeline_area')
        area.setWidget(self.view)
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setFrameShape(QScrollArea.NoFrame)
        area.verticalScrollBar().valueChanged.connect(lambda _value: self.view.update())
        self.keys = KeyPanel(self)
        body = QHBoxLayout()
        body.setSpacing(10)
        body.addWidget(area, 1)
        body.addWidget(self.keys)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        column.addLayout(head)
        column.addLayout(body, 1)
        self.setMinimumHeight(150)

    # --- what the file has -------------------------------------------------------------
    def tracks(self):
        return self.editor.motion().tracks()

    def lengths(self):
        return self.editor.motion().lengths()

    def can_change(self):
        return self.editor.ok

    def chosen_track(self):
        return self.editor.motion().track(self.selected[0]) if self.selected[0] else None

    def chosen_key(self):
        track = self.chosen_track()
        return track.keys[self.selected[1]] if track and 0 <= self.selected[1] < len(track.keys) else None

    def layer_of(self, n):
        """The layer an element is, or is in."""
        layers = {layer.n for layer in self.editor.preview.layers}
        element = self.editor.design().elements[n]
        while element is not None:
            number = self.editor.design().number_of(element)
            if number in layers:
                return number
            element = element.parent
        return n

    def name_of(self, n):
        from subtitld.interface.title_design import layer_name
        design = self.editor.design()
        layer = design.layer(self.layer_of(n))
        return layer_name(design, layer) if layer else design.elements[n].tag

    def refresh(self):
        """The rows for the file as it is now."""
        if self.editor.theme is None or not self.editor.has_layers():
            return
        tracks = self.tracks()
        if self.selected[0] and self.chosen_track() is None:
            self.selected = (None, -1)
        rows, by_layer = [], {}
        for track in tracks:
            by_layer.setdefault(self.layer_of(track.n), []).append(track)
        for n in self.editor.chosen:
            by_layer.setdefault(n, [])
        for n in sorted(by_layer):
            rows.append(('layer', n, self.name_of(n)))
            found = {}
            for track in by_layer[n]:
                key, again = (track.n, track.each, track.names), 0
                while track.part in found.get((*key, again), {}):
                    again += 1
                found.setdefault((*key, again), {})[track.part] = track
            rows += [('track', track_name(next(iter(both.values()))), both) for both in found.values()]
        self.view.set_rows(rows)
        self._show_rows()
        self.filling = True
        for part, spin in self.spins.items():
            spin.setValue(self.lengths()[part])
        self.filling = False
        one = len(self.editor.chosen) == 1
        for button in (self.in_button, self.middle_button, self.out_button):
            button.setEnabled(one and self.editor.ok)
            button.setToolTip('' if one else _('title_timeline.choose_layer'))
        self.keys.refresh()
        self.show_cost()

    def show_cost(self):
        """How many pictures an export draws, when the page has said what moves."""
        editor = self.editor
        if editor.preview.playing:
            return                          # the pictures come as they can
        found = editor.cost()
        if found:
            self.cost.setText(_('title_timeline.cost').format(pictures=found[0], seconds=max(1, round(found[1]))))
        elif editor.theme is None or not editor.theme.timing:
            self.cost.setText('')

    def _show_rows(self):
        wanted = (list(self.editor.chosen), self.selected[0])
        if self.shown != wanted:
            self.shown = wanted
            QTimer.singleShot(0, self, self._scroll)

    def _scroll(self):
        """The rows of the layer selected in sight, and of them the track
        selected."""
        mine = [i for i, row in enumerate(self.view.rows) if row[0] == 'layer' and row[1] in self.editor.chosen]
        if mine:
            last = next((i for i in range(mine[0] + 1, len(self.view.rows)) if self.view.rows[i][0] == 'layer'), len(self.view.rows))
            self.area.ensureVisible(0, self.view.row_top(last), 0, 0)
            self.area.ensureVisible(0, self.view.row_top(mine[0]) - RULER - 4, 0, 0)
        for i, row in enumerate(self.view.rows):
            if row[0] == 'track' and self.selected[0] in [track.id for track in row[2].values()]:
                self.area.ensureVisible(0, self.view.row_top(i + 1), 0, 0)
                self.area.ensureVisible(0, self.view.row_top(i) - RULER - 4, 0, 0)

    def select(self, id_, index=-1):
        self.selected = (id_, index)
        if id_:
            n = self.layer_of(id_[0])
            if self.editor.chosen != [n]:
                self.editor.choose([n])
        self.keys.refresh()
        self._show_rows()
        self.view.update()

    def tip(self, found):
        if not found or found[0] not in ('key', 'bar', 'edge', 'name'):
            return ''
        if found[0] == 'edge':
            return _('title_timeline.edge_tip')
        if found[0] == 'name':
            return self.view.rows[found[1]][2] if self.view.rows[found[1]][0] == 'layer' else self.view.rows[found[1]][1]
        track = found[1]
        if track.locked:
            return _('title_timeline.locked_loop' if track.locked == 'loop' else 'title_timeline.locked')
        if found[0] == 'bar':
            if track.part == MID:
                return f'{track_name(track)}\n{_("title_timeline.drift_note" if track.kind == DRIFT else "title_timeline.loop_note")}' \
                    + (f' {round(track.length)} ms' if track.kind == LOOP else '')
            return f'{track_name(track)}\n{round(track.start)} – {round(track.end)} ms'
        key = track.keys[found[2]]
        values = '\n'.join(f'{property_name(name)}: {value}' for name, value in key.values.items())
        return f'{round(key.time)} {"%" if track.kind == DRIFT else "ms"}\n{values or _("title_timeline.own_look")}'

    # --- changes -------------------------------------------------------------------------
    def edit(self, does, id_=None, index=None):
        """`does(motion, track)` on the code, a step of its undo. It gives the
        track as it is then, or (it, a key's place), or None when it is gone."""
        id_ = id_ or self.selected[0]
        index = self.selected[1] if index is None else index
        result = []

        def run(design):
            motion = theme_motion.Motion(design)
            track = motion.track(id_)
            if track is None:
                return
            result.append(does(motion, track))
            motion.fit(id_[1], self.editor.count)
        self.editor.change(run)
        if result:
            found = result[0]
            track, index = found if isinstance(found, tuple) else (found, index)
            self.selected = (track.id if track else None, index if track else -1)
        self.refresh()

    def set_length(self, part, value):
        self.editor.change(lambda design: theme_motion.Motion(design).set_length(part, value))
        self.refresh()

    def set_start(self, value):
        self.edit(lambda motion, track: motion.set_times(track, [key.time - track.start + value for key in track.keys]))

    def set_from(self, value):
        self.edit(lambda motion, track: motion.set_from(track, value))

    def set_lasting(self, value):
        self.edit(lambda motion, track: motion.set_times(track, [track.begin + key.at * value for key in track.keys]))

    def set_key_time(self, value):
        index = self.selected[1]

        def does(motion, track):
            times = [key.time for key in track.keys]
            low = times[index - 1] + 1 if index else 0
            high = times[index + 1] - 1 if index + 1 < len(times) else theme_motion.MOST
            times[index] = max(low, min(high, value))
            return motion.set_times(track, times)
        self.edit(does)

    def set_value(self, name, text):
        index = self.selected[1]
        self.edit(lambda motion, track: motion.set_value(track, index, name, text))

    def nudge(self, by):
        track, index = self.chosen_track(), self.selected[1]
        if track is None or track.locked or not self.can_change():
            return False
        if index >= 0:
            self.set_key_time(track.keys[index].time + (by / 10 if track.kind == DRIFT else by))
        elif track.part == MID:
            if track.kind == DRIFT:
                return False
            self.set_from(track.start + by)
        else:
            self.set_start(max(0, track.start + by))
        return True

    def add_key(self, track, time):
        look = self.editor.look(track.n) if not track.each else {}
        self.edit(lambda motion, track: motion.add_key(track, time, None, look), track.id, 0)

    def remove(self):
        track, index = self.chosen_track(), self.selected[1]
        if track is None or track.locked or not self.can_change():
            return
        if index >= 0:
            self.edit(lambda motion, track: (motion.remove_key(track, index), -1))
        else:
            self.edit(lambda motion, track: motion.remove(track))

    def show_key(self, track, time):
        """The moment of a key, shown."""
        start = 0 if track.part == IN else self.editor.length() * 1000 - self.lengths()[OUT]
        if track.part == MID:
            # Short of the outro, which has the moment it starts at.
            start, middle = self.lengths()[IN], self.editor.middle()
            time = min(middle - 1, time / 100 * middle if track.kind == DRIFT else max(0, track.start) + min(time, track.length - 1))
        self.editor.show_time((start + time) / 1000)

    def show_code(self):
        track = self.chosen_track()
        rule = self.editor.design().doc.keyframes().get(track.name) if track else None
        if rule is not None:
            self.editor._to_line(self.editor.design().doc.line(rule.start))

    def menu(self, track, index):
        menu = QMenu(self)
        if 0 <= index < len(track.keys) - 1:
            eases = menu.addMenu(_('keyframes.ease'))
            for ease, word in [(one, EASE_WORDS[one]) for one in EASES] + [
                    (SOFT, 'title_timeline.ease_soft'), (OVER, 'title_timeline.ease_over'), (HOLD, 'keyframes.ease_hold')]:
                action = eases.addAction(_(word), lambda ease=ease: self.edit(lambda motion, track: motion.set_ease(track, index, ease)))
                action.setCheckable(True)
                action.setChecked(same_ease(track.ease_of(index), ease))
        if index >= 0:
            menu.addAction(_('title_timeline.go_to'), lambda: self.show_key(track, track.keys[index].time))
            if track.keys[index].values:
                menu.addAction(_('title_timeline.remove_key'), self.remove)
        menu.addAction(_('title_timeline.remove_track'), lambda: self.edit(lambda motion, track: motion.remove(track)))
        return menu

    # --- ready-made --------------------------------------------------------------------------
    def _offer(self, menu, part):
        """The ready-made animations for the layer selected."""
        menu.clear()
        if len(self.editor.chosen) != 1:
            return
        n = self.editor.chosen[0]
        motion = self.editor.motion()
        inside = [m for m in motion._holders() if self.layer_of(m) == n]
        if part == MID:
            self._offer_middle(menu, n, inside)
            return
        drawn = theme_drawing.path_number(self.editor.design(), n) >= 0
        ways = [(WHOLE, None)] + ([(LINE, 'title_timeline.by_line'), (WORD, 'title_timeline.by_word'),
                                   (CHAR, 'title_timeline.by_char')] if inside else [])
        for each, word in ways:
            into = menu.addMenu(_(word)) if word else menu
            for name, kind in theme_motion.PRESETS.items():
                if kind.get('each') or each and kind.get('whole') or kind.get('drawn') and not drawn:
                    continue
                into.addAction(_(f'title_timeline.preset_{name}'),
                               lambda name=name, each=each: self.apply_preset(part, name, each))
            if word is None:
                menu.addSeparator()
        if inside:
            menu.addAction(_('title_timeline.preset_typewriter'), lambda: self.apply_preset(part, 'typewriter', CHAR))
            menu.addSeparator()
        action = menu.addAction(_('title_timeline.preset_none'), lambda: self.apply_preset(part, ''))
        action.setEnabled(bool([t for t in self.tracks() if t.part == part and self.layer_of(t.n) == n]))

    def _offer_middle(self, menu, n, inside):
        for kind, word in ((LOOP, 'title_timeline.repeat'), (DRIFT, 'title_timeline.once')):
            menu.addSeparator()
            menu.addAction(_(word)).setEnabled(False)       # what the ones below do
            ways = [(WHOLE, None)] + ([(LINE, 'title_timeline.by_line'), (WORD, 'title_timeline.by_word'),
                                       (CHAR, 'title_timeline.by_char')] if inside and kind == LOOP else [])
            for each, said in ways:
                into = menu.addMenu(_(said)) if said else menu
                for name, one in theme_motion.MIDDLES.items():
                    if one['kind'] == kind and not (each and one.get('whole')):
                        into.addAction(_(f'title_timeline.preset_{name}'),
                                       lambda name=name, each=each: self.apply_preset(MID, name, each))
        menu.addSeparator()
        action = menu.addAction(_('title_timeline.preset_none'), lambda: self.apply_preset(MID, ''))
        action.setEnabled(bool([t for t in self.tracks() if t.part == MID and self.layer_of(t.n) == n]))

    def apply_preset(self, part, name, each=WHOLE):
        n = self.editor.chosen[0]
        motion = self.editor.motion()
        inside = [m for m in motion._holders() if self.layer_of(m) == n]
        made = []

        def does(design):
            motion = theme_motion.Motion(design)
            on = inside[0] if each and inside else n
            for one in {n, *inside} - {on}:
                motion.clear(one, part)
            made.extend(track.id for track in motion.preset(on, part, name, each, self.editor.count))
            if part != MID:
                motion.fit(part, self.editor.count)
        self.editor.change(does)
        self.selected = (made[0], -1) if made else (None, -1)
        self.refresh()
        if name:
            self.play(part)

    def play(self, part):
        """The part just changed, once, in the preview."""
        editor, lengths = self.editor, self.lengths()
        if part == MID:
            loops = [t.length for t in self.tracks() if t.id == self.selected[0] and t.kind == LOOP]
            most = editor.middle() / 1000
            editor.play_once(lengths[IN] / 1000, min(most, loops[0] * 2 / 1000) if loops else most)
            return
        start = 0 if part == IN else max(0, editor.length() - lengths[OUT] / 1000 - 0.2)
        editor.play_once(start, lengths[part] / 1000 + 0.3)
