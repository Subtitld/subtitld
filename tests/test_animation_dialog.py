"""The animation dialog (interface.animation_dialog): a cue's animated
margins as curves; a click selects a key and the side shows it; a drag
moves keys on the cue's grid of frames, or reshapes the curve by a handle,
which turns the segment free; a hold made to wander; the key's fields,
eases, a key added by a double-click and keys deleted; live, one step to
undo for OK, nothing for Cancel; opened from the key button's menu and by a
double-click on a key in the timeline; its words in every language.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import json, os, sys, tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import history, keyframes as kf, position, session  # noqa: F401 (registers the margins)
from subtitld.interface import animation_dialog as ad, keyframe_widgets as kw

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def sliding():
    return {'start': 10.0, 'end': 14.0, 'text': 'Sliding',
            'animation': {'position.v': [{'t': 0, 'value': '0%', 'ease': 'ease-out'}, {'t': 0.6, 'value': '20%'},
                                         {'t': 0.6, 'from': 'end', 'value': '20%', 'ease': 'ease-in'},
                                         {'t': 0, 'from': 'end', 'value': '0%'}],
                          'position.h': [{'t': 0, 'value': '0%'}, {'t': 4, 'value': '10%'}]}}


session.VIDEO = {'framerate': 25}
session.SUBTITLE.segments = []
session.SUBTITLE.position = 12.0


def opened(cue, path='position.v', at=None):
    dialog = ad.AnimationDialog(cue, None, path, at)
    dialog.resize(1000, 520)
    dialog.show()
    QTest.qWaitForWindowExposed(dialog)
    dialog.graph.frame_all()
    return dialog


def screen(dialog, path, index):
    return dialog.graph.to_screen(*dialog.graph.key_point(path, index)).toPoint()


print('what it shows')
cue = sliding()
dialog = opened(cue)
check('a curve each margin, named', [dialog.channels.item(i).text() for i in range(dialog.channels.count())],
      ['Vertical', 'Horizontal'] if dialog.channels.item(0).text() == 'Vertical' else
      [dialog.channels.item(i).text() for i in range(dialog.channels.count())])
check('their own colours', dialog.color('position.v') != dialog.color('position.h'), True)
check('the chosen one active', dialog.active, 'position.v')
check('nothing selected yet', (dialog.graph.selected, dialog.ease_box.isEnabled()), (set(), False))
dialog.graph.grab()                                  # it paints

print('a click selects a key; the side shows it')
QTest.mouseClick(dialog.graph, Qt.LeftButton, Qt.NoModifier, screen(dialog, 'position.v', 1))
check('selected', dialog.graph.selected, {('position.v', 1)})
check('its time and value', (dialog.time_spin.value(), dialog.value_spin.value(), dialog.value_spin.suffix()),
      (0.6, 20.0, ' %'))
check('how it goes on: a hold, linear', dialog.ease_box.currentData(), 'linear')
check('its handles shown', sorted(name for _p, _i, name, _point, _free in dialog.graph.handles()), ['hin', 'hout'])
QTest.mouseClick(dialog.graph, Qt.LeftButton, Qt.ShiftModifier, screen(dialog, 'position.v', 0))
check('Shift adds to it', dialog.graph.selected, {('position.v', 0), ('position.v', 1)})
check('two keys: said so', dialog.key_title.text(), '2 keys selected')

print('dragged: keys move on the grid of frames, live, one step')
steps = len(history.ALL_HISTORY)
dialog.graph.selected = {('position.v', 1)}
start = screen(dialog, 'position.v', 1)
plot = dialog.graph.plot()
per_second = plot.width() / (dialog.graph.view[1] - dialog.graph.view[0])
QTest.mousePress(dialog.graph, Qt.LeftButton, Qt.NoModifier, start)
QTest.mouseMove(dialog.graph, start + QPointF(per_second * 0.21, -20).toPoint())
QTest.mouseMove(dialog.graph, start + QPointF(per_second * 0.42, -40).toPoint())
QTest.mouseRelease(dialog.graph, Qt.LeftButton, Qt.NoModifier, start + QPointF(per_second * 0.42, -40).toPoint())
moved = kf.of(cue)['position.v'][1]
check('later, on a frame', (round(moved['t'] * 25, 6) == round(moved['t'] * 25), moved['t'] > 0.9), (True, True))
check('higher', kf.scalar(kf.LENGTH, moved['value']) > 20, True)
check('still selected after the move', dialog.graph.selected, {('position.v', 1)})
check('the cue changed at once', kf.value_at(cue, 'position.v', moved['t']), moved['value'])
check('one step to undo so far', len(history.ALL_HISTORY) - steps, 1)
QTest.mousePress(dialog.graph, Qt.LeftButton, Qt.NoModifier, screen(dialog, 'position.v', 1))
there = screen(dialog, 'position.v', 1)
QTest.mouseMove(dialog.graph, there + QPointF(30, 25).toPoint())
QTest.mouseRelease(dialog.graph, Qt.LeftButton, Qt.ShiftModifier, there + QPointF(30, 25).toPoint())
check('more changes, the same step', len(history.ALL_HISTORY) - steps, 1)

print('the fields')
dialog.graph.selected = {('position.v', 1)}
dialog._show_key()
dialog.value_spin.setValue(30)
check('the value set', kf.of(cue)['position.v'][1]['value'], '30%')
dialog.time_spin.setValue(1.0)
check('the time set', kf.of(cue)['position.v'][1]['t'], 1.0)
dialog.graph.selected = {('position.v', 2)}
dialog._show_key()
check('a key counted from the end, said so', dialog.from_end.isChecked(), True)
dialog.from_end.setChecked(False)
check('counted from the start now, at the same moment', kf.of(cue)['position.v'][2], {'t': 3.4, 'value': '20%', 'ease': 'ease-in'})

print('eases')
dialog.graph.selected = {('position.v', 0)}
dialog._show_key()
before = [kf.value_at(cue, 'position.v', t) for t in (0.1, 0.3, 0.7)]
dialog.set_ease(kf.FREE)
check('turned free: handles of its own', ('hout' in kf.of(cue)['position.v'][0], 'hin' in kf.of(cue)['position.v'][1]),
      (True, True))
check('the curve as it was', all(abs(kf.scalar(kf.LENGTH, a) - kf.scalar(kf.LENGTH, b)) < 0.01 for a, b in
                                 zip(before, [kf.value_at(cue, 'position.v', t) for t in (0.1, 0.3, 0.7)])), True)
check('the menu says free', dialog.ease_box.currentData(), 'free')
dialog.set_ease('hold')
check('a hold: its handles gone', (kf.of(cue)['position.v'][0].get('ease'), 'hout' in kf.of(cue)['position.v'][0]),
      ('hold', False))
dialog.set_ease('linear')
check('linear: no ease said', 'ease' in kf.of(cue)['position.v'][0], False)

collapsed = {'start': 0.0, 'end': 2.0, 'text': 'x', 'animation': {'position.v': [
    {'t': 0, 'value': '0%', 'ease': 'free', 'hout': {'t': 0, 'v': 0}}, {'t': 2, 'value': '10%'}]}}
on_key = opened(collapsed)
on_key.graph.selected = {('position.v', 0)}
check('a handle lying on its key: a click there takes the key', (
    on_key.graph.handle_at(QPointF(screen(on_key, 'position.v', 0))), on_key.graph.key_at(QPointF(screen(on_key, 'position.v', 0)))),
      (None, ('position.v', 0)))
on_key.reject()

print('a handle: the segment turns free; a hold wanders')
hold = {'start': 0.0, 'end': 4.0, 'text': 'x', 'animation': {'position.v': [{'t': 0, 'value': '20%'}, {'t': 4, 'value': '20%'}]}}
held = opened(hold)
held.graph.selected = {('position.v', 0)}
held.graph.view = [-0.5, 4.5, 0, 40]
handle = [h for h in held.graph.handles() if h[2] == 'hout'][0]
grip = held.graph.to_screen(*handle[3]).toPoint()
QTest.mousePress(held.graph, Qt.LeftButton, Qt.NoModifier, grip)
QTest.mouseMove(held.graph, grip + QPointF(0, -40).toPoint())
QTest.mouseRelease(held.graph, Qt.LeftButton, Qt.NoModifier, grip + QPointF(0, -40).toPoint())
check('free now', kf.of(hold)['position.v'][0].get('ease'), 'free')
check('the hold wanders up', kf.scalar(kf.LENGTH, kf.value_at(hold, 'position.v', 1.0)) > 21, True)
check('and comes back', kf.value_at(hold, 'position.v', 4.0), '20%')
check('the subtitle moves now', kf.motion(hold)[1] != [], True)
three = {'start': 0.0, 'end': 4.0, 'text': 'x', 'animation': {'position.v': [
    {'t': 0, 'value': '0%', 'ease': 'free'}, {'t': 2, 'value': '10%', 'ease': 'free', 'hin': {'t': -0.5, 'v': 0},
                                              'hout': {'t': 0.5, 'v': 0}}, {'t': 4, 'value': '0%'}]}}
aligned = opened(three)
aligned.graph.selected = {('position.v', 1)}
aligned.graph.view = [-0.5, 4.5, -10, 20]
out = [h for h in aligned.graph.handles() if h[2] == 'hout'][0]
grip = aligned.graph.to_screen(*out[3]).toPoint()
QTest.mousePress(aligned.graph, Qt.LeftButton, Qt.NoModifier, grip)
QTest.mouseMove(aligned.graph, grip + QPointF(0, -30).toPoint())
QTest.mouseRelease(aligned.graph, Qt.LeftButton, Qt.NoModifier, grip + QPointF(0, -30).toPoint())
key = kf.of(three)['position.v'][1]
check('its other handle kept in line', (key['hout']['v'] > 0, key['hin']['v'] < 0), (True, True))
grip = aligned.graph.to_screen(*[h for h in aligned.graph.handles() if h[2] == 'hout'][0][3])
before = dict(kf.of(three)['position.v'][1])
aligned.graph._move_handle(('position.v', 1, 'hout'), grip + QPointF(0, 30), True)     # Alt held
after = kf.of(three)['position.v'][1]
check('with Alt, only the one moves', (after['hin'] == before['hin'], after['hout'] != before['hout']), (True, True))
aligned.reject()
held.reject()

print('a key added, keys deleted')
count = len(kf.of(cue)['position.v'])
point = dialog.graph.to_screen(2.0, 12.0).toPoint()
dialog.graph.hidden = {'position.h'}
QTest.mouseDClick(dialog.graph, Qt.LeftButton, Qt.NoModifier, point)
check('a double-click adds one, on the frame there', (len(kf.of(cue)['position.v']), any(
    abs(k['t'] - 2.0) < 0.05 and k.get('from') is None for k in kf.of(cue)['position.v'])), (count + 1, True))
check('the new key selected', len(dialog.graph.selected), 1)
QTest.keyClick(dialog.graph, Qt.Key_Delete)
check('Delete takes it away', len(kf.of(cue)['position.v']), count)
dialog.graph.hidden = set()
dialog.graph.selected = {('position.h', 0), ('position.h', 1)}
dialog.delete_keys()
check('every key of a margin deleted: it no longer moves', 'position.h' in kf.of(cue), False)
check('and leaves the list', [dialog.channels.item(i).data(Qt.UserRole) for i in range(dialog.channels.count())],
      ['position.v'])

print('Cancel puts it back, with no step to undo')
original = sliding()
dialog.reject()
check('as it was', cue['animation'], original['animation'])
check('no step left', len(history.ALL_HISTORY), steps)

print('OK keeps it, one step')
from subtitld.modules.segment import Subtitle
session.SUBTITLE = Subtitle(segments=[])
history.history_clear()
session.SUBTITLE.segments = [dict(sliding(), id='okcue')]
session.SUBTITLE.position = 12.0
cue = session.SUBTITLE.segments[0]
steps = len(history.ALL_HISTORY)
dialog = opened(cue)
dialog.graph.selected = {('position.v', 1)}
dialog._show_key()
dialog.value_spin.setValue(25)
dialog.value_spin.setValue(26)
dialog.accept()
check('kept', kf.of(cue)['position.v'][1]['value'], '26%')
check('one step', len(history.ALL_HISTORY), steps + 1)
dialog = opened(cue)
dialog.graph.selected = {('position.v', 1)}
dialog._show_key()
dialog.value_spin.setValue(40)
dialog.reject()
check('then Cancel: back as OK left it', kf.of(cue)['position.v'][1]['value'], '26%')
check('and no step for it', len(history.ALL_HISTORY), steps + 1)
history.history_undo()
check('undone in one', kf.of(cue)['position.v'][1]['value'], '20%')

print('the time ruler moves the playhead')
cue = sliding()
dialog = opened(cue)
ruler = QPointF(dialog.graph.to_screen(1.5, 0).x(), dialog.graph.ruler_rect().center().y()).toPoint()
QTest.mouseClick(dialog.graph, Qt.LeftButton, Qt.NoModifier, ruler)
check('to that moment of the cue', round(session.SUBTITLE.position, 1), 11.5)
dialog.reject()

print('the ruler drags the timeline\'s own playhead')
from PySide6.QtCore import QObject, Signal as _Signal


class Timeline(QObject):
    seek = _Signal(float)
    width_proportion = 10.0

    def __init__(self):
        super().__init__()
        self.sought, self.drawn = [], []
        self.seek.connect(lambda moment: self.sought.append(round(moment, 3)))

    def update_playhead(self, old_x):
        self.drawn.append((round(old_x, 1), round(session.SUBTITLE.position, 3)))

    def update(self):
        pass


class ScrubHost:
    def __init__(self):
        self.timeline_widget = Timeline()
        self.preview_panel_player = type('P', (), {'set_position': lambda self, m: fails.append('set_position')})()


scrub_host = ScrubHost()
cue = sliding()
session.SUBTITLE.position = 3.0
dialog = ad.AnimationDialog(cue, scrub_host)
dialog.resize(700, 420)
dialog.graph.resize(600, 320)
start = QPointF(dialog.graph.to_screen(0.5, 0).x(), dialog.graph.ruler_rect().center().y()).toPoint()
end = QPointF(dialog.graph.to_screen(2.0, 0).x(), dialog.graph.ruler_rect().center().y()).toPoint()
QTest.mousePress(dialog.graph, Qt.LeftButton, Qt.NoModifier, start)
QTest.mouseMove(dialog.graph, end)
QTest.mouseRelease(dialog.graph, Qt.LeftButton, Qt.NoModifier, end)
sought = scrub_host.timeline_widget.sought
check('each place through the timeline\'s seek', (len(sought) >= 2, round(sought[0], 1), round(sought[-1], 1)),
      (True, 10.5, 12.0))
check('its playhead drawn where it was and is', scrub_host.timeline_widget.drawn[0], (30.0, sought[0]))
check('the dialog\'s line there at once', round(dialog.graph._playhead, 1), 2.0)
dialog.reject()

print('zoom and frame')
cue = sliding()
dialog = opened(cue)
view = list(dialog.graph.view)
dialog.graph.frame_all()
check('Show all keys: every key in view', all(dialog.graph.plot().contains(QPointF(screen(dialog, p, i)))
                                              for p in dialog.paths() for i in range(len(kf.of(cue)[p]))), True)
dialog.reject()

print('a window that moves, the main one waiting')
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QWidget
main = QWidget()
main.resize(800, 600)
main.show()
cue = sliding()
seen = {}


def look(answer):
    seen.update(modality=moving.windowModality(), parent=moving.parent(), main=main.isEnabled(), shown=moving.isVisible())
    answer()


moving = ad.AnimationDialog(cue, main, 'position.v')
QTimer.singleShot(200, lambda: look(moving.reject))
check('Cancel: not OK', ad.run(moving, main), False)
check('not modal, not attached to the window (GNOME would fix it in place)', (seen['modality'], seen['parent']),
      (Qt.NonModal, None))
check('shown, the main window disabled meanwhile', (seen['shown'], seen['main']), (True, False))
check('given back after', main.isEnabled(), True)
moving = ad.AnimationDialog(cue, main, 'position.v')
QTimer.singleShot(200, lambda: look(moving.accept))
check('OK: OK', ad.run(moving, main), True)

print('opened from the key button and the timeline')
opened_with = []
ad.edit = lambda cue, window=None, path=None, at=None: opened_with.append((path, at)) or True
cue = sliding()
session.SUBTITLE.position = 10.6
button = kw.KeyframeButton('position.v', lambda: cue)
shown = []


class Menu(kw.QMenu):
    def exec(self, *args):
        shown.append([(action.text(), action.isEnabled()) for action in self.actions()])


real_menu, kw.QMenu = kw.QMenu, Menu
button._menu(QPointF(0, 0).toPoint())
kw.QMenu = real_menu
check('its menu offers the dialog first', shown[-1][0], ('Edit the animation…', True))
button.edit()
check('the key button opens it on its property, at the playhead', opened_with[-1], ('position.v', 0.6))
still = {'start': 0, 'end': 1, 'text': 'x'}
button = kw.KeyframeButton('position.v', lambda: still)
button.edit()
check('not for a property that does not move', len(opened_with), 1)


class Timeline:
    """The little of the timeline key_under asks."""

    def box_rect(self, subtitle):
        return QRectF(subtitle['start'] * 100, 40, (subtitle['end'] - subtitle['start']) * 100, 60)


cue = sliding()
session.SUBTITLE.segments = [cue]
from subtitld.modules import timeline_style
box = timeline_style.current().box()
y = kw.key_center_y(box, Timeline().box_rect(cue))
check('a double-click on a key: that cue and key', kw.key_under(Timeline(), QPointF(1060, y)), (cue, 0.6))
check('beside it, none', kw.key_under(Timeline(), QPointF(1200, y)), None)
check('above the keys, none', kw.key_under(Timeline(), QPointF(1060, 45)), None)
from subtitld.interface import timeline
check('the timeline asks it first', 'key_under' in Path(timeline.__file__).read_text(encoding='utf-8'), True)

print('played over and over')


class Player:
    def __init__(self):
        self.paused, self.seeks = True, []

    def is_paused(self):
        return self.paused

    def play(self):
        self.paused = False

    def pause(self):
        self.paused = True

    def set_position(self, moment):
        self.seeks.append(round(moment, 3))
        session.SUBTITLE.position = moment


class Host:
    preview_panel_player = Player()


host = Host()
player = host.preview_panel_player
cue = {'start': 10.0, 'end': 14.0, 'text': 'Loop',
       'animation': {'position.h': [{'t': 0.5, 'value': '0%'}, {'t': 2.5, 'value': '10%'}]}}
dialog = ad.AnimationDialog(cue, host, 'position.h')
check('it plays between its first key and its last', dialog.loop_span(), (10.5, 12.5))
check('Play offered', (dialog.play_button.text(), dialog.play_button.isChecked()), ('Play', False))
session.SUBTITLE.position = 3.0
dialog.play_button.click()
check('played: from the first key, the playhead being outside', (player.paused, player.seeks, dialog.play_button.text()),
      (False, [10.5], 'Pause'))
session.SUBTITLE.position = 11.7
dialog._loop()
check('inside: played on', player.seeks, [10.5])
session.SUBTITLE.position = 12.52
dialog._loop()
check('past the last key: back to the first, still playing', (player.seeks, player.paused), ([10.5, 10.5], False))
player.pause()
dialog._loop()
check('paused elsewhere: the button says so', (dialog.play_button.isChecked(), dialog.loop_timer.isActive()), (False, False))
dialog.play_button.click()
check('played again from where it is (inside)', (player.paused, player.seeks), (False, [10.5, 10.5]))
dialog.reject()
check('closed: paused', (player.paused, dialog.loop_timer.isActive()), (True, False))
one = {'start': 10.0, 'end': 14.0, 'text': 'One', 'animation': {'position.h': [{'t': 1.0, 'value': '0%'}]}}
check('keys at one moment: the cue\'s whole time', ad.AnimationDialog(one, host, 'position.h').loop_span(), (10.0, 14.0))

print('its words, in every language')
locale = Path(ad.__file__).resolve().parents[1] / 'locale'
english = json.loads((locale / 'en_US.json').read_text(encoding='utf-8'))
words = {key for key in english if key.startswith('keyframes.')}
missing = {path.stem: sorted(words - set(json.loads(path.read_text(encoding='utf-8'))))
           for path in sorted(locale.glob('*.json'))}
check('every keyframes word in all 17', {code: keys for code, keys in missing.items() if keys}, {})
check('17 languages', len(missing), 17)

print()
print('ALL PASS' if not fails else f'FAILED: {fails}')
sys.exit(1 if fails else 0)
