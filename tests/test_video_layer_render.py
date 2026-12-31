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
from subtitld.modules import (cue_ids, cue_kinds, session, video_layer_chain, video_layer_effects, video_layer_render,  # noqa: E402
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
      [('subtitld/fill', 'Fill', False, False, False), ('subtitld/shapes', 'Shapes', False, False, False),
       ('subtitld/image', 'Image', False, False, False), ('subtitld/video', 'Video', False, False, False),
       ('subtitld/key', 'Remove green screen', False, False, False), ('subtitld/blur', 'Blur', True, False, False),
       ('mock-patch/invert', 'Invert', True, False, False), ('mock-patch/listen', 'Listen', False, True, False),
       ('mock-patch/erase', 'Erase', True, False, False),
       ('mock-patch/steady', 'Steady', True, False, False), ('mock-patch/bright', 'Bright parts', True, False, True)])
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


def settings(cue, values):
    """Give the first effect of `cue`'s pile `values` (as the panel does)."""
    pile = [dict(entry) for entry in video_layer_chain.effects_of(cue)]
    pile[0]['settings'] = dict(values)
    video_layer_chain.set_effects(cue, pile)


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
settings(low, {'every': 2})
video_layer_render.forget_states()
check('changed: out of date', video_layer_render.state(low), video_layer_render.OUT_OF_DATE)
check('and the one above it', video_layer_render.state(high), video_layer_render.OUT_OF_DATE)
check('which cannot be made over it yet', video_layer_render.make(high), 'below_not_made')
outcome, job = made(low)
check('made again', (outcome, store.frames(job.key)[:3]), ((True, ''), [10, 12, 14]))
outcome, job = made(high)
check('then the one above', (outcome, video_layer_render.state(high)), ((True, ''), video_layer_render.READY))
settings(low, {})
video_layer_render.forget_states()
check('back as it was: the old preview render was let go, made again', (video_layer_render.state(low), made(low)[0]),
      (video_layer_render.OUT_OF_DATE, (True, '')))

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
    settings(solo, {setting: True})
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
video_layer_chain.set_effects(listen, [video_layer_chain.new_entry('nobody/nothing')])
check('an effect not here: not made', video_layer_render.make(listen), 'no_effect')

print('the panel')
from PySide6.QtCore import QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from subtitld.interface import timeline  # noqa: E402
from subtitld.interface.translation import _  # noqa: E402
from subtitld.interface.video_layer_panel import VideoLayerPanel  # noqa: E402
from subtitld.modules import video_layer_builtin  # noqa: E402
session.VIDEO = {'filepath': clip, 'framerate': 25.0, 'duration': 3.0}
fresh = cue_kinds.new_video_layer(0.0, 0.3, layer=4, effect='mock-patch/invert', region=region,
                                  settings={'every': 2})
session.SUBTITLE.segments.append(fresh)
cue_ids.ensure_ids(session.SUBTITLE.segments)
fresh = session.SUBTITLE.segments[-1]
panel = VideoLayerPanel(lambda: fresh)
panel.show()
panel.refresh()
check('no make button, no whole-picture button, no shape',
      [hasattr(panel, name) for name in ('make_button', 'whole_button', 'effect_selector', 'settings_button')],
      [False] * 4)
check('not made: nothing said (it is made by itself)', panel.state_label.isVisible(), False)
check('its pile: a section for its effect', [s.title_label.text().lower() for s in panel.pile.sections], ['invert'])
job = video_layer_render.make(fresh)
check('being made: says how far', wait(lambda: panel.state_label.text().startswith(
    _('video_layer.state.making').split('{')[0])), True)
check('made: nothing said again', wait(lambda: not panel.state_label.isVisible()), True)
settings(fresh, {'fail': True})
video_layer_render.forget_states()
outcome, job = made(fresh)
panel.refresh()
check('failing says so, and why on hover', (panel.state_label.text(), 'asked to fail' in panel.state_label.toolTip()),
      (_('video_layer.state.failed'), True))
check('a failed one is not tried again by itself', video_layer_render.state(fresh), video_layer_render.FAILED)

print('the pile')
pile = panel.pile
pile.add(video_layer_builtin.FILL)
check('Fill added on top, open', ([e['id'] for e in fresh['effects']], pile.sections[-1].is_expanded()),
      (['mock-patch/invert', video_layer_builtin.FILL], True))
