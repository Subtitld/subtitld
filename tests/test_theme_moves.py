"""What moves between a title's intro and its outro (modules/theme_moves.py):
told by the page, drawn in an exported video as the preview has it, and what
repeats drawn once.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, sys, tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from subtitld.modules import config, session, theme_moves, themes
from subtitld.modules.segment import Segment, Subtitle

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}'[:220] + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


print('which frames are the same')
STILL = {'until': 700, 'from': 0, 'loops': [], 'always': False}
LOOP = {'until': 700, 'from': 700, 'loops': [1000], 'always': False}
at = lambda n, fps=25: theme_moves.moment(n, fps)
fold = lambda n, moves, fps=25: theme_moves.fold(at(n, fps), moves, 700, 5600, fps)
check('the intro: each its own', [fold(n, STILL) for n in (0, 9, 17)], [at(0), at(9), at(17)])
check('a still middle: one', {fold(n, STILL) for n in range(18, 140)}, {at(18)})
check('the outro: each its own', fold(141, STILL), at(141))
check('a loop: one round', {fold(n, LOOP) for n in range(18, 140)}, {at(n) for n in range(18, 43)})
check('whichever the round', [fold(n, LOOP) for n in (30, 55, 130)], [at(30)] * 3)
ntsc = 30000 / 1001
found = {fold(n, LOOP, ntsc) for n in range(22, 160)}
check('at 29.97, a round and a little', 30 <= len(found) <= 40, True)
check('never further than a quarter of a frame', all(
    abs((at(n, ntsc) - fold(n, LOOP, ntsc) + 500) % 1000 - 500) <= 1000 / ntsc / 4 + 1.01 for n in range(22, 160)), True)
two = {**LOOP, 'loops': [1000, 600]}
check('two loops: when both are back', len({fold(n, two) for n in range(18, 140)}), 75)
check('one that goes by the time: each', fold(100, {**LOOP, 'always': True}), at(100))
check('a late entrance: still from its end', theme_moves.settled({**STILL, 'until': 950}, 700, 25), 0.96)
check('pictures of a still one, 6 s', theme_moves.pictures(STILL, 700, 400, 6000, 25), 18 + 1 + 10)
check('and of a loop', theme_moves.pictures(LOOP, 700, 400, 6000, 25), 18 + 25 + 10)
if fails:
    print('FAILED:', fails)
    sys.exit(1)

try:
    from PySide6 import QtWebEngineWidgets  # noqa: F401  (before the application)
except ImportError:
    print('ALL PASS (no QtWebEngine: nothing drawn)')
    sys.exit(0)
import numpy as np
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.interface import subtitle_pictures, subtitle_renderer
session.CONFIG = config.Config(Path(tempfile.mkdtemp()) / 'c.config')
session.SUBTITLE = Subtitle(segments=[])
session.VIDEO = {'framerate': 10}
SIZE, FPS = (640, 360), 10
MOVING = (ROOT / 'spikes' / 'title-editor' / 'titles' / 'moving_middle.html').read_text(encoding='utf-8')
start = MOVING.index('animation: bar-scale-drift')
LOOPING = (MOVING[:start] + MOVING[MOVING.index(';', start) + 1:]).replace('spike.middle', 'spike.loop')
LATE = LOOPING.replace('spike.loop', 'spike.late').replace('dot-scale-loop 1000ms 900ms infinite', 'dot-scale-loop 1000ms 900ms')


def title(text, length=4.0):
    theme = themes.parse(text)
    themes.carry({f'{theme.id}.html': text.encode()})
    return Segment({'kind': 'title', 'start': 1, 'end': 1 + length, 'text': 'Maria Souza', 'title_theme': theme.id,
                    'title_slots': {'role': 'Reporter'}, 'title_settings': {}})


def draw(segment, **more):
    folder = tempfile.mkdtemp()
    return subtitle_pictures.draw([segment], SIZE, folder, fps=FPS, **more), len(os.listdir(folder))


def pixels(picture):
    whole = np.zeros((SIZE[1], SIZE[0], 4), int)
    image = QImage(picture['path']).convertToFormat(QImage.Format_RGBA8888)
    data = np.frombuffer(bytes(image.constBits()), np.uint8).reshape(image.height(), -1, 4)
    x, y = max(0, picture['x']), max(0, picture['y'])
    whole[y:y + image.height(), x:x + image.width()] = data
    return whole


def shown(pictures, moment):
    return next(p for p in pictures if p['start'] - 1e-6 <= moment < p['end'] - 1e-6)


def frame_by_frame(segment):
    """Every frame drawn for itself, as the preview asks for them."""
    was = theme_moves.fold
    theme_moves.fold = lambda offset, *_rest: offset
    moments, subtitle_pictures.moments = subtitle_pictures.moments, lambda one, *_rest: [
        (1 + n / FPS, 1 + n / FPS, 1 + (n + 1) / FPS) for n in range(round((one['end'] - one['start']) * FPS))]
    try:
        return draw(segment)[0]
    finally:
        theme_moves.fold, subtitle_pictures.moments = was, moments


for name, text, files in (('a loop', LOOPING, 9 + 10 + 5), ('a loop and a drift', MOVING, 40), ('a late entrance', LATE, 19 + 1 + 5)):
    print(name)
    segment = title(text)
    pictures, written = draw(segment)
    check('drawn', written, files)
    check('no gaps', all(abs(a['end'] - b['start']) < 1e-6 for a, b in zip(pictures, pictures[1:])), True)
    every = frame_by_frame(segment)
    far = [n for n in range(40) if np.abs(pixels(shown(pictures, 1.05 + n / FPS)) - pixels(shown(every, 1.05 + n / FPS))).max() > 3]
    check('the video has at every frame what the preview has', far, [])
    if text is LOOPING:
        # The round's end, the outro's start: no further apart than two frames of the middle.
        apart = [int((np.abs(pixels(shown(every, 1.05 + n / FPS)) - pixels(shown(every, 0.95 + n / FPS))).max(2) > 40).sum()) for n in range(1, 40)]
        check('nothing jumps in the middle', max(apart[10:34]) < 200, True)
print('a part of it')
some, _written = draw(title(LOOPING, 20.0), span=(10.0, 12.0))
check('only what shows then, a round once', (some[0]['start'] <= 10.0 <= some[0]['end'], len(some), len({p['path'] for p in some})), (True, 20, 10))
print('a file that cannot move')
still = subtitle_pictures.draw([title(LOOPING)], SIZE, tempfile.mkdtemp())
check('one picture', [(p['start'], p['end']) for p in still], [(1.0, 5.0)])
print('the same in a preview')
renderer = subtitle_renderer.SubtitleRenderer(disk_cache=None)
renderer.size, renderer.fps = SIZE, FPS
segment = title(LOOPING, 30.0)
deadline = 200
while renderer.moves_of(segment, 3.0) is None and deadline:
    renderer.layers([segment], 3.0)
    subtitle_pictures._wait_a_little()
    deadline -= 1
check('told what moves', renderer.moves_of(segment, 3.0)['loops'], [1000])
style = renderer._style()
check('a frame a round later is the same picture', renderer._job(segment, 3.0, *style)[0] == renderer._job(segment, 14.0, *style)[0], True)
check('and there already', len(renderer.layers([segment], 14.0)), 1)
renderer.close()
print('FAILED: %s' % fails if fails else 'ALL PASS')
sys.stdout.flush()
os._exit(1 if fails else 0)
