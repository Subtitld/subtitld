"""Subtitld's own titles (themes/*.html, starter.title) as starting points
for the title editor: every layer has a name and a rule of its own, every
track is one property's and can be changed, the words are in every language,
and a copy of one keeps them.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import json, os, re, sys, tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
SRC = Path(__file__).resolve().parents[1] / 'src'
sys.path.insert(0, str(SRC))
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.interface import title_editor, translation
from subtitld.modules import theme_design, theme_doc, theme_motion, themes

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}'[:200] + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


LOCALES = {path.stem: json.loads(path.read_text(encoding='utf-8')) for path in (SRC / 'subtitld' / 'locale').glob('*.json')}
titles = [theme for theme in themes.available('title').values() if theme.builtin]
check('the titles there are', len(titles), 8)
starter = themes.parse(title_editor.STARTER.read_text(encoding='utf-8'))


def design_of(theme):
    """A theme's file with every setting that hides or turns something on as it is by default."""
    return theme_design.Design(theme.html, {'data-' + f['key'].replace('_', '-'): ('1' if f['default'] else '0') if f['type'] == 'bool'
                                            else str(f['default']) for f in theme.fields if f['type'] in ('bool', 'select')})


for theme in [*titles, starter]:
    print(theme.id)
    design = design_of(theme)
    layers = design.layers()
    names = {layer.n: layer.name for layer in layers}
    # (What is in a list's item is said by the item.)
    check('every layer has a name', [design.elements[n].tag for n, name in names.items()
                                     if not name and 'data-item' not in design.elements[n].attrs], [])
    ids = [element.attrs['id'] for element in design.elements if 'id' in element.attrs]
    check('no id twice', len(ids), len(set(ids)))
    tracks = theme_motion.Motion(design).tracks()
    check('every track can be changed', [(t.n, t.locked) for t in tracks if t.locked], [])
    check('and moves one property', [t.names for t in tracks if len(t.names) != 1 and theme is not starter], [])
    check('none by `transform`', [t.names for t in tracks if 'transform' in t.names], [])
    check('nothing to warn of', theme_doc.warnings(theme.html), [])
    animated = theme.timing or {'intro': 0, 'outro': 0}
    ends = {part: max([t.start + t.length for t in tracks if t.part == part], default=0) for part in ('in', 'out')}
    check('what moves ends in time', (ends['in'] <= animated['intro'], ends['out'] <= animated['outro']), (True, True))

    keys = {'title_layers.' + re.sub(r'\W+', '_', name.lower()) for name in names.values() if name}
    if theme is not starter:
        for one in [*theme.slots, *theme.fields]:
            keys |= {f'title_themes.{theme.id}.{one["key"]}'} | \
                {f'title_themes.{theme.id}.{one["key"]}.{option["value"]}' for option in one.get('options') or []}
    check('its words in every language', {code: sorted(keys - words.keys()) for code, words in LOCALES.items() if keys - words.keys()}, {})

print('a copy in another language')
translation.load_translation('pt_BR') if hasattr(translation, 'load_translation') else translation.set_language('pt_BR')
for theme in titles:
    copy = themes.parse(title_editor._named(theme, 'X'))
    said = LOCALES['pt_BR']
    check(f'{theme.id}: its settings', [f['label'] for f in copy.fields],
          [said[f'title_themes.{theme.id}.{f["key"]}'] for f in theme.fields])
    check('its choices', [o['label'] for f in copy.fields for o in f.get('options') or []],
          [said[f'title_themes.{theme.id}.{f["key"]}.{o["value"]}'] for f in theme.fields for o in f.get('options') or []])
    strip = lambda html: re.sub(r'"(?:label|name)"\s*:\s*"[^"]*"|data-name="[^"]*"', '', html)
    check('nothing else of it touched', strip(copy.html) == strip(theme.html), True)
lower = theme_design.Design(title_editor._named(next(t for t in titles if t.id == 'subtitld.lower_third'), 'X'))
check('its layers', [layer.name for layer in lower.layers()], ['Cartão', 'Barra', 'Caixa', 'Logotipo', 'Textos', 'Nome', 'Função'])
tricky = '{"slots": [{"key": "a", "label": "A \\"q\\""}], "fields": [{"options": [{"value": "x", "label": "X"}], "key": "b", "label": "B"}]}'
page = f'<script type="application/json" id="subtitld-theme">{tricky}</script>'
check('labels in the order of the file', theme_doc.relabelled(page, lambda key, label: f'{key}<{label}'),
      page.replace('"A \\"q\\""', '"a\\u003cA \\"q\\""').replace('"label": "X"', '"label": "b.x\\u003cX"').replace('"B"', '"b\\u003cB"'))

print()
print('ALL PASS' if not fails else f'{len(fails)} FAILED: {fails}')
sys.stdout.flush()
os._exit(1 if fails else 0)
