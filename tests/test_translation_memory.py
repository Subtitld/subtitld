"""The translation memory (modules.translation_memory): units added and
counted, the same pair kept once, exact, context, case and fuzzy matches,
the threshold, languages by their main part, the project's own units
first, differences marked, what a project puts in (approved only, machine
translations left out), filling exact matches, removing a project, an
import or everything, and the search without FTS5 trigram.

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
from subtitld.modules import review, session
from subtitld.modules import translation_memory as tm
from subtitld.modules.segment import Subtitle

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


session.CONFIG = {}

print('text')
check('plain words on one line', tm.normal('<i>Hello</i>\nthere,   you.'), 'Hello there, you.')
check('same: 100', tm.score('Hello there.', 'Hello there.'), 100)
check('case: 99', tm.score('hello there.', 'Hello there.'), 99)
check('alike: high', 80 <= tm.score('Where are you going tonight?', 'Where are you going today?') < 99, True)
check('unlike: low', tm.score('Where are you going tonight?', 'The ship has landed.') < 50, True)
check('differences marked', [w for w, differs in tm.differences('I love dogs.', 'I love cats.') if differs], ['cats'])

print('adding')
added = tm.add([
    {'source': 'Hello there.', 'target': 'Olá.', 'source_lang': 'en-us', 'target_lang': 'pt-br', 'project': 'ep1'},
    {'source': 'Where are you going today?', 'target': 'Aonde você vai hoje?', 'source_lang': 'en-us',
     'target_lang': 'pt-br', 'project': 'ep1', 'previous': 'Hello there.'},
    {'source': 'Hello\nthere.', 'target': 'Oi.', 'source_lang': 'en-us', 'target_lang': 'pt-br', 'project': 'ep2'},
    {'source': 'Hello there.', 'target': 'Bonjour.', 'source_lang': 'en', 'target_lang': 'fr', 'project': 'ep1'},
    {'source': '', 'target': 'nothing', 'source_lang': 'en', 'target_lang': 'fr'},
])
check('four new, an empty one left out', added, 4)
check('the same pair again: not new', tm.add([{'source': 'Hello there.', 'target': 'Olá.', 'source_lang': 'en-us',
                                               'target_lang': 'pt-br', 'project': 'ep1'}]), 0)
check('counted', tm.stats()['units'], 4)
check('the pairs', sorted(tm.stats()['pairs']), [('en', 'fr', 1), ('en-us', 'pt-br', 3)])
check('the file in user data', tm.path().is_file(), True)
check('trigram search here', tm.has_trigram(), True)

print('matching')
found = tm.matches('Hello there.', 'en-us', 'pt-br')
check('both translations of the same original', sorted(m['target'] for m in found), ['Oi.', 'Olá.'])
check('both 100', [m['score'] for m in found], [100, 100])
found = tm.matches('Hello there.', 'en-us', 'pt-br', project='ep2')
check('the project\'s own first', found[0]['target'], 'Oi.')
found = tm.matches('Where are you going today?', 'en-us', 'pt-br', previous='Hello there.')
check('context: 101', (found[0]['score'], found[0]['target']), (101, 'Aonde você vai hoje?'))
found = tm.matches('Where are you going tonight?', 'en-us', 'pt-br')
check('fuzzy', (len(found), 70 <= found[0]['score'] < 99), (1, True))
check('its differences', [w for w, differs in found[0]['differences'] if differs], ['today'])
check('below the threshold: none', tm.matches('Where are you going tonight?', 'en-us', 'pt-br', threshold=99), [])
check('another country, same language', tm.matches('Hello there.', 'en-gb', 'pt')[0]['score'], 100)
check('another pair: none', tm.matches('Hello there.', 'en-us', 'de'), [])
check('nothing to look for', tm.matches('  ', 'en', 'pt-br'), [])
check('best exact', tm.best_exact('Hello there.', 'en-us', 'pt-br')['score'], 100)
check('a case difference is not exact', tm.best_exact('hello there.', 'en-us', 'pt-br'), None)
session.CONFIG['translation_memory'] = {'threshold': 95}
check('the setting\'s threshold', tm.matches('Where are you going tonight?', 'en-us', 'pt-br'), [])
session.CONFIG['translation_memory'] = {}

print('a project')
session.SUBTITLE = Subtitle({'segments': [
    {'id': 'a1', 'start': 1.0, 'end': 2.0, 'text': 'Good morning.', 'translations': {'pt-br': 'Bom dia.', 'fr': 'Bonjour.'}},
    {'id': 'a2', 'start': 3.0, 'end': 4.0, 'text': 'Good night.', 'translations': {'pt-br': 'Boa noite.'}},
    {'id': 'a3', 'start': 5.0, 'end': 6.0, 'text': 'See you.', 'translations': {'pt-br': 'Até mais.'}},
    {'id': 'm1', 'start': 5.5, 'end': 5.5, 'text': 'A mark', 'kind': 'mark', 'translations': {'pt-br': 'Marca'}},
], 'language': 'en-us', 'filepath': '/tmp/ep3.usfx'})
check('its name', tm.project_name(), 'ep3')
units = tm.project_units(session.SUBTITLE.segments, 'en-us', 'ep3')
check('no review states: every pair, marks left out', len(units), 4)
check('the subtitle before kept', units[2]['previous'], 'Good morning.')
session.CONFIG['review'] = {'author_name': 'Ana'}
review.set_state(session.SUBTITLE.segments[0], review.APPROVED, 'pt-br')
units = tm.project_units(session.SUBTITLE.segments, 'en-us', 'ep3')
check('review used: approved only', [(u['source'], u['target_lang']) for u in units], [('Good morning.', 'pt-br')])
check('or all, when the setting says', len(tm.project_units(session.SUBTITLE.segments, 'en-us', 'ep3',
                                                            approved_only=False)), 4)
session.SUBTITLE.segments[0]['review'] = {}
tm.mark_machine(session.SUBTITLE.segments[1], 'pt-br', 'Boa noite.')
units = tm.project_units(session.SUBTITLE.segments, 'en-us', 'ep3')
check('a machine translation no one changed left out', 'Boa noite.' in [u['target'] for u in units], False)
session.SUBTITLE.segments[1]['translations']['pt-br'] = 'Boa noite!'
units = tm.project_units(session.SUBTITLE.segments, 'en-us', 'ep3')
check('changed: in', 'Boa noite!' in [u['target'] for u in units], True)
check('added', tm.add_project(), 4)
check('counted for the project', tm.project_count('ep3'), 4)

print('filling exact matches')
segments = [{'id': 'b1', 'start': 1.0, 'end': 2.0, 'text': 'Good morning.'},
            {'id': 'b2', 'start': 3.0, 'end': 4.0, 'text': 'Something new.'},
            {'id': 'b3', 'start': 5.0, 'end': 6.0, 'text': 'See you.', 'translations': {'pt-br': 'Tchau.'}}]
filled = tm.fill_exact(segments, 'en-us', 'pt-br', fit=lambda text: text.upper())
check('only the empty ones with a match', [cue['id'] for cue in filled], ['b1'])
check('fitted', segments[0]['translations']['pt-br'], 'BOM DIA.')
check('a written one kept', segments[2]['translations']['pt-br'], 'Tchau.')

print('removing')
tm.add([{'source': 'Imported line.', 'target': 'Linha importada.', 'source_lang': 'en', 'target_lang': 'pt-br'}],
       origin=tm.TMX, batch='client.tmx')
check('an import listed', tm.stats()['imports'], [('client.tmx', 1)])
check('the import removed', tm.remove_batch('client.tmx'), 1)
check('a project removed', tm.remove_project('ep3'), 4)
check('exported units', len(tm.units()), 4)
check('exported for a pair', len(tm.units('en', 'fr')), 1)
revision = tm.revision()
check('everything removed', tm.clear(), 4)
check('revision moved', tm.revision() != revision, True)

print('without trigram')
tm._trigram = False
tm.add([{'source': 'The quick brown fox jumps.', 'target': 'A raposa marrom pula.', 'source_lang': 'en',
         'target_lang': 'pt'}])
check('found by words', tm.matches('The quick brown fox jumped.', 'en', 'pt')[0]['target'], 'A raposa marrom pula.')
tm.close()

print()
print('FAILED: ' + ', '.join(fails) if fails else 'All passed.')
sys.exit(1 if fails else 0)
