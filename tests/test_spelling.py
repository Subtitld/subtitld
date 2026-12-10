"""modules.spelling: words found as the text reads (tags and override codes
are not words), a language's dictionary found and read by the vendored
spylls, misspellings and suggestions answered from the worker thread, the
user's own words kept per language, a dictionary downloaded with its
licence, and the quality check's spelling issue.

A tiny Hunspell dictionary written here stands in for a real one, so the
suite needs neither the system's dictionaries nor the network.

Standalone, like the other suites here; puts this checkout's src/ on the path.
"""
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from subtitld.modules import config, quality_check, session, spelling

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def settle(seconds=10):
    """Waits for the worker to have nothing left to do."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        with spelling._lock:
            if not spelling._urgent and not spelling._background and not spelling._downloading:
                break
        time.sleep(.02)
    time.sleep(.1)


AFF = '''SET UTF-8
TRY esianrtolcdugmphbyfvkwzESIANRTOLCDUGMPHBYFVKWZ'
WORDCHARS '
SFX S Y 1
SFX S 0 s .
'''
DIC = '''6
house/S
cat/S
hello
world
Subtitld
it's
'''

root = Path(tempfile.mkdtemp())
system = root / 'system'
system.mkdir()
(system / 'xx_YY.aff').write_text(AFF, encoding='utf-8')
(system / 'xx_YY.dic').write_text(DIC, encoding='utf-8')
# A dictionary for the language alone, found for the language's other countries.
(system / 'zz_AA.aff').write_text(AFF, encoding='utf-8')
(system / 'zz_AA.dic').write_text(DIC, encoding='utf-8')
spelling.SYSTEM_FOLDERS = [system]
spelling.DOWNLOADS = root / 'downloads'
spelling.PERSONAL = root / 'personal'

print('words')
check('plain', [w for _s, _e, w in spelling.words('Hello, world!')], ['Hello', 'world'])
text = '{\\an8}<i>Hello</i> wo<b>rld</b>'
found = spelling.words(text)
check('tags are not words', [w for _s, _e, w in found], ['Hello', 'world'])
check('offsets in the text itself', [text[s:e] for s, e, _w in found], ['Hello', 'wo<b>rld'])
check('apostrophes and hyphens inside a word', [w for _s, _e, w in spelling.words("it's l’homme well-known 'quoted' -dash-")],
      ["it's", 'l’homme', 'well-known', 'quoted', 'dash'])
check('digits and addresses left out', spelling.words('2nd mp3 www.example.com me@example.com a/b #tag'), [])
check('marks belong to the word', [w for _s, _e, w in spelling.words('नमस्ते दुनिया')], ['नमस्ते', 'दुनिया'])
check('lines', [w for _s, _e, w in spelling.words('one\ntwo')], ['one', 'two'])
check('no text', spelling.words(''), [])

print('where dictionaries come from')
check('pt-br downloads pt', spelling.remote_name('pt-br'), 'pt')
check('pt-pt downloads pt-PT', spelling.remote_name('pt_PT'), 'pt-PT')
check('en-us downloads en', spelling.remote_name('en-us'), 'en')
check('en-ie downloads en-GB', spelling.remote_name('en-ie'), 'en-GB')
check('en-au downloads en-AU', spelling.remote_name('en-au'), 'en-AU')
check('es-mx downloads es-MX', spelling.remote_name('es-mx'), 'es-MX')
check('de-de downloads de', spelling.remote_name('de-de'), 'de')
check('fr-ca downloads fr', spelling.remote_name('fr-ca'), 'fr')
check('nb-no downloads nb', spelling.remote_name('nb-no'), 'nb')
check('ja-jp has none', spelling.remote_name('ja-jp'), '')
check('every download is in the catalog', all(spelling.remote_name(code) in spelling.CATALOG
                                              for code in session.LANGUAGE_DICT_LIST.values() if spelling.remote_name(code)), True)
check('system dictionary by its Hunspell name', spelling.dictionary_files('xx-yy'), (system / 'xx_YY.aff', system / 'xx_YY.dic'))
check('another country of the language', spelling.dictionary_files('zz-bb'), (system / 'zz_AA.aff', system / 'zz_AA.dic'))
check('none', spelling.dictionary_files('qq-qq'), None)
check('status: available', spelling.status('xx-yy'), spelling.AVAILABLE)
check('status: downloadable', spelling.status('pt-br'), spelling.DOWNLOADABLE)
check('status: unsupported', spelling.status('ja-jp'), spelling.UNSUPPORTED)

print('checking')
told = []
spelling.listen(told.append)
check('not known before the dictionary loads', spelling.known('xx-yy', 'houses'), None)
settle()
check('status: ready', spelling.status('xx-yy'), spelling.READY)
check('told', 'xx-yy' in told, True)
line = 'Hello wrld, the houses and cats'
spelling.misspelled('xx-yy', line)
settle()
check('misspelled', [w for _s, _e, w in spelling.misspelled('xx-yy', line)], ['wrld', 'the', 'and'])
check('a suffix', spelling.known('xx-yy', 'cats'), True)
spelling.known('xx-yy', 'House')
spelling.known('xx-yy', 'subtitld')
spelling.known('xx-yy', 'SUBTITLD')
spelling.known('xx-yy', 'it’s')
settle()
check('capitalised at a sentence start', spelling.known('xx-yy', 'House'), True)
check('a name lowercased is wrong', spelling.known('xx-yy', 'subtitld'), False)
check('a name in capitals is right', spelling.known('xx-yy', 'SUBTITLD'), True)
check('a curly apostrophe reads as a straight one', spelling.known('xx-yy', 'it’s'), True)
check('suggestions are looked for', spelling.suggestions('xx-yy', 'wrld'), None)
settle()
check('suggestions', 'world' in (spelling.suggestions('xx-yy', 'wrld') or []), True)
check('no dictionary, no answer', spelling.known('qq-qq', 'anything'), None)
check('no dictionary, no suggestions', spelling.suggestions('qq-qq', 'anything'), [])

start = time.monotonic()
for _ in range(200):
    spelling.misspelled('xx-yy', line)
check('answers from the cache are quick', time.monotonic() - start < .5, True)

print("the user's words")
spelling.add_word('xx-yy', 'wrld')
check('added', spelling.known('xx-yy', 'wrld'), True)
check('kept in a file a language', (spelling.PERSONAL / 'xx-yy.txt').read_text(encoding='utf-8'), 'wrld\n')
check('a lowercase word in any case', spelling.known('xx-yy', 'WRLD'), True)
spelling.add_word('xx-yy', 'Joaquim')
check('a name as written', spelling.known('xx-yy', 'Joaquim'), True)
check('a name in capitals', spelling.known('xx-yy', 'JOAQUIM'), True)
spelling.known('xx-yy', 'joaquim')
settle()
check('a name lowercased is not the name', spelling.known('xx-yy', 'joaquim'), False)
check('not another language', spelling.known('zz-aa', 'wrld'), None)
spelling._personal.clear()
check('read back', spelling.personal_words('xx-yy'), ['Joaquim', 'wrld'])
spelling.remove_word('xx-yy', 'wrld')
check('removed', spelling.personal_words('xx-yy'), ['Joaquim'])
spelling.ignore('xx-yy', 'thee')
check('ignored', spelling.known('xx-yy', 'thee'), True)

print('loaded at most MAX_LOADED')
for code in ('zz-aa', 'zz-bb', 'zz-cc', 'zz-dd'):
    spelling.known(code, 'house')
settle()
check('the oldest let go', len(spelling._spellers) <= spelling.MAX_LOADED and 'xx-yy' not in spelling._spellers, True)

print('download')
remote = root / 'remote'
(remote / 'ww').mkdir(parents=True)
(remote / 'ww' / 'index.aff').write_text(AFF, encoding='utf-8')
(remote / 'ww' / 'index.dic').write_text(DIC, encoding='utf-8')
(remote / 'ww' / 'license').write_text('MIT', encoding='utf-8')
spelling.WOOORM_URL = remote.as_uri() + '/{name}/{file}'
spelling.CATALOG['ww'] = (len(AFF) + len(DIC), 'MIT')
check('status: downloadable', spelling.status('ww-qq'), spelling.DOWNLOADABLE)
check('size and licence', spelling.download_size('ww-qq'), (len(AFF) + len(DIC), 'MIT'))
told.clear()
spelling.download_async('ww-qq')
settle()
check('told', 'ww-qq' in told, True)
check('no error', spelling.download_error('ww-qq'), '')
check('with its licence', (spelling.DOWNLOADS / 'ww' / 'license').read_text(encoding='utf-8'), 'MIT')
check('no partial folder left', (spelling.DOWNLOADS / 'ww.part').exists(), False)
check('found', spelling.dictionary_files('ww-qq'), (spelling.DOWNLOADS / 'ww' / 'index.aff', spelling.DOWNLOADS / 'ww' / 'index.dic'))
spelling.known('ww-qq', 'helo')
settle()
check('checks with it', spelling.known('ww-qq', 'helo'), False)
spelling.CATALOG['yy'] = (1, 'MIT')
spelling.download_async('yy-yy')
settle()
check('a failed download says why', bool(spelling.download_error('yy-yy')), True)
check('and is downloadable still', spelling.status('yy-yy'), spelling.DOWNLOADABLE)

print('quality check')
session.CONFIG = config.Config(filepath=root / 'subtitld.config')
check('on by default', spelling.enabled(), True)
session.SUBTITLE.language = 'xx-yy'
subtitle = {'start': 0.0, 'end': 3.0, 'text': '<i>Hello</i> wrold'}
quality_check.issues_for(subtitle)
settle()
found = [issue for issue in quality_check.issues_for(subtitle) if issue.code == 'spelling']
check('flagged', bool(found), True)
check('the issue names the word', any('wrold' in issue.values['words'] for issue in found), True)
check('tags are not misspellings', any('i>' in issue.values['words'] for issue in found), False)
quality_check.presets.set_rule(None, 'spelling', False)
check('can be turned off', any(issue.code == 'spelling' for issue in quality_check.issues_for(subtitle)), False)
session.CONFIG['spelling']['enabled'] = False
check('typing check off', spelling.enabled(), False)
check('worker is one thread', sum(t.name == 'spelling' for t in threading.enumerate()), 1)

print()
print('FAILED: ' + ', '.join(fails) if fails else 'ALL PASS')
sys.exit(1 if fails else 0)