from subtitld.interface.video_layer_fill import FillEditor  # noqa: E402
editor = pile.sections[-1].findChild(FillEditor)
check('its settings: the Fill editor', editor is not None, True)
editor.kind.setCurrentIndex(editor.kind.findData(video_layer_builtin.LINEAR))
editor.kind.activated.emit(editor.kind.currentIndex())
check('a gradient chosen: kept on the layer', fresh['effects'][1]['settings']['kind'], video_layer_builtin.LINEAR)
check('the gradient shown, the colour not', (editor.gradient.isVisibleTo(editor), editor.color_column.isVisibleTo(
    editor)), (True, False))
check('its section kept (not built again) while it is edited', pile.sections[-1].findChild(FillEditor) is editor, True)
editor.bar.mousePressEvent(type('E', (), {'button': lambda self: Qt.LeftButton,
                                          'position': lambda self: QPointF(editor.bar.width() / 2, 4)})())
check('a click on the bar: a stop more', len(fresh['effects'][1]['settings']['stops']), 3)
fill_uid = fresh['effects'][1]['uid']
kept_stops = fresh['effects'][1]['settings']['stops']
editor.bar.dragging, editor.bar.torn = 1, False      # the middle stop, held
editor.bar.mouseMoveEvent(type('E', (), {'position': lambda self: QPointF(editor.bar.width() * 0.8, 4)})())
check('a stop dragged: the preview shows it, nothing kept yet',
      (video_layer_builtin.live_settings(fresh)[1][1]['stops'] != kept_stops,
       fresh['effects'][1]['settings']['stops'] == kept_stops), (True, True))
editor.bar.mouseReleaseEvent(None)
check('let go: kept, the preview from what is kept',
      (fresh['effects'][1]['settings']['stops'] != kept_stops,
       video_layer_builtin.live_settings(fresh)[1][1] == fresh['effects'][1]['settings']), (True, True))
import subtitld.interface.video_layer_fill as fill_module  # noqa: E402
real_ask = fill_module.ask_color
fill_module.ask_color = lambda initial, parent, trying: (trying('#ff123456'), None)[1]
seen = []
editor.previewing.connect(lambda settings: seen.append(settings))
editor.bar.pick_color()
check('a colour tried, then cancelled: shown while tried, nothing kept, the preview back',
      (any('#ff123456' in str(item['stops']) for item in seen), '#ff123456' in str(fresh['effects'][1]['settings']),
       fill_uid in video_layer_builtin._previewing), (True, False, False))
fill_module.ask_color = real_ask
uid = fresh['effects'][1]['uid']
pile._move(uid, -1)
check('moved down the pile: first now', [e['id'] for e in fresh['effects']],
      [video_layer_builtin.FILL, 'mock-patch/invert'])
pile.sections[1].power.setChecked(False)
check('switched off: kept, but not run', (fresh['effects'][1].get('enabled'), [e['id'] for e in
                                          video_layer_chain.active(fresh)]), (False, [video_layer_builtin.FILL]))
check('a Fill alone reads no picture', isinstance(video_layer_render.steps_of(fresh), list), True)
pile._remove(fresh['effects'][1]['uid'])
check('removed', [e['id'] for e in fresh['effects']], [video_layer_builtin.FILL])
pile._fill_add_menu()
offered = [action.text() for action in pile.add_menu.actions()]
check('offered: Fill and the add-ons\' (not those that make masks)', ('Fill' in offered, 'Invert' in offered,
                                                                       'Bright parts' in offered), (True, True, False))
outcome, job = made(fresh)
first, end = video_layers.frame_range(fresh, 25.0)
check('a Fill: the whole picture, at the preview\'s size', (outcome, store.patch(job.key, first)[:4]),
      ((True, ''), (0, 0) + video_layers.render_size(320, 180)))
nothing = cue_kinds.new_video_layer(0, 0.2, layer=5)
session.SUBTITLE.segments.append(nothing)
cue_ids.ensure_ids(session.SUBTITLE.segments)
nothing = session.SUBTITLE.segments[-1]
panel.layer = lambda: nothing
panel.refresh()
check('no effect: an empty pile, and the button that adds one',
      (panel.state_label.isVisible(), len(panel.pile.sections), panel.pile.add_button.isVisible()), (False, 0, True))

print('the lane')
settings(low, {'every': 3})
video_layer_render.forget_states()
box = QRectF(0, 0, 200, 20)
check('out of date: its whole box faint', [(round(clip.width()), opacity) for clip, opacity
                                           in timeline._video_box_passes(box, low)],
      [(204, timeline.UNMADE_OPACITY)])
check('made: its box as ever', timeline._video_box_passes(box, fresh), timeline._PLAIN_BOX_PASS)


