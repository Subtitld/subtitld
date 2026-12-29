"""A video element's opacity (modules.video_layer_place): keyable on picture
layers and masks, the same `opacity` path as a subtitle's; what a layer lays
faded as it is laid (preview, renders, export), a mask's matte faded; the
render keys of the layers above; kept by USF and by a cut; the layer panel's
field and key button.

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
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import (appearance, cue_ids, cue_kinds, history, keyframes, session, subtitles, tracking,
                              video_layer_builtin, video_layer_masks, video_layer_place as place, video_layers)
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


def alpha(image, x, y):
    return QColor.fromRgba(image.pixel(x, y)).alpha()


print('the value')
found = keyframes.registered(place.OPACITY)
check('one path for subtitles, titles and video elements, a number 0 to 1',
      (place.OPACITY, set(found.cues), found.type, found.clamp, found.default),
      ('opacity', {'subtitle', 'title', 'video'}, 'number', (0.0, 1.0), 1.0))
check('a video element may animate it',
      place.OPACITY in [found.path for found in keyframes.properties(cue_kinds.VIDEO)], True)
check('a subtitle still may', place.OPACITY in [found.path for found in keyframes.properties('subtitle')], True)
check('a guide\'s value is linkable no more than its placement: it is never drawn',
      place.fades(dict(layer(), role='guide', opacity=0.5)), False)
picture = layer(region={'x': 0.2, 'y': 0.2, 'w': 0.2, 'h': 0.2})
check('opaque: kept as none, does not fade', (place.opacity(picture), 'opacity' in picture, place.fades(picture)),
      (1.0, False, False))
place.set_value(picture, place.OPACITY, 1.0, 0.4)
check('set: its own field', (picture.get('opacity'), place.value_at(picture, place.OPACITY, 2.0), place.fades(picture)),
      (0.4, 0.4, True))
place.set_value(picture, place.OPACITY, 1.0, 7)
check('held to 0..1', picture.get('opacity'), None)
place.set_value(picture, place.OPACITY, 1.0, -1)
check('nothing below 0', picture.get('opacity'), 0.0)
place.set_value(picture, place.OPACITY, 1.0, 1.0)
check('back to opaque: dropped', 'opacity' in picture, False)
keyframes.store(picture, {'opacity': [{'t': 0, 'value': 1.0}, {'t': 4, 'value': 0.0}]})
near('keyed: halfway, half', place.opacity_at(picture, 2.0), 0.5)
place.set_value(picture, place.OPACITY, 1.0, 0.25)
check('set where it moves: a key at the playhead', [(k['t'], k['value']) for k in keyframes.of(picture)['opacity']],
      [(0, 1.0), (1.0, 0.25), (4, 0.0)])
check('fading alone: not moved', (place.moves(picture), place.placement_at(picture, 1.0)), (False, None))

print('faded')
patch = QImage(20, 10, QImage.Format_ARGB32_Premultiplied)
patch.fill(QColor('#ffff0000'))
check('opaque: the same picture', place.fade(patch, 1.0) is patch, True)
check('at 0: nothing', place.fade(patch, 0.0), None)
half = place.fade(patch, 0.5)
check('at half: half its alpha, still red', (abs(alpha(half, 5, 5) - 128) <= 1,
                                            half.pixelColor(5, 5).red() > 250), (True, True))
matte = QImage(4, 4, QImage.Format_Alpha8)
matte.fill(255)
faded = place.fade(matte, 0.5)
check('a matte stays one, halved', (faded.format() == QImage.Format_Alpha8, abs(faded.pixelColor(1, 1).alpha() - 128) <= 1),
      (True, True))

print('laid frame by frame')
fading = layer(region={'x': 0.1, 'y': 0.1, 'w': 0.2, 'h': 0.1})
keyframes.store(fading, {'opacity': [{'t': 0, 'value': 1.0}, {'t': 4, 'value': 0.0}]})
placement = place.placement_for(fading, 25)
check('a layer that only fades has a placement', placement is not None, True)
laid = [placement.lay(patch, 10, 10, frame, 100, 100) for frame in (0, 50, 100)]
check('opaque, then half, then gone; laid where it was made',
      [(None if image is None else round(alpha(image, 5, 5) / 255, 1), x, y) for image, x, y in laid],
      [(1.0, 10, 10), (0.5, 10, 10), (None, 10, 10)])
moving = layer(region={'x': 0.1, 'y': 0.1, 'w': 0.2, 'h': 0.1}, opacity=0.5)
keyframes.store(moving, {'region.x': [{'t': 0, 'value': 0.5}]})
image, x, y = place.placement_for(moving, 25).lay(patch, 10, 10, 0, 100, 100)
check('moved and faded', (x, y, round(alpha(image, 5, 5) / 255, 1)), (50, 10, 0.5))
check('an opaque layer that does not move has none', place.placement_for(layer(), 25), None)

print('exported faded')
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
video_layer_export.layer_track([{'key': 'k', 'store': Store(), 'first': 0, 'end': 1, 'width': 100, 'height': 100,
                                 'matte': None, 'place': place.placement_for(layer(opacity=0.5), 25)}],
                               (100, 100), 25, 1.0, folder)
out = QImage(os.path.join(folder, 'layers0000000.png'))
check('the export lays it half', abs(alpha(out, 15, 15) - 128) <= 2, True)

print('the preview')
from subtitld.interface import video_layer_patches  # noqa: E402
painter = video_layer_patches.PatchPainter()
shown = layer(region={'x': 0.1, 'y': 0.1, 'w': 0.2, 'h': 0.1}, opacity=0.5)
found = (None, patch, (10, 10, 100, 100))
rect, image, _where = painter._laid(shown, 'k', 0, found)
check('laid half', abs(alpha(image, 5, 5) - 128) <= 1, True)
shown['opacity'] = 0.25
rect, image, _where = painter._laid(shown, 'k', 0, found)
check('changed: not the one kept before', abs(alpha(image, 5, 5) - 64) <= 1, True)
check('opaque and unmoved: the patch itself', painter._laid(layer(), 'k', 0, found) is found, True)
check('its change changes what the preview keeps its keys by',
      video_layer_patches._signature([shown]) != video_layer_patches._signature([dict(shown, opacity=0.3)]), True)
painter.close()

print('a mask')
mask = layer(role='mask', mask_shape='rect', region={'x': 0.25, 'y': 0.25, 'w': 0.5, 'h': 0.5}, id='m1')
mask['effects'] = []
masked = layer(id='p1', mask={'id': 'm1'})
matte = video_layer_masks.matte_for(masked, [mask, masked], 25)
check('opaque: all of it inside', (alpha(matte.image(10, 100, 100), 50, 50), alpha(matte.image(10, 100, 100), 10, 10)),
      (255, 0))
mask['opacity'] = 0.5
matte = video_layer_masks.matte_for(masked, [mask, masked], 25)
check('at half: half inside, nothing outside',
      (abs(alpha(matte.image(10, 100, 100), 50, 50) - 128) <= 1, alpha(matte.image(10, 100, 100), 10, 10)), (True, 0))
masked['mask'] = {'id': 'm1', 'invert': True}
matte = video_layer_masks.matte_for(masked, [mask, masked], 25)
check('inverted at half: nothing inside, half outside',
      (alpha(matte.image(10, 100, 100), 50, 50), abs(alpha(matte.image(10, 100, 100), 10, 10) - 128) <= 1), (0, True))
masked['mask'] = {'id': 'm1'}
mask.pop('opacity')
keyframes.store(mask, {'opacity': [{'t': 0, 'value': 1.0}, {'t': 4, 'value': 0.0}]})
matte = video_layer_masks.matte_for(masked, [mask, masked], 25)
check('keyed: its matte fades with it', [round(alpha(matte.image(frame, 100, 100), 50, 50) / 255, 1) for frame in (0, 50, 99)],
      [1.0, 0.5, 0.0])
patched = matte.apply(patch, 45, 45, 50, 100, 100)
check('a patch through it shows half', abs(alpha(patched, 2, 2) - 128) <= 2, True)
keyframes.store(mask, {})
signature = video_layer_masks.signature(masked, [mask, masked], 'media', 25)
mask['opacity'] = 0.5
check('the mask\'s opacity is in what decides the matte',
      video_layer_masks.signature(masked, [mask, masked], 'media', 25) != signature, True)

print('render keys')
low = layer(0, 4, 1, region={'x': 0.0, 'y': 0.0, 'w': 0.5, 'h': 0.5}, id='low')
high = layer(0, 4, 2, region={'x': 0.2, 'y': 0.2, 'w': 0.5, 'h': 0.5}, id='high')
segments = [low, high]
before, own = video_layers.render_key(high, segments, 'media'), video_layers.render_key(low, segments, 'media')
low['opacity'] = 0.5
check('the lower one fades: the one above is made again, the one faded is not',
      (video_layers.render_key(high, segments, 'media') != before, video_layers.render_key(low, segments, 'media') == own),
      (True, True))
moved = layer(region={'x': 0.0, 'y': 0.0, 'w': 0.5, 'h': 0.5})
keyframes.store(moved, {'region.x': [{'t': 0, 'value': 0.2}]})
check('one that only moves: signed as before (renders above it are kept)', sorted(place.signature(moved)),
      ['keys', 'rotation'])

print('kept')
from subtitld.modules import usf  # noqa: E402
saved = layer(region={'x': 0.0, 'y': 0.0, 'w': 0.5, 'h': 0.5}, id='s1', opacity=0.6)
keyframes.store(saved, {'opacity': [{'t': 0, 'value': 0.6}, {'t': 2, 'value': 0.1}]})
back = usf._read_video_layer(usf._video_layer_element(saved))
check('USF keeps its opacity and its keys', (back.get('opacity'), keyframes.of(back).get('opacity')),
      (0.6, [{'t': 0, 'value': 0.6}, {'t': 2, 'value': 0.1}]))
check('opaque: nothing written', 'opacity' in usf._video_layer_element(layer(id='s2')).text if usf._video_layer_element(
    layer(id='s2')).text else False, False)
check('a cut keeps it', subtitles._kind_fields(saved).get('opacity'), 0.6)

print('the panel')
from subtitld.interface.translation import _  # noqa: E402
from subtitld.interface.video_layer_panel import VideoLayerPanel  # noqa: E402
shown_layer = layer(0, 4, 1, region={'x': 0.2, 'y': 0.2, 'w': 0.2, 'h': 0.2}, text='Spot')
session.SUBTITLE = Subtitle(segments=[shown_layer])
cue_ids.ensure_ids(session.SUBTITLE.segments)
shown_layer = session.SUBTITLE.segments[0]
session.SUBTITLE.selected = shown_layer
session.SUBTITLE.position = 1.0
panel = VideoLayerPanel(lambda: session.SUBTITLE.selected)
panel.show()
panel.refresh()
check('Opacity beside width and height, in percent', (panel.place_labels['opacity'].text(),
                                                      panel.place_spins['opacity'].value(),
                                                      panel.place_spins['opacity'].suffix().strip()),
      (_('video_layer.place_opacity'), 100.0, '%'))
check('its own tip', panel.place_spins['opacity'].toolTip(), _('video_layer.opacity_tip'))
steps = len(history.ALL_HISTORY)
panel.place_spins['opacity'].setValue(40)
check('set: the layer\'s own, one step', (shown_layer.get('opacity'), len(history.ALL_HISTORY) - steps), (0.4, 1))
panel.place_keys['opacity'].toggle()
session.SUBTITLE.position = 3.0
panel.refresh_place()
panel.place_spins['opacity'].setValue(0)
check('keyed: a key at each playhead', [(k['t'], k['value']) for k in keyframes.of(shown_layer)['opacity']],
      [(1.0, 0.4), (3.0, 0.0)])
session.SUBTITLE.position = 2.0
panel.refresh_place()
check('the playhead between: shown between', round(panel.place_spins['opacity'].value(), 1), 20.0)
check('a guide may follow into it', place.OPACITY in tracking.targets_for(shown_layer), True)

print()
print('FAILED:' if fails else 'ALL PASS', fails if fails else '')
sys.exit(1 if fails else 0)
