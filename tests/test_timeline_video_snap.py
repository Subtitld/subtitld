"""Video elements on the timeline: selecting one leaves the playhead where it
is, and dragging one snaps as a subtitle does (its own layer's neighbours a
limit, then the frame grid), and also to the playhead and to the start and
end of the cues on other layers and of the subtitles, within the snap value.
Subtitles snap as before: not to the playhead, not across lanes.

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
from PySide6.QtCore import Qt, QPoint
from PySide6.QtTest import QTest
app = QApplication([])
from subtitld.modules import session, history, cue_kinds, timeline_themes, config
from subtitld.modules.segment import Subtitle
from subtitld.interface import timeline, left_panel_subtitleslist

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


print('selecting')
check('a subtitle brings the playhead', left_panel_subtitleslist.brings_playhead({'start': 1, 'end': 2, 'text': 'a'}), True)
check('a mark brings it', left_panel_subtitleslist.brings_playhead(cue_kinds.new_mark(1.0)), True)
for kind, cue in (('picture', cue_kinds.new_video_layer(1, 2, layer=1)),
                  ('mask', dict(cue_kinds.new_video_layer(1, 2, layer=1), video_layer={'type': 'mask'})),
                  ('guide', dict(cue_kinds.new_video_layer(1, 2, layer=1), video_layer={'type': 'guide'}))):
    check(f'a {kind} leaves it', left_panel_subtitleslist.brings_playhead(cue), False)

print('the points')
points = [1.0, 2.0, 5.0]
check('nearest within reach', timeline._nearest_point(points, 2.07, .1), 2.0)
check('the nearer of two', timeline._nearest_point([2.0, 2.1], 2.06, .1), 2.1)
check('none beyond reach', timeline._nearest_point(points, 2.2, .1), None)
check('reach is not reached', timeline._nearest_point(points, 2.1, .1), None)
check('a move by its start', timeline._moved_to_point(points, 0.95, 3.0, .1), 1.0)
check('a move by its end', timeline._moved_to_point(points, 2.04, 3.0, .1), 2.0)
check('a move by the nearer edge', round(timeline._moved_to_point([0.88, 3.99], 0.95, 3.0, .1), 6), 0.99)
check('no move', timeline._moved_to_point(points, 3.5, 0.5, .1), None)


class Player:
    def seek(self, p): pass
    def is_paused(self): return True


class Host(QWidget):
    def __init__(self):
        super().__init__(); self.resize(1400, 220)
        self.setLayout(QVBoxLayout()); self.layout().setContentsMargins(0, 0, 0, 0)
        self.preview_panel_player = Player()
        panel = types.SimpleNamespace(update=lambda w: None)
        self.left_panel_stackedwidgets = types.SimpleNamespace(currentWidget=lambda: panel)
        self.subtitles_panel_qlistwidget = types.SimpleNamespace(update_content=lambda: None)


session.CONFIG = config.Config(); session.CONFIG['timeline_zoom'] = 100
session.CONFIG['timeline'] = {'snap': True, 'snap_value': 0.1, 'snap_limits': True, 'snap_moving': True,
                              'snap_grid': True, 'grid_type': 'frames'}
session.CONFIG['default_values'] = {'minimum_subtitle_width': 0.5}
timeline_themes.apply('subtitld.classic-light')
session.VIDEO = {'duration': 20.0, 'framerate': 25, 'shot_changes': []}
session.SPEAKERS = {'A': {}}
session.SUBTITLE = Subtitle({'segments': [
    {'start': 1.0, 'end': 3.0, 'text': 'S1', 'speaker': 'A'},
    {'start': 8.37, 'end': 10.0, 'text': 'S2', 'speaker': 'A'},
    dict(cue_kinds.new_video_layer(1.0, 3.0, layer=1, text='V1'), id='v1'),
    dict(cue_kinds.new_video_layer(5.0, 7.0, layer=1, text='V2'), id='v2'),
    dict(cue_kinds.new_video_layer(3.62, 6.0, layer=2, text='Up'), id='up'),
], 'selected': None, 'position': 11.22})
history.history_clear()
host = Host(); timeline.load(host); host.layout().addWidget(host.timeline_scroll); host.show(); QTest.qWait(200)
w = host.timeline_widget
w._apply_geometry()


def by(text):
    return next(cue for cue in session.SUBTITLE.segments if cue.get('text') == text)


def drag(cue, seconds, part='body'):
    """Drag `cue` (its middle, start or end) `seconds` on; what it became, then undone."""
    rect = w.box_rect(cue)
    y = int(rect.center().y())
    x = {'body': int(rect.center().x()), 'end': int(rect.right()) - 2, 'start': int(rect.left()) + 2}[part]
    dx = round(seconds * w.width_proportion)
    QTest.mouseMove(w, QPoint(x, y)); QTest.qWait(10)
    QTest.mousePress(w, Qt.LeftButton, Qt.NoModifier, QPoint(x, y)); QTest.qWait(10)
    for step in range(1, 7):
        QTest.mouseMove(w, QPoint(x + dx * step // 6, y)); QTest.qWait(5)
    QTest.mouseRelease(w, Qt.LeftButton, Qt.NoModifier, QPoint(x + dx, y)); QTest.qWait(20)
    got = (round(cue['start'], 3), round(cue['end'], 3))
    if history.ALL_HISTORY:
        history.history_undo()
    history.history_clear()
    return got


print('a video element dragged')
v1 = by('V1')
check('its end onto the start of a cue on another layer', drag(v1, 0.58, 'end'), (1.0, 3.62))
check('its start onto a subtitle\'s end', drag(by('Up'), -0.57, 'start'), (3.0, 6.0))
check('moved: its end onto the start of a subtitle', drag(by('Up'), 2.41), (5.99, 8.37))
check('moved: its start onto the playhead', drag(by('V2'), 6.26), (11.22, 13.22))
check('its own layer\'s neighbour still a limit', drag(v1, 1.95, 'end'), (1.0, 4.999))
check('far from any point: the frame grid', drag(v1, 0.43), (1.44, 3.44))

print('snapping off')
session.CONFIG['timeline']['snap'] = False
check('no point, no grid', drag(v1, 0.58, 'end'), (1.0, 3.58))
session.CONFIG['timeline']['snap'] = True
session.CONFIG['timeline']['snap_moving'] = False
check('snap move off: a move takes no point, the grid', drag(by('V2'), 6.26), (11.28, 13.28))
session.CONFIG['timeline']['snap_moving'] = True

print('a subtitle dragged, as before')
check('not onto a video element\'s edge', drag(by('S1'), 0.58, 'end'), (1.0, 3.6))
check('not onto the playhead', drag(by('S2'), 2.84), (11.2, 12.83))

print()
print('all passed' if not fails else f'{len(fails)} FAILED: {fails}')
sys.exit(1 if fails else 0)
