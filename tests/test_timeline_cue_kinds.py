"""Marks and titles on the timeline (modules.cue_kinds): a click on one in
its band selects it, and it stays selected when the button is let go, over
a subtitle or not; a click where there is nothing selects nothing.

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
from subtitld.interface import timeline
class Player:
    def seek(self, p): pass
    def is_paused(self): return True
class Host(QWidget):
    def __init__(self):
        super().__init__(); self.resize(900, 200)
        self.setLayout(QVBoxLayout()); self.layout().setContentsMargins(0,0,0,0)
        self.preview_panel_player = Player()
        panel = types.SimpleNamespace(update=lambda w: None)
        self.left_panel_stackedwidgets = types.SimpleNamespace(currentWidget=lambda: panel)
        self.subtitles_panel_qlistwidget = types.SimpleNamespace(update_content=lambda: None)
session.CONFIG = config.Config(); session.CONFIG['timeline_zoom'] = 100
timeline_themes.apply('subtitld.classic-light')
session.VIDEO = {'duration': 9.0}
session.SPEAKERS = {'A': {}}
segs = [{'start': 1.0, 'end': 3.5, 'text': 'Hello', 'speaker': 'A'},
        {'kind': 'title', 'start': 0.5, 'end': 4.0, 'text': 'Lisbon', 'title_theme': 'subtitld.plain', 'title_settings': {}},
        cue_kinds.new_mark(5.0, 'Mark')]
session.SUBTITLE = Subtitle({'segments': sorted(segs, key=lambda s: s['start']), 'selected': None, 'position': 8.0})
history.history_clear()
host = Host(); timeline.load(host); host.layout().addWidget(host.timeline_scroll); host.show(); QTest.qWait(200)
w = host.timeline_widget

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def click(pt):
    QTest.mouseMove(w, pt)
    QTest.qWait(20)
    QTest.mousePress(w, Qt.LeftButton, Qt.NoModifier, pt)
    QTest.qWait(20)
    QTest.mouseRelease(w, Qt.LeftButton, Qt.NoModifier, pt)
    QTest.qWait(20)
    return session.SUBTITLE.selected['text'] if session.SUBTITLE.selected else None


print('clicking cues of every kind')
for name in ('Lisbon', 'Hello', 'Mark'):
    cue = next(s for s in session.SUBTITLE.segments if s['text'] == name)
    r = w.box_rect(cue)
    for where, pt in (('in its middle', r.center().toPoint()), ('near its start', QPoint(int(r.left()) + 30, int(r.center().y())))):
        session.SUBTITLE.selected = None
        check(f'{name}, {where}', click(pt), name)
title = next(s for s in session.SUBTITLE.segments if s['text'] == 'Lisbon')
check('a title over no subtitle stays selected', click(QPoint(int(w.box_rect(title).left()) + 10, int(w.box_rect(title).center().y()))), 'Lisbon')
check('nothing there: nothing selected', click(QPoint(850, 150)), None)

print('hidden from the timeline')
hello = next(s for s in session.SUBTITLE.segments if s['text'] == 'Hello')
over_hello = w.box_rect(hello).center().toPoint()


def grabbed():
    return w.grab().toImage()


import numpy as np
session.CONFIG['dubbing']['enabled'] = True
hello['dubbing'] = [{'path': '/none.wav', 'start': 1.0, 'end': 3.5, 'segments': [{'start': 0.0, 'end': 2.5, 'offset': 0.0}]}]
w.dub_peaks['/none.wav'] = (np.full(400, -0.5), np.full(400, 0.5), 2.5)
box = w.box_rect(hello)
band = QPoint(over_hello.x(), int(box.bottom()) - 4)
over_text = QPoint(int(box.left()) + 60, int(box.top()) + 6)


def reset():
    """Nothing selected, hovered or moved by the clicks before."""
    session.SUBTITLE.selected, session.SUBTITLE.position = None, 8.0
    w.subtitle_under_the_cursor = False
    w.dub_subclip_hovered = w.dub_hovered_handle = w.subtitle_edge_hovered = None
    w.show_limiters = False


def at(image, point):
    return image.pixelColor(point * image.devicePixelRatio()).name()


reset()
both, lanes = grabbed(), dict(w.lanes)
check('its dub is there to take', w._dub_subclip_at_position(band) is not None, True)
cue_kinds.set_shown(cue_kinds.SUBTITLE, False)
w._apply_geometry()
clip_alone = grabbed()
check('subtitles hidden: the box goes', at(clip_alone, over_text) != at(both, over_text), True)
check('the other lanes stay where they were', w.lanes == lanes, True)
check('a click where one was takes nothing', click(over_text), None)
check('its dub stays to be taken', w._dub_subclip_at_position(band) is not None, True)
check('it has the whole height of the box', at(clip_alone, over_text) != at(both, over_text)
      and w._subclip_track_geometry(hello) == (box.top(), box.bottom()), True)
check('and is taken anywhere in it',
      [bool(w._dub_subclip_at_position(over_text)), bool(w._dub_hit_at_position(over_text))], [True, True])
other = {'start': 1.2, 'end': 3.0, 'text': 'over it', 'speaker': hello.get('speaker', 'A')}
before = list(session.SUBTITLE.segments)
session.SUBTITLE.segments = sorted([*before, other], key=lambda s: s['start'])
other = next(s for s in session.SUBTITLE.segments if s['text'] == 'over it')
hello = next(s for s in session.SUBTITLE.segments if s['text'] == 'Hello')
check('a hidden subtitle with no clip neither covers nor shrinks it',
      (w._subclip_track_geometry(hello) == (box.top(), box.bottom()), bool(w._dub_subclip_at_position(band))), (True, True))
other['dubbing'] = [{'path': '/none.wav', 'start': 1.2, 'end': 2.0, 'segments': [{'start': 0.0, 'end': 0.8, 'offset': 0.0}]}]
w._last_paint_error = None
grabbed()
top, bottom = w._subclip_track_geometry(other)
check('clips that overlap step down, the later in front', (top > box.top(), w._last_paint_error), (True, None))
taken = [w._dub_subclip_at_position(QPoint(int(t * w.width_proportion), int(top) + 4)) for t in (1.6, 2.5)]
check('past the front one\'s end, the one behind is taken', [t and t['subtitle']['text'] for t in taken], ['over it', 'Hello'])
session.SPEAKERS, other['speaker'], w.show_speaker_tracks = {'A': {}, 'B': {}}, 'B', True
half = w.subtitle_y + w.subtitle_height / 2
check('speakers on tracks of their own: each clip fills its track',
      [w._subclip_track_geometry(c) for c in (hello, other)],
      [(w.subtitle_y, half), (half, w.subtitle_y + w.subtitle_height)])
taken = [w._dub_subclip_at_position(QPoint(int(1.6 * w.width_proportion), int(y))) for y in (half - 6, half + 6)]
check('and is taken there', [t and t['subtitle']['text'] for t in taken], ['Hello', 'over it'])
grabbed()
check('with no error drawing them', w._last_paint_error, None)
session.SPEAKERS, w.show_speaker_tracks = {'A': {}}, False
session.SUBTITLE.segments = before
hello = next(s for s in session.SUBTITLE.segments if s['text'] == 'Hello')
check('a title is still there to take', click(QPoint(60, int(w.box_rect(title).center().y()))), 'Lisbon')
reset()
cue_kinds.set_shown(cue_kinds.AUDIO_CLIP, False)
neither = grabbed()
check('its dub was drawn without it', at(clip_alone, band) != at(neither, band), True)
check('audio clips hidden too: nor its dub to take', w._dub_subclip_at_position(band), None)
hello['locked'] = True
cue_kinds.set_shown(cue_kinds.AUDIO_CLIP, True)
w._last_paint_error = None
grabbed()
check('a locked one\'s dub alone paints', w._last_paint_error, None)
del hello['locked']
cue_kinds.set_shown(cue_kinds.AUDIO_CLIP, False)
from subtitld.interface import playercontrols
playercontrols.show_kind(host, cue_kinds.SUBTITLE)
reset()
box_alone = grabbed()
check('audio clips hidden: the box is back, without its dub',
      (at(box_alone, over_text) == at(both, over_text), at(box_alone, band) != at(both, band)), (True, True))
check('a click where the dub was takes the subtitle', click(QPoint(band.x() + 20, band.y())), 'Hello')
playercontrols.show_kind(host, cue_kinds.AUDIO_CLIP)
reset()
check('both shown again as before', grabbed() == both, True)

print('the mouse over a clip, split into pieces or not')
from PySide6.QtCore import QEvent
hello = next(s for s in session.SUBTITLE.segments if s['text'] == 'Hello')
whole = [{'start': 0.0, 'end': 2.5, 'offset': 0.0}]
pieces = [{'start': 0.0, 'end': 1.2, 'offset': 0.0}, {'start': 1.2, 'end': 2.5, 'offset': 1.3}]
seen = {}
for name, parts in (('whole', whole), ('split', pieces)):
    dub = hello['dubbing'][0]
    dub['segments'] = [{**part, 'path': '/none.wav'} for part in parts]
    top, bottom = w._subclip_track_geometry(hello)
    left, right = w.width_proportion, (1.0 + (parts[0]['end'])) * w.width_proportion
    low = int(bottom) - 4
    found = []
    for x, y in ((left + 40, low), (left + 1, low), (right - 1, low), (right - 9, int(top) + 8)):
        QTest.mouseMove(w, QPoint(850, 150)); QTest.qWait(20)
        QTest.mouseMove(w, QPoint(int(x), int(y))); QTest.qWait(20)
        cursor = w.cursor()
        shape = {w._left_arrow_cursor.pixmap().cacheKey(): 'left', w._right_arrow_cursor.pixmap().cacheKey(): 'right'}.get(
            cursor.pixmap().cacheKey(), cursor.shape())
        found.append((shape, bool(w.dub_subclip_hovered), bool(w.dub_subclip_edge_hovered), bool(w.dub_subclip_stretch_hovered)))
    seen[name] = found
    QTest.mouseMove(w, QPoint(int(left) + 40, low)); QTest.qWait(20)
    start, offsets = dub['start'], [part['offset'] for part in dub['segments']]
    QTest.mousePress(w, Qt.LeftButton, Qt.NoModifier, QPoint(int(left) + 40, low))
    QTest.mouseMove(w, QPoint(int(left) + 60, low)); QTest.qWait(20)
    QTest.mouseRelease(w, Qt.LeftButton, Qt.NoModifier, QPoint(int(left) + 60, low))
    moved = (dub['start'] != start, [part['offset'] != was for part, was in zip(dub['segments'], offsets)])
    check(f'{name}: dragging moves what it did', moved, (True, [False]) if name == 'whole' else (False, [True, False]))
    dub['start'] = 1.0
    app.sendEvent(w, QEvent(QEvent.Leave))
    check(f'{name}: no longer lit once the mouse is out', w.dub_subclip_hovered, None)
# At the foot of its left edge is the padlock, with the hand.
check('its middle, its edges and its stretch handle', seen['whole'],
      [(Qt.SizeHorCursor, True, False, False), (Qt.PointingHandCursor, False, True, False), ('right', False, True, False), (Qt.SizeHorCursor, False, False, True)])
check('the same for both', seen['whole'] == seen['split'], True)
del hello['dubbing']

print('what is shown has the room of what is hidden')
import itertools


def video(start, layer):
    return {'kind': 'video', 'start': start, 'end': start + 1.0, 'text': f'v{start}', 'layer': layer}


kept = list(session.SUBTITLE.segments)
session.SUBTITLE.segments = sorted([*kept, video(1.0, 1), video(4.0, 1), video(1.5, 2)], key=lambda s: s['start'])
hello = next(s for s in session.SUBTITLE.segments if s['text'] == 'Hello')
hello.pop('dubbing', None)
every = (*cue_kinds.KINDS, cue_kinds.AUDIO_CLIP)


def show(*kinds):
    for kind in every:
        cue_kinds.set_shown(kind, kind in kinds)
    w._apply_geometry()


show(*every)
as_ever = (dict(w.lanes), dict(w.video_lanes), dict(w.title_lanes))
floor = w.lanes[cue_kinds.VIDEO][0] + w.lanes[cue_kinds.VIDEO][1]
show(cue_kinds.VIDEO)
(low_top, tall), (high_top, tall_too) = w.video_lanes[1], w.video_lanes[2]
check('video layers alone: two even lanes, layer 1 the lower', (tall == tall_too, high_top < low_top, tall > 40), (True, True, True))
check('from the top of the subtitles\' lane to its bottom', (high_top, low_top + tall), (w.subtitle_y, floor))
clicked = next(s for s in session.SUBTITLE.segments if s['text'] == 'v4.0')
for y in (low_top + 3, low_top + tall - 3):
    session.SUBTITLE.selected = None
    check('one is taken anywhere in its lane', click(QPoint(int(w.box_rect(clicked).center().x()), int(y))), 'v4.0')
wrong = []
for count in range(len(every) + 1):
    for kinds in itertools.combinations(every, count):
        show(*kinds)
        w._last_paint_error = None
        grabbed()
        lanes = sorted([*w.video_lanes.values(), *w.title_lanes.values()])
        clear = all(a[0] + a[1] <= b[0] + 0.01 for a, b in zip(lanes, lanes[1:]))
        filled = cue_kinds.SUBTITLE in kinds or not lanes or abs(lanes[-1][0] + lanes[-1][1] - floor) < 0.01
        if w._last_paint_error or not clear or not filled:
            wrong.append((kinds, w._last_paint_error, lanes))
check('every combination of the switches: drawn, filled, none over another', wrong, [])
show(cue_kinds.VIDEO)
lone = next(s for s in session.SUBTITLE.segments if s['text'] == 'v4.0')
above = w.video_lanes[2][0] - 10
for _again in range(4):
    w._drag_to_layer(lone, above)
check('dragged over the top lane it goes no further than a new layer', lone['layer'], 3)
w._kept_layers = frozenset()
lone['layer'] = 1
hello['dubbing'] = [{'path': '/none.wav', 'start': 1.0, 'end': 3.5, 'segments': [{'start': 0.0, 'end': 2.5, 'offset': 0.0}]}]
show(cue_kinds.VIDEO, cue_kinds.AUDIO_CLIP)
grabbed()
check('with audio clips shown the video layers leave them their room', w.video_lanes, as_ever[1])
show(*every)
check('all shown again: as it was', (w.lanes, w.video_lanes, w.title_lanes), as_ever)
session.SUBTITLE.segments = kept

print()
print('FAILED: ' + ', '.join(fails) if fails else 'ALL PASS')
sys.exit(1 if fails else 0)
