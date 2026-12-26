"""Python's garbage collection stays on the GUI thread (modules.gui_gc): a
timer or a widget deleted on another thread crashes Qt, and the spell
checker's thread, reading a dictionary, did that to Subtitld.

Standalone script, like the other suites here; puts this checkout's src/ on the path itself.
"""
import gc, os, sys, tempfile, threading, time, types, weakref
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from subtitld.modules import gui_gc, spelling

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


print('no Qt application: collection stays as Python has it')
check('installed', gui_gc.install(), False)
gui_gc.look()
check('automatic collection', gc.isenabled(), True)

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
app = QApplication([])
collected_on = []
gc.callbacks.append(lambda phase, info: collected_on.append(threading.current_thread().name) if phase == 'start' else None)

print('another thread cannot take it over')
answers = []
other = threading.Thread(target=lambda: answers.append(gui_gc.install()))
other.start()
other.join()
check('installed', (answers, gc.isenabled()), ([False], True))

print('a big dictionary read while the interface makes timers held by cycles')
root = Path(tempfile.mkdtemp())
(root / 'xx_YY.aff').write_text('SET UTF-8\nSFX S Y 1\nSFX S 0 s .\n', encoding='utf-8')
letters = 'abcdefghij'
words = [''.join(letters[int(digit)] for digit in f'{n:06d}') for n in range(60000)]
(root / 'xx_YY.dic').write_text(f'{len(words)}\n' + ''.join(f'{word}/S\n' for word in words), encoding='utf-8')
spelling.SYSTEM_FOLDERS = [root]
collected_on.clear()
timers = []
answer, end = None, time.monotonic() + 60
while answer is None and time.monotonic() < end:
    answer = spelling.known('xx-YY', words[-1])
    for _n in range(20):
        timer = QTimer()
        timer.start(1000)
        timer.myself = timer
        timers.append(weakref.ref(timer))
        del timer
    app.processEvents()
    time.sleep(.005)
check('read, and still here', answer, True)
check('collected on', sorted(set(collected_on)), ['MainThread'])
check('automatic collection, which would be on any thread', gc.isenabled(), False)

print('nothing is left lying about')
gc.collect()
check('timers left', sum(timer() is not None for timer in timers), 0)


class Loop:
    def __init__(self):
        self.me = self


def make(count=5000):
    loops = [Loop() for _n in range(count)]
    return weakref.ref(loops[0])


def wait(until, seconds=5):
    end = time.monotonic() + seconds
    while not until() and time.monotonic() < end:
        app.processEvents()
        time.sleep(.01)
    return bool(until())


first = make()
check('collected by the timer', wait(lambda: first() is None), True)

print('all of it, seldom')
generations = []
gc.callbacks.append(lambda phase, info: generations.append(info['generation']) if phase == 'start' else None)
for _n in range(30):
    make()
    gui_gc.look()
check('the young, and now and then the middle ones', sorted(set(generations)), [0, 1])
gui_gc._full_at -= gui_gc.FULL_EVERY + 1
gui_gc._full_took = 0.0
generations.clear()
make()
gui_gc.look()
check('everything, a minute on', generations, [2])

print('not while the sound plays')
from subtitld.modules import audioengine
engine = audioengine.SoundDeviceAudioEngine.__new__(audioengine.SoundDeviceAudioEngine)
engine.stream = types.SimpleNamespace(start=lambda: None, stop=lambda: None)
engine.playing, engine.tracks, engine.blocksize = False, [], 0
engine._mixer = types.SimpleNamespace(resume=lambda position: None, pause=lambda: None)
engine._ring = types.SimpleNamespace(fill_level=lambda: 0)
engine._playhead_lock = threading.Lock()
engine._playhead, engine._anchor = 0.0, 0.0
engine.play(0.0)
collected_on.clear()
first = make()
check('collected', (wait(lambda: first() is None, .5), collected_on), (False, []))
engine.pause()
check('once it stops', first() is None, True)
first = make()
check('and from then on again', wait(lambda: first() is None), True)
gc.enable()     # as the engine leaves it, had it started playing before install()
wait(lambda: not gc.isenabled())
check('still never on any thread', gc.isenabled(), False)

print()
print('FAILED:' if fails else 'ALL PASS', fails if fails else '')
sys.stdout.flush()
sys.exit(1 if fails else 0)
