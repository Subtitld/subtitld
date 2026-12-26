"""Spell checking, with Hunspell's dictionaries (SPELLCHECK_PLAN.md).

A word is checked as the text reads: formatting tags and override codes are
not words (modules.markup). Dictionaries are the system's Hunspell ones where
there are any, or ones the user downloads from wooorm/dictionaries; they are
read by spylls, a pure-Python Hunspell (subtitld.spylls).

Loading a dictionary takes seconds and a suggestion list up to a few, so the
dictionaries live on one worker thread. The rest of Subtitld asks this module
from the GUI thread and gets what is known already (`known`, `misspelled`,
`suggestions`); what is not is queued for the worker, and the listeners are
told (from the worker's thread) when there are new answers for a language.
"""

import collections
import os
import pathlib
import sys
import threading
import time
import unicodedata
import urllib.request

from subtitld.modules import gui_gc, markup, net, session

# wooorm/dictionaries, as of this commit: the dictionary a language is
# downloaded from, its size (.aff and .dic) in bytes and its licence.
WOOORM_COMMIT = '8cfea406b505e4d7df52d5a19bce525df98c54ab'
WOOORM_URL = 'https://raw.githubusercontent.com/wooorm/dictionaries/' + WOOORM_COMMIT + '/dictionaries/{name}/{file}'
CATALOG = {
    'bg': (1624431, 'GPL-2.0 OR LGPL-2.1 OR MPL-1.1'),
    'br': (3981514, 'GPL-2.0 OR LGPL-2.1 OR MPL-1.1'),
    'ca': (2926530, 'GPL-2.0 OR LGPL-2.1'),
    'ca-valencia': (2931226, 'GPL-2.0 OR LGPL-2.1'),
    'cs': (3760848, 'GPL-2.0'),
    'cy': (896140, 'LGPL-3.0'),
    'da': (3800884, 'GPL-2.0 OR LGPL-2.1 OR MPL-1.1'),
    'de': (1137393, 'GPL-2.0 OR GPL-3.0'),
    'de-AT': (1141021, 'GPL-2.0 OR GPL-3.0'),
    'de-CH': (1138909, 'GPL-2.0 OR GPL-3.0'),
    'el': (19442025, 'GPL-2.0 OR LGPL-2.1 OR MPL-1.1'),
    'el-polyton': (16687833, 'GPL-3.0'),
    'en': (554848, 'MIT AND BSD'),
    'en-AU': (557422, 'MIT AND BSD'),
    'en-CA': (554669, 'MIT AND BSD'),
    'en-GB': (555192, 'MIT AND BSD'),
    'en-ZA': (632249, 'LGPL-2.1'),
    'eo': (398459, 'GPL-2.0'),
    'es': (873337, 'GPL-3.0 OR LGPL-3.0 OR MPL-1.1'),
    'es-AR': (867495, 'GPL-3.0 OR LGPL-3.0 OR MPL-1.1'),
    'es-BO': (853417, 'GPL-3.0 OR LGPL-3.0 OR MPL-1.1'),
    'es-CL': (856042, 'GPL-3.0 OR LGPL-3.0 OR MPL-1.1'),
    'es-CO': (900318, 'GPL-3.0 OR LGPL-3.0 OR MPL-1.1'),
    'es-CR': (851467, 'GPL-3.0 OR LGPL-3.0 OR MPL-1.1'),
    'es-CU': (853378, 'GPL-3.0 OR LGPL-3.0 OR MPL-1.1'),
    'es-DO': (850171, 'GPL-3.0 OR LGPL-3.0 OR MPL-1.1'),
    'es-EC': (852058, 'GPL-3.0 OR LGPL-3.0 OR MPL-1.1'),
    'es-GT': (851096, 'GPL-3.0 OR LGPL-3.0 OR MPL-1.1'),
    'es-HN': (853102, 'GPL-3.0 OR LGPL-3.0 OR MPL-1.1'),
    'es-MX': (872058, 'GPL-3.0 OR LGPL-3.0 OR MPL-1.1'),
    'es-NI': (852018, 'GPL-3.0 OR LGPL-3.0 OR MPL-1.1'),
    'es-PA': (850754, 'GPL-3.0 OR LGPL-3.0 OR MPL-1.1'),
    'es-PE': (863780, 'GPL-3.0 OR LGPL-3.0 OR MPL-1.1'),
    'es-PH': (958086, 'GPL-3.0 OR LGPL-3.0 OR MPL-1.1'),
    'es-PR': (850293, 'GPL-3.0 OR LGPL-3.0 OR MPL-1.1'),
    'es-PY': (850885, 'GPL-3.0 OR LGPL-3.0 OR MPL-1.1'),
    'es-SV': (851458, 'GPL-3.0 OR LGPL-3.0 OR MPL-1.1'),
    'es-US': (855897, 'GPL-3.0 OR LGPL-3.0 OR MPL-1.1'),
    'es-UY': (853010, 'GPL-3.0 OR LGPL-3.0 OR MPL-1.1'),
    'es-VE': (852783, 'GPL-3.0 OR LGPL-3.0 OR MPL-1.1'),
    'et': (4697457, 'LGPL-2.1'),
    'eu': (5032811, 'GPL-2.0'),
    'fa': (2581430, 'Apache-2.0'),
    'fo': (1886312, 'GPL-2.0 OR LGPL-2.1 OR MPL-1.1'),
    'fr': (1429003, 'MPL-2.0'),
    'fur': (402558, 'GPL-2.0'),
    'fy': (10632581, 'GPL-3.0'),
    'ga': (1602866, 'GPL-2.0'),
    'gd': (2372657, 'GPL-3.0'),
    'gl': (9796316, 'GPL-3.0'),
    'he': (5766994, 'AGPL-3.0'),
    'hr': (828688, 'LGPL-2.1 OR SISSL'),
    'hu': (3961688, 'GPL-2.0 OR LGPL-2.1 OR MPL-1.1'),
    'hy': (2236399, 'GPL-2.0 OR LGPL-2.1 OR MPL-1.1'),
    'hyw': (2165166, 'GPL-2.0 OR LGPL-2.1 OR MPL-1.1'),
    'ia': (747506, 'GPL-3.0'),
    'ie': (258603, 'Apache-2.0'),
    'is': (2763872, 'CC-BY-SA-3.0'),
    'it': (1365774, 'GPL-3.0'),
    'ka': (3948156, 'MIT'),
    'ko': (13958943, 'GPL-2.0 OR LGPL-2.1 OR MPL-1.1'),
    'la': (2152063, 'GPL-2.0'),
    'lb': (3783157, 'EUPL-1.1'),
    'lt': (1280898, 'BSD-3-Clause'),
    'ltg': (344455, 'LGPL-2.1'),
    'lv': (1975306, 'LGPL-2.1'),
    'mk': (2461397, 'GPL-3.0'),
    'mn': (17907872, 'LPPL-1.3c'),
    'nb': (5367105, 'GPL-2.0'),
    'nds': (115859, 'GPL-3.0'),
    'ne': (946122, 'LGPL-2.1'),
    'nl': (2535898, 'BSD-3-Clause OR CC-BY-3.0'),
    'nn': (3352250, 'GPL-2.0'),
    'oc': (2786638, 'GPL-2.0'),
    'pl': (4952403, 'GPL-3.0 OR LGPL-3.0 OR MPL-2.0'),
    'pt': (5457481, 'LGPL-3.0 OR MPL-2.0'),
    'pt-PT': (1570417, 'GPL-2.0 OR LGPL-2.1 OR MPL-1.1'),
    'ro': (2257434, 'GPL-2.0 OR LGPL-2.1 OR MPL-1.1'),
    'ru': (3544427, 'BSD-3-Clause'),
    'rw': (38204509, 'GPL-3.0'),
    'sk': (3601445, 'GPL-2.0 OR LGPL-2.1 OR MPL-1.1'),
    'sl': (3099502, 'GPL-3.0 OR LGPL-2.1'),
    'sr': (4449266, 'GPL-2.0 OR LGPL-2.1 OR MPL-1.1 OR CC-BY-SA-3.0'),
    'sr-Latn': (2490531, 'GPL-2.0 OR LGPL-2.1 OR MPL-1.1 OR CC-BY-SA-3.0'),
    'sv': (2362780, 'LGPL-3.0'),
    'sv-FI': (2357945, 'LGPL-3.0'),
    'tk': (1153954, 'Apache-2.0'),
    'tlh': (96218, 'Apache-2.0'),
    'tlh-Latn': (46484, 'Apache-2.0'),
    'tr': (9358006, 'MIT'),
    'uk': (8696386, 'GPL-3.0'),
    'vi': (40939, 'GPL-2.0'),
}
# wooorm's 'pt' is Brazil's, its 'en' the United States'; the other
# Englishes go by Britain's spelling.
_REMOTE = {'pt-br': 'pt', 'en-us': 'en'}
_ENGLISH_US = ('us', 'ph')

