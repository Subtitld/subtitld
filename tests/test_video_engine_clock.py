"""The engine's player keeps the picture's time: steady under a sound clock
that is not, and the frame put out before the rest of the window is told
where playback is.

A sound device says when a block is heard to within 8 ms or so; and those
told of the position took up to 24 ms, with the frame shown after them for
the time before them. Frames were out for half their time (2026-12-30).

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, sys, tempfile, time
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules.video_engine import player as engine

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


now = [100.0]


class Time:
    perf_counter = staticmethod(lambda: now[0])


engine.time = Time
player = engine.Player()
player._state = QMediaPlayer.PlayingState


def run(clock, seconds, start=0.0):
    """[(the time gone, where the player says playback is)], asked every 4 ms."""
    player._position = start
    player._anchor, player._following = (start, now[0]), False
    player.clock = clock
    began, out = now[0], []
    while now[0] - began < seconds:
        now[0] += 0.004
        out.append((now[0] - began, player._now()))
    return out


print('a clock 8 ms off this way and that, a block of 85 ms at a time')
began = now[0]
found = run(lambda: 10.0 + now[0] - began + (0.008 if int((now[0] - began) / 0.085) % 2 else -0.008), 4.0, start=10.0)
steps = [b[1] - a[1] for a, b in zip(found, found[1:])]
check('time goes on evenly (4 ms at a time, to within a quarter)', (min(steps) > 0.003, max(steps) < 0.005), (True, True))
check('and keeps to the clock', max(abs(at - 10.0 - gone) for gone, at in found[250:]) < 0.006, True)

print('a clock that runs a little fast: followed')
began = now[0]
found = run(lambda: (now[0] - began) * 1.002, 20.0)
check('within 3 ms after 20 s', abs(found[-1][1] - 20.0 * 1.002) < 0.003, True)

print('one that says another place: there at once')
began = now[0]
found = run(lambda: now[0] - began + (5.0 if now[0] - began > 1.0 else 0.0), 1.1)
check('there', abs(found[-1][1] - 6.1) < 0.01, True)

print('the clock gone, time goes on from there')
player.clock = None
at = player._now()
now[0] += 0.5
check('on', round(player._now() - at, 3), 0.5)

print('the frame first, then the position')
order = []
player._show = lambda at, playing: order.append('frame')
player.positionChanged.connect(lambda _ms: order.append('position'))
player._said = None
player._tick()
check('order', order, ['frame', 'position'])

print()
print('ALL PASS' if not fails else f'{len(fails)} FAILED: {fails}')
sys.stdout.flush()
os._exit(1 if fails else 0)
