"""Video, Subtitld's own video layer effect: a video file laid over the video.
What a file is (WebM VP9 with alpha, ProRes 4444, QuickTime Animation,
H.264, APNG, GIF and animated WebP, read by FFmpeg or Qt, their
transparency kept), which of its frames shows when (from the layer's
start, looping or not), its render (each frame in its box, the file by its
fingerprint in the render key, not its path), the preview drawing it frame
by frame at the size it shows it, in the project, in the pile (asked for
as it is added, the layer taking its size, name and length; Loop, Fit
length; a file not here) and burned into an exported video.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
# The reader that goes through the ffmpeg program, which the video engine's
# own decoder takes the place of where the engine is the preview's player
# (modules.video_engine; test_video_engine_layers.py has that one).
os.environ['SUBTITLD_VIDEO_ENGINE'] = '0'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
app = QApplication([])
from subtitld.modules import (bounce, config, cue_ids, cue_kinds, history, session, usf,  # noqa: E402
                              video_layer_builtin as builtin, video_layer_chain, video_layer_media, video_layer_render,
                              video_layers)
from subtitld.modules.segment import Subtitle  # noqa: E402

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def wait(condition, seconds=30):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


folder = tempfile.mkdtemp()
# 160x90, 10 frames a second, one second: its left half opaque, its right half clear.
HALF = ("testsrc2=size=160x90:rate=10:duration=1,format=rgba,"
        "geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='if(lt(X,80),255,0)'")
MADE = {
    'alpha.webm': ['-f', 'lavfi', '-i', HALF, '-c:v', 'libvpx-vp9', '-pix_fmt', 'yuva420p'],
    'prores.mov': ['-f', 'lavfi', '-i', HALF, '-c:v', 'prores_ks', '-profile:v', '4444', '-pix_fmt', 'yuva444p10le'],
    'qtrle.mov': ['-f', 'lavfi', '-i', HALF, '-c:v', 'qtrle'],
    'anim.apng': ['-f', 'lavfi', '-i', HALF, '-plays', '0', '-f', 'apng'],
    'anim.gif': ['-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=10:duration=1'],
    'anim.webp': ['-f', 'lavfi', '-i', HALF, '-c:v', 'libwebp_anim', '-loop', '0'],
    'plain.mp4': ['-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=10:duration=1', '-pix_fmt', 'yuv420p'],
}
for name, arguments in MADE.items():
    subprocess.run(['ffmpeg', '-v', 'error', '-y'] + arguments + [os.path.join(folder, name)], check=True)


def at(name):
    return os.path.join(folder, name)


print('what a file is')
found = {name: video_layer_media.probe(at(name))[0] for name in MADE}
check('each read, by FFmpeg or Qt',
      {name: settings['reader'] for name, settings in found.items()},
      {'alpha.webm': 'ffmpeg', 'prores.mov': 'ffmpeg', 'qtrle.mov': 'ffmpeg', 'anim.apng': 'ffmpeg',
       'anim.gif': 'qt', 'anim.webp': 'qt', 'plain.mp4': 'ffmpeg'})
check('its transparency known', {name: settings['alpha'] for name, settings in found.items() if name != 'anim.gif'},
      {'alpha.webm': True, 'prores.mov': True, 'qtrle.mov': True, 'anim.apng': True, 'anim.webp': True,
       'plain.mp4': False})
check('VP9\'s alpha needs libvpx', found['alpha.webm']['vp9_alpha'], True)
check('size, length, frames a second', {name: (s['width'], s['height'], round(s['duration'], 2), round(s['fps']))
                                        for name, s in found.items()},
      {name: (160, 90, 1.0, 10) for name in MADE})
check('animations loop, videos do not', {name: s['loop'] for name, s in found.items()},
      {'alpha.webm': False, 'prores.mov': False, 'qtrle.mov': False, 'anim.apng': True, 'anim.gif': True,
       'anim.webp': True, 'plain.mp4': False})
check('its name and fingerprint', (found['plain.mp4']['name'], len(found['plain.mp4']['fingerprint']) > 8),
      ('plain.mp4', True))
text = os.path.join(folder, 'notes.txt')
Path(text).write_text('not a video')
check('not a video: refused, with why', (video_layer_media.probe(text)[0], bool(video_layer_media.probe(text)[1])),
      (None, True))

print('which frame shows when')
once, looped = dict(found['plain.mp4']), dict(found['plain.mp4'], loop=True)
check('from the layer\'s start', [video_layer_media.clip_time(t, once) for t in (-0.1, 0.0, 0.5)], [None, 0.0, 0.5])
check('nothing once it has ended', video_layer_media.clip_time(1.2, once), None)
check('looping: from its start again', round(video_layer_media.clip_time(1.25, looped), 3), 0.25)
check('a single picture: throughout', video_layer_media.clip_time(9.0, dict(once, duration=0.0)), 0.0)

print('its render')
REGION = {'x': 0.25, 'y': 0.25, 'w': 0.5, 'h': 0.5}


def rendered(name, end=15, **changes):
    settings = dict(found[name], **changes)
    return builtin.patches(builtin.VIDEO, settings, 320, 180, 0, end, region=REGION, rate=10.0)


def halves(data):
    image = QImage.fromData(data)
    return image.pixelColor(20, 45).alpha(), image.pixelColor(140, 45).alpha()


for name in ('alpha.webm', 'prores.mov', 'qtrle.mov', 'anim.apng', 'anim.webp'):
    made = rendered(name, end=5)
    check(f'{name}: in its box, its clear half clear', (made[0][1], halves(made[0][2])), ((80, 45, 160, 90), (255, 0)))
plain = rendered('plain.mp4')
check('a video that plays once: its frames, then nothing', [frame for frame, *_rest in plain], list(range(10)))
check('its frames move', plain[0][2] != plain[5][2], True)
check('opaque where it is opaque', halves(plain[0][2]), (255, 255))
looping = rendered('plain.mp4', loop=True)
check('looping: on every frame of the layer, again from the start',
      ([frame for frame, *_rest in looping], looping[10][2] == looping[0][2]), (list(range(15)), True))
gif = rendered('anim.gif')
check('an animated GIF loops', [frame for frame, *_rest in gif], list(range(15)))

print('render keys')
session.VIDEO = {'duration': 20.0, 'framerate': 10.0, 'width': 320, 'height': 180}
layer = dict(cue_kinds.new_video_layer(1.0, 2.0, layer=1, region=REGION), id='v1')
video_layer_chain.set_effects(layer, [video_layer_chain.new_entry(builtin.VIDEO, found['plain.mp4'])])
moved = os.path.join(tempfile.mkdtemp(), 'renamed.mp4')
shutil.copy(at('plain.mp4'), moved)
elsewhere = dict(layer, effects=[video_layer_chain.new_entry(builtin.VIDEO, video_layer_media.probe(moved)[0])])
check('the same file elsewhere: the same render', video_layers.render_key(layer, [layer], 'media', 10.0)
      == video_layers.render_key(elsewhere, [elsewhere], 'media', 10.0), True)
other = dict(layer, effects=[video_layer_chain.new_entry(builtin.VIDEO, found['qtrle.mov'])])
check('another file: another', video_layers.render_key(layer, [layer], 'media', 10.0)
      == video_layers.render_key(other, [other], 'media', 10.0), False)
check('drawn by the preview frame by frame, not as a still', (builtin.timed(layer), builtin.live(layer)), (True, False))
gone = dict(layer, effects=[video_layer_chain.new_entry(builtin.VIDEO, dict(found['plain.mp4'], path='/nowhere/x.mp4',
                                                                               name='x.mp4'))])
check('its file not here: its render instead', builtin.timed(gone), False)

print('in the project')
written = usf.USFWriter().write([layer, {'id': 's1', 'start': 0, 'end': 1, 'text': 'hi'}], language='en-us')
read = [c for c in usf.USFReader().read(written) if c.get('kind') == 'video'][0]
check('kept: where the file is and what it is', read['effects'][0]['settings'] == found['plain.mp4'], True)

print('on the preview')
clip = at('base.mp4')
subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=black:size=320x180:rate=10:duration=3',
                '-pix_fmt', 'yuv420p', clip], check=True)
session.CONFIG = config.Config()
session.VIDEO = {'filepath': clip, 'framerate': 10.0, 'duration': 3.0, 'width': 320, 'height': 180}
shown = dict(cue_kinds.new_video_layer(1.0, 2.0, layer=1, region=REGION), id='v2')
video_layer_chain.set_effects(shown, [video_layer_chain.new_entry(builtin.VIDEO, found['alpha.webm'])])
session.SUBTITLE = Subtitle(segments=cue_ids.ensure_ids([shown]))
from subtitld.interface import video_layer_patches  # noqa: E402
painter = video_layer_patches.PatchPainter()


def drawn(seconds, size):
    layers = painter.layers(seconds, shown=size)
    return layers[0][1] if layers else None


# Shown at 240x135, its box is (60, 34) to (180, 101).
check('drawn once its frame is decoded',
      wait(lambda: drawn(1.3, (240, 135)) is not None and drawn(1.3, (240, 135)).pixelColor(90, 67).alpha() > 200),
      True)
image = drawn(1.3, (240, 135))
check('at the size the preview shows it, its clear half clear',
      (image.size().toTuple(), image.pixelColor(90, 67).alpha(), image.pixelColor(150, 67).alpha()),
      ((240, 135), 255, 0))
check('not larger than the video\'s own', drawn(1.3, (640, 360)).size().toTuple(), (320, 180))
wait(lambda: drawn(1.0, (240, 135)) is not None and drawn(1.0, (240, 135)).pixelColor(90, 67).alpha() > 200, 5)
check('another moment, another frame', drawn(1.0, (240, 135)).cacheKey() != image.cacheKey(), True)
check('before and after it: nothing', (painter.layers(0.5, shown=(240, 135)), painter.layers(2.5, shown=(240, 135))),
      ([], []))
painter.close()
started = []
_popen = video_layer_media.subprocess.Popen


def counted(command, *arguments, **options):
    started.append(command)
    return _popen(command, *arguments, **options)


video_layer_media.subprocess.Popen = counted
playing = video_layer_media.Reader(at('plain.mp4'), found['plain.mp4'], 10.0, (80, 45))
for index in range(10):
    wait(lambda: playing.frame(index)[1], 5)
check('played through: one decoder, decoding ahead, never started again', len(started), 1)
playing.frame(2)
wait(lambda: playing.frame(2)[1], 5)
check('a frame decoded already, behind it: not started again', len(started), 1)
playing.close()
video_layer_media.subprocess.Popen = _popen

print('the pile')
from subtitld.interface import video_layer_video  # noqa: E402
from subtitld.interface.video_layer_panel import VideoLayerPanel  # noqa: E402
session.VIDEO = {'filepath': clip, 'framerate': 10.0, 'duration': 20.0, 'width': 320, 'height': 180}
cue = cue_kinds.new_video_layer(1.0, 4.0, layer=1)
session.SUBTITLE = Subtitle(segments=[cue])
cue_ids.ensure_ids(session.SUBTITLE.segments)
cue = session.SUBTITLE.segments[0]
session.SUBTITLE.selected = cue
panel = VideoLayerPanel(lambda: cue)
panel.resize(500, 400)
panel.show()
panel.refresh()
video_layer_video.ask_video = lambda parent: None
panel.pile.add(builtin.VIDEO)
check('none picked: not added', video_layer_chain.effects_of(cue), [])
video_layer_video.ask_video = lambda parent: dict(found['plain.mp4'])
panel.pile.add(builtin.VIDEO)
check('added: its own size in the middle, named after it, as long as it',
      ([e['id'] for e in cue['effects']], cue['region'], cue['text'], cue['end']),
      ([builtin.VIDEO], {'x': 0.25, 'y': 0.25, 'w': 0.5, 'h': 0.5}, 'plain', 2.0))
app.processEvents()
editor = panel.pile.findChild(video_layer_video.VideoEditor)
check('its editor: a frame of it, its name, what it is',
      (editor.thumbnail.pixmap().isNull(), editor.name_label.text(), editor.info_label.text(),
       editor.missing_label.isHidden(), editor.loop_box.isChecked()),
      (False, 'plain.mp4', '160 × 90 px · 1.0 s · 10 fps', True, False))
history.history_undo()
check('one undo step takes it all back', (video_layer_chain.effects_of(cue), cue.get('region'), cue['end']),
      ([], None, 4.0))
history.history_redo()
panel.refresh()
app.processEvents()
editor = panel.pile.findChild(video_layer_video.VideoEditor)
editor.loop_box.setChecked(True)
check('Loop: kept', video_layer_chain.effects_of(cue)[0]['settings']['loop'], True)
cue['end'] = 6.0
editor = panel.pile.findChild(video_layer_video.VideoEditor)
editor.fit_button.click()
check('Fit length: as long as the file again', cue['end'], 2.0)
history.history_undo()
check('one undo step', cue['end'], 6.0)
gif_cue = cue_kinds.new_video_layer(8.0, 11.0, layer=2)
session.SUBTITLE.segments.append(gif_cue)
cue_ids.ensure_ids(session.SUBTITLE.segments)
panel.layer = lambda: gif_cue
panel.pile.layer = lambda: gif_cue
video_layer_video.ask_video = lambda parent: dict(found['anim.gif'])
panel.pile.add(builtin.VIDEO)
check('an animation that loops: the layer keeps its length', gif_cue['end'], 11.0)
missing = cue_kinds.new_video_layer(12.0, 13.0, layer=1)
video_layer_chain.set_effects(missing, [video_layer_chain.new_entry(
    builtin.VIDEO, dict(found['plain.mp4'], path='/nowhere/gone.mp4', name='gone.mp4'))])
session.SUBTITLE.segments.append(missing)
cue_ids.ensure_ids(session.SUBTITLE.segments)
panel.layer = lambda: missing
panel.pile.layer = lambda: missing
panel.pile.refresh(force=True)
app.processEvents()
editor = next(found for found in panel.pile.findChildren(video_layer_video.VideoEditor)
              if found.settings['name'] == 'gone.mp4')
check('its file not here: said so', editor.missing_label.isHidden(), False)
beside = os.path.join(os.path.dirname(clip), 'gone.mp4')
shutil.copy(at('plain.mp4'), beside)
check('found beside the video when it was moved', video_layer_media.resolve(missing['effects'][0]['settings']), beside)
panel.close()

print('rendered and exported')
session.VIDEO = {'filepath': clip, 'framerate': 10.0, 'duration': 3.0, 'width': 320, 'height': 180}
burned = dict(cue_kinds.new_video_layer(1.0, 2.0, layer=1, region=REGION))
video_layer_chain.set_effects(burned, [video_layer_chain.new_entry(builtin.VIDEO, found['prores.mov'])])
session.SUBTITLE = Subtitle(segments=cue_ids.ensure_ids([burned]))
segments = session.SUBTITLE.segments
check('its render at the video\'s size made', video_layer_render.make_full(segments, clip), [])
out = os.path.join(folder, 'out.mkv')
bounce.write_captioned_video(clip, out, 'BURN MKV', {'video_codec': 'ffv1', 'subtitles': False}, segments,
                             session.VIDEO)


def pixel(frame, x, y):
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', out, '-vf', f'select=eq(n\\,{frame}),format=rgb24,'
                          f'crop=1:1:{x}:{y}', '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'],
                         capture_output=True).stdout
    return tuple(raw[:3])


# Its box is (80, 45) to (240, 135); its left half shows, its right half is clear (black under it).
check('burned in: its opaque half shows while it lasts',
      (max(pixel(15, 100, 60)) > 40, max(pixel(15, 200, 60)) < 30, max(pixel(5, 100, 60)) < 30,
       max(pixel(25, 100, 60)) < 30), (True, True, True, True))
video_layer_media.close_all()

print()
print('FAILED:' if fails else 'ALL PASS', fails if fails else '')
sys.exit(1 if fails else 0)
