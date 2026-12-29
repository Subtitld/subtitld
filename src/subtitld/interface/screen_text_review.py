"""The review of the text read off a video's picture (modules.screen_titles),
before any of it is added to the project: each piece with its frame, its
words and its time, and what it is to become: a subtitle, a title, or
nothing. What the app was not sure of is marked.

Several can be changed at once: those selected change with the one whose
choice is changed, and a button offers the same for the others that look
like it on screen. A piece keeps its place in the list when its choice
changes, whatever the list shows, until another list is asked for.

Titles whose look is copied (modules.title_from_look) show the copy beside
the frame as soon as it is made, and how well it matches; they are made in
the background while the list is gone through. Adding does not wait for
those still to come unless the person wants it to: see `accept`.
"""

import threading

from PySide6.QtCore import QEventLoop, QRectF, QSize, Qt, QThread, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from subtitld.interface import utils
from subtitld.interface.translation import _
from subtitld.modules import screen_titles
from subtitld.modules.screen_titles import LEAVE, SUBTITLE, TITLE

KINDS = (SUBTITLE, TITLE, LEAVE)
PICTURE = QSize(208, 117)
LOW_MATCH = 0.6                 # a copy that matches less is marked


def crop_of(found, size):
    """The part of the picture a row shows, (x, y, w, h) of 0..1: the text
    and what is around it, as wide as the picture is, never less than a
    third of it."""
    width, height = size
    x0, y0, x1, y1 = found.bounds
    share = min(1.0, max(0.34, 1.35 * (x1 - x0) / width, 1.9 * (y1 - y0) / height))
    x = min(1 - share, max(0.0, (x0 + x1) / 2 / width - share / 2))
    y = min(1 - share, max(0.0, (y0 + y1) / 2 / height - share / 2))
    return x, y, share, share


def image_of(array):
    """A picture of OpenCV's (BGR) as a QImage of its own."""
    height, width = array.shape[:2]
    return QImage(array.tobytes(), width, height, 3 * width, QImage.Format_BGR888).copy()


class _Frames(QThread):
    """The frame of each piece of text, cut to its row's part, in order."""

    ready = Signal(int, QImage)

    def __init__(self, path, wanted, parent=None):
        """`wanted`: [(row, frame number, (x, y, w, h) of 0..1)]."""
        super().__init__(parent)
        self._path, self._wanted = path, sorted(wanted, key=lambda one: one[1])
        self._stopped = threading.Event()

    def stop(self):
        self._stopped.set()
        self.wait()

    def run(self):
        import cv2
        video = cv2.VideoCapture(str(self._path))
        try:
            at, frame = -1, None
            for row, number, (x, y, w, h) in self._wanted:
                if self._stopped.is_set():
                    return
                if number != at:
                    video.set(cv2.CAP_PROP_POS_FRAMES, number)
                    read, frame = video.read()
                    at = number if read else -1
                    if not read:
                        continue
                high, wide = frame.shape[:2]
                cut = frame[int(y * high):max(int(y * high) + 1, int((y + h) * high)),
                            int(x * wide):max(int(x * wide) + 1, int((x + w) * wide))]
                share = min(2 * PICTURE.width() / cut.shape[1], 2 * PICTURE.height() / cut.shape[0])
                cut = cv2.resize(cut, None, fx=share, fy=share, interpolation=cv2.INTER_AREA if share < 1 else cv2.INTER_CUBIC)
                self.ready.emit(row, image_of(cut))
        finally:
            video.release()


