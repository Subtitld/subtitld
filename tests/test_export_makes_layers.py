"""An export whose video layers are not made at the video's size yet, as the app runs it: on a thread of its
own, which runs no events. It makes them (a built-in effect's, and an add-on's through the mock in addons_mock/)
and writes the video; and closing the app meanwhile waits for it.

Standalone script, like the other suites here; puts this checkout's src/ on the path itself.
"""
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'src'))
sys.path.insert(0, str(HERE / 'addons_mock'))

from PySide6.QtWidgets import QApplication  # noqa: E402
app = QApplication([])
import mock_patch_addon  # noqa: E402
from subtitld.modules import bounce, config, cue_ids, cue_kinds, session, video_layer_render  # noqa: E402
from subtitld.modules.addons.manager import get_manager  # noqa: E402
from subtitld.modules.segment import Subtitle  # noqa: E402

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'), flush=True)
    if not ok:
        fails.append(name)


def given_up():
    print('FAILED: an export never ended', flush=True)
    os._exit(1)


# A wait that never ends holds the main thread: only another can say so.
watch = threading.Timer(90, given_up)
watch.daemon = True
watch.start()

session.CONFIG = config.Config(Path(_xdg) / 'c.config')
folder = tempfile.mkdtemp()
clip = os.path.join(folder, 'clip.mp4')
subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=black:size=320x180:rate=25:duration=2',
                '-pix_fmt', 'yuv420p', clip], check=True)
session.VIDEO = {'filepath': clip, 'framerate': 25.0, 'duration': 2.0, 'width': 320, 'height': 180}
mock_patch_addon.install(session.PATH_SUBTITLD_ADDONS)
get_manager().discover()
REGION = {'x': .25, 'y': .25, 'w': .5, 'h': .5}


def bright(path, at):
    """Whether the middle of the picture is no longer black."""
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-ss', str(at), '-i', path, '-frames:v', '1', '-vf',
                          'format=gray,crop=8:8:156:86', '-f', 'rawvideo', '-'], capture_output=True, check=True).stdout
    return sum(raw) / len(raw) > 150


def export(name, effect, options=None):
    """The export of a clip with a layer of `effect`, started: (its file, how it ended, once it has)."""
    layer = cue_kinds.new_video_layer(0.4, 1.2, layer=1, effect=effect, region=REGION)
    layer['effects'][0]['settings'] = dict(options or {})
    session.SUBTITLE = Subtitle(segments=cue_ids.ensure_ids([layer]))
    check(f'{name}: the layer is not made yet',
          len(video_layer_render.needs_full(session.SUBTITLE.segments, clip, 25.0)), 1)
    out, ended = os.path.join(folder, f'{name}.mkv'), []
    bounce.captioned_video_async(out, 'BURN MKV', {'video_codec': 'ffv1'},
                                on_done=lambda _path, ok, error: ended.append((ok, error)))
    return out, ended


# The add-on's twice: the first export's thread is gone when the second asks.
for name, effect, options in (('built in', 'subtitld/fill', {'color': '#ffffff'}), ('add-on', 'mock-patch/invert', {}),
                              ('add-on again', 'mock-patch/invert', {'every': 2})):
    out, ended = export(name, effect, options)
    while not ended:
        app.processEvents()
        time.sleep(0.01)
    check(f'{name}: written', ended, [(True, '')])
    check(f'{name}: the layer in it, while it lasts', (bright(out, 0.8), bright(out, 1.6)), (True, False))

print('closing meanwhile')
out, ended = export('closing', 'mock-patch/invert', {'every': 1, 'slow': True})
bounce.wait_for_bounce_threads()
check('waited for, and whole', (os.path.isfile(out) and bright(out, 0.8)), True)

print('ALL PASS' if not fails else f'FAILED: {fails}', flush=True)
os._exit(1 if fails else 0)
