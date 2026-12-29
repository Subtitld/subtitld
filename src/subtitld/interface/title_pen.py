"""The pen of the title editor: a path drawn on the picture, or the points of
one that is there held and moved.

`Pen` stands in for the canvas's own mouse and keys (interface/title_canvas.py)
while it is on. It knows places on the stage only; what the path is of (a
drawing, a mask, the way a layer moves along) is the editor's to say, which
hears of it by `tried`, while the mouse is down, `done`, each time it is let
go of a change, and `left`, when the pen is put down.

Drawing: a click is a corner, a drag a curve; the first point again closes
it, a double click or Enter ends it, Backspace takes the last point back and
Escape all of it. Changing: a point or a handle is dragged (Alt: a handle
without the one across), a double click on the line puts a point there and on
a point makes a corner of a curve or a curve of a corner, Delete takes the
point out, and a press anywhere else, Enter or Escape ends it.
"""

import math

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainterPath, QPen

from subtitld.modules import theme_path
from subtitld.modules.theme_path import Node, Path

GRAB = 9
POINT = 4.0
INK, LINE = QColor('#ffffff'), QColor('#3ddc84')


def painted(canvas, path):
    """A path of the stage as Qt draws it, where the canvas has it."""
    out = QPainterPath()
    if not path.nodes:
        return out
    out.moveTo(canvas.on_screen(path.nodes[0].at))
    for one, other in theme_path.lines(path):
        out.cubicTo(canvas.on_screen(one.after or one.at), canvas.on_screen(other.before or other.at), canvas.on_screen(other.at))
    if path.closed:
        out.closeSubpath()
    return out


def paint_line(painter, canvas, path, dashed=False):
    painter.setBrush(Qt.NoBrush)
    for color, width in ((QColor(0, 0, 0, 110), 3.4), (LINE, 1.6)):
        painter.setPen(QPen(color, width, Qt.DashLine if dashed else Qt.SolidLine))
        painter.drawPath(painted(canvas, path))


