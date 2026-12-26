"""Keyframes (modules.keyframes): the engine every animated property will
share. Eases agree with CSS, each value type travels between keys as it
should, keys may count from the cue's end, points may follow curves at an
even speed, a cue that animates nothing is left as it was, and editing
gives a new animation without touching the old one.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself. No Qt: the engine needs none.
"""
import copy, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from subtitld.modules import keyframes as kf

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def near(name, got, want, tolerance=1e-4):
    ok = abs(got - want) <= tolerance
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


# Paths of every type, registered for these tests only.
for path, kind in (('test.number', kf.NUMBER), ('test.angle', kf.ANGLE), ('test.length', kf.LENGTH),
                   ('test.point', kf.POINT), ('test.rect', kf.RECT), ('test.color', kf.COLOR),
                   ('test.discrete', kf.DISCRETE)):
    kf.register(path, kind, cues=('subtitle',), label=path)
kf.register('test.opacity', kf.NUMBER, clamp=(0, 1))


def cue(animation, start=10.0, end=14.0, **fields):
    held = {'start': start, 'end': end, 'text': 'Hi'}
    held.update(fields)
    if animation is not None:
        held['animation'] = animation
    return held


def raises(function):
    try:
        function()
    except ValueError:
        return True
    return False


print('Registry')
check('a type it does not know', raises(lambda: kf.register('x', 'size')), True)
check('a path with an empty part', raises(lambda: kf.register('position..v', kf.LENGTH)), True)
check('properties of a kind', [found.path for found in kf.properties('subtitle')][:2],
      ['test.number', 'test.angle'])
check('a property for any kind', 'test.opacity' in [found.path for found in kf.properties('video')], True)
check('a property of another kind left out', 'test.number' in [found.path for found in kf.properties('video')],
      False)

print('Eases, as CSS works them out')
# Numbers browsers give (and the CSS spec's bezier gives) at half way.
near('ease at 0.5', kf.ease_function('ease')(0.5), 0.8024033877399112)
near('ease-in at 0.5', kf.ease_function('ease-in')(0.5), 0.3153568)
near('ease-out at 0.5', kf.ease_function('ease-out')(0.5), 0.6846432)
near('ease-in-out at 0.5', kf.ease_function('ease-in-out')(0.5), 0.5)
near('ease-in-out at 0.25', kf.ease_function('ease-in-out')(0.25), 0.1291, 1e-3)
check('a bezier that overshoots', kf.ease_function('cubic-bezier(0.3, 1.6, 0.7, 1.6)')(0.5) > 1, True)
check('ends of a bezier', (kf.ease_function('ease')(0), kf.ease_function('ease')(1)), (0.0, 1.0))
check('steps(4) jump-end', [kf.ease_function('steps(4)')(p) for p in (0, 0.24, 0.25, 0.99, 1)],
      [0.0, 0.0, 0.25, 0.75, 1.0])
check('steps(4, jump-start)', [kf.ease_function('steps(4, jump-start)')(p) for p in (0, 0.1, 0.99)],
      [0.25, 0.25, 1.0])
check('steps(3, jump-none)', [kf.ease_function('steps(3, jump-none)')(p) for p in (0, 0.4, 0.7, 1)],
      [0.0, 0.5, 1.0, 1.0])
check('steps(1, jump-both)', [kf.ease_function('steps(1, jump-both)')(p) for p in (0, 0.5, 1)],
      [0.5, 0.5, 1.0])
check('step-end', kf.ease_function('step-end')(0.9), 0.0)
check('hold', (kf.ease_function('hold')(0.99), kf.ease_function('hold')(1)), (0.0, 1.0))
check('linear is written as nothing', kf.clean_ease('linear'), '')
check('an ease written loosely', kf.clean_ease('  Cubic-Bezier(0.25,0.1 , .25 ,1.0) '),
      'cubic-bezier(0.25, 0.1, 0.25, 1)')
check('a bezier with x outside 0..1', kf.clean_ease('cubic-bezier(1.2, 0, 0.5, 1)'), '')
check('steps written as CSS shortens them', (kf.clean_ease('steps(2, jump-end)'), kf.clean_ease('steps(2, start)')),
      ('steps(2)', 'steps(2, start)'))
check('one jump-none step is none', kf.clean_ease('steps(1, jump-none)'), '')
check('an unknown ease', kf.clean_ease('bounce'), '')
check('an unknown ease works out as linear', kf.ease_function('bounce')(0.3), 0.3)