# Downloaded dictionaries, one folder each ('pt/index.aff'); a pair named as
# Hunspell names it ('pt_BR.aff') put there by hand is found too.
DOWNLOADS = session.PATH_SUBTITLD_USER_DATA / 'dictionaries'
# The words the user added, a file a language ('pt-br.txt').
PERSONAL = session.PATH_SUBTITLD_USER_CONFIG / 'spelling'
# Where systems keep Hunspell's dictionaries.
SYSTEM_FOLDERS = [pathlib.Path(folder) for folder in (
    '/usr/share/hunspell', '/usr/share/myspell', '/usr/share/myspell/dicts', '/usr/local/share/hunspell',
    # A Flatpak that may see the host's files.
    '/run/host/usr/share/hunspell',
    # Haiku.
    '/boot/system/data/hunspell', '/boot/system/non-packaged/data/hunspell', '/boot/home/config/non-packaged/data/hunspell')]
if sys.platform == 'darwin':
    SYSTEM_FOLDERS += [session.PATH_HOME / 'Library' / 'Spelling', pathlib.Path('/Library/Spelling')]

# A language's state, as status() says it.
READY, LOADING, AVAILABLE, DOWNLOADABLE, DOWNLOADING, UNSUPPORTED, FAILED = (
    'ready', 'loading', 'available', 'downloadable', 'downloading', 'unsupported', 'failed')

