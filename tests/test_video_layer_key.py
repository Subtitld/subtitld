"""Remove green screen (modules.video_layer_key), made by the
video engine's library (packaging/video-engine/subtitld_video.c, "the key").

- the settings: cleaned; what they add to a render key, and what they do
  not ('matte'); in a pile, the Video each works on, which is drawn and made
  with it, and the effect itself gone;
- the screen's colour found in a picture, green or blue, none where there
  is none;
- the key: a take whose true transparency is known, of an uneven screen:
  the screen all gone, the subject all kept, a pixel half of each half
  there, its colour with no green left in it, never past its transparency;
  yellow and grey things kept as they are; the matte; a file in each way of
  keeping colour (4:2:0, 4:2:2, 4:4:4, 10 bits, RGB, full range, see-through
  already), odd sizes, one thread or several; made smaller;
- the decoder: another key on a frame that is decoded, with no seek; back
  to none;
- the renders against the preview's readers, with the engine as the
  preview's player and without; a Qt animation; looping;
- a reader taking its layer's next key, and two layers of one file with a
  key each keeping theirs;
- no library: said, not the screen shown in an export.

Skipped without the library (packaging/video-engine/build.sh).

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import numpy as np  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
app = QApplication([])
from subtitld.modules import cue_kinds, session, video_layer_builtin as builtin, video_layer_chain, \
    video_layer_key, video_layer_media as media  # noqa: E402
from subtitld.modules.video_engine import library  # noqa: E402

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def most(name, got, limit):
    got = round(float(got), 4)
    ok = got <= limit
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want at most {limit!r})'))
    if not ok:
        fails.append(name)


def wait(condition, seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.005)
    return False


print('the settings')
check('cleaned', video_layer_key.clean({'color': '#00FF00', 'strength': 300, 'softness': 'x', 'spill': -1}),
      {'color': '#00ff00', 'strength': 100.0, 'softness': 80.0, 'spill': 0.0})
check('a colour that is none', video_layer_key.clean({'color': 'green'})['color'], video_layer_key.DEFAULTS['color'])
check('none', video_layer_key.clean(None), None)
check('a Video without one has none written', 'key' in media.video_settings({'path': 'a.mp4'}), False)
check('one with it keeps it', media.video_settings({'key': {'color': '#123456'}})['key']['color'], '#123456')
on = {'fingerprint': 'f', 'path': '/a', 'key': {'color': '#00ff00'}}
other = {'fingerprint': 'f', 'path': '/b', 'key': {'color': '#00ff00', 'strength': 60}}
light = [repr(builtin.light(builtin.VIDEO, settings, key=True)) for settings in (on, other)]
check('its settings are in the render key', light[0] != light[1], True)
check('looking at the matte changes no render key',
      repr(builtin.light(builtin.VIDEO, dict(on, key=dict(on['key'], matte=True)), key=True)), light[0])



def pile(*entries):
    layer = cue_kinds.new_video_layer(0.0, 1.0, layer=1)
    layer['effects'] = [{'uid': uid, 'id': effect, 'settings': settings, **more} for uid, effect, settings, more in entries]
    return layer


def works(layer):
    return [(entry['uid'], (entry['settings'].get('key') or {}).get('color')) for entry in video_layer_chain.active(layer)]


V, K = builtin.VIDEO, builtin.KEY
RED, LIME = {'color': '#ff0000'}, {'color': '#00ff00'}
OFF = {'enabled': False}
print('in a pile')
check('on the Video before it', works(pile(('a', V, {}, {}), ('k', K, RED, {}))), [('a', '#ff0000')])
check('or after it, with none before', works(pile(('k', K, RED, {}), ('a', V, {}, {}))), [('a', '#ff0000')])
check('of two, the nearest', works(pile(('a', V, {}, {}), ('b', V, {}, {}), ('k', K, RED, {}))), [('a', None), ('b', '#ff0000')])
check('two, one each', works(pile(('a', V, {}, {}), ('b', V, {}, {}), ('k', K, RED, {}), ('l', K, LIME, {}))),
      [('a', '#00ff00'), ('b', '#ff0000')])
check('off: none', works(pile(('a', V, {}, {}), ('k', K, RED, OFF))), [('a', None)])
check('its Video off: not on another', works(pile(('a', V, {}, {}), ('b', V, {}, OFF), ('k', K, RED, {}))), [('a', None)])
check('alone: nothing', works(pile(('k', K, RED, {}))), [])
check('a key kept with a Video is not one', works(pile(('a', V, {'key': RED}, {}))), [('a', None)])
layer = pile(('a', V, {'fingerprint': 'f'}, {}), ('k', K, RED, {}))
held = repr(layer)
video_layer_chain.active(layer, {'k': LIME})
check('the pile itself is not changed', repr(layer), held)
check('one tried', video_layer_chain.active(layer, {'k': LIME})[0]['settings']['key']['color'], '#00ff00')
plain_part = video_layer_chain.key_part(pile(('a', V, {'fingerprint': 'f'}, {})))
check('its render is another', video_layer_chain.key_part(layer) != plain_part, True)
check('off, the one without it', video_layer_chain.key_part(pile(('a', V, {'fingerprint': 'f'}, {}), ('k', K, RED, OFF))),
      plain_part)

if not library.keys():
    print('skipped: no library with the key here', library.error())
    sys.exit(1 if fails else 0)

# ---------------------------------------------------------------- the take
W, H = 640, 360
rng = np.random.default_rng(7)
down, across = np.mgrid[0:H, 0:W].astype(np.float32)
light_there = 1.05 - 0.45 * ((across / W - 0.4) ** 2 + (down / H - 0.4) ** 2) * 2
GREEN, BLUE = np.array([60, 175, 70], np.float32), np.array([45, 70, 190], np.float32)
alpha = np.zeros((H, W), np.float32)
alpha[90:, 220:420] = 1
alpha[90:, 180:220] = (np.arange(40) + 0.5) / 40            # a soft side, forty pixels wide
subject = np.zeros((H, W, 3), np.float32) + np.array([70, 66, 72], np.float32)
subject[110:180, 240:400] = (214, 170, 141)                 # skin
subject[200:240, 240:310] = (215, 200, 60)                  # yellow
subject[200:240, 330:400] = (150, 150, 150)                 # grey


def take(screen):
    lit = screen * light_there[..., None]
    picture = subject * alpha[..., None] + lit * (1 - alpha[..., None])
    return np.clip(picture + rng.normal(0, 2, picture.shape), 0, 255).astype(np.uint8)


def qimage(picture):
    picture = np.ascontiguousarray(picture)
    return QImage(picture.tobytes(), picture.shape[1], picture.shape[0], picture.shape[1] * 3,
                  QImage.Format_RGB888).copy()


def array(image):
    image = image.convertToFormat(QImage.Format_RGBA8888_Premultiplied)
    data = np.frombuffer(image.constBits(), np.uint8, image.bytesPerLine() * image.height())
    return data.reshape(image.height(), -1)[:, :image.width() * 4].reshape(
        image.height(), image.width(), 4).astype(np.float32)


green, blue = take(GREEN), take(BLUE)
print('the colour of the screen')


def near(text, color, by):
    rgb = np.array([int(text[i:i + 2], 16) for i in (1, 3, 5)], np.float32) if text else np.full(3, 999)
    return float(np.abs(rgb - color).max()) <= by


check('green', near(video_layer_key.guess(qimage(green)), GREEN, 22), True)
check('blue', near(video_layer_key.guess(qimage(blue)), BLUE, 22), True)
check('none in a picture with none', video_layer_key.guess(qimage(subject.astype(np.uint8))), None)
check('none in none', video_layer_key.guess(QImage()), None)
KEY = video_layer_key.clean({'color': video_layer_key.guess(qimage(green))})

print('the key')


# What the default settings do to a pixel of a given share on purpose: all
# kept below `low`, all gone above `high` (video_layer_key.native).
_native = video_layer_key.native(KEY)
_share = 1 - alpha[300, 184:216]
CLIPPED = float(np.abs(np.clip((_share - _native.low) / (_native.high - _native.low), 0, 1) - _share).mean())


def judge(name, keyed, screen_edge=CLIPPED + 0.05, solid=0.02):
    a = keyed[..., 3] / 255
    clear, whole = alpha == 0, np.zeros_like(alpha, bool)
    whole[100:350, 226:414] = True
    clear[:, 174:426] = False                               # (past its sides: the file's own softness)
    most(f'{name}: the screen gone', a[clear].mean(), 0.004)
    most(f'{name}: the subject kept', 1 - a[whole].mean(), solid)
    side = a[250:340, 184:216].mean(axis=0)
    most(f'{name}: the soft side as soft', np.abs(side - alpha[300, 184:216]).mean(), screen_edge)
    shown = keyed[250:340, 184:216, :3].mean(axis=0)
    most(f'{name}: no green left on it', (shown[:, 1] - np.maximum(shown[:, 0], shown[:, 2])).max(), 4)
    check(f'{name}: no colour past its transparency', bool((keyed[..., :3] <= keyed[..., 3:]).all()), True)


done = array(video_layer_key.apply(qimage(green), KEY))
judge('a picture', done)
for what, rows, columns, color in (('skin', slice(120, 170), slice(250, 390), (214, 170, 141)),
                                   ('yellow', slice(205, 235), slice(245, 305), (215, 200, 60)),
                                   ('grey', slice(205, 235), slice(335, 395), (150, 150, 150))):
    most(f'{what} keeps its colour', np.abs(done[rows, columns, :3].mean((0, 1)) - color).max(), 4)
straight = array(video_layer_key.apply(qimage(green), dict(KEY, strength=0.0, softness=100.0)))
most('with nothing clipped, a pixel is kept by as much of it as there is',
     np.abs(straight[250:340, 184:216, 3].mean(axis=0) / 255 - alpha[300, 184:216]).mean(), 0.05)
judge('a blue screen', array(video_layer_key.apply(qimage(blue), video_layer_key.clean(
    {'color': video_layer_key.guess(qimage(blue))}))))
matte = array(video_layer_key.apply(qimage(green), dict(KEY, matte=True)))
check('the matte: opaque, grey, what is kept', (bool((matte[..., 3] == 255).all()),
                                               bool((matte[..., 0] == matte[..., 1]).all()),
                                               float(np.abs(matte[..., 0] - done[..., 3]).max()) <= 1), (True, True, True))
check('no key: the picture itself', video_layer_key.apply(qimage(green), None) == qimage(green), True)
check('a picture with no screen in it: whole',
      float(array(video_layer_key.apply(qimage(subject.astype(np.uint8)), KEY))[..., 3].min()), 255.0)
wide = np.tile(green, (3, 3, 1))
results = []
for threads in (1, 4):
    image = qimage(wide).convertToFormat(QImage.Format_ARGB32)
    library.key_picture(library.pixels(image), image.width(), image.height(), image.bytesPerLine(),
                        video_layer_key.native(KEY), threads)
    results.append(bytes(image.constBits()))
check('the same by one thread and by four', results[0] == results[1], True)
for size in ((1, 1), (2, 3), (31, 17), (33, 19)):
    small = video_layer_key.apply(qimage(np.ascontiguousarray(green[:size[1], :size[0]])), KEY)
    check(f'{size[0]} x {size[1]}: all screen, all gone', float(array(small)[..., 3].max()), 0.0)

folder = tempfile.mkdtemp()
raw = b''.join(np.roll(green, k * 3, axis=0).tobytes() if k else green.tobytes() for k in range(12))


def film(name, *arguments, size=(W, H), data=None):
    path = os.path.join(folder, name)
    run = subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s',
                          f'{size[0]}x{size[1]}', '-r', '12', '-i', '-', *arguments, path], input=data or raw,
                         capture_output=True)
    return path if run.returncode == 0 else None


BT709 = 'scale=out_color_matrix=bt709:out_range=tv'
TAGS = ('-colorspace', 'bt709', '-color_range', 'tv')
X264 = ('-c:v', 'libx264', '-preset', 'veryfast', '-crf', '12', '-g', '12')
FILMS = {
    '4:2:0': ('a420.mp4', '-vf', f'{BT709},format=yuv420p', *X264, *TAGS),
    '4:2:2': ('a422.mp4', '-vf', f'{BT709},format=yuv422p', *X264, *TAGS),
    '4:4:4': ('a444.mp4', '-vf', f'{BT709},format=yuv444p', *X264, *TAGS),
    '10 bits': ('a10.mov', '-vf', f'{BT709},format=yuv422p10le', '-c:v', 'prores_ks', *TAGS),
    'untagged': ('a601.mp4', '-vf', 'format=yuv420p', *X264),
    'full range': ('afull.mkv', '-vf', 'scale=out_color_matrix=bt601:out_range=pc,format=yuvj420p', '-c:v', 'mjpeg',
                   '-q:v', '2', '-color_range', 'pc'),
    'RGB': ('argb.mkv', '-vf', 'format=gbrp', '-c:v', 'ffv1'),
    'see-through': ('aqtrle.mov', '-vf', 'format=argb', '-c:v', 'qtrle'),
}
made = {name: film(*arguments) for name, arguments in FILMS.items()}


def decoded(path, key, size=(W, H), at=0.04):
    decoder = library.Decoder(path, size=size, scaler=library.BICUBIC, colors=library.COLORS_FFMPEG)
    try:
        decoder.set_key(video_layer_key.native(key) if key else None)
        image = QImage(size[0], size[1], QImage.Format_ARGB32_Premultiplied)
        got = decoder.frame_at(at, library.pixels(image), image.bytesPerLine(), wait_ms=8000)
        return array(image) if got is not None else None
    finally:
        decoder.close()


for name, path in made.items():
    if path is None:
        print(f'  (no {name}: this FFmpeg cannot write it)')
        continue
    judge(name, decoded(path, KEY))
half = decoded(made['4:2:0'], KEY, size=(320, 180))
most('made half the size: as the whole one made smaller',
     np.abs(half - decoded(made['4:2:0'], KEY).reshape(180, 2, 320, 2, 4).mean((1, 3))).mean(), 1.0)
check('and no colour past its transparency', bool((half[..., :3] <= half[..., 3:]).all()), True)
odd = film('odd.mkv', '-vf', 'format=yuv420p', '-c:v', 'ffv1', size=(101, 57),
           data=np.ascontiguousarray(green[:57, :101]).tobytes() * 3)
check('an odd size, all screen', float(decoded(odd, KEY, size=(101, 57))[..., 3].max()), 0.0)

print('the decoder')
decoder = library.Decoder(made['4:2:0'], size=(W, H), scaler=library.BICUBIC, colors=library.COLORS_FFMPEG)
image = QImage(W, H, QImage.Format_ARGB32_Premultiplied)


def ask(key):
    decoder.set_key(video_layer_key.native(key) if key else None)
    decoder.frame_at(0.5, library.pixels(image), image.bytesPerLine(), wait_ms=8000)
    return array(image)


first = ask(KEY)
seeks = decoder.stats()['seeks']
second = ask(dict(KEY, matte=True))
third = ask(None)
check('another key, on the frame shown', (bool((first[..., 3] == 0).any()), bool((second[..., 3] == 255).all()),
                                         bool((third[..., 3] == 255).all())), (True, True, True))
check('with nothing sought', decoder.stats()['seeks'], seeks)
check('and back: the same as before', bool((ask(KEY) == first).all()), True)
decoder.close()

print('the renders and the preview')
settings = media.probe(made['4:2:0'])[0]
settings['key'] = KEY
BOX = (320, 180)
media.signals()


def shown(settings, index, size=BOX):
    found = media.reader(settings['path'], settings, 12.0, size, owner='layer')
    wait(lambda: found.frame(index)[1])
    return found, found.frame(index)[0]


def rendered(settings, count, size=BOX):
    return dict((k, image) for k, image in media.frames(settings, 12.0, 0, count, size))


for engine in ('1', '0'):
    os.environ['SUBTITLD_VIDEO_ENGINE'] = engine
    media.close_all()
    render = rendered(settings, 14)
    words = 'the engine plays' if engine == '1' else "Qt's player"
    check(f'{words}: each frame as its render', [bool((array(shown(settings, index)[1]) == array(render[index])).all())
                                                 for index in (0, 5, 11)], [True] * 3)
    check(f'{words}: nothing past the end', render[13], None)
looped = rendered(dict(settings, loop=True), 26)
check('looping', bool((array(looped[1]) == array(looped[13])).all()), True)
patch = builtin.patches(builtin.VIDEO, settings, 640, 360, 0, 2, rate=12.0)[0]
clear = array(QImage.fromData(patch[2]))
check('its patch is see-through where the screen was', (float(clear[5, 5, 3]), float(clear[300, 320, 3])), (0.0, 255.0))
gif = os.path.join(folder, 'a.gif')
subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', made['4:2:0'], '-vf',
                'split[a][b];[a]palettegen[p];[b][p]paletteuse', gif], check=True)
animation = dict(media.probe(gif)[0], key=KEY)
render = rendered(animation, 2)
check('an animation Qt reads', (float(array(render[1])[2, 2, 3]), float(array(render[1])[150, 160, 3])), (0.0, 255.0))
check('and in the preview the same', bool((array(shown(animation, 1)[1]) == array(render[1])).all()), True)

print("a layer's next key")
media.close_all()
reader, before = shown(settings, 3)
stronger = dict(settings, key=dict(KEY, matte=True))
again = media.reader(settings['path'], stronger, 12.0, BOX, owner='layer')
check('the same reader takes it', again is reader, True)
check('showing the frame it had until it has it', again.frame(3)[0] is not None, True)
wait(lambda: again.frame(3)[1])
check('then the frame with it', bool((array(again.frame(3)[0])[..., 3] == 255).all()), True)
elsewhere = media.reader(settings['path'], settings, 12.0, BOX, owner='another')
check('another layer with another key has its own', elsewhere is not again, True)
wait(lambda: elsewhere.frame(3)[1])
check('and each keeps its own', (media.reader(settings['path'], stronger, 12.0, BOX, owner='layer') is again,
                                 media.reader(settings['path'], settings, 12.0, BOX, owner='another') is elsewhere),
      (True, True))
shared = media.reader(settings['path'], settings, 12.0, BOX, owner='third')
check('two with the same key share one', shared is elsewhere, True)
moved = media.reader(settings['path'], dict(settings, key=dict(KEY, strength=60.0)), 12.0, BOX, owner='third')
check('and one going its own way leaves it to the other', moved is not elsewhere, True)
media.close_all()

print('in a layer')


def keyed_pile():
    own = {name: value for name, value in settings.items() if name != 'key'}
    return [video_layer_chain.new_entry(builtin.VIDEO, own), video_layer_chain.new_entry(builtin.KEY, KEY)]


session.VIDEO = {'duration': 20.0, 'framerate': 12.0, 'width': 640, 'height': 360}
layer = dict(cue_kinds.new_video_layer(0.0, 1.0, layer=1), id='v1')
video_layer_chain.set_effects(layer, keyed_pile())
check('drawn frame by frame', builtin.timed(layer), True)
steps = builtin.live_settings(layer, into=0.0)
wait(lambda: builtin.video_frames(layer, steps, 0.0, 640, 360, 12.0)[0][1])
drawn = array(builtin.live_image(steps, 640, 360, builtin.video_frames(layer, steps, 0.0, 640, 360, 12.0)))
check('what is under it shows through', (float(drawn[5, 5, 3]), float(drawn[300, 320, 3])), (0.0, 255.0))
media.close_all()

print('exported')
from subtitld.modules import bounce, config, cue_ids, video_layers  # noqa: E402
from subtitld.modules.segment import Subtitle  # noqa: E402
if not session.CONFIG:
    session.CONFIG = config.Config(os.path.join(_xdg, 'config.json'))
under = os.path.join(folder, 'under.mp4')
subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=0xB02080:size=640x360:rate=12:duration=1',
                '-c:v', 'libx264', '-crf', '8', '-pix_fmt', 'yuv420p', under], check=True)
session.VIDEO = {'filepath': under, 'duration': 1.0, 'framerate': 12.0, 'width': 640, 'height': 360}
layer = cue_kinds.new_video_layer(0.0, 0.75, layer=1)
video_layer_chain.set_effects(layer, keyed_pile())
session.SUBTITLE = Subtitle(segments=cue_ids.ensure_ids([layer]))
out = os.path.join(folder, 'out.mkv')
bounce.write_captioned_video(under, out, 'BURN MKV', {'video_codec': 'ffv1', 'subtitles': False},
                             session.SUBTITLE.segments, session.VIDEO)
colors = video_layers.picture_colors(under)


def frame_of(path, index):
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', path, '-vf',
                          f'select=eq(n\\,{index}),scale=in_color_matrix={colors["matrix"]},format=rgb24',
                          '-frames:v', '1', '-f', 'rawvideo', '-'], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(360, 640, 3).astype(np.float32)


for index in (0, 8):
    got, want = frame_of(out, index), frame_of(under, index)
    most(f'frame {index}: the video where the screen was', np.abs(got[:, 440:] - want[:, 440:]).mean(), 3)
    most('the person where they were', np.abs(got[140:175, 250:390].mean((0, 1)) - (214, 170, 141)).max(), 8)
    edge = got[250:340, 184:216].mean(axis=0)
    most('and no green at their side', (edge[:, 1] - np.maximum(edge[:, 0], edge[:, 2])).max(), 4)
most('over once the layer is', np.abs(frame_of(out, 11) - frame_of(under, 11)).mean(), 2)

print('no library')
held = library.keys
library.keys = lambda: False
try:
    said = ''
    try:
        rendered(settings, 1)
    except media.NoKey as problem:
        said = str(problem)
    check('a render says so, and lays no screen over the video', bool(said), True)
    check('one with no key is made', len(rendered(dict(settings, key=None), 1)), 1)
finally:
    library.keys = held

print(f'\n{len(fails)} failed: {fails}' if fails else '\nall passed')
sys.exit(1 if fails else 0)
