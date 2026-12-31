"""A video file laid over the video (video_layer_builtin.VIDEO): the picture
drawn for a frame is that frame's own, wherever playback jumps.

What was drawn was kept by the decoded frame's place in memory, which the
next frame decoded may be given once the first is let go: an old picture
passed for a new one (2026-12-30).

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
folder = Path(tempfile.mkdtemp())


def made(name, source, *codec):
    subprocess.run(['ffmpeg', '-nostdin', '-y', '-v', 'error', '-f', 'lavfi', '-i', source, *codec, str(folder / name)],
                   check=True)
    return str(folder / name)


clip = made('clip.mkv', f'color=c=0x404040:s={W}x{H}:r=30:d=6', '-c:v', 'ffv1', '-g', '15')
# Its frame N is red 255, green 37 N round 256: no two near each other alike.
film = made('film.mkv', "nullsrc=s=80x90:r=30:d=20,format=gbrp,geq=r=255:g='mod(37*N,256)':b=0", '-c:v', 'ffv1', '-g', '6')
FIRST, END = 15, 615
session.CONFIG = {'playback_speed': 1.0, 'videoplayer': {}, 'scrub_copies': False}
session.VIDEO = {'filepath': clip, 'framerate': RATE, 'duration': 6.0, 'width': W, 'height': H}
settings, _error = video_layer_media.probe(film)
cue = dict(cue_kinds.new_video_layer(FIRST / RATE, END / RATE, layer=1, region={'x': 0.0, 'y': 0.0, 'w': 0.25, 'h': 0.5}),
           id='film')
video_layer_chain.set_effects(cue, [video_layer_chain.new_entry(builtin.VIDEO, settings)])
session.SUBTITLE = Subtitle(segments=cue_ids.ensure_ids([cue]))

from subtitld.interface import video_layer_patches
import random
painter = video_layer_patches.PatchPainter()
painter.for_engine()
painter._media()
wait(5, lambda: painter.fingerprint is not None)
scene = painter.scene()


def film_at(number, playing=False):
    """The green of the film's picture for frame `number`, as the plan has it."""
    limit = time.monotonic() + 5
    while time.monotonic() < limit:
        plan = scene.plan(number, playing, (W, H))
        if not plan.pending:
            image = plan.items[-1][4]
            return image.pixelColor(image.width() // 8, image.height() // 4).green()
        wait(0.002)
    return None


print('jumps about: each frame has the film\'s own frame')
rng, bad = random.Random(3), []
for _jump in range(400):
    number = rng.randrange(FIRST, END)
    green, own = film_at(number), 37 * (number - FIRST) % 256
    if green is None or abs(green - own) > 3:
        bad.append((number, green, own))
    wait(0.03)                          # frames after it are decoded ahead, and the oldest let go
print('  wrong', len(bad), 'of 400', bad[:6])
check('none is another frame\'s', len(bad), 0)
painter.close()
done()
