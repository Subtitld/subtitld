"""The sound of a video export: the video's own, the dubbed speeches with or without the background, the
background or the voices alone. Each has a tone of its own here, looked for in the files written, for every
kind of video; then the export dialog's choices.

Standalone script, like the other suites here; puts this checkout's src/ on the path itself.
"""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

import numpy as np  # noqa: E402
import soundfile as sf  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
app = QApplication([])
from subtitld.interface.export_dialog import ExportDialog  # noqa: E402
from subtitld.modules import bounce, burned_video, config, cue_ids, session, utils, video_preview  # noqa: E402
from subtitld.modules.segment import Subtitle  # noqa: E402

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'), flush=True)
    if not ok:
        fails.append(name)


RATE = 48000
TONES = {'own': 440, 'speeches': 1000, 'background': 1700, 'voices': 2600}


def tone(name, seconds):
    one = 0.2 * np.sin(2 * np.pi * TONES[name] * np.arange(int(RATE * seconds)) / RATE)
    return np.stack([one, one], axis=1).astype(np.float32)


def heard(path):
    """The names of the tones in the sound of `path`, and its length."""
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', path, '-map', '0:a:0', '-ac', '1', '-ar', str(RATE), '-f', 'f32le',
                          '-'], capture_output=True).stdout
    sound = np.frombuffer(raw, dtype=np.float32)
    if not len(sound):
        return [], 0.0
    piece = sound[RATE // 2:RATE // 2 + RATE]
    levels = np.abs(np.fft.rfft(piece * np.hanning(len(piece)))) / len(piece)
    return [name for name, at in TONES.items() if levels[at - 5:at + 6].max() > 0.01], round(len(sound) / RATE, 1)


class Engine:
    """Stands for the app's audio engine: its speeches are a tone."""
    samplerate = RATE
    speaker_tracks = {'Ana': 1}

    def render_buffer(self, start=0.0, end=None, samplerate=RATE, tracks=None):
        return tone('speeches', end)


session.CONFIG = config.Config(Path(_xdg) / 'c.config')
folder = tempfile.mkdtemp()
clip = os.path.join(folder, 'clip.mp4')
subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=25:duration=3', '-f', 'lavfi',
                '-i', f'sine=frequency={TONES["own"]}:duration=3:sample_rate={RATE}', '-af', 'volume=2', '-pix_fmt',
                'yuv420p', '-c:a', 'aac', clip], check=True)
session.VIDEO = {'filepath': clip, 'framerate': 25.0, 'duration': 3.0, 'width': 320, 'height': 180}
LINE = {'start': 0.5, 'end': 2.0, 'text': 'A line', 'speaker': 'Ana'}
session.SUBTITLE = Subtitle(segments=cue_ids.ensure_ids([dict(LINE)]))
# The separation's files; the background runs on after the video.
os.makedirs(session.PATH_SUBTITLD_DATA_AUDIOSEPARATION, exist_ok=True)
for kind, name, seconds in (('background', 'background', 5), ('vocals', 'voices', 3)):
    sf.write(os.path.join(session.PATH_SUBTITLD_DATA_AUDIOSEPARATION, f'{utils.get_cache_key(clip)}_{kind}.flac'),
             tone(name, seconds), RATE)


def exported(container, options, name):
    """The export, as the app runs it: (its file, how it ended)."""
    extension = session.LIST_OF_SUPPORTED_VIDEO_EXPORT_EXTENSIONS[container]['extensions'][0]
    out, ended = os.path.join(folder, f'{name}.{extension}'), []
    bounce.captioned_video_async(out, container, options, on_done=lambda _path, ok, error: ended.append((ok, error)),
                                 audio_engine=Engine())
    while not ended:
        app.processEvents()
        time.sleep(0.01)
    return out, ended[0]


print('each sound, burned in')
for options, want in (({}, ['own']), ({'audio': 'original'}, ['own']), ({'audio': 'mixdown'}, ['speeches']),
                      ({'audio': 'mixdown', 'audio_background': True}, ['speeches', 'background']),
                      ({'audio': 'background_only'}, ['background']), ({'audio': 'vocals_only'}, ['voices'])):
    out, ended = exported('BURN MP4', options, 'burned')
    check(f'{options}', (ended, heard(out)), ((True, ''), (want, 3.0)))

