"""Motion tracking (modules.tracking, MOTION_TRACKING_PLAN.md): the
'tracking' dict, lost stretches bridged or held, zero-phase smoothing,
movement relative to the reference frame, links to the margins for each of
the nine alignments and across, the fewest keys that follow the track, keys
written only inside the track's span, cutting and joining.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import math, os, sys, tempfile
from pathlib import Path
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from subtitld.modules import keyframes, position, tracking, video_layer_masks  # noqa: F401 (registers region)

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def near(name, got, want, within):
    ok = got is not None and abs(got - want) <= within
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r} ± {within})'))
    if not ok:
        fails.append(name)


RATE = 25.0


def track(xs, ys, reference=0.0, confidence=None, links=tracking.DEFAULT_LINKS, smoothing=0.0, tolerance=0.002):
    samples = [[i / RATE, x, y, 0.1, 0.1, (confidence[i] if confidence else 0.9)] for i, (x, y) in enumerate(zip(xs, ys))]
    return tracking.clean({'tracker': 'test/fake', 'reference': reference, 'box': [0.45, 0.45, 0.1, 0.1],
                           'rate': RATE, 'samples': samples, 'links': list(links), 'smoothing': smoothing,
                           'tolerance': tolerance})


def cue(text='Hello', start=10.0, end=14.0, **fields):
    found = {'start': start, 'end': end, 'text': text}
    found.update(fields)
    return found


print('The dict')
check('nothing is no tracking', tracking.clean({}), None)
check('no samples is no tracking', tracking.clean({'reference': 0, 'samples': []}), None)
found = tracking.clean({'reference': 0.5, 'samples': [[0.04, 0.5, 0.5, 0.1, 0.1, 2], 'bad', [0, 0.4, 0.5, -1, 0.1, 0.5],
                                                       [-1, 0, 0, 0, 0, 1]],
                        'links': [{'channel': 'x', 'property': 'position.h'}, {'channel': 'x', 'property': 'position.v'},
                                  {'channel': 'x', 'property': 'position.h', 'factor': 2},
                                  {'channel': 'z', 'property': 'position.v'}, {'channel': 'y', 'property': 'region'},
                                  {'channel': 'w', 'property': 'position.v', 'factor': 1.0},
                                  {'channel': 'h', 'property': 'region.h', 'factor': 'bad'},
                                  {'channel': 'y', 'property': 'region.x', 'factor': -500}]})
check('samples sorted, bad ones dropped, clamped', found['samples'], [[0.0, 0.4, 0.5, 0.0, 0.1, 0.5], [0.04, 0.5, 0.5, 0.1, 0.1, 1.0]])
check('one link a channel and property, to what a channel may drive, a factor of 1 not said, the factor clamped',
      found['links'], [{'channel': 'x', 'property': 'position.h'}, {'channel': 'x', 'property': 'position.v'},
                       {'channel': 'w', 'property': 'position.v'}, {'channel': 'h', 'property': 'region.h'},
                       {'channel': 'y', 'property': 'region.x', 'factor': -100.0}])
check('defaults', (found['smoothing'], found['tolerance']), (tracking.DEFAULT_SMOOTHING, tracking.DEFAULT_TOLERANCE))
subtitle = cue()
tracking.store(subtitle, {'nonsense': 1})
check('storing nothing leaves no field', 'tracking' in subtitle, False)
check('from frames', tracking.from_frames([[251, 0.5, 0.5, 0.1, 0.1, 1], [250, 0.4, 0.5, 0.1, 0.1, 1]], 10.0, 25.0),
      [[0.0, 0.4, 0.5, 0.1, 0.1, 1.0], [0.04, 0.5, 0.5, 0.1, 0.1, 1.0]])

print('Lost stretches')
xs = [0.5 + 0.01 * i for i in range(40)]
ys = [0.5] * 40
confidence = [0.9] * 40
for i in range(10, 15):           # 0.2 s: bridged
    confidence[i] = 0
for i in range(20, 35):           # 0.6 s: held
    confidence[i] = 0
found = track(xs, ys, confidence=confidence)
check('gaps', [(round(a, 2), round(b, 2), bridged) for a, b, bridged in tracking.gaps(found)],
      [(0.4, 0.56, True), (0.8, 1.36, False)])
filled = tracking.path(found)
near('a short gap is a straight line', filled[12][1], xs[12], 1e-9)
near('a long gap holds the last found', filled[30][1], xs[19], 1e-9)
confidence = [0] * 5 + [0.9] * 35
filled = tracking.path(track(xs, ys, confidence=confidence))
near('before any was found, the first found', filled[0][1], xs[5], 1e-9)

print('Smoothing')
times = [i / RATE for i in range(50)]
line = [0.1 + 0.004 * i for i in range(50)]
smoothed = tracking.smooth(line, times, 1.0)
near('a straight path stays straight', max(abs(a - b) for a, b in zip(line, smoothed)), 0.0, 1e-9)
noisy = [0.5 + (0.01 if i % 2 else -0.01) for i in range(50)]
smoothed = tracking.smooth(noisy, times, 0.5)
near('jitter goes', max(abs(value - 0.5) for value in smoothed[5:-5]), 0.0, 0.001)
check('0 leaves it', tracking.smooth(noisy, times, 0), noisy)
peak = [math.exp(-((t - 1.0) / 0.3) ** 2) for t in times]
smoothed = tracking.smooth(peak, times, 0.5)
check('no lag: the peak stays where it was', smoothed.index(max(smoothed)), peak.index(max(peak)))

print('Movement, relative to the reference frame')
xs = [0.3 + 0.01 * i for i in range(50)]
ys = [0.6 - 0.002 * i for i in range(50)]
found = track(xs, ys, reference=1.0)
times, dx, dy = tracking.movement(found)
near('none on the reference frame', dx[25], 0.0, 1e-9)
near('to the right after it', dx[49], 0.24, 1e-9)
near('up before it moves down', dy[0], 0.05, 1e-9)

print('Margins, for each of the nine places')
# A box moving right by 0.1 and down by 0.05 over two seconds.
xs = [0.5 + 0.1 * i / 49 for i in range(50)]
ys = [0.5 + 0.05 * i / 49 for i in range(50)]
for keypad in range(1, 10):
    subtitle = cue(text=('{\\an%d}' % keypad) + 'Here', end=12.0, position={'h': '10%', 'v': '10%'})
    found = track(xs, ys)
    tracking.apply(subtitle, found, free=False)
    column, row = (keypad - 1) % 3, (keypad - 1) // 3
    across_sign = -1 if column == 2 else 1
    down_sign = -1 if row == 0 else 1
    end_place = position.at(subtitle, 1.96)
    start_place = position.at(subtitle, 0.0)
    near(f'{keypad}: stays put on the reference frame (h)', position.as_percent(start_place.h), 10.0, 0.06)
    near(f'{keypad}: h follows to the right', position.as_percent(end_place.h) - 10.0, 10.0 * across_sign, 0.15)
    near(f'{keypad}: v follows down', position.as_percent(end_place.v) - 10.0, 5.0 * down_sign, 0.15)

print('A margin it does not say starts where the safe area puts it')
subtitle = cue(text='Bottom')
tracking.apply(subtitle, track(xs, ys), free=False)
near('h of a centred one from 0', position.as_percent(position.at(subtitle, 1.96).h), 10.0, 0.15)
near('v from the safe area', position.as_percent(position.at(subtitle, 1.96).v), 5.0, 0.15)
check('the base place is not written', subtitle.get('position'), None)

print('A link across')
subtitle = cue(text='Bottom', position={'h': '0%', 'v': '20%'})
found = track(xs, ys, links=[{'channel': 'x', 'property': 'position.v'}])
tracking.apply(subtitle, found, free=False)
# Right is taken as down, as a drag takes them: a bottom subtitle comes down.
near('x moves the vertical margin', position.as_percent(position.at(subtitle, 1.96).v), 10.0, 0.15)
check('and nothing else', keyframes.animates(subtitle, 'position.h'), False)

print('The fewest keys')
times = [i / RATE for i in range(100)]
values = [10.0 + 0.2 * i for i in range(100)]
check('a straight line is two keys', tracking.reduce(times, values, 0.2), [0, 99])
values = [10.0 + 5 * math.sin(t * 2) for t in times]
for free in (False, True):
    keys = tracking.keys_for(times, values, 0.002, free=free)
    subtitle = cue(end=14.0, animation={'position.h': keys})
    worst = max(abs(keyframes.scalar(keyframes.LENGTH, keyframes.value_at(subtitle, 'position.h', t)) - value)
                for t, value in zip(times, values))
    near(f'{"free" if free else "linear"} keys follow within the tolerance', worst, 0.0, 0.2 + 0.01)
    print(f'     {len(keys)} keys for 4 s')
linear, curved = tracking.keys_for(times, values, 0.002, free=False), tracking.keys_for(times, values, 0.002)
check('free handles are fitted', any(key.get('ease') == keyframes.FREE for key in curved), True)

print('Keys only inside the span')
subtitle = cue(text='Bottom', end=16.0, position={'h': '0%', 'v': '10%'},
               animation={'position.v': [{'t': 0.5, 'value': '0%'}, {'t': 1.5, 'value': '40%'},
                                         {'t': 5.0, 'value': '10%'}],
                          'position.h': [{'t': 1.0, 'value': '5%'}]})
xs = [0.5] * 26
ys = [0.5 + 0.004 * i for i in range(26)]      # 1 s from 1.0
samples = [[1.0 + i / RATE, x, y, 0.1, 0.1, 0.9] for i, (x, y) in enumerate(zip(xs, ys))]
found = tracking.make('test/fake', 1.0, [0.45, 0.45, 0.1, 0.1], RATE, samples, cue=subtitle,
                      links=[{'channel': 'y', 'property': 'position.v'}], smoothing=0)
tracking.apply(subtitle, found, free=False)
times = [key['t'] for key in keyframes.of(subtitle)['position.v']]
check('the key before the span and the one after stay', (0.5 in times, 5.0 in times), (True, True))
check('the key inside it goes', 1.5 in times, False)
check('a margin no link drives is left alone', keyframes.of(subtitle)['position.h'], [{'t': 1.0, 'value': '5%'}])
check('kept with the cue', tracking.of(subtitle)['links'], [{'channel': 'y', 'property': 'position.v'}])
check('anchor: where it stood on the reference frame', tracking.of(subtitle)['anchor'], {'h': '5%', 'v': '20%'})

print('Changing the links')
relinked = dict(tracking.of(subtitle), links=[{'channel': 'y', 'property': 'position.h'}])
tracking.apply(subtitle, relinked, free=False)
times = [key['t'] for key in keyframes.of(subtitle)['position.v']]
check('the old link\'s keys go', times, [0.5, 5.0])
check('the new one keys h', len(keyframes.of(subtitle)['position.h']) >= 2, True)

print('Removing the tracking')
tracking.remove(subtitle)
check('no tracking', 'tracking' in subtitle, False)
check('hand-made keys stay', [key['t'] for key in keyframes.of(subtitle)['position.v']], [0.5, 5.0])
check('the base place stays', subtitle['position'], {'h': '0%', 'v': '10%'})

print('Cutting and joining')
subtitle = cue(text='Bottom', start=10.0, end=12.0)
xs = [0.5 + 0.002 * i for i in range(50)]
ys = [0.5] * 50
tracking.apply(subtitle, track(xs, ys, reference=0.4))
first, second = tracking.split(subtitle, 1.0)
check('first half up to the cut', (first['samples'][0][0], first['samples'][-1][0]), (0.0, 0.96))
check('second half counted from its own start', (second['samples'][0][0], second['samples'][-1][0]), (0.0, 0.96))
check('the first keeps the reference', first['reference'], 0.4)
check('the second\'s reference is its first sample', second['reference'], 0.0)
a, b = cue(start=10.0, end=11.0, tracking=first), cue(start=11.0, end=12.0, tracking=second)
joined = tracking.join(a, b)
check('joined again: all the samples', len(joined['samples']), 50)
check('in order', joined['samples'][25][0], 1.0)
other = dict(second, links=[])
check('different links: the first\'s only', len(tracking.join(a, cue(start=11.0, end=12.0, tracking=other))['samples']), 25)
check('only the second tracked: moved', tracking.join(cue(start=10.0, end=11.0), b)['samples'][0][0], 1.0)

print('A factor')
xs = [0.5 + 0.1 * i / 49 for i in range(50)]
ys = [0.5] * 50
subtitle = cue(text='Bottom', position={'h': '0%', 'v': '20%'})
tracking.apply(subtitle, track(xs, ys, links=[{'channel': 'x', 'property': 'position.v', 'factor': 0.5}]), free=False)
near('half as far', position.as_percent(position.at(subtitle, 1.96).v), 15.0, 0.15)
subtitle = cue(text='Bottom', position={'h': '0%', 'v': '20%'})
tracking.apply(subtitle, track(xs, ys, links=[{'channel': 'x', 'property': 'position.v', 'factor': -1}]), free=False)
near('-1 the other way', position.as_percent(position.at(subtitle, 1.96).v), 30.0, 0.15)
subtitle = cue(text='Bottom', position={'h': '0%', 'v': '20%'})
tracking.apply(subtitle, track(xs, ys, links=[{'channel': 'x', 'property': 'position.v'},
                                              {'channel': 'y', 'property': 'position.v'}]), free=False)
near('two channels on one margin add up', position.as_percent(position.at(subtitle, 1.96).v), 10.0, 0.15)


def sized(ws, hs, links, reference=0.0):
    samples = [[i / RATE, 0.5, 0.5, w, h, 0.9] for i, (w, h) in enumerate(zip(ws, hs))]
    return tracking.clean({'tracker': 'test/fake', 'reference': reference, 'samples': samples, 'links': links,
                           'smoothing': 0.0, 'tolerance': 0.002})


print('The size channels')
ws = [0.1 + 0.2 * i / 49 for i in range(50)]
hs = [0.1] * 50
times, found = tracking.changes(sized(ws, hs, []))
near('wider since the reference frame', found['w'][-1], 0.2, 1e-9)
near('as tall', found['h'][-1], 0.0, 1e-9)
subtitle = cue(text='Bottom', position={'h': '0%', 'v': '20%'})
tracking.apply(subtitle, sized(ws, hs, [{'channel': 'w', 'property': 'position.v', 'factor': 0.5}]), free=False)
near('a size moves a margin', position.as_percent(position.at(subtitle, 1.96).v), 10.0, 0.15)

print('A region sized about its centre')
mask = {'start': 0.0, 'end': 4.0, 'kind': 'video', 'region': {'x': 0.2, 'y': 0.2, 'w': 0.2, 'h': 0.2}}
tracking.apply(mask, sized(ws, hs, [{'channel': 'w', 'property': 'region.w'},
                                    {'channel': 'w', 'property': 'region.h', 'factor': 0.5}]))
from subtitld.modules import video_layer_place  # noqa: E402
end = video_layer_place.region_at(mask, 1.96)
near('wider', end['w'], 0.4, 0.002)
near('taller by half as much', end['h'], 0.3, 0.002)
near('about the centre, across', end['x'] + end['w'] / 2, 0.3, 0.002)
near('and down', end['y'] + end['h'] / 2, 0.3, 0.002)
check('each value keyed on its own: a size keys its side and where it starts', sorted(keyframes.of(mask)),
      ['region.h', 'region.w', 'region.x', 'region.y'])
check('two keys for a straight change', len(keyframes.of(mask)['region.w']), 2)
tracking.remove(mask)
check('removed: all four go', keyframes.animates(mask), False)
picture = {'start': 0.0, 'end': 4.0, 'kind': 'video', 'region': {'x': 0.2, 'y': 0.2, 'w': 0.2, 'h': 0.2}}
check('a picture layer may drive its region, its opacity and its turn', tracking.targets_for(picture),
      ('region.x', 'region.y', 'region.w', 'region.h', 'opacity', 'rotation'))
tracking.apply(picture, track(xs, ys, links=[{'channel': 'x', 'property': 'rotation'}]))
near('a turn from a track: a picture across is 360 degrees', video_layer_place.rotation_at(picture, 1.96), 36.0, 0.5)

print('Any registered one-number property')
keyframes.register('test.spin', keyframes.ANGLE, cues=('subtitle',))
keyframes.register('test.fade', keyframes.NUMBER, cues=('subtitle',), clamp=(0.0, 1.0))
keyframes.register('test.label', keyframes.DISCRETE, cues=('subtitle',))
subtitle = cue(test={'spin': 10, 'fade': 0.5})
check('a subtitle may drive it, not a discrete one', [target for target in tracking.targets_for(subtitle)
                                                      if target.startswith('test.')], ['test.spin', 'test.fade'])
check('kept', tracking.clean_links([{'channel': 'x', 'property': 'test.spin'},
                                    {'channel': 'x', 'property': 'test.label'}]),
      [{'channel': 'x', 'property': 'test.spin'}])
tracking.apply(subtitle, track(xs, ys, links=[{'channel': 'x', 'property': 'test.spin'},
                                              {'channel': 'x', 'property': 'test.fade', 'factor': 10}]))
near('a picture across is a turn: 0.1 of it, 36 degrees', keyframes.value_at(subtitle, 'test.spin', 1.96), 46.0, 0.5)
near('a number clamped', keyframes.value_at(subtitle, 'test.fade', 1.96), 1.0, 1e-9)
check('its value on the reference frame kept', tracking.of(subtitle)['anchor']['values'], {'test.spin': 10.0, 'test.fade': 0.5})
tracking.remove(subtitle)
check('removed: its keys go', keyframes.animates(subtitle, 'test.spin'), False)
for path in ('test.spin', 'test.fade', 'test.label'):
    keyframes.unregister(path)

print()
if fails:
    print(f'{len(fails)} FAILED: {fails}')
    sys.exit(1)
print('All passed')