# Dictionaries kept loaded at once: the original's and the translation's,
# and one more while the language changes. Some take hundreds of MB.
MAX_LOADED = 3
SUGGESTIONS = 8
_APOSTROPHES = "'’ʼ"
_JOINERS = _APOSTROPHES + '-‐‌‍'


def normal_language(language):
    """'pt-br' for 'pt_BR', 'PT-br'…"""
    return str(language or '').strip().lower().replace('_', '-')


def remote_name(language):
    """The wooorm/dictionaries dictionary for `language`, or '' when there is none."""
    language = normal_language(language)
    if language in _REMOTE:
        return _REMOTE[language]
    primary, _, country = language.partition('-')
    if primary == 'en':
        return 'en' if country in _ENGLISH_US else f'en-{country.upper()}' if f'en-{country.upper()}' in CATALOG else 'en-GB'
    for name in (f'{primary}-{country.upper()}', primary):
        if name in CATALOG:
            return name
    return ''


def _is_letter(char):
    return unicodedata.category(char)[0] in 'LM'


def words(text):
    """(start, end, word) for each word in `text`, where `start` and `end`
    are where it is in `text` itself. Tags and override codes are not
    words, nor part of one; a word written with a digit, or part of an
    address ('www.example.com', 'name@example.com', 'a/b'), is left out."""
    text = text or ''
    ranges = markup.tag_ranges(text) if '<' in text or '{' in text else []
    chars, offsets, position = [], [], 0
    for start, end in ranges + [(len(text), len(text))]:
        for index in range(position, start):
            chars.append(text[index])
            offsets.append(index)
        position = end
    found, index, count = [], 0, len(chars)
    while index < count:
        if not _is_letter(chars[index]):
            index += 1
            continue
        start = index
        while index < count and (_is_letter(chars[index]) or (
                chars[index] in _JOINERS and index + 1 < count and _is_letter(chars[index + 1]) and index > start)):
            index += 1
        before = chars[start - 1] if start else ''
        after = chars[index] if index < count else ''
        beyond = chars[index + 1] if index + 1 < count else ''
        technical = (before.isdigit() or after.isdigit() or (before and before in '_@/\\#') or (after and after in '_@/\\')
                     or (before == '.' and start > 1 and _is_letter(chars[start - 2]))
                     or (after == '.' and beyond and _is_letter(beyond)))
        if not technical:
            found.append((offsets[start], offsets[index - 1] + 1, ''.join(chars[start:index])))
    return found


