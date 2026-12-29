"""The title editor's picture (interface/title_editor.py): the title as the
renderer draws it, and, over it, the handles to select, move, size and turn
its elements with.

`Preview` draws. `Canvas` adds the handles: what it knows of the elements is
`boxes`, from the page (modules.theme_design), and it changes nothing itself:
it says what the mouse did (`dragged`), and the window works out what that
changes, tries it, and writes it when the mouse is let go.

Sizes and places are pixels of the stage, 1080 tall whatever the preview's.
"""

import math
import time

from PySide6.QtCore import QEventLoop, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from subtitld.interface import subtitle_renderer, title_pen
from subtitld.interface.translation import _
from subtitld.modules import session, theme_design, themes

SHAPES = ((16, 9), (9, 16), (1, 1))
PICTURE = (640, 360)            # a card's picture
PICTURE_WAIT = 4.0              # seconds its frame may take
HANDLE = 4                      # half a handle's side
GRAB = 8                        # how near the mouse takes one
TURN_AWAY = 22                  # how far over the box the handle that turns it is
SNAP = 6                        # how near, on the screen, an edge or middle holds what is moved
STEP = 15                       # degrees, turned with Shift
SELECTED = QColor('#4aa3ff')
GUIDE = QColor('#ff5fa2')
SAFE = QColor(255, 255, 255, 110)
HANDLES = [(x, y) for y in (-1, 0, 1) for x in (-1, 0, 1) if x or y]


class Preview(QWidget):
    """What the theme draws at one moment, by the renderer the video's own
    preview uses, over a frame of the video (or a checked ground)."""

    resized = Signal()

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

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resized.emit()

    def close_renderer(self):
        if self.renderer is not None:
            renderer, self.renderer = self.renderer, None
            renderer.close()

    def picture_rect(self):
        width, height = self.shape
        scale = min(self.width() / width, self.height() / height)
        return QRectF((self.width() - width * scale) / 2, (self.height() - height * scale) / 2, width * scale, height * scale)

    def show_cue(self, cue):
        if self.cue is not None and cue is not None:
            # The same cue to the renderer, so the picture there was stays until the new one is drawn.
            self.cue.clear()
            self.cue.update(cue)
        else:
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


