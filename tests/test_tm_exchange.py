"""Translation memories and glossaries in other tools' files: TMX into and
out of the memory (modules/tmx_memory.py), CSV/TSV and TBX glossaries
(modules/glossary_formats.py), `subtitld tm` and `check --glossary` with a
CSV, the panel's buttons and the offer when a TMX memory is opened.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import json, os, subprocess, sys, tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import glossary, glossary_formats, session, tmx_memory
from subtitld.modules import translation_memory as tm

fails = []
folder = Path(_xdg) / 'files'
folder.mkdir()


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def run(*argv):
    """`subtitld ARGV` in its own process, with this test's folders."""
    done = subprocess.run([sys.executable, '-m', 'subtitld', *argv], capture_output=True, text=True,
                          env=dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / 'src')))
    return done.returncode, done.stdout, done.stderr


MEMORY = '''<?xml version="1.0" encoding="UTF-8"?>
<tmx version="1.4">
  <header creationtool="Other" segtype="sentence" srclang="en-US" adminlang="en-US" datatype="plaintext" o-tmf="x"/>
  <body>
    <tu><tuv xml:lang="en-US"><seg>Engage the warp drive.</seg></tuv>
        <tuv xml:lang="pt-BR"><seg>Acione o motor de dobra.</seg></tuv>
        <tuv xml:lang="es-ES"><seg>Active el motor de curvatura.</seg></tuv></tu>
    <tu><tuv xml:lang="en-US"><seg>Two lines<br/>here, <bpt i="1">&lt;b&gt;</bpt>bold<ept i="1">&lt;/b&gt;</ept>.</seg></tuv>
        <tuv xml:lang="pt-BR"><seg>Duas linhas
aqui, em negrito.</seg></tuv></tu>
    <tu><tuv xml:lang="en-US"><seg>Only one language.</seg></tuv></tu>
  </body>
</tmx>'''
ALL = MEMORY.replace('srclang="en-US"', 'srclang="*all*"')
TIMED = '''<tmx version="1.4"><header srclang="en"/><body><tu><prop type="start">00:00:01,000</prop>
<prop type="end">00:00:02,000</prop><tuv xml:lang="en"><seg>Hi.</seg></tuv><tuv xml:lang="pt"><seg>Oi.</seg></tuv></tu>
</body></tmx>'''

print('TMX: what a file holds')
found = tmx_memory.info(MEMORY)
check('languages, most used first', (found['source'], found['languages'], found['units'], found['timed']),
      ('en-us', ['en-us', 'pt-br', 'es-es'], 3, False))
check('subtitles have times', tmx_memory.info(TIMED)['timed'], True)
(folder / 'memory.tmx').write_text(MEMORY, encoding='utf-8')
(folder / 'timed.tmx').write_text(TIMED, encoding='utf-8')
(folder / 'broken.tmx').write_text('<tmx><body>', encoding='utf-8')
check('a memory', tmx_memory.is_memory(folder / 'memory.tmx'), True)
check('a subtitle TMX is not one', tmx_memory.is_memory(folder / 'timed.tmx'), False)
check('nor a broken file', tmx_memory.is_memory(folder / 'broken.tmx'), False)

print('TMX: reading pairs')
units = tmx_memory.parse(MEMORY)
check('every other language', [(u['source_lang'], u['target_lang']) for u in units],
      [('en-us', 'pt-br'), ('en-us', 'es-es'), ('en-us', 'pt-br')])
check('line breaks and inline codes', units[2]['source'], 'Two lines\nhere, bold.')
check('the translation as written', units[2]['target'], 'Duas linhas\naqui, em negrito.')
check('one target, by main language', len(tmx_memory.parse(MEMORY, target_lang='pt')), 2)
check('from another language', [(u['source_lang'], u['target']) for u in tmx_memory.parse(MEMORY, 'pt', 'es')],
      [('pt-br', 'Active el motor de curvatura.')])
check('*all*: each unit\'s first language', len(tmx_memory.parse(ALL)), 3)
check('a language not there: nothing', tmx_memory.parse(MEMORY, 'de'), [])

print('TMX: into the memory and out')
new, read = tmx_memory.import_file(folder / 'memory.tmx', target_lang='pt-br')
check('imported', (new, read), (2, 2))
check('again: nothing new', tmx_memory.import_file(folder / 'memory.tmx', target_lang='pt-br'), (0, 2))
check('an import by its file\'s name', tm.stats()['imports'], [('memory.tmx', 2)])
check('suggested like the rest', tm.best_exact('Engage the warp drive.', 'en-us', 'pt-br')['target'],
      'Acione o motor de dobra.')
