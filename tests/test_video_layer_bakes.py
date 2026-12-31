"""Bakes: stretches of the preview with their video layers in them, made in
the background and played in the layers' place (modules.video_layer_bakes).

A real clip through the real preview, with a layer drawn from its stored
render and one that is a video file, each a colour that says which frame it
is: a baked frame a frame off, or with a layer missing, is told by looking
at it. Baked by the real helper process.

Skipped without the library (packaging/video-engine/build.sh) or FFmpeg.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, shutil, subprocess, sys, tempfile, time
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['SUBTITLD_VIDEO_ENGINE'] = '1'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtCore import QBuffer, QByteArray, QEventLoop, QIODevice, QTimer
from PySide6.QtGui import QColor, QImage
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import QApplication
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


if not shutil.which('ffmpeg') or library.load() is None:
    print('  [SKIP] no FFmpeg, or no library:', library.error())
    done()


def no_device(**_kwargs):
    raise audioengine.sd.PortAudioError('no device in the test')


audioengine.sd.OutputStream = no_device
W, H, RATE = 320, 180, 30.0
FIRST, END = 15, 135                    # the layers' frames, of 180
folder = Path(tempfile.mkdtemp())


def made(name, source, *codec):
    subprocess.run(['ffmpeg', '-nostdin', '-y', '-v', 'error', '-f', 'lavfi', '-i', source, *codec, str(folder / name)],
                   check=True)
    return str(folder / name)


clip = made('clip.mkv', f'color=c=0x404040:s={W}x{H}:r=30:d=6', '-c:v', 'ffv1', '-g', '15')
# Its frame N is red 255, green 2N, a keyframe every 18 as FFmpeg's own FFV1 files may have.
film = made('film.mkv', f"nullsrc=s=80x90:r=30:d=4,format=gbrp,geq=r=255:g='2*N':b=0", '-c:v', 'ffv1', '-g', '18')
session.CONFIG = {'playback_speed': 1.0, 'videoplayer': {}, 'scrub_copies': True}
session.VIDEO = {'filepath': clip, 'framerate': RATE, 'duration': 6.0, 'width': W, 'height': H}


def layer(name, effect, settings, level, region):
    cue = dict(cue_kinds.new_video_layer(FIRST / RATE, END / RATE, layer=level, region=region), id=name)
    video_layer_chain.set_effects(cue, [video_layer_chain.new_entry(effect, settings)])
    return cue


settings, _error = video_layer_media.probe(film)
session.SUBTITLE = Subtitle(segments=cue_ids.ensure_ids([
    layer('stored', 'a/b', {}, 1, {'x': 0.5, 'y': 0.0, 'w': 0.25, 'h': 0.5}),
    layer('film', builtin.VIDEO, settings, 2, {'x': 0.0, 'y': 0.0, 'w': 0.25, 'h': 0.5})]))
segments = session.SUBTITLE.segments
fingerprint = video_layers.media_fingerprint(clip)
key = video_layers.render_key(segments[0], segments, fingerprint, RATE)
store = video_layer_store.for_media(fingerprint)
store.begin(key, 'a/b', RATE, W, H, FIRST, END)
for frame in range(FIRST, END):
    picture = QImage(80, 90, QImage.Format_ARGB32)
    picture.fill(QColor(0, 2 * (frame - FIRST), 255))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    picture.save(buffer, 'PNG')
    store.add(key, frame, (160, 0, 80, 90), bytes(data))
store.finish(key, 'stored')
video_layer_render.forget_states()

from subtitld.interface import preview_panel
from subtitld.modules import video_layer_bakes as bakes
bakes.REST_MS = 200
player = preview_panel.PlayerWidget()
player.resize(W, H)
player.show()
media, patches = player._media_player, player._video_layer_patches
baker = patches.baker
baker.timer.setInterval(200)
player.loadfile(clip)
check('opened, on the engine', (wait(10, lambda: media.mediaStatus() == QMediaPlayer.LoadedMedia), player._engine),
      (True, True))
wait(10, lambda: bool(patches.render_keys()))
seen = []


def looked(frame):
    image = frame.toImage()
    at = lambda x: QColor(image.pixel(int(x * image.width()), int(0.25 * image.height()))).getRgb()[:3]
    seen.append((time.perf_counter(), frame.number, at(0.125), at(0.625), at(0.4), frame.key))


media.frameChanged.connect(looked)


def near(color, want, by=5):
    return all(abs(a - b) <= by for a, b in zip(color, want))


def wrong(film_there=lambda number: True):
    """The frames shown that are not whole, or have another frame's layers."""
    out = []
    for _when, number, left, right, bare, key in seen:
        inside = FIRST <= number < END
        want = ((255, 2 * (number - FIRST), 0), (0, 2 * (number - FIRST), 255)) if inside else ((64, 64, 64),) * 2
        want = want if film_there(number) else ((64, 64, 64), want[1])
        if not (near(left, want[0]) and near(right, want[1]) and near(bare, (64, 64, 64), 3)):
            out.append((number, left, right, bare))
    return out


def came_from_bakes():
    return sum(str(key[:1]) == "('baked',)" for *_rest, key in seen)


def play(start, seconds):
    player.pause()
    player.seek(start)
    wait(8, lambda: player._last_video_frame is not None and player._last_video_frame.number == round(start * RATE))
    wait(0.3)
    del seen[:]
    began = time.perf_counter()
    player.play()
    wait(seconds)
    player.pause()
    times = [began] + [item[0] for item in seen] + [time.perf_counter()]
    return len(seen), max(b - a for a, b in zip(times, times[1:]))


