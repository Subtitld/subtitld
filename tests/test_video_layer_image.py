"""Image, Subtitld's own video layer effect: a picture from the computer laid
over the video. Brought in from a file (kept as PNG or JPEG, made smaller
when too large, refused when it is no picture), kept in the project, drawn
as large as it fits in the layer's region without changing its shape,
named by its digest in render keys (the same picture, the same key), live
in the preview, through a mask, in a render at the video's size and burned
into an exported video; and in the pile: asked for as it is added, the
layer taking the picture's own size and its file's name, one undo step,
its picture replaced and its own size given back.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import base64
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
app = QApplication([])
from subtitld.modules import (bounce, config, cue_ids, cue_kinds, history, session, usf,  # noqa: E402
                              video_layer_builtin as builtin, video_layer_chain, video_layer_effects,
                              video_layer_masks, video_layer_render, video_layers)
from subtitld.modules.segment import Subtitle  # noqa: E402

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def rgba(image, x, y):
    color = image.pixelColor(x, y)
    return color.red(), color.green(), color.blue(), color.alpha()


def wait(condition, seconds=60):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


folder = tempfile.mkdtemp()


def picture_file(name, width, height, fmt, color='#ffff0000', half_clear=False):
    """A `width` x `height` picture of `color`, its right half clear when `half_clear`."""
    image = QImage(width, height, QImage.Format_ARGB32)
    image.fill(QColor(color))
    if half_clear:
        painter = QPainter(image)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.fillRect(width // 2, 0, width - width // 2, height, QColor(0, 0, 0, 0))
        painter.end()
    path = os.path.join(folder, name)
    image.save(path, fmt)
    return path


print('brought in')
check('offered among Subtitld\'s own, after Shapes', [e.id for e in builtin.effects()][-1], builtin.IMAGE)
logo = picture_file('logo.png', 40, 20, 'PNG', half_clear=True)
settings, error = builtin.image_from_file(logo)
check('a PNG: kept as it is, its name and size', (error, base64.b64decode(settings['data']) == open(logo, 'rb').read(),
                                                  settings['name'], settings['width'], settings['height']),
      ('', True, 'logo.png', 40, 20))
bmp = picture_file('plain.bmp', 30, 30, 'BMP', color='#ff0000ff')
kept, _error = builtin.image_from_file(bmp)
check('another kind of picture: kept as PNG', base64.b64decode(kept['data'])[:4], b'\x89PNG')
big = picture_file('big.jpg', 5000, 2500, 'JPEG', color='#ff00ff00')
large, _error = builtin.image_from_file(big)
check('too large: made 3840 a side, still JPEG', (large['width'], large['height'], base64.b64decode(large['data'])[:2]),
      (3840, 1920, b'\xff\xd8'))
noise = os.path.join(folder, 'noise.png')
with open(noise, 'wb') as out:
    out.write(b'\x89PNG' + os.urandom(64))
check('not a picture: refused, with why', builtin.image_from_file(noise)[0] is None and bool(builtin.image_from_file(noise)[1]),
      True)
check('settings cleaned', builtin.image_settings({'data': 5, 'width': 'x', 'extra': 1}),
      {'data': '', 'name': '', 'width': 0, 'height': 0})
check('the effect\'s options are its cleaned settings',
      video_layer_effects.options(video_layer_effects.get(builtin.IMAGE), dict(settings, extra=1)) == settings, True)

print('light form')
light = builtin.light(builtin.IMAGE, settings)
check('the picture named by its digest, not carried', ('data' in light, len(light['image']), light['name']),
      (False, 32, 'logo.png'))
copy_settings = dict(settings, data=''.join(list(settings['data'])))  # the same text, another object
check('the same picture, the same digest', builtin.light(builtin.IMAGE, copy_settings)['image'], light['image'])
check('another picture, another', builtin.light(builtin.IMAGE, kept)['image'] != light['image'], True)
check('other effects as they are', builtin.light(builtin.FILL, {'kind': 'color'}), {'kind': 'color'})
check('drawn from its light form too', builtin.picture(light).size().toTuple(), (40, 20))

print('drawn')
whole = builtin.live_image([(builtin.IMAGE, light)], 200, 100)
# 40x20 in 200x100: 200x100, the picture's left half red, its right half clear.
check('no region: as large as it fits in the picture', (rgba(whole, 50, 50), rgba(whole, 150, 50)[3]),
      ((255, 0, 0, 255), 0))
square = builtin.with_region(builtin.IMAGE, light, {'x': 0.5, 'y': 0.0, 'w': 0.5, 'h': 1.0})
drawn = builtin.live_image([(builtin.IMAGE, square)], 200, 100)
# A 100x100 region: the picture 100x50, from y 25 to 75.
check('in its region, its shape kept, in the middle',
      (rgba(drawn, 120, 50), rgba(drawn, 120, 20)[3], rgba(drawn, 120, 80)[3], rgba(drawn, 50, 50)[3]),
      ((255, 0, 0, 255), 0, 0, 0))
patches = builtin.patches(builtin.IMAGE, settings, 200, 100, 3, 5, region={'x': 0.5, 'y': 0.0, 'w': 0.5, 'h': 1.0})
first = QImage.fromData(patches[0][2], 'PNG')
check('its render: each frame, in the region', ([(frame, rect) for frame, rect, _d, _c in patches], rgba(first, 120, 50)),
      ([(3, (0, 0, 200, 100)), (4, (0, 0, 200, 100))], (255, 0, 0, 255)))
check('its own size in a video: in the middle',
      builtin.natural_region(400, 200, 1920, 1080), {'x': 0.395833, 'y': 0.407407, 'w': 0.208333, 'h': 0.185185})
check('larger than the video: nine tenths of it at most',
      builtin.natural_region(3840, 1080, 1920, 1080), {'x': 0.05, 'y': 0.275, 'w': 0.9, 'h': 0.45})

print('live and keys')
session.VIDEO = {'duration': 20.0, 'framerate': 25.0, 'width': 200, 'height': 100}
layer = dict(cue_kinds.new_video_layer(1.0, 3.0, layer=1, region={'x': 0.5, 'y': 0.0, 'w': 0.5, 'h': 1.0}), id='v1')
video_layer_chain.set_effects(layer, [video_layer_chain.new_entry(builtin.IMAGE, settings)])
check('drawn by the preview itself', builtin.live(layer), True)
steps = builtin.live_settings(layer)
check('the preview gets its light form, with the region', ('data' in steps[0][1], steps[0][1]['region']['x']),
      (False, 0.5))
check('the pile\'s part of a render key carries no picture', 'data' in repr(video_layer_chain.key_part(layer)), False)
twin = dict(cue_kinds.new_video_layer(1.0, 3.0, layer=1, region=dict(layer['region'])), id='v2')
video_layer_chain.set_effects(twin, [video_layer_chain.new_entry(builtin.IMAGE, copy_settings)])
check('the same picture in another copy: the same render key',
      video_layers.render_key(layer, [layer], 'media', 25.0) == video_layers.render_key(twin, [twin], 'media', 25.0), True)
other = dict(twin, effects=[video_layer_chain.new_entry(builtin.IMAGE, kept)])
check('another picture: another key',
      video_layers.render_key(layer, [layer], 'media', 25.0) == video_layers.render_key(other, [other], 'media', 25.0),
      False)

mask = dict(cue_kinds.new_video_layer(0.0, 5.0, layer=2), id='m1', role=cue_kinds.MASK_ROLE)
video_layer_chain.set_effects(mask, [video_layer_chain.new_entry(builtin.IMAGE, settings)])
picture = dict(cue_kinds.new_video_layer(0.0, 5.0, layer=1), id='p1', mask={'id': 'm1'})
video_layer_chain.set_effects(picture, [video_layer_chain.new_entry(builtin.FILL)])
matte = video_layer_masks.matte_for(picture, [mask, picture], 25.0, store=None, fingerprint='media')
alpha = matte.image(10, 200, 100)
check('a mask of an image: its matte is the picture\'s alpha',
      (alpha.pixelColor(50, 50).alpha(), alpha.pixelColor(150, 50).alpha()), (255, 0))

print('in the project')
written = usf.USFWriter().write([layer, {'id': 's1', 'start': 0, 'end': 1, 'text': 'hi'}], language='en-us')
read = [c for c in usf.USFReader().read(written) if c.get('kind') == 'video'][0]
check('kept in the project, the picture in it', read['effects'][0]['settings'] == settings, True)
large_layer = dict(layer, effects=[video_layer_chain.new_entry(builtin.IMAGE, large)])
read = [c for c in usf.USFReader().read(usf.USFWriter().write([large_layer])) if c.get('kind') == 'video'][0]
check('a large picture read back whole', read['effects'][0]['settings']['data'] == large['data'], True)

print('the pile')
from subtitld.interface import video_layer_image  # noqa: E402
from subtitld.interface.video_layer_panel import VideoLayerPanel  # noqa: E402
session.CONFIG = config.Config()
session.VIDEO = {'duration': 20.0, 'framerate': 25.0, 'width': 400, 'height': 200}
cue = cue_kinds.new_video_layer(1.0, 3.0, layer=1)
session.SUBTITLE = Subtitle(segments=[cue])
cue_ids.ensure_ids(session.SUBTITLE.segments)
cue = session.SUBTITLE.segments[0]
session.SUBTITLE.selected = cue
panel = VideoLayerPanel(lambda: cue)
panel.resize(500, 400)
panel.show()
panel.refresh()
asked = []
video_layer_image.ask_picture = lambda parent: asked.append(parent) or None
panel.pile.add(builtin.IMAGE)
check('none picked: not added', (len(asked), video_layer_chain.effects_of(cue)), (1, []))
video_layer_image.ask_picture = lambda parent: settings
panel.pile.add(builtin.IMAGE)
check('added: its section open, the layer at the picture\'s own size, named after it',
      ([e['id'] for e in cue['effects']], panel.pile.sections[0].is_expanded(), cue['region'], cue['text']),
      ([builtin.IMAGE], True, {'x': 0.45, 'y': 0.45, 'w': 0.1, 'h': 0.1}, 'logo'))
app.processEvents()
editor = panel.pile.findChild(video_layer_image.ImageEditor)
check('its editor: the picture, its name and size',
      (editor is not None, editor.thumbnail.pixmap().isNull(), editor.name_label.text(), editor.size_label.text()),
      (True, False, 'logo.png', '40 × 20 px'))
history.history_undo()
check('one undo step takes it all back', (video_layer_chain.effects_of(cue), cue.get('region'), cue.get('text')),
      ([], None, ''))
history.history_redo()
check('and redo brings it', (len(video_layer_chain.effects_of(cue)), cue['region']['w'], cue['text']), (1, 0.1, 'logo'))
panel.refresh()
app.processEvents()
editor = panel.pile.findChild(video_layer_image.ImageEditor)
video_layer_image.ask_picture = lambda parent: kept
editor.replace_button.click()
app.processEvents()
check('replaced: the other picture, the region as it was',
      (video_layer_chain.effects_of(cue)[0]['settings']['name'], cue['region']['w']), ('plain.bmp', 0.1))
editor = panel.pile.findChild(video_layer_image.ImageEditor)
editor.own_size_button.click()
check('its own size: the region the new picture takes', cue['region'],
      {'x': 0.4625, 'y': 0.425, 'w': 0.075, 'h': 0.15})
history.history_undo()
check('one undo step', cue['region']['w'], 0.1)
labelled = cue_kinds.new_video_layer(5.0, 6.0, layer=1, text='Corner', region={'x': 0.1, 'y': 0.1, 'w': 0.2, 'h': 0.2})
video_layer_chain.set_effects(labelled, [video_layer_chain.new_entry(builtin.FILL)])
session.SUBTITLE.segments.append(labelled)
cue_ids.ensure_ids(session.SUBTITLE.segments)
panel.layer = lambda: labelled
panel.pile.layer = lambda: labelled
video_layer_image.ask_picture = lambda parent: settings
panel.pile.add(builtin.IMAGE)
check('on a layer with a label and effects: both kept, the region too',
      (labelled['text'], [e['id'] for e in labelled['effects']], labelled['region']['w']),
      ('Corner', [builtin.FILL, builtin.IMAGE], 0.2))
panel.close()

print('rendered and exported')
clip = os.path.join(folder, 'clip.mp4')
subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=black:size=320x180:rate=25:duration=2',
                '-pix_fmt', 'yuv420p', clip], check=True)
session.VIDEO = {'filepath': clip, 'framerate': 25.0, 'duration': 2.0, 'width': 320, 'height': 180}
solid = picture_file('solid.png', 64, 32, 'PNG', color='#ff00ff00')
green, _error = builtin.image_from_file(solid)
shown = cue_kinds.new_video_layer(0.4, 1.2, layer=1, region=builtin.natural_region(64, 32, 320, 180))
video_layer_chain.set_effects(shown, [video_layer_chain.new_entry(builtin.IMAGE, green)])
session.SUBTITLE = Subtitle(segments=cue_ids.ensure_ids([shown]))
segments = session.SUBTITLE.segments
left_out = video_layer_render.make_full(segments, clip)
check('its render at the video\'s size made', left_out, [])
out = os.path.join(folder, 'out.mkv')
bounce.write_captioned_video(clip, out, 'BURN MKV', {'video_codec': 'ffv1', 'subtitles': False}, segments,
                             session.VIDEO)


def pixel(frame, x, y):
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', out, '-vf', f'select=eq(n\\,{frame}),format=rgb24,crop=1:1:{x}:{y}',
                          '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], capture_output=True).stdout
    return tuple(raw[:3])


# 64x32 in 320x180 at its own size: from (128, 74) to (192, 106).
middle, outside, before = pixel(15, 160, 90), pixel(15, 100, 90), pixel(5, 160, 90)
check('burned in: green where it is, while it lasts, black around it',
      (middle[1] > 200 and middle[0] < 40, max(outside) < 30, max(before) < 30), (True, True, True))

print('on the preview')
from subtitld.interface import video_layer_patches  # noqa: E402
painter = video_layer_patches.PatchPainter()
check('drawn when the fingerprint is known', wait(lambda: painter.layers(1.0, shown=(160, 90))), True)
check('the picture where it is', [round(v, 3) for v in painter.layers(1.0, shown=(160, 90))[0][0].getRect()],
      [0.0, 0.0, 1.0, 1.0])
check('drawn at the size the preview shows the picture', painter.layers(1.0, shown=(160, 90))[0][1].size().toTuple(),
      (160, 90))
check('not larger than the video\'s own', painter.layers(1.0, shown=(1280, 720))[0][1].size().toTuple(), (320, 180))
painter.own_size = (3840, 2160)
check('not the renders\' 360 lines: a 4K video shown at 1440 x 810',
      painter.layers(1.0, shown=(1440, 810))[0][1].size().toTuple(), (1440, 810))
painter.close()

print()
print('FAILED:' if fails else 'ALL PASS', fails if fails else '')
sys.exit(1 if fails else 0)
