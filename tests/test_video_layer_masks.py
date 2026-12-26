"""Masks (VIDEO_LAYERS_PLAN.md, Masks): video layers that say where other
layers show. The model (role, shape, points, the link and its cleaning),
masks kept out of the picture, the render keys of the layers above a
masked one, USF and cuts carrying them; the mattes (drawn, feathered,
inverted, keyframed, outside the mask's time) and a patch laid through one.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, subprocess, sys, tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent / 'addons_mock'))
from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import (cue_kinds, video_layer_place, keyframes, session, subtitles, usf, video_layer_export, video_layer_masks,
                              video_layer_render, video_layer_store, video_layers)
from subtitld.modules.segment import Subtitle

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def near(name, got, want, within=2):
    ok = abs(got - want) <= within
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r} ± {within})'))
    if not ok:
        fails.append(name)


session.CONFIG = {}
session.VIDEO = {'duration': 100.0, 'framerate': 25}
session.SUBTITLE = Subtitle(segments=[])
RATE = 25.0
FINGERPRINT = 'f' * 64

print('cleaning')
check('shapes', [video_layer_masks.clean_shape(v) for v in ('rect', 'ellipse', 'polygon', 'star', None)],
      ['rect', 'ellipse', 'polygon', None, None])
check('points clamped, three or more', video_layer_masks.clean_points([[0, 0], [2, 0.5], ['0.5', -1]]),
      [[0.0, 0.0], [1.0, 0.5], [0.5, 0.0]])
check('too few or not points', [video_layer_masks.clean_points(v) for v in ([[0, 0], [1, 1]], 'x', [[0, 'a'], [1, 1], [0, 1]])],
      [None, None, None])
check('a link keeps only what is not the default',
      [video_layer_masks.clean_link(v) for v in ({'id': 'm1'}, {'id': ' m1 ', 'invert': True, 'feather': 8},
                                                 {'id': 'm1', 'invert': 'yes', 'feather': -3},
                                                 {'id': 'm1', 'feather': 900}, {'id': ''}, None)],
      [{'id': 'm1'}, {'id': 'm1', 'invert': True, 'feather': 8.0}, {'id': 'm1'},
       {'id': 'm1', 'feather': video_layer_masks.MAX_FEATHER}, None, None])


def layer(cue_id, start, end, number, effect='', **fields):
    cue = dict(cue_kinds.new_video_layer(start, end, layer=number, effect=effect), id=cue_id)
    cue.update(fields)
    return cue


print('lookups')
mask = layer('m1', 1, 3, 3, role='mask', mask_shape='ellipse', region={'x': 0.25, 'y': 0.25, 'w': 0.5, 'h': 0.5})
low = layer('p1', 0, 4, 1, effect='mock/a', mask={'id': 'm1'})
plain = layer('p2', 0, 4, 2, effect='mock/b')
top = layer('p3', 0, 4, 4, effect='mock/c')
orphan = layer('p4', 5, 6, 1, effect='mock/d', mask={'id': 'gone'})
segments = [mask, low, plain, top, orphan]
check('is_mask', [cue_kinds.is_mask(c) for c in segments], [True, False, False, False, False])
check('picture layers leave masks out', [c['id'] for c in cue_kinds.picture_layers(segments)], ['p1', 'p4', 'p2', 'p3'])
check('masks', [c['id'] for c in video_layer_masks.masks(segments)], ['m1'])
check('a mask is never below', [c['id'] for c in cue_kinds.below(top, segments)], ['p1', 'p2'])
check('mask_of', [(video_layer_masks.mask_of(c, segments) or {}).get('id') for c in (low, plain, orphan, mask)],
      ['m1', None, None, None])
check('a mask gone is missing', [video_layer_masks.missing_mask(c, segments) for c in (low, orphan, plain)],
      [False, True, False])
check('masked_by', [c['id'] for c in video_layer_masks.masked_by(mask, segments)], ['p1'])
check('a mask has no mask', video_layer_masks.link_of(dict(mask, mask={'id': 'm1'})), None)
check('showing leaves masks out', [c['id'] for c in video_layers.showing(segments, 2.0)], ['p1', 'p2', 'p3'])

print('render keys')
alone = [layer('p1', 0, 4, 1, effect='mock/a'), plain, top]
before = video_layers.render_key(alone[0], alone, FINGERPRINT, RATE), video_layers.render_key(top, alone, FINGERPRINT, RATE)
masked_low = video_layers.render_key(low, segments, FINGERPRINT, RATE)
check('a masked layer keeps its own render', masked_low, before[0])
check('the layer between reads it masked too', video_layers.render_key(plain, segments, FINGERPRINT, RATE)
      != video_layers.render_key(plain, alone, FINGERPRINT, RATE), True)
check('one whose mask is gone counts as unmasked', video_layers.render_key(top, [orphan, plain, top], FINGERPRINT, RATE),
      video_layers.render_key(top, [dict(orphan, mask=None), plain, top], FINGERPRINT, RATE))
above = video_layers.render_key(top, segments, FINGERPRINT, RATE)
check('a layer above a masked one reads it masked: another key', above != before[1], True)


def key_after(change):
    moved = [dict(c) for c in segments]
    change(moved)
    return video_layers.render_key(moved[3], moved, FINGERPRINT, RATE)


check('moving the mask changes the key above',
      key_after(lambda s: s[0].update(region={'x': 0.1, 'y': 0.25, 'w': 0.5, 'h': 0.5})) != above, True)
check('inverting changes it', key_after(lambda s: s[1].update(mask={'id': 'm1', 'invert': True})) != above, True)
check('feathering changes it', key_after(lambda s: s[1].update(mask={'id': 'm1', 'feather': 4})) != above, True)
check('another shape changes it', key_after(lambda s: s[0].update(mask_shape='rect')) != above, True)
check("the mask's label does not", key_after(lambda s: s[0].update(text='Face')), above)
check('a mask nobody uses changes nothing', video_layers.render_key(top, alone + [mask], FINGERPRINT, RATE), before[1])

print('export lists')
store = video_layer_store.for_media(FINGERPRINT)
check('export counts picture layers only', video_layer_export.has_layers([mask]), False)
check('nothing made: left out counts the four picture layers, not the mask',
      video_layer_export.left_out(segments, None, RATE), 4)

print('USF')
written = usf.USFWriter().write(segments + [{'id': 's1', 'start': 0, 'end': 1, 'text': 'hi'}], language='en-us')
read = {c['id']: c for c in usf.USFReader().read(written) if c.get('kind') == 'video'}
check('the mask', {k: read['m1'].get(k) for k in ('role', 'mask_shape', 'region')},
      {'role': 'mask', 'mask_shape': 'ellipse', 'region': {'x': 0.25, 'y': 0.25, 'w': 0.5, 'h': 0.5}})
check('the link', read['p1'].get('mask'), {'id': 'm1'})
check('no mask, no field', 'mask' in read['p2'], False)
polygon = layer('m2', 0, 2, 5, role='mask', mask_shape='polygon', mask_points=[[0, 0], [1, 0], [0.5, 1]],
                mask={'id': 'm1'})
keyframes.store(polygon, {'region.x': [{'t': 0, 'value': 0.0}, {'t': 2, 'value': 0.5}],
                          'region.y': [{'t': 0, 'value': 0.0}, {'t': 2, 'value': 0.5}]})
video_layer_place.set_rotation(polygon, 12.5)
linked = layer('p5', 0, 2, 6, effect='mock/e', mask={'id': 'm2', 'invert': True, 'feather': 12.5})
read = {c['id']: c for c in usf.USFReader().read(usf.USFWriter().write([polygon, linked])) if c.get('kind') == 'video'}
check('polygon points', read['m2'].get('mask_points'), [[0.0, 0.0], [1.0, 0.0], [0.5, 1.0]])
check('its keyed region and its turn', (keyframes.of(read['m2']) == keyframes.of(polygon), read['m2'].get('rotation')),
      (True, 12.5))
old = layer('m9', 0, 2, 5, role='mask', mask_shape='rect', region={'x': 0, 'y': 0, 'w': 0.5, 'h': 0.5})
old['animation'] = {'region': [{'t': 0, 'value': {'x': 0, 'y': 0, 'w': 0.5, 'h': 0.5}, 'ease': 'ease-in'},
                               {'t': 2, 'value': {'x': 0.5, 'y': 0.25, 'w': 0.5, 'h': 0.5}}]}
adopted = usf.USFReader().read(usf.USFWriter().write([old]))[0]
check('a file from before: its region keys split in four, eases kept',
      ({path: [key['value'] for key in keys] for path, keys in keyframes.of(adopted).items()},
       keyframes.of(adopted)['region.x'][0].get('ease')),
      ({'region.x': [0.0, 0.5], 'region.y': [0.0, 0.25], 'region.w': [0.5, 0.5], 'region.h': [0.5, 0.5]}, 'ease-in'))
check('a mask keeps no link', 'mask' in read['m2'], False)
check('invert and feather', read['p5'].get('mask'), {'id': 'm2', 'invert': True, 'feather': 12.5})

print('cuts keep them')
session.SUBTITLE = Subtitle(segments=[dict(polygon), dict(linked)])
cut_mask, cut_layer = session.SUBTITLE.segments
subtitles.slice_subtitle(selected_subtitle=cut_mask, position=1.0)
halves = [c for c in session.SUBTITLE.segments if cue_kinds.is_mask(c)]
check('both halves are masks with the shape and points',
      [(c['mask_shape'], c['mask_points']) for c in halves], [('polygon', polygon['mask_points'])] * 2)
check('the points are copies', halves[0]['mask_points'] is halves[1]['mask_points'], False)
subtitles.slice_subtitle(selected_subtitle=cut_layer, position=1.0)
check('both halves of a masked layer keep the link',
      [c.get('mask') for c in session.SUBTITLE.segments if [e['id'] for e in c['effects']] == ['mock/e']],
      [{'id': 'm2', 'invert': True, 'feather': 12.5}] * 2)

print('mattes')


def alpha(image, x, y):
    return image.pixelColor(x, y).alpha()


def drawn(shape, region=None, start=0, end=4, **fields):
    found = layer('mm', start, end, 9, role='mask', mask_shape=shape, region=region, **fields)
    return found


def matte_of(mask, link=None, segments_more=()):
    picture = layer('pp', 0, 4, 1, effect='mock/a', mask=dict({'id': 'mm'}, **(link or {})))
    return video_layer_masks.matte_for(picture, [mask, picture] + list(segments_more), RATE)


quarter = {'x': 0.25, 'y': 0.25, 'w': 0.5, 'h': 0.5}
rect = matte_of(drawn('rect', quarter)).image(10, 100, 100)
check('rect: inside, outside', (alpha(rect, 50, 50), alpha(rect, 10, 10), alpha(rect, 80, 50)), (255, 0, 0))
ellipse = matte_of(drawn('ellipse', quarter)).image(10, 100, 100)
check('ellipse: centre in, corner of its box out', (alpha(ellipse, 50, 50), alpha(ellipse, 27, 27)), (255, 0))
triangle = matte_of(drawn('polygon', quarter, mask_points=[[0, 0], [1, 0], [0, 1]])).image(10, 100, 100)
check('polygon: its points in the region', (alpha(triangle, 30, 30), alpha(triangle, 70, 70)), (255, 0))
check('polygon with no points: the diamond', alpha(matte_of(drawn('polygon', quarter)).image(10, 100, 100), 27, 27), 0)
whole = matte_of(drawn('rect')).image(10, 100, 100)
check('no region: the whole picture', (alpha(whole, 0, 0), alpha(whole, 99, 99)), (255, 255))
inverted = matte_of(drawn('rect', quarter), {'invert': True}).image(10, 100, 100)
check('inverted', (alpha(inverted, 50, 50), alpha(inverted, 10, 10)), (0, 255))
soft = matte_of(drawn('rect', quarter), {'feather': 20}).image(10, 1080, 1080)
edge = [alpha(soft, x, 540) for x in (240, 270, 300)]
check('feathered: far from the edge untouched', (alpha(soft, 100, 540), alpha(soft, 540, 540)), (0, 255))
check('feathered: a ramp across the edge', edge[0] < edge[1] < edge[2], True)
near('feathered: about half on the edge', edge[1], 128, 20)
empty = video_layer_masks.matte_for(layer('pp', 0, 4, 1, mask={'id': 'mm'}),
                                    [layer('mm', 0, 4, 9, role='mask'), layer('pp', 0, 4, 1, mask={'id': 'mm'})], RATE)
check('no shape: covers nothing', alpha(empty.image(10, 100, 100), 50, 50), 0)
check('outside its time: no matte, nothing shows',
      (matte_of(drawn('rect', quarter, start=1, end=2)).image(10, 100, 100),
       matte_of(drawn('rect', quarter, start=1, end=2)).covers(25), matte_of(drawn('rect', quarter, start=1, end=2)).covers(50)),
      (None, True, False))
check('outside its time, inverted too', matte_of(drawn('rect', quarter, start=1, end=2), {'invert': True}).image(10, 100, 100),
      None)
moving = drawn('rect', {'x': 0, 'y': 0, 'w': 0.2, 'h': 0.2})
keyframes.store(moving, {'region.x': [{'t': 0, 'value': 0.0}, {'t': 4, 'value': 0.8}],
                         'region.y': [{'t': 0, 'value': 0.0}, {'t': 4, 'value': 0.8}]})
follows = matte_of(moving)
first, last = follows.image(0, 100, 100), follows.image(99, 100, 100)
check('keyframed region: it follows', (alpha(first, 10, 10), alpha(first, 90, 90), alpha(last, 10, 10), alpha(last, 90, 90)),
      (255, 0, 0, 255))

print('a patch through its matte')
patch = QImage(40, 20, QImage.Format_ARGB32)
patch.fill(QColor(255, 0, 0, 255))
through = matte_of(drawn('rect', quarter)).apply(patch, 10, 40, 10, 100, 100)
check('the part inside the mask shows, the rest is clear',
      (alpha(through, 5, 10), alpha(through, 30, 10), through.pixelColor(30, 10).red()), (0, 255, 255))
check('outside the mask\'s time: none of it', matte_of(drawn('rect', quarter, start=1, end=2)).apply(patch, 10, 40, 10, 100, 100),
      None)

print('the frames an effect above reads')


def png(color, w, h):
    image = QImage(w, h, QImage.Format_ARGB32)
    image.fill(QColor(color))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    image.save(buffer, 'PNG')
    return bytes(data)


folder = tempfile.mkdtemp()
grey = os.path.join(folder, 'grey.mp4')
subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=0x808080:size=64x32:rate=25:duration=1',
                '-pix_fmt', 'yuv420p', grey], check=True)
white_key = 'a' * 40
store.begin(white_key, 'mock/white', RATE, 64, 32, 0, 25)
for frame in range(25):
    store.add(white_key, frame, (0, 0, 64, 32), png('#ffffff', 64, 32))
store.finish(white_key)
left = layer('mm', 0, 1, 9, role='mask', mask_shape='rect', region={'x': 0, 'y': 0, 'w': 0.5, 'h': 1})
white = layer('pp', 0, 1, 1, effect='mock/white', mask={'id': 'mm'})
matte = video_layer_masks.matte_for(white, [left, white], RATE, store, FINGERPRINT)
out = os.path.join(folder, 'frames.mkv')
colors = video_layers.picture_colors(grey)
written = video_layer_render.write_frames(grey, out, 0, 5, RATE, colors, [0, 0, 64, 32], [(white_key, matte)], store,
                                          size=(64, 32))
raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', out, '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'],
                     capture_output=True, check=True).stdout
check('frames written', written, 5)
check('the masked layer below shows only in its mask: white left, the picture right',
      (raw[(16 * 64 + 10) * 3], raw[(16 * 64 + 50) * 3] < 200), (255, True))
plain_out = os.path.join(folder, 'plain.mkv')
video_layer_render.write_frames(grey, plain_out, 0, 1, RATE, colors, [0, 0, 64, 32], [white_key], store)
raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', plain_out, '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'],
                     capture_output=True, check=True).stdout
check('a key alone (no mask) is laid whole, as before', raw[(16 * 64 + 50) * 3], 255)

print('the preview')
import time
from subtitld.interface.video_layer_patches import PatchPainter


def wait(condition, seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        found = condition()
        if found:
            return found
        time.sleep(0.01)
    return None


grey_print = video_layers.media_fingerprint(grey)
grey_store = video_layer_store.for_media(grey_print)
session.VIDEO = {'filepath': grey, 'framerate': 25, 'duration': 1.0}
session.SUBTITLE = Subtitle(segments=[dict(left), dict(white)])
shown_mask, shown_white = session.SUBTITLE.segments
preview_key = video_layers.render_key(shown_white, session.SUBTITLE.segments, grey_print, RATE)
grey_store.begin(preview_key, 'mock/white', RATE, 64, 32, 0, 25)
for frame in range(25):
    grey_store.add(preview_key, frame, (0, 0, 64, 32), png('#ffffff', 64, 32))
grey_store.finish(preview_key)
painter = PatchPainter()
drawn_now = wait(lambda: painter.layers(0.2))
check('drawn', bool(drawn_now), True)
if drawn_now:
    image = drawn_now[0][1]
    check('through its mask: left shows, right clear', (alpha(image, 10, 16), alpha(image, 50, 16)), (255, 0))
shown_mask['region'] = {'x': 0.5, 'y': 0, 'w': 0.5, 'h': 1}
moved = painter.layers(0.2)
check('the mask moved: shown at once, nothing made again',
      (alpha(moved[0][1], 10, 16), alpha(moved[0][1], 50, 16)) if moved else None, (0, 255))
shown_mask['start'] = 0.5
check('outside the mask\'s time: nothing of the layer', painter.layers(0.2), [])
shown_white.pop('mask')
check('no mask: the whole patch', alpha(painter.layers(0.2)[0][1], 10, 16), 255)
painter.close()

print('editing a region on the preview')
from subtitld.interface import video_layer_region
still = layer('ms', 0, 4, 9, role='mask', mask_shape='rect', region={'x': 0, 'y': 0, 'w': 0.5, 'h': 0.5})
video_layer_region.set_region(still, {'x': 0.1, 'y': 0.1, 'w': 0.5, 'h': 0.5}, 2.0)
check('not keyframed: the region itself', (still['region']['x'], keyframes.animates(still)), (0.1, False))
keyed = layer('mk', 0, 4, 9, role='mask', mask_shape='rect', region={'x': 0, 'y': 0, 'w': 0.5, 'h': 0.5})
keyframes.store(keyed, {'region.x': [{'t': 0, 'value': 0.0}]})
video_layer_region.set_region(keyed, {'x': 0.4, 'y': 0.4, 'w': 0.5, 'h': 0.5}, 2.0)
check('x keyframed: a key of x at the frame on screen, its base kept; y not keyed, the region\'s own',
      ([key['t'] for key in keyframes.of(keyed)['region.x']], keyed['region']['x'], keyed['region']['y'],
       video_layer_masks.region_at(keyed, 2.0)['x']), ([0.0, 2.0], 0.0, 0.4, 0.4))

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QWidget
editing = layer('me', 0, 4, 9, role='mask', mask_shape='rect', region={'x': 0, 'y': 0, 'w': 0.5, 'h': 0.5})
viewport = QWidget()
editor = video_layer_region.RegionEditor(type('Preview', (), {'_point_on_item': staticmethod(QPointF)})())
editor.video = QRectF(0, 0, 100, 100)
editor.active = lambda: editing


def hover(x, y):
    event = QMouseEvent(QEvent.MouseMove, QPointF(x, y), QPointF(x, y), Qt.NoButton, Qt.NoButton, Qt.NoModifier)
    return editor.event(viewport, event), viewport.cursor().shape()


check('hovering: the region moves, the picture draws, outside the picture is not the region\'s',
      (hover(25, 25), hover(80, 80), hover(150, 150)),
      ((True, Qt.SizeAllCursor), (True, Qt.CrossCursor), (False, Qt.ArrowCursor)))

print('exports')
session.SUBTITLE = Subtitle(segments=[dict(left), dict(white)])
ready = video_layer_export.ready_layers(session.SUBTITLE.segments, grey, RATE)
check('the masked layer is ready, with its matte; the mask is no layer',
      [(entry['key'] == preview_key, entry['matte'] is not None) for entry in ready], [(True, True)])
track_folder = tempfile.mkdtemp()
listed = video_layer_export.layer_track(ready, (64, 32), RATE, 1.0, track_folder)
frames = sorted(name for name in os.listdir(track_folder) if name.startswith('layers0'))
burned = QImage(os.path.join(track_folder, frames[0]))
check('the burned-in track: the layer in its mask, clear outside', (alpha(burned, 10, 16), alpha(burned, 50, 16)),
      (255, 0))
clip = os.path.join(track_folder, 'layer.mov')
video_layer_export.write_clip(ready[0], (64, 32), RATE, clip, codec='qtrle')
raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', clip, '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'rgba', '-'],
                     capture_output=True, check=True).stdout
check("an editor's clip: its transparency is the mask", (raw[(16 * 64 + 10) * 4 + 3], raw[(16 * 64 + 50) * 4 + 3]),
      (255, 0))
session.SUBTITLE.segments[0]['start'] = 0.5
ready = video_layer_export.ready_layers(session.SUBTITLE.segments, grey, RATE)
empty_folder = tempfile.mkdtemp()
listed = video_layer_export.layer_track(ready, (64, 32), RATE, 1.0, empty_folder)
kept = sorted(int(name[6:13]) for name in os.listdir(empty_folder) if name.startswith('layers0'))
check('frames before the mask starts are left out of the track', (min(kept), len(kept)), (12, 13))

print('the panel')
from subtitld.interface.translation import _
from subtitld.interface.video_layer_panel import VideoLayerPanel
from subtitld.modules import video_layer_builtin, video_layer_chain
from subtitld.modules import cue_ids, history
picture_one = layer('q1', 0, 2, 1, effect='mock/a', text='Blur')
to_mask = layer('q2', 0, 2, 2, text='Face')
session.SUBTITLE = Subtitle(segments=[picture_one, to_mask])
cue_ids.ensure_ids(session.SUBTITLE.segments)
picture_one, to_mask = session.SUBTITLE.segments
shown = {'cue': to_mask}
panel = VideoLayerPanel(lambda: shown['cue'])
panel.show()
panel.refresh()
check('a picture layer, no mask in the timeline: no mask picker, no invert',
      (panel.mask_selector.isVisible(), panel.invert_button.isVisible(),
       panel.type_selector.combobox.currentText()), (False, False, _('video_layer.type.picture')))
check('its type and layer are the strip, shown with it',
      ([panel.strip.layout().itemAt(i).widget() for i in range(panel.strip.layout().count())],
       panel.strip.isVisible()), ([panel.type_selector, panel.layer_selector], True))


def pick_type(mask):
    combo = panel.type_selector.combobox
    combo.setCurrentIndex(1 if mask else 0)
    combo.activated.emit(combo.currentIndex())



check('nothing to pick yet: only no mask in it', [panel.mask_selector.combobox.itemText(i)
                                                for i in range(panel.mask_selector.combobox.count())],
      [_('video_layer.no_mask')])
pick_type(True)
check('made a mask: no shape (a mask is its pile\'s alpha), no mask picker',
      (to_mask.get('role'), 'mask_shape' in to_mask, panel.mask_selector.isVisible(), panel.pile.isVisible()),
      ('mask', False, False, True))
panel.pile.add(video_layer_builtin.FILL)
check('a mask piles effects too: a Fill on it', [e['id'] for e in to_mask['effects']], [video_layer_builtin.FILL])
check('a mask with a pile is made like a layer', video_layer_masks.generated(to_mask), True)
shown['cue'] = picture_one
panel.refresh()
masks_offered = [panel.mask_selector.combobox.itemText(i) for i in range(panel.mask_selector.combobox.count())]
check('the mask is offered by its label', masks_offered, [_('video_layer.no_mask'), 'Face'])
check('a mask in the timeline: the picker shown, no invert yet',
      (panel.mask_selector.isVisible(), panel.invert_button.isVisible()), (True, False))
combo = panel.mask_selector.combobox
combo.setCurrentIndex(1)
combo.activated.emit(1)
check('picked: the link', picture_one.get('mask'), {'id': to_mask['id']})
check('picked: invert inside the picker, before its label; no feather',
      (panel.invert_button.isVisible(), panel.invert_button.parent() is panel.mask_selector,
       panel.mask_selector.layout().indexOf(panel.invert_button), hasattr(panel, 'feather_selector')),
      (True, True, 0, False))
panel.invert_button.click()
check('inverted', picture_one.get('mask'), {'id': to_mask['id'], 'invert': True})
history.history_undo()
picture_one = next(c for c in session.SUBTITLE.segments if c.get('id') == picture_one['id'])
to_mask = next(c for c in session.SUBTITLE.segments if c.get('id') == to_mask['id'])
check('one undo takes the invert back', picture_one.get('mask'), {'id': to_mask['id']})
shown['cue'] = to_mask
panel.refresh()
pick_type(False)
check('a picture layer again: its pile stays', ('role' in to_mask, [e['id'] for e in to_mask['effects']]),
      (False, [video_layer_builtin.FILL]))
shown['cue'] = to_mask
panel.refresh()
shown['cue'] = picture_one
panel.refresh()
check('the layer that used it says its mask is gone, its picker kept to unlink it',
      (panel.mask_selector.combobox.currentText(), video_layer_masks.missing_mask(picture_one, session.SUBTITLE.segments),
       panel.mask_selector.isVisible()),
      (_('video_layer.mask_missing'), True, True))
panel.close()

print('masks an effect makes')
import mock_patch_addon
from subtitld.modules import video_layer_effects
from subtitld.modules.addons.manager import get_manager
mock_patch_addon.install(session.PATH_SUBTITLD_ADDONS)
get_manager().discover()
check('offered to masks only', [(e.id, e.makes_mask) for e in video_layer_effects.available() if e.addon == 'mock-patch'],
      [('mock-patch/invert', False), ('mock-patch/listen', False), ('mock-patch/erase', False), ('mock-patch/steady', False),
       ('mock-patch/bright', True)])
video_layer_chain.set_effects(to_mask, [video_layer_chain.new_entry('mock-patch/bright'),
                                      video_layer_chain.new_entry(video_layer_builtin.FILL)])
shown['cue'] = to_mask
pick_type(True)
pick_type(False)
check('a picture layer again: the effects only a mask has go', [e['id'] for e in to_mask['effects']],
      [video_layer_builtin.FILL])
halves = os.path.join(folder, 'halves.mp4')
subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i',
                'color=c=white:size=64x32:rate=25:duration=1,drawbox=x=32:y=0:w=32:h=32:color=black:t=fill',
                '-pix_fmt', 'yuv420p', halves], check=True)
session.VIDEO = {'filepath': halves, 'framerate': 25.0, 'duration': 1.0}
made_mask = layer('gm', 0, 1, 2, role='mask', effect='mock-patch/bright')
red = layer('gp', 0, 1, 1, effect='mock/red', mask={'id': 'gm'})
over = layer('go', 0, 1, 3, effect='mock-patch/invert')
session.SUBTITLE = Subtitle(segments=[made_mask, red, over])
made_mask, red, over = session.SUBTITLE.segments
halves_print = video_layers.media_fingerprint(halves)
halves_store = video_layer_store.for_media(halves_print)
red_key = video_layers.render_key(red, session.SUBTITLE.segments, halves_print, RATE)
halves_store.begin(red_key, 'mock/red', RATE, 64, 32, 0, 25)
for frame in range(25):
    halves_store.add(red_key, frame, (0, 0, 64, 32), png('#ff0000', 64, 32))
halves_store.finish(red_key)
check('a layer above waits for the mask below to be made', video_layer_render.make(over), 'below_not_made')
not_made = video_layer_masks.matte_for(red, session.SUBTITLE.segments, RATE, halves_store, halves_print)
check('not made yet: the mask covers nothing', alpha(not_made.image(5, 64, 32), 10, 16), 0)
job = video_layer_render.make(made_mask)
result = []
job.finished.connect(lambda ok, message: result.append((ok, message)))
wait(lambda: result, 60)
check('made like any layer', (result[:1], video_layer_render.state(made_mask)), ([(True, '')], video_layer_render.READY))
matte = video_layer_masks.matte_for(red, session.SUBTITLE.segments, RATE, halves_store, halves_print)
image = matte.image(5, 64, 32)
check('its alpha is the matte: the bright half', (alpha(image, 10, 16), alpha(image, 50, 16)), (255, 0))
ready = video_layer_export.ready_layers(session.SUBTITLE.segments, halves, RATE)
check('exported: only the masked layer, through the made mask', [entry['key'] for entry in ready], [red_key])
red_patch = QImage.fromData(png('#ff0000', 64, 32), 'PNG')
shown_through = ready[0]['matte'].apply(red_patch, 0, 0, 5, 64, 32)
check('the red layer shows on the bright half only', (alpha(shown_through, 10, 16), alpha(shown_through, 50, 16)),
      (255, 0))
check('the mask is no picture layer', [c['id'] for c in cue_kinds.picture_layers(session.SUBTITLE.segments)],
      ['gp', 'go'])
before_key = video_layers.render_key(over, session.SUBTITLE.segments, halves_print, RATE)
made_mask['effects'][0]['settings'] = {'threshold': 250}
check('another threshold: the layers above it are out of date',
      video_layers.render_key(over, session.SUBTITLE.segments, halves_print, RATE) != before_key, True)

print()
print('FAILED: ' + ', '.join(fails) if fails else 'ALL PASS')
sys.exit(1 if fails else 0)
