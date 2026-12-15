"""Keyframes drawn (modules.keyframes, milestone 3): the preview draws a cue
as it stands at the frame, on the cue's own grid of frames, a layer for
each look it has and one for a value held; an export of a video is a
picture a frame while something moves and one held between, drawn at the
moment itself; pictures for a file, which cannot move, show the cue's base
values.

No property is animatable in Subtitld yet: this suite registers a
subtitle's vertical margin (position.v) itself, to see a keyed value reach
the picture.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, sys, tempfile, time
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['QT_QUICK_BACKEND'] = 'software'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import config, keyframes as kf, session
from subtitld.interface import subtitle_pictures, subtitle_renderer

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def wait_for(condition, seconds=60):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        loop = QEventLoop()
        QTimer.singleShot(20, loop.quit)
        loop.exec()
    return condition()


session.CONFIG = config.Config(Path(tempfile.mkdtemp()) / 'subtitld.config')
session.VIDEO = {'framerate': 10}
kf.register('position.v', kf.LENGTH, cues=('subtitle', 'title'))

# Rises from the bottom edge to 30% in its first second, holds, then drops
# at once to 10% at 2.5 s (a hold reaching its next key).
rising = {'start': 5.0, 'end': 9.0, 'text': 'Rising', 'position': {'v': '10%'},
          'animation': {'position.v': [{'t': 0, 'value': '0%', 'ease': 'ease-out'}, {'t': 1, 'value': '30%', 'ease': 'hold'},
                                       {'t': 2.5, 'value': '10%'}]}}
plain = {'start': 5.0, 'end': 9.0, 'text': 'Rising', 'position': {'v': '10%'}}

print('Jobs: what each moment is drawn as')
renderer = subtitle_renderer.SubtitleRenderer(disk_cache=None)
renderer.size = (480, 270)
style = renderer._style()


def key(segment, at, mode=subtitle_renderer.KEYFRAMES_FRAMES):
    renderer.keyframes = mode
    return renderer._job(segment, at, *style)[0]


def as_at(segment, into):
    return kf.resolved(segment, into)


check('the preview draws the cue as it stands at the frame', key(rising, 5.5), key(as_at(rising, 0.5), 5.5))
check('a moment inside a frame is that frame (the cue\'s own grid)', key(rising, 5.53), key(rising, 5.5))
check('moving: each frame its own layer', len({key(rising, 5.0 + n / 10) for n in range(10)}), 10)
check('held: one layer for every frame of it', len({key(rising, 6.0 + n / 10) for n in range(15)}), 1)
check('after the jump, another', key(rising, 7.6) != key(rising, 7.4), True)
check('an export of a video takes the moment itself', key(rising, 5.53, subtitle_renderer.KEYFRAMES_EXACT),
      key(as_at(rising, 0.53), 5.53))
check('an export of pictures, the base values', key(rising, 5.5, subtitle_renderer.KEYFRAMES_BASE), key(plain, 5.5))
check('a cue with no keyframes is as it was', key(plain, 5.5), key(dict(plain), 7.0))
renderer.keyframes = subtitle_renderer.KEYFRAMES_FRAMES
check('a cue whose keys move is drawn a frame at a time', (renderer._animated(rising, style[0]),
                                                          renderer._animated(plain, style[0])), (True, False))
held = dict(plain, animation={'position.v': [{'t': 0, 'value': '20%'}, {'t': 2, 'value': '20%'}]})
check('one that never moves is not', renderer._animated(held, style[0]), False)
check('but is drawn with its keyed value', key(held, 6.0), key(dict(plain, position={'v': '20%'}), 6.0))
renderer.close()

print('Pictures for a video: frames while it moves, held between')
moments = subtitle_pictures.moments(rising, fps=10)
moving = [m for m in moments if round(m[2] - m[1], 6) == 0.1]
check('a frame each through the rise', [round(m[0], 3) for m in moving], [round(5.0 + n / 10, 3) for n in range(10)])
check('then held to the jump, and from it to the end', [(round(a, 3), round(b, 3)) for _at, a, b in moments[10:]],
      [(6.0, 7.5), (7.5, 9.0)])
check('every moment of the cue covered, once', (round(moments[0][1], 3), round(moments[-1][2], 3),
                                                all(abs(a[2] - b[1]) < 1e-6 for a, b in zip(moments, moments[1:]))),
      (5.0, 9.0, True))
check('a picture for a file: one', subtitle_pictures.moments(rising), [(5.0, 5.0, 9.0)])
check('no keyframes: one, as before', subtitle_pictures.moments(plain, fps=10), [(5.0, 5.0, 9.0)])
timed = dict(rising, text=[{'text': 'Ri', 'start': 0.0, 'end': 0.3}, {'text': 'sing', 'start': 2.0, 'end': 2.6}])
timed_moments = subtitle_pictures.moments(timed, fps=10)
check('timed word by word too: a picture from a word\'s start in the hold',
      any(abs(m[1] - 7.0) < 1e-6 for m in timed_moments), True)

print('Drawn')
if not subtitle_renderer.available():
    print('  [SKIP] no QtWebEngine to draw with')
else:
    folder = Path(tempfile.mkdtemp())
    pictures = subtitle_pictures.draw([rising], (480, 270), str(folder / 'video'), fps=10)
    bottoms = [p['y'] + p['height'] for p in pictures]
    check('a picture for each moment', len(pictures), len(moments))
    check('it rises', all(a >= b for a, b in zip(bottoms[:10], bottoms[1:10])) and bottoms[0] - bottoms[9] > 50, True)
    check('held still while it holds', bottoms[10] == bottoms[9] or abs(bottoms[10] - bottoms[9]) <= 2, True)
    check('and drops at the jump', bottoms[11] > bottoms[10] + 30, True)
    still = subtitle_pictures.draw([rising], (480, 270), str(folder / 'file'))
    base = subtitle_pictures.draw([plain], (480, 270), str(folder / 'plain'))
    check('a picture for a file is drawn at the base values', (len(still), still[0]['y']), (1, base[0]['y']))

    preview = subtitle_renderer.SubtitleRenderer(disk_cache=None)
    preview.size = (480, 270)

    def area(at):
        def ready():
            preview.layers([rising], at)
            return preview._job(rising, at, *preview._style())[0] in preview.cache
        wait_for(ready)
        return preview.layers([rising], at)[0][0]
    low, high = area(5.0), area(6.5)
    check('the preview draws it rising', low.bottom() - high.bottom() > 0.2, True)
    check('at 30% up, padded', abs((1 - high.bottom()) - 0.3) < 0.05, True)
    preview.close()

print()
print('FAILED: ' + ', '.join(fails) if fails else 'all passed')
sys.exit(1 if fails else 0)
