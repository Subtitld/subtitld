"""Do video layers drop out of the picture while it plays? The real preview
in a real window with the real sound device, on QMediaPlayer or on the
engine (VIDEO_ENGINE_PLAN.md, M2).

    preview_layers.py qt|engine VIDEO SOUND.wav [OUT.png]

Over VIDEO, from 11 s to 18 s: eight layers of half a second one after
another, each drawn from a render in the store (a patch a frame); an
Image; a Video element that loops. Played from 10 s for 9 s, with SOUND.wav (the video's
sound at 48 kHz, as the app extracts it) at no volume.

- `qt`: for every frame of the video, as it is ready to be drawn, the
  preview's own question is asked, what to draw over it, and the answers
  counted where a layer that shows at that frame is not in it (its patch
  not read yet, its file not opened yet) or a Video's frame is not its
  own: the frames where the video shows through. (Asked at the frame and
  not counted at the paint: Wayland has a window that is covered painted
  seldom or never, so paints say little; `real_paints` tells how many
  there were.)
- `engine`: every frame the engine puts out is looked at, pixel by pixel
  where each layer draws: is each layer on it, and is it that very
  frame's? And the engine's own counts: frames late, how long the picture
  stood.

Both: how late the GUI thread runs meanwhile, and the memory in use before
and after. Prints one line of JSON.
Set SUBTITLD_VIDEO_LIBRARY to try another build of the library.
"""
import base64, json, os, subprocess, sys, tempfile, time
from pathlib import Path
mode, video, sound = sys.argv[1:4]
shot = sys.argv[4] if len(sys.argv) > 4 else None
os.environ['SUBTITLD_VIDEO_ENGINE'] = '1' if mode == 'engine' else '0'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from PySide6.QtCore import QBuffer, QByteArray, QEventLoop, QIODevice, QTimer, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import (cue_ids, cue_kinds, session, video_layer_builtin as builtin, video_layer_chain,
                              video_layer_media, video_layer_render, video_layer_store, video_layers)
from subtitld.modules.segment import Subtitle
from subtitld.interface import preview_panel


def wait(seconds, until=lambda: False):
    deadline = time.monotonic() + seconds
    loop = QEventLoop()
    while time.monotonic() < deadline and not until():
        QTimer.singleShot(5, loop.quit)
        loop.exec()
    return until()


def spread(values):
    values = sorted(values)
    if not values:
        return None
    pick = lambda q: round(values[min(len(values) - 1, int(q * len(values)))], 2)
    return {'p50': pick(0.5), 'p95': pick(0.95), 'p99': pick(0.99), 'max': round(values[-1], 2), 'n': len(values)}


def memory():
    """The process's memory in use, in MB (Linux)."""
    try:
        with open('/proc/self/status') as status:
            return next(round(int(line.split()[1]) / 1024) for line in status if line.startswith('VmRSS'))
    except (OSError, StopIteration):
        return None


def png(image):
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    image.save(buffer, 'PNG')
    return bytes(data)


probe = json.loads(subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                                   'stream=width,height,avg_frame_rate:format=duration', '-of', 'json', video],
                                  capture_output=True, check=True).stdout)
top, _slash, bottom = probe['streams'][0]['avg_frame_rate'].partition('/')
RATE = float(top) / float(bottom or 1)
session.CONFIG = {'playback_speed': 1.0, 'videoplayer': {}}
session.VIDEO = {'filepath': video, 'framerate': RATE, 'duration': float(probe['format']['duration']),
                 'width': int(probe['streams'][0]['width']), 'height': int(probe['streams'][0]['height'])}
folder = Path(tempfile.mkdtemp())

# Eight layers of half a second, each from its render: a patch over the
# middle of the picture, noise around a plain middle that says which frame
# it is (green) and which layer (blue).
# Their times are on the frame grid: off it, the old preview leaves a frame
# with neither layer where two meet (another matter than what is measured
# here: see interface.video_layer_patches).
HALF = int(RATE / 2)
FIRST = int(round(12.0 * RATE))
stored = [dict(cue_kinds.new_video_layer((FIRST + HALF * index) / RATE, (FIRST + HALF * (index + 1)) / RATE, layer=1,
                                         effect='a/b', region={'x': 0.3, 'y': 0.3, 'w': 0.4, 'h': 0.4}),
               id=f'stored{index}') for index in range(8)]
