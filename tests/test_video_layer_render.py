"""Making video layers' renders (VIDEO_LAYERS_PLAN.md, M4): the `video.patch` add-on task through the real
AddonManager and AddonVideoPatchProvider (the mock in addons_mock/), the frames Subtitld writes for an
effect (its region, its colours, the layers below laid over them: two inverts give the picture back), sound
for effects that need it, what an add-on may write, out-of-date layers, stopping and failing.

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
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'src'))
sys.path.insert(0, str(HERE / 'addons_mock'))

from PySide6.QtWidgets import QApplication  # noqa: E402
app = QApplication([])

import mock_patch_addon  # noqa: E402
from subtitld.modules import (cue_ids, cue_kinds, session, video_layer_effects, video_layer_render,  # noqa: E402
                              video_layer_store, video_layers)
from subtitld.modules.addons.manager import get_manager  # noqa: E402
from subtitld.modules.segment import Subtitle  # noqa: E402

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def wait(condition, seconds=60):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


folder = tempfile.mkdtemp()
clip = os.path.join(folder, 'clip.mp4')
subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=25:duration=3',
                '-f', 'lavfi', '-i', 'sine=frequency=440:duration=3', '-shortest', '-pix_fmt', 'yuv420p',
                '-c:a', 'aac', clip], check=True)
mute = os.path.join(folder, 'mute.mp4')
subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', clip, '-an', '-c', 'copy', mute], check=True)

print('geometry')
check('a region in pixels', video_layer_render.region_pixels({'x': .25, 'y': .5, 'w': .5, 'h': .25}, 320, 180),
      [80, 90, 160, 45])
check('the whole picture', video_layer_render.region_pixels(None, 320, 180), None)
check('what is read: the region and a margin, even', video_layer_render.frames_rect(
    {'x': .25, 'y': .5, 'w': .5, 'h': .25}, 320, 180, margin=11), [68, 78, 182, 68])
check('kept inside the picture', video_layer_render.frames_rect({'x': 0, 'y': 0, 'w': .1, 'h': .1}, 320, 180),
      [0, 0, 64, 50])
check('no region: all of it', video_layer_render.frames_rect(None, 320, 180), [0, 0, 320, 180])

print('effects from add-ons')
mock_patch_addon.install(session.PATH_SUBTITLD_ADDONS)
get_manager().discover()
effects = video_layer_effects.available()
check('declared in the manifest', [(e.id, e.name, e.needs_region, e.needs_audio, e.makes_mask) for e in effects],
      [('mock-patch/invert', 'Invert', True, False, False), ('mock-patch/listen', 'Listen', False, True, False),
       ('mock-patch/bright', 'Bright parts', True, False, True)])
invert = video_layer_effects.get('mock-patch/invert')
check('its settings', [f['key'] for f in invert.settings], ['every', 'slow', 'fail', 'outside', 'escape'])
check('asked with defaults, clamped, and only its own',
      video_layer_effects.options(invert, {'every': 40, 'other': 1}),
      {'every': 10, 'slow': False, 'fail': False, 'outside': False, 'escape': False})
check('not one here', video_layer_effects.get('nobody/nothing'), None)

session.CONFIG = {}
session.VIDEO = {'filepath': clip, 'framerate': 25.0, 'duration': 3.0}
region = {'x': .25, 'y': .25, 'w': .25, 'h': .25}
low = cue_kinds.new_video_layer(0.4, 1.2, layer=1, effect='mock-patch/invert', region=region)
high = cue_kinds.new_video_layer(0.6, 1.0, layer=2, effect='mock-patch/invert', region=region)
session.SUBTITLE = Subtitle(segments=cue_ids.ensure_ids([low, high]))
low, high = session.SUBTITLE.segments
fingerprint = video_layers.media_fingerprint(clip)
store = video_layer_store.for_media(fingerprint)


def made(cue):
    job = video_layer_render.make(cue)
    if isinstance(job, str):
        return job, None
    result = []
    job.finished.connect(lambda ok, message: result.append((ok, message)))
    wait(lambda: result)
    return (result[0] if result else 'never finished'), job


def original(frame, rect):
    """The picture's pixels at `rect` of `frame`, as the preview shows them (RGBA rows)."""
    x, y, w, h = rect
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', clip, '-vf', f'select=eq(n\\,{frame}),'
                          f'{video_layers.rgb_filter(video_layers.picture_colors(clip))},crop={w}:{h}:{x}:{y}',
                          '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'rgba', '-'], capture_output=True).stdout
    return raw