def baked(seconds=40):
    baker.touch()
    return wait(seconds, lambda: not baker.busy() and not baker.again)


def pieces():
    return [(piece.first, piece.end, piece.ready()) for piece in patches.scene().pieces()]


print('the layers are baked, by a helper')
patches.scene().pieces()
check('to be rendered, for the timeline to show', patches.rendering(), [(0.5, 4.5, False)])
told = []
baker.changed.connect(lambda: told.append(patches.rendering()))
check('done', baked(), True)
check('said to be made while it is, and then nothing left',
      ([(0.5, 4.5, True)] in told, patches.rendering(), told[-1:]), (True, [], [[]]))
check('all of their frames', pieces(), [(15, 135, True)])
folder_of = Path(str(session.PATH_SUBTITLD_DATA_PROXY))
check('nothing left half made', [path.name for path in folder_of.iterdir() if path.name.endswith('.part')], [])

print('the video played while it is at work: it rests, and goes on after')
path = Path(patches.scene().pieces()[0].path)
path.unlink()
bakes._made.clear()
baker.touch()
check('at work', wait(10, lambda: baker.process is not None), True)
player.seek(0.0)
player.play()
wait(3.0)
check('not done while it plays', (baker.process is not None, path.exists()), (True, False))
check('it waits then, it is not being made', patches.rendering(), [(0.5, 4.5, False)])
player.pause()
check('done after', (wait(20, lambda: not baker.busy()), pieces()), (True, [(15, 135, True)]))

print('and played: every frame its own, from the bake, in and out of it')
count, still = play(0.0, 5.2)
print(f'  {count} frames, {came_from_bakes()} from the bake, the longest standstill {still * 1000:.0f} ms')
check('every frame shown is whole, with its own layers', wrong(), [])
check('the bake is what played', came_from_bakes() >= 100, True)
check('the picture never stands still', still < 0.35, True)

print('paused, a frame is the video with its layers laid on it')
player.seek(2.0)
wait(5, lambda: player._last_video_frame is not None and player._last_video_frame.number == 60)
wait(0.3)
del seen[:]
player.play()
wait(0.6)
player.pause()
check('played from the bake', came_from_bakes() > 5, True)
check('and then not', wait(5, lambda: str(player._last_video_frame.key[:1]) != "('baked',)"), True)
check('the same frame, whole', wrong(), [])

print('a layer changed: its bake is not played, at once, and another is made')
before = {piece.path for piece in patches.scene().pieces()}
baker.close()                           # (nothing baked meanwhile)
segments[1]['end'] = 3.0
patches.changed.emit()
check('none is ready', pieces(), [(15, 135, False)])
count, still = play(1.0, 3.0)
check('the change shows', wrong(lambda number: number < 90), [])
check('nothing came from a bake', came_from_bakes(), 0)
baker.closed = False
check('made again', (baked(), pieces()), (True, [(15, 135, True)]))
count, still = play(1.0, 3.0)
check('and played', (wrong(lambda number: number < 90), came_from_bakes() >= 60), ([], True))
segments[1]['end'] = END / RATE
patches.changed.emit()
check('undone, the one from before is there', {piece.path for piece in patches.scene().pieces()} == before
      and pieces() == [(15, 135, True)], True)

print('a control being dragged, or a render not made: the layers as they are')
builtin.preview('x', {'a': 1})
check('no bake while something is tried', patches.scene().pieces(), [])
builtin.end_preview()
other = layer('unmade', 'a/b', {'n': 2}, 3, {'x': 0.8, 'y': 0.5, 'w': 0.1, 'h': 0.1})
segments.append(other)
patches.changed.emit()
check('nor with a layer whose render is not made', patches.scene().pieces(), [])
segments.remove(other)
patches.changed.emit()

print('a bake that cannot be read: the layers laid as they play')
path = Path(patches.scene().pieces()[0].path)
path.write_bytes(b'not a video')
baker.close()
player.loadfile(clip)                   # (the one open is let go)
wait(10, lambda: media.mediaStatus() == QMediaPlayer.LoadedMedia)
wait(0.5)
count, still = play(1.0, 2.0)
check('every frame whole', (wrong(), count > 40, came_from_bakes()), ([], True, 0))
path.unlink()
bakes._failed.clear()
baker.closed = False
check('made again', (baked(), pieces()), (True, [(15, 135, True)]))

print('the file under a layer decodes slower than it plays: no matter, once baked')
frame_at = library.Decoder.frame_at


def slowly(self, seconds, into, stride, wait_ms=0):
    if self.path == film:
        time.sleep(0.05)
    return frame_at(self, seconds, into, stride, wait_ms)


library.Decoder.frame_at = slowly
video_layer_media.close_all()
count, still = play(0.0, 5.2)
print(f'  {count} frames, the longest standstill {still * 1000:.0f} ms')
check('every frame shown is whole', wrong(), [])
check('nearly all of them, and none waited for', (count >= 135, still < 0.35), (True, True))

print('switched off with the scrub copies')
session.CONFIG['scrub_copies'] = False
count, still = play(1.0, 1.0)
check('not played', came_from_bakes(), 0)
check('and nothing said to be rendered', patches.rendering(), [])
baker.close()
done()
