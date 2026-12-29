"""The title editor's timeline (interface/title_timeline.py): keys and bars
dragged, the intro and the outro stretched, ready-made animations, and the
layers' own handles and fields putting keys at the moment shown.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, sys, tempfile, time
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['QTWEBENGINE_CHROMIUM_FLAGS'] = os.environ.get('QTWEBENGINE_CHROMIUM_FLAGS', '') + ' --disable-gpu'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtCore import QEventLoop, QPoint, QPointF, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDoubleSpinBox, QSpinBox, QToolButton
app = QApplication([])
from subtitld.interface import subtitle_renderer, title_design, title_editor
from subtitld.modules import config, session, theme_motion, themes
from subtitld.modules.segment import Segment, Subtitle

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}'[:200] + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def near(name, got, want, by=3.0):
    ok = len(got) == len(want) and all(abs(a - b) <= by for a, b in zip(got, want))
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {[round(v, 1) for v in got]}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def until(condition, seconds=15):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        loop = QEventLoop()
        QTimer.singleShot(15, loop.quit)
        loop.exec()
    return condition()


if not subtitle_renderer.available():
    print('  [SKIP] no QtWebEngine to draw with')
    print('ALL PASS')
    os._exit(0)

session.CONFIG = config.Config(Path(tempfile.mkdtemp()) / 'c.config')
session.SUBTITLE = Subtitle(segments=[])
session.VIDEO = {'framerate': 25}
LOWER = themes.available()['subtitld.lower_third']
START = (themes.FOLDER if hasattr(themes, 'FOLDER') else Path(themes.__file__).parents[1] / 'themes') / 'starter.title'
START = Path(START).read_text(encoding='utf-8')


def opened(html, kind='title', **more):
    cue = Segment({'kind': 'title', 'start': 10, 'end': 14, 'text': 'Maria Souza', 'title_theme': LOWER.id,
                   'title_slots': {'role': 'Reporter'}, 'title_settings': {}}) if kind == 'title' else None
    editor = title_editor.TitleEditor(html, kind, cue=cue, **more)
    editor.resize(1280, 800)
    editor.show()
    settle(editor)
    return editor


def settle(editor):
    """Until the page has said where everything is in the file as it is now."""
    editor.flush()
    seen = []
    editor.preview.renderer.inspected.connect(lambda token, answer: seen.append((token, answer)))
    editor.ask_boxes(0)
    until(lambda: any(token == (editor.version, False) and answer for token, answer in seen))


def at(editor, n):
    return editor.preview.boxes[n]['home']['c']


def spot(editor, n, handle=(0, 0)):
    return editor.preview._spot(editor.preview.box(n), handle).toPoint()


def drag(editor, start, by, keys=Qt.NoModifier):
    canvas = editor.preview
    QTest.mousePress(canvas, Qt.LeftButton, keys, start)
    for step in range(1, 5):
        QTest.mouseMove(canvas, start + QPoint(round(by[0] * step / 4), round(by[1] * step / 4)))
        until(lambda: False, 0.03)
    # QTest's moves carry no keys: the last by the event itself.
    QTest.mouseRelease(canvas, Qt.LeftButton, keys, start + QPoint(*by))
    settle(editor)


def named(editor, name):
    design = editor.design()
    return next(layer.n for layer in design.layers() if title_design.layer_name(design, layer) == name)



def view(editor):
    return editor.timeline.view


def track(editor, name, part='in', each=''):
    n = named(editor, name) if isinstance(name, str) else name
    return next(iter(editor.motion().of(n, part, each)), None)


def of(editor, name, prop, part='in'):
    return editor.motion().of(named(editor, name), part, '', prop)[0]


def place(editor, one, index=None, time=None):
    """Where a track's key, or a moment of its bar, is in the view."""
    v = view(editor)
    row = next(i for i, r in enumerate(v.rows) if r[0] == 'track' and one.id in [t.id for t in r[2].values()])
    return QPointF(v.x_of(one, one.keys[index].time if index is not None else time), v.row_top(row) + 11).toPoint()


