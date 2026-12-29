"""Titles' tracks on the timeline: two titles are never over one another on
one track. Those of an old file, a new one, a pasted one and one dropped on
another get a track of their own; a title is dragged from track to track;
the tracks are kept in the project, and those above are drawn over.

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
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
app = QApplication([])
from subtitld.modules import (burned_video, config, cue_clipboard, cue_kinds, history, screen_text, session,
                              subtitles, timeline_themes, title_themes, usf)
from subtitld.modules.segment import Subtitle
from subtitld.interface import timeline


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


def title(start, end, text, **more):
    return dict(cue_kinds.new_title(start, end, text=text, theme='subtitld.plain'), id=text, **more)


def layers(segments=None):
    return {cue['text']: cue_kinds.layer_of(cue)
            for cue in cue_kinds.of_kind(session.SUBTITLE.segments if segments is None else segments, cue_kinds.TITLE)}


def named(text):
    return next(cue for cue in session.SUBTITLE.segments if cue['text'] == text)


session.CONFIG = config.Config(); session.CONFIG['timeline_zoom'] = 100
timeline_themes.apply('subtitld.classic-light')
session.VIDEO = {'duration': 9.0}
session.SPEAKERS = {'A': {}}
session.SUBTITLE = Subtitle({'segments': [{'start': 1.0, 'end': 3.5, 'text': 'Hello', 'speaker': 'A'},
                                          title(0.5, 3.0, 'a')], 'selected': None, 'position': 8.0})
history.history_clear()
host = Host(); timeline.load(host); host.layout().addWidget(host.timeline_scroll); host.show(); QTest.qWait(200)
w = host.timeline_widget
w._apply_geometry()

print('settled')
cues = [title(0, 4, 'a'), title(2, 6, 'b'), title(3, 8, 'c'), title(8, 9, 'd')]
check('some moved', cue_kinds.settle_titles(cues), True)
check('those over one another each above the last, the free one left', layers(cues), {'a': 1, 'b': 2, 'c': 3, 'd': 1})
check('nothing left to move', cue_kinds.settle_titles(cues), False)
cues = [title(0, 4, 'a'), title(2, 6, 'b')]
cue_kinds.settle_titles(cues, moved=cues[0])
check('the one changed gives way', layers(cues), {'a': 2, 'b': 1})
cues = [title(0, 2, 'a'), title(2, 4, 'b'), dict(title(1, 3, 'x'), kind='video')]
check('one after another on one track, video layers aside', cue_kinds.settle_titles(cues), False)
made = screen_text.stacked([title(0, 3, 'x'), title(2, 5, 'y'), title(4, 6, 'z')], [title(5.5, 7, 'there')], 'title')
check('found on screen: the lowest free track each', layers(made), {'x': 1, 'y': 2, 'z': 3})

print('lanes')
one = (dict(w.title_lanes), w.subtitle_y)
check('one track: the band of the look', list(w.title_lanes.values()), [w.lane('title')])
session.SUBTITLE.segments.append(title(2.0, 5.0, 'b'))
session.set_unsaved()
check('one put over another settled when the project changes', layers(), {'a': 1, 'b': 2})
w._apply_geometry()
(top1, h1), (top2, h2) = w.title_lanes[1], w.title_lanes[2]
check('track 1 lowest', top1 >= top2 + h2, True)
check('the subtitles make room', w.subtitle_y > one[1] and w.subtitle_y >= top1 + h1, True)
check('boxes apart', w.box_rect(named('a')).intersects(w.box_rect(named('b'))), False)
image = QImage(w.size(), QImage.Format_ARGB32); image.fill(QColor('white')); w.render(image)


def click(pt):
    QTest.mouseMove(w, pt); QTest.qWait(20)
    QTest.mousePress(w, Qt.LeftButton, Qt.NoModifier, pt); QTest.qWait(20)
    QTest.mouseRelease(w, Qt.LeftButton, Qt.NoModifier, pt); QTest.qWait(20)
    selected = session.SUBTITLE.selected
    return selected['text'] if selected else None


def drag(cue, to_y, dx=0):
    start = w.box_rect(cue).center().toPoint()
    end = QPoint(start.x() + dx, int(to_y))
    QTest.mouseMove(w, start); QTest.qWait(20)
    QTest.mousePress(w, Qt.LeftButton, Qt.NoModifier, start); QTest.qWait(20)
    QTest.mouseMove(w, QPoint(start.x() + dx // 2, int((start.y() + to_y) / 2))); QTest.qWait(20)
    for _ in range(3):
        QTest.mouseMove(w, end); QTest.qWait(20)
    QTest.mouseRelease(w, Qt.LeftButton, Qt.NoModifier, end); QTest.qWait(20)


print('clicked and dragged')
for text in ('a', 'b'):
    session.SUBTITLE.selected = None
    check(f'{text} selected on its track, where both are in time',
          click(QPoint(int(2.5 * w.width_proportion), int(w.box_rect(named(text)).center().y()))), text)
session.SUBTITLE.selected = None
check('an empty stretch of a track takes nothing', click(QPoint(int(1.2 * w.width_proportion), int(top2 + h2 / 2))), None)
check('the subtitle still clicks', click(w.box_rect(named('Hello')).center().toPoint()), 'Hello')
history.history_clear()
drag(named('b'), top1 + h1 / 2)
check('onto a track another is on then: kept on its own', layers(), {'a': 1, 'b': 2})
times = (named('a')['start'], named('a')['end'])
drag(named('a'), top2 - 4)
check('above the top track: one track up, not more and more', layers(), {'a': 3, 'b': 2})
check('its time kept', (named('a')['start'], named('a')['end']), times)
w._apply_geometry()
check('the track it left gone', sorted(w.title_lanes), [2, 3])
history.history_undo()
w._apply_geometry()
check('one undo step takes it back', layers(), {'a': 1, 'b': 2})
session.SUBTITLE.selected = None
drag(named('a'), top1 + h1 / 2, dx=60)
check('dragged along its track under another: free to', layers(), {'a': 1, 'b': 2})
session.CONFIG['timeline']['snap'] = False
named('a')['start'], named('a')['end'] = 0.5, 1.5
named('b')['start'], named('b')['end'], named('b')['layer'] = 3.0, 5.0, 1
w._apply_geometry()
history.history_clear()
drag(named('a'), w.box_rect(named('a')).center().y(), dx=int(2.5 * w.width_proportion))
check('dropped on another with snapping off: a track above, the other where it was', layers(), {'a': 2, 'b': 1})
history.history_undo()
check('undone in one step', (layers(), named('a')['start']), ({'a': 1, 'b': 1}, 0.5))
session.CONFIG['timeline']['snap'] = True

print('new and pasted')
session.SUBTITLE.selected = None
new = subtitles.add_title(position=3.5, duration=3.0, text='new')
check('a new one over another: above it, neither cut short',
      (cue_kinds.layer_of(new), new['end'], named('b')['end']), (2, 6.5, 5.0))
pasted = cue_clipboard.paste(cue_clipboard.load(cue_clipboard.dump(named('b'))), 4.0)
check('a pasted one above both', cue_kinds.layer_of(pasted), 3)
hello = named('Hello')
hello['start'], hello['end'] = 3.2, 4.2
title_themes.make_title(hello)
session.SUBTITLE.selected = hello
session.set_unsaved()
check('a subtitle turned into a title: above those there', cue_kinds.layer_of(hello), 4)
title_themes.make_subtitle(hello)
check('and back: no track', 'layer' in hello, False)

print('kept in the project')
cues = [title(0, 4, 'a', layer=2), title(2, 6, 'b')]
folder = tempfile.mkdtemp()
from subtitld.modules import file_io
path = os.path.join(folder, 'p.usfx')
session.SUBTITLE.segments = cues
session.SUBTITLE.filepath = path
print('   drawn:', [cue['text'] for cue in cue_kinds.titles(cues)])
check('drawn lowest track first', [cue['text'] for cue in cue_kinds.titles(cues)], ['b', 'a'])
text = usf.USFWriter().write(cues)
back = usf.USFReader().read(text)
check('written and read', layers(back), {'a': 2, 'b': 1})
old = text.replace(' subtitldcc:title-layer="2"', '')
check('(the old file says no track)', old != text, True)
check('an old file: settled as it opens', layers(usf.USFReader().read(old)), {'a': 1, 'b': 2})

print('burned in')
pictures = []
for name, color, layer, start in (('red', 'red', 2, 0.0), ('blue', 'blue', 1, 0.5)):
    picture = QImage(8, 8, QImage.Format_ARGB32); picture.fill(QColor(color))
    file = os.path.join(folder, f'{name}.png'); picture.save(file)
    pictures.append({'path': file, 'start': start, 'end': 2.0, 'x': 0, 'y': 0, 'width': 8, 'height': 8, 'title': True,
                     'layer': layer})
burned_video.concat_list(pictures, (16, 16), 2.0, folder)
frame = next(QImage(str(p)) for p in Path(folder).glob('frame*.png') if QImage(str(p)).pixelColor(2, 2).alpha())
colors = {QImage(str(p)).pixelColor(2, 2).name() for p in Path(folder).glob('frame*.png')}
check('the upper track over the lower, though it starts first', colors, {'#ff0000'})

print('ALL PASS' if not fails else f'FAILED: {fails}')
sys.exit(1 if fails else 0)