class _Making:
    value, glimpse, first, through, end = 0.6, None, 10, 15, 30


real_job_for, real_state = video_layer_render.job_for, video_layer_render.state
video_layer_render.job_for = lambda cue, full=False: _Making()
video_layer_render.state = lambda cue, *args, **kwargs: video_layer_render.MAKING
passes = timeline._video_box_passes(box, low)
video_layer_render.job_for, video_layer_render.state = real_job_for, real_state
check('being made: a progress bar, opaque as far as the work has come (not only the frames finished), faint after',
      [(round(clip.left()), round(clip.right()), opacity) for clip, opacity in passes],
      [(120, 202, timeline.UNMADE_OPACITY), (-2, 120, 1.0)])


def line(state):
    """The colour along the bottom of a box whose render is in `state`."""
    image = QImage(200, 20, QImage.Format_ARGB32)
    image.fill(QColor('#000000'))
    video_layer_render.job_for = lambda cue, full=False: _Making()
    video_layer_render.state = lambda cue, *args, **kwargs: state
    painter = QPainter(image)
    timeline._paint_video_state(painter, box, low)
    painter.end()
    video_layer_render.job_for, video_layer_render.state = real_job_for, real_state
    return image.pixelColor(100, 18).name()


check('no line along it, being made or not, but when it failed',
      [line(state) for state in (video_layer_render.MAKING, video_layer_render.OUT_OF_DATE, video_layer_render.FAILED)],
      ['#000000', '#000000', timeline.FAILED_COLOR.name()])

print('Blur, Subtitld\'s own')
from subtitld.modules import video_layer_blur  # noqa: E402
blur = video_layer_effects.get(video_layer_builtin.BLUR)
check('offered, reads the picture, works on the selection', (blur.name, blur.builtin, blur.reads_picture,
                                                            blur.selection, [f['key'] for f in blur.settings]),
      ('Blur', True, True, True, ['kind', 'strength', 'feather']))
check('its settings, clamped', video_layer_effects.options(blur, {'kind': 'odd', 'area': 'odd', 'strength': 999,
                                                                  'feather': -1}),
      {'kind': 'blur', 'strength': 200.0, 'feather': 0.0})
for job in list(video_layer_render._jobs.values()):
    job.cancel()
wait(lambda: not video_layer_render._jobs)
blurred = cue_kinds.new_video_layer(0.0, 2.0, layer=8, effect=video_layer_builtin.BLUR, region=region)
session.SUBTITLE.segments = cue_ids.ensure_ids([blurred])
blurred = session.SUBTITLE.segments[0]
settings(blurred, {'strength': 60})
started = time.time()
outcome, job = made(blurred)
took = time.time() - started
check('made', outcome, (True, ''))
print(f'  (50 frames at the preview\'s size in {took:.2f} s)')
width, height = video_layers.render_size(320, 180)
inside = region_pixels = video_layer_render.region_pixels(region, width, height)
x, y, w, h, codec, data = store.patch(job.key, 10)
check('a patch over the selection and a margin, a WebP where FFmpeg writes one',
      (x <= inside[0], y <= inside[1], x + w >= inside[0] + inside[2], codec),
      (True, True, True, 'webp' if video_layer_blur.webp_encoder() else 'png'))
