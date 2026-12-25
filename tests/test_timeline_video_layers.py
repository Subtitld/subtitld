"""Video layers on the timeline and the preview (VIDEO_LAYERS_PLAN.md, M2):
one lane a layer under the subtitles, layer 1 lowest, pushing the
subtitles up; a click in a lane selects that layer's cue there and nothing
else; hiding them takes their lanes away; the region editor draws, moves
and resizes a region, one undo step a drag.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, sys, tempfile, types
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtWidgets import QApplication, QWidget, QVBoxLayout
from PySide6.QtCore import Qt, QPoint, QPointF, QRectF, QEvent
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
app = QApplication([])
from subtitld.modules import session, history, cue_kinds, timeline_themes, config
from subtitld.modules.segment import Subtitle
from subtitld.interface import timeline, video_layer_region


class Player:
    def seek(self, p): pass
    def is_paused(self): return True


class Host(QWidget):
    def __init__(self):
        super().__init__(); self.resize(900, 200)
        self.setLayout(QVBoxLayout()); self.layout().setContentsMargins(0, 0, 0, 0)
        self.preview_panel_player = Player()
        panel = types.SimpleNamespace(update=lambda w: None)
        self.left_panel_stackedwidgets = types.SimpleNamespace(currentWidget=lambda: panel)
        self.subtitles_panel_qlistwidget = types.SimpleNamespace(update_content=lambda: None)


fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


session.CONFIG = config.Config(); session.CONFIG['timeline_zoom'] = 100
timeline_themes.apply('subtitld.classic-light')
session.VIDEO = {'duration': 9.0}
session.SPEAKERS = {'A': {}}
segs = [{'start': 1.0, 'end': 3.5, 'text': 'Hello', 'speaker': 'A'}]
session.SUBTITLE = Subtitle({'segments': segs, 'selected': None, 'position': 8.0})
history.history_clear()
host = Host(); timeline.load(host); host.layout().addWidget(host.timeline_scroll); host.show(); QTest.qWait(200)
w = host.timeline_widget
w._apply_geometry()
before = (w.subtitle_y, w.subtitle_height)

print('lanes')
check('no layers: no lanes', w.video_lanes, {})
session.SUBTITLE.segments.append(dict(cue_kinds.new_video_layer(0.5, 2.0, layer=1, text='Low'), id='v1'))
session.SUBTITLE.segments.append(dict(cue_kinds.new_video_layer(1.5, 4.0, layer=3, text='High'), id='v3'))
w._apply_geometry()
check('a lane for each layer there is', sorted(w.video_lanes), [1, 3])
(top1, h1), (top3, h3) = w.video_lanes[1], w.video_lanes[3]
check('layer 1 lowest', top1 > top3, True)
check('the subtitles pushed up, top kept', (w.subtitle_y == before[0], w.subtitle_y + w.subtitle_height <= top3),
      (True, True))
check('the lanes sit where the subtitles ended', abs((top1 + h1) - (before[0] + before[1])) < 1, True)
low = session.SUBTITLE.segments[1]
high = session.SUBTITLE.segments[2]
check('a box in its layer\'s lane', (w.box_rect(low).top(), w.box_rect(high).top()), (top1, top3))


def click(pt):
    QTest.mouseMove(w, pt); QTest.qWait(20)
    QTest.mousePress(w, Qt.LeftButton, Qt.NoModifier, pt); QTest.qWait(20)
    QTest.mouseRelease(w, Qt.LeftButton, Qt.NoModifier, pt); QTest.qWait(20)
    selected = session.SUBTITLE.selected
    return selected['text'] if selected else None


print('clicking')
for cue in (low, high):
    session.SUBTITLE.selected = None
    check(f'{cue["text"]} selected in its lane', click(w.box_rect(cue).center().toPoint()), cue['text'])
session.SUBTITLE.selected = None
empty = QPoint(int(3.0 * w.width_proportion), int(top1 + h1 / 2))
check('an empty stretch of a lane takes nothing (not the subtitle above it)', click(empty), None)
hello = session.SUBTITLE.segments[0]
check('the subtitle still clicks', click(w.box_rect(hello).center().toPoint()), 'Hello')

print('dragged between layers')


def drag_cue(cue, to_y, dx=0):
    start = w.box_rect(cue).center().toPoint()
    end = QPoint(start.x() + dx, int(to_y))
    QTest.mouseMove(w, start); QTest.qWait(20)
    QTest.mousePress(w, Qt.LeftButton, Qt.NoModifier, start); QTest.qWait(20)
    QTest.mouseMove(w, QPoint(start.x() + dx // 2, int((start.y() + to_y) / 2))); QTest.qWait(20)
    QTest.mouseMove(w, end); QTest.qWait(20)
    QTest.mouseRelease(w, Qt.LeftButton, Qt.NoModifier, end); QTest.qWait(20)


timing = (low['start'], low['end'])
drag_cue(low, top3 + h3 / 2)
check('onto a layer with a cue where it is in time: kept on its own', cue_kinds.layer_of(low), 1)
drag_cue(low, top3 - h3 / 2)
check('above the top lane: onto a new layer over it, its time kept',
      (cue_kinds.layer_of(low), (low['start'], low['end'])), (4, timing))
w._apply_geometry()
check('its lane made; the one it left gone once let go', sorted(w.video_lanes), [3, 4])
start = w.box_rect(low).center().toPoint()
QTest.mouseMove(w, start); QTest.mousePress(w, Qt.LeftButton, Qt.NoModifier, start)
(t4, h4) = w.video_lanes[4]
above = QPoint(start.x(), int(t4 - h4 / 2))
for _ in range(4):
    QTest.mouseMove(w, above); QTest.qWait(10)
check('held above the top lane: one layer up, not more and more', (cue_kinds.layer_of(low), sorted(w.video_lanes)),
      (5, [3, 4, 5]))
QTest.mouseRelease(w, Qt.LeftButton, Qt.NoModifier, above); QTest.qWait(20)
check('let go: the lane it left gone', sorted(w.video_lanes), [3, 5])
history.history_undo()
history.history_undo()
low = next(c for c in session.SUBTITLE.segments if c.get('id') == 'v1')
high = next(c for c in session.SUBTITLE.segments if c.get('id') == 'v3')
check('one undo step takes it back', cue_kinds.layer_of(low), 1)
w._apply_geometry()
low['start'], low['end'] = 0.2, 1.0
(top1, h1) = w.video_lanes[1]
drag_cue(high, top1 + h1 / 2)
check('onto a lane free where it is in time', cue_kinds.layer_of(high), 1)
history.history_undo()
low = next(c for c in session.SUBTITLE.segments if c.get('id') == 'v1')
high = next(c for c in session.SUBTITLE.segments if c.get('id') == 'v3')
low['start'], low['end'] = 0.5, 2.0
w._apply_geometry()
check('back where it was', (cue_kinds.layer_of(low), cue_kinds.layer_of(high)), (1, 3))
hello = session.SUBTITLE.segments[0]
drag_cue(hello, top1 + h1 / 2)
check('a subtitle dragged down: no layer', 'layer' in hello, False)
session.SUBTITLE.selected = None

print('hidden')
cue_kinds.set_shown(cue_kinds.VIDEO, False)
w._apply_geometry()
check('no lanes while hidden, subtitles back', (w.video_lanes, (w.subtitle_y, w.subtitle_height)), ({}, before))
cue_kinds.set_shown(cue_kinds.VIDEO, True)
w._apply_geometry()

print('the region editor')


class Item:
    def update(self): pass


class Preview:
    _media_player = None
    _graphics_video_item = Item()

    def _point_on_item(self, point):
        return QPointF(point)


preview = Preview()
editor = video_layer_region.RegionEditor(preview)
editor.video = QRectF(100, 50, 400, 200)
session.SUBTITLE.selected = low
history.history_clear()


class Viewport:
    def setCursor(self, c): pass
    def unsetCursor(self): pass


view = Viewport()


def mouse(kind, x, y, button=Qt.LeftButton, held=Qt.NoModifier):
    etype = {'press': QEvent.MouseButtonPress, 'move': QEvent.MouseMove, 'release': QEvent.MouseButtonRelease}[kind]
    buttons = Qt.NoButton if kind == 'release' else button
    event = QMouseEvent(etype, QPointF(x, y), QPointF(x, y), button if kind != 'move' else Qt.NoButton, buttons,
                        held)
    return editor.event(view, event)


def drag(x0, y0, x1, y1, held=Qt.NoModifier):
    mouse('press', x0, y0, held=held); mouse('move', (x0 + x1) / 2, (y0 + y1) / 2, held=held)
    mouse('move', x1, y1, held=held)
    return mouse('release', x1, y1, held=held)


check('drawn on the picture', drag(140, 70, 240, 120), True)
check('the region, 0..1 of the picture', low['region'], {'x': 0.1, 'y': 0.1, 'w': 0.25, 'h': 0.25})
steps = len(history.ALL_HISTORY)
history.history_undo()
check('one undo step takes it back', low.get('region') if low in session.SUBTITLE.segments else
      next(c for c in session.SUBTITLE.segments if c.get('id') == 'v1').get('region'), None)
history.history_redo()
low = next(c for c in session.SUBTITLE.segments if c.get('id') == 'v1')
session.SUBTITLE.selected = low
check('and redo puts it back', low.get('region'), {'x': 0.1, 'y': 0.1, 'w': 0.25, 'h': 0.25})
drag(190, 95, 590, 95)
check('moved, kept inside the picture at its size', low['region'], {'x': 0.75, 'y': 0.1, 'w': 0.25, 'h': 0.25})
drag(400, 120, 300, 200)  # its bottom-left corner
check('resized by a corner', low['region'], {'x': 0.5, 'y': 0.1, 'w': 0.5, 'h': 0.65})
drag(120, 60, 121, 61)
check('a click is no region: the old one stays', low['region'], {'x': 0.5, 'y': 0.1, 'w': 0.5, 'h': 0.65})
mouse('press', 150, 60); mouse('move', 250, 160); mouse('press', 250, 160, Qt.RightButton)
mouse('release', 250, 160)
check('a right click lets a drag go', low['region'], {'x': 0.5, 'y': 0.1, 'w': 0.5, 'h': 0.65})

print('resized around its middle, with Alt or Ctrl held')
# It stands at (300, 70) to (500, 200) on the picture: its middle at (400, 135).
drag(300, 135, 340, 135, held=Qt.AltModifier)       # its left side, 40 in
check('Alt, a side: the opposite side comes in as much', low['region'], {'x': 0.6, 'y': 0.1, 'w': 0.3, 'h': 0.65})
drag(340, 70, 320, 60, held=Qt.ControlModifier)     # its top-left corner, 20 out and 10 up
check('Ctrl, a corner: both ways, its middle where it was', low['region'], {'x': 0.55, 'y': 0.05, 'w': 0.4, 'h': 0.75})
drag(480, 135, 600, 135, held=Qt.AltModifier)       # its right side, past the picture's edge
check('held at the picture\'s edge on both sides alike', low['region'], {'x': 0.5, 'y': 0.05, 'w': 0.5, 'h': 0.75})
mouse('press', 300, 135); mouse('move', 320, 135, held=Qt.AltModifier); mouse('move', 340, 135)
mouse('release', 340, 135)
check('the key let go before the button: that side alone', low['region'], {'x': 0.6, 'y': 0.05, 'w': 0.4, 'h': 0.75})
rect = QRectF(10, 20, 100, 40)
check('a rect, its right side to 130, centred', video_layer_region.resized(rect, 'r', QPointF(130, 0), True),
      QRectF(-10, 20, 140, 40))
check('the same, not centred', video_layer_region.resized(rect, 'r', QPointF(130, 0)), QRectF(10, 20, 120, 40))
check('centred, inside a rect: both sides held alike',
      video_layer_region.resized(rect, 'br', QPointF(500, 500), True, QRectF(0, 0, 200, 70)), QRectF(0, 10, 120, 60))
session.SUBTITLE.selected = hello
check('a subtitle selected: nothing to edit', mouse('press', 150, 60), False)

print()
print('FAILED: ' + ', '.join(fails) if fails else 'ALL PASS')
sys.exit(1 if fails else 0)
