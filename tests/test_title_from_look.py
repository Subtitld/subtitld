"""Titles of a video made again as designs (modules/title_from_look.py): a
small film with titles of a known look, copied by the helper processes, and
the designs written of them.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, sys, tempfile, time
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['QTWEBENGINE_CHROMIUM_FLAGS'] = os.environ.get('QTWEBENGINE_CHROMIUM_FLAGS', '') + ' --disable-gpu'
_work = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_work.name, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
os.environ['PYTHONPATH'] = str(Path(__file__).resolve().parents[1] / 'src')      # the helpers' too
import cv2
import numpy as np
from PySide6.QtCore import QEventLoop, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import config, session, theme_design, themes, title_from_look
from subtitld.modules.screen_titles import Found, Line, TITLE
from subtitld.modules.segment import Subtitle

fails = []


def check(name, got, want=True):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}'[:200] + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def until(condition, seconds):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        loop = QEventLoop()
        QTimer.singleShot(20, loop.quit)
        loop.exec()
    return bool(condition())


session.CONFIG = config.Config(Path(_work.name) / 'c.config')
session.SUBTITLE = Subtitle(segments=[])
session.VIDEO = {'framerate': 25}
session.PATH_TEMP = os.path.join(_work.name, 'temp')

LOOK = {'lines': [{'text': 'A </script> & "b"', 'family': 'Arial', 'weight': 700, 'italic': False, 'size': 80.0, 'spacing': 1.0, 'x': 200.0,
                   'y': 300.0, 'color': '#ff2010', 'color2': None, 'ink': [200, 310, 700, 370]},
                  {'text': 'Second', 'family': 'Arial', 'weight': 400, 'italic': True, 'size': 40.0, 'spacing': 0.0, 'x': 200.0,
                   'y': 400.0, 'color': '#ffffff', 'color2': '#808080', 'ink': [200, 410, 400, 440]}],
        'align': 'left', 'anchor': 200.0, 'outline': [3.0, '#000000'], 'shadow': [2, 2, 4, '#000000', 0.6],
        'box': None, 'bar': None, 'width': 1920, 'place': 'upper_third', 'match': 0.9}

print('a look as a design')
text = title_from_look.design(LOOK)
carried = themes.add_local(text)
check('a theme Subtitld takes', (carried.kind, carried.id.startswith('local.')), ('title', True))
drawing = theme_design.Design(text)
check('its texts', [slot['key'] for slot in drawing.manifest()['slots']], ['main', 'text2'])
check('words that would end the script stay words', drawing.manifest()['name'], 'A </script> & "b"')
check('its colors are settings', [field['key'] for field in drawing.fields()], ['outline_color', 'color_1', 'color_2', 'color_2_end'])
first = next(layer.n for layer in drawing.layers() if layer.slot == 'main')
check('and the editor sees them as such', (drawing.setting(first, 'color'), drawing.setting(first, '-webkit-text-stroke-color')),
      ('color_1', 'outline_color'))

print('one design for titles that look the same')
designs = {}
one, words = title_from_look.shared(LOOK, designs)
other = {**LOOK, 'lines': [{**LOOK['lines'][0], 'text': 'Other', 'color': '#fe2212'}, {**LOOK['lines'][1], 'text': 'Words'}]}
check('the same look, other words', title_from_look.shared(other, designs), (one, {'text2': 'Words'}))
check('another color, another design', title_from_look.shared(
    {**LOOK, 'lines': [{**LOOK['lines'][0], 'color': '#10ff20'}, LOOK['lines'][1]]}, designs)[0] != one)
check('two designs', len(designs), 2)

from subtitld.interface import subtitle_renderer
FAMILY = next((name for name in ('Liberation Sans', 'Arial', 'DejaVu Sans') if name in QFontDatabase.families()), None)
if not subtitle_renderer.available() or FAMILY is None:
    print('  [SKIP] nothing to draw, or no font to write, a film with')
    print('ALL PASS' if not fails else f'FAILED: {fails}')
    os._exit(1 if fails else 0)

# --- a film -----------------------------------------------------------------
W, H, RATE = 1280, 720, 25
rng = np.random.default_rng(3)
WALL = cv2.GaussianBlur(rng.integers(0, 255, (H, W + 200, 3), np.uint8), (0, 0), 22).astype(np.float32)
WALL = ((WALL - WALL.mean()) * 5 + (96, 104, 88)).clip(20, 190).astype(np.uint8)


def title(rows, box=None, outline=0):
    """The title drawn: its picture, and where each of its lines is. `rows`: (text, size, bold, color, x, base line)."""
    image = QImage(W, H, QImage.Format_RGBA8888)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    if box:
        painter.fillRect(QRectF(*box[0]), QColor(box[1]))
    places = []
    for words_, size, bold, color, x, base in rows:
        font = QFont(FAMILY)
        font.setPixelSize(size)
        font.setBold(bold)
        path = QPainterPath()
        path.addText(x, base, font, words_)
        if outline:
            painter.strokePath(path, QPen(QColor('#000000'), outline * 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.fillPath(path, QColor(color))
        rect = path.boundingRect()
        places.append([rect.left(), rect.top(), rect.right(), rect.bottom()])
    painter.end()
    return np.frombuffer(image.constBits(), np.uint8).reshape(H, W, 4).copy(), places


TITLES = [(10, 60, *title([('RIVER BANK', 84, True, '#ff3020', 330, 330)])),
          (70, 120, *title([('Maria Souza', 52, True, '#ffffff', 130, 560), ('Biologist', 30, False, '#ffffff', 130, 604)],
                           box=((96, 500, 420, 128), '#0b3d91'))),
          (130, 180, *title([('Next morning', 90, True, '#ffe14d', 300, 330)], outline=4))]
path = os.path.join(_work.name, 'film.avi')
film = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*'MJPG'), RATE, (W, H))
film.set(cv2.VIDEOWRITER_PROP_QUALITY, 96)
for number in range(190):
    frame = WALL[:, number // 3:number // 3 + W].astype(np.float32)
    for start, end, picture, _places in TITLES:
        if start <= number < end:
            alpha = picture[..., 3:4] / 255.0
            frame = frame * (1 - alpha) + picture[..., :3] * alpha
    film.write(frame.clip(0, 255).astype(np.uint8)[..., ::-1])
film.release()


def found(number, words_):
    start, end, _picture, places = TITLES[number]
    lines = [Line(one, 0.99, box, start, end, []) for one, box in zip(words_, places)]
    return Found(TITLE, True, {}, lines, start=start, end=end)


print('titles copied by the helpers')
copier = title_from_look.Copier(path, (W, H), RATE)
answers = {}
copier.made.connect(answers.__setitem__)
copier.ask(0, found(0, ['RIVER BANK']))
copier.ask(1, found(1, ['Maria Souza', 'Biologist']))
copier.ask(2, found(2, ['Next morning']))
copier.ask(3, found(0, ['RIVER BANK']))
copier.forget(3)
check('all answered', until(lambda: {0, 1, 2} <= set(answers), 90))
check('nothing told of the one no longer wanted', sorted(answers), [0, 1, 2])
for number, look in sorted(answers.items()):
    check(f'title {number + 1} was copied', look is not None)
    if look is None:
        continue
    start, end, picture, places = TITLES[number]
    line = look['lines'][0]
    print('     ', line['family'], line['weight'], round(line['size'], 1), look['match'], look['box'], look['outline'])
    check('   close to the original', look['match'] > 0.85)
    check('   as big and where it was', all(abs(a - b * 1.5) <= 4 for a, b in zip(line['ink'], places[0])))
    check('   a picture of it, the size of the film', (look['picture'].width(), look['picture'].height()), (1920, 1080))
    check('   its words', [one['text'] for one in look['lines']], [['RIVER BANK'], ['Maria Souza', 'Biologist'], ['Next morning']][number])
if all(answers.get(n) for n in (0, 1, 2)):
    far = lambda a, b: title_from_look.apart(title_from_look.rgb(a), title_from_look.rgb(b))
    check('their colors', [far(answers[n]['lines'][0]['color'], color) < 14 for n, color in enumerate(('#ff3020', '#ffffff', '#ffe14d'))], [True] * 3)
    check('a box only where there is one', [bool(answers[n]['box']) for n in range(3)], [False, True, False])
    box = answers[1]['box'] or dict.fromkeys('xywh', 0)
    check('the box where it was', all(abs(box[key] - want) <= 5 for key, want in zip('xywh', (144, 750, 630, 192))))
    check('an outline only where there is one', [bool(answers[n]['outline']) for n in range(3)], [False, False, True])
    check('as wide as it was', 4 <= (answers[2]['outline'] or [0])[0] <= 8)

print('a helper that dies')
gone = {}
copier.made.connect(gone.__setitem__)
copier.ask(7, found(0, ['RIVER BANK']))
busy = next(helper for helper in copier.helpers if helper.job and helper.job['id'] == 7)
busy.process.kill()
check('its title is told as not copied', until(lambda: 7 in gone, 20) and gone[7], None)
copier.ask(8, found(0, ['RIVER BANK']))
check('and the next is made', until(lambda: 8 in gone, 80) and gone[8] is not None)
folder = copier.folder.name
copier.stop()
check('nothing left behind', os.path.exists(folder), False)

print('ALL PASS' if not fails else f'FAILED: {fails}')
sys.stdout.flush()
os._exit(1 if fails else 0)
