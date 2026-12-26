"""The real preview in a real window with the real sound device, on
QMediaPlayer or on the engine (VIDEO_ENGINE_PLAN.md, M3): a dragged
playhead, a repeated stretch, half speed, and the file's own sound before
the sound engine has it.

    preview_more.py qt|engine VIDEO [SOUND.wav] [REPEAT_AT]

With SOUND.wav (the video's sound at 48 kHz, as the app extracts it) the
sound engine plays that, as it does once the extraction is done; without it
(or "-"), the player plays the file's sound itself, as it does until then.
Either way at no volume. Set SUBTITLD_VIDEO_LIBRARY to try
another build of the library. REPEAT_AT: where the repeated stretch starts,
in seconds (far after a keyframe is the hard case: all the frames from the
keyframe are decoded each time round).
"""
import json, os, sys, tempfile, time
from pathlib import Path
mode, video = sys.argv[1:3]
sound = sys.argv[3] if len(sys.argv) > 3 and sys.argv[3] != '-' else None
repeat_at = float(sys.argv[4]) if len(sys.argv) > 4 else None
os.environ['SUBTITLD_VIDEO_ENGINE'] = '1' if mode == 'engine' else '0'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import scrub_copy, session
from subtitld.modules.segment import Subtitle
from subtitld.interface import preview_panel, timeline

session.SUBTITLE = Subtitle({'segments': [], 'selected': None, 'position': 0.0})
session.VIDEO = {'filepath': video}
session.CONFIG = {'playback_speed': 1.0, 'videoplayer': {}}


def wait(seconds, until=lambda: False):
    deadline = time.monotonic() + seconds
    loop = QEventLoop()
    while time.monotonic() < deadline and not until():
        QTimer.singleShot(2, loop.quit)
        loop.exec()
    return until()


def spread(values):
    values = sorted(values)
    if not values:
        return None
    pick = lambda q: round(values[min(len(values) - 1, int(q * len(values)))], 1)
    return {'p50': pick(0.5), 'p95': pick(0.95), 'max': round(values[-1], 1), 'n': len(values)}


player = preview_panel.PlayerWidget()
player.setWindowTitle(f'preview on {mode}')
player.resize(1280, 720)
player.show()
device = player._audio_device
if sound:
    track = device.generate_track()
    track.add_clip(device.load_clip(device.load_audio(sound)))
    track.gain = 0.0
    device.add_track(track)
    device.original_track = track
    player.hand_sound_to_engine()
player.loadfile(video)


def frame_time():
    frame = player._last_video_frame
    return None if frame is None or not frame.isValid() else frame.startTime() / 1_000_000


wait(8, lambda: frame_time() is not None)
wait(1.0)
if not sound:
    # The file's own sound, at no volume: the engine's is a track of the sound engine, Qt's its own output.
    if player._engine:
        wait(5, lambda: player._file_sound is not None)
        if player._file_sound is not None:
            player._file_sound[0].gain = 0.0
    elif player._audio_output is not None:
        player._audio_output.setVolume(0.0)
rate = player._frame_rate()
length = player._media_player.duration() / 1000.0
result = {'mode': mode, 'video': os.path.basename(video), 'rate': rate, 'sound_device': device.stream is not None,
          'sound': 'extracted' if sound else 'the file\'s own, by the player'}

# -- a dragged playhead ------------------------------------------------------
started = time.perf_counter()
wait(180, lambda: scrub_copy.ready(video))
result['scrub_copy_made_in_s'] = round(time.perf_counter() - started, 1)
wait(1.0)


def drag(start, end, seconds, every=1 / 60):
    """The playhead dragged from `start` to `end` in `seconds`, a seek each
    sixtieth of a second as the mouse sends them: how many pictures were
    seen, the longest the picture stood still, how far the picture was
    behind the hand, and how long after the hand stopped its frame came."""
    wait(0.6)
    steps = int(seconds / every)
    pictures, behind, last, last_at, stood = [], [], None, time.perf_counter(), 0.0
    begun = time.perf_counter()
    for step in range(steps + 1):
        place = start + (end - start) * step / steps
        player.seek(place)
        wait(max(0.0, begun + (step + 1) * every - time.perf_counter()))
        shown = player._picture_time()
        now = time.perf_counter()
        if shown != last:
            pictures.append(shown)
            stood, last, last_at = max(stood, now - last_at), shown, now
        behind.append(abs(place - shown) * 1000)
    rested = time.perf_counter()
    want = int(end * rate + 1e-6) / rate
    own = wait(5, lambda: not player._scrubber.active() and player._scrubber.image is None and frame_time() is not None
               and abs(frame_time() - want) < 3.0 / rate)
    took = time.perf_counter() - rested
    return {'seeks': steps + 1, 'pictures': len(pictures), 'per_second': round(len(pictures) / seconds, 1),
            'longest_still_ms': round(stood * 1000), 'picture_from_hand_ms': spread(behind[1:]),
            'own_frame_after_rest_ms': round(took * 1000) if own else None,
            'own_frame_off_by_frames': round((frame_time() - want) * rate, 2) if own else None}


