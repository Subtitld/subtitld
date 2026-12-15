"""Masks (VIDEO_LAYERS_PLAN.md, Masks): video layers that say where other
layers show. The model (role, shape, points, the link and its cleaning),
masks kept out of the picture, the render keys of the layers above a
masked one, USF and cuts carrying them; the mattes (drawn, feathered,
inverted, keyframed, outside the mask's time) and a patch laid through one.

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
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import (cue_kinds, keyframes, session, subtitles, usf, video_layer_export, video_layer_masks,
                              video_layer_store, video_layers)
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


def layer(cue_id, start, end, number, **fields):
    cue = dict(cue_kinds.new_video_layer(start, end, layer=number), id=cue_id)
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
keyframes.store(polygon, {'region': [{'t': 0, 'value': {'x': 0, 'y': 0, 'w': 0.5, 'h': 0.5}},
                                     {'t': 2, 'value': {'x': 0.5, 'y': 0.5, 'w': 0.5, 'h': 0.5}}]})
linked = layer('p5', 0, 2, 6, effect='mock/e', mask={'id': 'm2', 'invert': True, 'feather': 12.5})
read = {c['id']: c for c in usf.USFReader().read(usf.USFWriter().write([polygon, linked])) if c.get('kind') == 'video'}
check('polygon points', read['m2'].get('mask_points'), [[0.0, 0.0], [1.0, 0.0], [0.5, 1.0]])
check('its keyed region', keyframes.of(read['m2']) == keyframes.of(polygon), True)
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
      [c.get('mask') for c in session.SUBTITLE.segments if c.get('effect') == 'mock/e'],
      [{'id': 'm2', 'invert': True, 'feather': 12.5}] * 2)

print()
print('FAILED: ' + ', '.join(fails) if fails else 'ALL PASS')
sys.exit(1 if fails else 0)