def patch_pixels(key, frame):
    from PySide6.QtGui import QImage
    x, y, w, h, codec, data = store.patch(key, frame)
    image = QImage.fromData(data, codec.upper()).convertToFormat(QImage.Format_RGBA8888)
    return bytes(image.constBits())[:w * h * 4]


def close(a, b, tolerance=2):
    return len(a) == len(b) and max(abs(p - q) for p, q in zip(a, b)) <= tolerance


print('making a layer')
check('not made yet', video_layer_render.state(low), video_layer_render.NOT_MADE)
check('the one above waits for it', video_layer_render.make(high), 'below_not_made')
outcome, job = made(low)
check('made', outcome, (True, ''))
low_key = video_layers.render_key(low, session.SUBTITLE.segments, fingerprint)
check('under its key', job.key, low_key)
check('state: made', video_layer_render.state(low), video_layer_render.READY)
check('a patch a frame of it', store.frames(low_key), list(range(10, 30)))
check('in the region', store.patch(low_key, 12)[:4], (80, 45, 80, 45))
inverted = bytes(255 - v if i % 4 != 3 else 255 for i, v in enumerate(original(12, (80, 45, 80, 45))))
check('of the picture the preview shows, turned over', close(patch_pixels(low_key, 12), inverted), True)
check('its working files gone', os.listdir(video_layer_render.jobs_folder()), [])

print('stacked: the layer above reads the one below laid over the picture')
outcome, job = made(high)
high_key = job.key
check('made', outcome, (True, ''))
check('its frames', store.frames(high_key), list(range(15, 25)))
check('turned over twice: the picture again', close(patch_pixels(high_key, 17), original(17, (80, 45, 80, 45))),
      True)

print('out of date')
low['effect_settings'] = {'every': 2}
video_layer_render.forget_states()
check('changed: out of date', video_layer_render.state(low), video_layer_render.OUT_OF_DATE)
check('and the one above it', video_layer_render.state(high), video_layer_render.OUT_OF_DATE)
check('which cannot be made over it yet', video_layer_render.make(high), 'below_not_made')
outcome, job = made(low)
check('made again', (outcome, store.frames(job.key)[:3]), ((True, ''), [10, 12, 14]))
outcome, job = made(high)
check('then the one above', (outcome, video_layer_render.state(high)), ((True, ''), video_layer_render.READY))
low['effect_settings'] = {}
video_layer_render.forget_states()
check('back as it was: made (kept)', video_layer_render.state(low), video_layer_render.READY)

print('stopping and failing')
solo = cue_kinds.new_video_layer(2.0, 2.8, layer=1, effect='mock-patch/invert', region=region,
                                 settings={'slow': True})
session.SUBTITLE.segments.append(solo)
cue_ids.ensure_ids(session.SUBTITLE.segments)
solo = session.SUBTITLE.segments[-1]
job = video_layer_render.make(solo)
result = []
job.finished.connect(lambda ok, message: result.append((ok, message)))
check('being made', (wait(lambda: job.step == job.EFFECT), video_layer_render.state(solo)),
      (True, video_layer_render.MAKING))
check('asked again: the same job', video_layer_render.make(solo) is job, True)
video_layer_render.cancel(solo)
check('stopped: nothing kept', (wait(lambda: result, 10), result, store.ready(job.key)), (True, [(False, '')], False))
check('state after', video_layer_render.state(solo), video_layer_render.NOT_MADE)
check('working files gone', os.listdir(video_layer_render.jobs_folder()), [])
for setting, says in (('fail', 'asked to fail'), ('outside', 'not inside the picture'),
                      ('escape', 'not among what it wrote')):
    solo['effect_settings'] = {setting: True}
    outcome, job = made(solo)
    check(f'{setting}: an error, nothing kept', (outcome[0], says in outcome[1], store.ready(job.key)),
          (False, True, False))

