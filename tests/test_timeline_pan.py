"""Timeline: dragging with the middle button scrolls the view.

Standalone script, like the other suites here.
"""
import os, sys, tempfile, types
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtWidgets import QApplication, QWidget, QVBoxLayout
from PySide6.QtCore import Qt, QEvent, QPointF
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
app = QApplication([])
from subtitld.modules import session, history
from subtitld.modules.segment import Subtitle
from subtitld.interface import timeline, playercontrols

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got}' + ('' if ok else f'   (want {want})'))
    if not ok:
        fails.append(name)


def near(value, places=3):
    return round(value, places)


class Player:
    def seek(self, position):
        pass

    def is_paused(self):
        return True


class Host(QWidget):
    def __init__(self):
        super().__init__()
        self.resize(1000, 200)
        self.setLayout(QVBoxLayout())
        self.layout().setContentsMargins(0, 0, 0, 0)
        self.preview_panel_player = Player()
        panel = types.SimpleNamespace(update=lambda window: None)
        self.left_panel_stackedwidgets = types.SimpleNamespace(currentWidget=lambda: panel)
        self.subtitles_panel_qlistwidget = types.SimpleNamespace(update_content=lambda: None)


ZOOM = 100      # px a second
LANE_Y = 80     # inside the subtitles lane (subtitle_y 55, 50 tall)


def reset_document():
    session.SUBTITLE = Subtitle({'segments': [
        {'start': 1.0, 'end': 3.0, 'text': 'One', 'speaker': 'A'},
        {'start': 3.001, 'end': 4.5, 'text': 'Two', 'speaker': 'A'},
        {'start': 6.0, 'end': 8.0, 'text': 'Three', 'speaker': 'A'},
    ], 'selected': None, 'position': 0.0})
    history.history_clear()
    session.UNSAVED = False


session.CONFIG = {'timeline': {'snap': False}, 'default_values': {'minimum_subtitle_width': 0.5},
                  'timeline_zoom': ZOOM, 'repeat_activated': False, 'playback_speed': 1.0}
session.VIDEO = {'duration': 60.0, 'shot_changes': []}
session.SPEAKERS = {'A': {'color': '#ff2e93'}}
reset_document()

host = Host()
timeline.load(host)
host.layout().addWidget(host.timeline_scroll)
host.show()
QTest.qWait(100)
widget = host.timeline_widget
check('the timeline is as wide as the video at the zoom', widget.width(), int(60 * ZOOM))


def x_at(seconds):
    return int(round(seconds * widget.width_proportion))


def segment(index):
    return session.SUBTITLE.segments[index]


def timing(index):
    return (near(segment(index)['start']), near(segment(index)['end']))


bar = host.timeline_scroll.horizontalScrollBar()


def send(kind, x, button, buttons):
    """A mouse event at `x` px across the view, wherever the timeline is scrolled to."""
    view = QPointF(x, LANE_Y)
    local = QPointF(widget.mapFrom(host.timeline_scroll.viewport(), view.toPoint()))
    screen = QPointF(host.timeline_scroll.viewport().mapToGlobal(view.toPoint()))
    app.sendEvent(widget, QMouseEvent(kind, local, screen, button, buttons, Qt.NoModifier))


PRESS, MOVE, RELEASE, DOUBLE = (QEvent.MouseButtonPress, QEvent.MouseMove,
                                QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick)
MIDDLE, LEFT, NONE = Qt.MiddleButton, Qt.LeftButton, Qt.NoButton

print('a middle-button drag')
bar.setValue(500)
before = [timing(i) for i in range(3)]
send(PRESS, 200, MIDDLE, MIDDLE)          # on the third subtitle
check('shows the closed hand', widget.cursor().shape(), Qt.ClosedHandCursor)
for x in (170, 120, 50):
    send(MOVE, x, NONE, MIDDLE)
check('to the left brings later time in, pixel for pixel', bar.value(), 650)
send(MOVE, 300, NONE, MIDDLE)
check('and to the right, earlier time', bar.value(), 400)
send(PRESS, 300, LEFT, MIDDLE | LEFT)
send(RELEASE, 300, LEFT, MIDDLE)
send(MOVE, 290, NONE, MIDDLE)
check('a left click during it does not stop it', bar.value(), 410)

print('during playback')
session.CONFIG['timeline'] = {'snap': False, 'scrolling': 'follow'}
playercontrols._apply_timeline_scrolling(host, 3000)
check('the view stays in the hand', bar.value(), 410)
send(RELEASE, 290, MIDDLE, NONE)
session.SUBTITLE.position = 30.0
playercontrols._apply_timeline_scrolling(host, 3000)
check('and follows the playhead again after', bar.value(), 2500)
session.SUBTITLE.position = 0.0

print('after the release')
bar.setValue(410)
check('the cursor is back', widget.cursor().shape() != Qt.ClosedHandCursor, True)
send(MOVE, 100, NONE, NONE)
check('moving no longer scrolls', bar.value(), 410)
send(DOUBLE, 100, MIDDLE, MIDDLE)
send(MOVE, 80, NONE, MIDDLE)
check('a quick second drag scrolls too', bar.value(), 430)
send(MOVE, 60, NONE, NONE)
check('a lost release ends it', (bar.value(), widget.pan_x), (430, None))

print('the document')
check('no subtitle moved', [timing(i) for i in range(3)], before)
check('nothing was selected', session.SUBTITLE.selected, None)
check('the playhead stayed', session.SUBTITLE.position, 0.0)
check('no undo step', len(history.ALL_HISTORY), 0)

print('a middle press during a left drag')
send(PRESS, 270, LEFT, LEFT)
send(PRESS, 270, MIDDLE, LEFT | MIDDLE)
check('does not pan', widget.pan_x, None)
send(RELEASE, 270, MIDDLE, LEFT)
send(RELEASE, 270, LEFT, NONE)

print()
print(f'{len(fails)} failed' if fails else 'ALL PASS')
sys.exit(1 if fails else 0)