print('Values between keys')


def halfway(path, a, b, ease=None, **extra):
    first = {'t': 0, 'value': a}
    if ease:
        first['ease'] = ease
    first.update(extra)
    return kf.value_at(cue({path: [first, {'t': 2, 'value': b}]}), path, 1.0)


check('number', halfway('test.number', 0, 10), 5.0)
check('angle, no wrapping', halfway('test.angle', 0, 720), 360.0)
check('length in %', halfway('test.length', '-20%', '8%'), '-6%')
check('length in pixels', halfway('test.length', '0', 100), '50')
check('lengths in mixed units go through %', halfway('test.length', '0%', '108'), '5%')
check('point', halfway('test.point', {'x': 0, 'y': 0}, {'x': 0.5, 'y': 1}), {'x': 0.25, 'y': 0.5})
check('rect', halfway('test.rect', {'x': 0, 'y': 0, 'w': 0.2, 'h': 0.2}, {'x': 0.4, 'y': 0.4, 'w': 0.4, 'h': 0}),
      {'x': 0.2, 'y': 0.2, 'w': 0.3, 'h': 0.1})
check('colour', halfway('test.color', '#ff000000', '#ffffffff'), '#ff808080')
check('#rrggbb is opaque', halfway('test.color', '#000000', '#ffffff'), '#ff808080')
check('fading out keeps the colour (premultiplied)', halfway('test.color', '#ffff0000', '#000000ff'), '#80ff0000')
check('discrete holds until the next key', halfway('test.discrete', 'wrap', 'nowrap'), 'wrap')
check('discrete with a bouncing ease still holds',
      halfway('test.discrete', 'a', 'b', ease='cubic-bezier(0.1, 3, 0.2, 3)'), 'a')
check('an eased number', halfway('test.number', 0, 1, ease='ease'), 0.802403)
check('hold keeps the first value', halfway('test.number', 0, 10, ease='hold'), 0)
check('a clamp keeps a bounce inside', halfway('test.opacity', 0, 1, ease='cubic-bezier(0.1, 3, 0.2, 3)'), 1)

print('Before, after, one key, no keys')
moving = cue({'test.number': [{'t': 1, 'value': 10}, {'t': 3, 'value': 30}]}, test={'number': 5})
check('before the first key, the first value', kf.value_at(moving, 'test.number', 0), 10)
check('after the last, the last', kf.value_at(moving, 'test.number', 3.9), 30)
check('on a key', kf.value_at(moving, 'test.number', 3), 30)
check('one key is a constant', kf.value_at(cue({'test.number': [{'t': 2, 'value': 7}]}), 'test.number', 0), 7)
check('not animated: the base value', kf.value_at(cue(None, test={'number': 5}), 'test.number', 1), 5)
check('not animated, no base: None', kf.value_at(cue(None), 'test.number', 1), None)
check('sample', kf.sample(moving, 'test.number', [0, 2, 4]), [10, 20.0, 30])

print('Keys counted from the end')
slide = {'test.length': [{'t': 0, 'value': '-20%'}, {'t': 0.5, 'value': '8%'},
                         {'t': 0.5, 'from': 'end', 'value': '8%'}, {'t': 0, 'from': 'end', 'value': '-20%'}]}
short, long = cue(slide, 0, 2), cue(slide, 0, 10)
check('in a 2 s cue the slide-out starts at 1.5', kf.key_times(short), [0.0, 0.5, 1.5, 2.0])
check('in a 10 s cue at 9.5', kf.key_times(long), [0.0, 0.5, 9.5, 10.0])
check('held in the middle', kf.value_at(long, 'test.length', 5), '8%')
check('half way out of a 10 s cue', kf.value_at(long, 'test.length', 9.75), '-6%')
check('stored order: from the start, then from the end', [(k['t'], k.get('from')) for k in kf.of(short)['test.length']],
      [(0.0, None), (0.5, None), (0.5, 'end'), (0.0, 'end')])
check('moving the cue changes nothing', kf.value_at(cue(slide, 100, 110), 'test.length', 9.75), '-6%')
past = cue({'test.number': [{'t': 0, 'value': 0}, {'t': 10, 'value': 100}]}, 0, 2)
check('a key past the end still shapes the motion', kf.value_at(past, 'test.number', 2), 20.0)