def _lookup_form(word):
    """The word as dictionaries write it: with a straight apostrophe."""
    for apostrophe in _APOSTROPHES[1:]:
        word = word.replace(apostrophe, "'")
    return word


def dictionary_files(language):
    """(aff, dic) for `language`, or None: a downloaded dictionary first,
    then the system's, then the system's for the same language elsewhere
    ('pt_PT' for 'pt-br') when there is no other."""
    language = normal_language(language)
    if not language:
        return None
    remote = remote_name(language)
    if remote and (DOWNLOADS / remote / 'index.aff').is_file() and (DOWNLOADS / remote / 'index.dic').is_file():
        return DOWNLOADS / remote / 'index.aff', DOWNLOADS / remote / 'index.dic'
    primary, _, country = language.partition('-')
    names = [f'{primary}_{country.upper()}', primary] if country else [primary]
    folders = [DOWNLOADS] + SYSTEM_FOLDERS
    for name in names:
        for folder in folders:
            if (folder / f'{name}.aff').is_file() and (folder / f'{name}.dic').is_file():
                return folder / f'{name}.aff', folder / f'{name}.dic'
    for folder in folders:
        try:
            others = sorted(folder.glob(f'{primary}_*.aff'))
        except OSError:
            continue
        for aff in others:
            if aff.with_suffix('.dic').is_file():
                return aff, aff.with_suffix('.dic')
    return None


class _Speller:
    def __init__(self, language, files):
        self.language = language
        self.files = files
        self.dictionary = None
        self.failed = False
        # word: whether the dictionary knows it / its suggestions.
        self.known = {}
        self.suggestions = {}


_lock = threading.RLock()
_wake = threading.Condition(_lock)
_spellers = collections.OrderedDict()
_files = {}
# Jobs for the worker: ('load'|'check'|'suggest', language, word). What the
# user is looking at goes first; the quality check's words after.
_urgent = collections.deque()
_background = collections.deque()
_queued = set()
_ignored = collections.defaultdict(set)
_personal = {}
_downloading = set()
_download_errors = {}
_listeners = []
_worker = None


def listen(callback):
    """Calls callback(language), from the worker's thread, when there is
    something new about `language`: answers, a dictionary loaded or
    downloaded."""
    if callback not in _listeners:
        _listeners.append(callback)


def _tell(languages):
    for language in languages:
        for callback in list(_listeners):
            try:
                callback(language)
            except Exception:
                pass


def _files_for(language):
    with _lock:
        if language not in _files:
            _files[language] = dictionary_files(language)
        return _files[language]


def status(language):
    """What there is for `language`: READY to check, LOADING, AVAILABLE (to
    load), DOWNLOADABLE, DOWNLOADING, FAILED or UNSUPPORTED."""
    language = normal_language(language)
    with _lock:
        if language in _downloading:
            return DOWNLOADING
        speller = _spellers.get(language)
        if speller is not None:
            return FAILED if speller.failed else READY if speller.dictionary is not None else LOADING
    if _files_for(language):
        return AVAILABLE
    return DOWNLOADABLE if remote_name(language) else UNSUPPORTED


def download_error(language):
    """Why the last download for `language` failed, or ''."""
    return _download_errors.get(normal_language(language), '')


def _speller(language):
    """The language's speller, loading it if it can be; None when there is
    no dictionary. Call with the lock held."""
    speller = _spellers.get(language)
    if speller is not None:
        _spellers.move_to_end(language)
        return speller
    files = _files_for(language)
    if not files or language in _downloading:
        return None
    speller = _spellers[language] = _Speller(language, files)
    _queue(_urgent, ('load', language, ''))
    while len(_spellers) > MAX_LOADED:
        _spellers.popitem(last=False)
    return speller


