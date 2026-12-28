"""A theme's file changed as a design (modules/theme_design.py): its layers,
what each has of the CSS, and changes that touch only the lines they are of,
on every theme Subtitld comes with.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself. No window, and nothing drawn.
"""
import difflib, os, sys, tempfile
from pathlib import Path
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from subtitld.modules import theme_design, theme_doc, themes
from subtitld.modules.theme_design import Design

fails = []
FOLDER = Path(themes.__file__).parents[1] / 'themes'


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}'[:200] + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def lines(before, after):
    """(lines gone, lines new) between two texts."""
    found = [line for line in difflib.unified_diff(before.split('\n'), after.split('\n'), lineterm='', n=0)
             if not line.startswith(('---', '+++', '@@'))]
    return sum(line[0] == '-' for line in found), sum(line[0] == '+' for line in found)


def box(n, parent=-1, middle=(500, 500), size=(100, 40), **base):
    return {'n': n, 'parent': parent, 'held': [],
            'base': {'display': 'block', 'position': 'static', 'width': f'{size[0]}px', 'height': f'{size[1]}px',
                     'translate': 'none', 'rotate': 'none', **base},
            'home': {'c': list(middle), 'w': size[0], 'h': size[1], 'm': [1, 0, 0, 1], 'p': [1, 0, 0, 1], 'shown': True}}


PAGE = '''<!DOCTYPE html>
<html>
<head>
<title>T</title>
<script type="application/json" id="subtitld-theme">
{
  "format": 1,
  "id": "a.b",
  "kind": "title",
  "name": "T",
  "version": "1",
  "slots": [
    {"key": "main", "type": "text", "label": "Name"}
  ]
}
</script>
<style>
  #card { padding: 10px; }
  .big, #name { color: red; font-size: 40px; }  /* both */
  #name { font-size: 50px; }
  p { margin: 0; color: blue; }
  @media print { #name { color: green; } }
</style>
</head>
<body>
  <div id="card" data-name="Card">
    <h1 id="name" data-slot="main">Ana</h1>
    <p id="role" class="big">Reporter</p>
    <p id="alone">Alone</p>
  </div>
</body>
</html>
'''
design = Design(PAGE)
by_name = {design.elements[layer.n].attrs['id']: layer for layer in design.layers()}
n = {name: layer.n for name, layer in by_name.items()}

print('layers')
check('what they are', [(name, layer.kind, layer.slot) for name, layer in by_name.items()],
      [('card', 'group', ''), ('name', 'text', 'main'), ('role', 'text', ''), ('alone', 'text', '')])
check('in the group', by_name['card'].children, [n['name'], n['role'], n['alone']])
check('numbered in the copy drawn', all(f'{theme_design.MARK}="{one}"' in theme_design.marked(PAGE) for one in n.values()), True)

print('what the CSS gives them')
check('the last of the strongest', design.declared(n['name'], 'font-size'), '50px')
check('a rule of two, by its class', design.declared(n['role'], 'color'), 'red')
check('not one for print', design.declared(n['name'], 'color'), 'red')

print('changes')
one = Design(PAGE)
one.set(n['name'], 'font-size', '60px')
check('its own rule: one line', (lines(PAGE, one.text), '#name { font-size: 60px; }' in one.text), ((1, 1), True))
one = Design(PAGE)
one.set(n['name'], 'color', '#ffffff')
check('a rule shared with others is left', ('.big, #name { color: red; font-size: 40px; }  /* both */' in one.text,
                                            one.declared(n['name'], 'color'), one.declared(n['role'], 'color')), (True, '#ffffff', 'red'))
one = Design(PAGE)
one.apply(one.move(n['alone'], {n['alone']: box(n['alone'], n['card'])}, 12, -7))
check('moved', one.declared(n['alone'], 'translate'), '12px -7px')
one.apply(one.turn(n['alone'], {n['alone']: box(n['alone'], n['card'])}, 30))
check('turned', one.declared(n['alone'], 'rotate'), '30deg')
one = Design(PAGE)
one.set_words(n['alone'], 'a < b & c')
check('text, not markup', (one.words(n['alone']), 'a &lt; b &amp; c' in one.text), ('a < b & c', True))

print('more, fewer, in groups')
one = Design(PAGE)
card = {n['card']: box(n['card'], size=(400, 100), middle=(500, 900))}
made = one.add('<div ID NAME></div>', 'Bar "x"', [('width', '20px'), ('height', '20px')], -1, card)
check('added over the title, by itself', (one.declared(made, 'position'), one.declared(made, 'translate')),
      ('absolute', '190px -60px'))