print('Motion paths')
line = [{'t': 0, 'value': {'x': 0, 'y': 0}}, {'t': 1, 'value': {'x': 1, 'y': 0}}]
curved = [{'t': 0, 'value': {'x': 0, 'y': 0}, 'out': {'x': 0, 'y': 0.5}},
          {'t': 1, 'value': {'x': 1, 'y': 0}, 'in': {'x': 0, 'y': 0.5}}]
check('no handles: a line', kf.value_at(cue({'test.point': line}, 0, 1), 'test.point', 0.5), {'x': 0.5, 'y': 0.0})
middle = kf.value_at(cue({'test.point': curved}, 0, 1), 'test.point', 0.5)
near('a curve: the middle is half way across', middle['x'], 0.5, 1e-3)
near('and bowed out', middle['y'], 0.375, 1e-3)
check('the ends of a curve are the keys', [kf.value_at(cue({'test.point': curved}, 0, 1), 'test.point', at)
                                            for at in (0, 1)], [{'x': 0, 'y': 0}, {'x': 1, 'y': 0}])
# An even speed: equal times cover equal lengths on the screen, even where a
# handle bunches the bezier's own parameter up.
lopsided = cue({'test.point': [{'t': 0, 'value': {'x': 0, 'y': 0}, 'out': {'x': 0.9, 'y': 0}},
                               {'t': 1, 'value': {'x': 1, 'y': 0}}]}, 0, 1)
points = kf.sample(lopsided, 'test.point', [i / 10 for i in range(11)])
steps = [abs(b['x'] - a['x']) for a, b in zip(points, points[1:])]
near('even speed along a lopsided curve', max(steps) - min(steps), 0, 2e-3)
check('the screen is wider than tall', kf.ASPECT, 16 / 9)
rect_curve = cue({'test.rect': [{'t': 0, 'value': {'x': 0, 'y': 0, 'w': 0.2, 'h': 0.2}, 'out': {'x': 0, 'y': 0.5}},
                                {'t': 1, 'value': {'x': 1, 'y': 0, 'w': 0.4, 'h': 0.2}, 'in': {'x': 0, 'y': 0.5}}]}, 0, 1)
found = kf.value_at(rect_curve, 'test.rect', 0.5)
check('a rect: its corner curves, its size goes straight', (round(found['y'], 3), found['w']), (0.375, 0.3))
bounce = cue({'test.point': [dict(line[0], ease='cubic-bezier(0.3, 0, 0.7, 1.5)', out={'x': 0.3, 'y': 0}), line[1]]},
             0, 1)
overshoot = max(kf.sample(bounce, 'test.point', [i / 20 for i in range(21)]), key=lambda p: p['x'])
check('a bounce goes on past the end along the path', overshoot['x'] > 1, True)
check('handles only on points and rects', 'out' in kf.of(cue({'test.number': [{'t': 0, 'value': 1, 'out': {'x': 1, 'y': 1}}]}))
      ['test.number'][0], False)
check('a handle of no length is none', 'out' in kf.of(cue({'test.point': [dict(line[0], out={'x': 0, 'y': 0})]}))
      ['test.point'][0], False)

print('Cleaning')
dirty = {'test.number': [{'t': '1', 'value': '3', 'ease': 'EASE-IN'}, {'t': -1, 'value': 1},
                         {'t': 2, 'value': 'many'}, {'t': 0.5}, 'key', {'t': 1, 'value': 4}],
         'test.color': [{'t': 0, 'value': 'red'}],
         'test.point': [{'t': 0, 'value': {'x': 1, 'y': True}}],
         'test.rect': [{'t': 0, 'value': {'x': '0.1', 'y': 0, 'w': 1, 'h': 1, 'z': 9}}],
         'newer.thing': [{'t': 0, 'value': [1, 2], 'spin': 'cw', 'ease': 'nope'}],
         '': [{'t': 0, 'value': 1}], 'bad..path': [{'t': 0, 'value': 1}], 'empty': []}
check('clean', kf.clean(dirty), {
    'test.number': [{'t': 1.0, 'value': 4}],
    'test.rect': [{'t': 0.0, 'value': {'x': 0.1, 'y': 0.0, 'w': 1.0, 'h': 1.0}}],
    'newer.thing': [{'t': 0.0, 'value': [1, 2], 'spin': 'cw'}]})
check('a later key at the same time wins', kf.clean({'test.number': [{'t': 1, 'value': 1}, {'t': 1.0000001, 'value': 2}]}),
      {'test.number': [{'t': 1.0, 'value': 2}]})
