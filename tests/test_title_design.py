"""The title editor's Design side (interface/title_design.py and
title_canvas.py): layers selected, moved, sized, turned and changed on the
picture and beside it, as text in the code with one undo.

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
from PySide6.QtCore import QEventLoop, QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QPlainTextEdit
app = QApplication([])
from subtitld.interface import subtitle_renderer, title_design, title_editor
from subtitld.modules import config, session, theme_design, themes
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


def control(editor, label):
    """The control of the property on the line that says `label`."""
    return next(widget for widget in editor.panel.controls if widget.accessibleName() == label)


print('what it opens with')
editor = opened(START)
canvas, panel = editor.preview, editor.panel
name, role, card = named(editor, 'Name'), named(editor, 'Role'), named(editor, 'Card')
check('Design, with its layers', (editor.views.currentIndex(), sorted(panel.tree.items) == sorted(l.n for l in canvas.layers)), (0, True))
check('where each is', all(l.n in canvas.boxes for l in canvas.layers), True)
check('nothing changed by looking', editor.text() == START, True)
check('nothing selected: its settings', bool(panel.controls) and 'Name size' in [w.accessibleName() for w in panel.controls], True)

print('selecting')
QTest.mouseClick(canvas, Qt.LeftButton, Qt.NoModifier, spot(editor, name))
check('on the picture: in the list too', (editor.chosen, [i.data(0, Qt.UserRole) for i in panel.tree.selectedItems()]), ([name], [name]))
panel.tree.clearSelection()
panel.tree.items[role].setSelected(True)
check('in the list: on the picture too', (editor.chosen, canvas.chosen), ([role], [role]))
aside = spot(editor, name) - QPoint(40, 0)       # not where the handle that turns the other is
QTest.mouseClick(canvas, Qt.LeftButton, Qt.ShiftModifier, aside)
check('Shift: one more', sorted(editor.chosen), sorted([name, role]))
QTest.mouseClick(canvas, Qt.LeftButton, Qt.ShiftModifier, aside)
check('and one less', editor.chosen, [role])
QTest.mouseClick(canvas, Qt.LeftButton, Qt.NoModifier, QPoint(int(canvas.picture_rect().right()) - 4, int(canvas.picture_rect().top()) + 4))
check('beside everything: none', editor.chosen, [])
editor.choose([role])
editor.views.setCurrentIndex(1)
check('in the code: at its tag', 'id="role"' in editor.code.textCursor().block().text(), True)
editor.code.moveCursor(editor.code.textCursor().MoveOperation.Start)
editor.code.find('id="name"')
editor.cursor_timer.stop()
editor._cursor_to_layer()
check('and the code\'s cursor selects', editor.chosen, [name])
editor.code.moveCursor(editor.code.textCursor().MoveOperation.Start)
editor.code.find('#role {')
editor._cursor_to_layer()
check('in its rule as well', editor.chosen, [role])
editor.views.setCurrentIndex(0)

print('with the mouse')
before, scale = at(editor, role), canvas.scale()
steps = editor.code.document().availableUndoSteps()
drag(editor, spot(editor, role), (40, -90), Qt.ControlModifier)
near('moved, as far as the mouse', [a - b for a, b in zip(at(editor, role), before)], [40 / scale, -90 / scale], 2 / scale + 6)
check('one step of the undo', editor.code.document().availableUndoSteps() - steps <= 1 and editor.changed(), True)
check('the file works', (editor.ok, editor.problems.count()), (True, 0))
editor.undo()
settle(editor)
check('undone: as it came', editor.text() == START, True)
near('and back in its place', at(editor, role), before)
editor.redo()
editor.undo()

editor.choose([])
card_at = at(editor, card)
panel.add('rectangle')
settle(editor)
made = editor.chosen[0]
near('a rectangle: over the title', at(editor, made), card_at)
near('which stays where it was', at(editor, card), card_at, 0.6)
check('drawn on top, and named', (editor.design().layer(made).name, canvas.boxes[made]['home']['w']), ('Rectangle', 320))
box = dict(canvas.boxes[made]['home'])
drag(editor, spot(editor, made, (1, 1)), (30, 20))
after = canvas.boxes[made]['home']
near('sized by a corner', [after['w'] - box['w'], after['h'] - box['h']], [30 / scale, 20 / scale], 1 / scale + 1)
near('the other corner stays', [after['c'][0] - after['w'] / 2, after['c'][1] - after['h'] / 2],
     [box['c'][0] - box['w'] / 2, box['c'][1] - box['h'] / 2], 1)
top, middle = spot(editor, made, (0, -2)), spot(editor, made)
QTest.mousePress(canvas, Qt.LeftButton, Qt.NoModifier, top)
QTest.mouseMove(canvas, middle + QPoint(middle.y() - top.y(), 0))
QTest.mouseRelease(canvas, Qt.LeftButton, Qt.NoModifier, middle + QPoint(middle.y() - top.y(), 0))
settle(editor)
check('turned a quarter', abs(canvas.boxes[made]['home']['m'][1]) > 0.999, True)
near('about its middle', at(editor, made), after['c'], 1)

print('held to the middle')
panel.add('ellipse')
settle(editor)
one = editor.chosen[0]
off = canvas.on_screen((960, 540)) - canvas.on_screen(at(editor, one))
drag(editor, spot(editor, one), (round(off.x()) + 3, round(off.y()) - 3))
near('close to the picture\'s middle: at it', at(editor, one), [960, 540], 0.6)
editor.choose([one])
panel.align('left')
settle(editor)
near('aligned: the safe area\'s left', [at(editor, one)[0] - 80], [canvas.safe_area()[0]], 0.6)
QTest.keyClick(canvas, Qt.Key_Right, Qt.ShiftModifier)
QTest.keyClick(canvas, Qt.Key_Down)
settle(editor)
near('the arrows', [at(editor, one)[0] - 80 - canvas.safe_area()[0], at(editor, one)[1] - 540], [10, 1], 0.6)

print('one change right after another')
shown, count = set(), 0
for turn in range(8):
    start, way = spot(editor, one), 1 if turn % 2 else -1
    QTest.mousePress(canvas, Qt.LeftButton, Qt.NoModifier, start)
    for step in range(8):
        QTest.mouseMove(canvas, start + QPoint(way * 4 * step, 0))
        until(lambda: False, 0.015)
    QTest.mouseRelease(canvas, Qt.LeftButton, Qt.NoModifier, start + QPoint(way * 28, 0))
    panel.add('line')
    editor.undo()
    editor.choose([one])
check('nothing is left waiting with the helper', until(lambda: not canvas.renderer.sent and not canvas.renderer.queue, 6), True)
settle(editor)
start = spot(editor, one)
QTest.mousePress(canvas, Qt.LeftButton, Qt.NoModifier, start)
for step in range(60):
    QTest.mouseMove(canvas, start + QPoint(step % 40, step % 9))
    until(lambda: False, 0.015)
    shown.add(canvas.renderer.last.get(id(canvas.cue)))
QTest.mouseRelease(canvas, Qt.LeftButton, Qt.NoModifier, start)
settle(editor)
check('the drawing follows the mouse', len(shown) > 5, True)
for _step in range(12):         # the undo back to before these
    if editor.design().declared(one, 'translate') and abs(at(editor, one)[1] - 541) < 0.6:
        break
    editor.undo()
    settle(editor)

print('hidden and locked, while designing')
item = panel.tree.items[one]
text = editor.text()
panel._clicked(item, title_design.LOCK)
QTest.mouseClick(canvas, Qt.LeftButton, Qt.NoModifier, spot(editor, one))
check('locked: the mouse goes past it', one in editor.chosen, False)
panel._clicked(item, title_design.LOCK)
panel._clicked(item, title_design.SEEN)
check('hidden in the picture', [one, 'visibility', 'hidden'] in canvas.renderer.patch, True)
panel.add('line')
settle(editor)
check('the same one, after a change', [title_design.layer_name(editor.design(), l) for l in canvas.layers if l.n in panel.hidden_numbers()],
      ['Ellipse'])
panel.remove()
settle(editor)
check('and not in the file', editor.text() == text, True)
panel._clicked(panel.tree.items[one], title_design.SEEN)

print('what it looks like')
editor.choose([role])
panel.show_properties()
spin = control(editor, 'Letter spacing')
steps = editor.text()
for value in (2, 3, 4):
    spin.setValue(value)
check('tried first', (editor.text() == steps, canvas.renderer.patch), (True, [[role, 'letter-spacing', '4px']]))
settle(editor)
check('then written, once', (editor.design().declared(role, 'letter-spacing'), canvas.boxes[role]['base']['letter-spacing']), ('4px', '4px'))
editor.undo()
check('one undo', editor.text() == steps, True)
settle(editor)
control(editor, 'Outline').setValue(3)
settle(editor)
stroke = lambda name: editor.design().declared(role, f'-webkit-text-stroke-{name}')
check('an outline: twice as wide under the letters, black at first',
      (stroke('width'), stroke('color'), editor.design().declared(role, 'paint-order'), control(editor, 'Outline').value()),
      ('6px', '#000000', 'stroke fill', 3))
editor.undo()
settle(editor)
check('one undo of it', editor.text() == steps, True)
before = at(editor, role)[0] - canvas.boxes[role]['home']['w'] / 2
control(editor, 'X').setValue(before + 25)
settle(editor)
near('X: its left edge', [at(editor, role)[0] - canvas.boxes[role]['home']['w'] / 2], [before + 25], 0.6)
control(editor, 'Width').setValue(500)
settle(editor)
near('Width', [canvas.boxes[role]['home']['w']], [500], 0.6)
editor.choose([one])
check('an ellipse has no corners to round', 'Rounded corners' in [w.accessibleName() for w in panel.controls], False)

print('settings')
editor.choose([name])
size = control(editor, 'Size')
size.setValue(90)
settle(editor)
field = next(f for f in themes.parse(editor.text()).fields if f['key'] == 'name_size')
near('one that is a setting: its default', [field['default'], theme_design.as_px(canvas.boxes[name]['base']['font-size'])], [90, 90], 0.1)
editor.choose([role])
layer = editor.design().layer(role)
panel._bind(layer, 'color', 'Color', lambda base: theme_design.hex_color(base['color']), True)
settle(editor)
fields = themes.parse(editor.text()).fields
check('a color people can change', (fields[-1]['type'], fields[-1]['label'], fields[-1]['default']), ('color', 'Role: color', '#ffd5dde6'))
panel._bind(layer, 'color', 'Color', lambda base: '', False)
settle(editor)
check('and not any more', ([f['label'] for f in themes.parse(editor.text()).fields if f['label'] == 'Role: color'],
                           canvas.boxes[role]['base']['color']), ([], 'rgb(213, 221, 230)'))

print('texts')
editor.choose([])
panel.add('text')
settle(editor)
new = editor.chosen[0]
words = panel.findChild(QPlainTextEdit, 'title_design_text')
words.setPlainText('Live & <now>')
settle(editor)
check('typed', (editor.design().words(new), '&lt;now&gt;' in editor.text()), ('Live & <now>', True))
wide = canvas.boxes[new]['home']['w']
panel.findChild(QCheckBox, 'title_design_slot').click()
settle(editor)
slots = themes.parse(editor.text()).slots
check('filled in for each title', (slots[-1]['label'], slots[-1].get('default')), ('Text', 'Live & <now>'))
check('its usual text drawn', abs(canvas.boxes[new]['home']['w'] - wide) < 1, True)
rows = panel.controls[control(editor, 'If too long')]
check('too long: a new line, unless said', rows[0](editor.design(), canvas.boxes[new]), 'wrap')

print('groups')
editor.choose([made, one])
before = [at(editor, made), at(editor, one)]
panel.group()
settle(editor)
group = editor.chosen[0]
check('two in one', (editor.design().layer(group).kind, len(editor.design().layer(group).children)), ('group', 2))
kids = editor.design().layer(group).children
near('where they were', [v for n in kids for v in at(editor, n)], [v for p in before for v in p], 1)
editor.panel._dropped(kids[1], -1, -1)
until(lambda: editor.design().layer(editor.chosen[0]).parent < 0)
settle(editor)
near('one dragged out of it in the list: in its place', at(editor, editor.chosen[0]), before[1], 1)
editor.undo()
settle(editor)
editor.choose([group])
panel.ungroup()
settle(editor)
check('and out of it', len(editor.chosen), 2)
near('there still', [v for n in editor.chosen for v in at(editor, n)], [v for p in before for v in p], 1)
panel.remove()
settle(editor)
check('both removed', [l for l in editor.design().layers() if l.name in ('Rectangle', 'Ellipse')], [])
editor.choose([name])
panel.remove()
check('the title\'s own text cannot be', named(editor, 'Name') >= 0, True)

print('in one block, or over the picture')
places = {l.key: at(editor, l.n) for l in canvas.layers if l.n in canvas.boxes and canvas.boxes[l.n]['home']['w']}
editor.change(lambda design: design.cover_picture(True, canvas.boxes, canvas.stage()))
settle(editor)
check('it places itself', (themes.parse(editor.text()).ignores_position, editor.ok), (True, True))
near('everything where it was', [v for l in canvas.layers if l.key in places for v in at(editor, l.n)],
     [v for l in canvas.layers if l.key in places for v in places[l.key]], 1.5)

print('cut off')
editor.reject = lambda: None
canvas.close_renderer()
themes.clear_draft() if hasattr(themes, 'clear_draft') else None
editor.hide()
editor = opened(LOWER.html)
canvas, panel = editor.preview, editor.panel
main = named(editor, 'Name')
editor.choose([main])
control(editor, 'Y').setValue(300)
settle(editor)
check('told which group cuts it', title_design.layer_name(editor.design(), editor.design().layer(panel._cut_by(canvas.boxes[main]))), 'Box')

print('while the code is broken')
good = editor.text()
editor.code.moveCursor(editor.code.textCursor().MoveOperation.Start)
editor.code.find('"slice"')
editor.code.textCursor().insertText('"slise"')
editor.check()
check('Design waits', (editor.ok, panel.isEnabled(), canvas.active), (False, False, False))
text = editor.text()
panel.add('text')
check('and changes nothing', editor.text() == text, True)
editor.undo()
check('put right', (editor.ok, panel.isEnabled(), canvas.active, editor.text() == good), (True, True, True, True))

print('a title\'s own settings')
canvas.close_renderer()
editor.hide()
editor = opened(LOWER.html, settings={'name_size': 80})
main = named(editor, 'Name')
editor.choose([main])
check('shown as the title has them', control(editor, 'Size').value(), 80.0)
control(editor, 'Size').setValue(44)
settle(editor)
check('changed in the design: no longer over it', ('name_size' in editor.settings, next(
    f['default'] for f in themes.parse(editor.text()).fields if f['key'] == 'name_size')), (False, 44))

print('Windows\' line ends, and a long picture')
editor.preview.close_renderer()
editor.hide()
long = 'data:image/png;base64,' + 'A' * 4000
editor = opened(LOWER.html.replace('</body>', f'<img id="pic" src="{long}">\n</body>').replace('\n', '\r\n'))
editor.panel.add('rectangle')
settle(editor)
check('kept, in what is new too', editor.text().replace('\r\n', '').count('\n'), 0)
check('the picture as it was', (long in editor.text(), long in editor.code.text()), (True, False))

print('a theme with only a sample in it')
editor.preview.close_renderer()
editor.hide()
classic = themes.available()['subtitld.classic']
editor = title_editor.TitleEditor(classic.html, 'subtitle')
check('its code', (editor.views.currentIndex(), editor.panel.isHidden(), editor.no_layers.isHidden()), (1, True, False))
editor.preview.close_renderer()

print()
print('ALL PASS' if not fails else f'{len(fails)} FAILED: {fails}')
sys.stdout.flush()
os._exit(1 if fails else 0)
