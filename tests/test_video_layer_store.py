"""Video layers' renders (VIDEO_LAYERS_PLAN.md, M3): render keys the same on
every computer and changed by what changes the pixels (and by the layers
below), the store on disk (patches, shared images, states, clearing,
starting over), and the preview's painter reading patches for a frame.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, shutil, sys, tempfile, time
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QColor, QImage
app = QApplication([])
from subtitld.modules import cue_kinds, session, video_layer_store, video_layers
from subtitld.modules.segment import Subtitle
from subtitld.interface import video_layer_patches

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def png(color, w=8, h=4):
    image = QImage(w, h, QImage.Format_ARGB32)
    image.fill(QColor(color))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    image.save(buffer, 'PNG')
    return bytes(data)


session.CONFIG = {}
session.VIDEO = {'duration': 20.0, 'framerate': 25.0}

print('frames')
check('frame of a time', [video_layers.frame_of(t, 25) for t in (0, 0.04, 1.0, 1.019, 1.021)], [0, 1, 25, 25, 26])
check('a layer\'s frames, its end not included', video_layers.frame_range({'start': 1.0, 'end': 2.0}, 25), (25, 50))
check('never none', video_layers.frame_range({'start': 1.0, 'end': 1.0}, 25), (25, 26))

print('render keys')
base = dict(cue_kinds.new_video_layer(1, 3, layer=1, effect='a/b', settings={'s': 1},
                                      region={'x': .1, 'y': .1, 'w': .2, 'h': .2}, text='One'), id='x')
key = video_layers.render_key(base, [base], 'media', 25)
check('the same for the same', video_layers.render_key(dict(base), [base], 'media', 25), key)
moved = dict(base, text='Other', id='y', layer=4)
check('not by its label, id or layer (nothing below)', video_layers.render_key(moved, [moved], 'media', 25), key)
def pile(*entries):
    return [{'uid': f'u{number}', 'id': effect, 'settings': settings} for number, (effect, settings) in enumerate(entries)]


for name, change in (('effect', {'effects': pile(('a/c', {'s': 1}))}), ('settings', {'effects': pile(('a/b', {'s': 2}))}),
                     ('region', {'region': {'x': .2, 'y': .1, 'w': .2, 'h': .2}}), ('frames', {'end': 3.1})):
    check(f'changed by its {name}', video_layers.render_key(dict(base, **change), [base], 'media', 25) != key, True)
check('changed by another effect on its pile',
      video_layers.render_key(dict(base, effects=pile(('a/b', {'s': 1}), ('a/c', {}))), [base], 'media', 25) != key, True)
two = dict(base, effects=pile(('a/b', {'s': 1}), ('a/c', {})))
check('changed by the order of its pile',
      video_layers.render_key(two, [two], 'media', 25)
      != video_layers.render_key(dict(base, effects=pile(('a/c', {}), ('a/b', {'s': 1}))), [base], 'media', 25), True)
switched_off = dict(base, effects=pile(('a/b', {'s': 1})) + [{'uid': 'off', 'id': 'a/c', 'settings': {}, 'enabled': False}])
check('not by an effect switched off', video_layers.render_key(switched_off, [switched_off], 'media', 25), key)
check('nor by the uids of its effects',
      video_layers.render_key(dict(base, effects=[dict(base['effects'][0], uid='other')]), [base], 'media', 25), key)
check('the video\'s own size is another render', video_layers.render_key(base, [base], 'media', 25, full=True) != key,
      True)
check('the preview\'s size: at most 360 lines, even', (video_layers.render_size(1920, 1080), video_layers.render_size(
    640, 360), video_layers.render_size(1000, 1001), video_layers.render_size(1920, 1080, full=True)),
      ((640, 360), (640, 360), (360, 360), (1920, 1080)))
check('changed by the media', video_layers.render_key(base, [base], 'other', 25) != key, True)
check('changed by the frame rate', video_layers.render_key(base, [base], 'media', 30) != key, True)
under = dict(cue_kinds.new_video_layer(0, 5, layer=1, effect='a/u'), id='u')
over = dict(base, layer=2)
with_under = video_layers.render_key(over, [under, over], 'media', 25)
check('a layer below changes it', with_under != video_layers.render_key(over, [over], 'media', 25), True)
check('and a change to the one below changes it again',
      video_layers.render_key(over, [dict(under, effects=pile(('a/v', {}))), over], 'media', 25) != with_under, True)
apart = dict(under, region={'x': .7, 'y': .7, 'w': .2, 'h': .2})
check('one below elsewhere in the picture does not',
      video_layers.render_key(over, [apart, over], 'media', 25), video_layers.render_key(over, [over], 'media', 25))

print('fingerprints: by content, not path')
folder = tempfile.mkdtemp()
one, two = os.path.join(folder, 'a.mp4'), os.path.join(folder, 'b.mkv')
with open(one, 'wb') as handle:
    handle.write(os.urandom(3 * 2**20))
shutil.copy(one, two)
check('a copy elsewhere has the same', (video_layers.media_fingerprint(one) == video_layers.media_fingerprint(two),
                                        len(video_layers.media_fingerprint(one)) > 10), (True, True))
check('no file: none', video_layers.media_fingerprint(os.path.join(folder, 'missing')), '')

print('the store')
store = video_layer_store.for_media('media')
check('in the user data folder, by fingerprint', store.path,
      os.path.join(str(session.PATH_SUBTITLD_USER_DATA), 'video_layers', 'media.sqlite'))
check('one store a media', video_layer_store.for_media('media') is store, True)
check('no fingerprint, no store', video_layer_store.for_media(''), None)
red, blue = png('#ffff0000'), png('#ff0000ff')
store.begin('k1', 'a/b', 25, 1280, 720, 25, 75)
store.add('k1', 25, (10, 20, 8, 4), red)
store.add('k1', 26, (12, 20, 8, 4), red)
store.add('k1', 30, (14, 20, 8, 4), blue)
check('being made: not ready', (store.render('k1')['state'], store.ready('k1')), ('making', False))
store.finish('k1')
check('whole: ready', store.ready('k1'), True)
check('a patch', store.patch('k1', 26)[:5], (12, 20, 8, 4, 'png'))
check('its bytes', store.patch('k1', 26)[5] == red, True)
check('a frame it leaves alone', store.patch('k1', 27), None)
check('its frames', store.frames('k1'), [25, 26, 30])
images = store._db().execute('SELECT COUNT(*) FROM images').fetchone()[0]
check('the same image kept once', images, 2)
try:
    store.add('k1', 31, (0, 0, 0, 4), red)
    check('an empty patch refused', False, True)
except ValueError:
    check('an empty patch refused', True, True)
store.begin('k1', 'a/b', 25, 1280, 720, 25, 75)
check('made again: the old one gone', (store.frames('k1'), store.ready('k1')), ([], False))
check('and its images', store._db().execute('SELECT COUNT(*) FROM images').fetchone()[0], 0)
store.add('k1', 25, (10, 20, 8, 4), red)
store.finish('k1')
store.begin('k2', 'a/c', 25, 1280, 720, 0, 10)
store.add('k2', 1, (0, 0, 8, 4), blue)
store.finish('k2')
check('size on disk', store.size() > 0, True)
store.clear(keep={'k2'})
check('cleared but what is kept', (store.keys(), store.ready('k2'), store.patch('k2', 1) is not None),
      (['k2'], True, True))
path = store.path
video_layer_store.close_all()
check('kept across opening', video_layer_store.for_media('media').ready('k2'), True)
video_layer_store.close_all()
with open(path, 'wb') as handle:
    handle.write(b'not a database at all' * 100)
for suffix in ('-wal', '-shm'):
    if os.path.exists(path + suffix):
        os.remove(path + suffix)
check('a file that cannot be read is started over', video_layer_store.for_media('media').keys(), [])

print('the preview\'s painter')
video = os.path.join(folder, 'a.mp4')
session.VIDEO = {'duration': 20.0, 'framerate': 25.0, 'filepath': video}
layer = dict(cue_kinds.new_video_layer(1.0, 3.0, layer=1, effect='a/b'), id='v')
session.SUBTITLE = Subtitle(segments=[layer])
layer = session.SUBTITLE.segments[0]
painter = video_layer_patches.PatchPainter()


def wait(condition, seconds=5):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


check('nothing while the fingerprint is worked out', painter.layers(1.5), [])
wait(lambda: painter.fingerprint is not None)
fingerprint = video_layers.media_fingerprint(video)
check('worked out off the GUI thread', painter.fingerprint, fingerprint)
key = video_layers.render_key(layer, session.SUBTITLE.segments, fingerprint, 25)
check('its keys', painter.render_keys(), {id(layer): key})
check('no render: nothing drawn', (painter.layers(1.5), wait(lambda: painter.layers(1.5), 0.5)), ([], False))
store = video_layer_store.for_media(fingerprint)
store.begin(key, 'a/b', 25, 1280, 720, 25, 75)
store.add(key, 38, (640, 360, 8, 4), red)       # 1.52 s
store.finish(key)
painter.forget(key)
check('a patch for the frame on screen', wait(lambda: painter.layers(1.52)), True)
area, image = painter.layers(1.52)[0]
check('where, of the picture', (area.x(), area.y(), round(area.width(), 5), round(area.height(), 5)),
      (0.5, 0.5, round(8 / 1280, 5), round(4 / 720, 5)))
check('decoded', (image.width(), image.height(), image.pixelColor(1, 1).name()), (8, 4, '#ff0000'))
check('a frame with no patch: nothing', wait(lambda: painter.layers(1.6), 0.5), False)
check('outside the layer: nothing', painter.layers(5.0), [])
kept = layer['effects']
layer['effects'] = pile(('a/other', {}))
check('changed, out of date: not drawn', wait(lambda: painter.layers(1.52), 0.5), False)
layer['effects'] = kept
check('back as it was: drawn again', wait(lambda: painter.layers(1.52)), True)

print('made again: the render made before drawn meanwhile')
store.finish(key, 'v')                      # the layer's latest
painter.forget(key)
wait(lambda: painter.layers(1.52))
layer['effects'] = pile(('a/other', {}))
other = video_layers.render_key(layer, session.SUBTITLE.segments, fingerprint, 25)
from subtitld.modules import video_layer_render
video_layer_render.forget_states()
drawn = painter.layers(1.52)
check('at once: the one before, not a blink', (len(drawn), drawn and drawn[0][1].pixelColor(1, 1).name()),
      (1, '#ff0000'))
check('a frame read for the first time: the one before too', wait(lambda: painter.layers(1.52), 0.5), True)
blue = png(QColor('#0000ff'))
store.begin(other, 'a/other', 25, 1280, 720, 25, 75)
store.add(other, 38, (640, 360, 8, 4), blue)
store.finish(other, 'v')
video_layer_render.forget_states()
painter.forget(other)
check('the new one drawn, the old one until it is read',
      (painter.layers(1.52)[0][1].pixelColor(1, 1).name(),
       wait(lambda: painter.layers(1.52)[0][1].pixelColor(1, 1).name() == '#0000ff')), ('#ff0000', True))
layer['effects'] = []
check('no effect switched on: nothing, not the one before', painter.layers(1.52), [])

print('live: Fill drawn by the preview itself')
from subtitld.modules import video_layer_builtin, video_layer_chain
layer['effects'] = pile((video_layer_builtin.FILL, {'kind': 'color', 'color': '#ff00ff00'}))
uid = layer['effects'][0]['uid']
drawn = painter.layers(1.52)
check('at once, the whole picture, no render', (len(drawn), drawn and (drawn[0][0].width(), drawn[0][0].height()),
                                                 drawn and drawn[0][1].pixelColor(5, 5).name()),
      (1, (1.0, 1.0), '#00ff00'))
check('every frame of it', painter.layers(2.5)[0][1].pixelColor(5, 5).name(), '#00ff00')
layer['effects'][0]['settings'] = {'kind': 'linear', 'angle': 0,
                                   'stops': [[0, '#ffff0000'], [1, '#ff0000ff']]}
image = painter.layers(1.52)[0][1]
check('changed: shown at once', (image.pixelColor(0, 5).red() > 200, image.pixelColor(image.width() - 1, 5).blue() > 200),
      (True, True))
video_layer_builtin.preview(uid, {'kind': 'color', 'color': '#ffffff00'})
check('a setting being dragged: shown before it is kept', painter.layers(1.52)[0][1].pixelColor(5, 5).name(), '#ffff00')
video_layer_builtin.end_preview(uid)
check('let go with nothing kept: as it is', painter.layers(1.52)[0][1].pixelColor(0, 5).red() > 200, True)
layer['effects'] = pile((video_layer_builtin.FILL, {}), ('a/b', {}))
check('with an effect of an add-on: not live', video_layer_builtin.live(layer), False)
painter.close()

print('colours: as the preview shows the picture')
check('untagged HD: BT.709, limited', video_layers.colors_from({'height': 720}), {'matrix': 'bt709', 'range': 'tv'})
check('untagged SD: BT.601', video_layers.colors_from({'height': 576}), {'matrix': 'bt601', 'range': 'tv'})
check('tagged: as tagged', video_layers.colors_from({'height': 2160, 'color_space': 'bt2020nc', 'color_range': 'pc'}),
      {'matrix': 'bt2020', 'range': 'pc'})
check('SD tagged BT.709 stays BT.709', video_layers.colors_from({'height': 480, 'color_space': 'bt709'})['matrix'],
      'bt709')
import subprocess
clip = os.path.join(folder, 'hd.mp4')
made = subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=size=1280x720:rate=25:duration=1',
                       '-pix_fmt', 'yuv420p', clip], capture_output=True).returncode == 0
if made:
    check('a file probed', video_layers.picture_colors(clip), {'matrix': 'bt709', 'range': 'tv'})
    out = os.path.join(folder, 'frame.png')
    ran = subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-i', clip, '-frames:v', '1', '-vf',
                          video_layers.rgb_filter(video_layers.picture_colors(clip)), out], capture_output=True)
    check('its filter runs and writes RGBA', (ran.returncode, QImage(out).hasAlphaChannel()), (0, True))
check('a file that is not there: the untagged rule', video_layers.picture_colors(os.path.join(folder, 'none')),
      {'matrix': 'bt601', 'range': 'tv'})

print()
print('FAILED: ' + ', '.join(fails) if fails else 'ALL PASS')
sys.exit(1 if fails else 0)
