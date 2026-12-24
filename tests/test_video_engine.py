"""The video engine behind its switch (VIDEO_ENGINE_PLAN.md, M1): our own
decoder in place of QMediaPlayer in the real preview.

A real clip (FFmpeg lavfi, 30 frames a second, keyframes 5 s apart, each
frame's number drawn on it) through the library, the engine's player and
the preview: the frame under the playhead exactly, paused, stepped and
sought; playing on time's own clock (no sound device); the end of the file.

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
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication
from PySide6.QtMultimedia import QMediaMetaData, QMediaPlayer
app = QApplication([])
from subtitld.modules import audioengine, session, video_engine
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
    sys.exit(1 if fails else 0)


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

folder = Path(tempfile.mkdtemp())
clip = folder / 'clip.mkv'
subprocess.run([ffmpeg, '-nostdin', '-y', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=320x180:r=30:d=12',
                '-c:v', 'mpeg4', '-g', '150', '-q:v', '5', str(clip)], check=True)
# A transport stream: its time does not start at 0, and its sound starts
# a little before its picture.
stream = folder / 'stream.ts'
subprocess.run([ffmpeg, '-nostdin', '-y', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=320x180:r=30:d=3',
                '-f', 'lavfi', '-i', 'sine=d=3', '-c:v', 'mpeg4', '-g', '30', '-q:v', '5', '-c:a', 'aac',
                '-shortest', str(stream)], check=True)
sound = folder / 'sound.wav'
subprocess.run([ffmpeg, '-nostdin', '-y', '-v', 'error', '-f', 'lavfi', '-i', 'sine=d=3', str(sound)], check=True)

RATE = 30.0


def number(seconds):
    return None if seconds is None else int(round(seconds * RATE))


print('the decoder')
decoder = library.Decoder(str(clip), size=(160, 90))
check('its size', (decoder.width, decoder.height), (320, 180))
check('its rate', decoder.rate, RATE)
near('its length', decoder.duration, 12.0, 0.1)
check('its time starts at 0', decoder.start, 0.0)
memory = bytearray(160 * 90 * 4)
for frame in (0, 1, 200, 199, 37, 359):
    check(f'frame {frame}', number(decoder.frame_at((frame + 0.5) / RATE, memory, 160 * 4, wait_ms=5000)), frame)
check('a picture in the memory given', any(memory[:160 * 4 * 10]), True)
check('past the end, the last frame', number(decoder.frame_at(60.0, memory, 160 * 4, wait_ms=5000)), 359)
decoder.close()
decoder = library.Decoder(str(stream), size=(160, 90))
check('a stream that starts past 0', decoder.start > 1.0, True)
first = decoder.frame_at(0.0, memory, 160 * 4, wait_ms=5000)
near('its first frame as late as its sound is early, as QMediaPlayer has it', first, 0.023, 0.005)
near('a second on', decoder.frame_at(first + 1.0 + 0.5 / RATE, memory, 160 * 4, wait_ms=5000), first + 1.0, 0.001)
decoder.close()
try:
    library.Decoder(str(sound))
    check('a file with no picture', 'opened', 'NoVideo')
except library.NoVideo:
    check('a file with no picture', 'NoVideo', 'NoVideo')

print('the switch')
check('on by the environment', video_engine.enabled(), True)
os.environ['SUBTITLD_VIDEO_ENGINE'] = '0'
check('off by the environment', video_engine.enabled(), False)
del os.environ['SUBTITLD_VIDEO_ENGINE']
session.CONFIG = {}
check('off unless set', video_engine.enabled(), False)
session.CONFIG = {'video_engine': True}
check('on by the setting', video_engine.enabled(), True)

print('the preview on the engine')
from subtitld.interface import preview_panel
from subtitld.modules.video_engine import player as engine_player
session.CONFIG = {'video_engine': True, 'playback_speed': 1.0, 'videoplayer': {}}
player = preview_panel.PlayerWidget()
player.resize(320, 180)
player.show()
media = player._media_player
check('the player is the engine', type(media), engine_player.Player)
states = []
player.playing_changed.connect(states.append)
unavailable = []
player.picture_unavailable_signal.connect(lambda: unavailable.append(True))


def shown():
    frame = player._last_video_frame
    return None if frame is None else number(frame.startTime() / 1_000_000)


player.loadfile(str(clip))
check('opened', wait(5, lambda: media.mediaStatus() == QMediaPlayer.LoadedMedia), True)
check('paused', player.is_paused(), True)
check('the first frame', wait(5, lambda: shown() == 0), True)
check('it has a picture', media.hasVideo(), True)
near('its length', media.duration(), 12000, 100)
check('its rate', player.metadata().value(QMediaMetaData.VideoFrameRate), RATE)
check('the picture drawn as wide as it is', player._graphics_video_item.nativeSize().toTuple(), (320.0, 180.0))
wait(0.5)       # the preview painted: it has said the size it draws at
check('frames come the size they are drawn', player._last_video_frame.size().toTuple(), (320, 180))
check('the frame of the playhead', player._picture_time(), 0.0)
check('a frame for others', player.current_frame().size().toTuple(), (320, 180))
grab = player.grab().toImage()
check('the picture on screen', grab.pixelColor(160, 90).value() > 0, True)

print('seeking')
player.seek(7.25)       # between keyframes
check('the frame there', wait(5, lambda: shown() == number(7.25 - 0.5 / RATE)), True)
check('the playhead there', session.SUBTITLE.position, 7.25)
wait(0.6)               # past the scrubber's gap: the next seek is not a scrub
player.frameStep(1)
check('a frame on', wait(5, lambda: shown() == 218), True)
wait(0.6)
player.frameBackStep()
check('a frame back', wait(5, lambda: shown() == 217), True)
wait(0.6)
player.seek(0.0)
check('back at the start', wait(5, lambda: shown() == 0), True)

print('playing, time the clock')
wait(0.6)
seen = []
media.frameChanged.connect(lambda frame: seen.append((time.perf_counter(), frame.seconds)))
player.seek(2.0)
wait(5, lambda: shown() == 60)
wait(0.6)
del seen[:]
started = time.perf_counter()
player.play()
check('said to be playing', wait(1, lambda: states[-1:] == [True]), True)
check('not paused', player.is_paused(), False)
wait(2.0)
player.pause()
played = time.perf_counter() - started
check('said to be paused', states[-1:], [False])
frames = [number(seconds) for _at, seconds in seen]
near('as many frames as the time took', len(frames), played * RATE, 4)
check('each frame once, in order', frames, sorted(set(frames)))
check('none skipped', frames[-1] - frames[0] + 1 if frames else 0, len(frames))
near('each on time (ms)', max((at - started - (seconds - 2.0)) * 1000 for at, seconds in seen), 0, 40)
near('the position where it stopped', player.picture_position(), 2.0 + played, 0.1)
near('the playhead with it', session.SUBTITLE.position, 2.0 + played, 0.1)
check('the frame of where it stopped', wait(2, lambda: shown() == number(player.picture_position() - 0.5 / RATE)), True)
check('no tick without its frame', media.late, 0)

print('twice as fast')
session.CONFIG['playback_speed'] = 2.0
player.update_speed()
at = player.picture_position()
started = time.perf_counter()
player.play()
wait(1.0)
player.pause()
near('twice the time', player.picture_position() - at, 2 * (time.perf_counter() - started), 0.15)
session.CONFIG['playback_speed'] = 1.0
player.update_speed()

print('the end of the file')
wait(0.6)
player.seek(11.5)
wait(5, lambda: shown() == 345)
wait(0.6)
player.play()
check('it stops', wait(3, lambda: player.is_paused()), True)
wait(0.3)
check('on one of the last frames', shown() in (357, 358, 359), True)
check('the picture said to be there', unavailable, [])

print('another file after it')
player.loadfile(str(stream))
check('opened', wait(5, lambda: media.mediaStatus() == QMediaPlayer.LoadedMedia), True)
# The frame of the file before is let go with it.
check('its first frame', wait(5, lambda: player._last_video_frame is not None
                              and player._last_video_frame.seconds < 0.1), True)
wait(0.5)
check('its frames the size they are drawn too', player._last_video_frame.size().toTuple(), (320, 180))

print('a file with no picture')
session.VIDEO = {'duration': 3.0}
player.loadfile(str(sound))
check('opened', wait(5, lambda: media.mediaStatus() == QMediaPlayer.LoadedMedia), True)
check('no picture', media.hasVideo(), False)
check('its length from what is known of it', media.duration(), 3000)
check('nothing said of the picture', unavailable, [])

print('closing')
player.unload()
check('no file', media.mediaStatus(), QMediaPlayer.NoMedia)
media.close()
done()
