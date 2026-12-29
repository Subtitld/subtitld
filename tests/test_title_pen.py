"""The title editor's pen, with its window and its page (interface/title_pen.py):
shapes drawn with the mouse, their points held and moved, and lines drawn on.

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


print('The pen')
WHOLE = theme_design.Design(START)
WHOLE.cover_picture(True, {}, (1920, 1080))
editor = opened(WHOLE.text)
count = len(editor.design().layers())
editor.draw('shape')
check('the pen has the mouse', editor.preview.pen is not None, True)
click(editor, 300, 300)
click(editor, 600, 300)
pull(editor, (600, 500), (500, 560))
click(editor, 300, 300)                     # the first again: closed
settle(editor)
check('a layer more', len(editor.design().layers()), count + 1)
n = editor.chosen[0]
drawn = theme_drawing.path(editor.design(), n)
check('of three points, closed', (len(drawn.nodes), drawn.closed), (3, True))
check('the pen is put down', editor.preview.pen, None)
box = editor.preview.boxes[n]['home']
near('it is where it was drawn', theme_design.bounds(box)[:2], (300, 300))
like('and is seen there', colors(editor, 2.0, [(480, 330)]), [(229, 168, 35)])
check('one step of undo', (editor.undo(), len(editor.design().layers()))[1], count)
editor.redo()
settle(editor)
n = next(layer.n for layer in editor.design().layers() if layer.kind == 'drawing')
editor.edit_points('shape', n)
pull(editor, (600, 300), (700, 250))
settle(editor)
box = editor.preview.boxes[n]['home']
near('a point dragged: the box goes with it', theme_design.bounds(box)[:3], (300, 250, 700))
near('and what is held is where it is drawn', editor.preview.pen.path.nodes[1].at, (700, 250))
before = theme_drawing.path(editor.design(), n)
QTest.mouseDClick(editor.preview, Qt.LeftButton, Qt.NoModifier, place(editor, 500, 275))
settle(editor)
check('a point more on the line', len(theme_drawing.path(editor.design(), n).nodes), 4)
QTest.keyClick(editor.preview, Qt.Key_Delete)
settle(editor)
check('and gone', len(theme_drawing.path(editor.design(), n).nodes), 3)
editor.undo()
settle(editor)
check('undone: the pen follows', len(editor.preview.pen.path.nodes), 4)
editor.undo()
settle(editor)
QTest.keyClick(editor.preview, Qt.Key_Escape)
check('Esc leaves it', (editor.preview.pen, editor.chosen), (None, [n]))
control(editor, title_design._('video_layer.place_w')).setValue(800)
settle(editor)
near('sized: its points with it', theme_path.bounds(theme_drawing.path(editor.design(), n))[2:3], (800,))
drag(editor, spot(editor, n, (0, -1)), (0, 20))
near('and by its handle', theme_path.bounds(theme_drawing.path(editor.design(), n))[3:], (editor.preview.boxes[n]['home']['h'],))
editor.draw('shape')
click(editor, 100, 900)
QTest.keyClick(editor.preview, Qt.Key_Escape)
settle(editor)
check('given up: nothing drawn', len(editor.design().layers()), count + 1)

print('Turned')
editor.choose([n])
control(editor, title_design._('video_layer.place_rotation')).setValue(30)
settle(editor)
editor.edit_points('shape', n)
held = editor.preview.pen.path.nodes[2].at
pull(editor, editor.preview.pen.path.nodes[1].at, (900, 420))
settle(editor)
near('the others stay where they were', editor.preview.pen.path.nodes[2].at, held)
near('and it is where it was put', editor.preview.pen.path.nodes[1].at, (900, 420))
QTest.keyClick(editor.preview, Qt.Key_Return)

print('A line drawn on')
editor.timeline.apply_preset('in', 'draw')
settle(editor)
editor.play_button.setChecked(False)
check('two things move', [t.names[0] for t in editor.motion().of(n)], ['stroke-dashoffset', 'fill-opacity'])
editor.done(0)

print()
print('ALL PASS' if not fails else f'{len(fails)} FAILED: {fails}')
sys.stdout.flush()
os._exit(1 if fails else 0)
