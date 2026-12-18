"""Free handles (modules.keyframes): a number, angle or length eased 'free'
travels between two keys along the bezier their handles in time and value
draw, as a graph editor shows them; a hold can wander; a CSS ease turns
into the handles that draw the same curve; a cut keeps the curve exactly;
what moves is told to the renderer.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from subtitld.modules import keyframes as kf

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def near(a, b, tolerance=1e-4):
    return abs(a - b) <= tolerance


kf.register('test.n', kf.NUMBER)
kf.register('test.len', kf.LENGTH)
kf.register('test.p', kf.POINT)

print('kept clean')
track = kf.clean_track([{'t': 0, 'value': 1, 'ease': 'free', 'hout': {'t': -1, 'v': 2}, 'hin': {'t': 0.5, 'v': 1}}],
                       kf.NUMBER)
check('the out handle goes forward, the in handle back', (track[0]['hout'], track[0]['hin']),
      ({'t': 0.0, 'v': 2.0}, {'t': 0.0, 'v': 1.0}))
check('free is an ease', track[0]['ease'], 'free')
check('a point has no time handles', 'hout' in kf.clean_track([{'t': 0, 'value': {'x': 0, 'y': 0},
                                                                 'hout': {'t': 1, 'v': 1}}], kf.POINT)[0], False)
check('not a handle: dropped', 'hin' in kf.clean_track([{'t': 0, 'value': 1, 'hin': {'t': 'x'}}], kf.NUMBER)[0], False)

print('worked out')
cue = {'start': 0, 'end': 4, 'animation': {'test.n': [{'t': 0, 'value': 0, 'ease': 'free'}, {'t': 2, 'value': 10}]}}
check('level handles, half way: half way', near(kf.value_at(cue, 'test.n', 1.0), 5.0), True)
check('slow at first', kf.value_at(cue, 'test.n', 0.2) < 2.0, True)
check('on the keys, their values', (kf.value_at(cue, 'test.n', 0), kf.value_at(cue, 'test.n', 2)), (0, 10))
hold = {'start': 0, 'end': 2, 'animation': {'test.len': [
    {'t': 0, 'value': '20%', 'ease': 'free', 'hout': {'t': 0.5, 'v': 10}},
    {'t': 2, 'value': '20%', 'hin': {'t': -0.5, 'v': 10}}]}}
check('a hold that wanders: up and back', kf.value_at(hold, 'test.len', 1.0), '27.5%')
check('a length stays a length, in percent', isinstance(kf.value_at(hold, 'test.len', 0.5), str), True)
pixels = {'start': 0, 'end': 2, 'animation': {'test.len': [{'t': 0, 'value': '0', 'ease': 'free'}, {'t': 2, 'value': '108'}]}}
check('in pixels when its keys are', kf.value_at(pixels, 'test.len', 1.0), '54')
check('it moves, though its keys hold one value', kf.motion(hold), ([], [(0.0, 2.0)]))
check('a level hold does not', kf.motion({'start': 0, 'end': 2, 'animation': {'test.len': [
    {'t': 0, 'value': '20%', 'ease': 'free'}, {'t': 2, 'value': '20%'}]}}), ([], []))
check('free on a point: a straight line', kf.value_at({'start': 0, 'end': 2, 'animation': {'test.p': [
    {'t': 0, 'value': {'x': 0, 'y': 0}, 'ease': 'free'}, {'t': 2, 'value': {'x': 1, 'y': 1}}]}}, 'test.p', 1.0),
      {'x': 0.5, 'y': 0.5})
clamped = {'start': 0, 'end': 2, 'animation': {'test.n': [
    {'t': 0, 'value': 0, 'ease': 'free', 'hout': {'t': 5, 'v': 0}}, {'t': 2, 'value': 10, 'hin': {'t': -5, 'v': 0}}]}}
check('handles past the other key are kept to the span', [round(kf.value_at(clamped, 'test.n', t), 3) for t in
                                                          (0.5, 1.0, 1.5)] == sorted(
    round(kf.value_at(clamped, 'test.n', t), 3) for t in (0.5, 1.0, 1.5)), True)

print('a CSS ease as handles: the same curve')
for ease in ('', 'ease', 'ease-in', 'ease-out', 'ease-in-out', 'cubic-bezier(0.3, -0.4, 0.6, 1.5)'):
    first, second = {'t': 0, 'value': 2, 'ease': ease} if ease else {'t': 0, 'value': 2}, {'t': 3, 'value': 8}
    css = {'start': 0, 'end': 3, 'animation': {'test.n': [first, second]}}
    out, into = kf.css_handles(kf.NUMBER, first, second, 0.0, 3.0)
    free = {'start': 0, 'end': 3, 'animation': {'test.n': [dict(first, ease='free', hout=out), dict(second, hin=into)]}}
    check(f'{ease or "linear"}', all(near(kf.value_at(css, 'test.n', t), kf.value_at(free, 'test.n', t), 2e-4)
                                     for t in (0.3, 0.9, 1.5, 2.1, 2.7)), True)
check('a hold: level thirds', kf.css_handles(kf.NUMBER, {'t': 0, 'value': 0, 'ease': 'hold'}, {'t': 3, 'value': 1}, 0, 3),
      ({'t': 1.0, 'v': 0.0}, {'t': -1.0, 'v': 0.0}))

print('cut and joined')
wander = {'start': 0, 'end': 4, 'animation': {'test.n': [
    {'t': 0, 'value': 0, 'ease': 'free', 'hout': {'t': 1.2, 'v': 9}}, {'t': 4, 'value': 3, 'hin': {'t': -0.4, 'v': -6}}]}}
first, second = kf.split(wander, 1.5)
check('the halves meet at the value there', (first['test.n'][-1]['value'], second['test.n'][0]['value']),
      (round(kf.value_at(wander, 'test.n', 1.5), 6),) * 2)
before = {'start': 0, 'end': 1.5, 'animation': first}
after = {'start': 1.5, 'end': 4, 'animation': second}
check('the first half moves as the whole did', all(near(kf.value_at(before, 'test.n', t), kf.value_at(wander, 'test.n', t))
                                                   for t in (0.3, 0.7, 1.2)), True)
check('so does the second', all(near(kf.value_at(after, 'test.n', t - 1.5), kf.value_at(wander, 'test.n', t))
                                for t in (1.8, 2.5, 3.6)), True)
check('the second half eases free', second['test.n'][0].get('ease'), 'free')
joined = kf.join(before, after)
check('joined again, it moves as before', all(near(kf.value_at({'start': 0, 'end': 4, 'animation': joined}, 'test.n', t),
                                                   kf.value_at(wander, 'test.n', t)) for t in (0.5, 1.4, 2.0, 3.5)), True)

print('written whole')
animation = kf.set_track(None, 'test.n', [{'t': 0, 'value': 1, 'ease': 'free', 'hout': {'t': 1, 'v': 1}}, {'t': 2, 'value': 0}])
check('a whole track at once', [key['value'] for key in animation['test.n']], [1, 0])
check('none: taken away', kf.set_track(animation, 'test.n', []), None)
replaced = kf.set_key(animation, 'test.n', 0, 5)
check('a key replaced keeps its handles', (replaced['test.n'][0]['value'], replaced['test.n'][0]['hout']), (5, {'t': 1.0, 'v': 1.0}))

print()
print('ALL PASS' if not fails else f'FAILED: {fails}')
sys.exit(1 if fails else 0)