def pull(editor, start, by, keys=Qt.NoModifier):
    v = view(editor)
    QTest.mousePress(v, Qt.LeftButton, Qt.NoModifier, start)
    for step in (1, 2, 3):
        # An event of its own: QTest's moves carry no keys.
        from PySide6.QtGui import QMouseEvent
        spot = QPointF(start) + QPointF(by * step / 3, 0)
        app.sendEvent(v, QMouseEvent(QMouseEvent.MouseMove, spot, v.mapToGlobal(spot), Qt.NoButton, Qt.LeftButton, keys))
    QTest.mouseRelease(v, Qt.LeftButton, keys, start + QPoint(round(by), 0))


def times(one):
    return [round(key.time) for key in one.keys]


def button(editor, moves):
    return next(b for b in editor.panel.findChildren(QToolButton, 'title_design_key') if b.property('moves') == moves)


def bare(editor, n):
    """A spot of the card none of its texts is over."""
    return spot(editor, n, (-1, -1)) + QPoint(14, 14)


print('the rows')
editor = opened(START)
check('shown', editor.timeline.isVisible(), True)
check('a row for each property that moves', [(r[0], r[2] if r[0] == 'layer' else (r[1], sorted(r[2]))) for r in view(editor).rows], [
    ('layer', 'Card'), ('track', ('Position', ['in', 'out'])), ('track', ('Opacity', ['in', 'out'])),
    ('layer', 'Logo'), ('track', ('Scale', ['in'])), ('layer', 'Name'), ('track', ('Position, Opacity (by word)', ['in']))])
editor.show_time(0.35)
check('the ruler and the time agree', round(view(editor).seconds_at(view(editor).x_at(0.35)), 3), 0.35)
for moment in (0.0, 0.9, 2.0, 3.5, 3.9):
    if abs(view(editor).seconds_at(view(editor).x_at(moment)) - moment) > 0.002:
        check(f"{moment} s there and back", view(editor).seconds_at(view(editor).x_at(moment)), moment)

print('dragged')
v, scale = view(editor), view(editor).scale()[0]
editor.show_time(2)
logo = of(editor, 'Logo', 'scale')
pull(editor, place(editor, logo, 1), 100 * scale)
check('a key, and the others stay', times(of(editor, 'Logo', 'scale')), [250, 660, 700])
check('selected', editor.timeline.selected, (logo.id, 1))
check('its layer too', editor.chosen, [named(editor, 'Logo')])
editor.undo()
check('one undo', editor.changed(), False)
slide = of(editor, 'Card', 'opacity')
pull(editor, place(editor, slide, 1), 97 * scale, Qt.ShiftModifier)
got = times(of(editor, 'Card', 'opacity'))
check('Shift holds to nothing', got[0] == 0 and 390 <= got[1] <= 404 and got[1] != 400, True)
editor.undo()
slide = of(editor, 'Card', 'opacity')
pull(editor, place(editor, slide, None, 150), 200 * scale)
check('a bar, whole', times(of(editor, 'Card', 'opacity')), [200, 500])
pull(editor, place(editor, of(editor, 'Card', 'opacity'), 1), 700 * scale)
check('past the intro, which grows', (times(of(editor, 'Card', 'opacity')), editor.motion().lengths()['in']), ([200, 1200], 1200))
editor.undo()
editor.undo()
pull(editor, QPoint(round(v.scale()[2]), 8), 300 * scale)
check('the intro longer', editor.motion().lengths(), {'in': 1200, 'out': 500})
editor.undo()
pull(editor, QPoint(round(v.scale()[3]), 8), -100 * scale)
check('the outro longer', editor.motion().lengths(), {'in': 900, 'out': 600})
editor.undo()
check('all undone', editor.changed(), False)
pull(editor, QPoint(round(v.x_at(0.1)), 12), 200 * scale)
check('the ruler moves the time', round(editor.preview.at, 2), 0.3)

