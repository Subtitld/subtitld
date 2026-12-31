"""The timeline's waveforms after the sound is separated again: the new stems
take the old ones' files, so the timelines draw them anew rather than keeping
the old ones', and a waveform is cached under the name of the sound it is of,
however late it is saved.

Standalone script, like the other suites here; puts this checkout's src/
on the path itself.
"""
import os, sys, tempfile, time, types
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, os.environ.get('SUBTITLD_SRC') or str(Path(__file__).resolve().parents[1] / 'src'))
import numpy as np
import soundfile as sf
from PySide6.QtWidgets import QApplication, QScrollArea, QWidget
app = QApplication([])
from subtitld.modules import config, session, waveform_cache
from subtitld.modules.segment import Subtitle
from subtitld.interface import timeline, timeline_shapes

fails = []


def check(name, got, want=True):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


class Host(QWidget):
    def __init__(self):
        super().__init__()
        self.resize(1000, 220)
        self.preview_panel_player = types.SimpleNamespace(is_paused=lambda: True, set_position=lambda _at: None)
        canvas = types.SimpleNamespace(update=lambda: None, _waveform_tiles=timeline_shapes.TileCache(10 ** 7))
        self.vtimeline_panel = types.SimpleNamespace(canvas=canvas)
        self.timeline_scroll = QScrollArea(self)
        self.timeline_scroll.setGeometry(0, 0, 1000, 220)
        self.timeline_widget = timeline.Timeline(self)
        self.timeline_scroll.setWidget(self.timeline_widget)
        self.timeline_widget.resize(1000, 200)


work = Path(tempfile.mkdtemp())
RATE, SECONDS = 48000, 10
stems = {kind: str(work / f'film_{kind}.flac') for kind in ('vocals', 'background')}


def separate(voice_from, voice_to):
    """A separation's stems, put where the last one's were: a voice between two seconds, and what is left."""
    at = np.arange(RATE * SECONDS) / RATE
    tone = 0.5 * np.sin(at * 2 * np.pi * 220).astype(np.float32)
    voice = (at >= voice_from) & (at < voice_to)
    for kind, sound in (('vocals', tone * voice), ('background', tone * ~voice)):
        new = str(work / f'new_{kind}.flac')
        sf.write(new, sound, RATE)
        os.replace(new, stems[kind])


def wait(until, seconds=20):
    end = time.monotonic() + seconds
    while not until() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    return bool(until())


def loaded():
    managers = tl.stem_waveforms()
    return all(m.samples is not None and m.levels and not m.workers for m in managers)


def loud(manager, second):
    """Whether a waveform has sound at a second."""
    return int(np.abs(np.asarray(manager.samples[second * RATE:second * RATE + 4800]).astype(int)).max()) > 1000


def voice_at(*seconds):
    return [loud(tl.stem_waveforms()[1], second) for second in seconds]


def drawn():
    """The timeline with the balance all on the voice: the two stems together look the same either way."""
    if tl.waveform_manager.samples is None:    # nothing is drawn before the whole sound is there
        tl.waveform_manager.set_samples(np.zeros(RATE * SECONDS, np.int16))
        wait(lambda: not tl.waveform_manager.workers)
    drawing = lambda: tl.grab().toImage()
    drawing()                                  # asks for the level this zoom takes
    wait(loaded)
    return drawing()


def ink(picture, second):
    """How much of the picture's column at a second isn't the empty timeline's."""
    column = [picture.pixel(int(second * 100), y) for y in range(46, 180)]
    return len(column) - column.count(column[0])


session.CONFIG = config.Config(work / 'subtitld.config')
session.VIDEO = {'duration': float(SECONDS), 'framerate': 25, 'samplerate': RATE, 'shot_changes': []}
session.SUBTITLE = Subtitle({'segments': [], 'selected': None, 'position': 0.0})
host = Host()
tl = host.timeline_widget
host.show()                                    # a hidden timeline paints nothing
tl.width_proportion = 100.0

print('the first separation')
separate(0, 5)
session.VIDEO['music_voice_separation'] = {**stems, 'volume': 1.0}
tl.on_vocals_separation_ready()
check('loaded', wait(loaded))
check('the voice at 2 s and 7 s', voice_at(2, 7), [True, False])
first_picture = drawn()
first = tl.stem_waveforms()[1]
host.vtimeline_panel.canvas._waveform_tiles.put('old', first_picture)

print('separated again, into the same files')
separate(5, 10)
session.VIDEO['music_voice_separation'] = {**stems, 'volume': 1.0}
tl.on_vocals_separation_ready()
check('the vertical timeline lets go of the old drawing', len(host.vtimeline_panel.canvas._waveform_tiles), 0)
check('loaded', wait(loaded))
check('the voice at 2 s and 7 s', voice_at(2, 7), [False, True])
picture = drawn()
check('the first was drawn at 2 s, not at 7 s', [ink(first_picture, at) > 5 for at in (2.05, 7.05)], [True, False])
check('this one at 7 s, not at 2 s', [ink(picture, at) > 5 for at in (2.05, 7.05)], [False, True])

print('the old waveform, saved late, does not take the new one\'s name')
saving = first._save_to_cache()
saving.join()
new = tl.stem_waveforms()[1]
check('two names', first._cache_path() != new._cache_path())
new._save_to_cache().join()
kept = {manager: np.asarray(waveform_cache.load_waveform(manager._cache_path())[0]) for manager in (first, new)}
check('the old one\'s file has the old voice', bool(np.array_equal(kept[first], np.asarray(first.samples))))
check('the new one\'s has the new voice', bool(np.array_equal(kept[new], np.asarray(new.samples))))
second_picture = drawn()

print('the project opened again: from the cache, the same')
tl.close_project()
tl.width_proportion = 100.0
check('loaded', wait(loaded))
check('the voice at 2 s and 7 s', voice_at(2, 7), [False, True])
check('drawn the same', drawn() == second_picture)

print('a waveform an earlier version saved under the wrong name is not used')
tl.close_project()
manager = timeline.WaveformManager(filepath=stems['vocals'])
waveform_cache.save_waveform(manager._cache_path(), np.asarray(first.samples), dict(first.levels))
os.remove(new._cache_path())
check('loaded', wait(loaded))
check('the voice at 2 s and 7 s', voice_at(2, 7), [False, True])

print()
print('FAILED: ' + ', '.join(fails) if fails else 'ALL PASS')
wait(lambda: not tl.stem_threads and all(not m.workers for m in tl.stem_managers.values()), 5)
sys.stdout.flush()
os._exit(1 if fails else 0)
