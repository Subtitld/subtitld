"""What a video export burns in is chosen by kind: video layers, subtitles, titles. Real files are written and
their pictures compared; then the export dialog's checks, what it remembers and the frame its preview takes.

Standalone script, like the other suites here; puts this checkout's src/ on the path itself.
"""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from PySide6.QtWidgets import QApplication  # noqa: E402
app = QApplication([])
from subtitld.interface.export_dialog import ExportDialog  # noqa: E402
from subtitld.modules import bounce, config, cue_ids, cue_kinds, session, video_preview  # noqa: E402
from subtitld.modules.segment import Subtitle  # noqa: E402

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def grey(path, at):
    return subprocess.run(['ffmpeg', '-v', 'error', '-ss', str(at), '-i', path, '-frames:v', '1', '-f', 'rawvideo',
                           '-pix_fmt', 'gray', '-'], capture_output=True, check=True).stdout


session.CONFIG = config.Config(Path(_xdg) / 'c.config')
folder = tempfile.mkdtemp()
video = os.path.join(folder, 'v.mp4')
subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=0x305070:size=640x360:rate=25:duration=4',
                '-pix_fmt', 'yuv420p', video], check=True)
session.VIDEO = {'filepath': video, 'framerate': 25.0, 'duration': 4.0, 'width': 640, 'height': 360}
SUBTITLE = {'start': 0.0, 'end': 1.8, 'text': 'A subtitle'}
TITLE = {'kind': 'title', 'start': 2.2, 'end': 3.8, 'text': 'A title', 'title_theme': 'subtitld.plain'}


def project(*segments):
    session.SUBTITLE = Subtitle(segments=cue_ids.ensure_ids([dict(segment) for segment in segments]))
    session.SUBTITLE.position = 1.0


project(SUBTITLE, TITLE)
bare = grey(video, 1.0)
print('the files')
for options, want in (({}, (True, True)), ({'subtitles': False, 'titles': True}, (False, True)),
                      ({'subtitles': True, 'titles': False}, (True, False)), ({'subtitles': True}, (True, True))):
    for container in ('BURN MKV', 'ALPHA MKV'):
        out = os.path.join(folder, 'out.mkv')
        size = {'width': 640, 'height': 360, 'fps': 25.0} if container == 'ALPHA MKV' else {}
        bounce.write_captioned_video(video, out, container, dict(options, video_codec='ffv1', **size),
                                     session.SUBTITLE.segments, session.VIDEO)
        # Against the file's own bare moment, between the two.
        clear, shown = grey(out, 2.0), []
        for at in (1.0, 3.0):
            shown.append(max(abs(a - b) for a, b in zip(grey(out, at), clear)) > 40)
        check(f'{container} {options}: subtitle, title', tuple(shown), want)
try:
    bounce.write_captioned_video(video, out, 'BURN MKV', {'video_codec': 'ffv1', 'subtitles': False, 'titles': False},
                                 session.SUBTITLE.segments, session.VIDEO)
    check('neither: refused', False, True)
except ValueError:
    check('neither: refused', True, True)

print('the dialog')


def opened(container='BURN MKV'):
    dialog = ExportDialog(initial_category='video')
    dialog.video_panel.choose(container)
    dialog.show()
    panel = dialog.video_panel
    return dialog, panel, (panel.video_layers_check, panel.burn_subtitles_check, panel.burn_titles_check)


def chosen(panel):
    return {k: v for k, v in panel.export_choices()[1].items() if k in ('video_layers', 'subtitles', 'titles')}


dialog, panel, checks = opened()
check('subtitles and titles asked apart', [c.isVisible() for c in checks], [False, True, True])
check('both, at first', chosen(panel), {'subtitles': True, 'titles': True})
check('the preview at the subtitle', dialog._video_cue()['text'], 'A subtitle')
panel.burn_subtitles_check.setChecked(False)
check('titles alone', chosen(panel), {'subtitles': False, 'titles': True})
check('they cannot be unticked too', [c.isEnabled() for c in checks[1:]], [True, False])
check('no style for the subtitles', panel.style_override.isVisible(), False)
check('the preview at the title', dialog._video_cue()['text'], 'A title')
panel.get_config()
dialog.done(0)
dialog, panel, checks = opened()
check('remembered', chosen(panel), {'subtitles': False, 'titles': True})
panel.choose('ALPHA MKV')
check('alone on a clear picture: asked too', [c.isVisible() for c in checks], [False, True, True])
dialog.done(0)

region = {'x': 0.1, 'y': 0.1, 'w': 0.2, 'h': 0.2}
layer = cue_kinds.new_video_layer(0.5, 1.5, layer=1, effect='mock/x', region=region)
project(SUBTITLE, TITLE, layer)
dialog, panel, checks = opened()
check('with layers: the three', [c.isVisible() for c in checks], [True, True, True])
check('layers and titles, no subtitles', chosen(panel), {'video_layers': True, 'subtitles': False, 'titles': True})
panel.burn_titles_check.setChecked(False)
check('layers alone: they stay', (chosen(panel), panel.video_layers_check.isEnabled()),
      ({'video_layers': True, 'subtitles': False, 'titles': False}, False))
check('the preview at the layer', cue_kinds.kind_of(dialog._video_cue()), cue_kinds.VIDEO)
panel.get_config()
dialog.done(0)

project(SUBTITLE, TITLE)
dialog, panel, checks = opened()
check('remembered with neither, no layers here: the subtitles', chosen(panel), {'subtitles': True, 'titles': False})
dialog.done(0)
project(SUBTITLE)
session.CONFIG['export_video'] = {'subtitles': False, 'titles': True}
dialog, panel, checks = opened()
check('subtitles alone: not asked, and in', ([c.isVisible() for c in checks], chosen(panel)), ([False] * 3, {}))
dialog.done(0)
project(SUBTITLE, TITLE)
session.CONFIG['export_video'] = {'video_layers': True, 'subtitles': False}
project(SUBTITLE, TITLE, layer)
dialog, panel, checks = opened()
check('chosen when it was one choice: both out', chosen(panel),
      {'video_layers': True, 'subtitles': False, 'titles': False})
dialog.done(0)

deadline = time.monotonic() + 120
while video_preview._running and time.monotonic() < deadline:
    for thread in list(video_preview._running):
        thread.wait(100)
    app.processEvents()

print('ALL PASS' if not fails else f'FAILED: {fails}')
sys.exit(1 if fails else 0)
