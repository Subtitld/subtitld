"""Sound alone, shown on a canvas (modules/canvas.py): an audio file opens as
a video does, with the size and rate of its canvas; its cover is read; the
canvas is kept by USF and USFX; drawn, it is the colour with the picture
whole in its middle; and a burned-in export is a video of it with the sound.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import json, os, subprocess, sys, tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.interface import canvas_picture
from subtitld.modules import bounce, burned_video, canvas, file_io, session, usf
from subtitld.modules.segment import Subtitle

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


folder = Path(tempfile.mkdtemp())
ffmpeg = str(session.FFMPEG_EXECUTABLE)


def run(*arguments):
    subprocess.run([ffmpeg, '-hide_banner', '-loglevel', 'error', '-y', *arguments], check=True)


# A red square as a song's cover, a 3 s tone as the song: one MP3 with the
# cover, one WAV without.
cover_png = folder / 'cover.png'
run('-f', 'lavfi', '-i', 'color=c=red:s=300x300', '-frames:v', '1', str(cover_png))
run('-f', 'lavfi', '-i', 'sine=frequency=440:duration=3', str(folder / 'plain.wav'))
run('-i', str(folder / 'plain.wav'), '-i', str(cover_png), '-map', '0:a', '-map', '1:v', '-c:a', 'libmp3lame',
    '-c:v', 'png', '-disposition:v', 'attached_pic', str(folder / 'song.mp3'))

print('settings')
check('default with a cover', canvas.default(b'x')['background'], 'cover')
check('default without', canvas.default()['background'], 'color')
check('odd sizes made even, wrong ones dropped',
      [canvas.normalized({'width': 1081, 'height': 'x'})[key] for key in ('width', 'height')], [1080, 1080])
check('a picture background with no picture is the colour', canvas.normalized({'background': 'picture'})['background'],
      'color')
check('a cover background with no cover falls to the picture',
      canvas.normalized({'background': 'cover', 'picture': b'p'})['background'], 'picture')
check('a bad colour is the default', canvas.normalized({'color': 'red'})['color'], canvas.DEFAULT_COLOR)
check('the audio extensions open', all(ext in [e for kind in session.LIST_OF_SUPPORTED_AUDIO_EXTENSIONS.values()
                                               for e in kind['extensions']] for ext in ('mp3', 'flac', 'wav', 'm4a')),
      True)

print('opened')
song = file_io.process_video_file(str(folder / 'song.mp3'))
check('an MP3 is audio', song.get('kind'), 'audio')
check('its cover is read', bool(song.get('cover')) and QImage.fromData(song['cover']).size().width(), 300)
check('its size and rate are the canvas\'s', (song['width'], song['height'], song['framerate']), (1920, 1080, 25.0))
check('its codec is the sound\'s', song.get('codec'), 'mp3')
plain = file_io.process_video_file(str(folder / 'plain.wav'))
check('a WAV is audio, with no cover', (plain.get('kind'), plain.get('cover')), ('audio', None))
run('-f', 'lavfi', '-i', 'color=c=blue:s=320x240:d=1', '-f', 'lavfi', '-i', 'sine=duration=1', '-shortest',
    str(folder / 'clip.mp4'))
check('a video is not', file_io.process_video_file(str(folder / 'clip.mp4')).get('kind'), None)
check('is_audio', (canvas.is_audio(song), canvas.is_audio(plain), canvas.is_audio({})), (True, True, False))

print('kept by USF and USFX')
shown = canvas.normalized({'width': 1080, 'height': 1920, 'framerate': 30, 'background': 'picture',
                           'color': '#223344', 'picture': cover_png.read_bytes()}, song['cover'])
reader = usf.USFReader()
reader.read(usf.USFWriter().write([{'start': 0.5, 'end': 2.0, 'text': 'Hi'}], canvas=shown))
check('USF', canvas.normalized(reader.canvas, song['cover']) == shown, True)
reader.read(usf.USFWriter().write([{'start': 0.5, 'end': 2.0, 'text': 'Hi'}]))
check('none written for a video', reader.canvas, None)
session.VIDEO = dict(song)
session.SUBTITLE = Subtitle({'language': 'en-us', 'segments': [{'start': 0.5, 'end': 2.0, 'text': 'Hi'}],
                             'canvas': shown})
project = folder / 'song.usfx'
file_io.save_file(str(project), 'USFX')
session.SUBTITLE.canvas = None
file_io.process_subtitles_file(str(project))
check('USFX', canvas.normalized(session.SUBTITLE.canvas, song['cover']) == shown, True)
check('the USFX names the song as its video', file_io.peek_usfx_video(str(project)), str(folder / 'song.mp3'))
srt = folder / 'other.srt'
srt.write_text('1\n00:00:01,000 --> 00:00:02,000\nHi\n', encoding='utf-8')
file_io.process_subtitles_file(str(srt))
check('a file that has none leaves none of the last one\'s', session.SUBTITLE.canvas, None)

print('drawn')
drawn = canvas_picture.image(dict(shown, background='cover'), song)
check('its size', (drawn.width(), drawn.height()), (1080, 1920))
check('the gradient above the picture, not the picture', drawn.pixelColor(540, 100).red() < 120, True)
check('the cover in the middle, whole', (drawn.pixelColor(540, 960).red() > 240, drawn.pixelColor(5, 960).red() > 240),
      (True, True))
drawn = canvas_picture.image(dict(shown, background='color'), song)
check('the colour alone: a gradient, lighter at the top left',
      drawn.pixelColor(2, 2).lightness() > drawn.pixelColor(1077, 1917).lightness(), True)
# The sound mark's tallest bar is in the middle, a little left of the centre.
middle = drawn.pixelColor(540 - 20, 960).lightness()
beside = drawn.pixelColor(540 - 20, 960 - 200).lightness()
check('the sound mark in the middle, faint', 0 < middle - beside < 60, True)
drawn = canvas_picture.image(dict(shown, background='cover'), song)
check('no mark over a picture', drawn.pixelColor(540, 960).red() > 240, True)

print('exported')
session.SUBTITLE.canvas = canvas.normalized({'width': 640, 'height': 360, 'framerate': 25}, song['cover'])
canvas.apply(session.VIDEO, session.SUBTITLE.canvas)
output = folder / 'out.mp4'
bounce.write_captioned_video(str(folder / 'song.mp3'), str(output), 'BURN MP4', {},
                             [{'start': 0.5, 'end': 2.0, 'text': 'Hi'}], session.VIDEO, 'en')
probe = json.loads(subprocess.run([str(session.FFPROBE_EXECUTABLE) if hasattr(session, 'FFPROBE_EXECUTABLE')
                                   else 'ffprobe', '-v', 'quiet', '-print_format', 'json', '-show_streams',
                                   '-show_format', str(output)], capture_output=True).stdout)
streams = {stream['codec_type']: stream for stream in probe.get('streams', [])}
check('a picture the canvas\'s size', (streams.get('video', {}).get('width'), streams.get('video', {}).get('height')),
      (640, 360))
check('and the sound', 'audio' in streams, True)
check('as long as the song', round(float(probe['format']['duration'])), 3)
run('-ss', '0.2', '-i', str(output), '-frames:v', '1', str(folder / 'frame.png'))
frame = QImage(str(folder / 'frame.png'))
check('the cover in its middle', QColor(frame.pixel(320, 180)).red() > 200, True)

print('FAILED: ' + ', '.join(fails) if fails else 'all passed')
sys.exit(1 if fails else 0)
