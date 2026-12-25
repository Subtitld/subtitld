"""Where a video layer is laid (modules.video_layer_place): its region's x,
y, width and height and its turn, each keyable; a picture laid moved,
sized and turned; a turned and moving mask; the render keys of the layers
above; the stacking of a layer that moves; the layer panel's fields and
key buttons, and linking one to a guide.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, sys, tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QMenu
app = QApplication([])
from subtitld.modules import (cue_ids, cue_kinds, guides, history, keyframes, session, tracking, video_layer_builtin,
                              video_layer_masks, video_layer_place as place, video_layers)
from subtitld.modules.segment import Subtitle

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def near(name, got, want, within=1e-6):
    ok = got is not None and abs(got - want) <= within
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r} ± {within})'))
    if not ok:
        fails.append(name)


session.CONFIG = {}
session.VIDEO = {'duration': 100.0, 'framerate': 25}
session.SUBTITLE = Subtitle(segments=[])


def layer(start=0.0, end=4.0, number=1, **fields):
    return dict(cue_kinds.new_video_layer(start, end, layer=number, effect=video_layer_builtin.FILL), **fields)


print('the values')
picture = layer(region={'x': 0.2, 'y': 0.2, 'w': 0.2, 'h': 0.2})
check('registered for video layers, the turn an angle',
      [(found.path, found.type) for found in keyframes.properties(cue_kinds.VIDEO) if found.path in place.PATHS],
      [('region.x', 'number'), ('region.y', 'number'), ('region.w', 'number'), ('region.h', 'number'),
       ('rotation', 'angle')])
check('a guide has none; a picture layer and a mask have', [place.placeable(c) for c in (
    picture, dict(picture, role='mask'), dict(picture, role='guide'), {'start': 0, 'end': 1, 'text': 'x'})],
      [True, True, False, False])
check('not moved: laid where it was made', (place.moves(picture), place.placement_at(picture, 1.0)), (False, None))
check('its values: the region\'s own, no turn', [place.value_at(picture, path, 1.0) for path in place.PATHS],
      [0.2, 0.2, 0.2, 0.2, 0.0])
whole = layer()
check('no region: the whole picture', [place.value_at(whole, path, 1.0) for path in place.PATHS], [0.0, 0.0, 1.0, 1.0, 0.0])
place.set_value(picture, place.X, 1.0, 0.95)
check('x set, not keyed: the region moves, kept inside with its size', picture['region'],
      {'x': 0.8, 'y': 0.2, 'w': 0.2, 'h': 0.2})
place.set_value(picture, place.ROTATION, 1.0, 30)
check('turned: kept on the cue; laid turned, where it was made', (picture['rotation'], place.placement_at(picture, 1.0)),
      (30.0, ({'x': 0.8, 'y': 0.2, 'w': 0.2, 'h': 0.2}, {'x': 0.8, 'y': 0.2, 'w': 0.2, 'h': 0.2}, 30.0)))
place.set_value(picture, place.ROTATION, 1.0, 0)
check('back to none: not kept', 'rotation' in picture, False)
keyframes.store(picture, {'region.x': [{'t': 0, 'value': 0.8}, {'t': 2, 'value': -0.2}],
                          'region.w': [{'t': 0, 'value': 0.2}, {'t': 2, 'value': 0.4}]})
check('keyed: it may leave the picture and grow; the region stays', (place.region_at(picture, 2.0), picture['region']),
      ({'x': -0.2, 'y': 0.2, 'w': 0.4, 'h': 0.2}, {'x': 0.8, 'y': 0.2, 'w': 0.2, 'h': 0.2}))
place.set_value(picture, place.X, 1.0, 0.1)
check('x set while keyed: a key at the playhead', [(k['t'], k['value']) for k in keyframes.of(picture)['region.x']],
      [(0, 0.8), (1.0, 0.1), (2, -0.2)])
check('what decides it, for the layers above', sorted(place.signature(picture)['keys']), ['region.w', 'region.x'])
place.drop(picture)
check('dropped: keys and turn gone, the region stays', (keyframes.animates(picture), picture['region']['x']), (False, 0.8))

print('laid')
patch = QImage(20, 10, QImage.Format_ARGB32_Premultiplied)
patch.fill(QColor('#ffff0000'))
made = {'x': 0.1, 'y': 0.1, 'w': 0.2, 'h': 0.1}
image, x, y = place.lay(patch, 10, 10, (made, {'x': 0.5, 'y': 0.6, 'w': 0.4, 'h': 0.1}, 0.0), 100, 100)
check('moved and twice as wide', (x, y, image.width(), image.height()), (50, 60, 40, 10))
image, x, y = place.lay(patch, 10, 10, (made, made, 90.0), 100, 100)
check('turned a quarter about its centre: standing up', (x, y, image.width(), image.height()), (15, 5, 10, 20))
check('clockwise, still red', QColor(image.pixel(5, 10)).red(), 255)
check('off the picture: nothing', place.lay(patch, 10, 10, (made, {'x': 2.0, 'y': 0.1, 'w': 0.2, 'h': 0.1}, 0.0),
                                            100, 100)[0], None)
check('not placed: the same', place.lay(patch, 10, 10, None, 100, 100), (patch, 10, 10))
moving = layer(region=dict(made))
keyframes.store(moving, {'region.y': [{'t': 0, 'value': 0.1}, {'t': 4, 'value': 0.5}]})
placement = place.placement_for(moving, 25)
check('frame by frame: where it is then', [placement.lay(patch, 10, 10, frame, 100, 100)[1:] for frame in (0, 50)],
      [(10, 10), (10, 30)])
check('a layer that does not move has none', place.placement_for(layer(region=dict(made)), 25), None)

print('exported where it is laid')
from PySide6.QtCore import QBuffer, QByteArray, QIODevice  # noqa: E402
from subtitld.modules import video_layer_export  # noqa: E402
data = QByteArray()
buffer = QBuffer(data)
buffer.open(QIODevice.WriteOnly)
patch.save(buffer, 'PNG')


class Store:
    def frames(self, key):
        return [0]

    def patch(self, key, frame):
        return (10, 10, 20, 10, 'png', bytes(data))


folder = tempfile.mkdtemp()
shifted = layer(region=dict(made))
keyframes.store(shifted, {'region.x': [{'t': 0, 'value': 0.6}]})
video_layer_export.layer_track([{'key': 'k', 'store': Store(), 'first': 0, 'end': 1, 'width': 100, 'height': 100,
                                 'matte': None, 'place': place.placement_for(shifted, 25)}], (200, 200), 25, 1.0, folder)
out = QImage(os.path.join(folder, 'layers0000000.png'))
check('the export lays it moved, scaled to the video', (QColor.fromRgba(out.pixel(30, 30)).alpha(),
                                                        QColor.fromRgba(out.pixel(130, 30)).red()), (0, 255))

print('a turned mask')
mask = layer(role='mask', mask_shape='rect', region={'x': 0.25, 'y': 0.25, 'w': 0.5, 'h': 0.5}, id='m1')
mask['effects'] = []
place.set_rotation(mask, 45)
masked = layer(id='p1', mask={'id': 'm1'})
matte = video_layer_masks.matte_for(masked, [mask, masked], 25)
image = matte.image(10, 100, 100)
check('its corner cut away, its centre and the tips of the diamond in',
      [QColor.fromRgba(image.pixel(px, py)).alpha() > 128 for px, py in ((27, 27), (50, 50), (50, 18), (82, 50))],
      [False, True, True, True])
keyframes.store(mask, {'region.x': [{'t': 0, 'value': 0.0}, {'t': 4, 'value': 0.5}]})
place.set_rotation(mask, 0)
matte = video_layer_masks.matte_for(masked, [mask, masked], 25)
check('moving: at the start on the left, at the end on the right',
      [QColor.fromRgba(matte.image(frame, 100, 100).pixel(px, 50)).alpha() > 128
       for frame, px in ((0, 10), (0, 90), (99, 10), (99, 90))], [True, False, False, True])

print('stacking and render keys')
low = layer(0, 4, 1, region={'x': 0.0, 'y': 0.0, 'w': 0.2, 'h': 0.2}, id='low')
high = layer(0, 4, 2, region={'x': 0.6, 'y': 0.6, 'w': 0.2, 'h': 0.2}, id='high')
segments = [low, high]
check('apart: not below', cue_kinds.below(high, segments), [])
keyframes.store(low, {'region.x': [{'t': 0, 'value': 0.0}, {'t': 4, 'value': 0.6}]})
check('the lower one moves: it may be anywhere, so below', cue_kinds.below(high, segments) == [low], True)
before = video_layers.render_key(high, segments, 'media')
own = video_layers.render_key(low, segments, 'media')
keyframes.store(low, {'region.x': [{'t': 0, 'value': 0.0}, {'t': 4, 'value': 0.7}]})
check('moved otherwise: the one above is made again, the one moved is not',
      (video_layers.render_key(high, segments, 'media') != before, video_layers.render_key(low, segments, 'media') == own),
      (True, True))

print('the panel')
from subtitld.interface.translation import _  # noqa: E402
from subtitld.interface.video_layer_panel import VideoLayerPanel  # noqa: E402
from subtitld.interface import motion_tracking  # noqa: E402
shown_layer = layer(0, 4, 1, region={'x': 0.2, 'y': 0.2, 'w': 0.2, 'h': 0.2}, text='Spot')
session.SUBTITLE = Subtitle(segments=[shown_layer])
cue_ids.ensure_ids(session.SUBTITLE.segments)
shown_layer = session.SUBTITLE.segments[0]
session.SUBTITLE.selected = shown_layer
session.SUBTITLE.position = 1.0
panel = VideoLayerPanel(lambda: session.SUBTITLE.selected)
panel.show()
panel.refresh()
check('its five fields under the pile, as it stands at the playhead',
      (panel.place_box.isVisible(), [round(panel.place_spins[k].value(), 1) for k in ('x', 'y', 'w', 'h', 'rotation')],
       [panel.place_labels[k].text() for k in ('x', 'w', 'rotation')]),
      (True, [20.0, 20.0, 20.0, 20.0, 0.0], [_('video_layer.place_x'), _('video_layer.place_w'),
                                             _('video_layer.place_rotation')]))
layout = panel.layout()
check('under the pile', layout.indexOf(panel.place_box) > layout.indexOf(panel.pile_scroll), True)
steps = len(history.ALL_HISTORY)
changed = []
panel.changed.connect(lambda: changed.append(1))
panel.place_spins['x'].setValue(30)
panel.place_spins['rotation'].setValue(15)
check('two changes: the layer\'s own, one step', (shown_layer['region']['x'], shown_layer['rotation'],
                                                  len(history.ALL_HISTORY) - steps, bool(changed)), (0.3, 15.0, 1, True))
panel.place_keys['y'].toggle()
check('its key button: a key of y at the playhead', [(k['t'], k['value']) for k in keyframes.of(shown_layer)['region.y']],
      [(1.0, 0.2)])
session.SUBTITLE.position = 3.0
panel.refresh_place()
panel.place_spins['y'].setValue(60)
check('a value that moves: a key where the playhead is', [(k['t'], k['value']) for k in keyframes.of(shown_layer)['region.y']],
      [(1.0, 0.2), (3.0, 0.6)])
session.SUBTITLE.position = 2.0
panel.refresh_place()
check('the playhead between: shown between', round(panel.place_spins['y'].value(), 1), 40.0)
shown_layer['role'] = 'guide'
panel.refresh()
check('a guide: no placement', panel.place_box.isVisible(), False)
shown_layer.pop('role')
panel.refresh()

print('linked from a key button')
guide = guides.new_guide(0.0, 4.0, layer=2, text='Ball')
guide['id'] = 'g1'
tracking.store(guide, tracking.make('mock/steady', 1.0, [0.45, 0.45, 0.1, 0.1], 25.0,
                                    [[i / 25, 0.5 + i / 400, 0.5, 0.1, 0.1, 1.0] for i in range(100)], links=[]))
session.SUBTITLE.segments.append(guide)
guide = session.SUBTITLE.segments[-1]
menu = QMenu()
check('x of a picture layer: Link to a guide… offered', [a.text() for a in panel.place_keys['x'].add_link_actions(menu)],
      [_('keyframes.link_guide')])
offered = motion_tracking.guides_for(shown_layer, place.ROTATION, 2.0)
dialog = motion_tracking.PropertyLinkDialog(shown_layer, place.ROTATION, offered, None)
dialog.accept()
check('its turn linked: it turns as the track goes across', (tracking.linked(shown_layer, place.ROTATION)[1],
                                                           round(place.rotation_at(shown_layer, 3.0), 1)),
      ({'channel': 'x', 'property': 'rotation'}, 15.0 + 360 * 0.125))
dialog = motion_tracking.PropertyLinkDialog(shown_layer, place.X, offered, None)
dialog.accept()
check('x too, from the same guide', [link['property'] for link in tracking.of(shown_layer, 'g1')['links']],
      ['rotation', 'region.x'])
rect = place.region_at(shown_layer, 3.0)
near('it moves across with it, centred on the tracked box', rect['x'] + rect['w'] / 2, 0.5 + 75 / 400, 0.003)

print('FAILED:' if fails else 'ALL PASS', fails if fails else '')
sys.exit(1 if fails else 0)