# An Image, top left.
blue = QImage(400, 200, QImage.Format_ARGB32)
blue.fill(QColor('#0000ff'))
image_layer = dict(cue_kinds.new_video_layer(11.0, 17.0, layer=2, region={'x': 0.0, 'y': 0.0, 'w': 0.3, 'h': 0.3}),
                   id='image')
video_layer_chain.set_effects(image_layer, [video_layer_chain.new_entry(builtin.IMAGE, builtin.image_settings(
    {'data': base64.b64encode(png(blue)).decode('ascii'), 'name': 'blue.png', 'width': 400, 'height': 200}))])
# A Video element of one second that loops, bottom left: each frame redder.
element = folder / 'element.mkv'
STEP = int(240 / RATE)
subprocess.run(['ffmpeg', '-nostdin', '-y', '-v', 'error', '-f', 'lavfi', '-i',
                f"nullsrc=s=320x180:r={RATE}:d=1,format=rgb24,geq=r='N*{STEP}':g=0:b=0", '-c:v', 'ffv1',
                '-pix_fmt', 'bgr0', str(element)], check=True)
looped = dict(video_layer_media.probe(str(element))[0], loop=True)
video_layer = dict(cue_kinds.new_video_layer(13.0, 17.5, layer=3, region={'x': 0.0, 'y': 0.6, 'w': 0.3, 'h': 0.4}),
                   id='video')
video_layer_chain.set_effects(video_layer, [video_layer_chain.new_entry(builtin.VIDEO, looped)])
session.SUBTITLE = Subtitle(segments=cue_ids.ensure_ids(stored + [image_layer, video_layer]))
segments = session.SUBTITLE.segments
stored, image_layer, video_layer = segments[:8], segments[8], segments[9]

fingerprint = video_layers.media_fingerprint(video)
width, height = video_layers.render_size(session.VIDEO['width'], session.VIDEO['height'])
box = (int(width * 0.3), int(height * 0.3), int(width * 0.4), int(height * 0.4))
store = video_layer_store.for_media(fingerprint)
noise = QImage(box[2], box[3], QImage.Format_ARGB32)
value = 1
for y in range(box[3]):
    for x in range(box[2]):
        value = (value * 1103515245 + 12345) & 0x7FFFFFFF
        noise.setPixel(x, y, 0xFF000000 | (value & 0xFFFFFF))
