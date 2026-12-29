"""Gradients, effects, masks and motion paths in the title editor, with its
window and its page (interface/title_effects.py): chosen beside the picture,
held on it, written in the code, and seen in what it draws.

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
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QPushButton
app = QApplication([])
from subtitld.interface import subtitle_renderer, title_design, title_editor, title_effects
from subtitld.modules import config, session, theme_design, theme_drawing, theme_effects, theme_path, themes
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
    return next(widget for widget in editor.panel.controls if widget.accessibleName() == label)


def button(editor, name):
    return editor.panel.findChild(QPushButton, name)


def pick(editor, name, value):
    """A choice of the properties made as the mouse does."""
    combo = editor.panel.findChild(QComboBox, name)
    combo.setCurrentIndex(combo.findData(value))
    combo.activated.emit(combo.currentIndex())
    until(lambda: False, 0.05)
    settle(editor)


def place(editor, x, y):
    return editor.preview.on_screen((x, y)).toPoint()


def click(editor, x, y, keys=Qt.NoModifier):
    QTest.mouseClick(editor.preview, Qt.LeftButton, keys, place(editor, x, y))


def pull(editor, start, end):
    canvas = editor.preview
    a, b = place(editor, *start), place(editor, *end)
    QTest.mousePress(canvas, Qt.LeftButton, Qt.NoModifier, a)
    for step in range(1, 5):
        QTest.mouseMove(canvas, a + QPoint(round((b.x() - a.x()) * step / 4), round((b.y() - a.y()) * step / 4)))
        until(lambda: False, 0.02)
    QTest.mouseRelease(canvas, Qt.LeftButton, Qt.NoModifier, b)


def colors(editor, at, spots):
    """What the picture has at places of the stage."""
    image = editor.preview.still(at)
    return [image.pixelColor(round(x / 3), round(y / 3)).getRgb()[:3] for x, y in spots]


def like(name, got, want, by=40):
    ok = all(abs(a - b) <= by for one, other in zip(got, want) for a, b in zip(one, other))
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got}' + ('' if ok else f'   (want {want})'))
    if not ok:
        fails.append(name)


WHOLE = theme_design.Design(START)
WHOLE.cover_picture(True, {}, (1920, 1080))
print('Gradients')
editor = opened(WHOLE.text)
name = next(layer.n for layer in editor.design().layers() if layer.slot == 'main')
editor.choose([name])
settle(editor)
pick(editor, 'title_design_fill_kind', 'linear')
check('the letters', theme_drawing.gradient(editor.design(), name, 'letters').kind, 'linear')
editor.change(lambda design: theme_drawing.set_gradient(design, name, 'letters', theme_effects.gradient(
    'linear-gradient(90deg, #ff0000 0%, #ff0000 50%, #0000ff 50%, #0000ff 100%)')))
settle(editor)


def inked(at):
    """How much red the left half of the name has and how much blue the right,
    and the other way round: letters that move are painted too, by one gradient."""
    image = editor.preview.still(at)
    left, top, right, bottom = (round(v / 3) for v in theme_design.bounds(editor.preview.boxes[name]['home']))
    found = {'red': [0, 0], 'blue': [0, 0]}
    for x in range(left, right):
        for y in range(top, bottom):
            red, _green, blue, _alpha = image.pixelColor(x, y).getRgb()
            side = x > (left + right) / 2
            if red > 150 and blue < 90:
                found['red'][side] += 1
            elif blue > 150 and red < 90:
                found['blue'][side] += 1
    return found


ink = inked(2.0)
check('painted once its letters have moved', ink['red'][0] > 100 and ink['blue'][1] > 100, True)
check('by one gradient', ink['red'][1] < ink['red'][0] / 8 and ink['blue'][0] < ink['blue'][1] / 8, True)
bar = editor.panel.findChild(title_effects.GradientBar)
stops = len(bar.gradient.stops)
QTest.mouseClick(bar, Qt.LeftButton, Qt.NoModifier, QPoint(round(bar._spot(0.25)), 10))
settle(editor)
check('a colour more where the bar is clicked', len(theme_drawing.gradient(editor.design(), name, 'letters').stops), stops + 1)
QTest.keyClick(editor.panel.findChild(title_effects.GradientBar), Qt.Key_Delete)
settle(editor)
check('and gone', len(theme_drawing.gradient(editor.design(), name, 'letters').stops), stops)
card = named(editor, 'Card')
editor.choose([card])
settle(editor)
pick(editor, 'title_design_fill_kind', 'radial')
check('a box', theme_drawing.gradient(editor.design(), card, 'box').kind, 'radial')
pick(editor, 'title_design_fill_kind', '')
check('and its colour again', theme_drawing.gradient(editor.design(), card, 'box'), None)

print('Effects')
editor.panel.add_effect(card, 'blur')
settle(editor)
control(editor, title_design._('title_effects.blur')).setValue(12)
settle(editor)
check('a blur', editor.design().declared(card, 'filter'), 'blur(12px)')
editor.panel.add_effect(card, 'drop-shadow')
settle(editor)
check('and a glow after it', [one for one, _amount in theme_effects.filters(editor.design().declared(card, 'filter'))], ['blur', 'drop-shadow'])
editor.done(0)
DOT = '''<style>#dot { position: absolute; left: 860px; top: 500px; width: 100px; height: 100px; background: #ffffff; filter: drop-shadow(0 0 60px #ff0000); }</style>'''
glow = WHOLE.text.replace('</head>', DOT + '</head>').replace('</body>', '<div id="dot" data-name="Dot"></div></body>')
editor = opened(glow)
red, green, _blue = colors(editor, 2.0, [(860 - 48, 550)])[0]
check('a glow is not cut 32 px from it', red - green > 25, True)

print('Masks')
dot = named(editor, 'Dot')
editor.change(lambda design: design.set(dot, 'filter', 'none'))
settle(editor)
editor.choose([dot])
settle(editor)
ground = colors(editor, 2.0, [(868, 508)])
pick(editor, 'title_design_mask', 'ellipse')
settle(editor)
got = colors(editor, 2.0, [(868, 508), (910, 550)])
check('its corner is not seen, its middle is', (max(got[0]) < 150, min(got[1]) > 240), (True, True))
box = next(w for w in editor.panel.findChildren(QCheckBox) if w.text() == title_design._('title_effects.mask_out'))
box.click()
settle(editor)
got = colors(editor, 2.0, [(868, 508), (910, 550)])
check('and the other way round', (min(got[0]) > 240, max(got[1]) < 150), (True, True))
editor.edit_points('mask', dot)
check('its points can be held', len(editor.preview.pen.path.nodes), 4)
top = editor.preview.pen.path.nodes[0].at
pull(editor, top, (top[0], top[1] + 30))
settle(editor)
mask = theme_effects.mask(editor.design().declared(dot, 'mask-image'))
check('then it is one that was drawn', (mask.kind, mask.out), ('drawn', True))
near('with the point where it was put', mask.path.nodes[0].at, (50, 30))
editor.preview.pen.leave()
pick(editor, 'title_design_mask', 'right')
got = colors(editor, 2.0, [(865, 550), (957, 550)])
check('fading out to a side', (min(got[0]) > 230, max(got[1]) < 150), (True, True))
pick(editor, 'title_design_mask', '')
check('none', 'mask' in editor.design().text, False)

print('Motion paths')
button(editor, 'title_design_way_add').click()
settle(editor)
check('a path, its points to hold', (editor.preview.pen is not None, editor.pen_of), (True, ('way', dot)))
near('from where the layer is', editor.preview.pen.path.nodes[0].at, (860, 500))
end = editor.preview.pen.path.nodes[-1].at
check('to somewhere on the picture', 0 < end[0] < 1920 and 0 < end[1] < 1080, True)
pull(editor, end, (200, 200))
settle(editor)
editor.preview.pen.leave()
editor.timeline.apply_preset('in', 'along')
settle(editor)
editor.play_button.setChecked(False)
like('it starts at the end of it', colors(editor, 0.0, [(250, 250)]), [(255, 255, 255)], 20)
like('and ends where it is', colors(editor, 2.0, [(910, 550)]), [(255, 255, 255)], 20)
check('the picture shows the path', editor.preview.way is not None, True)
turn = next(w for w in editor.panel.findChildren(QCheckBox) if w.text() == title_design._('title_effects.way_turns'))
turn.click()
settle(editor)
check('turning with it', theme_drawing.turns(editor.design(), dot), True)
near('from its middle', editor.preview.way.nodes[0].at, (910, 550))
like('where it was all the same', colors(editor, 2.0, [(865, 505), (955, 595)]), [(255, 255, 255)] * 2, 20)
drag(editor, spot(editor, dot), (30, 0))
moved = editor.preview.boxes[dot]['home']['c']
near('moved, the path goes with it', editor.preview.way.nodes[0].at, moved)
button(editor, 'title_design_way_drop').click()
settle(editor)
check('dropped, and what moved along it', ('offset' in editor.design().text, editor.motion().of(dot)), (False, []))
themes.parse(editor.text())
editor.done(0)
print()
print('ALL PASS' if not fails else f'{len(fails)} FAILED: {fails}')
sys.stdout.flush()
os._exit(1 if fails else 0)