check('origin imported', tm.matches('Engage the warp drive.', 'en-us', 'pt-br')[0]['origin'], tm.TMX)
tm.add([{'source': 'Shields up.', 'target': 'Escudos.', 'source_lang': 'en-us', 'target_lang': 'pt-br',
         'project': 'ep1'}])
check('exported', tmx_memory.export_file(folder / 'out.tmx'), 3)
root = ET.parse(folder / 'out.tmx').getroot()
check('TMX 1.4, codes as BCP 47', (root.get('version'), root.find('header').get('srclang'),
                                    root.find('body/tu/tuv').get('{http://www.w3.org/XML/1998/namespace}lang')),
      ('1.4', 'en-US', 'en-US'))
check('the project kept as a prop', [p.text for p in root.iter('prop') if p.get('type') == 'x-project'], ['ep1'])
check('dates as TMX writes them', len(root.find('body/tu').get('creationdate')), 16)
again = tmx_memory.parse((folder / 'out.tmx').read_bytes())
check('read back the same', sorted((u['source'], u['target']) for u in again),
      sorted((u['source'], u['target']) for u in tm.units()))
check('removed as a batch', tm.remove_batch('memory.tmx'), 2)
check('the project\'s stay', tm.stats()['units'], 1)

print('CSV / TSV glossaries')
csv_text = 'en,pt-BR,note,forbidden\r\nStarfleet,Frota Estelar,Always capitalised,Esquadra Estelar\r\n' \
           'captain*,capitão; capitã,,\r\n'
data = glossary_formats.read_csv(csv_text, 'acme')
check('languages from the header', (data['source_language'], data['target_language']), ('en', 'pt-br'))
check('terms', [(t['source'], t['targets'], t['forbidden'], t['note']) for t in data['terms']],
      [('Starfleet', ['Frota Estelar'], ['Esquadra Estelar'], 'Always capitalised'),
       ('captain*', ['capitão', 'capitã'], [], '')])
named = glossary_formats.read_csv('Source term;Translations;Case\nNASA;NASA|Nasa;yes\n')
check('named columns, ; delimiter, | between translations',
      [(t['source'], t['targets'], t['case']) for t in named['terms']], [('NASA', ['NASA', 'Nasa'], True)])
check('no languages said', (named['source_language'], named['target_language']), ('*', '*'))
bare = glossary_formats.read_csv('car,carro\nAPI,API\n')
check('no header: a first row of terms is not one', [t['source'] for t in bare['terms']], ['car', 'API'])
tsv = glossary_formats.read_csv('term\ttranslation\nboat\tbarco\n')
check('TSV', [(t['source'], t['targets']) for t in tsv['terms']], [('boat', ['barco'])])
(folder / 'acme.csv').write_bytes(csv_text.encode('cp1252'))
loaded = glossary.load_file(folder / 'acme.csv')
check('a file: name, id, Windows-1252', (loaded['name'], loaded['id'], loaded['terms'][1]['targets']),
      ('acme', 'acme', ['capitão', 'capitã']))
(folder / 'plain.csv').write_text('boat,barco\n', encoding='utf-8')
check('languages given when the file has none', [glossary.load_file(folder / 'plain.csv', 'en-us', 'pt-br')[key]
                                                for key in ('source_language', 'target_language')], ['en-us', 'pt-br'])
glossary.export(loaded, folder / 'acme-out.csv')
back = glossary.load_file(folder / 'acme-out.csv')
check('CSV round trip', [(t['source'], t['targets'], t['forbidden'], t['note'], t['case'], t['whole_word'])
                         for t in back['terms']],
      [(t['source'], t['targets'], t['forbidden'], t['note'], t['case'], t['whole_word']) for t in loaded['terms']])
check('CSV round trip: languages', (back['source_language'], back['target_language']), ('en', 'pt-br'))
glossary.export(loaded, folder / 'acme-out.tsv')
check('TSV written with tabs', '\t' in (folder / 'acme-out.tsv').read_text(encoding='utf-8-sig'), True)
(folder / 'empty.csv').write_text('', encoding='utf-8')
try:
    glossary.load_file(folder / 'empty.csv')
    check('an empty file refused', False, True)