for index, cue in enumerate(stored):
    key = video_layers.render_key(cue, segments, fingerprint, RATE)
    first, end = video_layers.frame_range(cue, RATE)
    store.begin(key, 'a/b', RATE, width, height, first, end)
    for frame in range(first, end):
        patch = noise.copy()
        painter = QPainter(patch)
        painter.fillRect(box[2] // 4, box[3] // 4, box[2] // 2, box[3] // 2, QColor(255, frame % 256, 20 * index))
        painter.end()
        store.add(key, frame, box, png(patch))
    store.finish(key, cue['id'])
video_layer_render.forget_states()

player = preview_panel.PlayerWidget()
player.setWindowTitle(f'layers on {mode}')
player.resize(1280, 720)
player.show()
device = player._audio_device
track = device.generate_track()
track.add_clip(device.load_clip(device.load_audio(sound)))
track.gain = 0.0
device.add_track(track)
player.hand_sound_to_engine()
player.loadfile(video)
wait(5, lambda: player._last_video_frame is not None and player._last_video_frame.isValid())
wait(1.5)


def showing(number):
    """The ids of the layers that show at frame `number`."""
    return [cue['id'] for cue in segments if cue['start'] <= number / RATE < cue['end']]


painter = player._video_layer_patches
paints = []         # qt: (frame, layers that show, layers in the answer, a Video's frame not the very one)
out = []            # engine: (frame, what is wrong on it)

if not player._engine:
    walk, timed = painter._walk, painter._timed
    inexact, asking, drawn_at, real = [False], [False], [None], [0]

    def watched_timed(cue, frame, rate, first=None):
        found, key, exact = timed(cue, frame, rate, first)
        if not exact:
            inexact[0] = True
        return found, key, exact

    def watched_walk(at, frame, playing, shown):
        if not asking[0]:
            # A paint of the preview: the size it draws at is kept.
            drawn_at[0] = shown
            real[0] += 1 if player.is_playing() else 0
            return walk(at, frame, playing, shown)
        inexact[0] = False
        found, pending = walk(at, frame, playing, shown)
        number = video_layers.frame_of(at, RATE)
        paints.append((number, len(showing(number)), len(found), inexact[0]))
        return found, pending

    def ask():
        if player.is_playing():
            asking[0] = True
            try:
                painter.layers(player._picture_time(), playing=True, shown=drawn_at[0])
            finally:
                asking[0] = False

    painter._walk, painter._timed = watched_walk, watched_timed
    # A frame ready to draw has the preview painted: asked then, as the paint asks.
    player._frames.ready.connect(lambda: QTimer.singleShot(0, ask))
else:
    def look(frame):
        if not player.is_playing():
            return
        image, number, wrong = frame.image, frame.number, []
        wide, high = image.width(), image.height()
        here = showing(number)
        middle = QColor(image.pixel(wide // 2, high // 2)).getRgb()[:3]
        which = [cue['id'] for cue in stored if cue['id'] in here]
        if which:
            index = int(which[0][6:])
            if middle != (255, number % 256, 20 * index):
                wrong.append(('stored', middle))
        elif middle[0] == 255 and middle[2] % 20 == 0 and middle[2] <= 140:
            wrong.append(('stored where it is not', middle))
        corner = QColor(image.pixel(int(wide * 0.15), int(high * 0.15))).getRgb()[:3]
        if ('image' in here) != (corner == (0, 0, 255)):
            wrong.append(('image', corner))
        red = QColor(image.pixel(int(wide * 0.15), int(high * 0.8))).getRgb()[:3]
        if 'video' in here:
            first = video_layers.frame_of(video_layer['start'], RATE)
            if abs(red[0] - ((number - first) % int(RATE)) * STEP) > 3 or red[1] > 3 or red[2] > 3:
                wrong.append(('video', red, ((number - first) % int(RATE)) * STEP))
        out.append((number, wrong))

    player._media_player.frameChanged.connect(look)

wait(0.6)
player.seek(10.0)
wait(2)
late = []
last = [None]
timer = QTimer()
timer.setTimerType(Qt.PreciseTimer)
timer.setInterval(5)


def tick():
    now = time.perf_counter()
    if last[0] is not None:
        late.append((now - last[0]) * 1000 - 5)
        if late[-1] > 30:
            stalls.append((round(10.0 + now - began[0], 2), round(late[-1])))
    last[0] = now


timer.timeout.connect(tick)
before = dict(player._media_player.stats()) if player._engine else {}
stalls, began = [], [time.perf_counter()]      # (about where the playhead was, ms the GUI thread stood)
memory_before = memory()
player.play()
timer.start()
wait(9.0)
timer.stop()
if shot:
    player.grab().save(shot)
player.pause()
wait(0.5)

result = {'mode': mode, 'video': os.path.basename(video), 'rate': RATE, 'sound_device': device.stream is not None,
          'gui_late_ms': spread(late), 'gui_stalls_over_30ms': stalls,
          'memory_mb_before_and_after': [memory_before, memory()]}
if player._engine:
    stats = player._media_player.stats()
    numbers = [number for number, _wrong in out]
    bad = [(number, wrong) for number, wrong in out if wrong]
    result.update({
        'frames_out': len(numbers), 'different_frames': len(set(numbers)),
        'frames_with_layers': sum(1 for number in numbers if showing(number)),
        'frames_with_a_layer_missing_or_wrong': len(bad), 'first_wrong': bad[:5],
        'late': stats['late'] - before['late'], 'held_ms': round(stats['held_ms'] - before['held_ms'], 1),
        'gave_up': stats['gave_up'], 'engine': stats})
    from subtitld.modules.video_engine import library
    result['library'] = library.version()
else:
    with_layers = [item for item in paints if item[1]]
    missing = [item for item in with_layers if item[2] < item[1]]
    stale = [item for item in with_layers if item[3]]
    result.update({
        'frames_asked': len({item[0] for item in paints}),
        'frames_with_layers': len({item[0] for item in with_layers}),
        'frames_with_a_layer_missing': len({item[0] for item in missing}),
        'frames_with_the_video_layer_not_its_frame': len({item[0] for item in stale}),
        'frames_not_whole': len({item[0] for item in missing} | {item[0] for item in stale}),
        'real_paints': real[0], 'first_missing': missing[:8]})
print(json.dumps(result), flush=True)
player.unload()
os._exit(0)
