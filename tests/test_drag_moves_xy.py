"""Dragging a subtitle on the preview sets its x and y (modules.appearance)
and leaves its margins (modules.position) as they are; and the formats that
place a subtitle write it where its x and y put it: ASS as a {\\pos} or a
{\\move}, WebVTT as percentages, TTML, DCP, SCC, CEA-708 and PAC as
margins. A subtitle not moved is written as it always was.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, re, sys, tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QWidget
app = QApplication([])
from subtitld.modules import (appearance, ass, dcp, history, keyframes as kf, mcc, pac, position, scc, session,
                              substation, ttml, webvtt)
from subtitld.interface import preview_panel

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


# -- The drag ----------------------------------------------------------------

class Item:
    def update(self):
        pass


class Player:
    """What the drag asks of the player, the subtitle shown at the middle of
    a 1000 by 500 picture."""
    _draggable = preview_panel.PlayerWidget._draggable
    _subtitle_drag_event = preview_panel.PlayerWidget._subtitle_drag_event

    def __init__(self, cue, stack=(0.0, 0.0)):
        self._subtitle_drag = self._subtitle_moved = None
        self._graphics_video_item = Item()
        self._subtitle_hits = [{'segment': cue, 'rect': QRectF(400, 200, 200, 50), 'video': QRectF(0, 0, 1000, 500),
                                'image': None, 'stack': QPointF(*stack)}]

    def is_playing(self):
        return False

    def _settle_moved(self):
        pass

    def _point_on_item(self, point):
        return QPointF(point)


viewport = QWidget()


def drag(cue, right, down, modifiers=Qt.NoModifier, at=0.0, stack=(0.0, 0.0)):
    session.SUBTITLE.segments = [cue]
    cue = session.SUBTITLE.segments[0]
    session.SUBTITLE.selected = cue
    session.SUBTITLE.position = cue['start'] + at
    player = Player(cue, stack)
    start, end = QPointF(500, 225), QPointF(500 + right, 225 + down)
    for kind, where, button, buttons in ((QEvent.MouseButtonPress, start, Qt.LeftButton, Qt.LeftButton),
                                         (QEvent.MouseMove, end, Qt.NoButton, Qt.LeftButton),
                                         (QEvent.MouseButtonRelease, end, Qt.LeftButton, Qt.NoButton)):
        player._subtitle_drag_event(viewport, QMouseEvent(kind, where, where, button, buttons, modifiers))
    return cue


def cue_of(**more):
    return dict({'id': 'a', 'start': 1.0, 'end': 5.0, 'text': 'Moved'}, **more)


print('dragging')
cue = drag(cue_of(), 100, -50)
check('its x and y, no margins', (cue.get('offset'), 'position' in cue), ({'x': 10.0, 'y': -10.0}, False))
cue = drag(cue, 50, 0)
check('again: from where it is', cue.get('offset'), {'x': 15.0, 'y': -10.0})
cue = drag(cue_of(position={'h': '12%', 'v': '30%'}), 0, 25)
check('placed by margins already: they stay', (cue['position'], cue.get('offset')), ({'h': '12%', 'v': '30%'}, {'y': 5.0}))
cue = drag(cue_of(), 100, 20, Qt.ShiftModifier)
check('Shift: one axis', cue.get('offset'), {'x': 10.0})
cue = drag(cue_of(), 1, 1)
check('a click moves nothing', 'offset' in cue, False)
cue = drag(cue_of(), 100, 0, stack=(0.0, -50.0))
check('moved clear of another: from where it was seen', cue.get('offset'), {'x': 10.0, 'y': -10.0})
sliding = cue_of(animation={'position.v': [{'t': 0, 'value': '10%'}, {'t': 2.0, 'value': '40%'}]})
cue = drag(sliding, 0, -50, at=1.0)
check('margins that move: their keys stay', ([k['value'] for k in kf.of(cue)['position.v']], cue.get('offset')),
      (['10%', '40%'], {'y': -10.0}))
title = drag(cue_of(kind='title'), 0, -50)
check('a title has no x and y: its margin', (title.get('offset'), position.of(title).v != ''), (None, True))
before = cue_of()
cue = drag(before, 100, 0)
history.history_undo()
check('one undo step', session.SUBTITLE.segments[0].get('offset'), None)

# -- The formats -------------------------------------------------------------

MOVED = cue_of(offset={'x': 15.0, 'y': -20.0})
PLACED = cue_of(position={'v': '30%'})          # where y -20 takes it from the title-safe 10%
STILL = cue_of()


def events(cue):
    return [line for line in ass.write([cue], 1920, 1080).splitlines() if line.startswith('Dialogue:')]


def ass_codes(cue):
    return re.findall(r'\\(?:pos|move)\([^)]*\)', events(cue)[0])


def back(cue):
    return ass.segments_of(substation.parse(ass.write([cue], 1920, 1080)))[0]


print('ASS')
check('a point: 65% across, 70% down', ass_codes(MOVED), ['\\pos(1248,756)'])
check('not moved: none', ass_codes(STILL), [])
check('placed by margins: none, its margin', (ass_codes(PLACED), events(PLACED)[0].split(',')[7]), ([], '324'))
for name, cue in (('bottom centre', MOVED), ('top left', cue_of(text='{\\an7}Moved', offset={'x': 5.0, 'y': 12.5})),
                  ('middle right', cue_of(text='{\\an6}Moved', offset={'x': -30.0, 'y': 4.0})),
                  ('across alone', cue_of(offset={'x': -12.0})), ('off the picture', cue_of(offset={'x': -80.0, 'y': 30.0})),
                  ('margins too', cue_of(text='{\\an9}Moved', position={'h': '15%', 'v': '20%'}, offset={'x': -4.0, 'y': 3.0}))):
    got, held = appearance.offset(back(cue)), appearance.offset(cue)
    check(f'opened again, {name}', all(abs(a - b) < 0.1 for a, b in zip(got, held)) or got, True)
slide = cue_of(animation={'offset.x': [{'t': 0, 'value': -50.0}, {'t': 1.0, 'value': 0.0}]}, offset={'y': -20.0})
check('x that moves: a move', ass_codes(slide), ['\\move(0,756,960,756,0,1000)'])
session.CONFIG['videoplayer'] = {'safe_margin_title_x': 5, 'safe_margin_title_y': 5}
check('from the title-safe area the settings have', ass_codes(MOVED), ['\\pos(1248,810)'])
session.CONFIG.pop('videoplayer')


def cue_line(cue):
    return next(line for line in webvtt.write([cue]).splitlines() if '-->' in line).split('--> ')[1].partition(' ')[2]


print('WebVTT')
check('percentages', cue_line(MOVED), 'line:70%,end position:65% align:center')
check('not moved: as always', [cue_line(cue_of(text=t + 'x')) for t in ('', '{\\an8}', '{\\an4}', '{\\an3}')],
      ['', 'line:0', 'line:50%,center position:10% align:start', 'position:90% align:end'])
check('top right', cue_line(cue_of(text='{\\an9}x', offset={'x': -5.0, 'y': 5.0})), 'line:15% position:85% align:end')
check('never off the picture', cue_line(cue_of(offset={'x': 90.0, 'y': 60.0})), 'line:100%,end position:100% align:center')
check('down the picture, from the right', cue_line(cue_of(text='{\\an9}x', writing='vertical-rl', offset={'x': -10.0, 'y': 5.0})),
      'vertical:rl line:20% position:15% align:start')

print('the formats with margins: as the margin that puts it there')
ONLY_UP = cue_of(offset={'y': -20.0})
writers = {'TTML': lambda cue: ttml.write([cue]), 'DCP': lambda cue: re.findall(r'Vposition="[^"]*"', str(dcp._subtitle_xml(cue, 1, 25, dcp.SMPTE))),
           'SCC': lambda cue: scc.write([cue]), 'CEA-708': lambda cue: mcc.caption_frames([cue], captions='708'),
           'PAC': lambda cue: pac.write([cue])}
for name, written in writers.items():
    check(f'{name}: as v 30%', written(ONLY_UP) == written(PLACED), True)
    check(f'{name}: not as one not moved', written(ONLY_UP) != written(STILL), True)

print()
if fails:
    print(f'FAILED: {fails}')
    sys.exit(1)
print('ALL PASS')
