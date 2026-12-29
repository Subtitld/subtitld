"""A theme's animations as tracks and keys (modules/theme_motion.py): read
from its CSS as the page would, and changed as small edits of the text that
touch no other element's.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, sys, tempfile
from pathlib import Path
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from subtitld.modules import theme_doc, theme_motion, themes
from subtitld.modules.theme_design import Design
from subtitld.modules.theme_motion import Motion

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}'[:220] + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


FOLDER = Path(themes.__file__).parents[1] / 'themes'
START = (FOLDER / 'starter.title').read_text(encoding='utf-8')
# 26.12's Lower third: two texts share an animation, which moves two things at once.
LOWER = (Path(__file__).resolve().parent / 'titles' / 'by_hand.html').read_text(encoding='utf-8')


def motion(text=START):
    return Motion(Design(text))


def by_id(m, name):
    return next(n for n, e in enumerate(m.design.elements) if e.attrs.get('id') == name or name in (e.attrs.get('class') or '').split())


def sound(name, m):
    """What was made still passes the check, with nothing to warn of."""
    try:
        themes.parse(m.design.text)
        problems = theme_doc.warnings(m.design.text)
    except themes.ThemeError as error:
        problems = error.problems
    check(f'{name}: the file works', problems, [])


def changed_lines(before, after):
    import difflib
    return [line for line in difflib.ndiff(before.splitlines(), after.splitlines()) if line[0] in '+-']


def times(track):
    return [round(key.time) for key in track.keys]


print('values')
check('a delay by number', theme_motion.delay_of('calc(250ms + var(--i) * 60ms)'), (250, 60, None))
check('one that fits', theme_motion.delay_of('calc(var(--i) * min(60ms, .4s / var(--words, 1)))'), (0, 60, 400))
check('one from a setting', theme_motion.delay_of('calc(var(--i) * var(--step))'), None)
for one in ((0, 0, None), (100, 0, None), (0, 40, None), (120, 60, 500)):
    check(f'{one} written and read', theme_motion.delay_of(theme_motion.css_delay(*one)), one)
entry = theme_motion.entries('a 1s ease-in .5s both, cubic-bezier(.1, .2, .3, 1) b 20ms')
check('entries', [sorted(e) for e in entry], [['all', 'delay', 'duration', 'ease', 'fill', 'name'], ['all', 'duration', 'ease', 'name']])
check('between two lengths', theme_motion.between('translate', '-120px 0', 'none', 0.5), '-60px 0')
check('between two colours', theme_motion.between('color', '#000000', '#ffffff', 0.5), '#808080')
check('between two that differ', theme_motion.between('clip-path', 'none', 'inset(0 0 0 0)', 0.6), 'inset(0 0 0 0)')

print('the starting title, read')
m = motion()
card, name, logo = (by_id(m, one) for one in ('card', 'name', 'logo'))
check('its tracks', [(t.n, t.part, t.each, t.name) for t in m.tracks()], [
    (card, 'in', '', 'card-translate-in'), (card, 'in', '', 'card-opacity-in'), (card, 'out', '', 'card-translate-out'),
    (card, 'out', '', 'card-opacity-out'), (logo, 'in', '', 'logo-scale-in'), (name, 'in', 'word', 'name-word-translate-in')])
check('none locked', [t.locked for t in m.tracks()], [''] * 6)
slide = m.of(card, 'in', name='translate')[0]
check('its keys', times(slide), [0, 700])
check('the last is its own look', [k.values for k in slide.keys], [{'translate': '-120px 0'}, {}])
words = m.of(name, 'in', 'word')[0]
check('words follow each other', (words.start, words.step, words.length), (250, 60, 350))
check('the last of three', words.last_end(3), 720)
check('halfway, eased', m.value_at(m.of(logo)[0], 'scale', 250 + 450 * 0.7), '1.15')

print('one value changes one line')
m = motion()
t = m.of(logo)[0]
m.set_value(t, 1, 'scale', '1.3')
check('a value', len(changed_lines(START, m.design.text)), 2)
m = motion()
t = m.set_times(m.of(card, 'in', name='opacity')[0], [0, 450])
check('a length', (times(t), len(changed_lines(START, m.design.text))), ([0, 450], 2))
m = motion()
t = m.set_times(m.of(logo)[0], [200, 565, 700])
check('its start, the others where they were', (times(t), t.start, t.length), ([200, 565, 700], 200, 500))
sound('keys moved', m)
m = motion()
t = m.set_ease(m.of(card, 'out', name='opacity')[0], 0, 'ease-in')
check('an ease on its own look', (t.keys[0].ease, t.keys[0].values), ('ease-in', {}))
sound('an ease', m)

print('keys more and fewer')
m = motion()
t, at = m.add_key(m.of(card, 'in', name='translate')[0], 350)
check('between two', (times(t), at, list(t.keys[1].values)), ([0, 350, 700], 1, ['translate']))
check('it goes on as it did', t.keys[1].ease, 'cubic-bezier(.2, .8, .2, 1)')
t = m.remove_key(t, 1)
check('and out again', times(t), [0, 700])
t, at = m.add_key(m.of(card, 'in', name='opacity')[0], 500, {'opacity': '0.5'})
check('after its end, it still ends on its own look', (times(t), [k.values for k in t.keys]),
      ([0, 300, 500, 900], [{'opacity': '0'}, {'opacity': '1'}, {'opacity': '0.5'}, {}]))
t, at = m.add_key(m.of(logo)[0], 100)
check('before its start', (times(t), at), ([100, 250, 565, 700], 0))
t = m.remove_key(t, 0)
check('its first key gone, the rest stay', (times(t), t.start), ([250, 565, 700], 250))
t = m.remove_key(m.of(card, 'out', name='translate')[0], 1)
check('the only key: the track', (t, 'card-translate-out' in m.design.text), (None, False))
check('the others stay', [t.name for t in m.of(card, 'out')], ['card-opacity-out'])
sound('keys', m)

print('tracks more and fewer')
m = motion()
role = by_id(m, 'role')
t = m.add(role, 'in', ('opacity',), [(0, {'opacity': '0'}, 'ease-out')], 400, 300)
check('a new one', (t.id, times(t)), ((role, 'in', '', 'role-opacity-in'), [300, 700]))
t = m.add(role, 'in', ('translate',), [(0, {'translate': '0 40px'}, '')], 1200)
check('longer than the intro, which grows', m.lengths(), {'in': 1200, 'out': 500})
t = m.add(role, 'out', ('opacity',), [(100, {'opacity': '0'}, '')], 300, 200)
check('out', [x.name for x in m.of(role)], ['role-opacity-in', 'role-translate-in', 'role-opacity-out'])
sound('tracks', m)
m.clear(role, 'in')
m.clear(role, 'out')
check('all gone again', (m.of(role), '#role {' in m.design.text, '.theme-out #role' in m.design.text), ([], True, False))
check('only the intro differs', changed_lines(START, m.design.text)[1:], ['+   "timing": {"intro": 1200, "outro": 500},'])

print('ready-made')
for part in ('in', 'out'):
    for preset in theme_motion.PRESETS:
        for each in ('', 'line', 'word', 'char'):
            m = motion()
            found = m.preset(name, part, preset, each, lambda _n, _each: 3)
            wrong = [t.id for t in found if t is None or t.locked or t.end > m.lengths()[part] + 1]
            values = [bool(t.keys[0 if part == 'in' else -1].values) for t in found if t]
            try:
                themes.parse(m.design.text)
            except themes.ThemeError as error:
                wrong.append(error.problems)
            if wrong or not all(values) or m.of(name, part, 'word') and each != 'word' and theme_motion.PRESETS[preset].get('each') is None:
                check(f'{preset} {part} by {each or "whole"}', (wrong, values), ([], [True] * len(values)))
m = motion()
m.preset(name, 'in', 'typewriter')
check('typewriter cuts letters', (m.design.manifest()['slice'], [t.each for t in m.of(name, None, 'char')]), ('chars', ['char']))
m = motion()
m.preset(card, 'out', 'pop')
t = m.of(card, 'out')[0]
check('out is in, backwards', (times(t), [k.values for k in t.keys]),
      ([0, 150, 500], [{}, {'scale': '1.15'}, {'scale': '0'}]))
m = motion()
m.preset(name, 'in', '')
check('nothing', m.of(name, None, 'word'), [])

print('put somewhere else')
m = motion()
m.apply([(card, 'translate', '200px -30px')])
check('where it comes from goes with it', [t.keys[i].values for t, i in ((m.of(card, 'in', name='translate')[0], 0), (m.of(card, 'out', name='translate')[0], 1))],
      [{'translate': '80px -30px'}, {'translate': '120px -30px'}])

print('a theme written by hand')
m = motion(LOWER)
name, role = by_id(m, 'name'), by_id(m, 'role')
check('locked', {t.locked for t in m.tracks()}, {''})
check('a delay of its own rule', [(t.start, t.step) for t in m.of(role, 'in', 'word')], [(320, 40)])
t = m.set_value(m.of(name, 'in', 'word')[0], 0, 'opacity', '0.4')
check('its own copy', (t.name != 'word-in', t.keys[0].values['opacity'], m.of(role, 'in', 'word')[0].name), (True, '0.4', 'word-in'))
check("the other's as it was", m.of(role, 'in', 'word')[0].keys[0].values['opacity'], '0')
sound('its own copy', m)
m = motion(LOWER)
m.clear(name, 'in')
check('taken from one of the two', ([t for t in m.of(name, 'in', 'word')], len(m.of(role, 'in', 'word'))), ([], 1))
m = motion(LOWER)
t = m.set_step(m.of(name, 'in', 'word')[0], 100)
check('its step, where it is set', (t.step, len(changed_lines(LOWER, m.design.text))), (100, 2))

print('the middle')
MOVING = (Path(__file__).resolve().parents[1] / 'spikes' / 'title-editor' / 'titles' / 'moving_middle.html').read_text(encoding='utf-8')
m = motion(MOVING)
dot, bar = by_id(m, 'dot'), by_id(m, 'bar')
loop, drift = m.of(dot, 'mid')[0], m.of(bar, 'mid')[0]
check('a loop', (loop.kind, loop.start, loop.length, times(loop), loop.locked), ('loop', 0, 1000, [0, 500, 1000], ''))
check('a drift', (drift.kind, times(drift), drift.locked), ('drift', [0, 100], ''))
check('said once, though the outro has it too', len([t for t in m.tracks() if t.n == dot and t.name == loop.name]), 1)
m.set_length('in', 1200)
check('a longer intro: they start later', [(t.start, t.locked) for t in (m.of(dot, 'mid')[0], m.of(bar, 'mid')[0])], [(0, ''), (0, '')])
check('the loop in both lists', m.design.text.count('dot-scale-loop 1000ms 1200ms infinite'), 2)
check('the drift as long as what is left', 'calc(var(--cue-duration, 4000ms) - 1700ms) 1200ms' in m.design.text, True)
t = m.set_times(m.of(dot, 'mid')[0], [40, 500, 1500])
check('a round longer, its first key where it was', (times(t), m.design.text.count('dot-scale-loop 1500ms 1200ms infinite')), ([0, 500, 1500], 2))
t = m.set_value(t, 0, 'scale', '0.5')
check('its ends together', [k.values for k in t.keys], [{'scale': '0.5'}, {'scale': '1.8'}, {'scale': '0.5'}])
t = m.remove_key(t, 0)
check('and out together', [k.values for k in t.keys], [{}, {'scale': '1.8'}, {}])
m.apply([(dot, 'scale', '2')])
check('a bigger layer: as much bigger', m.of(dot, 'mid')[0].keys[1].values, {'scale': '3.6'})
check('the time in it', [m.time_in(m.of(dot, 'mid')[0], at, 5000) for at in (0, 700, 1600)], [0, 700, 100])
sound('the middle', m)
m.remove(m.of(dot, 'mid')[0])
check('gone from both lists', ('dot-scale-loop' in m.design.text, len(m.of(dot, 'out'))), (False, 1))
sound('without it', m)
for name in theme_motion.MIDDLES:
    m = motion()
    n = by_id(m, 'name')
    made = m.preset(n, 'mid', name)[0]
    m.preset(n, 'out', 'fade')
    kept = m.design.text.count(made.name)
    check(f'{name}: made, and kept by an outro made after', (m.track(made.id) is not None, kept), (True, 3))
    sound(name, m)
m = motion()
t = m.preset(by_id(m, 'name'), 'mid', 'float', 'char')[0]
check('by letter, a round at most between the first and the last', (t.each, t.step, t.most), ('char', 90, 2400))
static = START.replace(START[START.index('  "timing"'):START.index('\n', START.index('  "timing"')) + 1], '')
m = motion(static)
m.clear(by_id(m, 'name'), 'in')
m.preset(by_id(m, 'name'), 'mid', 'pulse')
check('a title that stood still is animated', m.design.manifest().get('timing'), {'intro': 0, 'outro': 0})

print('what is not understood')
odd = START.replace('#role[data-empty]', '#role { animation: spin 2s linear infinite, late var(--x) both; }\n  @keyframes spin { to { rotate: 360deg; } }\n'
                    '  @keyframes late { 0% { opacity: 0; } }\n  #role[data-empty]')
m = motion(odd)
check('locked', [t.locked for t in m.of(by_id(m, 'role'))], ['loop', 'custom'])
try:
    m.set_value(m.of(by_id(m, 'role'))[0], 1, 'rotate', '10deg')
    check('refused', False, True)
except theme_motion.NotDone:
    check('refused, the file as it was', m.design.text == odd, True)

print('every theme here')
files = sorted(FOLDER.glob('*.html')) + sorted((Path(__file__).resolve().parents[1] / 'spikes' / 'title-editor' / 'titles').glob('*.html'))
wrong, seen, locked = [], 0, 0
for path in files:
    text = path.read_bytes().decode('utf-8')
    fields = {'data-' + f['key'].replace('_', '-'): '1' for f in themes.parse(text).fields if f['type'] == 'bool'}
    first = Motion(Design(text, fields))
    for t in first.tracks():
        seen += 1
        locked += bool(t.locked)
        if t.locked:
            continue
        for what in ('times', 'value', 'ease', 'add', 'drop', 'remove'):
            m = Motion(Design(text, fields))
            others = {o.id: o for o in m.tracks() if o.id != t.id}
            now = m.track(t.id)
            try:
                if what == 'times':
                    now = m.set_times(now, [k.time + 10 for k in now.keys])
                    # In the middle the first key stays, and a drift's last.
                    want = [round(k.time + 10) for k in t.keys]
                    ok = times(now) == ([0, *want[1:-1], 100 if t.kind == 'drift' else want[-1]] if t.part == 'mid' else want)
                elif what == 'value':
                    index = next(i for i, k in enumerate(now.keys) if k.values)
                    now = m.set_value(now, index, 'opacity', '0.123')
                    ok = now.keys[index].values['opacity'] == '0.123'
                elif what == 'ease':
                    now = m.set_ease(now, 0, 'linear')
                    ok = now.keys[0].ease == 'linear'
                elif what == 'add':
                    now, at = m.add_key(now, now.begin + now.length / 2 + 0.4)
                    ok = at >= 0
                elif what == 'drop':
                    now = m.remove_key(now, next(i for i, k in enumerate(now.keys) if k.values))
                    ok = True
                else:
                    m.remove(now)
                    ok = m.track(t.id) is None
                themes.parse(m.design.text)
                left = {o.id: o for o in m.tracks()}
                same = all(i in left and [(round(k.time), k.values, k.ease) for k in o.keys] == [(round(k.time), k.values, k.ease) for k in left[i].keys]
                           for i, o in others.items())
                if not ok or not same:
                    wrong.append((path.name, t.id, what, ok, same))
            except Exception as error:
                wrong.append((path.name, t.id, what, repr(error)[:120]))
check(f'{seen} tracks of {len(files)} files, {locked} locked, each changed six ways', wrong[:8], [])

print('FAILED: %s' % fails if fails else 'ALL PASS')
sys.exit(1 if fails else 0)
