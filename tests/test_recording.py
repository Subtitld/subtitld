"""Record (modules.recording): a drag on the preview of a value that moves,
by keys or a guide it is linked to, keys it at the playhead while Record is
on (the default) or moves it all along while it is off; a value that does
not move takes the new value as before. A linked value's corrections by
hand (tracking's 'adjust') survive making its keys again, cutting and
joining, and the guide being followed again. The animation dialog's Record
button switches it.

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
from subtitld.modules import cue_kinds, guides, keyframes, position, recording, session, tracking, video_layer_place
from subtitld.modules.segment import Subtitle
from subtitld.interface import video_layer_region

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def near(value, want, within=1e-3):
    return value is not None and abs(float(value) - want) <= within


session.CONFIG = {}
session.VIDEO = {'duration': 100.0, 'framerate': 25}
session.SUBTITLE = Subtitle(segments=[])

print('the switch')
check('on unless switched off', recording.recording(), True)
recording.set_recording(False)
check('off, kept with the app', (recording.recording(), session.CONFIG['keyframes']['record']), (False, False))
recording.set_recording(True)


def keyed_layer():
    layer = cue_kinds.new_video_layer(10.0, 14.0, region={'x': 0.1, 'y': 0.1, 'w': 0.2, 'h': 0.2})
    animation = keyframes.set_key(None, 'region.x', 0.0, 0.1)
    animation = keyframes.set_key(animation, 'region.x', 2.0, 0.3)
    keyframes.store(layer, animation)
    return layer


print('a value with keys')
layer = keyed_layer()
recording.set_value(layer, 'region.x', 1.0, 0.5, record=True)
check('recording: a key at the playhead', [(k['t'], k['value']) for k in keyframes.of(layer)['region.x']],
      [(0.0, 0.1), (1.0, 0.5), (2.0, 0.3)])
layer = keyed_layer()
recording.set_value(layer, 'region.x', 1.0, 0.4, record=False)
check('not recording: every key moved by as much', [(k['t'], round(k['value'], 6)) for k in keyframes.of(layer)['region.x']],
      [(0.0, 0.3), (2.0, 0.5)])
check('nothing that does not move is touched', recording.set_value(layer, 'region.w', 1.0, 0.5), False)

print('a drag on the preview')
layer = keyed_layer()
video_layer_region.set_region(layer, {'x': 0.5, 'y': 0.3, 'w': 0.2, 'h': 0.2}, 11.0)
check('the x that moves keyed', [k['t'] for k in keyframes.of(layer)['region.x']], [0.0, 1.0, 2.0])
check('the y that does not: its own', (layer['region']['y'], 'region.y' in keyframes.of(layer)), (0.3, False))
recording.set_recording(False)
layer = keyed_layer()
video_layer_region.set_region(layer, {'x': 0.4, 'y': 0.1, 'w': 0.2, 'h': 0.2}, 11.0)
check('Record off: x moved all along', [round(k['value'], 6) for k in keyframes.of(layer)['region.x']], [0.3, 0.5])
recording.set_recording(True)


def tracked_layer():
    """A layer whose x and y follow a track that moves right 0.2 over 2 s."""
    layer = cue_kinds.new_video_layer(10.0, 14.0, region={'x': 0.1, 'y': 0.1, 'w': 0.2, 'h': 0.2})
    samples = [[t / 10, 0.3 + 0.01 * t, 0.5, 0.1, 0.1, 1.0] for t in range(21)]
    made = tracking.make('test/point', 0.0, [0.25, 0.45, 0.1, 0.1], 10.0, samples, layer,
                         links=tracking.REGION_LINKS, smoothing=0.0)
    tracking.apply(layer, made)
    return layer


print('a value linked to a track')
layer = tracked_layer()
check('the track moves it', (near(keyframes.value_at(layer, 'region.x', 0.0), 0.1),
                             near(keyframes.value_at(layer, 'region.x', 2.0), 0.3)), (True, True))
recording.set_value(layer, 'region.x', 1.0, 0.25, record=True)
check('recording: a correction there', tracking.of(layer)['adjust'], {'region.x': [[1.0, 0.05]]})
check('it stands where it was put', near(keyframes.value_at(layer, 'region.x', 1.0), 0.25, 0.003), True)
check('the track still moves it', near(keyframes.value_at(layer, 'region.x', 2.0) - keyframes.value_at(layer, 'region.x', 1.0),
                                       0.1, 0.003), True)
recording.set_value(layer, 'region.x', 2.0, 0.3, record=True)
check('a second: back on the track there', [[t, round(a, 3)] for t, a in tracking.of(layer)['adjust']['region.x']],
      [[1.0, 0.05], [2.0, 0.0]])
check('between them, eased off', near(keyframes.value_at(layer, 'region.x', 1.5), 0.275, 0.004), True)
tracking.apply(layer, dict(tracking.of(layer), smoothing=0.5))
check('kept when the keys are made again', [t for t, _a in tracking.of(layer)['adjust']['region.x']], [1.0, 2.0])

layer = tracked_layer()
recording.set_value(layer, 'region.x', 1.0, 0.3, record=False)
check('not recording: the whole correction moved', tracking.of(layer)['adjust'], {'region.x': [[0.0, 0.1]]})
check('all along', (near(keyframes.value_at(layer, 'region.x', 0.0), 0.2, 0.003),
                    near(keyframes.value_at(layer, 'region.x', 2.0), 0.4, 0.003)), (True, True))

print('a drag on a linked layer')
layer = tracked_layer()
now = video_layer_place.region_at(layer, 1.0)
video_layer_region.set_region(layer, dict(now, x=now['x'] + 0.05, y=now['y'] - 0.02), 11.0)
adjust = tracking.of(layer)['adjust']
check('x and y corrected at the playhead', ({path: [t for t, _a in keys] for path, keys in adjust.items()},
                                            round(adjust['region.x'][0][1], 3), round(adjust['region.y'][0][1], 3)),
      ({'region.x': [1.0], 'region.y': [1.0]}, 0.05, -0.02))

print('a subtitle\'s linked margins')
cue = {'start': 20.0, 'end': 24.0, 'text': 'Hi'}
samples = [[t / 10, 0.5, 0.5 - 0.01 * t, 0.1, 0.1, 1.0] for t in range(21)]
made = tracking.make('test/point', 0.0, [0.45, 0.45, 0.1, 0.1], 10.0, samples, cue, smoothing=0.0)
tracking.apply(cue, made)
before = position.as_percent(keyframes.value_at(cue, 'position.v', 1.0))
place = position.at(cue, 1.0)._replace(v=position.percent(before + 5))
recording.set_margins(cue, place, 1.0)
check('its vertical margin corrected there', [[t, round(a, 1)] for t, a in tracking.of(cue)['adjust']['position.v']],
      [[1.0, 5.0]])
check('it stands there', near(position.as_percent(keyframes.value_at(cue, 'position.v', 1.0)), before + 5, 0.3), True)

print('a subtitle moved off its place')
from subtitld.modules import appearance  # noqa: E402


def sliding():
    cue = {'start': 0.0, 'end': 4.0, 'text': 'Hi', 'offset': {'y': 2.0}}
    animation = keyframes.set_key(None, appearance.X, 0.0, 0.0)
    keyframes.store(cue, keyframes.set_key(animation, appearance.X, 2.0, 20.0))
    return cue


def offsets(cue):
    return [(key['t'], round(key['value'], 2)) for key in keyframes.of(cue)[appearance.X]]


recording.set_recording(True)
cue = sliding()
recording.set_offset(cue, 15.0, 5.0, 1.0)
check('recording: a key at the playhead, the axis with none its own value', (offsets(cue), cue['offset']['y']),
      ([(0.0, 0.0), (1.0, 15.0), (2.0, 20.0)], 5.0))
cue = sliding()
recording.set_offset(cue, 10.0, 5.0, 1.0)
check('no key on an axis that did not change', offsets(cue), [(0.0, 0.0), (2.0, 20.0)])
recording.set_recording(False)
recording.set_offset(cue, 15.0, 5.0, 1.0)
check('not recording: moved all along', offsets(cue), [(0.0, 5.0), (2.0, 25.0)])
recording.set_recording(True)

print('cut and joined')
layer = tracked_layer()
tracking.add_adjustment(layer, 'region.x', 1.0, 0.05)
tracking.add_adjustment(layer, 'region.x', 3.0, -0.05)
first, second = tracking.split(layer, 2.0)
check('each half holds what it held at the cut', (first['adjust']['region.x'], second['adjust']['region.x']),
      ([[1.0, 0.05], [2.0, 0.025]], [[0.0, 0.025], [1.0, 0.0]]))
joined = tracking.join(dict(layer, end=12.0, tracking=first), dict(layer, start=12.0, tracking=second))
check('joined, one after the other', joined['adjust']['region.x'], [[1.0, 0.05], [2.0, 0.025], [3.0, 0.0]])

print('a layer linked to a guide sits on the tracked box')
guide = guides.new_guide(10.0, 14.0, layer=2)
guide['id'] = 'g0'
guide['tracking'] = tracking.make('test/point', 1.0, [0.25, 0.45, 0.1, 0.1], 10.0,
                                  [[t / 10, 0.3 + 0.01 * t, 0.5, 0.1, 0.1, 1.0] for t in range(21)], links=[])
placed = cue_kinds.new_video_layer(10.0, 14.0, region={'x': 0.6, 'y': 0.1, 'w': 0.2, 'h': 0.3})
tracking.apply(placed, guides.follow(placed, guide, links=tracking.REGION_LINKS))
for at, centre in ((1.0, 0.4), (0.0, 0.3), (2.0, 0.5)):
    rect = video_layer_place.region_at(placed, at)
    check(f'centred on it at {at} s, its size kept', (round(rect['x'] + rect['w'] / 2, 3), round(rect['y'] + rect['h'] / 2, 3),
                                                       rect['w'], rect['h']), (centre, 0.5, 0.2, 0.3))
only_x = cue_kinds.new_video_layer(10.0, 14.0, region={'x': 0.6, 'y': 0.1, 'w': 0.2, 'h': 0.3})
tracking.apply(only_x, guides.follow(only_x, guide, links=[{'channel': 'x', 'property': 'region.x'}]))
rect = video_layer_place.region_at(only_x, 1.0)
check('only x linked: centred across, its own height', (round(rect['x'] + rect['w'] / 2, 3), rect['y']), (0.4, 0.1))

print('a guide followed again')
guide = guides.new_guide(10.0, 14.0, layer=2)
guide['id'] = 'g1'
guide['tracking'] = tracking.make('test/point', 0.0, [0.25, 0.45, 0.1, 0.1], 10.0,
                                  [[t / 10, 0.3 + 0.01 * t, 0.5, 0.1, 0.1, 1.0] for t in range(21)], links=[])
follower = cue_kinds.new_video_layer(10.0, 14.0, region={'x': 0.1, 'y': 0.1, 'w': 0.2, 'h': 0.2})
follower['id'] = 'f1'
tracking.apply(follower, guides.follow(follower, guide, links=tracking.REGION_LINKS))
session.SUBTITLE = Subtitle(segments=[guide, follower])
follower = session.SUBTITLE.segments[1]
recording.set_value(follower, 'region.x', 1.0, keyframes.value_at(follower, 'region.x', 1.0) + 0.05)
guides.refresh(session.SUBTITLE.segments[0], session.SUBTITLE.segments)
check('its corrections stay', [[t, round(a, 3)] for t, a in tracking.of(follower, 'g1')['adjust']['region.x']],
      [[1.0, 0.05]])

print('followed again after its size changed')


def middles(layer, times=(0.0, 1.0, 2.0)):
    """[(how far its middle is from the guide's across, down, its width, its height)] at `times`."""
    out = []
    for at in times:
        rect = video_layer_place.region_at(layer, at)
        out.append((round(rect['x'] + rect['w'] / 2 - (0.3 + 0.1 * at), 3), round(rect['y'] + rect['h'] / 2 - 0.5, 3),
                    round(rect['w'], 3), round(rect['h'], 3)))
    return out


def follower_of(guide, region):
    layer = cue_kinds.new_video_layer(10.0, 14.0, region=region)
    layer['id'] = 'f2'
    tracking.apply(layer, guides.follow(layer, guide, links=tracking.REGION_LINKS))
    session.SUBTITLE = Subtitle(segments=[guide, layer])
    return session.SUBTITLE.segments[1]


guide = guides.new_guide(10.0, 14.0, layer=2)
guide['id'] = 'g2'
guide['tracking'] = tracking.make('test/point', 0.0, [0.25, 0.45, 0.1, 0.1], 10.0,
                                  [[t / 10, 0.3 + 0.01 * t, 0.5, 0.1, 0.1, 1.0] for t in range(21)], links=[])
# No selection yet (the whole picture), then one made about its middle, as a handle dragged with Alt makes it.
whole = follower_of(guide, None)
check('no selection: the whole picture, its middle on the guide', middles(whole), [(0.0, 0.0, 1.0, 1.0)] * 3)
now = video_layer_place.region_at(whole, 1.0)
video_layer_region.set_region(whole, {'x': now['x'] + 0.38, 'y': now['y'] + 0.42, 'w': 0.24, 'h': 0.16}, 11.0)
check('a selection made about its middle: on the guide all along', middles(whole), [(0.0, 0.0, 0.24, 0.16)] * 3)
guides.refresh_moved([whole], session.SUBTITLE.segments)
check('followed again (the layer moved or trimmed): where it was', middles(whole), [(0.0, 0.0, 0.24, 0.16)] * 3)
check('its corrections no longer hold what its size took: nothing left of them',
      tracking.of(whole, 'g2').get('adjust'), {'region.x': [[1.0, 0.0]], 'region.y': [[1.0, 0.0]]})
guides.refresh(session.SUBTITLE.segments[0], session.SUBTITLE.segments)
check('and again: still', middles(whole), [(0.0, 0.0, 0.24, 0.16)] * 3)
# A side dragged out: the other side stays where it is, before and after.
sided = follower_of(guide, {'x': 0.1, 'y': 0.1, 'w': 0.2, 'h': 0.2})
now = video_layer_place.region_at(sided, 1.0)
video_layer_region.set_region(sided, dict(now, w=0.3), 11.0)
check('its right side dragged out: its left side stays', middles(sided), [(0.05, 0.0, 0.3, 0.2)] * 3)
guides.refresh_moved([sided], session.SUBTITLE.segments)
check('followed again: its left side still', middles(sided), [(0.05, 0.0, 0.3, 0.2)] * 3)
check('held by a correction all along', [[t, round(a, 3)] for t, a in tracking.of(sided, 'g2')['adjust']['region.x']],
      [[0.0, 0.05]])
# Moved off the guide by hand, then made smaller about its middle.
moved = follower_of(guide, {'x': 0.1, 'y': 0.1, 'w': 0.2, 'h': 0.2})
now = video_layer_place.region_at(moved, 1.0)
video_layer_region.set_region(moved, dict(now, x=now['x'] + 0.1), 11.0)
now = video_layer_place.region_at(moved, 2.0)
video_layer_region.set_region(moved, {'x': now['x'] + 0.05, 'y': now['y'] + 0.05, 'w': 0.1, 'h': 0.1}, 12.0)
before = middles(moved)
guides.refresh_moved([moved], session.SUBTITLE.segments)
check('two corrections at two moments, then followed again: where it was', middles(moved), before)
check('both still at their moments', [t for t, _a in tracking.of(moved, 'g2')['adjust']['region.x']], [1.0, 2.0])
# Nothing changed: nothing made.
plain = follower_of(guide, {'x': 0.1, 'y': 0.1, 'w': 0.2, 'h': 0.2})
guides.refresh_moved([plain], session.SUBTITLE.segments)
check('its size as it was: no correction made', tracking.of(plain, 'g2').get('adjust'), None)

print('a layer that draws shapes follows by its shapes')
from subtitld.modules import video_layer_builtin, video_layer_chain  # noqa: E402


def shapes_layer(*boxes):
    layer = cue_kinds.new_video_layer(10.0, 14.0, effect=video_layer_builtin.SHAPES)
    layer['id'] = 'f3'
    entries = video_layer_chain.effects_of(layer)
    entries[0]['settings'] = video_layer_builtin.with_shapes(
        entries[0].get('settings') or {}, [dict(video_layer_builtin.new_shape(), x=x, y=y, w=w, h=h) for x, y, w, h in boxes])
    video_layer_chain.set_effects(layer, entries)
    return layer


def shapes_middle(layer, at):
    """Where the middle of its shapes stands on the picture `at` seconds in, less the guide's box's."""
    rect = video_layer_place.region_at(layer, at)
    across, down = tracking._shown_middle(layer)
    return round(rect['x'] + across * rect['w'] - (0.3 + 0.1 * at), 3), round(rect['y'] + down * rect['h'] - 0.5, 3)


# One shape, drawn away from the picture's middle (its own at 0.2, 0.25).
drawn = shapes_layer((0.1, 0.2, 0.2, 0.1))
tracking.apply(drawn, guides.follow(drawn, guide, links=tracking.REGION_LINKS))
session.SUBTITLE = Subtitle(segments=[guide, drawn])
drawn = session.SUBTITLE.segments[1]
check('its shape on the guide\'s box all along, wherever it was drawn', [shapes_middle(drawn, at) for at in (0.0, 1.0, 2.0)],
      [(0.0, 0.0)] * 3)
check('the whole picture it is drawn on moved for that, its size kept',
      [round(video_layer_place.region_at(drawn, 1.0)[key], 3) for key in ('x', 'y', 'w', 'h')], [0.2, 0.25, 1.0, 1.0])
# The shape moved by hand on its own picture, then the layer made again from the guide.
entries = video_layer_chain.effects_of(drawn)
entries[0]['settings'] = video_layer_builtin.with_shapes(
    entries[0]['settings'], [dict(video_layer_builtin.shapes_of(entries[0]['settings'])[0], x=0.3)])
video_layer_chain.set_effects(drawn, entries)
check('the shape moved by hand: that far from the box', shapes_middle(drawn, 1.0), (0.2, 0.0))
guides.refresh_moved([drawn], session.SUBTITLE.segments)
check('followed again: still where it was put', [shapes_middle(drawn, at) for at in (0.0, 1.0, 2.0)], [(0.2, 0.0)] * 3)
# Two shapes: the middle of both.
both = shapes_layer((0.0, 0.0, 0.2, 0.2), (0.4, 0.2, 0.2, 0.2))
tracking.apply(both, guides.follow(both, guide, links=tracking.REGION_LINKS))
check('two shapes: the middle of the two on the box', shapes_middle(both, 1.0), (0.0, 0.0))
# A shape in the picture's middle, as a new one is: the picture's middle on the box, as before.
new = cue_kinds.new_video_layer(10.0, 14.0, effect=video_layer_builtin.SHAPES)
tracking.apply(new, guides.follow(new, guide, links=tracking.REGION_LINKS))
rect = video_layer_place.region_at(new, 1.0)
check('a new shape, in the picture\'s middle: the picture\'s middle on the box',
      (round(rect['x'] + 0.5, 3), round(rect['y'] + 0.5, 3)), (0.4, 0.5))
# Only a selection (no shapes): its own middle, as it was.
check('a selection with no shapes: its own middle', tracking._shown_middle(follower), None)

print('the animation dialog\'s Record')
from subtitld.interface import animation_dialog
recording.set_recording(True)
dialog = animation_dialog.AnimationDialog(keyed_layer())
button = dialog.record_button
check('on, and says so', (button.isChecked(), button.text(), button.toolTip().startswith('Recording')),
      (True, 'Record', True))
button.click()
check('off for the app', (recording.recording(), button.toolTip().startswith('Not recording')), (False, True))
dialog.reject()
check('a new dialog shows it off', animation_dialog.AnimationDialog(keyed_layer()).record_button.isChecked(), False)
recording.set_recording(True)

print()
print('FAILED: ' + ', '.join(fails) if fails else 'all passed')
sys.exit(1 if fails else 0)