image = QImage.fromData(data, codec.upper()).convertToFormat(QImage.Format_ARGB32)
middle = image.pixelColor(inside[0] - x + inside[2] // 2, inside[1] - y + inside[3] // 2)
corner = image.pixelColor(0, 0)
check('solid inside, see-through outside', (middle.alpha(), corner.alpha()), (255, 0))
source = original(10, (x, y, w, h))
def roughness(pixels, width_, height_):
    """How much it changes from one pixel to the next, a slope taken out (second differences)."""
    def at(row, col, channel):
        return pixels[(row * width_ + col) * 4 + channel]
    return sum(abs(at(row, col - 1, channel) - 2 * at(row, col, channel) + at(row, col + 1, channel))
               for row in range(height_ // 3, 2 * height_ // 3) for col in range(width_ // 3, 2 * width_ // 3)
               for channel in range(3))
rgba = image.convertToFormat(QImage.Format_RGBA8888)
check('smoother than the picture there', roughness(bytes(rgba.constBits())[:w * h * 4], w, h) < roughness(source, w, h) / 2,
      True)
settings(blurred, {'kind': 'pixelate', 'strength': 40, 'feather': 0})
outcome, job = made(blurred)
x, y, w, h, codec, data = store.patch(job.key, 10)
image = QImage.fromData(data, codec.upper()).convertToFormat(QImage.Format_ARGB32)
cx, cy = inside[0] - x + inside[2] // 2, inside[1] - y + inside[3] // 2
check('pixelated: squares of one colour', image.pixelColor(cx, cy) == image.pixelColor(cx + 1, cy), True)
print('Blur over the video and the layers below')
for job in list(video_layer_render._jobs.values()):
    job.cancel()
wait(lambda: not video_layer_render._jobs)
under = cue_kinds.new_video_layer(0.0, 2.0, layer=1, effect='mock-patch/invert',
                                  region={'x': .1, 'y': .1, 'w': .2, 'h': .2})
# A setting an earlier Blur had ('area') changes nothing.
over = cue_kinds.new_video_layer(0.0, 2.0, layer=2, effect=video_layer_builtin.BLUR,
                                 settings={'area': 'below', 'strength': 20, 'feather': 0})
session.SUBTITLE.segments = cue_ids.ensure_ids([over])
over = session.SUBTITLE.segments[0]


def blurred_picture():
    """(rect, its picture) of the Blur at frame 10, made now."""
    outcome, job = made(over)
    check('made', outcome, (True, ''))
    x, y, w, h, codec, data = store.patch(job.key, 10)
    return (x, y, w, h), QImage.fromData(data, codec.upper()).convertToFormat(QImage.Format_ARGB32)


def difference(first, second, box):
    x, y, w, h = box
    total = 0
    for row in range(y + h // 4, y + 3 * h // 4, 3):
        for col in range(x + w // 4, x + 3 * w // 4, 3):
            a, b = first.pixelColor(col, row), second.pixelColor(col, row)
            total = max(total, abs(a.red() - b.red()), abs(a.green() - b.green()), abs(a.blue() - b.blue()))
    return total


rect, alone = blurred_picture()
check('nothing below: the whole video', (rect, alone.pixelColor(width - 2, height - 2).alpha()),
      ((0, 0, width, height), 255))
session.SUBTITLE.segments = cue_ids.ensure_ids([under, over])
under, over = session.SUBTITLE.segments
video_layer_render.forget_states()
check('the layer below made first', made(under)[0], (True, ''))
rect, both = blurred_picture()
inside = video_layer_render.region_pixels(under['region'], width, height)
away = video_layer_render.region_pixels({'x': .6, 'y': .6, 'w': .2, 'h': .2}, width, height)
check('a layer below: still the whole video', (rect, both.pixelColor(width - 2, height - 2).alpha()),
      ((0, 0, width, height), 255))
check('the layer below is blurred in it, the video elsewhere as it was',
      (difference(alone, both, inside) > 40, difference(alone, both, away) < 12), (True, True))
under['region'] = {'x': .6, 'y': .6, 'w': .2, 'h': .2}
video_layer_render.forget_states()
check('the layer below moved: it is out of date too', video_layer_render.state(over), video_layer_render.OUT_OF_DATE)
made(under)
rect, moved_picture = blurred_picture()
check('made again: blurred where it went, not where it was',
      (difference(alone, moved_picture, away) > 40, difference(alone, moved_picture, inside) < 12), (True, True))

check('graph: pixelate scales down and back', 'flags=neighbor' in video_layer_blur.filter_graph(
    {'kind': 'pixelate', 'strength': 20}, 100, 80, 1080), True)

print('the frame on screen first, and a changed layer stopped')
for job in list(video_layer_render._jobs.values()):
    job.cancel()
wait(lambda: not video_layer_render._jobs)
quick = cue_kinds.new_video_layer(1.2, 2.0, layer=7, effect='mock-patch/invert', region=region)
session.SUBTITLE.segments = cue_ids.ensure_ids([quick])
quick = session.SUBTITLE.segments[0]
session.SUBTITLE.position = 1.6
video_layer_render.forget_states()
auto = video_layer_render.Automatic()
job = auto.tick()
check('the playhead inside it: a glimpse of that frame first', (job.glimpse, job.first, job.end), (40, 40, 41))
wait(lambda: not video_layer_render._jobs)
glimpse = video_layer_render.glimpse_key(job.base_key, 40)
check('the glimpse made, the layer not yet', (store.ready(glimpse), video_layer_render.state(quick)),
      (True, video_layer_render.NOT_MADE))
job = auto.tick()
check('then the whole layer', (job.glimpse, job.first, job.end), (None, 30, 50))
wait(lambda: not video_layer_render._jobs)
check('made: its glimpses go', (store.ready(job.key), store.ready(glimpse)), (True, False))
settings(quick, {'slow': True})
video_layer_render.forget_states()
slow = auto.tick()
check('changed: a glimpse of it is being made', slow.glimpse, 40)
quick['region'] = {'x': .3, 'y': .3, 'w': .25, 'h': .25}
video_layer_render.forget_states()
auto.tick()
check('moved meanwhile: that one stopped at once', wait(lambda: slow.done, 10), True)
settings(quick, {'slow': False})
video_layer_render.forget_states()
wait(lambda: not video_layer_render._jobs)
job = auto.tick()
check('the next one: as it is now', (job.glimpse, job.base_key == video_layers.render_key(
    quick, session.SUBTITLE.segments, fingerprint, 25.0)), (40, True))
wait(lambda: not video_layer_render._jobs)
session.SUBTITLE.position = 0.0
video_layer_render.forget_states()
job = auto.tick()
check('the playhead outside it: the whole layer', job.glimpse, None)
wait(lambda: not video_layer_render._jobs)

print('a selection dragged: the frame on screen made as it rests')
from subtitld.interface import video_layer_region  # noqa: E402
session.SUBTITLE.position = 1.6
moved = {'x': .2, 'y': .2, 'w': .3, 'h': .3}
key = video_layer_render.draft(quick, moved, 1.6)
check('a draft of that frame, the layer untouched', (key.endswith('~40'), bool(video_layer_render._drafts),
                                                    quick['region'] != moved), (True, True, True))
check('asked again for the same place: the same one', video_layer_render.draft(quick, moved, 1.6), key)
wait(lambda: not video_layer_render._drafts)
check('made under the key the layer will have', store.ready(key), True)
video_layer_region.set_region(quick, moved, 1.6)
video_layer_render.forget_states()
check('let go there: its glimpse is the one the layer needs', video_layer_render.glimpse_key(
    video_layers.render_key(quick, session.SUBTITLE.segments, fingerprint, 25.0), 40), key)
job = auto.tick()
check('so the whole layer is made next', job.glimpse, None)
wait(lambda: not video_layer_render._jobs)
settings(quick, {'slow': True})
video_layer_render.forget_states()
first = video_layer_render.draft(quick, {'x': .1, 'y': .1, 'w': .3, 'h': .3}, 1.6)
drafting = video_layer_render._drafts[quick['id']]
second = video_layer_render.draft(quick, {'x': .15, 'y': .1, 'w': .3, 'h': .3}, 1.6)
check('dragged on: the draft for the old place stopped', (first != second, wait(lambda: drafting.done, 10),
                                                          store.ready(first)), (True, True, False))
quick['region'] = {'x': .5, 'y': .5, 'w': .3, 'h': .3}
video_layer_render.forget_states()
job = auto.tick()
check('let go somewhere else: the draft stopped, a glimpse there',
      (wait(lambda: not video_layer_render._drafts, 10), job.glimpse if job else None), (True, 40))
check('a stopped draft did not fail', second in video_layer_render._failed, False)
for job in list(video_layer_render._jobs.values()):
    job.cancel()
wait(lambda: not video_layer_render._jobs)
# A draft the next one replaces is in no list: nothing here holds it either, as in the app.
ended = []
video_layer_render.draft(quick, {'x': .2, 'y': .1, 'w': .3, 'h': .3}, 1.6)
video_layer_render._drafts[quick['id']].finished.connect(lambda made, message: ended.append(made))
video_layer_render.draft(quick, {'x': .25, 'y': .1, 'w': .3, 'h': .3}, 1.6)
check('a draft replaced, held by nothing but its own thread: it still ends on the GUI thread',
      (wait(lambda: bool(ended), 10), ended), (True, [False]))
video_layer_render.stop_draft(quick)
check('every job let go of once it has ended', (wait(lambda: not video_layer_render._drafts, 10),
                                                wait(lambda: not video_layer_render._alive, 10)), (True, True))
# Dragged about as a hand does it: each draft replaced a moment after it starts.
for step in range(60):
    video_layer_render.draft(quick, {'x': round(.05 + .01 * step, 2), 'y': .1, 'w': .3, 'h': .3}, 1.6)
    wait(lambda: False, 0.01 * (step % 4))
video_layer_render.stop_draft(quick)
check('dragged about, sixty drafts one over the other: all ended, none left',
      (wait(lambda: not video_layer_render._drafts, 20), wait(lambda: not video_layer_render._alive, 20)), (True, True))
settings(quick, {'slow': False})

get_manager().shutdown_all()
print()
print('FAILED: ' + ', '.join(fails) if fails else 'ALL PASS')
sys.exit(1 if fails else 0)
