"""Glossaries (modules.glossary): the file, the user's library, the
project's copies, finding terms (case, whole words, endings, line breaks,
scripts without spaces), what a translation misses or must not use, the
quality check's glossary rule, the project file (USF) and `subtitld check
--glossary`.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import json, os, subprocess, sys, tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
SRC = Path(__file__).resolve().parents[1] / 'src'
sys.path.insert(0, str(SRC))
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import config, glossary, history, session, usf
from subtitld.modules import quality_check as qc
from subtitld.modules.quality_check import presets

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def found(text, *terms, **options):
    entries = [(glossary.clean_term(dict({'source': term, 'targets': ['x']}, **options)), {}) for term in terms]
    return [text[start:end] for start, end, _term, _g in glossary.find_terms(text, entries)]


session.CONFIG = config.Config(Path(_xdg) / 'subtitld.config')
session.CONFIG['quality_check']['enabled'] = True

print('a glossary file')
g = glossary.validate({'name': 'ACME series', 'source_language': 'EN', 'target_language': 'pt_BR',
                       'terms': [{'source': ' Starfleet ', 'targets': 'Frota Estelar'},
                                 {'source': '', 'targets': ['nothing']},
                                 {'forbidden': ['tipo assim']}]})
check('an id from the name', g['id'], 'acme-series')
check('languages made plain', (g['source_language'], g['target_language']), ('en', 'pt-br'))
check('a term with nothing to look for dropped', len(g['terms']), 2)
check('targets a list, spaces trimmed', (g['terms'][0]['source'], g['terms'][0]['targets']), ('Starfleet', ['Frota Estelar']))
check('defaults', (g['terms'][0]['case'], g['terms'][0]['whole_word']), (False, True))
check('each term an id', all(term['id'] for term in g['terms']), True)
try:
    glossary.validate({'format': 'something.else'})
    check('another format refused', False, True)
except glossary.GlossaryError:
    check('another format refused', True, True)
try:
    glossary.validate({'format': glossary.FORMAT, 'format_version': 99})
    check('a newer format refused', False, True)
except glossary.GlossaryError:
    check('a newer format refused', True, True)

print('languages')
check('same', glossary.languages_match('pt-br', 'pt-br'), True)
check('main language serves the country', glossary.languages_match('pt', 'pt-br'), True)
check('and the other way', glossary.languages_match('pt-br', 'pt'), True)
check('another country does not', glossary.languages_match('pt-pt', 'pt-br'), False)
check('any', glossary.languages_match('*', 'fr'), True)

print('finding terms')
check('whole words only', found('Starfleet and Starfleets', 'Starfleet'), ['Starfleet'])
check('any case by default', found('the STARFLEET', 'Starfleet'), ['STARFLEET'])
check('case when asked', found('the starfleet', 'Starfleet', case=True), [])
check('an ending with *', found('two laptops here', 'laptop*'), ['laptops'])
check('words across a line break', found('the Death\nStar', 'Death Star'), ['Death\nStar'])
check('apostrophes either way', found('Rock’n’Roll', "Rock'n'Roll"), ['Rock’n’Roll'])
check('the longer term first', found('New York City', 'New York', 'New York City'), ['New York City'])
check('Chinese found within the text', found('我们去北京吧', '北京'), ['北京'])
check('not part of a word unless asked', found('preorder', 'order'), [])
check('part of a word when asked', found('preorder', 'order', whole_word=False), ['order'])
check('regex characters are text', found('a (b) c', '(b)'), ['(b)'])

print('what a translation misses or must not use')
terms = [(term, g) for term in g['terms']]
missing = glossary.check('Starfleet is here.', 'A Frota está aqui.', terms)
check('missing', [(f['kind'], f['source']) for f in missing], [('missing', 'Starfleet')])
check('used', glossary.check('Starfleet is here.', 'A frota estelar está aqui.', terms), [])
check('nothing written yet, nothing missing', glossary.check('Starfleet', '', terms), [])
forbidden = glossary.check('Like, okay.', 'Tipo assim, ok.', terms)
check('a forbidden word, whatever the original', [(f['kind'], f['word']) for f in forbidden], [('forbidden', 'Tipo assim')])
paired = [(glossary.clean_term({'source': 'laptop*', 'targets': ['notebook*'], 'forbidden': ['laptop*']}), g)]
check('forbidden for its term only when the term is there',
      [f['kind'] for f in glossary.check('A laptop.', 'Um laptop.', paired)], ['missing', 'forbidden'])
check('not when it is not', glossary.check('A computer.', 'Um laptop.', paired), [])
check('an ending in the target', glossary.check('Two laptops.', 'Dois notebooks.', paired), [])

print('the library')
gid = glossary.create('Client X', 'en', 'pt-br', client='X')
check('created', gid, 'client-x')
check('in the folder', (glossary.folder() / 'client-x.json').is_file(), True)
check('a second of the same name gets its own id', glossary.create('Client X', 'en', 'fr') != gid, True)
mine = glossary.get(gid)
glossary.set_term(mine, {'source': 'Starfleet', 'targets': ['Frota Estelar']})
saved = glossary.save(mine)
check('saved as a new version', saved['version'], 2)
check('read back', glossary.library(reload=True)[gid]['terms'][0]['targets'], ['Frota Estelar'])
term_id = saved['terms'][0]['id']
glossary.set_term(saved, {'id': term_id, 'source': 'Starfleet', 'targets': ['Frota']})
check('a term changed by its id', [t['targets'] for t in saved['terms']], [['Frota']])
glossary.remove_term(saved, term_id)
check('removed', saved['terms'], [])
exported = Path(_xdg) / 'x.json'
glossary.export(glossary.get(gid), exported)
glossary.delete(gid)
check('deleted', gid in glossary.library(), False)
check('imported back', glossary.import_file(exported), gid)

print('the project')
session.SUBTITLE.reset()
session.SUBTITLE.language = 'en-us'
session.VIDEO = {'framerate': 24, 'shot_changes': [], 'width': 1920, 'height': 1080}
session.SUBTITLE.segments = [{'start': 0.0, 'end': 2.0, 'text': 'Starfleet, take off.',
                              'translations': {'pt-br': 'Frota, decolar.'}},
                             {'start': 3.0, 'end': 5.0, 'text': 'Hello.', 'translations': {'pt-br': 'Olá.'}}]
session.document_loaded()
history.history_clear()
check('attached', glossary.attach(gid), True)
check('not twice', glossary.attach(gid), False)
check('used', [item['id'] for item in glossary.project_glossaries()], [gid])
check('its terms for the pair', len(glossary.entries_for('en-us', 'pt-br')), 1)
check('none for another pair', glossary.entries_for('en-us', 'fr'), [])
copy_ = glossary.get(gid)
glossary.set_term(copy_, {'source': 'take off', 'targets': ['decolar']})
glossary.save(copy_)
check('saving the library updates the project copy', len(glossary.project_glossaries()[0]['terms']), 2)

print('the quality check')
session.CONFIG.setdefault('translation', {})['engine_options'] = {'show_translations': True, 'target_language': 'pt-br'}
presets.choose(None, 'netflix.en')
presets.choose('pt-br', 'netflix.pt-br' if presets.get('netflix.pt-br') else 'subtitld.classic')
issues = [i for i in qc.issues_for(session.SUBTITLE.segments[0]) if i.rule == 'glossary']
check('a missing term found', [(i.code, i.track, i.values['term']) for i in issues],
      [('glossary_missing', 'pt-br', 'Starfleet')])
check('a warning', issues[0].severity, qc.WARNING)
check('no fix offered', qc.fix_for(issues[0], qc.context()), None)
check('said so', 'Frota Estelar' in qc.message(issues[0]), True)
check('the subtitle without terms passes', [i for i in qc.issues_for(session.SUBTITLE.segments[1]) if i.rule == 'glossary'], [])
check('every built-in preset has the rule', all('glossary' in p['rules'] for p in presets.builtins().values()), True)
glossary.detach(gid)
check('detached: nothing found', [i for i in qc.issues_for(session.SUBTITLE.segments[0]) if i.rule == 'glossary'], [])
glossary.attach(gid)

print('kept in the USFX')
written = usf.USFWriter().write(session.SUBTITLE.segments, language='en', glossaries=session.SUBTITLE.glossaries)
check('written', 'subtitldcc:glossaries' in written, True)
reader = usf.USFReader()
reader.read(written.encode('utf-8'))
check('read back', [(item['id'], len(item['terms'])) for item in reader.glossaries], [(gid, 2)])
older = json.loads(json.dumps(reader.glossaries))
older[0]['version'] = 1
older[0]['terms'] = older[0]['terms'][:1]
adopted, newer = glossary.adopt(older)
check('the library\'s newer copy taken', (newer, len(adopted[0]['terms'])), (True, 2))
stranger = [dict(older[0], id='from-someone', version=9)]
check('one not in the library kept as it is', glossary.adopt(stranger)[0][0]['id'], 'from-someone')
check('no glossaries written when none', 'glossaries' in usf.USFWriter().write(session.SUBTITLE.segments, language='en'),
      False)

print('subtitld check --glossary')
work = Path(tempfile.mkdtemp(prefix='subtitld-glossary-'))
env = dict(os.environ, PYTHONPATH=str(SRC), QT_QPA_PLATFORM='offscreen', LANGUAGE='en_US', LC_ALL='C')
for key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    env[key] = str(work / key.lower())
project_file = work / 'p.usfx'
subprocess.run([sys.executable, '-c', f'''
from subtitld.modules import session, file_io
session.SUBTITLE.segments = [{{'start': 1.0, 'end': 3.0, 'text': 'Starfleet, take off.',
                              'translations': {{'pt-br': 'Frota, decolar.'}}}}]
session.SUBTITLE.language = 'en-us'
file_io.save_file({str(project_file)!r}, 'USFX')
'''], env=env, check=True, capture_output=True)
glossary_file = work / 'acme.json'
glossary_file.write_text(json.dumps({'format': glossary.FORMAT, 'id': 'acme', 'source_language': 'en',
                                     'target_language': 'pt-br',
                                     'terms': [{'source': 'Starfleet', 'targets': ['Frota Estelar']}]}))


def run(*args):
    done = subprocess.run([sys.executable, '-m', 'subtitld', *map(str, args)], env=env, capture_output=True,
                          text=True, timeout=300)
    return done.returncode, done.stdout, done.stderr


code, out, err = run('check', project_file, '--translation', 'pt-br', '--glossary', glossary_file, '--no-spelling',
                     '--json')
report = json.loads(out)
rules = [issue['rule'] for issue in report['files'][0]['issues']] if 'files' in report else \
    [issue['rule'] for issue in report[0]['issues']] if isinstance(report, list) else []
check('the glossary rule ran', 'glossary' in rules, True)
code, out, err = run('check', project_file, '--glossary', glossary_file, '--no-spelling')
check('without --translation: a note', 'give --translation' in out, True)
code, out, err = run('check', project_file, '--glossary', work / 'missing.json')
check('a missing file refused', (code != 0, 'missing.json' in err), (True, True))
(work / 'bad.json').write_text('{nope')
code, out, err = run('check', project_file, '--glossary', work / 'bad.json')
check('a broken file refused', 'not a glossary' in err, True)

print()
print('FAILED: ' + ', '.join(fails) if fails else 'All passed.')
sys.exit(1 if fails else 0)