result['drag_fast'] = drag(length * 0.1, length * 0.8, 3.0)
result['drag_back'] = drag(length * 0.8, length * 0.2, 3.0)
result['drag_slow'] = drag(length * 0.3, length * 0.3 + 2.0, 3.0)

# -- a repeated stretch ------------------------------------------------------


class Window:
    preview_panel_player = player


frames = []


def note(*_args):
    at = frame_time()
    if at is not None:
        frames.append((time.perf_counter(), at, device.heard_position))


if player._engine:
    player._media_player.frameChanged.connect(note)
else:
    player._graphics_video_item.videoSink().videoFrameChanged.connect(note)
session.CONFIG.update(repeat_activated=True, playback_repeat_duration=2.0, playback_repeat_times=3)
begin = round(length * 0.45) if repeat_at is None else repeat_at
result['repeat_from'] = begin
wait(0.6)
player.seek(float(begin))
wait(5, lambda: frame_time() is not None and abs(frame_time() - begin) < 1.5 / rate)
wait(1.0)
session.REPEAT_DURATION_BUFFER = []
timeline.apply_repeat(Window)
del frames[:]
turns = []
player.play()
deadline = time.monotonic() + 9
while time.monotonic() < deadline and len(turns) < 2:
    wait(0.03)          # the timeline's own check runs at its repaint, 30 times a second
    before = len(session.REPEAT_DURATION_BUFFER)
    if timeline.apply_repeat(Window) and len(session.REPEAT_DURATION_BUFFER) == before - 1:
        turns.append(time.perf_counter())
wait(1.0)
player.pause()
session.CONFIG['repeat_activated'] = False
session.REPEAT_DURATION_BUFFER = []
stalls = []
for turned in turns:
    # From the last frame of the stretch's end to the first of its start.
    after = [(at, shown, heard) for at, shown, heard in frames if at > turned and shown < begin + 1.0]
    before = [(at, shown, heard) for at, shown, heard in frames if at <= turned or shown >= begin + 1.0]
    before = [item for item in before if not after or item[0] < after[0][0]]
    if after and before:
        # How long the picture is off the sound after the turn: frames more than a frame and a half from it.
        off = [at for at, shown, heard in after[:int(rate)] if abs(shown - heard) > 1.5 / rate]
        stalls.append({'picture_stood_ms': round((after[0][0] - before[-1][0]) * 1000),
                       'first_frame_after': round((after[0][1] - begin) * rate, 1),
                       'back_with_the_sound_after_ms': round((off[-1] - turned) * 1000) if off else 0})
result['repeat_turns'] = stalls

# -- half speed --------------------------------------------------------------
wait(0.6)
player.seek(length * 0.6)
wait(2.0)
session.CONFIG['playback_speed'] = 0.5
player.update_speed()
player.play()
wait(1.0)
del frames[:]
wait(4.0)
player.pause()
session.CONFIG['playback_speed'] = 1.0
player.update_speed()
shown = [item[1] for item in frames]
result['half_speed'] = {'frames_in_4s': len(shown), 'different': len(set(shown)), 'wanted': round(4 * rate * 0.5),
                        'picture_minus_sound_ms': spread([(at - heard) * 1000 for _when, at, heard in frames])}

# -- twice as fast ------------------------------------------------------------
wait(0.6)
player.seek(length * 0.5)
wait(2.0)
session.CONFIG['playback_speed'] = 2.0
player.update_speed()
player.play()
wait(1.0)
del frames[:]
wait(4.0)
player.pause()
session.CONFIG['playback_speed'] = 1.0
player.update_speed()
shown = [item[1] for item in frames]
result['double_speed'] = {'frames_in_4s': len(shown), 'different': len(set(shown)), 'the_file_has': round(4 * rate * 2.0),
                          'picture_minus_sound_ms': spread([(at - heard) * 1000 for _when, at, heard in frames])}

# -- playing, the sound as said above ----------------------------------------
wait(0.6)
player.seek(length * 0.25)
wait(2.0)
player.play()
wait(1.0)
del frames[:]
wait(6.0)
player.pause()
wait(0.5)
shown = [item[1] for item in frames]
result['playing'] = {'frames_in_6s': len(shown), 'different': len(set(shown)), 'wanted': round(6 * rate),
                     'picture_minus_sound_ms': spread([(at - heard) * 1000 for _when, at, heard in frames]),
                     'tracks': len(device.tracks), 'file_sound': getattr(player, '_file_sound', None) is not None}
if player._engine:
    result['engine'] = player._media_player.stats()
    from subtitld.modules.video_engine import library
    result['library'] = library.version()
print(json.dumps(result), flush=True)
player.unload()
os._exit(0)