except glossary.GlossaryError:
    check('an empty file refused', True, True)

print('TBX glossaries')
TBX2 = '''<?xml version="1.0" encoding="UTF-8"?>
<martif type="TBX-Basic" xml:lang="en-US">
 <martifHeader><fileDesc><titleStmt><title>ACME terms</title></titleStmt></fileDesc></martifHeader>
 <text><body>
  <termEntry id="c1">
   <descrip type="definition">The fleet.</descrip>
   <langSet xml:lang="en-US"><tig><term>Starfleet</term></tig></langSet>
   <langSet xml:lang="pt-BR">
    <tig><term>Frota Estelar</term><termNote type="administrativeStatus">preferredTerm-admn-sts</termNote></tig>
    <tig><term>Esquadra Estelar</term><termNote type="administrativeStatus">deprecatedTerm-admn-sts</termNote></tig>
   </langSet>
   <langSet xml:lang="de-DE"><tig><term>Sternenflotte</term></tig></langSet>
  </termEntry>
  <termEntry id="c2">
   <langSet xml:lang="en-US"><ntig><termGrp><term>captain</term></termGrp></ntig><tig><term>skipper</term></tig></langSet>
   <langSet xml:lang="pt-BR"><tig><term>capitão</term></tig></langSet>
  </termEntry>
 </body></text>
</martif>'''
TBX3 = '''<?xml version="1.0" encoding="UTF-8"?>
<tbx type="TBX-Basic" style="dca" xml:lang="en" xmlns="urn:iso:std:iso:30042:ed-2">
 <tbxHeader><fileDesc><sourceDesc><p>x</p></sourceDesc></fileDesc></tbxHeader>
 <text><body>
  <conceptEntry id="c1">
   <langSec xml:lang="en"><termSec><term>warp drive</term></termSec></langSec>
   <langSec xml:lang="pt"><termSec><term>motor de dobra</term>
     <termNote type="administrativeStatus">admittedTerm-admn-sts</termNote></termSec>
     <termSec><term>propulsor</term><termNote type="administrativeStatus">supersededTerm-admn-sts</termNote></termSec>
   </langSec>
  </conceptEntry>
 </body></text>
</tbx>'''
data = glossary_formats.read_tbx(TBX2)
check('v2: languages, the most used target', (data['name'], data['source_language'], data['target_language']),
      ('ACME terms', 'en-us', 'pt-br'))
check('v2: deprecated terms are forbidden, the definition a note, synonyms each a term',
      [(t['source'], t['targets'], t['forbidden'], t['note']) for t in data['terms']],
      [('Starfleet', ['Frota Estelar'], ['Esquadra Estelar'], 'The fleet.'),
       ('captain', ['capitão'], [], ''), ('skipper', ['capitão'], [], '')])
check('v2: another target asked for', [t['targets'] for t in glossary_formats.read_tbx(TBX2, target_language='de')
                                       ['terms']][:1], [['Sternenflotte']])
data = glossary_formats.read_tbx(TBX3)
check('v3', [(data['source_language'], data['target_language'])] +
      [(t['source'], t['targets'], t['forbidden']) for t in data['terms']],
      [('en', 'pt'), ('warp drive', ['motor de dobra'], ['propulsor'])])
(folder / 'acme.tbx').write_text(TBX2, encoding='utf-8')
loaded = glossary.load_file(folder / 'acme.tbx')
glossary.export(loaded, folder / 'acme-out.tbx')
written = ET.parse(folder / 'acme-out.tbx').getroot()
check('written as TBX-Basic v2', (written.tag, written.get('type')), ('martif', 'TBX-Basic'))
back = glossary.load_file(folder / 'acme-out.tbx')
check('TBX round trip', [(t['source'], t['targets'], t['forbidden'], t['note']) for t in back['terms']],
      [(t['source'], t['targets'], t['forbidden'], t['note']) for t in loaded['terms']])
check('a forbidden-only term kept', glossary_formats.read_tbx(glossary_formats.write_tbx(
    {'source_language': 'en', 'target_language': 'pt', 'terms': [{'source': '', 'targets': [],
                                                                    'forbidden': ['tipo assim']}]}))['terms'],
      [{'source': '', 'targets': [], 'forbidden': ['tipo assim'], 'note': ''}])
