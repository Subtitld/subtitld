"""A shape's colour and softness that move (modules.video_layer_builtin,
shape keys): the key paths a wildcard registers (modules.keyframes), the
shapes as they stand at a moment, the preview's live picture and a mask's
matte drawn then, a render a picture for each frame that differs, the
render key, a shape taken away taking its keys, USF keeping them, and the
Shapes editor's key buttons.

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
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import (cue_ids, cue_kinds, history, keyframes, session, usf, video_layer_builtin as builtin,
                              video_layer_chain, video_layer_masks, video_layers)
from subtitld.modules.segment import Subtitle

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def rgba(image, x, y):
    color = image.pixelColor(x, y)
    return color.red(), color.green(), color.blue(), color.alpha()


red = {'kind': 'rect', 'x': 0.25, 'y': 0.25, 'w': 0.5, 'h': 0.5, 'color': '#ffff0000'}
blue = dict(red, x=0.0, w=0.2, color='#ff0000ff')


def layer(start=0.0, end=4.0):
    cue = cue_kinds.new_video_layer(start, end, layer=1)
    entry = video_layer_chain.new_entry(builtin.SHAPES, builtin.with_shapes({}, [red, blue]))
    video_layer_chain.set_effects(cue, [entry])
    return cue, entry['uid']


print('paths')
cue, uid = layer()
path = builtin.shape_path(uid, 0, 'color')
check('a shape\'s colour is a colour', keyframes.registered(path).type, keyframes.COLOR)
check('its softness a number, 0 to the most', keyframes.registered(builtin.shape_path(uid, 1, 'softness')).clamp,
      (0.0, builtin.MAX_SOFTNESS))
check('the pattern is no property a cue is offered',
      any('*' in found.path for found in keyframes.properties('video')), False)
check('nor another path', keyframes.registered('shapes.x.0.size'), None)

print('at a moment')
keyframes.store(cue, keyframes.set_key(keyframes.set_key(None, path, 0.0, '#ffff0000'), path, 2.0, '#ff0000ff'))
check('keyed', (builtin.shapes_keyed(cue), builtin.shapes_keyed(cue, uid), builtin.shapes_keyed(cue, 'other')),
      (True, True, False))
settings = video_layer_chain.effects_of(cue)[0]['settings']
check('before the first key, its value', builtin.shapes_of(builtin.shapes_at(cue, uid, settings, 0.0))[0]['color'],
      '#ffff0000')
middle = builtin.shapes_of(builtin.shapes_at(cue, uid, settings, 1.0))[0]['color']
check('half way, between', middle not in ('#ffff0000', '#ff0000ff'), True)
check('the other shape as it is', builtin.shapes_of(builtin.shapes_at(cue, uid, settings, 1.0))[1]['color'],
      '#ff0000ff')
check('its own value kept', builtin.shapes_of(settings)[0]['color'], '#ffff0000')
late = builtin.live_image(builtin.live_settings(cue, into=3.0), 100, 100)
check('the live picture at a moment', rgba(late, 50, 50), (0, 0, 255, 255))
check('without a moment, its own', rgba(builtin.live_image(builtin.live_settings(cue), 100, 100), 50, 50),
      (255, 0, 0, 255))

print('a render')
at = lambda frame: builtin.shapes_at(cue, uid, settings, frame / 25.0)  # noqa: E731
made = builtin.patches(builtin.SHAPES, settings, 64, 36, 0, 75, at=at)
check('a patch each frame', len(made), 75)
check('one picture where it holds still', made[60][2] is made[74][2], True)
check('another as it moves', made[0][2] != made[25][2], True)
check('the same keys, the same render key', video_layers.render_key(cue, [cue], 'f') == video_layers.render_key(
    dict(cue), [cue], 'f'), True)
still = dict(cue)
still.pop('animation')
check('keys make another render key', video_layers.render_key(cue, [cue], 'f') != video_layers.render_key(
    still, [still], 'f'), True)

print('a mask\'s matte')
mask = dict(cue, role=cue_kinds.MASK_ROLE)
picture = cue_kinds.new_video_layer(0.0, 4.0, layer=2)
video_layer_chain.set_effects(picture, [video_layer_chain.new_entry(builtin.FILL, {'color': '#ffffffff'})])
cue_ids.ensure_ids([mask, picture])
picture['mask'] = {'id': mask['id']}
keyframes.store(mask, keyframes.set_key(keyframes.set_key(None, builtin.shape_path(uid, 0, 'color'), 0.0, '#ffff0000'),
                                        builtin.shape_path(uid, 0, 'color'), 2.0, '#00ff0000'))
matte = video_layer_masks.Matte(picture, [mask, picture], 25.0)
check('a live matte', matte.live is not None, True)
check('the shape shows where it is opaque', matte.image(0, 100, 100).pixelColor(50, 50).alpha(), 255)
check('and not once it has faded', matte.image(75, 100, 100).pixelColor(50, 50).alpha(), 0)

print('a shape taken away')
keyframes.store(cue, keyframes.set_key(cue.get('animation'), builtin.shape_path(uid, 1, 'softness'), 0.0, 10.0))
builtin.drop_shape_keys(cue, uid, 0)
check('its keys gone, the next numbered as it now is', sorted(keyframes.of(cue)),
      [builtin.shape_path(uid, 0, 'softness')])
builtin.drop_shape_keys(cue, uid)
check('the effect\'s all gone', keyframes.of(cue), None)

print('kept by USF')
cue, uid = layer()
cue['id'] = 'v1'
keyframes.store(cue, keyframes.set_key(keyframes.set_key(None, builtin.shape_path(uid, 0, 'color'), 0.5, '#ffff0000'),
                                       builtin.shape_path(uid, 1, 'softness'), 1.0, 24.0))
back = usf.USFReader().read(usf.USFWriter().write([cue], language='en-us'))[0]
check('the keys come back', keyframes.of(back), keyframes.of(cue))
check('the entry keeps its uid', video_layer_chain.effects_of(back)[0]['uid'], uid)

print('the editor')
from subtitld.interface import keyframe_widgets, video_layer_shapes  # noqa: E402
from subtitld.interface.video_layer_panel import VideoLayerPanel  # noqa: E402
session.VIDEO = {'duration': 20.0, 'framerate': 25.0}
cue = cue_kinds.new_video_layer(1.0, 5.0, layer=1)
session.SUBTITLE = Subtitle(segments=[cue])
cue_ids.ensure_ids(session.SUBTITLE.segments)
cue = session.SUBTITLE.segments[0]
session.SUBTITLE.selected = cue
session.SUBTITLE.position = 1.0
panel = VideoLayerPanel(lambda: cue)
panel.resize(500, 400)
panel.show()
panel.refresh()
panel.pile.add(builtin.SHAPES)
app.processEvents()
editor = panel.pile.findChild(video_layer_shapes.ShapesEditor)
uid = editor.uid
check('a form\'s line: a key for its colour and one for its softness',
      [button.path for button in editor.lines[0]['keys']],
      [builtin.shape_path(uid, 0, 'color'), builtin.shape_path(uid, 0, 'softness')])
editor.lines[0]['keys'][1].toggle()
check('a first key holds its softness', keyframes.of(cue), {builtin.shape_path(uid, 0, 'softness'): [
    {'t': 0.0, 'value': 0.0}]})
session.SUBTITLE.position = 3.0
editor.refresh_keys()
editor.lines[0]['softness'].setValue(40)
check('changed at the playhead: a key there', [(k['t'], k['value']) for k in
                                               keyframes.of(cue)[builtin.shape_path(uid, 0, 'softness')]],
      [(0.0, 0.0), (2.0, 40.0)])
check('its own value stays', builtin.shapes_of(video_layer_chain.effects_of(cue)[0]['settings'])[0]['softness'], 0.0)
session.SUBTITLE.position = 2.0
editor.refresh_keys()
check('the line shows it at the playhead', editor.lines[0]['softness'].value(), 20.0)
history.history_undo()
cue = session.SUBTITLE.segments[0]
check('one undo takes the key back', len(keyframes.of(cue)[builtin.shape_path(uid, 0, 'softness')]), 1)
session.SUBTITLE.selected = cue
panel.layer = lambda: cue
panel.refresh()
app.processEvents()
editor = video_layer_shapes.editing(cue)
editor.add()
editor.remove(0)
check('a shape taken away takes its keys', keyframes.of(cue), None)

print()
print('FAILED: ' + ', '.join(fails) if fails else 'all passed')
sys.exit(1 if fails else 0)
