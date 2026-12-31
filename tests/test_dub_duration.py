"""The length of a dub's file (dub_clip._file_duration_seconds): asked for at
every paint of the timeline, so the file is opened once, and again when it is
another.

Standalone script, like the other suites here."""
import os, sys, tempfile
from pathlib import Path
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, os.environ.get('SUBTITLD_SRC') or str(Path(__file__).resolve().parents[1] / 'src'))
import numpy
import soundfile
from subtitld.modules import dub_clip

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


opened = []
real = soundfile.SoundFile


class Counted(real):
    def __init__(self, file, *args, **kwargs):
        opened.append(file)
        super().__init__(file, *args, **kwargs)


path = os.path.join(tempfile.mkdtemp(), 'dub.wav')
soundfile.write(path, numpy.zeros(16000), 8000)
dub_clip.sf.SoundFile = Counted
check('its length', dub_clip._file_duration_seconds(path), 2.0)
check('the same asked a hundred times', {dub_clip._file_duration_seconds(path) for _ in range(100)}, {2.0})
check('opened once', len(opened), 1)
dub_clip.sf.SoundFile = real
soundfile.write(path, numpy.zeros(24000), 8000)
check('the file made again: its new length', dub_clip._file_duration_seconds(path), 3.0)
os.remove(path)
check('gone', dub_clip._file_duration_seconds(path), 0.0)
check('a folder, nothing', (dub_clip._file_duration_seconds(os.path.dirname(path)), dub_clip._file_duration_seconds('')),
      (0.0, 0.0))
Path(path).write_bytes(b'not a sound')
check('no sound file', dub_clip._file_duration_seconds(path), 0.0)
soundfile.write(path, numpy.zeros(8000), 8000)
check('a sound again', dub_clip._file_duration_seconds(path), 1.0)
print('ALL PASS' if not fails else f'{len(fails)} FAILED: {fails}')
sys.exit(1 if fails else 0)