print('keys')
slide = of(editor, 'Card', 'translate')
QTest.mouseDClick(v, Qt.LeftButton, Qt.NoModifier, place(editor, slide, None, 350))
check('one more', (len(times(of(editor, 'Card', 'translate'))), editor.timeline.selected[1]), (3, 1))
v.setFocus()
QTest.keyClick(v, Qt.Key_Right)
check('an arrow', times(of(editor, 'Card', 'translate')), [0, 360, 700])
QTest.keyClick(v, Qt.Key_Delete)
check('Delete', times(of(editor, 'Card', 'translate')), [0, 700])
editor.timeline.select(of(editor, 'Card', 'translate').id, 0)
panel = editor.timeline.keys
x = next(s for s in panel.findChildren(QDoubleSpinBox) if s.accessibleName() == 'X')
check('its value beside it', x.value(), -120.0)
x.setValue(-300)
check('changed', of(editor, 'Card', 'translate').keys[0].values, {'translate': '-300px 0'})
from subtitld.interface.title_timeline import Curve
curve = panel.findChild(Curve)
a = curve._spot(*curve.numbers[:2]).toPoint()
QTest.mousePress(curve, Qt.LeftButton, Qt.NoModifier, a)
QTest.mouseMove(curve, a + QPoint(20, -8))
QTest.mouseRelease(curve, Qt.LeftButton, Qt.NoModifier, a + QPoint(20, -8))
ease = of(editor, 'Card', 'translate').keys[0].ease
check('its curve, bent', ease.startswith('cubic-bezier(') and ease != 'cubic-bezier(.2, .8, .2, 1)', True)
editor.timeline.select(track(editor, 'Name', each='word').id, -1)
step = next(s for s in panel.findChildren(QSpinBox) if s.accessibleName() == 'Between each')
step.setValue(120)
check('words further apart, the intro long enough', (track(editor, 'Name', each='word').step, editor.motion().lengths()['in']), (120, 900))

print('the layers, at a moment')
other = opened(START)
card = named(other, 'Card')
other.choose([card])
other.show_time(0.3)
settle(other)
check('on its way', (other.moment(), other.keyed(card, 'translate'), other.keyed(card, 'opacity')), (('in', 300), True, False))
home = other.preview.boxes[card]['home']['c']
was = other.preview.boxes[card]['at']['c']
drag(other, bare(other, card), (60, -30))
now = other.preview.boxes[card]
check('dragging it is a key', times(of(other, 'Card', 'translate')), [0, 300, 700])
near('its own place stays', at(other, card), home, 0.6)
k = other.preview.scale()
near('and it is where it was put', now['at']['c'], [was[0] + 60 / k, was[1] - 30 / k], 8)
check('one undo', (other.undo(), other.changed())[1], False)
settle(other)
other.show_time(2)
settle(other)
before = of(other, 'Card', 'translate').keys[0].values['translate']
drag(other, bare(other, card), (60, 0))
after = of(other, 'Card', 'translate')
base = other.design().declared(card, 'translate')
check('in the middle it is its place, no key more', times(after), [0, 700])
moved = theme_motion._two(base)[0]
check('where it comes from goes along', theme_motion._two(after.keys[0].values['translate'])[0], round(-120 + moved, 1))
other.undo()
settle(other)
name = named(other, 'Role')
other.choose([name])
other.show_time(0.2)
settle(other)
button(other, 'opacity').click()
settle(other)
check('a property that did not move', times(of(other, 'Role', 'opacity')), [200, 900])
spin = next(w for w in other.panel.controls if isinstance(w, QDoubleSpinBox) and w.accessibleName() == 'Opacity')
spin.setValue(0)
settle(other)
check('its value there', (of(other, 'Role', 'opacity').keys[0].values, other.design().declared(name, 'opacity')), ({'opacity': '0'}, ''))
check('seen', round(float(other.preview.boxes[name]['now']['opacity']), 2), 0.0)
button(other, 'opacity').click()
check('taken out again', other.motion().of(name, None), [])

print('ready-made')
name = named(other, 'Name')
other.choose([name])
other.timeline.apply_preset('in', 'slide_bottom', 'char')
found = [(t.each, t.names) for t in other.motion().of(name, 'in', 'char')]
check('by letter', (found, other.motion().of(name, 'in', 'word'), other.design().manifest()['slice']),
      ([('char', ('translate',)), ('char', ('opacity',))], [], 'chars'))
check('played', other.play_button.isChecked(), True)
until(lambda: not other.play_button.isChecked(), 5)
check('and in the middle again', (other.play_button.isChecked(), other.in_middle()), (False, True))
other.timeline.apply_preset('out', 'wipe_left')
check('out', [(t.names, times(t)) for t in other.motion().of(name, 'out')], [(('clip-path',), [0, 500])])
check('works', (other.ok, other.problems.count()), (True, 0))
from PySide6.QtWidgets import QMenu
menu = QMenu()
other.timeline._offer(menu, 'in')
check('offered to a text people fill in', len([a for a in menu.actions() if a.menu()]), 3)
other.choose([named(other, 'Card')])
other.timeline._offer(menu, 'in')
check('a box only whole', len([a for a in menu.actions() if a.menu()]), 0)
other.views.setCurrentIndex(1)
check('not beside the code', other.timeline.isVisible(), False)

