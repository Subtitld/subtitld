"""The video engine's scene: what is laid over each frame is worked out on
the engine's own threads, and Subtitld's own effects on the frame itself.

A real clip (stripes, so a blur shows) through the real preview on the
engine.

First with a scene made here, to see the engine's side alone: it is asked
for each frame's layers on the engine's threads (the planner's for the
frames ahead, the compositor's for one it has to have now), never on the
window's; once for a frame while the scene is the same, whichever thread
asks; again when another is handed over, and the frame made again only if
its layers are others. A layer on its way holds the frame; one that never
comes is given up on.

Then with the preview's own (interface.video_layer_patches): a Blur layer
is on the frame with no render of it made, and none started; a setting
tried, the selection dragged with the mouse, a fade and a mask each show
on the next frame made; a layer drawn from its render fades and shows
through its mask as the engine's library lays it. Playing, every frame of
the layer's time has it.

And once more as another process on QMediaPlayer (`--legacy`): there the
Blur is a render like any other, started by the automatic maker, and a
layer's fade and mask are drawn into its patch as before.

Skipped without the library (packaging/video-engine/build.sh) or FFmpeg.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path
LEGACY = '--legacy' in sys.argv
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['SUBTITLD_VIDEO_ENGINE'] = '0' if LEGACY else '1'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtCore import QBuffer, QByteArray, QEvent, QEventLoop, QIODevice, QPointF, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QMouseEvent
from PySide6.QtWidgets import QApplication
from PySide6.QtMultimedia import QMediaPlayer
app = QApplication([])
from subtitld.modules import (appearance, audioengine, cue_ids, cue_kinds, session, video_layer_builtin as builtin,
                              video_layer_chain, video_layer_render, video_layer_store, video_layers)
from subtitld.modules.segment import Subtitle
from subtitld.modules.video_engine import compositor as composing
from subtitld.modules.video_engine import library

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def wait(seconds, until=lambda: False):
    deadline = time.monotonic() + seconds
    loop = QEventLoop()
    while time.monotonic() < deadline and not until():
        QTimer.singleShot(5, loop.quit)
        loop.exec()
    return until()


def done():
    print()
    print('ALL PASS' if not fails else f'{len(fails)} FAILED: {fails}')
    sys.stdout.flush()
    os._exit(1 if fails else 0)


def png(image):
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    image.save(buffer, 'PNG')
    return bytes(data)


def solid(color, width, height):
    image = QImage(width, height, QImage.Format_ARGB32)
    image.fill(QColor(color))
    return image


ffmpeg = shutil.which('ffmpeg')
if not ffmpeg or library.load() is None or not library.on_frame():
    print(f'  [SKIP] {"FFmpeg is not installed" if not ffmpeg else library.error() or "an older library"}')
    done()


def no_device(**_kwargs):
    raise audioengine.sd.PortAudioError('no device in the test')


audioengine.sd.OutputStream = no_device
RATE = 30.0
W, H = 320, 180
folder = Path(tempfile.mkdtemp())
clip = folder / 'clip.mkv'
# Stripes four pixels wide, dark and bright: flat grey once blurred.
subprocess.run([ffmpeg, '-nostdin', '-y', '-v', 'error', '-f', 'lavfi', '-i',
                f"nullsrc=s={W}x{H}:r=30:d=8,format=gray,geq=lum='if(mod(floor(X/4),2),235,16)'",
                '-c:v', 'ffv1', '-pix_fmt', 'yuv420p', str(clip)], check=True)

session.CONFIG = {'video_engine': 'off' if LEGACY else 'on', 'playback_speed': 1.0, 'videoplayer': {}}
session.VIDEO = {'filepath': str(clip), 'framerate': RATE, 'duration': 8.0, 'width': W, 'height': H}

CENTRE = {'x': 0.25, 'y': 0.25, 'w': 0.5, 'h': 0.5}        # pixels 80..240 by 45..135
# A Blur, 0.5 s to 3 s, over the middle of the picture: strong enough to leave no stripe.
blur = dict(cue_kinds.new_video_layer(0.5, 3.0, layer=1, region=dict(CENTRE)), id='blur')
video_layer_chain.set_effects(blur, [video_layer_chain.new_entry(builtin.BLUR, {'kind': 'blur', 'strength': 48,
                                                                               'feather': 0})])
# Another, 4 s to 5 s, through a mask: a rectangle of pixels 128..192 by 54..126.
blur_masked = dict(cue_kinds.new_video_layer(4.0, 5.0, layer=1, region=dict(CENTRE)), id='blur-masked')
video_layer_chain.set_effects(blur_masked, [video_layer_chain.new_entry(builtin.BLUR, {'kind': 'blur', 'strength': 48,
                                                                                      'feather': 0})])
blur_masked['mask'] = {'id': 'mask', 'invert': False, 'feather': 0}
mask = dict(cue_kinds.new_video_layer(4.0, 5.0, layer=2, region={'x': 0.4, 'y': 0.3, 'w': 0.2, 'h': 0.4}),
            id='mask', role=cue_kinds.MASK_ROLE, mask_shape='rect')
# A layer drawn from its render, 6 s to 7 s: a red box of pixels 160..240 by
# 90..130, through a mask over its left half (pixels 160..200).
stored = dict(cue_kinds.new_video_layer(6.0, 7.0, layer=1, effect='a/b'), id='stored')
stored['mask'] = {'id': 'mask-stored', 'invert': False, 'feather': 0}
mask_stored = dict(cue_kinds.new_video_layer(6.0, 7.0, layer=2, region={'x': 0.5, 'y': 0.4, 'w': 0.125, 'h': 0.4}),
                   id='mask-stored', role=cue_kinds.MASK_ROLE, mask_shape='rect')
session.SUBTITLE = Subtitle(segments=cue_ids.ensure_ids([blur, blur_masked, mask, stored, mask_stored]))
segments = session.SUBTITLE.segments
blur, blur_masked, mask, stored, mask_stored = segments

fingerprint = video_layers.media_fingerprint(str(clip))
key = video_layers.render_key(stored, segments, fingerprint, RATE)
store = video_layer_store.for_media(fingerprint)
store.begin(key, 'a/b', RATE, W, H, 180, 210)
for frame in range(180, 210):
    store.add(key, frame, (160, 90, 80, 40), png(solid('#ff0000', 80, 40)))
store.finish(key, 'stored')
video_layer_render.forget_states()

from subtitld.interface import preview_panel
player = preview_panel.PlayerWidget()
player.resize(W, H)
player.show()
painter = player._video_layer_patches


def rgb(image, x, y):
    return QColor(image.pixel(x, y)).getRgb()[:3]


def close(color, want, by=10):
    return all(abs(color[k] - want[k]) <= by for k in range(3))


# --------------------------------------------------------------------------- #
if LEGACY:
    print('on QMediaPlayer: Blur is a render like any other')
    check('the player is not the engine', player._engine, False)
    check('the fingerprint comes', wait(10, lambda: bool(painter.render_keys())), True)
    check('not drawn on the frame', (builtin.frame_drawn(blur), builtin.on_frame(blur)), (True, False))
    check('its lane says it is not made', (video_layer_render.shown_state(blur), video_layer_render.state(blur)),
          (video_layer_render.NOT_MADE, video_layer_render.NOT_MADE))
    plan = painter.plan(30, shown=(W, H))
    check('nothing worked out on the frame for it',
          [item for item in plan.items if isinstance(item, (composing.Effect, composing.Layer))], [])
    check('nothing of it to draw yet', painter.layers(1.0, shown=(W, H)), [])
    job = video_layer_render.automatic.tick()
    check('the automatic maker starts its render', (isinstance(job, video_layer_render.Job),
                                                    video_layer_render.making()), (True, frozenset({'blur'})))
    if isinstance(job, video_layer_render.Job):
        job.cancel()
        check('and it stops when told', wait(20, lambda: not video_layer_render.making()), True)

    print('on QMediaPlayer: a fade and a mask are drawn into the patch')
    stored[appearance.OPACITY] = 0.5
    found = []

    def drawn():
        del found[:]
        found.extend(painter.layers(6.5, shown=(W, H)))
        return bool(found)

    check('the layer\'s patch comes', wait(10, drawn), True)
    if found:
        area, image = found[0]
        at = lambda x, y: QColor.fromRgba(image.convertToFormat(QImage.Format_ARGB32).pixel(
            int(x - area.x() * W), int(y - area.y() * H)))
        check('half of it shows inside the mask', abs(at(180, 110).alpha() - 128) <= 3, True)
        check('none of it outside the mask', at(220, 110).alpha() if area.x() * W + image.width() > 220 else 0, 0)
    done()

# --------------------------------------------------------------------------- #
from subtitld.modules.video_engine import player as engine_player
media = player._media_player
check('the player is the engine', type(media), engine_player.Player)
player.loadfile(str(clip))
check('opened', wait(5, lambda: media.mediaStatus() == QMediaPlayer.LoadedMedia), True)
check('a first frame', wait(5, lambda: player._last_video_frame is not None), True)
wait(0.6)       # the preview painted: it has said the size it draws at
check('frames the size they are drawn', player._last_video_frame.size().toTuple(), (W, H))
first = player._last_video_frame.image
DARK, BRIGHT = rgb(first, 2, 90), rgb(first, 6, 90)
MEAN = tuple((DARK[k] + BRIGHT[k]) // 2 for k in range(3))
print(f'  [note] the stripes: {DARK} and {BRIGHT}')
check('stripes, dark and bright', (DARK[0] < 40, BRIGHT[0] > 215), (True, True))


def out():
    return player._last_video_frame


def go(number):
    """Paused on frame `number` (sought by its middle: its start may fall
    a hair before it)."""
    wait(0.6)       # past the scrubber's gap: the seek is not a scrub
    player.seek((number + 0.5) / RATE)
    return wait(5, lambda: out().number == number)


def stripes(image, x, y):
    """Whether the stripes are as the video has them around (x, y): x on a dark one."""
    return close(rgb(image, x, y), DARK, 14) and close(rgb(image, x + 4, y), BRIGHT, 14)


def flat(image, x, y, want=None):
    want = MEAN if want is None else want
    return close(rgb(image, x, y), want, 12) and close(rgb(image, x + 4, y), want, 12)


# --------------------------------------------------------------------------- #
print('a scene handed to the engine: asked on its thread, not the window\'s')
calls, prepared = [], []


class Plan:
    def __init__(self, items, pending, key):
        self.items, self.pending, self.key = items, pending, key


class Made:
    """A scene: a box of `color` on every frame, in the middle of the picture."""

    def __init__(self, color):
        self.color, self.waiting = color, set()

    def plan(self, number, playing=False, size=None):
        calls.append((threading.current_thread().name, number, self.color))
        asked_at.setdefault(number, []).append(time.perf_counter())
        if number in self.waiting:
            return Plan((), True, ('waiting',))
        return Plan(((0.5, 0.5, 0.25, 0.25, solid(self.color, 8, 8)),), False, (self.color,))

    def prepare(self, number):
        prepared.append(threading.current_thread().name)


# The engine's own threads: the one that makes frames, and the one that
# asks for the layers of the frames ahead.
ENGINE = {'video-engine-compositor', 'video-engine-planner'}
asked_at = {}                       # frame number -> when its layers were asked for
current = {'scene': Made('#00ff00')}
media.scene = lambda: current['scene']
media.changed()
go(30)
check('its layer is on the frame', wait(3, lambda: rgb(out().image, 200, 110) == (0, 255, 0)), True)
check('asked on the engine\'s threads, never the window\'s', {name for name, _number, _color in calls} <= ENGINE, True)
wait(0.3)
asked = len(calls)
made = media.stats()['made']
for _again in range(20):
    media.check()
    wait(0.01)
wait(0.2)
check('the same scene: no frame asked about again', len(calls) - asked, 0)
check('and none made again', media.stats()['made'] - made, 0)
current['scene'] = Made('#00ff00')
media.changed()
wait(0.3)
check('another scene with the same layers: asked again', len(calls) > asked, True)
check('but no frame made again', media.stats()['made'] - made, 0)
current['scene'] = Made('#0000ff')
started = time.perf_counter()
media.changed()
check('another scene with other layers: on the frame', wait(3, lambda: rgb(out().image, 200, 110) == (0, 0, 255)),
      True)
took = (time.perf_counter() - started) * 1000
print(f'  [note] a change was on the frame out in {took:.0f} ms')
check('within a moment', took < 300, True)
check('still asked on the engine\'s threads alone', {name for name, _number, _color in calls} <= ENGINE, True)

print('a layer on its way: the frame waits; one that never comes is given up on')
engine_player.HOLD_LIMIT = 0.6
current['scene'].waiting.add(60)
check('ten frames before it', go(50), True)
wait(0.6)
player.seek(60.5 / RATE)
wait(0.25)
check('the frame before stays meanwhile', out().number, 50)
check('then it is shown, without the layer', wait(3, lambda: out().number == 60) and stripes(out().image, 200, 110),
      True)
check('counted', media.stats()['gave_up'], 1)
current['scene'].waiting.clear()
media.poke()
check('the layer comes after all: it is on the frame', wait(3, lambda: rgb(out().image, 200, 110) == (0, 0, 255)),
      True)
engine_player.HOLD_LIMIT = 3.0
current['scene'].waiting.add(75)
check('five frames before the next', go(70), True)
wait(0.6)
player.seek(75.5 / RATE)
wait(0.3)
check('a frame waiting for its layer is not shown', out().number, 70)
current['scene'].waiting.clear()
media.poke()
check('told it came: shown, with it', wait(3, lambda: (out().number, rgb(out().image, 200, 110)) == (75, (0, 0, 255))),
      True)

print('playing a scene: every frame whole, the layers about to start made ready')
seen = []
watch = lambda frame: seen.append((frame.number, rgb(frame.image, 200, 110)))
media.frameChanged.connect(watch)
go(90)
wait(0.6)
del seen[:], calls[:], prepared[:]
asked_at.clear()
before = dict(media.stats())
player.play()
wait(1.5)
player.pause()
wait(0.3)
numbers = [number for number, _color in seen]
check('frames came, each once, in order', (len(numbers) > 30, numbers == sorted(set(numbers))), (True, True))
check('each with its layer', [item for item in seen if item[1] != (0, 0, 255)], [])
check('none late, none given up on', (media.stats()['late'] - before['late'], media.stats()['gave_up']), (0, 1))
check('made ready on the planner\'s thread', sorted(set(prepared)), ['video-engine-planner'])
check('asked on the engine\'s threads alone', {name for name, _number, _color in calls} <= ENGINE, True)
by_planner = sum(1 for name, _number, _color in calls if name == 'video-engine-planner')
print(f'  [note] frames\' layers asked for: {len(calls)}, {by_planner} of them by the planner')
check('the frames ahead asked for by the planner, while the compositor makes frames', by_planner > len(calls) * 0.8, True)
# (A frame's layers are looked at again once they are a second old: that is not the two threads both asking.)
check('each frame asked about once, whichever thread asked',
      sorted(number for number, whens in asked_at.items()
             if any(later - sooner < composing.LOOK_AGAIN * 0.9 for sooner, later in zip(whens, whens[1:]))), [])
media.frameChanged.disconnect(watch)

# --------------------------------------------------------------------------- #
print('the preview\'s own scene: a Blur is on the frame, with no render of it')
threads = set()
plain = painter._plan


def watched(*args, **kwargs):
    threads.add(threading.current_thread().name)
    return plain(*args, **kwargs)


painter._plan = watched
media.scene = player._scene_over
media.changed()
check('the fingerprint comes', wait(10, lambda: bool(painter.render_keys())), True)
check('the keys are the live layers\'', sorted(painter.render_keys()) == sorted(
    id(cue) for cue in segments if id(cue) in painter.render_keys()) and id(stored) in painter.render_keys(), True)
check('drawn on the frame', (builtin.frame_drawn(blur), builtin.on_frame(blur)), (True, True))
check('a mask is not', builtin.on_frame(mask), False)
check('its lane shows it as made, though no render is',
      (video_layer_render.shown_state(blur), video_layer_render.state(blur)),
      (video_layer_render.READY, video_layer_render.NOT_MADE))
check('the automatic maker starts nothing', (video_layer_render.automatic.tick(), video_layer_render.making()),
      (None, frozenset()))
go(30)
check('blurred in the middle', wait(3, lambda: flat(out().image, 160, 90)), True)
check('and as far as its selection goes', (flat(out().image, 88, 52), flat(out().image, 228, 128)), (True, True))
check('the stripes as they were outside it', (stripes(out().image, 16, 90), stripes(out().image, 264, 90),
                                               stripes(out().image, 160, 20), stripes(out().image, 160, 160)),
      (True, True, True, True))
check('worked out on the engine\'s threads alone', threads <= ENGINE, True)
check('the same scene while nothing changes', painter.scene() is painter.scene(), True)
started = time.perf_counter()
for _again in range(2000):
    painter.scene()
each = (time.perf_counter() - started) / 2000 * 1000
print(f'  [note] asking for the scene, nothing changed: {each * 1000:.0f} µs')
check('asking for it costs the window\'s thread next to nothing', each < 1.0, True)
go(6)
check('before its time: the stripes', wait(3, lambda: stripes(out().image, 160, 90)), True)
go(96)
check('after its time: the stripes', wait(3, lambda: stripes(out().image, 160, 90)), True)

print('a setting tried shows on the next frame, and no render starts')
go(30)
wait(3, lambda: flat(out().image, 160, 90))
uid = video_layer_chain.active(blur)[0]['uid']
# Squares six pixels wide, counted from the picture's corner: four bright
# and two dark pixels in one, four dark and two bright in the next but one.
builtin.preview(uid, {'kind': 'pixelate', 'strength': 36, 'feather': 0})
started = time.perf_counter()
painter.changed.emit()
two = tuple((4 * BRIGHT[k] + 2 * DARK[k]) // 6 for k in range(3))
one = tuple((4 * DARK[k] + 2 * BRIGHT[k]) // 6 for k in range(3))
check('squares, as tried', wait(3, lambda: close(rgb(out().image, 158, 90), two) and close(rgb(out().image, 170, 90),
                                                                                         one)), True)
took = (time.perf_counter() - started) * 1000
print(f'  [note] the setting tried was on the frame out in {took:.0f} ms')
check('within a moment', took < 300, True)
check('the layer itself is as it was', video_layer_chain.active(blur)[0]['settings']['kind'], 'blur')
builtin.end_preview(uid)
painter.changed.emit()
check('let go: the blur again', wait(3, lambda: flat(out().image, 160, 90)), True)
check('no render started', (video_layer_render.making(), dict(video_layer_render._drafts)), (frozenset(), {}))

print('its selection dragged with the mouse: where it is dragged, at once')
editor = player._region_editor
session.SUBTITLE.selected = blur
player._graphics_video_item.update()
wait(0.3)


def mouse(kind, x, y, buttons=Qt.LeftButton):
    """A mouse event at (x, y) in 0..1 of the picture."""
    rect = editor.video
    spot = player._graphics_video_item.mapToScene(QPointF(rect.x() + x * rect.width(),
                                                          rect.y() + y * rect.height()))
    point = QPointF(player._graphics_view.mapFromScene(spot))
    button = Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton
    return editor.event(player._graphics_view.viewport(), QMouseEvent(kind, point, point, button, buttons,
                                                                      Qt.NoModifier))


check('taken by its middle', mouse(QEvent.MouseButtonPress, 0.5, 0.5), True)
mouse(QEvent.MouseMove, 0.4, 0.45)
started = time.perf_counter()
mouse(QEvent.MouseMove, 0.25, 0.25)        # its corner at the picture's: pixels 0..160 by 0..90
check('the painter is told where it is', painter.moving is not None and painter.moving[0], 'blur')
check('blurred where it is dragged', wait(3, lambda: flat(out().image, 40, 40) and stripes(out().image, 200, 110)),
      True)
took = (time.perf_counter() - started) * 1000
print(f'  [note] the drag was on the frame out in {took:.0f} ms')
check('within a moment', took < 300, True)
check('the layer is not changed yet', dict(blur['region']), CENTRE)
check('no glimpse asked for, no render started',
      (painter.draft, video_layer_render.making(), dict(video_layer_render._drafts)), (None, frozenset(), {}))
mouse(QEvent.MouseButtonRelease, 0.25, 0.25, buttons=Qt.NoButton)
check('let go: the layer is there (to a pixel of the pointer)',
      [name for name, want in (('x', 0.0), ('y', 0.0), ('w', 0.5), ('h', 0.5))
       if abs(blur['region'][name] - want) > 0.01], [])
check('the painter carries nothing more', painter.moving, None)
wait(0.3)
check('and the picture is as it was dragged', (flat(out().image, 40, 40), stripes(out().image, 200, 110)),
      (True, True))
blur['region'] = dict(CENTRE)
session.SUBTITLE.selected = None
painter.changed.emit()
check('put back', wait(3, lambda: flat(out().image, 160, 90) and stripes(out().image, 16, 20)), True)

print('a fade: as much of the blur as the layer shows')
blur[appearance.OPACITY] = 0.5
painter.changed.emit()
half = (tuple((DARK[k] + MEAN[k]) // 2 for k in range(3)), tuple((BRIGHT[k] + MEAN[k]) // 2 for k in range(3)))
check('half of it', wait(3, lambda: close(rgb(out().image, 160, 90), half[0]) and close(rgb(out().image, 164, 90),
                                                                                        half[1])), True)
blur.pop(appearance.OPACITY)
painter.changed.emit()
check('all of it again', wait(3, lambda: flat(out().image, 160, 90)), True)

print('through a mask: blurred where the mask is')
go(135)
check('inside the mask', wait(3, lambda: flat(out().image, 160, 90)), True)
check('not in the rest of its region', (stripes(out().image, 96, 90), stripes(out().image, 208, 90)), (True, True))
blur_masked['mask'] = {'id': 'mask', 'invert': True, 'feather': 0}
painter.changed.emit()
check('the mask turned inside out: everywhere but there',
      wait(3, lambda: stripes(out().image, 160, 90) and flat(out().image, 96, 90) and flat(out().image, 16, 20)),
      True)
blur_masked['mask'] = {'id': 'mask', 'invert': False, 'feather': 0}
painter.moving = ('mask', video_layer_render.draft_cue(mask, {'x': 0.0, 'y': 0.3, 'w': 0.2, 'h': 0.4}, 4.5))
painter.changed.emit()
check('the mask dragged: blurred where it is dragged',
      wait(3, lambda: flat(out().image, 32, 90) and stripes(out().image, 160, 90)), True)
# Many steps of a drag, several between two looks of the player's: the
# picture is where the last one left it (each step is another object, and
# one let go may give its address to a later one: none is taken for another).
wrong = []
for turn in range(12):
    for step in range(7):
        left = round(0.02 * ((turn * 7 + step) % 30), 3)
        painter.moving = ('mask', video_layer_render.draft_cue(mask, {'x': left, 'y': 0.3, 'w': 0.2, 'h': 0.4}, 4.5))
        painter.changed.emit()
    middle = int((left + 0.1) * W) // 8 * 8          # a dark stripe in the middle of where it is now
    if not wait(2, lambda: flat(out().image, middle, 90)):
        wrong.append((turn, left))
check('dragged in bursts: always where the last step left it', wrong, [])
painter.moving = None
painter.changed.emit()
check('let go where it was: as before', wait(3, lambda: flat(out().image, 160, 90) and stripes(out().image, 32, 90)),
      True)
check('still no render started', (video_layer_render.automatic.tick(), video_layer_render.making()),
      (None, frozenset()))

print('a layer drawn from its render: faded and through its mask by the library')
go(195)
check('its box inside the mask', wait(5, lambda: rgb(out().image, 180, 110) == (255, 0, 0)), True)
check('the stripes where the mask is not', (stripes(out().image, 208, 110), stripes(out().image, 216, 100)),
      (True, True))
stored[appearance.OPACITY] = 0.5
painter.changed.emit()
# (At x = 180 the stripe is a bright one.)
mixed = tuple((BRIGHT[k] + (255, 0, 0)[k]) // 2 for k in range(3))
check('faded: half the box, half the video', wait(3, lambda: close(rgb(out().image, 180, 110), mixed, 6)), True)
check('and still nothing outside the mask', stripes(out().image, 208, 110), True)
plan = painter.scene().plan(195, False, (W, H))
check('laid by the library as it is: no picture drawn for the fade or the mask',
      [(type(item).__name__, round(item.amount, 2), item.mask is not None) for item in plan.items],
      [('Layer', 0.5, True)])
stored.pop(appearance.OPACITY)
painter.changed.emit()
wait(3, lambda: rgb(out().image, 180, 110) == (255, 0, 0))

print('a layer over the Blur that is made from it: then the Blur has a render too')
over = dict(cue_kinds.new_video_layer(1.0, 2.0, layer=2, effect='a/b', region=dict(CENTRE)), id='over')
aside = dict(cue_kinds.new_video_layer(5.0, 6.0, layer=2, effect='a/b', region=dict(CENTRE)), id='aside')
check('laid over it', video_layer_render.laid_over(blur, [blur, over]), True)
check('at another time: not', video_layer_render.laid_over(blur, [blur, aside]), False)
check('nothing over it: not', video_layer_render.laid_over(blur, list(segments)), False)

print('playing through the Blur: on every frame of its time, on none outside')
seen = []
watch = lambda frame: seen.append((frame.number, flat(frame.image, 160, 90), stripes(frame.image, 160, 90),
                                   stripes(frame.image, 16, 90)))
media.frameChanged.connect(watch)
go(0)
wait(0.6)
del seen[:]
threads.clear()
before = dict(media.stats())
player.play()
wait(3.6)
player.pause()
wait(0.3)
numbers = [item[0] for item in seen]
skipped = sorted(set(range(numbers[0], numbers[-1] + 1)) - set(numbers)) if numbers else None
print(f'  [note] frames passed over: {skipped}')
check('played through it', bool(numbers) and numbers[0] <= 2 and numbers[-1] >= 95, True)
check('each frame once, in order', numbers == sorted(set(numbers)), True)
check('next to none passed over (a busy machine may pass a few)', skipped is not None and len(skipped) <= 4, True)
check('blurred on every frame of its time', [item[0] for item in seen if 15 <= item[0] < 90 and not item[1]], [])
check('the stripes on every frame outside it', [item[0] for item in seen if not 15 <= item[0] < 90 and not item[2]],
      [])
check('and beside it all along', [item[0] for item in seen if not item[3]], [])
check('none late, none given up on', (media.stats()['late'] - before['late'], media.stats()['gave_up']), (0, 1))
check('worked out on the engine\'s threads alone', threads <= ENGINE, True)
media.frameChanged.disconnect(watch)

print('on QMediaPlayer, as another process')
ran = subprocess.run([sys.executable, '-u', __file__, '--legacy'], capture_output=True, text=True, timeout=240)
for line in ran.stdout.splitlines():
    print('   ' + line)
check('all of it passes there', (ran.returncode, 'ALL PASS' in ran.stdout), (0, True))

print('closing')
player.close()
wait(0.3)
done()
