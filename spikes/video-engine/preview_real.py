"""The real preview in a real window with the real sound device, on
QMediaPlayer or on the engine (VIDEO_ENGINE_PLAN.md, M1): how late the GUI
thread runs while it plays, how far each frame is from the sound heard, and
how long a paused seek takes to show its frame.

    preview_real.py qt|engine VIDEO SOUND.wav [OUT.png]

SOUND.wav is the video's sound at 48 kHz, as the app extracts it; it plays
at no volume. Set SUBTITLD_VIDEO_LIBRARY to try another build of the library.
"""
import json, os, statistics, sys, tempfile, time
from pathlib import Path
mode, video, sound = sys.argv[1:4]
shot = sys.argv[4] if len(sys.argv) > 4 else None
os.environ['SUBTITLD_VIDEO_ENGINE'] = '1' if mode == 'engine' else '0'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from PySide6.QtCore import QEventLoop, QTimer, Qt
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import session
from subtitld.modules.segment import Subtitle
from subtitld.interface import preview_panel

session.SUBTITLE = Subtitle({'segments': [], 'selected': None, 'position': 0.0})
session.VIDEO = {}
session.CONFIG = {'playback_speed': 1.0, 'videoplayer': {}}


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


player = preview_panel.PlayerWidget()
player.setWindowTitle(f'preview on {mode}')
player.resize(1280, 720)
player.show()
device = player._audio_device
track = device.generate_track()
track.add_clip(device.load_clip(device.load_audio(sound)))
track.gain = 0.0
device.add_track(track)
player.hand_sound_to_engine()
player.loadfile(video)
frames = []


def frame_time():
    frame = player._last_video_frame
    return None if frame is None or not frame.isValid() else frame.startTime() / 1_000_000


def note(*_args):
    at = frame_time()
    if at is not None and player.is_playing() and device.playing:
        frames.append((at, device.heard_position))


if player._engine:
    player._media_player.frameChanged.connect(note)
else:
    player._graphics_video_item.videoSink().videoFrameChanged.connect(note)
wait(5, lambda: frame_time() is not None)
wait(1.0)
rate = player._frame_rate()

# Paused seeks, each to the middle of a frame far from the last.
seeks = []
for spot in (37.3, 5.1, 80.7, 20.2, 61.9, 44.4):
    target = (int(spot * rate) + 0.5) / rate
    wait(0.6)           # not a scrub
    started = time.perf_counter()
    player.seek(target)
    got = wait(5, lambda: frame_time() is not None and abs(frame_time() - int(spot * rate) / rate) < 0.2 / rate)
    seeks.append({'ms': round((time.perf_counter() - started) * 1000, 1), 'exact': bool(got),
                  'off_frames': None if frame_time() is None else round((frame_time() - int(spot * rate) / rate) * rate, 2)})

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
    last[0] = now


timer.timeout.connect(tick)
player.play()
wait(1.0)       # past the start
del frames[:]
timer.start()
wait(8.0)
timer.stop()
if shot:
    player.grab().save(shot)
player.pause()
wait(0.5)
times = [at for at, _heard in frames]
result = {
    'mode': mode, 'video': os.path.basename(video), 'rate': rate,
    'sound_device': device.stream is not None,
    'frames_in_8s': len(times), 'different_frames': len(set(times)),
    'gui_late_ms': spread(late),
    'picture_minus_sound_ms': spread([(at - heard) * 1000 for at, heard in frames]),
    'paused_seeks': seeks,
    'frame_where_it_stopped_off_by_frames': round((frame_time() - player.picture_position()) * rate, 2),
}
if player._engine:
    result['engine'] = player._media_player.stats()
    from subtitld.modules.video_engine import library
    result['library'] = library.version()
print(json.dumps(result), flush=True)
player.unload()
os._exit(0)