print('every kind of video, with the speeches over the background')
for container in session.LIST_OF_SUPPORTED_VIDEO_EXPORT_EXTENSIONS:
    out, ended = exported(container, {'audio': 'mixdown', 'audio_background': True}, 'k_' + container.replace(' ', '_'))
    if burned_video.is_alpha(container):
        check(f'{container}: no sound to choose', (ended[0], heard(out)[0]), (True, []))
        continue
    tones, length = heard(out)
    plain, _ended = exported(container, {}, 'p_' + container.replace(' ', '_'))
    frames = [subprocess.run(['ffprobe', '-v', 'error', '-count_packets', '-select_streams', 'v:0', '-show_entries',
                              'stream=nb_read_packets', '-of', 'csv=p=0', path], capture_output=True,
                             text=True).stdout.strip().strip(',').split()[0] for path in (out, plain)]
    kinds = [sorted(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type', '-of', 'csv=p=0',
                                    path], capture_output=True, text=True).stdout.replace(',', ' ').split())
             for path in (out, plain)]
    check(f'{container}: its sound, as long as the video; the rest as without', (ended, tones, abs(length - 3.0) < 0.2,
                                                                                frames[0] == frames[1],
                                                                                kinds[0] == kinds[1]),
          ((True, ''), ['speeches', 'background'], True, True, True))

print('a file of sound alone, over its canvas')
wav = os.path.join(folder, 'own.wav')
sf.write(wav, tone('own', 3), RATE)
still = os.path.join(folder, 'still.png')
subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=blue:size=320x180', '-frames:v', '1', still],
               check=True)
speeches = os.path.join(folder, 'speeches.wav')
sf.write(speeches, tone('speeches', 3), RATE)
for sound, want in ((None, ['own']), (speeches, ['speeches'])):
    out = os.path.join(folder, 'canvas.mp4')
    burned_video.write_video(out, 'BURN MP4', [dict(LINE)], video=wav, size=(320, 180), fps=25, duration=3, still=still,
                             sound=sound)
    check(f'{want[0]}', heard(out)[0], want)
check('nothing left behind', [name for name in os.listdir(tempfile.gettempdir()) if name.startswith('subtitld_sound_')
                              and os.path.getmtime(os.path.join(tempfile.gettempdir(), name)) > os.path.getmtime(clip)], [])

print('the dialog')


def opened(container='BURN MP4', **here):
    dialog = ExportDialog(initial_category='video', **here)
    dialog.video_panel.choose(container)
    dialog.show()
    combobox = dialog.video_panel.audio_combo.combobox
    return dialog, dialog.video_panel, combobox, {
        combobox.itemData(i): combobox.model().item(i).isEnabled() for i in range(combobox.count())}


def chosen(panel):
    return {key: value for key, value in panel.export_choices()[1].items() if key.startswith('audio')}


dialog, panel, combobox, offered = opened()
check('no dubbing, nothing separated: the video\'s own', (offered, chosen(panel)),
      ({'original': True, 'background_only': False, 'vocals_only': False}, {'audio': 'original'}))
dialog.done(0)
session.SUBTITLE.segments[0]['dubbing'] = [{'path': speeches, 'start': 0.5, 'end': 2.0}]
dialog, panel, combobox, offered = opened()
combobox.setCurrentIndex(combobox.findData('mixdown'))
check('dubbed, no background: the speeches alone', (chosen(panel), panel.audio_background.isEnabled()),
      ({'audio': 'mixdown'}, False))
dialog.done(0)
dialog, panel, combobox, offered = opened(has_background=True, has_vocals=True)
check('all offered, its own at first', (offered, chosen(panel), panel.audio_background.isVisible()),
      ({'original': True, 'mixdown': True, 'background_only': True, 'vocals_only': True}, {'audio': 'original'}, False))
combobox.setCurrentIndex(combobox.findData('mixdown'))
check('the speeches: over the background, unless not wanted', (chosen(panel), panel.audio_background.isVisible()),
      ({'audio': 'mixdown', 'audio_background': True}, True))
panel.audio_background.setChecked(False)
panel.get_config()
panel.choose('ALPHA MOV')
check('a clear video has no sound', (panel.audio_combo.isVisible(), panel.audio_background.isVisible(), chosen(panel)),
      (False, False, {}))
panel.choose('MKV')
check('with a subtitle track too', (panel.audio_combo.isVisible(), chosen(panel)['audio']), (True, 'mixdown'))
dialog.done(0)
dialog, panel, combobox, offered = opened(has_background=True, has_vocals=True)
check('remembered', chosen(panel), {'audio': 'mixdown', 'audio_background': False})
combobox.setCurrentIndex(combobox.findData('vocals_only'))
panel.get_config()
dialog.done(0)
dialog, panel, combobox, offered = opened()
check('remembered, but not here now: its own', chosen(panel), {'audio': 'original'})
dialog.done(0)

deadline = time.monotonic() + 60
while video_preview._running and time.monotonic() < deadline:
    for thread in list(video_preview._running):
        thread.wait(100)
    app.processEvents()

print('ALL PASS' if not fails else f'FAILED: {fails}')
sys.stdout.flush()
os._exit(1 if fails else 0)
