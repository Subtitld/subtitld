"""Timeline: subtitles that overlap in time cascade on their row.

Drawn in the same place, the first hid the other: only the first could be
clicked, and dragging an edge jumped to the neighbour's. Now each box is a
step lower than the one it overlaps, what shows of a box takes the click, the
selected one comes in front, and it moves freely over those it overlaps.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself, and sets scratch XDG folders before importing subtitld.
"""
import os, sys, tempfile, types
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtWidgets import QApplication, QWidget, QVBoxLayout
from PySide6.QtCore import Qt, QPoint
from PySide6.QtTest import QTest
app = QApplication([])
from subtitld.modules import session, history
from subtitld.modules.segment import Subtitle
from subtitld.interface import timeline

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


ZOOM = 50       # px a second: 20 s fit the 1000 px view

session.CONFIG = {'timeline': {'snap': True, 'snap_limits': True, 'show_speaker_tracks': True},
                  'default_values': {'minimum_subtitle_width': 0.5},
                  'timeline_zoom': ZOOM, 'repeat_activated': False, 'playback_speed': 1.0}
session.VIDEO = {'duration': 60.0, 'shot_changes': []}
session.SPEAKERS = {'A': {'color': '#ff2e93'}, 'B': {'color': '#2e93ff'}}


def load(segments):
    session.SUBTITLE = Subtitle({'segments': [dict(item) for item in segments], 'selected': None, 'position': 0.0})
    history.history_clear()
    session.UNSAVED = False


load([])
host = Host()
timeline.load(host)
host.layout().addWidget(host.timeline_scroll)
host.show()
QTest.qWait(100)
widget = host.timeline_widget


def x_at(seconds):
    return int(round(seconds * widget.width_proportion))


def y_of(speaker):
    """The middle of the speaker's line, or of the one line."""
    if not widget.show_speaker_tracks:
        return int(widget.subtitle_y + widget.subtitle_height / 2)
    track = list(session.SPEAKERS).index(speaker)
    height = widget.subtitle_height / len(session.SPEAKERS)
    return int(widget.subtitle_y + height * track + height / 2)


def hover(x, y):
    QTest.mouseMove(widget, QPoint(x, y))
    QTest.qWait(10)


def drag(start_x, end_x, y, steps=6):
    """Hover, press, move in `steps` moves and release, on one line."""
    hover(start_x, y)
    QTest.mousePress(widget, Qt.LeftButton, Qt.NoModifier, QPoint(start_x, y))
    for i in range(1, steps + 1):
        QTest.mouseMove(widget, QPoint(start_x + round((end_x - start_x) * i / steps), y))
    QTest.mouseRelease(widget, Qt.LeftButton, Qt.NoModifier, QPoint(end_x, y))
    hover(end_x, widget.height() - 2)


def timing(text):
    item = next(item for item in session.SUBTITLE.segments if item['text'] == text)
    return (near(item['start']), near(item['end']))


widget.setMouseTracking(True)

from subtitld.interface import timeline_cascade

A = {'start': 2.0, 'end': 10.0, 'text': 'One', 'speaker': 'A'}
B = {'start': 4.0, 'end': 12.0, 'text': 'Two', 'speaker': 'A'}
ALONE = {'start': 14.0, 'end': 16.0, 'text': 'Alone', 'speaker': 'A'}


def cue(text):
    return next(item for item in session.SUBTITLE.segments if item['text'] == text)


def place(text):
    found = widget.cascade().get(id(cue(text)))
    return (found.level, found.depth) if found else None


def at(x, y):
    return (widget._subtitle_at(QPoint(x, y)) or {}).get('text')


def middle(text):
    rect = widget.box_rect(cue(text))
    return rect.top() + rect.height() / 2


def press(x, y):
    hover(x, int(y))
    QTest.mousePress(widget, Qt.LeftButton, Qt.NoModifier, QPoint(x, int(y)))
    QTest.mouseRelease(widget, Qt.LeftButton, Qt.NoModifier, QPoint(x, int(y)))
    return (session.SUBTITLE.selected or {}).get('text')


widget.show_speaker_tracks = False