class Canvas(Preview):
    """The preview with its elements to hold."""

    selected = Signal(list, bool)       # the elements pressed; whether they are more to what was selected
    dragged = Signal(str, object, bool)     # 'move' (dx, dy), 'resize' (handle, dx, dy, keep its shape) or
                                            # 'turn' (degrees); whether the mouse was let go
    opened = Signal(int)                # an element pressed twice
    nudged = Signal(int, int)
    asked = Signal(str)                 # 'remove', 'duplicate' or 'none' (nothing selected), by the keyboard

    def __init__(self, background=None, parent=None):
        super().__init__(background, parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName(_('title_editor.canvas'))
        self.boxes = {}                 # {n: what the page says of it}
        self.layers = []                # the theme's layers, back to front
        self.chosen = []                # the elements selected
        self.locked = set()
        self.show_safe = False
        self.active = False             # whether there is anything to hold: not while playing, or broken
        self.hover = -1
        self.drag = None                # {'what', 'from', 'handle', 'moved'}
        self.live = {}                  # the boxes as the drag has them
        self.pen = None                 # what has the mouse and the keys instead (interface/title_pen.py)
        self.way = None                 # the path the layer selected moves along, on the stage
        self.guides = []                # [(x of the stage or None, y or None)] held to

    # --- places --------------------------------------------------------------
    def stage(self):
        width, height = self.shape
        return 1080 * width / height, 1080.0

    def scale(self):
        return self.picture_rect().height() / 1080

    def on_screen(self, point):
        area = self.picture_rect()
        return QPointF(area.x() + point[0] * self.scale(), area.y() + point[1] * self.scale())

    def on_stage(self, position):
        area, scale = self.picture_rect(), max(1e-6, self.scale())
        return (position.x() - area.x()) / scale, (position.y() - area.y()) / scale

    def safe_area(self):
        margins = (session.CONFIG or {}).get('videoplayer', {})
        width, height = self.stage()
        across, down = (margins.get(f'safe_margin_title_{axis}', 10) / 100 for axis in 'xy')
        return width * across, height * down, width * (1 - across), height * (1 - down)

    def box(self, n):
        found = self.live.get(n) or (self.boxes.get(n) or {}).get('at')
        return found if found and found.get('shown', True) else None

    def set_boxes(self, boxes):
        self.boxes = boxes
        if self.drag is None:
            self.live = {}
        self.update()

    def set_chosen(self, numbers):
        self.chosen = list(numbers)
        self.update()

    # --- drawing -------------------------------------------------------------
    def _outline(self, box):
        return QPolygonF([self.on_screen(p) for p in theme_design.corners(box)])

    def _spot(self, box, handle):
        """Where a handle is on the screen; (0, -2): the one that turns."""
        x, y = handle
        a, b, c, d = box['m']
        if handle == (0, -2):
            top = self._spot(box, (0, -1))
            length = max(1e-6, (c * c + d * d) ** 0.5)
            return QPointF(top.x() - c / length * TURN_AWAY, top.y() - d / length * TURN_AWAY)
        dx, dy = x * box['w'] / 2, y * box['h'] / 2
        return self.on_screen((box['c'][0] + a * dx + c * dy, box['c'][1] + b * dx + d * dy))

    def _handles(self):
        """The handles of the one element selected."""
        if self.pen is not None or len(self.chosen) != 1 or self.chosen[0] in self.locked:
            return []
        layer = next((one for one in self.layers if one.n == self.chosen[0]), None)
        if layer is None or self.box(layer.n) is None:
            return []
        return [h for h in HANDLES if layer.kind != theme_design.TEXT or not h[1]] + [(0, -2)]

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.active:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if self.show_safe:
            left, top, right, bottom = self.safe_area()
            painter.setPen(QPen(SAFE, 1, Qt.DashLine))
            painter.drawRect(QRectF(self.on_screen((left, top)), self.on_screen((right, bottom))))
        if self.pen is None and self.hover >= 0 and self.hover not in self.chosen and self.box(self.hover):
            painter.setPen(QPen(QColor(SELECTED.red(), SELECTED.green(), SELECTED.blue(), 150), 1))
            painter.drawPolygon(self._outline(self.box(self.hover)))
        for n in self.chosen:
            box = self.box(n)
            if box:
                painter.setPen(QPen(QColor(0, 0, 0, 90), 3))
                painter.drawPolygon(self._outline(box))
                painter.setPen(QPen(SELECTED, 1.4, Qt.DashLine if n in self.locked else Qt.SolidLine))
                painter.drawPolygon(self._outline(box))
        handles = self._handles()
        if handles:
            box = self.box(self.chosen[0])
            painter.setPen(QPen(SELECTED, 1.4))
            painter.drawLine(self._spot(box, (0, -1)), self._spot(box, (0, -2)))
            painter.setBrush(QColor('#ffffff'))
            for handle in handles:
                spot = self._spot(box, handle)
                if handle == (0, -2):
                    painter.drawEllipse(spot, HANDLE + 1, HANDLE + 1)
                else:
                    painter.drawRect(QRectF(spot.x() - HANDLE, spot.y() - HANDLE, 2 * HANDLE, 2 * HANDLE))
            painter.setBrush(Qt.NoBrush)
        if self.way is not None and self.pen is None:
            title_pen.paint_line(painter, self, self.way, dashed=True)
        if self.pen is not None:
            self.pen.paint(painter)
        painter.setPen(QPen(GUIDE, 1))
        area = self.picture_rect()
        for x, y in self.guides:
            if x is not None:
                at = self.on_screen((x, 0)).x()
                painter.drawLine(QPointF(at, area.top()), QPointF(at, area.bottom()))
            if y is not None:
                at = self.on_screen((0, y)).y()
                painter.drawLine(QPointF(area.left(), at), QPointF(area.right(), at))
        painter.end()

    # --- the mouse -------------------------------------------------------------
    def element_at(self, position):
        """The element drawn over the others at a place of the screen: the
        smallest of those there, a group only where none of its own is."""
        best = None
        for order, layer in enumerate(self.layers):
            box = self.box(layer.n)
            if box is None or layer.n in self.locked:
                continue
            path = QPainterPath()
            path.addPolygon(self._outline(box))
            path.closeSubpath()
            if path.contains(position):
                rank = (layer.kind != theme_design.GROUP, order)
                if best is None or rank > best[0]:
                    best = (rank, layer.n)
        return best[1] if best else -1

    def handle_at(self, position):
        for handle in reversed(self._handles()):
            spot = self._spot(self.box(self.chosen[0]), handle)
            if abs(spot.x() - position.x()) <= GRAB and abs(spot.y() - position.y()) <= GRAB:
                return handle
        return None

    def _show_cursor(self, position):
        handle = self.handle_at(position)
        if handle is None:
            self.setCursor(Qt.SizeAllCursor if self.element_at(position) in self.chosen else Qt.ArrowCursor)
        elif handle == (0, -2):
            self.setCursor(Qt.PointingHandCursor)
        else:
            a = self._spot(self.box(self.chosen[0]), handle)
            b = self.on_screen(self.box(self.chosen[0])['c'])
            across, down = a.x() - b.x(), a.y() - b.y()
            steep = abs(down) / max(1e-6, abs(across) + abs(down))
            if handle[0] and handle[1]:
                self.setCursor(Qt.SizeFDiagCursor if across * down > 0 else Qt.SizeBDiagCursor)
            else:
                self.setCursor(Qt.SizeVerCursor if steep > 0.5 else Qt.SizeHorCursor)

    def mousePressEvent(self, event):
        if not self.active or event.button() != Qt.LeftButton:
            return
        if self.pen is not None:
            self.pen.press(event)
            return
        position = event.position()
        handle = self.handle_at(position)
        if handle is None:
            n = self.element_at(position)
            more = bool(event.modifiers() & (Qt.ShiftModifier | Qt.ControlModifier))
            if n < 0:
                if not more:
                    self.selected.emit([], False)
                return
            # One more with the key down; one already selected goes when the
            # mouse is let go, if it was not to move it.
            leaves = n in self.chosen and more
            if n not in self.chosen:
                self.selected.emit([n], more)
            if n not in self.chosen or n in self.locked:
                return
        what = 'move' if handle is None else 'turn' if handle == (0, -2) else 'resize'
        self.drag = {'leaves': n if handle is None and leaves else -1, 'what': what, 'handle': handle, 'from': self.on_stage(position), 'moved': None}

    def mouseMoveEvent(self, event):
        if self.pen is not None:
            if self.active:
                self.pen.move(event)
            return
        position = event.position()
        if self.drag is None:
            if self.active:
                hover = self.element_at(position)
                if hover != self.hover:
                    self.hover = hover
                    self.update()
                self._show_cursor(position)
            return
        x, y = self.on_stage(position)
        dx, dy = x - self.drag['from'][0], y - self.drag['from'][1]
        if self.drag['moved'] is None and max(abs(dx), abs(dy)) * self.scale() < 3:
            return                      # a press that trembled
        shift, free = bool(event.modifiers() & Qt.ShiftModifier), bool(event.modifiers() & Qt.ControlModifier)
        first = self.boxes[self.chosen[0]]['at'] if self.chosen and self.chosen[0] in self.boxes else None
        if first is None:
            return
        self.guides = []
        if self.drag['what'] == 'move':
            if shift:
                dx, dy = (dx, 0) if abs(dx) >= abs(dy) else (0, dy)
            if not free:
                dx, dy = self._snapped(dx, dy, shift)
            data = (dx, dy)
            self.live = {n: {**box['at'], 'c': [box['at']['c'][0] + dx, box['at']['c'][1] + dy]}
                         for n, box in self.boxes.items() if self._moves(n)}
        elif self.drag['what'] == 'turn':
            data = theme_design.angle(first, (x, y)) - theme_design.angle(first, self.drag['from'])
            if shift:
                a, b = first['m'][0], first['m'][1]
                now = math.degrees(math.atan2(b, a))
                data = round((now + data) / STEP) * STEP - now
            self.live = {self.chosen[0]: _turned(first, data)}
        else:
            data = (self.drag['handle'], dx, dy, shift)
            self.live = {}
        self.drag['moved'] = data
        self.dragged.emit(self.drag['what'], data, False)
        self.update()

    def mouseReleaseEvent(self, event):
        if self.pen is not None:
            if event.button() == Qt.LeftButton:
                self.pen.release(event)
            return
        if self.drag is None or event.button() != Qt.LeftButton:
            return
        drag, self.drag, self.guides = self.drag, None, []
        if drag['moved'] is not None:
            self.dragged.emit(drag['what'], drag['moved'], True)
        elif drag['leaves'] >= 0:
            self.selected.emit([drag['leaves']], True)
        self.update()

    def mouseDoubleClickEvent(self, event):
        if self.pen is not None:
            if self.active and event.button() == Qt.LeftButton:
                self.pen.double(event)
            return
        n = self.element_at(event.position()) if self.active else -1
        if n >= 0:
            self.opened.emit(n)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        if self.hover >= 0:
            self.hover = -1
            self.update()

    def _moves(self, n):
        """Whether `n` goes with what is selected: it is, or is in it."""
        while n in self.boxes:
            if n in self.chosen:
                return True
            n = self.boxes[n].get('parent', -1)
        return False

    def _snapped(self, dx, dy, one_way=False):
        """(dx, dy) held to the picture's middle and edges, the safe area's
        and the other elements', where what is moved comes near them."""
        mine = [theme_design.bounds(self.boxes[n]['at']) for n in self.chosen if n in self.boxes]
        if not mine:
            return dx, dy
        left, top = min(b[0] for b in mine), min(b[1] for b in mine)
        right, bottom = max(b[2] for b in mine), max(b[3] for b in mine)
        width, height = self.stage()
        safe = self.safe_area()
        across, down = [0, width / 2, width, safe[0], safe[2]], [0, height / 2, height, safe[1], safe[3]]
        for layer in self.layers:
            if not self._moves(layer.n) and self.box(layer.n):
                other = theme_design.bounds(self.box(layer.n))
                across += [other[0], (other[0] + other[2]) / 2, other[2]]
                down += [other[1], (other[1] + other[3]) / 2, other[3]]
        near = SNAP / max(1e-6, self.scale())
        out, held = [], []
        for by, edges, lines in ((dx, (left, (left + right) / 2, right), across), (dy, (top, (top + bottom) / 2, bottom), down)):
            found = min(((abs(line - edge - by), line - edge, line) for line in lines for edge in edges), default=None)
            if found and found[0] <= near and not (one_way and not by):
                out.append(found[1])
                held.append(found[2])
            else:
                out.append(by)
                held.append(None)
        self.guides = [tuple(held)]
        return tuple(out)

    # --- the keyboard ------------------------------------------------------------
    def keyPressEvent(self, event):
        if self.pen is not None and self.active and self.pen.key(event):
            return
        by = 10 if event.modifiers() & Qt.ShiftModifier else 1
        steps = {Qt.Key_Left: (-by, 0), Qt.Key_Right: (by, 0), Qt.Key_Up: (0, -by), Qt.Key_Down: (0, by)}
        if self.active and self.chosen and self.drag is None:
            if event.key() in steps:
                self.nudged.emit(*steps[event.key()])
                return
            if event.key() in (Qt.Key_Delete, Qt.Key_Backspace):
                self.asked.emit('remove')
                return
            if event.key() == Qt.Key_D and event.modifiers() & Qt.ControlModifier:
                self.asked.emit('duplicate')
                return
            if event.key() == Qt.Key_Escape:
                self.asked.emit('none')
                return
        super().keyPressEvent(event)


def _turned(box, degrees):
    cos, sin = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    a, b, c, d = box['m']
    return {**box, 'm': [cos * a - sin * b, sin * a + cos * b, cos * c - sin * d, sin * c + cos * d]}