check('nothing animated: None', (kf.clean({}), kf.clean(None), kf.clean({'test.number': []})), (None, None, None))
check('a path nobody registered is not worked out', kf.value_at(cue({'newer.thing': [{'t': 0, 'value': 1}]},
                                                                    newer={'thing': 0}), 'newer.thing', 1), 0)
check('colours written #aarrggbb', kf.clean_value(kf.COLOR, '#ABCDEF'), '#ffabcdef')
check('a number from text', kf.clean_value(kf.NUMBER, '2.50'), 2.5)
check('not a number: a bool', kf.clean_value(kf.NUMBER, True), None)
check('not a number: NaN', kf.clean_value(kf.NUMBER, float('nan')), None)
check('a length from a number is pixels', kf.clean_value(kf.LENGTH, 24), '24')
check('JSON round trip', kf.clean(json.loads(json.dumps(kf.clean(slide)))), kf.clean(slide))

print('A cue that animates nothing')
plain = cue(None, position={'v': '8%'})
before = copy.deepcopy(plain)
check('resolved is a copy as it was', kf.resolved(plain, 1), before)
check('and the cue is untouched', plain, before)
check('store takes an empty animation away', kf.store(dict(plain), {'test.number': []}), before)
check('animates nothing', (kf.animates(plain), kf.key_times(plain)), (False, []))

print('Resolved')
animated = cue({'test.length': [{'t': 0, 'value': '0%'}, {'t': 2, 'value': '10%'}],
                'test.color': [{'t': 0, 'value': '#ff000000'}],
                'newer.thing': [{'t': 0, 'value': 1}]}, test={'other': 1})
found = kf.resolved(animated, 1)
check('animated values set, paths made, others kept, no animation',
      found, {'start': 10.0, 'end': 14.0, 'text': 'Hi', 'test': {'other': 1, 'length': '5%', 'color': '#ff000000'}})
check('the cue keeps its animation', 'animation' in animated, True)
check('animates', (kf.animates(animated), kf.animates(animated, 'test.length'), kf.animates(animated, 'test.point')),
      (True, True, False))
check('key at', kf.key_at(animated, 'test.length', 2), {'t': 2.0, 'value': '10%'})
check('key times of one path', kf.key_times(animated, 'test.length'), [0.0, 2.0])

print('What moves, for a renderer')
still_cue = cue({'test.number': [{'t': 1, 'value': 4}, {'t': 2, 'value': 4}]}, 0, 4)
check('keys of one value: nothing moves', (kf.motion(still_cue), kf.moves(still_cue)), (([], []), False))
check('one key: nothing moves', kf.moves(cue({'test.number': [{'t': 1, 'value': 4}]}, 0, 4)), False)
busy = cue({'test.number': [{'t': 0, 'value': 0}, {'t': 1, 'value': 4, 'ease': 'hold'}, {'t': 2.5, 'value': 0},
                            {'t': 3, 'value': 2}],
            'test.discrete': [{'t': 0, 'value': 'a'}, {'t': 1.5, 'value': 'b'}],
            'test.color': [{'t': 0.5, 'value': '#ff000000'}, {'t': 1.2, 'value': '#ffffffff'}],
            'newer.thing': [{'t': 0, 'value': 1}, {'t': 3.5, 'value': 2}]}, 0, 4)
check('jumps and merged spans; a path nobody registered moves nothing', kf.motion(busy),
      ([1.5, 2.5], [(0.0, 1.2), (2.5, 3.0)]))
check('moves', kf.moves(busy), True)
looping = cue({'test.point': [{'t': 0, 'value': {'x': 0, 'y': 0}, 'out': {'x': 0.2, 'y': 0}},
                              {'t': 1, 'value': {'x': 0, 'y': 0}, 'in': {'x': 0, 'y': 0.2}}]}, 0, 2)
check('a curve back to where it began moves', kf.motion(looping), ([], [(0.0, 1.0)]))
outside = cue({'test.number': [{'t': 0, 'value': 0}, {'t': 1, 'value': 5, 'ease': 'hold'}, {'t': 6, 'value': 9}]}, 0, 4)
check('clipped to the cue; a jump past its end is not one', kf.motion(outside), ([], [(0.0, 1.0)]))
check('base drops the animation, keeps the rest', kf.base(cue({'test.number': [{'t': 0, 'value': 1}]}, test={'number': 3})),
      {'start': 10.0, 'end': 14.0, 'text': 'Hi', 'test': {'number': 3}})