print('where the boxes go')
load([A, B, ALONE])
first, second, alone = (widget.box_rect(cue(text)) for text in ('One', 'Two', 'Alone'))
check('the later one is lower', second.top() > first.top(), True)
check('both as tall', near(first.height()), near(second.height()))
check('the row is filled', near(second.bottom()), near(widget.subtitle_y + widget.subtitle_height))
check('one alone has the whole row', near(alone.height()), near(widget.subtitle_height))
load([A, dict(B, start=10.001)])
check('touching is not overlapping', widget.cascade(), {})
load([A, B, dict(ALONE, start=10.5)])
check('a level is used again once free', [place(t) for t in ('One', 'Two', 'Alone')], [(0, 2), (1, 2), (0, 2)])
load([A, B, dict(ALONE, start=5.0)])
check('three at once', [place(t) for t in ('One', 'Two', 'Alone')], [(0, 3), (1, 3), (2, 3)])
load([dict(A, text=str(n)) for n in range(12)])
check('twelve at once stay in the row and have a height',
      all(widget.box_rect(c).height() > 10 and widget.box_rect(c).bottom() <= widget.subtitle_y + widget.subtitle_height + .01
          for c in session.SUBTITLE.segments), True)

print('what a click takes')
load([A, B, ALONE])
top, bottom, x = int(widget.subtitle_y + 3), int(widget.subtitle_y + widget.subtitle_height - 3), x_at(7.0)
check('the top is the first', at(x, top), 'One')
check('the rest the second', (at(x, int(middle('Two'))), at(x, bottom)), ('Two', 'Two'))
check('pressed, the second is selected', press(x, middle('Two')), 'Two')
check('its box stays in its place', place('Two'), (1, 2))
check('and the first still shows above it', press(x, top), 'One')
check('selected, the first is in front', at(x, int(middle('Two'))), 'One')
check('and the second shows below it', press(x, bottom), 'Two')

print('dragging one that overlaps')
load([A, B, ALONE])
drag(x_at(4.0) + 2, x_at(5.0) + 2, int(middle('Two')))
check('its start moves, and does not jump to the end of the other', (round(cue('Two')['start'], 1), cue('Two')['end']), (5.0, 12.0))
check('the other is untouched', timing('One'), (2.0, 10.0))
load([A, B, ALONE])
drag(x_at(8.0), x_at(9.0), int(middle('Two')))
check('it moves over the other', timing('Two'), (5.0, 13.0))
load([A, B, ALONE])
drag(x_at(12.0) - 2, x_at(15.0), int(middle('Two')))
check('one it did not overlap still stops it', timing('Two'), (4.0, 13.999))

print('speaker tracks')
widget.show_speaker_tracks = True
load([A, dict(B, speaker='B')])
check('on two tracks they do not cascade', widget.cascade(), {})
load([A, B, dict(B, text='Three', speaker='B')])
check('on one they do, inside it', near(widget.box_rect(cue('Two')).bottom()), near(widget.subtitle_y + widget.subtitle_height / 2))
session.SPEAKERS['A']['hidden'] = True
check("a hidden speaker's take no room", widget.cascade(), {})
session.SPEAKERS['A'].pop('hidden')
widget.show_speaker_tracks = False

print('dubs')
load([dict(c, dubbing=[{'path': '/none/' + c['text'], 'start': c['start'], 'segments': [
    {'type': 'audio', 'start': 0.0, 'end': 8.0, 'offset': 0.0}]}]) for c in (A, B)])
bands = [widget._subclip_track_geometry(cue(t)) for t in ('One', 'Two')]
check('each in its own box', [near(b[1]) for b in bands], [near(widget.box_rect(cue(t)).bottom()) for t in ('One', 'Two')])
hit = widget._dub_hit_at_position(QPoint(x, int(bands[0][1] - 4)))
check('one behind another box is not taken', hit is None or hit[0]['text'] != 'One', True)
hit = widget._dub_subclip_at_position(QPoint(x, int(bands[0][1] - 4)))
check('nor a clip of it', hit is None or hit['subtitle']['text'] != 'One', True)

print('drawing')
load([A, B, ALONE])
for text in ('One', 'Two', 'Alone'):
    session.SUBTITLE.selected = cue(text)
    check(f'{text} selected: painted', widget.grab().isNull(), False)

print()
print('ALL PASS' if not fails else f'{len(fails)} FAILED: {fails}')
sys.exit(1 if fails else 0)