check('its name is safe', one.layer(made).name, 'Bar "x"')
one.remove(made)
check('removed: as it was', one.text == PAGE, True)
check('the title\'s own text stays', (one.can_remove(n['name']), one.can_remove(n['card']), one.can_remove(n['role'])),
      (False, False, True))
boxes = {n['card']: box(n['card'], size=(400, 200)), n['name']: box(n['name'], n['card'], (500, 440)),
         n['role']: box(n['role'], n['card']), n['alone']: box(n['alone'], n['card'], (500, 560))}
made = one.group([n['name'], n['role']], boxes, 'Group')
check('grouped', [one.elements[c].attrs['id'] for c in one.layer(made).children], ['name', 'role'])
one = Design(PAGE)
check('not of two groups', one.group([n['card'], n['alone']], boxes, 'Group'), -1)
one = Design(PAGE)
again = one.duplicate(n['role'])
check('a second of one: its own id', (one.elements[again].attrs['id'] != 'role', one.words(again)), (True, 'Reporter'))
one = Design(PAGE)
moved = one.step(n['alone'], -1, boxes)
check('a step earlier', [layer.n for layer in one.layers() if layer.key == by_name['alone'].key] == [moved]
      and [one.elements[c].attrs['id'] for c in one.layer(n['card']).children], ['name', 'alone', 'role'])

print('slots and settings')
one = Design(PAGE)
one.make_slot(n['role'], 'What they do')
theme = themes.parse(one.text)
check('a slot', [(s['key'] == one.layer(n['role']).slot, s['label']) for s in theme.slots][1:], [(True, 'What they do')])
one.drop_slot(n['role'])
check('and not', len(themes.parse(one.text).slots), 1)
one.bind(n['name'], 'font-size', 'Name size', 50)
theme = themes.parse(one.text)
key = theme.fields[0]['key']
check('a setting', (theme.fields[0]['label'], theme.fields[0]['default'], one.setting(n['name'], 'font-size')), ('Name size', 50, key))
one.set_default(key, 72)
check('its default', themes.parse(one.text).fields[0]['default'], 72)
check('may go', one.can_remove_field(key), True)
one.remove_field(key)
check('and its value stays', (themes.parse(one.text).fields, one.declared(n['name'], 'font-size')), ([], '72px'))

print('every change, on every theme')
CHANGES = {
    'color': lambda d, l, b: d.set(l.n, 'color', '#123456'),
    'move': lambda d, l, b: d.apply(d.move(l.n, b, 10, 5)),
    'resize': lambda d, l, b: d.apply(d.resize(l.n, b, (1, 1), 10, 5)),
    'free': lambda d, l, b: d.place_free(l.n, b, (1920, 1080)),
    'duplicate': lambda d, l, b: l.slot != 'main' and d.can_remove(l.n) and d.duplicate(l.n),
    'remove': lambda d, l, b: d.can_remove(l.n) and d.remove(l.n),
    'step': lambda d, l, b: d.step(l.n, 1, b),
    'group': lambda d, l, b: d.group([l.n], b, 'Group'),
    'add': lambda d, l, b: d.add('<div ID NAME></div>', 'Box', [('width', '10px')], -1, b),
    'bind': lambda d, l, b: len(d.fields()) < 48 and d.bind(l.n, 'color', 'Color', '#ff112233'),
}
done = 0
for path in [FOLDER / 'starter.title', *sorted(FOLDER.glob('*.html'))]:
    text = path.read_bytes().decode('utf-8')
    if not themes.parse(text).slotted:
        continue
    layers = Design(text).layers()
    boxes = {layer.n: box(layer.n, layer.parent) for layer in layers}
    wrong = []
    known = theme_doc.warnings(text)
    for layer in layers:
        for name, does in CHANGES.items():
            one = Design(text)
            try:
                does(one, layer, boxes)
                themes.parse(one.text)
                done += 1
                if not known and theme_doc.warnings(one.text):
                    wrong.append((layer.n, name, 'warns'))
                if name == 'color' and one.declared(layer.n, 'color') != '#123456':
                    wrong.append((layer.n, name, 'not read back'))
            except Exception as error:
                wrong.append((layer.n, name, repr(error)[:80]))
    check(path.name, wrong, [])
check('changes made', done > 300, True)

print()
print('ALL PASS' if not fails else f'{len(fails)} FAILED: {fails}')
sys.exit(1 if fails else 0)