print('sound for effects that need it')
listen = cue_kinds.new_video_layer(1.24, 1.9, layer=3, effect='mock-patch/listen')
session.SUBTITLE.segments.append(listen)
cue_ids.ensure_ids(session.SUBTITLE.segments)
listen = session.SUBTITLE.segments[-1]
outcome, job = made(listen)
check('heard', (outcome, store.frames(job.key)), ((True, ''), [31]))
session.VIDEO = {'filepath': mute, 'framerate': 25.0, 'duration': 3.0}
outcome, job = made(listen)
check('none in the video: made with nothing', (outcome, job.store.frames(job.key), job.store.ready(job.key)),
      ((True, ''), [], True))
session.VIDEO = {}
check('no video: not made', video_layer_render.make(listen), 'no_video')
listen['effect'] = 'nobody/nothing'
check('an effect not here: not made', video_layer_render.make(listen), 'no_effect')

print('the panel')
from PySide6.QtCore import QRectF  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from subtitld.interface import timeline  # noqa: E402
from subtitld.interface.translation import _  # noqa: E402
from subtitld.interface.video_layer_panel import EffectSettingsDialog, VideoLayerPanel  # noqa: E402
session.VIDEO = {'filepath': clip, 'framerate': 25.0, 'duration': 3.0}
fresh = cue_kinds.new_video_layer(0.0, 0.3, layer=4, effect='mock-patch/invert', region=region,
                                  settings={'every': 2})
session.SUBTITLE.segments.append(fresh)
cue_ids.ensure_ids(session.SUBTITLE.segments)
fresh = session.SUBTITLE.segments[-1]
panel = VideoLayerPanel(lambda: fresh)
panel.show()
panel.refresh()
check('not made, with its settings and the make button',
      (panel.state_label.text(), panel.settings_button.isVisible(), panel.make_button.toolTip()),
      (_('video_layer.state.not_made'), True, _('video_layer.make')))
panel.make_button.click()
check('being made: the button stops it', (panel.make_button.toolTip(), panel.state_label.text().startswith(
    _('video_layer.state.making').split('{')[0])), (_('video_layer.stop'), True))
check('made', wait(lambda: panel.state_label.text() == _('video_layer.state.ready')), True)
check('then the button makes it again', panel.make_button.toolTip(), _('video_layer.make_again'))
fresh['effect_settings'] = {'fail': True}
video_layer_render.forget_states()
panel.refresh()
check('changed: out of date', panel.state_label.text(), _('video_layer.state.out_of_date'))
panel.make_button.click()
check('failing says so, and why', wait(lambda: panel.state_label.text() == _('video_layer.state.failed')), True)
check('why, on hover', 'asked to fail' in panel.state_label.toolTip(), True)
nothing = cue_kinds.new_video_layer(0, 0.2, layer=5)
session.SUBTITLE.segments.append(nothing)
cue_ids.ensure_ids(session.SUBTITLE.segments)
nothing = session.SUBTITLE.segments[-1]
panel.layer = lambda: nothing
panel.refresh()
check('no effect: none of it', (panel.state_label.isVisible(), panel.make_button.isVisible(),
                                panel.settings_button.isVisible()), (False, False, False))
dialog = EffectSettingsDialog(invert, {'every': 3})
check('settings: a layer\'s values', dialog.values(), {'every': 3})
dialog.readers[0][1].__self__.setValue(1)
check('a default is not stored', dialog.values(), {})

print('the lane')
image = QImage(200, 20, QImage.Format_ARGB32)
for cue, want in ((fresh, '#e0a040'), (low, None)):
    image.fill(QColor('#000000'))
    painter = QPainter(image)
    timeline._paint_video_state(painter, QRectF(0, 0, 200, 20), cue)
    painter.end()
    color = image.pixelColor(100, 18).name()
    check(f'{video_layer_render.state(cue)}: its line', color if want else color == '#000000', want or True)

get_manager().shutdown_all()
print()
print('FAILED: ' + ', '.join(fails) if fails else 'ALL PASS')
sys.exit(1 if fails else 0)