def _queue(jobs, job):
    global _worker
    if job in _queued:
        return
    _queued.add(job)
    jobs.append(job)
    if _worker is None or not _worker.is_alive():
        gui_gc.install()    # reading a dictionary would set off collection over there
        _worker = threading.Thread(target=_work, name='spelling', daemon=True)
        _worker.start()
    _wake.notify()


def _personal_words(language):
    """(words, lowercase, uppercase) the user added for `language`. Call with the lock held."""
    if language not in _personal:
        found = set()
        try:
            with open(PERSONAL / f'{language}.txt', encoding='utf-8') as personal_file:
                found = {line.strip() for line in personal_file if line.strip()}
        except OSError:
            pass
        _personal[language] = (found, {word for word in found if word.islower()}, {word.upper() for word in found})
    return _personal[language]


def personal_words(language):
    """The words the user added to `language`'s dictionary."""
    with _lock:
        return sorted(_personal_words(normal_language(language))[0])


def _accepted(language, word):
    """Whether the user added or ignored `word`. A word added in lowercase
    is right in any case; one with capitals, as written or in capitals."""
    written, lower, upper = _personal_words(language)
    return (word in written or word.lower() in lower or (word.isupper() and word in upper)
            or word in _ignored[language])


def add_word(language, word):
    """Adds `word` to the user's own dictionary for `language`."""
    language = normal_language(language)
    word = word.strip()
    if not language or not word:
        return
    with _lock:
        written, _lower, _upper = _personal_words(language)
        if word in written:
            return
        try:
            PERSONAL.mkdir(parents=True, exist_ok=True)
            with open(PERSONAL / f'{language}.txt', 'a', encoding='utf-8') as personal_file:
                personal_file.write(word + '\n')
        except OSError:
            pass
        written = written | {word}
        _personal[language] = (written, {entry for entry in written if entry.islower()},
                               {entry.upper() for entry in written})


def remove_word(language, word):
    """Takes `word` out of the user's own dictionary for `language`."""
    language = normal_language(language)
    with _lock:
        written = _personal_words(language)[0] - {word}
        try:
            PERSONAL.mkdir(parents=True, exist_ok=True)
            with open(PERSONAL / f'{language}.txt', 'w', encoding='utf-8') as personal_file:
                personal_file.writelines(entry + '\n' for entry in sorted(written))
        except OSError:
            pass
        _personal.pop(language, None)


def ignore(language, word):
    """Takes `word` as right in `language` until Subtitld closes."""
    with _lock:
        _ignored[normal_language(language)].add(word)


def known(language, word, urgent=True):
    """Whether `word` is right in `language`: True, False, or None while it
    is not known yet (it is queued then), or there is no dictionary."""
    language = normal_language(language)
    with _lock:
        if _accepted(language, word):
            return True
        speller = _speller(language)
        if speller is None or speller.failed:
            return None
        form = _lookup_form(word)
        answer = speller.known.get(form)
        if answer is None:
            _queue(_urgent if urgent else _background, ('check', language, form))
        return answer


def misspelled(language, text, urgent=True):
    """(start, end, word) for the words in `text` that `language`'s
    dictionary does not know; the ones not known yet are queued, and left
    out until they are."""
    return [found for found in words(text) if known(language, found[2], urgent) is False]


def suggestions(language, word):
    """What `word` may have been meant to be, best first, or None while it
    is being looked for (it is queued then)."""
    language = normal_language(language)
    with _lock:
        speller = _speller(language)
        if speller is None or speller.failed:
            return []
        form = _lookup_form(word)
        found = speller.suggestions.get(form)
        if found is None:
            _queue(_urgent, ('suggest', language, form))
            # Asked for, it goes before the words waiting to be checked.
            _urgent.remove(('suggest', language, form))
            _urgent.appendleft(('suggest', language, form))
        return found