class Pen(QObject):
    tried = Signal(object)              # the path as it is while the mouse is down
    done = Signal(object)               # and once it is let go; when drawing, the whole of it
    left = Signal()

    def __init__(self, canvas, path=None, drawing=True, fixed=0, may_close=True):
        """`fixed`: how many of the first points stay where they are."""
        super().__init__(canvas)
        self.canvas, self.drawing, self.fixed, self.may_close = canvas, drawing, fixed, may_close
        self.path = path or Path()
        self.chosen = -1
        self.held = None                # {'what': 'at', 'before' or 'after', 'index'}
        self.mouse = None               # where the mouse is, on the stage

    # --- what is where -----------------------------------------------------
    def _far(self, point, position):
        spot = self.canvas.on_screen(point)
        return math.hypot(spot.x() - position.x(), spot.y() - position.y())

    def under(self, position):
        """('at', 'before' or 'after', a point's place) under the mouse; None."""
        found = []
        for index, node in enumerate(self.path.nodes):
            for rank, what in enumerate(('at', 'before', 'after')):
                point = getattr(node, what)
                if point is not None and self._far(point, position) <= GRAB and not (what == 'at' and index < self.fixed):
                    # A handle lying on its point: the point.
                    found.append((round(self._far(point, position)), rank, index, what))
        return (found and min(found)[3], min(found)[2]) if found else None

    def on_line(self, position):
        near = theme_path.nearest(self.path, self.canvas.on_stage(position)) if len(self.path.nodes) > 1 else None
        return near if near and near[0] * self.canvas.scale() <= GRAB - 2 else None

    def _closes(self, position):
        nodes = self.path.nodes
        return self.may_close and len(nodes) > 1 and (len(nodes) > 2 or nodes[-1].after is not None or nodes[0].after is not None) \
            and self._far(nodes[0].at, position) <= GRAB

    @staticmethod
    def _straight(start, to):
        """A place held to a way of 45 degrees from another."""
        x, y = to[0] - start[0], to[1] - start[1]
        angle = round(math.atan2(y, x) / (math.pi / 4)) * math.pi / 4
        along = x * math.cos(angle) + y * math.sin(angle)
        return start[0] + along * math.cos(angle), start[1] + along * math.sin(angle)

    # --- the mouse ---------------------------------------------------------
    def press(self, event):
        position = event.position()
        point = self.canvas.on_stage(position)
        if self.drawing:
            if self._closes(position):
                self.path = Path(self.path.nodes, True)
                self.finish()
                return
            nodes = self.path.nodes
            if nodes and event.modifiers() & Qt.ShiftModifier:
                point = self._straight(nodes[-1].at, point)
            self.path = Path((*nodes, Node(point)))
            self.held = {'what': 'new', 'index': len(nodes), 'moved': False}
        else:
            found = self.under(position)
            if found is None and self.on_line(position) is None:
                self.leave()
                return
            self.chosen = found[1] if found else -1
            self.held = {'what': found[0], 'index': found[1], 'from': point, 'was': self.path, 'moved': False} if found else None
        self.canvas.update()

    def move(self, event):
        position = event.position()
        self.mouse = point = self.canvas.on_stage(position)
        held = self.held
        if held is None:
            on = self.drawing or self.under(position) or self.on_line(position)
            self.canvas.setCursor((Qt.PointingHandCursor if self._closes(position) else Qt.CrossCursor) if self.drawing else
                                  Qt.SizeAllCursor if on else Qt.ArrowCursor)
            self.canvas.update()
            return
        index = held['index']
        if held['what'] == 'new':
            at = self.path.nodes[index].at
            if not held['moved'] and self._far(at, position) < 4:
                return
            held['moved'] = True
            if event.modifiers() & Qt.ShiftModifier:
                point = self._straight(at, point)
            back = 2 * at[0] - point[0], 2 * at[1] - point[1]
            self.path = theme_path.with_node(self.path, index, Node(at, back if index else None, point))
        else:
            if not held['moved'] and math.dist(point, held['from']) * self.canvas.scale() < 3:
                return
            held['moved'] = True
            if held['what'] == 'at':
                if event.modifiers() & Qt.ShiftModifier:
                    point = self._straight(held['was'].nodes[index].at, point)
                self.path = theme_path.point_moved(held['was'], index, point)
            else:
                self.path = theme_path.handle_moved(held['was'], index, held['what'], point, bool(event.modifiers() & Qt.AltModifier))
            self.tried.emit(self.path)
        self.canvas.update()

    def release(self, _event):
        held, self.held = self.held, None
        if held and held['what'] != 'new' and held['moved']:
            self.done.emit(self.path)
        self.canvas.update()

    def double(self, event):
        if self.drawing:
            self.finish()
            return
        found = self.under(event.position())
        if found:
            self.path = theme_path.turned(self.path, found[1])
            self.chosen = found[1]
        else:
            near = self.on_line(event.position())
            if near is None:
                return
            self.path, self.chosen = theme_path.with_point(self.path, *near[1:])
        self.held = None
        self.done.emit(self.path)
        self.canvas.update()

    # --- the keyboard ------------------------------------------------------
    def key(self, event):
        """Whether the key was the pen's."""
        key = event.key()
        if key in (Qt.Key_Return, Qt.Key_Enter):
            self.finish() if self.drawing else self.leave()
        elif key == Qt.Key_Escape:
            self.path = Path() if self.drawing else self.path
            self.leave()
        elif key in (Qt.Key_Backspace, Qt.Key_Delete):
            if self.drawing:
                if len(self.path.nodes) > self.fixed:
                    self.path = Path(self.path.nodes[:-1])
            elif self.chosen >= self.fixed and len(self.path.nodes) > 2:
                self.path = theme_path.without_point(self.path, self.chosen)
                self.chosen = -1
                self.done.emit(self.path)
            self.canvas.update()
        elif key in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down) and not self.drawing and self.chosen >= self.fixed:
            by = 10 if event.modifiers() & Qt.ShiftModifier else 1
            x, y = {Qt.Key_Left: (-by, 0), Qt.Key_Right: (by, 0), Qt.Key_Up: (0, -by), Qt.Key_Down: (0, by)}[key]
            at = self.path.nodes[self.chosen].at
            self.path = theme_path.point_moved(self.path, self.chosen, (at[0] + x, at[1] + y))
            self.done.emit(self.path)
            self.canvas.update()
        else:
            return False
        return True

    def finish(self):
        """What was drawn, given; with fewer than two points there is nothing."""
        nodes = self.path.nodes
        # A double click is two presses: one point.
        while len(nodes) > 1 and math.dist(nodes[-1].at, nodes[-2].at) * self.canvas.scale() < 3:
            nodes = nodes[:-1]
        self.path = Path(nodes, self.path.closed)
        if len(nodes) > 1:
            self.done.emit(self.path)
        self.leave()

    def leave(self):
        self.held = None
        self.left.emit()

    # --- drawing -----------------------------------------------------------
    def paint(self, painter):
        canvas, nodes = self.canvas, self.path.nodes
        shown = self.path
        if self.drawing and nodes and self.held is None and self.mouse is not None:
            # On to where the mouse is.
            shown = Path((*nodes, Node(self.mouse)))
        paint_line(painter, canvas, shown)
        for index, node in enumerate(nodes):
            for handle in (node.before, node.after):
                if handle is not None and (not self.drawing or index == len(nodes) - 1):
                    painter.setPen(QPen(QColor(0, 0, 0, 110), 2.6))
                    painter.drawLine(canvas.on_screen(node.at), canvas.on_screen(handle))
                    painter.setPen(QPen(INK, 1))
                    painter.drawLine(canvas.on_screen(node.at), canvas.on_screen(handle))
                    painter.setBrush(LINE)
                    painter.drawEllipse(canvas.on_screen(handle), POINT - 0.5, POINT - 0.5)
        for index, node in enumerate(nodes):
            spot = canvas.on_screen(node.at)
            painter.setPen(QPen(QColor('#0e151b'), 1.2))
            painter.setBrush(LINE if index == self.chosen else QColor('#8a98a5') if index < self.fixed else INK)
            if node.smooth:
                painter.drawEllipse(spot, POINT + 0.8, POINT + 0.8)
            else:
                painter.drawRect(QRectF(spot - QPointF(POINT, POINT), spot + QPointF(POINT, POINT)))
        painter.setBrush(Qt.NoBrush)