print('Editing')
start = {'test.number': [{'t': 0, 'value': 0, 'ease': 'ease-in'}]}
kept = copy.deepcopy(start)
added = kf.set_key(start, 'test.number', 2, 10)
check('set a key', added, {'test.number': [{'t': 0.0, 'value': 0, 'ease': 'ease-in'}, {'t': 2.0, 'value': 10}]})
check('the old animation is untouched', start, kept)
check('replacing keeps the ease', kf.set_key(added, 'test.number', 0, 5),
      {'test.number': [{'t': 0.0, 'value': 5, 'ease': 'ease-in'}, {'t': 2.0, 'value': 10}]})
check("'' takes the ease away", kf.set_key(added, 'test.number', 0, 5, ease='')['test.number'][0],
      {'t': 0.0, 'value': 5})
check('a key from the end', kf.set_key(None, 'test.number', 0.5, 1, from_end=True),
      {'test.number': [{'t': 0.5, 'value': 1, 'from': 'end'}]})
check('a key at the same seconds from the other end is another key',
      len(kf.set_key(kf.set_key(None, 'test.number', 0.5, 1, from_end=True), 'test.number', 0.5, 2)['test.number']), 2)
check('a bad value is refused', raises(lambda: kf.set_key(None, 'test.number', 0, 'lots')), True)
pointed = kf.set_key(None, 'test.point', 0, {'x': 0, 'y': 0}, handles={'out': {'x': 0.1, 'y': 0}})
check('handles set', pointed['test.point'][0].get('out'), {'x': 0.1, 'y': 0.0})
check('a handle taken away', 'out' in kf.set_key(pointed, 'test.point', 0, {'x': 0, 'y': 0},
                                                  handles={'out': None})['test.point'][0], False)
check('remove a key', kf.remove_key(added, 'test.number', 2), kf.clean(start))
check('removing the last key removes the animation', kf.remove_key(start, 'test.number', 0), None)
check('removing a key that is not there', kf.remove_key(added, 'test.number', 7), kf.clean(added))
check('move a key', kf.move_key(added, 'test.number', 2, 1)['test.number'][1], {'t': 1.0, 'value': 10})
check('move a key onto another replaces it', kf.move_key(added, 'test.number', 2, 0),
      {'test.number': [{'t': 0.0, 'value': 10}]})
check('move a key to count from the end', kf.move_key(added, 'test.number', 2, 0.3, new_from_end=True)['test.number'][1],
      {'t': 0.3, 'value': 10, 'from': 'end'})
check('remove a track', kf.remove_track(added, 'test.number'), None)

print('a cue\'s clean animation, kept for the many who read it')
moving = cue({'test.number': [{'t': 0, 'value': 1}, {'t': 2, 'value': 3}]})
kf.store(moving, moving.get('animation'))
first = kf.kept(moving)
check('as of() gives it', first, kf.of(moving))
check('the same one while the cue holds the same animation', kf.kept(moving) is first, True)
check('of() is still the caller\'s own copy', kf.of(moving) is first, False)
near('read through it', kf.value_at(moving, 'test.number', 1.0), 2.0)
kf.store(moving, kf.set_key(moving.get('animation'), 'test.number', 2.0, 5))
check('a key changed: another, with the change',
      (kf.kept(moving) is first, kf.value_at(moving, 'test.number', 2.0)), (False, 5))
moving['animation']['test.number'] = [{'t': 0, 'value': 7}]
check('a track put in its place by hand: seen', kf.value_at(moving, 'test.number', 0.0), 7)
moving.pop('animation')
check('no animation: none', (kf.kept(moving), kf.kept(None)), (None, None))
from subtitld.modules.segment import Segment  # noqa: E402
typed = Segment(cue({'test.number': [{'t': 0, 'value': 1}, {'t': 2, 'value': 3}]}))
check('a cue of its own kind of dict stays one, as it stands at a moment and at its base',
      (type(kf.resolved(typed, 1.0)).__name__, type(kf.base(typed)).__name__), ('Segment', 'Segment'))
check('its keys left behind, and still on the cue itself',
      ('animation' in kf.resolved(typed, 1.0), 'animation' in kf.base(typed), 'animation' in typed), (False, False, True))
near('with the value of the moment', kf.resolved(typed, 1.0)['test']['number'], 2.0)

print()
print('FAILED: ' + ', '.join(fails) if fails else 'all passed')
sys.exit(1 if fails else 0)
