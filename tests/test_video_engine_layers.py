"""The video engine's whole frames (VIDEO_ENGINE_PLAN.md, M2): no frame of
the preview is shown with a video layer missing.

A real clip through the real preview on the engine, with three video
layers over it, each of a kind the preview draws another way: one drawn
from its render in the store (a patch a frame, each a colour of its own, so
a frame with its neighbour's patch is told apart), one drawn live (an
Image), and one a Video element that loops (each of its frames a colour of
its own too). Every frame the engine puts out while it plays is looked at:
inside a layer's time its picture is there and is that very frame's;
outside it, it is not.

Then the store is made slow on purpose (reads that wait for a gate): the
picture holds its last whole frame, the clock goes on, and the frames that
were not there in time are counted. A layer that never comes is given up
on after the limit, and counted. Paused, a change to a layer is on the
frame out without a seek.

Also here: the library's blend against Qt's own painting, and a Video
element's frames by the engine's decoder against the `ffmpeg` program's.

Skipped without the library (packaging/video-engine/build.sh) or FFmpeg.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import base64, os, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['SUBTITLD_VIDEO_ENGINE'] = '1'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtCore import QBuffer, QByteArray, QEventLoop, QIODevice, QRectF, QTimer
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication
from PySide6.QtMultimedia import QMediaPlayer
app = QApplication([])
from subtitld.modules import (audioengine, cue_ids, cue_kinds, session, video_layer_builtin as builtin,
                              video_layer_chain, video_layer_media, video_layer_render, video_layer_store,
                              video_layers)
from subtitld.modules.segment import Subtitle
from subtitld.modules.video_engine import library

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def near(name, got, want, by):
    ok = got is not None and abs(got - want) <= by
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r} ± {by})'))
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
if not ffmpeg or library.load() is None:
    print(f'  [SKIP] {"FFmpeg is not installed" if not ffmpeg else library.error()}')
    done()
print('the library:', library.version())

# --------------------------------------------------------------------------- #
print('one picture over another, without Qt')


def noise(width, height, seed, clear=False):
    """A picture in blocks of 6 pixels, each a colour of its own,
    premultiplied; `clear`: see-through in places."""
    image = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
    value, blocks = seed, {}
    for y in range(height):
        for x in range(width):
            block = (x // 6, y // 6)
            if block not in blocks:
                value = (value * 1103515245 + 12345) & 0x7FFFFFFF
                alpha = (0, 64, 128, 255)[(value >> 25) & 3] if clear else 255
                blocks[block] = QColor((value >> 16) & 255, (value >> 8) & 255, value & 255, alpha)
            image.setPixelColor(x, y, blocks[block])
    return image


under = noise(160, 90, 7).convertToFormat(QImage.Format_RGB32)
over = noise(60, 36, 99, clear=True)


def blended(x, y, w, h):
    mine = under.copy()
    library.blend(library.pixels(mine), 160, 90, mine.bytesPerLine(), library.pixels(over), over.width(), over.height(),
                  over.bytesPerLine(), x, y, w, h)
    qt = under.copy()
    painter = QPainter(qt)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    painter.drawImage(QRectF(x, y, w, h), over)
    painter.end()
    worst, total, count = 0, 0, 0
    # Inside the rectangle, clear of its edge, where Qt's sampling and ours agree.
    for py in range(max(0, int(y) + 2), min(90, int(y + h) - 2)):
        for px in range(max(0, int(x) + 2), min(160, int(x + w) - 2)):
            a, b = QColor(mine.pixel(px, py)), QColor(qt.pixel(px, py))
            off = max(abs(a.red() - b.red()), abs(a.green() - b.green()), abs(a.blue() - b.blue()))
            worst, total, count = max(worst, off), total + off, count + 1
    outside = all(mine.pixel(px, py) == under.pixel(px, py) for px, py in ((0, 0), (159, 89), (159, 0), (0, 89)))
    return worst, total / max(1, count), outside


worst, mean, outside = blended(20, 10, 60, 36)
check('at its own size: as Qt paints it, to a level', (worst <= 1, outside), (True, True))
worst, mean, outside = blended(20.0, 10.0, 120.0, 72.0)
check('twice its size: as Qt paints it, nearly', (mean < 2.0, outside), (True, True))
worst, mean, outside = blended(10.4, 5.7, 45.5, 27.3)
check('smaller, between pixels: as Qt paints it, nearly', (mean < 3.0, outside), (True, True))
mine = under.copy()
library.blend(library.pixels(mine), 160, 90, mine.bytesPerLine(), library.pixels(over), 60, 36, over.bytesPerLine(),
              -30, -20, 60, 36)
library.blend(library.pixels(mine), 160, 90, mine.bytesPerLine(), library.pixels(over), 60, 36, over.bytesPerLine(),
              130.5, 70.5, 90.0, 54.0)
library.blend(library.pixels(mine), 160, 90, mine.bytesPerLine(), library.pixels(over), 60, 36, over.bytesPerLine(),
              400, 400, 60, 36)
check('partly and wholly off the picture: only what is on it', mine.pixel(80, 45) == under.pixel(80, 45), True)

# --------------------------------------------------------------------------- #


def no_device(**_kwargs):
    raise audioengine.sd.PortAudioError('no device in the test')


audioengine.sd.OutputStream = no_device
RATE = 30.0
folder = Path(tempfile.mkdtemp())
clip = folder / 'clip.mkv'
subprocess.run([ffmpeg, '-nostdin', '-y', '-v', 'error', '-f', 'lavfi', '-i', 'color=c=0x202020:s=320x180:r=30:d=7',
                '-c:v', 'mpeg4', '-g', '150', '-q:v', '5', str(clip)], check=True)
# A Video element: one second, each frame redder than the one before.
element = folder / 'element.mkv'
subprocess.run([ffmpeg, '-nostdin', '-y', '-v', 'error', '-f', 'lavfi', '-i',
                "nullsrc=s=64x36:r=30:d=1,format=rgb24,geq=r='N*8':g=0:b=0", '-c:v', 'ffv1', '-pix_fmt', 'bgr0',
                str(element)], check=True)
# And one at another rate than the project's.
slower = folder / 'slower.mkv'
subprocess.run([ffmpeg, '-nostdin', '-y', '-v', 'error', '-f', 'lavfi', '-i',
                "nullsrc=s=64x36:r=24:d=2,format=rgb24,geq=r='N*5':g=0:b=0", '-c:v', 'ffv1', '-pix_fmt', 'bgr0',
                str(slower)], check=True)

print('a Video element\'s frames: the engine\'s decoder gives the ffmpeg program\'s')
session.CONFIG = {'video_engine': 'on'}
for name, path in (('at the project\'s rate', element), ('at another rate', slower)):
    settings, _why = video_layer_media.probe(str(path))
    count = int(settings['duration'] * RATE)
    by_program = {}
    for index, image in video_layer_media.frames(settings, RATE, 0, count, (64, 36), path=str(path)):
        by_program[index] = QColor(image.pixel(32, 18)).red() if image is not None else None
    reader = video_layer_media.Reader(str(path), settings, RATE, (64, 36))
    by_engine = {}
    for index in range(count):
        wait(5, lambda: reader.frame(index)[1])
        image = reader.frame(index)[0]
        by_engine[index] = QColor(image.pixel(32, 18)).red() if image is not None else None
    check(f'{name}: decoded by the engine', reader.engine, True)
    check(f'{name}: the same frame for each of the project\'s ({count})',
          [index for index in range(count) if by_engine[index] != by_program[index]], [])
    reader.close()
    # Made larger, as a layer's box asks: the same colours still.
    larger = {index: QColor(image.pixel(40, 22)).red()
              for index, image in video_layer_media.frames(settings, RATE, 0, count, (80, 46), path=str(path))}
    reader = video_layer_media.Reader(str(path), settings, RATE, (80, 46))
    off = []
    for index in range(count):
        wait(5, lambda: reader.frame(index)[1])
        if abs(QColor(reader.frame(index)[0].pixel(40, 22)).red() - larger[index]) > 1:
            off.append(index)
    check(f'{name}: and its colours, made larger', off, [])
    reader.close()

# A see-through one (VP9 with alpha, read by libvpx): the engine's frames
# come premultiplied, the program's not; over a picture they are the same.
clear = folder / 'clear.webm'
made = subprocess.run([ffmpeg, '-nostdin', '-y', '-v', 'error', '-f', 'lavfi', '-i',
                       "nullsrc=s=64x36:r=30:d=1,format=rgba,"
                       "geq=r='N*8':g=60:b=20:a='if(lt(X,32),0,if(lt(X,48),128,255))'",
                       '-c:v', 'libvpx-vp9', '-pix_fmt', 'yuva420p', '-auto-alt-ref', '0', str(clear)],
                      capture_output=True)
if made.returncode != 0:
    print('  [SKIP] a see-through file: this ffmpeg has no libvpx-vp9')
else:
    settings, _why = video_layer_media.probe(str(clear))
    check('a see-through file: known as one', bool(settings.get('vp9_alpha')), True)
    by_program = {index: image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
                  for index, image in video_layer_media.frames(settings, RATE, 0, 30, (64, 36), path=str(clear))}
    reader = video_layer_media.Reader(str(clear), settings, RATE, (64, 36))
    off = []
    for index in range(30):
        wait(5, lambda: reader.frame(index)[1])
        image = reader.frame(index)[0].convertToFormat(QImage.Format_ARGB32_Premultiplied)
        for x in (8, 40, 56):       # clear, half, opaque
            a, b = QColor.fromRgba(image.pixel(x, 18)).getRgb(), QColor.fromRgba(by_program[index].pixel(x, 18)).getRgb()
            if max(abs(a[k] - b[k]) for k in range(4)) > 2:
                off.append((index, x, a, b))
    # Without libvpx in the library's FFmpeg the program reads it, as before.
    print(f'  [note] read by {"the engine" if reader.engine else "the ffmpeg program (no libvpx in the library)"}')
    check('a see-through file: the same frames, clear where it is clear', off[:3], [])
    check('a see-through file: its clear half is clear', reader.frame(10)[0].pixelColor(8, 18).alpha(), 0)
    reader.close()

# --------------------------------------------------------------------------- #
print('three layers over a playing video')
session.CONFIG = {'video_engine': 'on', 'playback_speed': 1.0, 'videoplayer': {}}
session.VIDEO = {'filepath': str(clip), 'framerate': RATE, 'duration': 7.0, 'width': 320, 'height': 180}
# 1: drawn from its render, 1 s to 3 s, a box right of the middle.
stored = dict(cue_kinds.new_video_layer(1.0, 3.0, layer=1, effect='a/b'), id='stored')
# 2: an Image, live, 2 s to 4 s, in the top left corner.
picture = builtin.image_settings({'data': base64.b64encode(png(solid('#0000ff', 40, 40))).decode('ascii'),
                                  'name': 'blue.png', 'width': 40, 'height': 40})
image_layer = dict(cue_kinds.new_video_layer(2.0, 4.0, layer=2, region={'x': 0.0, 'y': 0.0, 'w': 0.25, 'h': 0.25}),
                   id='image')
video_layer_chain.set_effects(image_layer, [video_layer_chain.new_entry(builtin.IMAGE, picture)])
# 3: a Video element that loops, 4.5 s to 6.5 s, in the bottom left corner.
looped, _why = video_layer_media.probe(str(element))
looped = dict(looped, loop=True)
video_layer = dict(cue_kinds.new_video_layer(4.5, 6.5, layer=3, region={'x': 0.0, 'y': 0.5, 'w': 0.25, 'h': 0.5}),
                   id='video')
video_layer_chain.set_effects(video_layer, [video_layer_chain.new_entry(builtin.VIDEO, looped)])
session.SUBTITLE = Subtitle(segments=cue_ids.ensure_ids([stored, image_layer, video_layer]))
segments = session.SUBTITLE.segments
stored, image_layer, video_layer = segments

fingerprint = video_layers.media_fingerprint(str(clip))
key = video_layers.render_key(stored, segments, fingerprint, RATE)
store = video_layer_store.for_media(fingerprint)
store.begin(key, 'a/b', RATE, 320, 180, 30, 90)
for frame in range(30, 90):
    # Each frame's patch says which frame it is, in its green.
    store.add(key, frame, (160, 90, 80, 40), png(solid(QColor(255, frame, 0), 80, 40)))
store.finish(key, 'stored')
video_layer_render.forget_states()

# The store's reads can be held at a gate.
gate = threading.Event()
gate.set()
gated = set()
read = type(store).patch


def slow(self, render, frame):
    if frame in gated:
        gate.wait(20)
    return read(self, render, frame)


type(store).patch = slow

from subtitld.interface import preview_panel
from subtitld.modules.video_engine import player as engine_player
player = preview_panel.PlayerWidget()
player.resize(320, 180)
player.show()
media = player._media_player
check('the player is the engine', type(media), engine_player.Player)
player.loadfile(str(clip))
check('opened', wait(5, lambda: media.mediaStatus() == QMediaPlayer.LoadedMedia), True)
check('a first frame', wait(5, lambda: player._last_video_frame is not None), True)
wait(0.6)       # the preview painted: it has said the size it draws at
check('frames the size they are drawn', player._last_video_frame.size().toTuple(), (320, 180))

BASE = (0x20, 0x20, 0x20)


def looked(frame):
    """What a frame out shows where each layer draws: (its number, the
    stored layer's box, the Image's corner, the Video's corner)."""
    image = frame.image
    return (frame.number, QColor(image.pixel(200, 110)).getRgb()[:3], QColor(image.pixel(40, 20)).getRgb()[:3],
            QColor(image.pixel(40, 135)).getRgb()[:3], time.perf_counter())


def is_base(color):
    return all(abs(color[k] - BASE[k]) <= 12 for k in range(3))


def wrong(seen):
    """The frames out that do not show exactly what their layers are."""
    out = []
    for number, box, corner, video, _at in seen:
        if 30 <= number < 90:
            if box != (255, number, 0):
                out.append((number, 'stored', box))
        elif not is_base(box):
            out.append((number, 'stored where it is not', box))
        if 60 <= number < 120:
            if corner != (0, 0, 255):
                out.append((number, 'image', corner))
        elif not is_base(corner):
            out.append((number, 'image where it is not', corner))
        if 135 <= number < 195:
            # The element's frame for this one, as the ffmpeg program gives it: redder by 8 a frame, again each second.
            if abs(video[0] - ((number - 135) % 30) * 8) > 3 or video[1] > 3 or video[2] > 3:
                out.append((number, 'video', video))
        elif not is_base(video):
            out.append((number, 'video where it is not', video))
    return out


seen = []
media.frameChanged.connect(lambda frame: seen.append(looked(frame)))


def play(start, seconds):
    wait(0.6)       # past the scrubber's gap: the seek is not a scrub
    player.seek(start)
    wait(5, lambda: player._last_video_frame.number == int(round(start * RATE)))
    wait(0.6)
    del seen[:]
    before = dict(media.stats())
    started = time.perf_counter()
    player.play()
    wait(seconds)
    player.pause()
    return before, time.perf_counter() - started


before, played = play(0.0, 6.9)
numbers = [item[0] for item in seen]
near('as many frames as the time took', len(numbers), played * RATE, 6)
check('each frame once, in order', numbers == sorted(set(numbers)), True)
skipped = sorted(set(range(numbers[0], numbers[-1] + 1)) - set(numbers)) if numbers else None
print(f'  [note] frames passed over: {skipped}')
check('next to none passed over (a busy machine may pass a few)', skipped is not None and len(skipped) <= 4, True)
check('every frame whole: each layer on it from its first frame to its last, its very frame', wrong(seen), [])
check('the three layers were played through', (numbers[0] <= 1, numbers[-1] >= 195), (True, True))
check('none late', media.stats()['late'] - before['late'], 0)
check('none given up on', media.stats()['gave_up'], 0)

print('a layer that is late: the picture holds, the clock goes on')
gated.update(range(52, 90))        # from 1.73 s on, nothing read...
store_painter = player._video_layer_patches
store_painter.forget(key)
gate.clear()
wait(0.6)
player.seek(1.0)
wait(5, lambda: player._last_video_frame.number == 30)
wait(0.6)
del seen[:]
before = dict(media.stats())
started = time.perf_counter()
player.play()
wait(5, lambda: (session.SUBTITLE.position or 0.0) >= 2.2)
held_at = session.SUBTITLE.position
held = [item[0] for item in seen]
gate.set()                         # ...until the playhead is at 2.2 s
opened = time.perf_counter()
wait(1.0)
player.pause()
check('whole frames until the one that waits', (held[0] <= 31, held[-1]), (True, 51))
check('the clock went on meanwhile', held_at >= 2.2, True)
check('nothing shown without its layer, before or after', wrong(seen), [])
after = [item for item in seen if item[0] > 51]
check('the picture goes on once the layer is here', bool(after) and after[0][0] >= 58, True)      # (a quarter of a second old at most)
near('and at once (ms)', (after[0][4] - opened) * 1000 if after else None, 0, 250)
counts = media.stats()
check('the frames that were not there in time are counted', counts['late'] - before['late'] >= 10, True)
near('and how long the picture stood (ms)', counts['held_ms'] - before['held_ms'], 470, 200)
check('none given up on', counts['gave_up'], 0)

print('one frame late while playing: passed over, never shown without its layer')
gated.clear()
gated.add(41)
store_painter.forget(key)
gate.clear()
wait(0.6)
player.seek(1.0)
wait(5, lambda: player._last_video_frame.number == 30)
wait(0.6)
del seen[:]
before = dict(media.stats())
player.play()
wait(1.0)
player.pause()
numbers = [item[0] for item in seen]
check('the frames around it shown, it not', (40 in numbers, 41 in numbers, 42 in numbers), (True, False, True))
check('nothing shown without its layer', wrong(seen), [])
check('counted late, once', media.stats()['late'] - before['late'], 1)

print('paused on a frame whose layer never comes: given up on after the limit, and counted')
engine_player.HOLD_LIMIT = 0.5
wait(0.6)
player.seek(41.5 / RATE)
wait(0.25)
check('the frame before stays meanwhile', player._last_video_frame.number != 41, True)
check('then it is shown', wait(3, lambda: player._last_video_frame.number == 41), True)
check('without the layer', is_base(looked(player._last_video_frame)[1]), True)
check('counted', media.stats()['gave_up'], 1)
gate.set()
check('the layer comes after all: it is on the frame',
      wait(3, lambda: looked(player._last_video_frame)[:2] == (41, (255, 41, 0))), True)
engine_player.HOLD_LIMIT = 3.0
gated.clear()
wait(0.3)

print('paused: the frame of the place, whole, and a layer changed on it without a seek')
wait(0.6)
player.seek(2.5)
check('the frame there', wait(5, lambda: player._last_video_frame.number == 75), True)
frame = player._last_video_frame
check('both layers on it', looked(frame)[1:3], ((255, 75, 0), (0, 0, 255)))
wait(0.6)
player.frameStep(1)
check('a frame on, whole', wait(5, lambda: looked(player._last_video_frame)[:3] == (76, (255, 76, 0), (0, 0, 255))),
      True)
image_layer['region'] = {'x': 0.75, 'y': 0.0, 'w': 0.25, 'h': 0.25}
player._graphics_video_item.update()        # as anything that changes a layer has the preview painted again
check('the Image moved: gone from where it was, there where it is',
      wait(5, lambda: is_base(looked(player._last_video_frame)[2])
           and QColor(player._last_video_frame.image.pixel(280, 20)).getRgb()[:3] == (0, 0, 255)), True)
check('on the same frame', player._last_video_frame.number, 76)
segments.remove(image_layer)
for callback in list(session._document_change_callbacks):
    callback()
check('the layer deleted: off the frame',
      wait(5, lambda: QColor(player._last_video_frame.image.pixel(280, 20)).getRgb()[:3] != (0, 0, 255)), True)
check('the other still on it', looked(player._last_video_frame)[1], (255, 76, 0))
grab = player.grab().toImage()
check('and on screen', QColor(grab.pixel(200, 110)).getRgb()[:3], (255, 76, 0))

print('a layer that starts between two frames: on the frames its render has')
# 6.61 s is frame 198.3: its render starts on frame 198, whose own time (6.6 s) is before the layer's.
between = dict(cue_kinds.new_video_layer(6.61, 6.9, layer=4, region={'x': 0.5, 'y': 0.5, 'w': 0.25, 'h': 0.25}),
               id='between')
video_layer_chain.set_effects(between, [video_layer_chain.new_entry(builtin.IMAGE, picture)])
segments.append(between)
cue_ids.ensure_ids(segments)
for callback in list(session._document_change_callbacks):
    callback()
check('its render\'s first frame', video_layers.frame_range(between, RATE)[0], 198)
wait(0.6)
player.seek(198.5 / RATE)
check('on that frame', wait(5, lambda: (player._last_video_frame.number,
                                        QColor(player._last_video_frame.image.pixel(200, 112)).getRgb()[:3])
                           == (198, (0, 0, 255))), True)
wait(0.6)
player.frameBackStep()
check('not on the one before', wait(5, lambda: player._last_video_frame.number == 197)
      and is_base(QColor(player._last_video_frame.image.pixel(200, 112)).getRgb()[:3]), True)

print('a patch that is read while it is looked for')
missed = 0
for _round in range(150):
    store_painter.forget(key)
    for _pass in range(3):
        for number in range(30, 90):
            plan = store_painter.plan(number, shown=(320, 180))
            if not plan.pending and not plan.items:
                missed += 1
check('never taken for a frame with none (27,000 looks)', missed, 0)

print('closing')
type(store).patch = read
player.unload()
media.close()
done()
