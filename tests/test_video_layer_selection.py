"""Effects that work on a selection that may move (VIDEO_LAYERS_PLAN.md, Selections): text or a thing taken
out of the picture. The layer's region, keyed and turned, or its mask, is handed to the add-on frame by frame
as a mask video (`mask_path`); it reads only the area the selection covers on any frame; what it makes is laid
where it was made (the placement chose what it worked on, it does not move what it made); the render key says
the keys, the turn and the mask.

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
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'src'))
sys.path.insert(0, str(HERE / 'addons_mock'))

from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
app = QApplication([])

import mock_patch_addon  # noqa: E402
from subtitld.modules import (cue_ids, cue_kinds, keyframes, session, video_layer_effects,  # noqa: E402
                              video_layer_masks, video_layer_place, video_layer_render, video_layer_store, video_layers)
from subtitld.modules.addons.manager import get_manager  # noqa: E402
from subtitld.modules.segment import Subtitle  # noqa: E402

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def wait(condition, seconds=60):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


folder = tempfile.mkdtemp()
clip = os.path.join(folder, 'clip.mp4')
subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=25:duration=3',
                '-pix_fmt', 'yuv420p', clip], check=True)
mock_patch_addon.install(session.PATH_SUBTITLD_ADDONS)
get_manager().discover()
video_layer_effects._selection_ids = (0.0, frozenset())

print('the effect')
erase = video_layer_effects.get('mock-patch/erase')
check('works on a selection, as its manifest says', (erase.selection, video_layer_effects.get('mock-patch/invert')
                                                      .selection), (True, False))

session.CONFIG = {}
session.VIDEO = {'filepath': clip, 'framerate': 25.0, 'duration': 3.0}
region = {'x': 0.1, 'y': 0.1, 'w': 0.2, 'h': 0.2}
layer = cue_kinds.new_video_layer(0.0, 0.4, layer=1, effect='mock-patch/erase', region=region)
plain = cue_kinds.new_video_layer(1.0, 1.4, layer=1, effect='mock-patch/invert', region=region)
session.SUBTITLE = Subtitle(segments=cue_ids.ensure_ids([layer, plain]))
layer, plain = session.SUBTITLE.segments
fingerprint = video_layers.media_fingerprint(clip)
store = video_layer_store.for_media(fingerprint)


def add_key(cue, path, at, value):
    keyframes.store(cue, keyframes.set_key(keyframes.of(cue) or {}, path, at, value))
    return True


check('a layer with it selects; one without does not', (video_layer_effects.selects(layer),
                                                         video_layer_effects.selects(plain)), (True, False))

# The selection moves right from x 0.1 to x 0.6 over its 10 frames.
add_key(layer, video_layer_place.X, 0.0, 0.1)
add_key(layer, video_layer_place.X, 0.36, 0.6)
plain_key = add_key(plain, video_layer_place.X, 0.0, 0.1) and add_key(plain, video_layer_place.X,
                                                                                            0.36, 0.6)
check('it moves', video_layer_place.moves(layer), True)
check('laid where it was made, unlike a layer that moves what it made',
      (video_layer_place.placement_at(layer, 0.2), video_layer_place.placement_at(plain, 0.2) is not None,
       video_layer_place.placement_for(layer, 25.0).at(5)), (None, True, None))

print('its selection')
first = video_layer_render.selection_image(layer, None, 0, 25.0, 320, 180)
last = video_layer_render.selection_image(layer, None, 9, 25.0, 320, 180)
check('white where the region is on that frame', (first.pixelColor(48, 27).red(), first.pixelColor(200, 27).red(),
                                                  last.pixelColor(48, 27).red(), last.pixelColor(200, 27).red()),
      (255, 0, 0, 255))
turned = dict(layer, rotation=45.0)
corner = video_layer_render.selection_image(turned, None, 0, 25.0, 320, 180)
check('turned with the layer', (corner.pixelColor(32, 18).red(), corner.pixelColor(48, 7).red()), (0, 255))

print('made')
key = video_layers.render_key(layer, session.SUBTITLE.segments, fingerprint, 25.0)
job = video_layer_render.make(layer)
result = []
job.finished.connect(lambda ok, message: result.append((ok, message)))
wait(lambda: result)
check('made', result, [(True, '')])
check('kept', store.patch(key, 0) is not None, True)
x0, y0, w0, h0, _codec, data0 = store.patch(key, 0)
x9, y9, w9, h9, _codec, data9 = store.patch(key, 9)
check('it read only what the selection covers, and a margin', (x0, y0, w0, h0) == (x9, y9, w9, h9)
      and x0 <= 32 and x0 + w0 >= 192 + 64, True)


def painted(data, x, y, at_x, at_y):
    image = QImage.fromData(data)
    return image.pixelColor(at_x - x, at_y - y).alpha()


check('painted where the selection is on each frame, not where it was made',
      (painted(data0, x0, y0, 48, 27), painted(data0, x0, y0, 200, 27),
       painted(data9, x9, y9, 48, 27), painted(data9, x9, y9, 200, 27)), (255, 0, 0, 255))

print('render keys')
add_key(layer, video_layer_place.X, 0.2, 0.3)
check('another key: another render', video_layers.render_key(layer, session.SUBTITLE.segments, fingerprint, 25.0)
      != key, True)
keyed = video_layers.render_key(layer, session.SUBTITLE.segments, fingerprint, 25.0)
layer['rotation'] = 10.0
check('a turn: another', video_layers.render_key(layer, session.SUBTITLE.segments, fingerprint, 25.0) != keyed,
      True)
layer.pop('rotation')

print('through a mask')
mask = cue_kinds.new_video_layer(0.0, 0.4, layer=2, region={'x': 0.5, 'y': 0.5, 'w': 0.25, 'h': 0.25})
mask['role'] = cue_kinds.MASK_ROLE
mask['mask_shape'] = 'rect'
mask['id'] = 'm1'
session.SUBTITLE.segments.append(mask)
before = video_layers.render_key(layer, session.SUBTITLE.segments, fingerprint, 25.0)
layer['mask'] = {'id': mask['id']}
check('linked', video_layer_masks.mask_of(layer, session.SUBTITLE.segments)['id'], 'm1')
check('its mask in the key', video_layers.render_key(layer, session.SUBTITLE.segments, fingerprint, 25.0) != before,
      True)
matte = video_layer_masks.matte_for(layer, session.SUBTITLE.segments, 25.0)
selected = video_layer_render.selection_image(layer, matte, 0, 25.0, 320, 180)
check('the selection is the mask, not the region', (selected.pixelColor(200, 112).red(),
                                                    selected.pixelColor(48, 27).red()), (255, 0))

print('nothing selected')
gone = cue_kinds.new_video_layer(2.0, 2.2, layer=1, effect='mock-patch/erase',
                                 region={'x': 0.1, 'y': 0.1, 'w': 0.2, 'h': 0.2})
gone['id'] = 'g1'
session.SUBTITLE.segments.append(gone)
add_key(gone, video_layer_place.X, 0.0, 3.0)
check('a selection off the picture: made, empty', video_layer_render.write_selection(
    gone, None, 25.0, 50, 5, 320, 180, os.path.join(folder, 'none.mkv')), None)

print()
print('FAILED:' if fails else 'ALL PASS', fails if fails else '')
sys.exit(1 if fails else 0)
