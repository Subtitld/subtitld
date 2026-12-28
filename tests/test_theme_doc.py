"""A theme file as text with the place of everything in it (modules.theme_doc):
its manifest changed a value at a time and nothing else, its long data: URLs
taken out and put back, and the line of every problem of it.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, sys, tempfile
from pathlib import Path
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from subtitld.modules import session, theme_doc, themes

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}'[:200] + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


FOLDER = session.PATH_SUBTITLD / 'themes'
FILES = [path.read_bytes().decode('utf-8') for path in sorted(FOLDER.glob('*.html'))]
BASE = (FOLDER / 'starter.title').read_text(encoding='utf-8')


def problems(text):
    try:
        themes.parse(text)
    except themes.ThemeError as error:
        return theme_doc.located(text, error.problems)
    return []


def line_of(text, piece):
    return text[:text.index(piece)].count('\n') + 1


print('Subtitld\'s own themes')
check('there are some', len(FILES) > 10, True)
check('folded and unfolded: the same bytes', all(theme_doc.unfold(*theme_doc.fold(text)) == text for text in FILES), True)
check('and the same lines', all(theme_doc.fold(text)[0].count('\n') == text.count('\n') for text in FILES), True)
check('nothing to warn of', [theme_doc.warnings(text) for text in FILES if theme_doc.warnings(text)], [])
check('no problems', [problems(text) for text in FILES + [BASE] if problems(text)], [])

print('the manifest')
renamed = theme_doc.set_manifest(BASE, 'name', 'Ana </script> "b"')
changed = [(a, b) for a, b in zip(BASE.split('\n'), renamed.split('\n')) if a != b]
check('one line changed', (len(changed), changed[0][0].strip()), (1, '"name": "New title",'))
check('a name cannot end it', themes.parse(renamed).name, 'Ana </script> "b"')
check('a key it had not', themes.parse(theme_doc.set_manifest(BASE, 'author', 'Ana')).author, 'Ana')
nested = BASE.replace('"slots": [', '"description": "x", "slots": [').replace('"label": "Name"', '"label": "name"')
check('only its own keys, not those inside', themes.parse(theme_doc.set_manifest(nested, 'name', 'N')).slots[0]['label'], 'name')

print('data: URLs')
url = 'data:image/png;base64,' + 'A' * 5000
text = f'<img src="{url}">\n<p style="background: url({url})">\n<i style="background: url(data:image/png;base64,AAAA)">'
folded, kept = theme_doc.fold(text)
check('the long ones, once each', (len(kept), len(folded) < 250), (1, True))
check('what it says', folded.split('"')[1], 'data:image/png;[1: 4.9 KB]')
check('put back', theme_doc.unfold(folded, kept), text)
check('one taken out by the person stays out', theme_doc.unfold('<p>', kept), '<p>')
own = 'data:image/png;[1: 9 KB] ' + url
check('a file with such words of its own is left as it is', theme_doc.fold(own), (own, {}))

print('data: URLs, more of them later')
_a, _b = ('data:image/png;base64,' + c * 5000 for c in 'AB')
_short, _kept = theme_doc.fold(f'<img src="{_a}">')
_short, _kept = theme_doc.fold(_short + f'<img src="{_b}">', _kept)
check('a second one gets its own number', (len(_kept), theme_doc.unfold(_short, _kept) == f'<img src="{_a}"><img src="{_b}">'), (2, True))
_own = f'data:image/png;[1: 9 KB] {_a}'
check('words of its own are left still', theme_doc.fold(_own, {}), (_own, {}))

print('problems, each at its line')
for name, old, new, piece in (
        ('a picture from elsewhere in the CSS', '  #logo { height', '  #x { background: url(http://a.b/c.png) }\n  #logo { height', 'http://a.b'),
        ('@import', '  #logo { height', '  @import "x.css";\n  #logo { height', '@import'),
        ('markup in the CSS', '  #logo { height', '  #x::after { content: "<b>" }\n  #logo { height', '<b>'),
        ('a word it does not know', '"slice": "words"', '"slice": "word"', '"slice"'),
        ('a key it does not know', '"slice": "words",', '"slice": "words",\n  "colour": 1,', '"colour"'),
        ('a script', '<div id="texts"', '<div onclick="x" id="texts"', 'onclick')):
    broken = BASE.replace(old, new)
    check(name, [line for line, _message in problems(broken)], [line_of(broken, piece)])
broken = BASE.replace('data-slot="role"', 'data-slot="rol"')
check('a slot misspelt: in the markup, and in the manifest', sorted(line for line, _message in problems(broken)),
      sorted([line_of(broken, 'data-slot="rol"'), line_of(broken, '"key": "role"')]))
broken = BASE.replace('"slice": "words",', '"slice": "words"')
check('JSON: the line it stops at', [line for line, _message in problems(broken)], [line_of(broken, '"slice"') + 1])

print('what a browser passes over')
broken = BASE.replace('  #logo { height', '  }\n  #logo { height')
check('a } too many', theme_doc.warnings(broken), [(line_of(broken, '  }\n  #logo'), 'brace_extra', '')])
broken = BASE.replace('</style>', '  #x { color: red\n</style>')
check('a { never closed', theme_doc.warnings(broken), [(line_of(broken, '#x { color'), 'brace_open', '')])
broken = BASE.replace('@keyframes logo-scale-in', '@keyframes logo-in')
check('an animation that is not there', [(code, name) for _line, code, name in theme_doc.warnings(broken)],
      [('keyframes', 'logo-scale-in')])
quiet = BASE.replace('  #logo { height', '  /* } { */ #x::after { content: "}"; animation: var(--a) 2s cubic-bezier(.1, 0, 1, 1) none }\n  #logo { height')
check('braces in comments and strings, and variables, are none', theme_doc.warnings(quiet), [])

print()
print('ALL PASS' if not fails else f'{len(fails)} FAILED: {fails}')
sys.exit(1 if fails else 0)
