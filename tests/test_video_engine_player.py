"""The video engine, everything else the player did (VIDEO_ENGINE_PLAN.md,
M3).

The library first, each new part against the program it stands in for:
a video on its side turned as `ffmpeg` turns it, a PNG's and a WebP's
pixels as Qt reads them, a file's tags, and a file's sound from any sample
on against the sound `ffmpeg` extracts.

Then the preview on the engine: a dragged playhead's frames (from the
scrub copy, whole, the layers on them, and the exact frame once the hand
rests), frame steps, sound alone on its canvas with a layer over it, the
file's own sound until the extracted one comes, speed, a stretch repeated,
the end of the file, a picture that cannot be decoded, and the frame
handed to the rest of the app.

Skipped without the library (packaging/video-engine/build.sh) or FFmpeg.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import ctypes, os, shutil, subprocess, sys, tempfile, time
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['SUBTITLD_VIDEO_ENGINE'] = '1'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import numpy as np
from PySide6.QtCore import QBuffer, QByteArray, QEventLoop, QIODevice, QRectF, QTimer
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication
from PySide6.QtMultimedia import QMediaMetaData, QMediaPlayer, QtVideo
app = QApplication([])
from subtitld.modules import (audioengine, canvas, cue_ids, cue_kinds, session, video_layer_builtin as builtin,
                              video_layer_chain, video_layer_render, video_layer_store, video_layers)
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


ffmpeg = shutil.which('ffmpeg')
if not ffmpeg or library.load() is None:
    print(f'  [SKIP] {"FFmpeg is not installed" if not ffmpeg else library.error()}')
    done()
print('the library:', library.version())


def no_device(**_kwargs):
    raise audioengine.sd.PortAudioError('no device in the test')


audioengine.sd.OutputStream = no_device
session.SUBTITLE = Subtitle({'segments': [], 'selected': None, 'position': 0.0})
session.VIDEO = {}
session.FFMPEG_EXECUTABLE = ffmpeg

folder = Path(tempfile.mkdtemp())


def run(*arguments):
    subprocess.run([ffmpeg, '-nostdin', '-y', '-v', 'error', *map(str, arguments)], check=True)


def pixels_of(image):
    """A QImage's pixels as numbers: rows × columns × (blue, green, red, alpha)."""
    image = image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
    data = np.frombuffer(image.constBits(), dtype=np.uint8, count=image.sizeInBytes())
    return data.reshape(image.height(), image.bytesPerLine() // 4, 4)[:, :image.width()].astype(np.int16)


# --------------------------------------------------------------------------- #
print('a video on its side')
# Four corners, a colour each, wider than tall: every turn and flip puts
# them somewhere else.
W, H = 320, 180
corners = QImage(W, H, QImage.Format_RGB32)
painter = QPainter(corners)
for (x, y), color in zip(((0, 0), (1, 0), (0, 1), (1, 1)), ('#d02020', '#20c040', '#2040e0', '#e0e0e0')):
    painter.fillRect(QRectF(x * W / 2, y * H / 2, W / 2, H / 2), QColor(color))
painter.end()
corners.save(str(folder / 'corners.png'))
flat = folder / 'flat.mp4'
run('-loop', '1', '-i', folder / 'corners.png', '-t', '1', '-r', '25', '-c:v', 'mpeg4', '-q:v', '2', '-g', '5', flat)


def ffmpeg_frame(path, size):
    """The first frame as the `ffmpeg` program shows it, turned as the file says."""
    raw = subprocess.run([ffmpeg, '-nostdin', '-v', 'error', '-i', str(path), '-frames:v', '1',
                          '-vf', f'scale={size[0]}:{size[1]}:flags=bilinear', '-f', 'rawvideo', '-pix_fmt', 'bgra',
                          '-'], capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.uint8).reshape(size[1], size[0], 4).astype(np.int16)


for name, options, shown in (('a quarter turn', ('-display_rotation', '90'), (H, W)),
                             ('the other quarter', ('-display_rotation', '270'), (H, W)),
                             ('upside down', ('-display_rotation', '180'), (W, H)),
                             ('mirrored', ('-display_hflip',), (W, H)),
                             ('a quarter turn, mirrored', ('-display_rotation', '90', '-display_hflip'), (H, W))):
    turned = folder / 'turned.mp4'
    run(*options, '-i', flat, '-c', 'copy', turned)
    decoder = library.Decoder(str(turned))
    check(f'{name}: its size as shown', decoder.shown_size(), shown)
    image = QImage(shown[0], shown[1], QImage.Format_RGB32)
    got = decoder.frame_at(0.02, library.pixels(image), image.bytesPerLine(), wait_ms=5000)
    check(f'{name}: a frame comes', got is not None, True)
    ours, theirs = pixels_of(image)[:, :, :3], ffmpeg_frame(turned, shown)[:, :, :3]
    # The corners' colours where `ffmpeg` puts them, and the whole picture close to its.
    spots = [(shown[1] // 4, shown[0] // 4), (shown[1] // 4, 3 * shown[0] // 4),
             (3 * shown[1] // 4, shown[0] // 4), (3 * shown[1] // 4, 3 * shown[0] // 4)]
    check(f'{name}: each corner where ffmpeg puts it',
          max(int(np.abs(ours[y, x] - theirs[y, x]).max()) for y, x in spots) <= 6, True)
    near(f'{name}: the picture as ffmpeg turns it (mean difference)', float(np.abs(ours - theirs).mean()), 0.0, 1.5)
    decoder.close()

# --------------------------------------------------------------------------- #
print('a picture decoded without Qt')


def encoded(image, kind, quality=-1):
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    image.save(buffer, kind, quality)
    buffer.close()
    return bytes(data)


def decoded(data):
    """What the library makes of a picture's bytes, as a QImage, or None."""
    made = []

    def make(width, height):
        made.append(QImage(width, height, QImage.Format_ARGB32_Premultiplied))
        return library.pixels(made[0])
    return made[0] if library.picture(data, make) else None


drawn = QImage(200, 120, QImage.Format_ARGB32)
drawn.fill(0)
painter = QPainter(drawn)
painter.setRenderHint(QPainter.Antialiasing)
for index in range(12):
    painter.setBrush(QColor.fromHsv(index * 30, 220, 240, 40 + index * 18))
    painter.drawEllipse(QRectF(10 + index * 14, 10 + index * 6, 60, 50))
painter.end()
opaque = corners.scaled(96, 54)
gray = drawn.convertToFormat(QImage.Format_Grayscale8)
indexed = opaque.convertToFormat(QImage.Format_Indexed8)
for name, image in (('see-through', drawn), ('opaque', opaque), ('grey', gray), ('a palette', indexed)):
    data = encoded(image, 'PNG')
    ours = decoded(data)
    check(f'a PNG, {name}: decoded', ours is not None, True)
    if ours is not None:
        theirs = QImage.fromData(data)
        check(f'a PNG, {name}: the very pixels Qt reads',
              int(np.abs(pixels_of(ours) - pixels_of(theirs)).max()), 0)
data = encoded(drawn, 'WEBP', 100)
ours = decoded(data)
if ours is None:
    print('  [NOTE] the FFmpeg here reads no WebP: Qt reads those')
else:
    check('a WebP kept exactly: the very pixels Qt reads',
          int(np.abs(pixels_of(ours) - pixels_of(QImage.fromData(data))).max()), 0)
# One that is not kept exactly comes out a little otherwise from one FFmpeg
# to the next: left to Qt.
check('a WebP not kept exactly: left to Qt', decoded(encoded(drawn, 'WEBP', 92)), None)
check('what is no picture: not decoded', decoded(b'not a picture at all'), None)
check('a PNG cut short: not decoded', decoded(encoded(drawn, 'PNG')[:200]), None)

# --------------------------------------------------------------------------- #
print("a file's tags")
tagged = folder / 'tagged.mp4'
run('-f', 'lavfi', '-i', 'testsrc2=s=160x90:r=25:d=2', '-f', 'lavfi', '-i', 'sine=d=2', '-c:v', 'mpeg4',
    '-c:a', 'aac', '-b:a', '96k', '-metadata', 'title=A walk\nin the park', '-metadata', 'artist=Someone',
    '-metadata', 'comment=said = done', '-shortest', tagged)
tags = library.file_tags(tagged)
check('its title, on one line', tags.get('tag:title'), 'A walk in the park')
check('its artist', tags.get('tag:artist'), 'Someone')
check('a value with the sign in it', tags.get('tag:comment'), 'said = done')
check('its codecs', (tags.get('video_codec'), tags.get('audio_codec')), ('mpeg4', 'aac'))
near('its length', int(tags.get('duration_us', 0)) / 1e6, 2.0, 0.1)
check("its sound's rate and channels", (tags.get('sample_rate'), tags.get('channels')), ('44100', '1'))
check('a file that is not there', library.file_tags(folder / 'nothing.mp4'), {})

# --------------------------------------------------------------------------- #
print("a file's sound")


def extracted(path):
    """The sound as Subtitld extracts it for the sound engine: two floats a sample."""
    raw = subprocess.run([ffmpeg, '-nostdin', '-v', 'error', '-i', str(path), '-vn',
                          '-af', 'aformat=channel_layouts=mono|stereo', '-ar', '48000', '-f', 'f32le', '-'],
                         capture_output=True, check=True).stdout
    probe = subprocess.run([ffmpeg, '-nostdin', '-i', str(path), '-vn',
                            '-af', 'aformat=channel_layouts=mono|stereo', '-ar', '48000', '-f', 'null', '-'],
                           capture_output=True, text=True).stderr
    channels = 1 if ', mono,' in probe.split('Output #0')[-1] else 2
    samples = np.frombuffer(raw, dtype=np.float32).reshape(-1, channels)
    return np.repeat(samples, 2, axis=1) if channels == 1 else samples


def read(sound, start, count):
    out = np.empty((count, 2), dtype=np.float32)
    heard = sound.read(start, count, out.ctypes.data_as(ctypes.c_void_p))
    return out, heard


# Two tones that change, so that a wrong place is a wrong sound.
tones = 'aevalsrc=sin(2*PI*t*(300+40*t))*0.4|sin(2*PI*t*(700-30*t))*0.4:s=44100:d=8'
for name, arguments in (('AAC in an MP4, another rate', (*('-f', 'lavfi', '-i', 'testsrc2=s=160x90:r=25:d=8'),
                                                        '-f', 'lavfi', '-i', tones, '-c:v', 'mpeg4', '-c:a', 'aac',
                                                        '-b:a', '160k', '-shortest', folder / 'sound.mp4')),
                        # A tone alone makes an MP3's frames small: each leans on many before it.
                        ('MP3, one channel', ('-f', 'lavfi', '-i', 'aevalsrc=sin(2*PI*t*(300+40*t))*0.4:s=48000:d=8',
                                              '-ac', '1', '-c:a', 'libmp3lame', '-q:a', '4', folder / 'sound.mp3')),
                        ('six channels', ('-f', 'lavfi', '-i', tones.replace('44100', '48000'), '-ac', '6',
                                          '-c:a', 'ac3', folder / 'sound.mkv')),
                        ('a transport stream', (*('-f', 'lavfi', '-i', 'testsrc2=s=160x90:r=25:d=8'),
                                                '-f', 'lavfi', '-i', tones, '-c:v', 'mpeg4', '-c:a', 'mp2',
                                                '-shortest', folder / 'sound.ts'))):
    try:
        run(*arguments)
    except subprocess.CalledProcessError:
        print(f'  [NOTE] {name}: this FFmpeg cannot make it')
        continue
    path = arguments[-1]
    whole = extracted(path)
    sound = library.Sound(str(path), 48000)
    near(f'{name}: its length', sound.frames / 48000, len(whole) / 48000, 0.1)
    # From the start, on from there, a jump on, a jump back, the start
    # again, the very end. A jump lands within a sample of the place (the
    # file's times are not counted in samples), which in these tones is
    # 0.05 at most; a place wrong by a frame of the sound would be 0.4.
    for start, count, what, by in ((0, 6000, 'from its start', 0.002), (6000, 30000, 'on from there', 0.002),
                                   (200_000, 20000, 'after a jump on', 0.08),
                                   (90_000, 131072, 'after a jump back', 0.08), (0, 6000, 'its start again', 0.08),
                                   (len(whole) - 5000, 9000, 'its end', 0.08)):
        ours, heard = read(sound, start, count)
        theirs = np.zeros_like(ours)
        there = whole[start:start + count]
        theirs[:len(there)] = there
        # The very last samples are the encoder's padding, cut where the file says.
        span = min(count, max(0, len(whole) - start - 2400))
        near(f'{name}: the samples ffmpeg extracts, {what}', float(np.abs(ours[:span] - theirs[:span]).max()), 0.0, by)
    tail, heard = read(sound, len(whole) + 48000, 1000)
    check(f'{name}: silence after its end', (heard, float(np.abs(tail).max())), (0, 0.0))
    sound.close()
try:
    library.Sound(str(flat))
    check('a file with no sound says so', 'opened', 'NoSound')
except library.NoSound:
    check('a file with no sound says so', 'NoSound', 'NoSound')


# --------------------------------------------------------------------------- #
# The preview on the engine.
RATE = 30.0


def solid(color, width, height):
    image = QImage(width, height, QImage.Format_ARGB32)
    image.fill(QColor(color))
    return image


def rgb(color):
    return color.red(), color.green(), color.blue()


def close(a, b, by=12):
    return max(abs(x - y) for x, y in zip(a, b)) <= by


# A grey video, larger than the preview draws it, its keyframes five seconds apart.
clip = folder / 'clip.mkv'
run('-f', 'lavfi', '-i', 'color=c=0x202020:s=640x360:r=30:d=10', '-c:v', 'mpeg4', '-g', '150', '-q:v', '5', clip)
GREY = (32, 32, 32)
session.CONFIG = {'video_engine': True, 'playback_speed': 1.0, 'videoplayer': {}}
session.VIDEO = {'filepath': str(clip), 'framerate': RATE, 'duration': 10.0, 'width': 640, 'height': 360}
# A layer drawn from its render, 1 s to 3 s: each frame's patch says which
# frame it is, in its green.
stored = dict(cue_kinds.new_video_layer(1.0, 3.0, layer=1, effect='a/b'), id='stored')
session.SUBTITLE = Subtitle(segments=cue_ids.ensure_ids([stored]))
segments = session.SUBTITLE.segments
fingerprint = video_layers.media_fingerprint(str(clip))
key = video_layers.render_key(segments[0], segments, fingerprint, RATE)
store = video_layer_store.for_media(fingerprint)
store.begin(key, 'a/b', RATE, 640, 360, 30, 90)
for frame in range(30, 90):
    store.add(key, frame, (320, 180, 160, 80), encoded(solid(QColor(255, frame, 0), 160, 80), 'PNG'))
store.finish(key, 'stored')
video_layer_render.forget_states()

from subtitld.interface import preview_panel
from subtitld.modules.video_engine import player as engine_player
player = preview_panel.PlayerWidget()
player.resize(320, 180)
player.show()
media = player._media_player
check('the player is the engine', type(media), engine_player.Player)
# Every frame put out: its number, whether it is the copy's, and what is
# where the layer is laid (the middle of its box, as the preview draws it).
seen, stamps = [], []
media.frameChanged.connect(
    lambda frame: (seen.append((frame.number, frame.rough, rgb(QColor(frame.image.pixel(200, 110))))),
                   stamps.append((time.perf_counter(), frame.number))))


def pace():
    """Frames a second, from the first frame out to the last (the picture
    starts a little after play() is said: it waits to hear of the sound)."""
    if len(stamps) < 2:
        return 0.0
    return (stamps[-1][1] - stamps[0][1]) / (stamps[-1][0] - stamps[0][0])


def whole(frames):
    """The frames that are not whole: the layer missing, another frame's, or there outside its time."""
    return [(number, color) for number, _rough, color in frames
            if not close(color, (255, number, 0) if 30 <= number < 90 else GREY, 3 if 30 <= number < 90 else 12)]


def out():
    return seen[-1] if seen else (None, None, None)


player.loadfile(str(clip))
check('opened', wait(5, lambda: media.mediaStatus() == QMediaPlayer.LoadedMedia), True)
check('a first frame', wait(5, lambda: out()[0] == 0), True)
wait(0.6)       # the preview painted: it has said the size it draws at
check('frames the size they are drawn', player._last_video_frame.size().toTuple(), (320, 180))

print('a dragged playhead')
check('the scrub copy is made, and the engine told where it is', wait(60, lambda: media._quick_path is not None), True)


def drag(places, every=0.03):
    """Seeks one after another, as a hand on the playhead sends them."""
    wait(0.6)       # past the scrubber's gap: the first is a seek of its own
    for place in places:
        player.seek(place)
        wait(every)


# A hand moving fast: each place further from the last than the decoder
# reads ahead, through the layer and past a keyframe, there and back.
places = [0.5 + 0.6 * step for step in range(16)]
places += places[-2::-1] + [6.5]
del seen[:]
drag(places)
wait(0.02)
during = list(seen)
rough = [number for number, was_rough, _color in during if was_rough]
print(f'  frames shown while the hand moved: {len(during)} for {len(places)} places, {len(rough)} of them the copy\'s')
check('a frame for most of its places', len(during) >= len(places) // 2, True)
check('from the copy, where the video\'s own was not decoded', len(rough) >= len(places) // 3, True)
check('each of them whole: the layer on it, its very frame\'s, or not there', whole(during), [])
check('frames inside the layer among them', any(30 <= number < 90 for number, _rough, _color in during), True)
check('the hand at rest', wait(5, lambda: not player._scrubber.active()), True)
check('the frame of there, the video\'s own', wait(5, lambda: out()[:2] == (195, False)), True)
check('the sound there too', player._audio_device.playhead, 6.5)
check('the playhead there', session.SUBTITLE.position, 6.5)
check('whole, all of them', whole(seen), [])
# A hand moving slowly: the next place is among the frames decoded ahead,
# and the video's own frame is shown at once.
del seen[:]
drag([6.5 - 0.1 * step for step in range(1, 16)] + [5.0 + 0.1 * step for step in range(1, 11)])
check('the hand at rest', wait(5, lambda: not player._scrubber.active()), True)
check('moved slowly: the frame of where it rests', wait(5, lambda: out()[:2] == (180, False)), True)
print(f'  frames shown while the hand moved slowly: {len(seen)} for 25 places, '
      f'{len([1 for _number, was_rough, _color in seen if was_rough])} of them the copy\'s')

print('a frame at a time')
wait(0.6)
player.seek(4.0)
check('the frame of a place', wait(5, lambda: out()[:2] == (120, False)), True)
wait(0.6)
del seen[:]
for _step in range(3):          # quicker than the scrubber's gap: they are a scrub to it
    player.frameStep(1)
    wait(0.05)
check('three steps on', wait(5, lambda: out()[0] == 123), True)
for _step in range(3):
    player.frameBackStep()
    wait(0.05)
check('three steps back', wait(5, lambda: out()[0] == 120), True)
wait(0.4)
check('each frame once, in order, none passed over', [number for number, _rough, _color in seen if number != 120][:5],
      [121, 122, 123, 122, 121])
check('the video\'s own frames, not the copy\'s: they were decoded already',
      [number for number, was_rough, _color in seen if was_rough], [])

print('dragged with no copy: the video\'s own frames')
media.set_quick(None)
del seen[:]
drag([0.5 + 0.6 * step for step in range(14)])           # to 8.3 s
check('the hand at rest', wait(5, lambda: not player._scrubber.active()), True)
check('the frame of where the hand rests', wait(5, lambda: out()[:2] == (249, False)), True)
check('none of them the copy\'s', [number for number, was_rough, _color in seen if was_rough], [])
print(f'  frames shown while the hand moved: {len(seen)} for 14 places')
# A video whose seeks take longer than the hand waits (the decoder made
# slow): the frame it is on its way to is shown before the next place is
# gone to, so pictures come while the hand moves.
slow_decoder = media._decoder
real_showing = type(slow_decoder).showing
arrived = {}


def late_showing(self, seconds, wait_ms=0):
    # A place's frame is there 120 ms after it is first asked.
    if self is slow_decoder:
        first = arrived.setdefault(round(seconds, 6), time.perf_counter())
        if time.perf_counter() - first < 0.12:
            time.sleep(min(wait_ms, 30) / 1000.0)
            return None
    return real_showing(self, seconds, wait_ms)


type(slow_decoder).showing = late_showing
del seen[:]
drag([0.5 + 0.6 * step for step in range(14)])           # a place each 30 ms, each 120 ms to decode
during = len(seen)
check('the hand at rest', wait(5, lambda: not player._scrubber.active()), True)
check('the frame of where the hand rests', wait(5, lambda: out()[:2] == (249, False)), True)
type(slow_decoder).showing = real_showing
print(f'  frames shown while the hand moved, each seek 120 ms long: {during} for 14 places')
check('pictures while the hand moved, though no seek is as quick as the hand', during >= 2, True)
check('whole, all of them', whole(seen), [])
media.set_quick(player._scrubber.source)

print('the frame for the rest of the app')
wait(0.6)
player.seek(2.0)
check('a frame with the layer on it', wait(5, lambda: out()[0] == 60 and close(out()[2], (255, 60, 0), 3)), True)
own = player.current_frame()
check('the video\'s own, at its own size', own.size().toTuple(), (640, 360))
check('with no layer on it', close(rgb(QColor(own.pixel(400, 220))), GREY), True)
check('what is on screen has it', close(rgb(QColor(player._last_video_frame.toImage().pixel(200, 110))), (255, 60, 0), 3), True)
check('a project\'s picture is made of it', len(player.thumbnail_png() or b'') > 1000, True)

print('half as fast')
wait(0.6)
# First a place that is a hair before its frame, as a dragged playhead's
# are (0.1 * 59 is 5.8999999999999995): its frame is not taken for the
# file's first, which is shown from before its time.
player.seek(0.1 * 59)
check('a place a hair before its frame: that frame', wait(5, lambda: out()[0] == 177), True)
wait(0.6)
player.seek(5.0)
wait(5, lambda: out()[0] == 150)
wait(0.6)
del stamps[:]
started = time.perf_counter()
player.play()
wait(0.5)
player.pause()
# By time's clock (there is no sound device here), each frame out no sooner than its time.
early = [(number, round((at - started) * 1000)) for at, number in stamps
         if number > 150 and (number / RATE - 5.0) - (at - started) > 0.012]
check('played from before it: no frame out before its time', early, [])
wait(0.6)
player.seek(6.0)
wait(5, lambda: out()[0] == 180)
wait(0.6)
session.CONFIG['playback_speed'] = 0.5
player.update_speed()
del seen[:], stamps[:]
started = time.perf_counter()
player.play()
wait(2.0)
player.pause()
numbers = [number for number, _rough, _color in seen]
print('  the first frames out (ms after play, frame):', [(round((at - started) * 1000), number) for at, number in stamps[:6]])
near('half the frames a second', pace(), RATE * 0.5, 1.0)
check('each once, in order, none passed over', numbers, list(range(numbers[0], numbers[0] + len(numbers))) if numbers else None)
check('for most of the time it played', len(numbers) >= 22, True)
print('twice as fast')
wait(0.6)
player.seek(1.0)                # through the layer's two seconds in one
wait(5, lambda: out()[0] == 30)
wait(0.6)
session.CONFIG['playback_speed'] = 2.0
player.update_speed()
del seen[:], stamps[:]
started = time.perf_counter()
player.play()
wait(1.5)
player.pause()
numbers = [number for number, _rough, _color in seen]
print('  the first frames out (ms after play, frame):', [(round((at - started) * 1000), number) for at, number in stamps[:6]])
near('twice the frames a second', pace(), RATE * 2.0, 3.0)
check('in order, none twice', numbers, sorted(set(numbers)))
check('for most of the time it played', len(numbers) >= 60, True)
check('each whole: the layer on it while it lasts', whole(seen), [])
session.CONFIG['playback_speed'] = 1.0
player.update_speed()

print('a stretch repeated')
from subtitld.interface import timeline


class Window:
    preview_panel_player = player


session.CONFIG.update(repeat_activated=True, playback_repeat_duration=1.0, playback_repeat_times=2)
wait(0.6)
player.seek(1.5)                # the stretch 1.5 s to 2.5 s, inside the layer
wait(5, lambda: out()[0] == 45)
wait(0.6)
session.REPEAT_DURATION_BUFFER = []
timeline.apply_repeat(Window)
del seen[:]
times = []
media.frameChanged.connect(lambda frame: times.append((time.perf_counter(), frame.number)))
player.play()
went = []
wait(4, lambda: bool(went) or (timeline.apply_repeat(Window) and went.append(len(session.REPEAT_DURATION_BUFFER))))
check('it goes back to the start of the stretch, one play of it left', went, [1])
wait(0.5)
player.pause()
session.CONFIG['repeat_activated'] = False
session.REPEAT_DURATION_BUFFER = []
numbers = [number for _at, number in times]
turn = next((index for index in range(1, len(numbers)) if numbers[index] < numbers[index - 1]), None)
check('the picture went back', turn is not None and numbers[turn] <= 47, True)
if turn is None or numbers[turn] > 47:
    print('  the frames out:', numbers)
if turn is not None:
    print(f'  the picture stood {(times[turn][0] - times[turn - 1][0]) * 1000:.0f} ms at the turn '
          f'(frame {numbers[turn - 1]} to {numbers[turn]})')
    near('the first frame of the stretch soon after its last (ms)', (times[turn][0] - times[turn - 1][0]) * 1000, 0, 400)
check('every frame of it whole, both times through', whole(seen), [])

print('a proxy in the video\'s place')
# As modules.proxy makes them: smaller, every frame a keyframe, no sound.
proxy = folder / 'proxy.mp4'
run('-i', clip, '-an', '-vf', 'scale=320:180', '-c:v', 'libx264', '-preset', 'veryfast', '-g', '1', '-pix_fmt', 'yuv420p',
    '-movflags', '+faststart', proxy)
wait(0.6)
player.seek(2.5)
wait(5, lambda: out()[0] == 75)
del seen[:]
session.VIDEO['proxy_filepath'] = str(proxy)
player.loadfile(str(proxy))      # as left_panel_videoproperties._activate does
player.seek(2.5)
check('opened', wait(5, lambda: media.mediaStatus() == QMediaPlayer.LoadedMedia), True)
check('where the video was: the same frame, the layer on it', wait(5, lambda: out()[0] == 75 and close(out()[2], (255, 75, 0), 3)), True)
check('every frame of it whole', whole(seen), [])
check('its frame for the rest of the app: the proxy\'s size', player.current_frame().size().toTuple(), (320, 180))
wait(0.6)
del seen[:]
player.play()
wait(1.0)
player.pause()
check('played: frames in order, whole', ([n for n, _r, _c in seen] == sorted(set(n for n, _r, _c in seen)), whole(seen)), (True, []))
del session.VIDEO['proxy_filepath']
player.loadfile(str(clip))       # and back, as _revert does
player.seek(2.5)
check('back to the video: the same frame', wait(5, lambda: out()[0] == 75 and close(out()[2], (255, 75, 0), 3)), True)
check('its own size again', player.current_frame().size().toTuple(), (640, 360))

print('a video on its side, in the preview')
upright = folder / 'upright.mp4'
run('-display_rotation', '90', '-i', flat, '-c', 'copy', upright)
session.VIDEO = {'filepath': str(upright), 'framerate': 25.0, 'duration': 1.0, 'width': 180, 'height': 320}
session.SUBTITLE = Subtitle(segments=[])
player.loadfile(str(upright))
check('opened', wait(5, lambda: media.mediaStatus() == QMediaPlayer.LoadedMedia), True)
check('drawn as it is shown: taller than wide', player._graphics_video_item.nativeSize().toTuple(), (180.0, 320.0))
check('a frame comes', wait(5, lambda: player._last_video_frame is not None), True)
wait(0.6)
frame = player._last_video_frame
size = frame.size().toTuple()
check('its frames taller than wide', size[1] > size[0], True)
theirs = ffmpeg_frame(upright, size)[:, :, :3]
ours = pixels_of(frame.image)[:, :, :3]
spots = [(size[1] // 4, size[0] // 4), (size[1] // 4, 3 * size[0] // 4),
         (3 * size[1] // 4, size[0] // 4), (3 * size[1] // 4, 3 * size[0] // 4)]
check('each corner where ffmpeg puts it', max(int(np.abs(ours[y, x] - theirs[y, x]).max()) for y, x in spots) <= 8, True)
check('said to be on its side', player.metadata().value(QMediaMetaData.Orientation), QtVideo.Rotation.Clockwise270)
check('its frame for the rest of the app upright too', player.current_frame().size().toTuple(), (180, 320))

# A song with its album's cover attached, and a video with a poster.
for name, made in (('covered.mp3', ('-f', 'lavfi', '-i', 'sine=f=330:d=2', '-i', folder / 'cover.png', '-map', '0:a',
                                    '-map', '1:v', '-c:a', 'libmp3lame', '-c:v', 'copy', '-disposition:v', 'attached_pic')),
                   ('covered.mp4', ('-f', 'lavfi', '-i', 'testsrc2=s=160x90:r=25:d=1', '-i', folder / 'cover.png',
                                    '-map', '0:v', '-map', '1:v', '-c:v:0', 'libx264', '-c:v:1', 'png',
                                    '-disposition:v:1', 'attached_pic'))):
    if not (folder / 'cover.png').exists():
        solid('#c02040', 120, 80).save(str(folder / 'cover.png'))
    run(*made, folder / name)
    cover = library.file_cover(folder / name)
    image = QImage.fromData(cover) if cover else QImage()
    check(f'{name}: the picture attached to it', (image.size().toTuple(), close(rgb(image.pixelColor(60, 40)), (192, 32, 64), 6)
                                                  if not image.isNull() else None), ((120, 80), True))
check('a file with none: nothing', library.file_cover(clip), None)
check('a file that is not there: nothing', library.file_cover(folder / 'nothing.mp4'), None)
session.VIDEO = {'filepath': str(folder / 'covered.mp4'), 'framerate': 25.0, 'duration': 1.0, 'width': 160, 'height': 90}
player.loadfile(str(folder / 'covered.mp4'))
check('opened', wait(5, lambda: media.mediaStatus() == QMediaPlayer.LoadedMedia), True)
check('its picture is the video, not the poster', player._graphics_video_item.nativeSize().toTuple(), (160.0, 90.0))
check('the poster among what it says of itself, as QMediaPlayer has it',
      wait(5, lambda: isinstance(player.metadata().value(QMediaMetaData.ThumbnailImage), QImage))
      and player.metadata().value(QMediaMetaData.ThumbnailImage).size().toTuple(), (120, 80))

print("a file's tags, in the preview")
session.VIDEO = {'filepath': str(tagged), 'framerate': 25.0, 'duration': 2.0, 'width': 160, 'height': 90}
player.loadfile(str(tagged))
check('opened', wait(5, lambda: media.mediaStatus() == QMediaPlayer.LoadedMedia), True)
check('its title', wait(5, lambda: player.metadata().value(QMediaMetaData.Title) == 'A walk in the park'), True)
check('its artist', player.metadata().value(QMediaMetaData.ContributingArtist), 'Someone')
check("its sound's bit rate", (player.metadata().value(QMediaMetaData.AudioBitRate) or 0) > 10000, True)
near('its length', player.metadata().value(QMediaMetaData.Duration), 2000, 100)
check('its size', player.metadata().value(QMediaMetaData.Resolution).toTuple(), (160, 90))
check('not on its side', player.metadata().value(QMediaMetaData.Orientation), QtVideo.Rotation.None_)

print("the file's own sound, until the sound engine has it")
device = player._audio_device
talkie = folder / 'sound.mp4'
session.VIDEO = {'filepath': str(talkie), 'framerate': 25.0, 'duration': 8.0, 'width': 160, 'height': 90}
player.loadfile(str(talkie))
check('opened', wait(5, lambda: media.mediaStatus() == QMediaPlayer.LoadedMedia), True)
check('its sound among the sound engine\'s tracks', wait(5, lambda: player._file_sound is not None), True)
if player._file_sound is not None:
    check('as a track of it', player._file_sound[0] in device.tracks, True)
    theirs = extracted(talkie)
    mixed = device.render_buffer(2.0, 3.0)
    near('what the sound engine plays: the sound ffmpeg extracts', float(np.abs(mixed - theirs[96000:144000]).max()), 0.0, 0.08)
    mixed = device.render_buffer(5.5, 6.0)
    near('and from another place', float(np.abs(mixed - theirs[264000:288000]).max()), 0.0, 0.08)
    track = player._file_sound[0]
    # The extracted sound comes: the sound engine has it, and the file's own is let go.
    device.original_track = device.generate_track()
    player.hand_sound_to_engine()
    check('let go when the extracted sound comes', (player._file_sound, track in device.tracks), (None, False))
    player.loadfile(str(talkie))        # as a proxy taking the video's place
    wait(1.0)
    check('not played again while the sound engine has the sound', player._file_sound, None)
    device.original_track = None
player.loadfile(str(flat))
wait(1.0)
check('a file with no sound: nothing', player._file_sound, None)

print('sound alone: its canvas, a layer over it')
song = folder / 'sound.mp3'
session.VIDEO = {'filepath': str(song), 'kind': 'audio', 'duration': 8.0}
picture = builtin.image_settings({'data': __import__('base64').b64encode(encoded(solid('#0000ff', 40, 40), 'PNG')).decode('ascii'),
                                  'name': 'blue.png', 'width': 40, 'height': 40})
image_layer = dict(cue_kinds.new_video_layer(1.0, 2.0, layer=1, region={'x': 0.0, 'y': 0.0, 'w': 0.25, 'h': 0.25}),
                   id='image')
video_layer_chain.set_effects(image_layer, [video_layer_chain.new_entry(builtin.IMAGE, picture)])
session.SUBTITLE = Subtitle(segments=cue_ids.ensure_ids([image_layer]))
session.SUBTITLE.canvas = canvas.default()
canvas.apply(session.VIDEO, session.SUBTITLE.canvas)
canvas_rate = session.VIDEO['framerate']
del seen[:]
on_canvas = []
media.frameChanged.connect(
    lambda frame: on_canvas.append((frame.number, rgb(QColor(frame.image.pixel(40, 22))))))
player.loadfile(str(song))
check('opened', wait(5, lambda: media.mediaStatus() == QMediaPlayer.LoadedMedia), True)
check('said to have no picture', media.hasVideo(), False)
check('a frame of its canvas comes', wait(5, lambda: bool(on_canvas)), True)
check('its sound through the sound engine', wait(5, lambda: player._file_sound is not None), True)
wait(0.6)
check('the canvas\'s shape, the size it is drawn', player._last_video_frame.size().toTuple(), (320, 180))
BLUE = (0, 0, 255)


def blue_as_it_should(frames):
    """The canvas frames that are not whole: the layer missing inside its time, or there outside it."""
    first, last = round(1.0 * canvas_rate), round(2.0 * canvas_rate)
    return [(number, color) for number, color in frames if close(color, BLUE) != (first <= number < last)]


player.seek(1.5)
check('inside the layer\'s time: it is on the canvas', wait(5, lambda: on_canvas[-1][0] == int(1.5 * canvas_rate)
                                                          and close(on_canvas[-1][1], BLUE)), True)
grab = player.grab().toImage()
check('and on screen', close(rgb(grab.pixelColor(40, 22)), BLUE), True)
wait(0.6)
player.seek(3.0)
check('outside it: the canvas alone', wait(5, lambda: on_canvas[-1][0] == int(3.0 * canvas_rate)
                                           and not close(on_canvas[-1][1], BLUE)), True)
wait(0.6)
player.seek(0.5)
wait(5, lambda: on_canvas[-1][0] == int(0.5 * canvas_rate))
wait(0.6)
del on_canvas[:]
player.play()
wait(2.2)
player.pause()
wait(0.3)
numbers = [number for number, _color in on_canvas]
print(f'  played over the layer: frames {numbers[0] if numbers else None} to {numbers[-1] if numbers else None}')
check('played through the layer\'s time', bool(numbers) and numbers[0] <= 20 and numbers[-1] >= 55, True)
check('each frame once, in order', numbers, sorted(set(numbers)))
check('every frame whole: the layer on the canvas in its time, and only then', blue_as_it_should(on_canvas), [])
ends = []
media.mediaStatusChanged.connect(lambda status: ends.append(status) if status == QMediaPlayer.EndOfMedia else None)
wait(0.6)
player.seek(7.2)
wait(5, lambda: on_canvas[-1][0] == int(7.2 * canvas_rate))
wait(0.6)
player.play()
wait(0.3)
# The preview stops a frame or two short of the end, on both players.
check('played to its end: it stops there', wait(5, player.is_paused), True)
check('a frame or two short of it', 7.85 <= media.position() / 1000.0 <= 8.0, True)
check('without the end said: nothing is done about it', ends, [])
wait(0.3)
check('its canvas still drawn', rgb(player.grab().toImage().pixelColor(160, 90)) != (0, 0, 0), True)
check('the frame of there, the last one out', on_canvas[-1][0] >= int(7.85 * canvas_rate), True)

print('a picture that cannot be decoded')
unavailable = []
player.picture_unavailable_signal.connect(lambda: unavailable.append(True))
session.SUBTITLE = Subtitle(segments=[])
# A video whose every packet is noise: it says it has a picture, and not a
# frame of it can be decoded. And one cut off right after its header.
noisy = folder / 'noisy.mkv'
run('-i', clip, '-c', 'copy', '-bsf:v', 'noise=amount=1', noisy)
cut = folder / 'cut.mkv'
cut.write_bytes(clip.read_bytes()[:700])
for name, path in (('every packet noise', noisy), ('cut off after its header', cut)):
    del unavailable[:]
    session.VIDEO = {'filepath': str(path), 'framerate': RATE, 'duration': 10.0, 'width': 640, 'height': 360}
    decoder = library.Decoder(str(path))
    started = time.perf_counter()
    try:
        while time.perf_counter() - started < 5 and decoder.showing(0.5, 100) is None:
            pass
        said = 'a frame, or nothing in five seconds'
    except RuntimeError:
        said = 'cannot be decoded'
    check(f'{name}: the decoder says so', said, 'cannot be decoded')
    check(f'{name}: and soon, having looked for a frame a few times only',
          (time.perf_counter() - started < 2.0, decoder.stats()['seeks'] <= 4), (True, True))
    decoder.close()
    player.loadfile(str(path))
    check(f'{name}: opened all the same', wait(5, lambda: media.mediaStatus() == QMediaPlayer.LoadedMedia), True)
    check(f'{name}: said to the person, once', (wait(5, lambda: bool(unavailable)), wait(0.5), unavailable)[2], [True])

print('closing')
player._video_layer_patches.close()
media.close()
done()

