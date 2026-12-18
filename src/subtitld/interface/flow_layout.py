"""A layout that sets its items left to right and wraps them onto another
line when the next one does not fit, so a row of fields or cards follows
the panel's width instead of making the panel (and its scroll bar) wider.

Each item gets its size hint; one wider than the whole line gets the line,
down to its minimum. The layout's height follows its width
(heightForWidth), so whatever holds it grows a line taller as it wraps.
"""

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QLayout


class FlowLayout(QLayout):

    def __init__(self, parent=None, spacing=10, line_spacing=None, align_lines=Qt.AlignTop):
        super().__init__(parent)
        self._items = []
        self._spacing = spacing
        self._line_spacing = spacing if line_spacing is None else line_spacing
        self._align_lines = align_lines     # the items of a line: at its top, or centred on it
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._arrange(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._arrange(rect, apply=True)

    def sizeHint(self):
        # The width is whatever it is given; the height follows it.
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for item in self._items:
            if not item.isEmpty():
                size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _arrange(self, rect, apply):
        m = self.contentsMargins()
        area = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        lines, line, x = [], [], 0
        for item in self._items:
            if item.isEmpty():
                continue
            hint = item.sizeHint()
            width = max(item.minimumSize().width(), min(hint.width(), area.width()))
            if line and x + width > area.width():
                lines.append(line)
                line, x = [], 0
            line.append((item, width, hint.height()))
            x += width + self._spacing
        if line:
            lines.append(line)
        y = area.y()
        for number, line in enumerate(lines):
            height = max(h for _item, _w, h in line)
            x = area.x()
            for item, width, item_height in line:
                if apply:
                    top = y + (height - item_height) // 2 if self._align_lines & Qt.AlignVCenter else y
                    item.setGeometry(QRect(QPoint(x, top), QSize(width, item_height)))
                x += width + self._spacing
            y += height + (self._line_spacing if number < len(lines) - 1 else 0)
        return y - rect.y() + m.bottom()