print('nothing moves')
still = opened(START.replace('"timing": {"intro": 900, "outro": 500},', ''))
still.choose([named(still, 'Role')])
check('no times', still.motion().lengths(), {'in': 0, 'out': 0})
still.timeline.apply_preset('in', 'fade')
check('and then some', (still.theme.timing['intro'], [t.names for t in still.motion().of(named(still, 'Role'))]), (700, [('opacity',)]))

print('the middle')
moving = opened(START)
moving.play_button.setChecked(False)
lengths, name = moving.motion().lengths(), named(moving, 'Name')
until(lambda: moving.timeline.cost.text() != '', 5)
check('an export: a frame each of the intro and the outro, and one', (lengths, moving.cost()[0]), ({'in': 900, 'out': 500}, 23 + 1 + 12))
still_cost = moving.cost()[0]
moving.choose([name])
moving.timeline.apply_preset('mid', 'float')
moving.play_button.setChecked(False)
settle(moving)
loop = moving.motion().of(name, 'mid')[0]
check('a loop of its own', (loop.kind, times(loop), loop.locked), ('loop', [0, 1200, 2400], ''))
until(lambda: moving.cost() is not None, 5)
check('more to draw', moving.cost()[0] > still_cost + 40, True)
check('and said', str(moving.cost()[0]) in moving.timeline.cost.text(), True)
pull(moving, place(moving, loop, 2), -60)
settle(moving)
shorter = moving.motion().of(name, 'mid')[0]
check('its last key dragged: a shorter round', (times(shorter)[1], times(shorter)[2] < 2400), (1200, True))
pull(moving, place(moving, shorter, 0), 40)
check('its first stays', times(moving.motion().of(name, 'mid')[0]), times(shorter))
moving.show_time((lengths['in'] + 300) / 1000)
settle(moving)
before = moving.code.text()
check('between two keys: a move is of the layer itself', moving.keyed(name, 'translate'), False)
own = moving.design().declared(name, 'translate') or '0 0'
moving.attempt([(name, 'translate', '30px 0')], 'test')
settle(moving)
moved = moving.motion().of(name, 'mid')[0]
check('and what it does goes along', (moving.design().declared(name, 'translate'), moved.keys[1].values), ('30px 0', {'translate': '30px -14px'}))
moving.timeline.show_key(moved, moved.keys[1].time)
settle(moving)
check('on a key: the key', (moving.keyed(name, 'translate'), moving.key_state(name, 'translate')), (True, 'key'))
moving.attempt([(name, 'translate', '30px -50px')], 'test')
settle(moving)
check('changed there', (moving.design().declared(name, 'translate'), moving.motion().of(name, 'mid')[0].keys[1].values),
      ('30px 0', {'translate': '30px -50px'}))
moving.toggle_key(name, 'opacity', 'mid')
settle(moving)
check('a key button: a loop of a property', (moving.motion().of(name, 'mid', name='opacity')[0].kind, moving.timeline.selected[1]), ('loop', 1))
role = named(moving, 'Role')
moving.choose([role])
moving.timeline.apply_preset('mid', 'zoom_in')
moving.play_button.setChecked(False)
settle(moving)
drift = moving.motion().of(role, 'mid')[0]
moving.timeline.set_length('in', lengths['in'] + 200)
settle(moving)
check('a drift stays from end to end', (moving.motion().of(role, 'mid')[0].kind, times(moving.motion().of(role, 'mid')[0])), ('drift', [0, 100]))
moving.timeline.apply_preset('mid', 'pulse', 'char')
moving.play_button.setChecked(False)
settle(moving)
check('by letter, for a text', [(t.each, t.kind, t.step > 0) for t in moving.motion().of(role, 'mid', 'char')], [('char', 'loop', True)])
moving.timeline.apply_preset('mid', '')
check('taken out', [t for t in moving.motion().tracks() if t.part == 'mid' and t.n == role], [])

for one in (editor, other, still, moving):
    one.play_button.setChecked(False)
    one.done(0)
print('FAILED: %s' % fails if fails else 'ALL PASS')
sys.stdout.flush()
os._exit(1 if fails else 0)
