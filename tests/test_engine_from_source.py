"""The preview plays with the video engine from a checkout of the source,
and says so where it cannot (modules.video_engine).

The library is built the first time it is asked for, and again when its C
source is newer; where it cannot be built, why is kept. Without a library
the preview is QMediaPlayer's and a line over the picture says it, once the
project has a video layer; not when that player was asked for.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, shutil, sys, tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
for _key in ('SUBTITLD_VIDEO_ENGINE', 'SUBTITLD_VIDEO_LIBRARY', 'SUBTITLD_VIDEO_BUILD'):
    os.environ.pop(_key, None)
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import audioengine, cue_ids, cue_kinds, session, video_engine
from subtitld.modules.segment import Subtitle
from subtitld.modules.video_engine import library, source_build

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


folder = Path(tempfile.mkdtemp())
print('built where it is run from the source')
check('this is a checkout', source_build.folder() is not None, True)
target = folder / 'libsubtitldvideo.so'
if sys.platform == 'linux' and shutil.which('cc') and shutil.which('pkg-config') \
        and os.system('pkg-config --exists libavformat libavcodec libswscale libswresample libavutil') == 0:
    check('built when it is not there', (source_build.ensure(str(target)), target.stat().st_size > 10000), (True, True))
    check('and not again', source_build.ensure(str(target)), False)
    os.utime(target, (1, 1))
    check('older than its source: built again', source_build.ensure(str(target)), True)
    os.environ['SUBTITLD_VIDEO_BUILD'] = '0'
    os.utime(target, (1, 1))
    check('told not to: left as it is', source_build.ensure(str(target)), False)
    del os.environ['SUBTITLD_VIDEO_BUILD']
    os.environ['CC'] = 'false'
    check('a build that fails', (source_build.ensure(str(target)), bool(source_build.problem())), (False, True))
    check('leaves the one there, and nothing else', [path.name for path in folder.iterdir()], [target.name])
else:
    print('  [SKIP] nothing to build it with here')
os.environ['CC'] = 'no-such-compiler'
check('no compiler', (source_build.ensure(str(folder / 'other.so')), source_build.problem()),
      (False, 'it cannot be built here: no-such-compiler not found'))
del os.environ['CC']
kept, source_build.folder = source_build.folder, lambda: None
check('a package builds nothing', source_build.ensure(str(folder / 'other.so')), False)
source_build.folder = kept

print('the preview without it')


def no_device(**_kwargs):
    raise audioengine.sd.PortAudioError('no device in the test')


audioengine.sd.OutputStream = no_device
from subtitld.interface import preview_panel
session.CONFIG = {'playback_speed': 1.0, 'videoplayer': {}}
library._state.update(tried=True, lib=None, error='not here')
check('the player is Qt\'s, and why is said', (video_engine.enabled(), video_engine.fallback()), (False, 'not here'))
session.SUBTITLE = Subtitle(segments=[])
player = preview_panel.PlayerWidget()
player.resize(640, 360)
player.show()
app.processEvents()
player.position_changed(0)
check('no video layer: nothing said', player._fallback_notice.isVisible(), False)
session.SUBTITLE.segments.extend(cue_ids.ensure_ids([cue_kinds.new_video_layer(0.5, 3.0, layer=1)]))
player.position_changed(40)
check('one there: said over the picture', player._fallback_notice.isVisible(), True)
notice = player._fallback_notice
player._drop_fallback_notice()
player.position_changed(80)
check('put away, it stays away', (player._fallback_notice, notice.isHidden()), (None, True))
os.environ['SUBTITLD_VIDEO_ENGINE'] = '0'
asked = preview_panel.PlayerWidget()
check('asked for, nothing is said', asked._fallback_notice, None)

print()
print('ALL PASS' if not fails else f'{len(fails)} FAILED: {fails}')
sys.stdout.flush()
os._exit(1 if fails else 0)
