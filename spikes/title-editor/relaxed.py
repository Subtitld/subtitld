"""How much of the existing themes a looser structure would open: an animated
rule may name its element any way that means exactly one element of the markup.
relaxed.py CORPUS N/M -> JSON lines"""
import json, os, random, re, sys, tempfile
from pathlib import Path
os.environ.update(QT_QPA_PLATFORM='offscreen', QTWEBENGINE_CHROMIUM_FLAGS='--disable-gpu')
sys.path.insert(0, str(Path(__file__).parent))
import themedoc
random.seed(1)
extra = sorted(Path(sys.argv[1]).rglob('*.html'))
extra = random.sample(extra, min(400, len(extra))) + sorted((Path(__file__).parents[2] / 'src/subtitld/themes').glob('*.html'))
shard, shards = (int(n) for n in sys.argv[2].split('/'))
themes = []
for path in extra[shard::shards]:
    text = path.read_text('utf-8')
    found = re.search(r'id="subtitld-theme">(.*?)</script>', text, re.S)
    if not found:
        continue
    doc = themedoc.Doc(text)
    frames = {n: sorted({d.name for k in r.rules for d in k.declarations}) for n, r in doc.keyframes().items()}
    rules = [[r.prelude, [d.text for d in r.declarations if d.name in ('animation', 'animation-name')]] for r in doc.rules]
    body = re.sub(r'data:[^"\')]{100,}', 'data:,', text[text.find('<body'):])
    themes.append([path.name, json.loads(found.group(1))['kind'], [r for r in rules if r[1]], frames, body])
JS = r'''(themes => JSON.stringify(themes.map(([name, kind, rules, frames, body]) => {
  const dom = new DOMParser().parseFromString(body, 'text/html'), why = new Set();
  for (const [prelude, values] of rules) {
    if (values.every(v => v.trim() === 'none')) continue;
    for (let one of prelude.split(',')) {
      one = one.trim();
      if (/::?(before|after)/.test(one)) { why.add('a ::before or ::after is animated'); continue; }
      if (/data-timed|data-sung/.test(one)) { why.add('sung words'); continue; }
      let sel = one.replace(/(:root|html)?\.theme-out\s*/, '');
      if (/^:root\[/.test(sel)) { why.add('animated only under a setting'); sel = sel.replace(/^:root(\[[^\]]*\])+\s*/, ''); }
      sel = sel.replace(/\s*>?\s*\.(line|word|char)\b.*$/, '');
      let n; try { n = sel ? dom.querySelectorAll(sel).length : 1; } catch { n = -1; }
      if (n > 1) why.add('one rule animates several elements');
      if (n < 1) why.add('a selector that is not understood');
    }
    for (const v of values) for (const [k, props] of Object.entries(frames))
      if (new RegExp(`(^|[\\s,])${k}([\\s,]|$)`).test(v) && props.includes('transform')) why.add('animates transform');
  }
  return [name, kind, [...why]];
})))'''
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication
app = QApplication([]); view = QWebEngineView(); loop = QEventLoop()
view.loadFinished.connect(loop.quit); view.setHtml('<p>'); loop.exec()
answer = []
QTimer.singleShot(40000, loop.quit)
view.page().runJavaScript(f'{JS}({json.dumps(themes)})', lambda r: (answer.append(r), loop.quit())); loop.exec()
print(answer[0] if answer else 'null', flush=True); os._exit(0)