def _take():
    with _lock:
        while not _urgent and not _background:
            _wake.wait()
        job = _urgent.popleft() if _urgent else _background.popleft()
        _queued.discard(job)
        return job, _spellers.get(job[1])


def _load(speller):
    from subtitld.spylls.hunspell import Dictionary
    aff, _dic = speller.files
    try:
        # spylls reads <path>.aff and <path>.dic: dictionary_files only finds them in pairs.
        dictionary = Dictionary.from_files(str(aff.with_suffix('')))
    except Exception:
        speller.failed = True
        return
    speller.dictionary = dictionary


def _work():
    changed, told = set(), time.monotonic()
    while True:
        (kind, language, word), speller = _take()
        if speller is not None and not speller.failed:
            if speller.dictionary is None:
                _load(speller)
                changed.add(language)
            if speller.dictionary is not None:
                if kind == 'check' and word not in speller.known:
                    try:
                        speller.known[word] = bool(speller.dictionary.lookup(word))
                    except Exception:
                        speller.known[word] = True
                    changed.add(language)
                elif kind == 'suggest' and word not in speller.suggestions:
                    try:
                        found = []
                        for suggestion in speller.dictionary.suggest(word):
                            if suggestion not in found:
                                found.append(suggestion)
                            if len(found) >= SUGGESTIONS:
                                break
                    except Exception:
                        found = []
                    speller.suggestions[word] = found
                    changed.add(language)
            elif kind != 'load':
                changed.add(language)
        with _lock:
            idle = not _urgent and not _background
        # Told when there is nothing more to do, or every so often while
        # there is: one repaint for a batch, not one a word.
        if changed and (idle or time.monotonic() - told > .3):
            _tell(changed)
            changed, told = set(), time.monotonic()


def download_size(language):
    """The size in bytes of the dictionary `download` fetches for `language`, and its licence."""
    return CATALOG.get(remote_name(language), (0, ''))


def download(language, progress=None):
    """Fetches `language`'s dictionary from wooorm/dictionaries, with its
    licence, into DOWNLOADS. progress(done, total) in bytes. Raises OSError
    when it cannot."""
    language = normal_language(language)
    name = remote_name(language)
    if not name:
        raise OSError(f'No dictionary for {language}')
    total = CATALOG[name][0]
    folder = DOWNLOADS / name
    partial = DOWNLOADS / f'{name}.part'
    partial.mkdir(parents=True, exist_ok=True)
    done = 0
    for remote in ('license', 'index.aff', 'index.dic'):
        request = urllib.request.Request(WOOORM_URL.format(name=name, file=remote), headers={'User-Agent': 'Subtitld'})
        with urllib.request.urlopen(request, timeout=60, context=net.https_context()) as response, \
                open(partial / remote, 'wb') as local:
            while True:
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                local.write(chunk)
                if remote != 'license':
                    done += len(chunk)
                    if progress:
                        progress(done, total)
    if folder.exists():
        for old in folder.iterdir():
            old.unlink()
        folder.rmdir()
    os.replace(partial, folder)


def download_async(language):
    """`download` on a thread of its own; the listeners are told when it ends."""
    language = normal_language(language)
    with _lock:
        if language in _downloading:
            return
        _downloading.add(language)
        _download_errors.pop(language, None)

    def run():
        try:
            download(language)
        except Exception as error:
            _download_errors[language] = str(error) or error.__class__.__name__
        with _lock:
            _downloading.discard(language)
            _files.clear()
            _spellers.pop(language, None)
        _tell([language])

    threading.Thread(target=run, name='spelling-download', daemon=True).start()


def subtitle_language():
    """The language the subtitles are written in, as other panels take it."""
    return normal_language(session.SUBTITLE.language
                           or (session.CONFIG.get('transcription') or {}).get('language') or 'en-us')


def translation_language():
    """The language the translations are written in."""
    return normal_language(((session.CONFIG.get('translation') or {}).get('engine_options') or {})
                           .get('target_language', 'en-us'))


def enabled():
    """Whether the user wants spelling checked as they type."""
    return bool((session.CONFIG.get('spelling') or {}).get('enabled', True)) if session.CONFIG else True