class _Picture(QWidget):
    """A picture fitted in its place, or a line of text until there is one."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(PICTURE)
        self.image, self.text = None, ''

    def show_image(self, image):
        self.image = image
        self.update()

    def show_text(self, text):
        self.text = text
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.fillRect(self.rect(), QColor('#0e1418'))
        if self.image is not None and not self.image.isNull():
            size = self.image.size().scaled(self.size(), Qt.KeepAspectRatio)
            painter.drawImage(QRectF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2,
                                     size.width(), size.height()), self.image)
        elif self.text:
            painter.setPen(QColor('#8fa3b2'))
            painter.drawText(self.rect().adjusted(10, 4, -10, -4), Qt.AlignCenter | Qt.TextWordWrap, self.text)
        painter.end()


def _clock(seconds):
    return f'{int(seconds // 60)}:{seconds % 60:04.1f}'


class _Row(QWidget):
    changed = Signal(object)            # this row, its choice changed by the person

    def __init__(self, number, found, copies, parent=None):
        super().__init__(parent)
        self.number, self.found = number, found
        self.setLayout(QHBoxLayout())
        self.layout().setContentsMargins(8, 6, 8, 6)
        self.layout().setSpacing(8)
        self.frame = _Picture()
        self.copy = _Picture()
        self.copy.setVisible(copies)
        self.layout().addWidget(self.frame)
        self.layout().addWidget(self.copy)
        words = QVBoxLayout()
        words.setSpacing(3)
        self.text = QLabel(found.text)
        self.text.setTextFormat(Qt.PlainText)
        self.text.setWordWrap(True)
        bold = QFont(self.text.font())
        bold.setBold(True)
        self.text.setFont(bold)
        # A long text is cut, not the row made taller.
        self.text.setMaximumHeight(PICTURE.height() - 46)
        self.time = QLabel(f"{_clock(found.cue['start'])} – {_clock(found.cue['end'])}")
        self.time.setProperty('class', 'dialog_detail')
        self.note = QLabel()
        self.note.setProperty('class', 'dialog_detail')
        self.note.setWordWrap(True)
        for one in (self.text, self.time, self.note):
            one.setAttribute(Qt.WA_TransparentForMouseEvents)
            one.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            words.addWidget(one)
        words.addStretch()
        self.layout().addLayout(words, 1)
        self.choice = QComboBox()
        for kind in KINDS:
            self.choice.addItem(_(f'screen_text_review.{kind}'), kind)
        self.choice.setCurrentIndex(KINDS.index(found.kind))
        self.choice.setFixedWidth(130)
        self.choice.setFocusPolicy(Qt.StrongFocus)
        self.choice.wheelEvent = lambda event: event.ignore()        # the wheel goes through the list
        self.choice.activated.connect(lambda _index: self.changed.emit(self))
        self.layout().addWidget(self.choice, 0, Qt.AlignVCenter)
        self.touched = False
        self.say()

    @property
    def kind(self):
        return self.choice.currentData()

    def take(self, kind):
        self.touched = True
        self.choice.setCurrentIndex(KINDS.index(kind))
        self.say()

    def say(self):
        """What is worth knowing of it: that the app is not sure, or how close the copy is."""
        parts = []
        if self.found.there:
            parts.append(_('screen_text_review.there'))
        elif not self.found.sure and not self.touched:
            parts.append(_('screen_text_review.unsure'))
        look = self.found.look
        if self.kind == TITLE and look:
            parts.append(_('screen_text_review.match').format(percent=round(100 * look['match'])))
            if look['match'] < LOW_MATCH:
                parts.append(_('screen_text_review.low_match'))
            if look.get('family'):
                parts.append(_('screen_text_review.font').format(font=look['family']))
        self.note.setText(' · '.join(parts))
        self.note.setVisible(bool(parts))


class ScreenTextReview(utils.SimpleDialog):
    """`exec()` it; `kept()` is then what is to be added."""

    def __init__(self, parent, found, path, size, rate, copy_look=False, no_removal=False):
        """`found`: screen_titles.sort_out's; `no_removal`: the original
        text stays in the picture, and new titles would show over it."""
        super().__init__(parent, title=_('screen_text_review.heading'))
        self.setObjectName('screen_text_review')
        self.found, self.size_of_picture, self.rate = list(found), size, rate
        self.rows, self.waiting, self.copier, self.last_changed = [], set(), None, None
        layout = self.content.layout()
        layout.setSpacing(8)
        info = QLabel(_('screen_text_review.info'))
        info.setWordWrap(True)
        layout.addWidget(info)
        if no_removal:
            note = QLabel(_('screen_text_review.no_removal'))
            note.setWordWrap(True)
            note.setProperty('class', 'dialog_detail')
            layout.addWidget(note)
        top = QHBoxLayout()
        self.filter = QComboBox()
        for name in ('to_add', 'unsure', 'left_out', 'all'):
            self.filter.addItem('', name)
        self.filter.activated.connect(lambda _index: self.fill())
        top.addWidget(self.filter)
        top.addStretch()
        self.alike_button = QPushButton()
        self.alike_button.setProperty('class', 'secondary')
        self.alike_button.clicked.connect(self._same_for_alike)
        self.alike_button.hide()
        top.addWidget(self.alike_button)
        layout.addLayout(top)
        self.list = QListWidget()
        self.list.setObjectName('screen_text_review_list')
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setSpacing(1)
        layout.addWidget(self.list, 1)
        self.status = QLabel()
        self.status.setProperty('class', 'dialog_detail')
        layout.addWidget(self.status)
        for number, one in enumerate(self.found):
            row = _Row(number, one, copy_look)
            row.changed.connect(self._changed)
            item = QListWidgetItem()
            item.setSizeHint(QSize(100, PICTURE.height() + 12))
            self.list.addItem(item)
            self.list.setItemWidget(item, row)
            self.rows.append(row)
        self._crops = [crop_of(one, size) for one in self.found]
        self._frames = _Frames(path, [(number, self._frame_of(one), self._crops[number])
                                      for number, one in enumerate(self.found)], self)
        self._frames.ready.connect(self._frame_ready)
        self._frames.start()
        self.accept_button.setText(_('screen_text_review.add'))
        if copy_look:
            from subtitld.modules import title_from_look
            if title_from_look.available():
                self.copier = title_from_look.Copier(path, size, rate, self)
                self.copier.made.connect(self._copied)
        self.fill()
        for row in self.rows:
            self._ask_for_copy(row)
        self._say_status()
        screen = (parent or self).screen()
        room = screen.availableGeometry() if screen is not None else None
        self.resize(min(1020, room.width() - 60) if room else 1020, min(760, room.height() - 60) if room else 760)

    @staticmethod
    def _frame_of(one):
        """A frame the whole of it shows in: the middle of the time its parts share."""
        first = max([line.start for line in one.lines] or [one.start])
        last = min([line.end for line in one.lines] or [one.end])
        return (first + last) // 2 if last > first else (one.start + one.end) // 2

    # -- the list --------------------------------------------------------------

    def _in_list(self, row, name):
        return {'to_add': row.kind != LEAVE, 'unsure': not row.found.sure and not row.touched,
                'left_out': row.kind == LEAVE}.get(name, True)

    def fill(self):
        """Show the pieces the list asked for has."""
        name = self.filter.currentData()
        for number, row in enumerate(self.rows):
            self.list.item(number).setHidden(not self._in_list(row, name))
        self.list.clearSelection()
        self.alike_button.hide()
        self._count()

    def _count(self):
        for index in range(self.filter.count()):
            name = self.filter.itemData(index)
            count = sum(self._in_list(row, name) for row in self.rows)
            self.filter.setItemText(index, _(f'screen_text_review.show_{name}').format(count=count))
        self.accept_button.setEnabled(any(row.kind != LEAVE for row in self.rows))

    def _changed(self, row):
        """One was given another choice: those selected with it too."""
        kind, before = row.kind, row.found.kind
        chosen = [self.rows[self.list.row(item)] for item in self.list.selectedItems() if not item.isHidden()]
        for one in chosen if row in chosen else [row]:
            self._take(one, kind)
        self._take(row, kind)
        self.last_changed = row
        alike = self._alike(row)
        self.alike_button.setVisible(bool(alike) and kind != before)
        self.alike_button.setText(_('screen_text_review.same_for_alike').format(count=len(alike)))
        self._count()

    def _take(self, row, kind):
        row.take(kind)
        self._ask_for_copy(row)

    def _alike(self, row):
        return [one for one in self.rows if one is not row and one.kind != row.kind
                and screen_titles.look_alike(one.found, row.found)]

    def _same_for_alike(self):
        for one in self._alike(self.last_changed):
            self._take(one, self.last_changed.kind)
        self.alike_button.hide()
        self._count()

    # -- pictures and copies ---------------------------------------------------

    def _frame_ready(self, number, image):
        self.rows[number].frame.show_image(image)

    def _ask_for_copy(self, row):
        if self.copier is None:
            row.copy.hide()
            return
        if row.kind != TITLE:
            row.copy.hide()
            if row.number in self.waiting:
                self.copier.forget(row.number)
                self.waiting.discard(row.number)
        else:
            row.copy.show()
            if row.found.look is None and row.number not in self.waiting and row.found.lines:
                row.copy.show_text(_('screen_text_review.copying'))
                self.waiting.add(row.number)
                self.copier.ask(row.number, row.found)
            elif not row.found.lines:
                row.copy.show_text(_('screen_text_review.not_copied'))
        self._say_status()

    def _copied(self, number, look):
        """A copy is made, or (`look` None) could not be: that title is then drawn in the theme in use."""
        row = self.rows[number]
        if number not in self.waiting:
            return
        self.waiting.discard(number)
        row.found.look = look
        if look is None:
            row.copy.show_text(_('screen_text_review.not_copied'))
        else:
            picture = look['picture']
            x, y, w, h = self._crops[number]
            row.copy.show_image(picture.copy(int(x * picture.width()), int(y * picture.height()),
                                             int(w * picture.width()), int(h * picture.height())))
        row.say()
        self._say_status()

    def _say_status(self):
        self.status.setText(_('screen_text_review.still_copying').format(count=len(self.waiting)) if self.waiting else '')

    # -- the end ---------------------------------------------------------------

    def accept(self):
        """Add what was chosen. With copies still to come, they are waited
        for, the list out of reach, and Cancel goes back to it."""
        if self.waiting and not getattr(self, '_waited', False):
            self._waited = True
            self.accept_button.setEnabled(False)
            self.list.setEnabled(False)
            loop = QEventLoop(self)
            self._leave_wait = loop.quit
            self.copier.made.connect(lambda *_made: self.waiting or loop.quit())
            loop.exec()
            self._leave_wait = None
            self.list.setEnabled(True)
            self.accept_button.setEnabled(True)
            if self.waiting:
                self._waited = False
                return
        super().accept()

    def reject(self):
        if getattr(self, '_leave_wait', None):
            self._leave_wait()
            return
        super().reject()

    def done(self, result):
        self._frames.stop()
        if self.copier is not None:
            self.copier.stop()
        super().done(result)

    def kept(self):
        """[(SUBTITLE or TITLE, Found)] of what is to be added, in order."""
        return [(row.kind, row.found) for row in self.rows if row.kind != LEAVE]
