"""Milestone 1: does a theme survive being opened, edited and undone, and does
themedoc read CSS as Chromium does? Run: test_roundtrip.py [corpus folder]"""
import time, difflib, json, os, random, re, sys, tempfile
from pathlib import Path
_work = tempfile.mkdtemp()
for name in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[name] = _work
os.environ.update(QT_QPA_PLATFORM='offscreen', QTWEBENGINE_CHROMIUM_FLAGS='--disable-gpu')
sys.path.insert(0, str(Path(__file__).parent))
import themedoc
from themedoc import Doc

HERE, ROOT = Path(__file__).parent, Path(__file__).parents[2]
random.seed(1)
failures = []


def check(ok, what):
    if not ok:
        failures.append(what)
    return ok


def read(path):
    return path.read_bytes().decode('utf-8')


def changed_lines(a, b):
    return sum(1 for line in difflib.ndiff(a.splitlines(), b.splitlines()) if line[:1] in '+-')


def walk(rules):
    for rule in rules:
        yield rule
        yield from walk(rule.rules)


def shape(doc):
    return [(r.prelude, [(d.name, d.text) for d in r.declarations]) for r in walk(doc.rules)]


# 1. The titles: every kind of edit the editor will make, one line each.
for path in sorted((HERE / 'titles').glob('*.html')):
    text = read(path)
    doc = Doc(text)
    found, why = themedoc.tracks(doc)
    print(f'{path.stem}: {len(doc.elements)} elements, {sum(map(len, found.values()))} tracks, outside the structure: {why or "nothing"}')
    check(not why, f'{path.name}: outside the structure: {why}')
    track = next(iter(doc.keyframes()))
    prop = next(d.name for d in doc.keyframes()[track].rules[0].declarations if d.name != 'animation-timing-function')
    first = next(e for e in doc.elements if 'data-name' in e.attrs)
    box = next(r for r in doc.rules if r.prelude.startswith('#') and r.declarations)
    edits = {
        'change a value': lambda d: d.set_declaration(d.rule(box.prelude), box.declarations[0].name, 'inherit'),
        'add a property': lambda d: d.set_declaration(d.rule(box.prelude), 'mix-blend-mode', 'screen'),
        'change a key': lambda d: d.set_key(track, 0, prop, 'initial'),
        'add a key': lambda d: d.set_key(track, 42, prop, 'initial'),
        'move a key': lambda d: d.move_key(track, 0, 10),
        'rename a layer': lambda d: d.set_attribute(d.element(first.attrs['id']), 'data-name', 'New "name" & more'),
        'add an attribute': lambda d: d.set_attribute(d.element(first.attrs['id']), 'data-locked', '1'),
    }
    for what, edit in edits.items():
        doc = Doc(text)
        edit(doc)
        lines = changed_lines(text, doc.text)
        check(1 <= lines <= 2 and doc.text != text, f'{path.name}: {what}: {lines} lines')
        after = Doc(doc.text)
        check(shape(after) == shape(doc), f'{path.name}: {what}: reads differently again')
        doc.undo()
        check(doc.text == text, f'{path.name}: {what}: undo')

# 2. Every theme there is: open and save, 25 random edits, undo them all.
corpus = [p for p in (ROOT / 'src/subtitld/themes').glob('*.html')]
extra = [p for p in Path(sys.argv[1]).rglob('*.html')] if len(sys.argv) > 1 else []
extra = random.sample(sorted(extra), min(400, len(extra)))
shard, shards = (int(n) for n in sys.argv[2].split('/')) if len(sys.argv) > 2 else (0, 1)
extra = extra[shard::shards]
corpus = corpus[shard::shards]
spent, edits_made = 0.0, 0
full = {'title': [0, 0], 'subtitle': [0, 0]}
reasons, sheets = {}, []
used = 0
for path in corpus + extra + sorted((HERE / 'titles').glob('*.html')):
    try:
        text = read(path)
        kind = json.loads(re.search(r'id="subtitld-theme">(.*?)</script>', text, re.S).group(1))['kind']
    except (AttributeError, ValueError, KeyError, UnicodeDecodeError):
        continue                # a page that is no theme (a review sheet)
    used += 1
    for variant in (text, text.replace('\r\n', '\n').replace('\n', '\r\n')):
        doc = Doc(variant)
        check(doc.text.encode() == variant.encode(), f'{path.name}: opened and saved')
        for element in doc.elements:
            check(variant[element.start] == '<' and variant[element.tag_end - 1] == '>', f'{path.name}: <{element.tag}> place')
    doc = Doc(text)
    for _ in range(25):
        rules = [r for r in walk(doc.rules) if r.declarations]
        rule = random.choice(rules)
        n = random.randrange(len(rule.declarations))
        before, where = shape(doc), next(i for i, r in enumerate(walk(doc.rules)) if r is rule)
        declaration = rule.declarations[n]
        began = time.perf_counter()
        doc.replace(declaration.value_start, declaration.value_end, 'initial')
        spent, edits_made = spent + time.perf_counter() - began, edits_made + 1
        before[where][1][n] = (declaration.name, 'initial')
        check(shape(doc) == before, f'{path.name}: an edit of {rule.prelude} {declaration.name} changed something else')
    while doc.history:
        doc.undo()
    check(doc.text == text, f'{path.name}: undone')
    if path.parent.name != 'titles':
        why = themedoc.tracks(doc)[1]
        full[kind][1] += 1
        full[kind][0] += not why
        for one in {re.sub(r"'.*?'|\{.*", '…', w) for w in why}:
            reasons[one] = reasons.get(one, 0) + 1
    tree = lambda rules: [{'p': r.prelude, 'd': [[d.name, d.text] for d in r.declarations], 'r': tree(r.rules)} for r in rules]
    for start, end in themedoc._Reader(text).styles:
        sheets.append((path.name, text[start:end], tree(themedoc.parse_css(text, 0, start, end)[1])))
