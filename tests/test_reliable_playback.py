"""Playback nobody has to watch twice: every frame the preview shows has all
of its video layers, each its very frame's, and the picture never stands
still for long, on a machine that keeps up and on one that does not.

A real clip through the real preview, with two layers over it for most of
its time: one drawn from its stored render, and a video file, each a colour
that says which frame it is. Every frame put out while it plays is looked
at. Then the file is made slow on purpose, each of its frames taking longer
to decode than to show: with whole frames alone and no more, the picture
would stand still for as long as the layer lasts (it did, 2026-12-30). And
a jump while it plays, slow.

SUBTITLD_SRC runs it on another checkout's src/, to see it fail there.

Skipped without the library (packaging/video-engine/build.sh) or FFmpeg.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, shutil, subprocess, sys, tempfile, time
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['SUBTITLD_VIDEO_ENGINE'] = '1'
os.environ['SUBTITLD_BAKES'] = '0'       # the layers laid as they play (test_video_layer_bakes has the other)
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, os.environ.get('SUBTITLD_SRC') or str(Path(__file__).resolve().parents[1] / 'src'))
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
session.CONFIG = {'playback_speed': 1.0, 'videoplayer': {}, 'scrub_copies': False}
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

# A file as slow as asked: each frame decoded takes this long.
slow = {'seconds': 0.0}
frame_at = library.Decoder.frame_at


def slowly(self, seconds, into, stride, wait_ms=0):
    if slow['seconds'] and self.path == film and self.decoded_at != seconds:
        time.sleep(slow['seconds'])
        self.decoded_at = seconds
    return frame_at(self, seconds, into, stride, wait_ms)


library.Decoder.decoded_at = None
library.Decoder.frame_at = slowly

from subtitld.interface import preview_panel
player = preview_panel.PlayerWidget()
player.resize(W, H)
player.show()
media = player._media_player
player.loadfile(clip)
check('opened, on the engine', (wait(10, lambda: media.mediaStatus() == QMediaPlayer.LoadedMedia), player._engine),
      (True, True))
wait(10, lambda: bool(player._video_layer_patches.render_keys()))
seen = []


def looked(frame):
    image = frame.toImage()
    at = lambda x: QColor(image.pixel(int(x * image.width()), int(0.25 * image.height()))).getRgb()[:3]
    seen.append((time.perf_counter(), frame.number, at(0.125), at(0.625)))


media.frameChanged.connect(looked)


def near(color, want):
    return all(abs(a - b) <= 3 for a, b in zip(color, want))


def wrong(late=False):
    """The frames shown that are not whole: (number, the file's colour, the
    store's). `late`: the file's picture may be an earlier one of its own."""
    out = []
    for _when, number, left, right in seen:
        inside = FIRST <= number < END
        want = ((255, 2 * (number - FIRST), 0), (0, 2 * (number - FIRST), 255)) if inside else ((64, 64, 64),) * 2
        own = near(left, want[0]) or (late and inside and near((left[0], 0, left[2]), (255, 0, 0))
                                      and left[1] <= want[0][1] + 3)
        if not (own and near(right, want[1])):
            out.append((number, left, right))
    return out


def play(start, seconds, jump=None):
    """Played from `start`: (how many frames came, the longest the picture stood still)."""
    player.pause()
    video_layer_media.close_all()       # nothing decoded before
    wait(0.6)
    player.seek(start)
    wait(8, lambda: player._last_video_frame is not None and player._last_video_frame.number == round(start * RATE))
    wait(0.4)
    del seen[:]
    began = time.perf_counter()
    player.play()
    if jump is None:
        wait(seconds)
    else:
        wait(seconds / 2)
        player.seek(jump)
        wait(seconds / 2)
    player.pause()
    times = [began] + [item[0] for item in seen] + [time.perf_counter()]
    return len(seen), max(b - a for a, b in zip(times, times[1:]))


print('a machine that keeps up')
count, still = play(0.0, 5.0)
print(f'  {count} frames, the longest standstill {still * 1000:.0f} ms')
check('every frame shown is whole', wrong(), [])
check('nearly all of them shown', count >= 130, True)
check('the picture never stands still', still < 0.35, True)
check('no layer given up on', media.stats()['gave_up'], 0)

def behind():
    """Of the frames shown, how far the file's picture is behind, at most (in frames)."""
    return max(number - FIRST - left[1] / 2 for _when, number, left, _right in seen if FIRST <= number < END)


# The picture does not wait for the file: it goes on with the file's picture
# before, and never with none (what is under it would flicker through). It
# stood still for seconds, the sound going on (2026-12-30).
for title, seconds in (('two thirds of the speed it plays', 0.05), ('a tenth of it', 0.3)):
    print(f'one that does not: the file decodes at {title}')
    slow['seconds'] = seconds
    count, still = play(0.0, 5.0)
    print(f'  {count} frames, the longest standstill {still * 1000:.0f} ms, the file {behind():.0f} frames behind at most')
    check('every frame shown has the file on it, its own picture or one before', wrong(late=True), [])
    check('the picture goes on', (count >= 90, still < 0.7), (True, True))
    check('where playback is', seen[-1][1] >= 135, True)
    numbers = [item[1] for item in seen]
    check('in order, none twice', numbers == sorted(set(numbers)), True)
    check('no layer given up on', media.stats()['gave_up'], 0)
    player.seek(100.5 / RATE)
    del seen[:]
    wait(8, lambda: seen and seen[-1][1] == 100)
    wait(0.5)
    check('paused, its very own picture', (seen[-1][1], wrong()), (100, []))

print('and a jump while it plays so')
slow['seconds'] = 0.05
count, still = play(0.6, 3.0, jump=2.6)
print(f'  {count} frames, the longest standstill {still * 1000:.0f} ms')
check('every frame shown has the file on it', wrong(late=True), [])
check('the picture goes on from there', (sum(number >= 78 for number in [item[1] for item in seen]) >= 20, still < 1.0),
      (True, True))
check('no layer given up on', media.stats()['gave_up'], 0)

print('a reader left behind (the preview was another size) leaves the computer to the one asked')
player.pause()
video_layer_media.close_all()
wait(0.5)
left = video_layer_media.reader(film, settings, RATE, (160, 90))
left.frame(0)
wait(0.15)
used = video_layer_media.reader(film, settings, RATE, (80, 90))
until = time.monotonic() + 1.5
number = 0
while time.monotonic() < until:
    used.frame(number, 0)
    number += 1
    wait(0.03)
kept = len(left.images)
check('it stopped decoding ahead', kept <= 12, True)
check('asked again, it goes on', (wait(3, lambda: left.frame(40)[1]), len(left.images) > kept), (True, True))
done()