check('kind by content', glossary_formats.kind(folder / 'acme.tbx'), 'tbx')
try:
    glossary_formats.read_tbx('<tmx/>')
    check('not TBX refused', False, True)
except glossary.GlossaryError:
    check('not TBX refused', True, True)

print('the command line')
code, out, err = run('tm', 'import', str(folder / 'memory.tmx'), '--to', 'es')
check('tm import', (code, out.strip()), (0, f'{folder / "memory.tmx"}: 1 pairs read, 1 new in the memory'))
code, out, err = run('tm', 'import', str(folder / 'timed.tmx'))
check('a subtitle TMX refused', (code, 'it is subtitles' in err), (3, True))
code, out, err = run('tm', 'import', str(folder / 'memory.tmx'), '--from', 'de')
check('no pairs: said', (code, 'no pairs' in err), (3, True))
code, out, err = run('tm', 'info', '--json')
info = json.loads(out)
check('tm info', (code, info['units'], info['imports']), (0, 2, [{'file': 'memory.tmx', 'units': 1}]))
code, out, err = run('tm', 'export', str(folder / 'cli.tmx'), '--to', 'pt')
check('tm export', (code, out.strip().endswith('1 pairs written')), (0, True))
code, out, err = run('tm', 'export', str(folder / 'cli.tmx'))
check('not over a file', code, 3)
code, out, err = run('tm', 'export', str(folder / 'cli.tmx'), '--overwrite', '-q')
check('--overwrite, quiet', (code, out), (0, ''))
code, out, err = run('tm')
check('an action needed', code, 3)
srt = folder / 'ep.srt'
srt.write_text('1\n00:00:01,000 --> 00:00:02,000\nStarfleet needs you.\n', encoding='utf-8')
usfx_glossary = folder / 'pt.csv'
usfx_glossary.write_text('en,pt-br\nStarfleet,Frota Estelar\n', encoding='utf-8')
code, out, err = run('check', str(srt), '--glossary', str(usfx_glossary), '--no-spelling', '--json')
check('check --glossary takes a CSV', code in (0, 1, 2) and 'not a glossary' not in err, True)

print('the panel and opening a TMX memory')
from PySide6.QtWidgets import QStackedWidget, QVBoxLayout, QWidget
from subtitld.interface import left_panel_glossary as panel_module, memory_ui, startscreen, utils
from subtitld.modules.segment import Subtitle
session.CONFIG = {'translation': {'engine_options': {'target_language': 'pt-br', 'show_translations': True}}}
session.SUBTITLE = Subtitle({'segments': [], 'language': 'en-us', 'filepath': str(folder / 'ep2.usfx')})
host = QWidget()
host.setLayout(QVBoxLayout())
host.left_panel_navigation = QWidget()
host.left_panel_navigation.setLayout(QVBoxLayout())
host.left_panel_navigation.layout().addStretch()
host.left_panel_stackedwidgets = QStackedWidget()
host.layout().addWidget(host.left_panel_stackedwidgets)
panel_module.load(host)
panel_module.translate(host)
said = []
memory_ui._say = lambda parent, title, text: said.append(text)
picked = {}



utils.SimpleDialog.exec = lambda dialog: 1
original_value = memory_ui.ImportDialog.value
memory_ui.ImportDialog.value = lambda self: picked.setdefault('value', original_value(self))
tm.clear()
before = tm.stats()['units']
check('offered on open, not opened as subtitles', startscreen.open_files(host, [str(folder / 'memory.tmx')]), False)
check('the languages proposed: the project\'s and its translation', picked['value'], ('en-us', 'pt-br'))
check('imported', (tm.stats()['units'] - before, said[-1]),
      (2, panel_module._('memory.imported_count').format(read=2, new=2)))
panel_module.refresh(host)
check('Remove an import: enabled, the import listed', host.memory_remove_import.isEnabled(), True)
panel_module._imports_menu(host)
actions = host.memory_remove_import.menu().actions()
check('menu', [action.text() for action in actions], ['memory.tmx (2)'])
actions[0].trigger()
check('removed', (tm.stats()['units'], host.memory_said.text()),
      (0, panel_module._('memory.removed').format(count=2)))
said.clear()
check('a subtitle TMX opens as before', startscreen.offer_memory_import is not None and
      not tmx_memory.is_memory(folder / 'timed.tmx'), True)
tm.close()

print()
print('FAILED: ' + ', '.join(fails) if fails else 'All passed.')
sys.exit(1 if fails else 0)