print(f'{used} themes opened, edited and undone; open fully as they are: '
      + ', '.join(f'{k} {a} of {b}' for k, (a, b) in full.items()))
print(f'an edit, the file read again: {spent / edits_made * 1000:.1f} ms on average')
for why, n in sorted(reasons.items(), key=lambda x: -x[1])[:8]:
    print(f'   {n:4}  {why}')

# 3. Against Chromium's own reading of the same stylesheets.
JS = r'''
(sheets => {
  const out = [], norm = s => s.replace(/\s+/g, ' ').trim();
  let rules = 0, decls = 0;
  const same = (mine, theirs, where) => {
    const list = [...theirs];
    // A stray `}` makes the rule after it no rule at all.
    const known = mine.filter(m => !/^(@(charset|-)|})/.test(m.p));
    if (known.length !== list.length) { const have = list.map(r => norm(r.cssText).slice(0, 25)); out.push(`${where}: ${known.length} rules, Chromium ${list.length}: ${known.map(m => m.p).join(' | ').slice(0, 900)}`); return; }
    known.forEach((m, i) => {
      const t = list[i]; rules++;
      if (t.style && !(t instanceof CSSFontFaceRule)) {
        const s = document.createElement('i').style;
        const weak = v => !/!\s*important\s*$/i.test(v);      // an important one wins, wherever it stands
        for (let [name, value] of [...m.d.filter(d => weak(d[1])), ...m.d.filter(d => !weak(d[1]))]) {
          let important = '';
          value = value.replace(/\s*!\s*important\s*$/i, () => { important = 'important'; return ''; });
          if (t instanceof CSSKeyframeRule && important) continue;
          s.setProperty(name, value, important); decls++;
        }
        // Property by property: the order Chromium writes them in differs.
        const map = x => Object.fromEntries([...x].map(p => [p, norm(x.getPropertyValue(p) + ' ' + x.getPropertyPriority(p))]));
        const a = map(s), b = map(t.style);
        for (const p of new Set([...Object.keys(a), ...Object.keys(b)]))
          if (a[p] !== b[p]) out.push(`${where} ${m.p} ${p}: "${a[p]}" / "${b[p]}"`);
      }
      if (t.cssRules && !(t instanceof CSSStyleRule)) same(m.r, t.cssRules, `${where} ${m.p}`);
    });
  };
  for (const [name, css, mine] of sheets) {
    const sheet = new CSSStyleSheet(); sheet.replaceSync(css);
    same(mine, sheet.cssRules, name);
  }
  return JSON.stringify({rules, decls, out: out.slice(0, 40), wrong: out.length});
})
'''
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication
app = QApplication([])
view = QWebEngineView()
loop = QEventLoop()
view.loadFinished.connect(loop.quit)
view.setHtml('<!doctype html><p>')
loop.exec()
total = {'rules': 0, 'decls': 0, 'wrong': 0}
for first in range(0, len(sheets), 10):
    # The fonts are long and say nothing here.
    batch = json.loads(re.sub(r'base64,[A-Za-z0-9+/=]{200,}', 'base64,AAAA', json.dumps(sheets[first:first + 10])))
    answer = []
    QTimer.singleShot(20000, loop.quit)
    view.page().runJavaScript(f'{JS}({json.dumps(batch)})', lambda r: (answer.append(r), loop.quit()))
    loop.exec()
    if not check(bool(answer and answer[0]), f'Chromium did not answer for sheets {first}…'):
        continue
    result = json.loads(answer[0])
    for key in total:
        total[key] += result[key]
    for line in result['out']:
        check(False, 'Chromium reads it otherwise: ' + line)
print(f"Chromium agrees on {total['rules']} rules and {total['decls']} declarations but for {total['wrong']}")
print('\n'.join(failures[:25]))
print('FAILED' if failures else 'ALL PASS', len(failures))
view.close(); del view
sys.stdout.flush()
os._exit(bool(failures))
