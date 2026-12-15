"""Keyframes on cues (modules.keyframes, milestone 2): a cue cut in two or
two cues joined move just as they did, cutting and joining in the editor
keep the keys (and undo brings them back), USF and USFX keep them for every
kind of cue, a file that animates nothing is written as before, and
co-editing sends them as one field.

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
from subtitld.modules import cue_kinds, docops, file_io, history, keyframes as kf, session, subtitles, usf
from subtitld.modules.segment import Subtitle

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


kf.register('test.number', kf.NUMBER)
kf.register('test.point', kf.POINT)
kf.register('test.color', kf.COLOR)
kf.register('test.discrete', kf.DISCRETE)


def number_gap(a, b):
    return abs(a - b)


def point_gap(a, b):
    return max(abs(a['x'] - b['x']), abs(a['y'] - b['y']))


def colour_gap(a, b):
    return max(abs(int(a[i:i + 2], 16) - int(b[i:i + 2], 16)) for i in (1, 3, 5, 7))


def cut_error(cue, path, at, gap):
    """The most the two halves of `cue` cut `at` seconds in differ from it,
    over a hundred times along it (never exactly at the cut, where one
    floating-point step decides which half answers)."""
    first, second = kf.split(cue, at)
    halves = (dict(cue, end=cue['start'] + at, animation=first), dict(cue, start=cue['start'] + at, animation=second))
    worst = 0
    length = cue['end'] - cue['start']
    for step in range(101):
        t = length * step / 100
        if abs(t - at) < 1e-6:
            continue
        got = kf.value_at(halves[0], path, t) if t < at else kf.value_at(halves[1], path, t - at)
        worst = max(worst, gap(kf.value_at(cue, path, t), got))
    return worst, first, second


print('Cutting a cue in two: the same motion')
eased = {'start': 10.0, 'end': 14.0, 'animation': {'test.number': [
    {'t': 0, 'value': 0, 'ease': 'ease-in-out'},
    {'t': 2, 'value': 10, 'ease': 'cubic-bezier(0.3, 1.6, 0.7, 1.6)'},
    {'t': 0, 'from': 'end', 'value': -5}]}}
for at in (0.5, 1.3, 2.7, 3.9):
    check(f'eased numbers cut at {at}', cut_error(eased, 'test.number', at, number_gap)[0] < 1e-4, True)
_, first, second = cut_error(eased, 'test.number', 1.0, number_gap)
check('the halves meet at the value of the cut', (first['test.number'][-1]['value'], second['test.number'][0]['value']),
      (kf.value_at(eased, 'test.number', 1.0),) * 2)
check('a key from the end stays from the end in the second half', second['test.number'][-1],
      {'t': 0.0, 'value': -5, 'from': 'end'})
check('the first half counts from its start', [key.get('from') for key in first['test.number']], [None, None])
curve = {'start': 0.0, 'end': 2.0, 'animation': {'test.point': [
    {'t': 0, 'value': {'x': 0, 'y': 0}, 'out': {'x': 0.2, 'y': 0.6}, 'ease': 'ease'},
    {'t': 2, 'value': {'x': 1, 'y': 0}, 'in': {'x': -0.1, 'y': 0.5}}]}}
for at in (0.3, 1.0, 1.7):
    check(f'a curve cut at {at}', cut_error(curve, 'test.point', at, point_gap)[0] < 5e-4, True)
_, first, second = cut_error(curve, 'test.point', 1.0, point_gap)
check('each half of a curve has its handles', ('out' in first['test.point'][0], 'in' in first['test.point'][1],
                                               'out' in second['test.point'][0], 'in' in second['test.point'][1]),
      (True, True, True, True))
fade = {'start': 0.0, 'end': 2.0, 'animation': {'test.color': [{'t': 0, 'value': '#ffff0000', 'ease': 'ease-out'},
                                                               {'t': 2, 'value': '#000000ff'}]}}
check('a colour fade cut', cut_error(fade, 'test.color', 0.8, colour_gap)[0] <= 2, True)
held = {'start': 0.0, 'end': 2.0, 'animation': {'test.number': [{'t': 0, 'value': 0, 'ease': 'hold'},
                                                                {'t': 2, 'value': 8}]}}
check('hold cut', cut_error(held, 'test.number', 1.1, number_gap)[0], 0)
switch = {'start': 0.0, 'end': 2.0, 'animation': {'test.discrete': [{'t': 0, 'value': 'wrap'},
                                                                    {'t': 1.5, 'value': 'nowrap'}]}}
check('discrete cut', cut_error(switch, 'test.discrete', 0.7, lambda a, b: int(a != b))[0], 0)
stepped = {'start': 0.0, 'end': 2.0, 'animation': {'test.number': [{'t': 0, 'value': 0, 'ease': 'steps(4)'},
                                                                   {'t': 2, 'value': 8}]}}
check('steps are kept on both halves (not exact)', [kf.split(stepped, 1.1)[i]['test.number'][0].get('ease')
                                                    for i in (0, 1)], ['steps(4)', 'steps(4)'])
on_key = {'start': 0.0, 'end': 3.0, 'animation': {'test.number': [{'t': 0, 'value': 0},
                                                                  {'t': 1, 'value': 5, 'ease': 'ease'},
                                                                  {'t': 3, 'value': 0}]}}
check('cut on a key', kf.split(on_key, 1.0), ({'test.number': [{'t': 0.0, 'value': 0}, {'t': 1.0, 'value': 5}]},
                                              {'test.number': [{'t': 0.0, 'value': 5, 'ease': 'ease'},
                                                               {'t': 2.0, 'value': 0}]}))
early = {'start': 0.0, 'end': 4.0, 'animation': {'test.number': [{'t': 0, 'value': 0}, {'t': 1, 'value': 5}]}}
check('keys all in the first half: the second holds the last value', kf.split(early, 2.0)[1],
      {'test.number': [{'t': 0.0, 'value': 5}]})
late = {'start': 0.0, 'end': 4.0, 'animation': {'test.number': [{'t': 3, 'value': 0}, {'t': 4, 'value': 5}]}}
check('keys all in the second half: the first holds the first value', kf.split(late, 2.0)[0],
      {'test.number': [{'t': 2.0, 'value': 0}]})
newer = {'start': 0.0, 'end': 4.0, 'animation': {'newer.thing': [{'t': 1, 'value': 'a'}, {'t': 3, 'value': 'b'}]}}
check('a path nobody registered: its keys to each side, as they are', kf.split(newer, 2.0),
      ({'newer.thing': [{'t': 1.0, 'value': 'a'}]}, {'newer.thing': [{'t': 1.0, 'value': 'b'}]}))
check('nothing animated: nothing to cut', kf.split({'start': 0, 'end': 1}, 0.5), (None, None))

print('Joining two cues: each part as it was')
first_cue = {'start': 0.0, 'end': 2.0, 'test': {'number': 3}, 'animation': {'test.number': [
    {'t': 0, 'value': 0}, {'t': 0.5, 'from': 'end', 'value': 10, 'ease': 'ease'}, {'t': 0, 'from': 'end', 'value': 0}]}}
second_cue = {'start': 3.0, 'end': 5.0, 'test': {'number': 7}}
joined = dict(first_cue, end=5.0, animation=kf.join(first_cue, second_cue))
check('the first part moves as it did', [kf.value_at(joined, 'test.number', t) for t in (0, 1, 1.5, 1.75, 2)],
      [kf.value_at(first_cue, 'test.number', t) for t in (0, 1, 1.5, 1.75, 2)])
check('the gap holds the first end', kf.value_at(joined, 'test.number', 2.5), 0)
check("the second part holds its own base value", [kf.value_at(joined, 'test.number', t) for t in (3, 4.9)], [7, 7])
moving = {'start': 3.0, 'end': 5.0, 'animation': {'test.number': [{'t': 0, 'value': 1}, {'t': 1, 'value': 9},
                                                                  {'t': 0.2, 'from': 'end', 'value': 4}]}}
joined = dict(first_cue, end=5.0, animation=kf.join(first_cue, moving))
check('an animated second part moves as it did', [kf.value_at(joined, 'test.number', 3 + t) for t in (0, 0.5, 1, 1.4, 2)],
      [kf.value_at(moving, 'test.number', t) for t in (0, 0.5, 1, 1.4, 2)])
check('its keys from the end still count from the end', kf.of(joined)['test.number'][-1],
      {'t': 0.2, 'value': 4, 'from': 'end'})
only_second = dict(kf.join({'start': 0.0, 'end': 2.0, 'test': {'number': 3}}, moving))
whole = {'start': 0.0, 'end': 5.0, 'animation': only_second}
check('only the second animates: the first keeps its base value', [kf.value_at(whole, 'test.number', t)
                                                                   for t in (0, 1.9, 3, 4)], [3, 3, 1, 9.0])
check('neither animates: nothing', kf.join({'start': 0, 'end': 1}, {'start': 1, 'end': 2}), None)
check('a path nobody registered: shifted along', kf.join(newer, dict(newer, start=5.0, end=9.0))['newer.thing'],
      [{'t': 1.0, 'value': 'a'}, {'t': 3.0, 'value': 'b'}, {'t': 6.0, 'value': 'a'}, {'t': 8.0, 'value': 'b'}])


def fresh(*segments):
    history.history_clear()
    session.SUBTITLE.segments = [dict(segment) for segment in segments]
    session.SUBTITLE.selected = None
    return session.SUBTITLE.segments


print('Cutting and joining in the editor')
session.SUBTITLE = Subtitle(segments=[])
motion = {'test.number': [{'t': 0, 'value': 0}, {'t': 4, 'value': 40}]}
segments = fresh({'id': 'a', 'start': 10.0, 'end': 14.0, 'text': 'one two', 'animation': motion})
subtitles.slice_subtitle(selected_subtitle=segments[0], position=11.0, last_text='one', next_text='two')
segments = session.SUBTITLE.segments
check('both halves animate', [kf.animates(cue) for cue in segments], [True, True])
check('and move as the one did', (kf.value_at(segments[0], 'test.number', 0.5),
                                  kf.value_at(segments[1], 'test.number', 0), kf.value_at(segments[1], 'test.number', 3)),
      (5.0, 10.0, 40))
history.history_undo()
check('undo brings the one back with its keys', [(cue['end'], cue.get('animation')) for cue in session.SUBTITLE.segments],
      [(14.0, kf.clean(motion))])
segments = session.SUBTITLE.segments
subtitles.slice_subtitle(selected_subtitle=segments[0], position=11.0, last_text='one', next_text='two')
subtitles.merge_next_subtitle(selected_subtitle=session.SUBTITLE.segments[0])
merged = session.SUBTITLE.segments[0]
check('joined again, it moves as before', [kf.value_at(merged, 'test.number', t) for t in (0, 0.5, 2, 4)],
      [0, 5.0, 20.0, 40])
segments = fresh({'id': 'a', 'start': 0.0, 'end': 2.0, 'text': 'one', 'test': {'number': 3}},
                 {'id': 'b', 'start': 2.5, 'end': 4.0, 'text': 'two', 'animation': motion})
subtitles.merge_back_subtitle(selected_subtitle=session.SUBTITLE.segments[1])
merged = session.SUBTITLE.segments[0]
check('merging back joins the keys too', [kf.value_at(merged, 'test.number', t) for t in (1, 2.5, 3.5)], [3, 0, 10.0])
segments = fresh({'id': 'a', 'start': 0.0, 'end': 2.0, 'text': 'one'}, {'id': 'b', 'start': 2.5, 'end': 4.0, 'text': 'two'})
subtitles.merge_next_subtitle(selected_subtitle=session.SUBTITLE.segments[0])
check('nothing animated, nothing added', 'animation' in session.SUBTITLE.segments[0], False)
title = dict(cue_kinds.new_title(0.0, 4.0), id='t', text='Lisbon', animation=motion)
segments = fresh(title)
subtitles.slice_subtitle(selected_subtitle=session.SUBTITLE.segments[0], position=1.0, last_text='Lis', next_text='bon')
check('a title cut keeps its keys on both halves', [(cue.get('kind'), kf.animates(cue)) for cue in session.SUBTITLE.segments],
      [('title', True), ('title', True)])

print('USF and USFX')
animated = {'id': 's1', 'start': 1.0, 'end': 3.0, 'text': 'Hello', 'translations': {'pt-br': 'Olá'},
            'animation': {'test.number': [{'t': 0, 'value': 0, 'ease': 'ease-out'}, {'t': 0.5, 'from': 'end', 'value': 1}],
                          'newer.thing': [{'t': 0, 'value': {'any': 'thing'}, 'spin': 'cw'}]}}
mark = dict(cue_kinds.new_mark(4.0, 'Here'), id='m1', animation={'test.number': [{'t': 0, 'value': 2}]})
layer = dict(cue_kinds.new_video_layer(5.0, 7.0, region={'x': 0.1, 'y': 0.1, 'w': 0.2, 'h': 0.2}), id='v1',
             animation={'test.point': [{'t': 0, 'value': {'x': 0.1, 'y': 0.1}, 'out': {'x': 0.1, 'y': 0}},
                                       {'t': 2, 'value': {'x': 0.5, 'y': 0.3}}]})
written = usf.USFWriter().write([animated, mark, layer], language='en-us')
back = {cue['id']: cue for cue in usf.USFReader().read(written)}
check('a subtitle keeps its keys, a newer app\'s too', back['s1'].get('animation'), kf.clean(animated['animation']))
check('a mark keeps its keys', back['m1'].get('animation'), kf.clean(mark['animation']))
check('a video layer keeps its keys', back['v1'].get('animation'), kf.clean(layer['animation']))
check('only the language\'s own block carries them', written.count('subtitldcc:animation='), 2)
plain = [{'id': 'p1', 'start': 1.0, 'end': 2.0, 'text': 'Plain'}]
check('a file that animates nothing says nothing of it', 'animation' in usf.USFWriter().write(plain, language='en'), False)
check('nor does a video layer that does not move',
      'animation' in usf.USFWriter().write([dict(cue_kinds.new_video_layer(1.0, 2.0), id='v2')], language='en'), False)
broken = written.replace("subtitldcc:animation='", "subtitldcc:animation='{", 1)
check('the broken file is broken where meant', broken.count("subtitldcc:animation='{{"), 1)
check('keys that are not JSON are dropped, the subtitle kept',
      [(cue['id'], 'animation' in cue) for cue in usf.USFReader().read(broken) if cue['id'] == 's1'], [('s1', False)])

folder = Path(tempfile.mkdtemp())
session.VIDEO = {}
session.SUBTITLE = Subtitle({'language': 'en-us', 'segments': [dict(animated), dict(layer)]})
project = folder / 'project.usfx'
file_io.save_file(str(project), 'USFX')
opened = file_io.process_subtitles_file(str(project))[0]
# As Subtitld does on quitting: the USFX loaders it started are waited for.
file_io.stop_background_loaders()
check('USFX keeps them', {cue['id']: cue.get('animation') for cue in opened},
      {'s1': kf.clean(animated['animation']), 'v1': kf.clean(layer['animation'])})

print('Co-editing')
before = docops.snapshot([dict(animated, animation=None)], {}, {})
before['segments'][0].pop('animation', None)
live = [dict(animated)]
ops = docops.diff(before, live, {}, {})
check('the keys go as one field', [(op['op'], op.get('field')) for op in ops], [('cue.set', 'animation')])
docops.apply(before, ops)
check('and arrive whole', before['segments'][0]['animation'], animated['animation'])
edited = kf.set_key(animated['animation'], 'test.number', 0.2, 5)
ops = docops.diff(before, [dict(animated, animation=edited)], {}, {})
check('a new key sends the field again', [(op['op'], op.get('field')) for op in ops], [('cue.set', 'animation')])
ops = docops.diff(before, [{key: value for key, value in animated.items() if key != 'animation'}], {}, {})
check('taking them away unsets it', [(op['op'], op.get('field')) for op in ops], [('cue.unset', 'animation')])

print()
print('FAILED: ' + ', '.join(fails) if fails else 'all passed')
sys.exit(1 if fails else 0)
