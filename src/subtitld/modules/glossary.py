"""Glossaries: a client's or a series' terms and how they are translated
(TM_GLOSSARY_PLAN.md).

A glossary is a file in the user's glossaries folder, one language pair:

    {"format": "subtitld.glossary", "format_version": 1,
     "id": "acme-series", "name": "ACME series", "client": "ACME",
     "source_language": "en", "target_language": "pt-br",
     "version": 3, "modified": "2026-12-11T10:00:00Z",
     "terms": [{"id": "k3Pq9aZ2", "source": "Starfleet",
                "targets": ["Frota Estelar"], "forbidden": ["Esquadra Estelar"],
                "note": "", "case": false, "whole_word": true}]}

A term's words are matched with any spaces or line break between them; a
trailing "*" matches any ending ("laptop*" finds "laptops"); 'case' is
whether case counts (not by default); 'whole_word' whether the words must
stand alone (by default), which a term written in a script without spaces
between words (Chinese, Japanese, Thai…) never needs. A term with no
source is a word never to be used in the translation ('forbidden').

The project carries a copy of each glossary it uses (SUBTITLE.glossaries,
a list, in USFX <metadata>), so its terms go with it to another computer;
the library's copy, when newer, takes over when the project is opened.

`find_terms()` gives where a text has a glossary's terms; `check()` what
a translation misses or uses that it should not. Qt-free.
"""

import copy
import datetime
import json
import os
import re
import secrets
import threading

from subtitld.modules import session

FORMAT = 'subtitld.glossary'
FORMAT_VERSION = 1
FOLDER_NAME = 'glossaries'
MAX_TERMS = 50000
MAX_TEXT = 500
_ID = re.compile(r'[A-Za-z0-9_.-]{1,64}$')
_TERM_FIELDS = ('id', 'source', 'targets', 'forbidden', 'note', 'case', 'whole_word')

MISSING, FORBIDDEN = 'missing', 'forbidden'

# Scripts written without spaces between words: a term in one of them is
# found anywhere in the text.
_NO_SPACES = re.compile('[฀-๿຀-໿က-႟ក-៿぀-ヿ'
                        '㐀-䶿一-鿿豈-﫿가-힯]')
_APOSTROPHES = "'’ʼ"

_lock = threading.RLock()
_library = None
_revision = 0
# In live co-editing, the project's glossaries are the shared document's field of this name, sent only to a
# server that says it takes them (modules.docops FEATURES).
FEATURE = 'glossaries'


class GlossaryError(ValueError):
    """Something that is not a glossary this Subtitld can read."""


def revision():
    """Changes whenever a glossary or the project's choice of them does."""
    return _revision


def changed():
    global _revision
    _revision += 1
    _patterns.clear()


def folder():
    return session.PATH_SUBTITLD_USER_DATA / FOLDER_NAME


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def normal_language(language):
    return str(language or '').strip().lower().replace('_', '-')


def languages_match(wanted, language):
    """Whether a glossary's `wanted` language serves `language`: the same,
    or one is the other's main language ('pt' and 'pt-br')."""
    wanted, language = normal_language(wanted), normal_language(language)
    if not wanted or not language or wanted == '*':
        return bool(wanted == '*' or wanted == language)
    return wanted == language or wanted.split('-')[0] == language or language.split('-')[0] == wanted


# --------------------------------------------------------------------------- #
# Reading and checking                                                         #
# --------------------------------------------------------------------------- #
def _text(value, limit=MAX_TEXT):
    return re.sub(r'\s+', ' ', str(value or '')).strip()[:limit]


def _words(values):
    if isinstance(values, str):
        values = [values]
    found = []
    for value in values or ():
        word = _text(value)
        if word and word not in found:
            found.append(word)
    return found[:50]


def new_id(size=8):
    return secrets.token_urlsafe(size)[:size]


def clean_term(term):
    """`term` as a glossary keeps it, or None when it has nothing to look for."""
    if not isinstance(term, dict):
        return None
    cleaned = {
        'id': str(term.get('id') or '') if _ID.match(str(term.get('id') or '')) else new_id(),
        'source': _text(term.get('source')),
        'targets': _words(term.get('targets')),
        'forbidden': _words(term.get('forbidden')),
        'note': _text(term.get('note'), 2000),
        'case': bool(term.get('case', False)),
        'whole_word': bool(term.get('whole_word', True)),
    }
    if not cleaned['source'] and not cleaned['forbidden']:
        return None
    if not cleaned['source'].strip('*') and not cleaned['forbidden']:
        return None
    return cleaned


def validate(data):
    """`data` as a glossary, cleaned; GlossaryError if it isn't one."""
    if not isinstance(data, dict) or data.get('format') not in (FORMAT, None):
        raise GlossaryError('Not a Subtitld glossary')
    try:
        if int(data.get('format_version') or 1) > FORMAT_VERSION:
            raise GlossaryError('Made by a newer Subtitld')
    except (TypeError, ValueError):
        raise GlossaryError('Not a Subtitld glossary')
    glossary_id = str(data.get('id') or '')
    if not _ID.match(glossary_id):
        glossary_id = _slug(data.get('name') or 'glossary')
    terms, seen = [], set()
    for term in (data.get('terms') or [])[:MAX_TERMS]:
        cleaned = clean_term(term)
        if cleaned is None:
            continue
        while cleaned['id'] in seen:
            cleaned['id'] = new_id()
        seen.add(cleaned['id'])
        terms.append(cleaned)
    try:
        version = max(0, int(data.get('version') or 0))
    except (TypeError, ValueError):
        version = 0
    glossary = {
        'format': FORMAT, 'format_version': FORMAT_VERSION, 'id': glossary_id,
        'name': _text(data.get('name'), 200) or glossary_id,
        'client': _text(data.get('client'), 200),
        'source_language': normal_language(data.get('source_language')) or '*',
        'target_language': normal_language(data.get('target_language')) or '*',
        'version': version, 'modified': str(data.get('modified') or ''),
        'terms': terms,
    }
    if isinstance(data.get('origin'), dict):
        glossary['origin'] = dict(data['origin'])
    return glossary


def _slug(name):
    slug = re.sub(r'[^\w]+', '-', str(name).lower(), flags=re.UNICODE).strip('-')
    slug = re.sub(r'[^A-Za-z0-9_.-]', '', slug)
    return slug[:40] or 'glossary'


# --------------------------------------------------------------------------- #
# The user's library                                                           #
# --------------------------------------------------------------------------- #
def library(reload=False):
    """The user's glossaries: {id: glossary}."""
    global _library
    with _lock:
        if _library is not None and not reload:
            return _library
        found = {}
        path = folder()
        if path.is_dir():
            for name in sorted(os.listdir(path)):
                if not name.endswith('.json') or name.startswith('.'):
                    continue
                try:
                    with open(path / name, encoding='utf-8') as glossary_file:
                        glossary = validate(json.load(glossary_file))
                except (OSError, ValueError):
                    continue
                found.setdefault(glossary['id'], glossary)
        _library = found
        return found


def get(glossary_id):
    glossary = library().get(glossary_id)
    return copy.deepcopy(glossary) if glossary else None


def _write(glossary):
    path = folder()
    path.mkdir(parents=True, exist_ok=True)
    target = path / f'{glossary["id"]}.json'
    temporary = path / f'.{glossary["id"]}.json.tmp'
    with open(temporary, 'w', encoding='utf-8') as glossary_file:
        json.dump(glossary, glossary_file, ensure_ascii=False, indent=1)
    os.replace(temporary, target)
    with _lock:
        if _library is not None:
            _library[glossary['id']] = copy.deepcopy(glossary)
    changed()
    return target


def create(name, source_language, target_language, client=''):
    """A new, empty glossary in the library. Its id."""
    glossary_id = _slug(name)
    taken = library()
    if glossary_id in taken:
        glossary_id = f'{glossary_id}-{new_id(6).lower()}'
    glossary = validate({'id': glossary_id, 'name': name, 'client': client, 'source_language': source_language,
                         'target_language': target_language, 'version': 1, 'modified': now(), 'terms': []})
    _write(glossary)
    return glossary_id


def save(glossary):
    """Write `glossary` to the library as a new version of itself, and the
    project's copy of it too, if the project uses it. The glossary saved."""
    glossary = validate(glossary)
    glossary['version'] = glossary['version'] + 1
    glossary['modified'] = now()
    _write(glossary)
    _update_project_copy(glossary)
    return glossary


def install(data):
    """Add `data`, a glossary from a file or a project, to the library (one
    with its id there is replaced). Its id."""
    glossary = validate(data)
    _write(glossary)
    _update_project_copy(glossary)
    return glossary['id']


def delete(glossary_id):
    """Remove a glossary from the library (projects keep their copies)."""
    path = folder() / f'{glossary_id}.json'
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    with _lock:
        if _library is not None:
            _library.pop(glossary_id, None)
    changed()


def load_file(path, source_language=None, target_language=None):
    """The glossary in file `path` (GlossaryError, OSError): a Subtitld
    .json, or CSV/TSV or TBX (modules/glossary_formats.py), whose languages
    are `source_language` and `target_language` when the file does not say."""
    from subtitld.modules import glossary_formats
    if glossary_formats.kind(path) != 'json':
        data = glossary_formats.read_file(path, source_language, target_language)
        if not data['terms']:
            raise GlossaryError('No terms in it')
        data['id'] = _slug(data['name'])
        while get(data['id']) is not None:
            data['id'] = f"{_slug(data['name'])[:31]}-{new_id(6).lower()}"
        return validate(data)
    with open(path, encoding='utf-8-sig') as glossary_file:
        try:
            data = json.load(glossary_file)
        except ValueError as error:
            raise GlossaryError(str(error))
    return validate(data)


def import_file(path, source_language=None, target_language=None):
    """Add the glossary in file `path` to the library. Its id."""
    return install(load_file(path, source_language, target_language))


def export(glossary, path):
    """Write `glossary` to `path`: .csv, .tsv or .tbx as those, else Subtitld's .json."""
    if os.path.splitext(str(path))[1].lower() in ('.csv', '.tsv', '.tab', '.tbx'):
        from subtitld.modules import glossary_formats
        glossary_formats.write_file(validate(glossary), path)
        return
    with open(path, 'w', encoding='utf-8') as glossary_file:
        json.dump(validate(glossary), glossary_file, ensure_ascii=False, indent=1)


# --------------------------------------------------------------------------- #
# Terms                                                                        #
# --------------------------------------------------------------------------- #
def set_term(glossary, term):
    """Add `term` to `glossary` (in place), or change the one with its id.
    The term as kept, or None when it had nothing to look for."""
    cleaned = clean_term(term)
    if cleaned is None:
        return None
    for index, existing in enumerate(glossary['terms']):
        if existing['id'] == cleaned['id']:
            glossary['terms'][index] = cleaned
            return cleaned
    glossary['terms'].append(cleaned)
    return cleaned


def remove_term(glossary, term_id):
    glossary['terms'] = [term for term in glossary['terms'] if term['id'] != term_id]


# --------------------------------------------------------------------------- #
# The project's glossaries                                                     #
# --------------------------------------------------------------------------- #
def clean_project(value):
    """SUBTITLE.glossaries as read from a file: the glossaries in it, or None."""
    if not isinstance(value, list):
        return None
    found, seen = [], set()
    for item in value:
        try:
            glossary = validate(item)
        except ValueError:
            continue
        if glossary['id'] not in seen:
            seen.add(glossary['id'])
            found.append(glossary)
    return found or None


def project_glossaries():
    """The glossaries the open project uses."""
    subtitle = getattr(session, 'SUBTITLE', None)
    return list(getattr(subtitle, 'glossaries', None) or []) if subtitle is not None else []


def _set_project(glossaries):
    session.SUBTITLE.glossaries = glossaries or None
    changed()


def uses(glossary_id):
    return any(glossary['id'] == glossary_id for glossary in project_glossaries())


def attach(glossary_id):
    """Make the project use the library's glossary `glossary_id`."""
    glossary = get(glossary_id)
    if glossary is None or uses(glossary_id):
        return False
    _set_project(project_glossaries() + [glossary])
    return True


def detach(glossary_id):
    """Make the project stop using glossary `glossary_id`."""
    kept = [glossary for glossary in project_glossaries() if glossary['id'] != glossary_id]
    if len(kept) == len(project_glossaries()):
        return False
    _set_project(kept)
    return True


def _update_project_copy(glossary):
    glossaries = project_glossaries()
    for index, used in enumerate(glossaries):
        if used['id'] == glossary['id']:
            glossaries[index] = copy.deepcopy(glossary)
            _set_project(glossaries)
            return True
    return False


def adopt(glossaries):
    """What a project read from a file uses: each glossary the library has
    at a newer version taken from there. (glossaries, whether any was)."""
    glossaries = clean_project(glossaries) or []
    newer = False
    for index, glossary in enumerate(glossaries):
        mine = library().get(glossary['id'])
        if mine and mine['version'] > glossary['version']:
            glossaries[index] = copy.deepcopy(mine)
            newer = True
    return glossaries or None, newer


def editable(glossary_id):
    """The glossary `glossary_id` to change: the project's copy when the
    project uses it (in a shared project a collaborator may have changed it
    since the library's), else the library's. A copy; save() writes it to
    both."""
    used = next((item for item in project_glossaries() if item['id'] == glossary_id), None)
    found = used if used is not None else get(glossary_id)
    return copy.deepcopy(found) if found is not None else None


def take_project_copies():
    """After a collaborator changed the project's glossaries: each one the
    library has too, and has at an older or the same version, becomes the
    project's in the library. Whether any did."""
    took = False
    for used in project_glossaries():
        mine = library().get(used['id'])
        if mine is not None and mine != used and used['version'] >= mine['version']:
            _write(copy.deepcopy(used))
            took = True
    return took


def not_in_library():
    """The project's glossaries the library doesn't have."""
    return [glossary for glossary in project_glossaries() if glossary['id'] not in library()]


def entries_for(source_language, target_language, glossaries=None):
    """The terms of the glossaries (the project's when not given) for that
    pair of languages, each with the glossary it is from: [(term, glossary)]."""
    found = []
    for glossary in project_glossaries() if glossaries is None else glossaries:
        if source_language is not None and not languages_match(glossary['source_language'], source_language):
            continue
        if target_language is not None and not languages_match(glossary['target_language'], target_language):
            continue
        found.extend((term, glossary) for term in glossary['terms'])
    return found


# --------------------------------------------------------------------------- #
# Finding terms                                                                #
# --------------------------------------------------------------------------- #
_patterns = {}


def pattern(words, case=False, whole_word=True):
    """The regular expression that finds `words` as a term is matched."""
    key = (words, case, whole_word)
    found = _patterns.get(key)
    if found is not None:
        return found
    text = words.strip()
    any_ending = text.endswith('*')
    text = text.rstrip('*').strip()
    parts = []
    for char in text:
        if char.isspace():
            if not parts or parts[-1] != r'\s+':
                parts.append(r'\s+')
        elif char in _APOSTROPHES:
            parts.append(f'[{_APOSTROPHES}]')
        elif char in '-‐‑':
            parts.append(r'[-‐‑]')
        else:
            parts.append(re.escape(char))
    body = ''.join(parts)
    if any_ending:
        body += r'\w*'
    if whole_word and text and not _NO_SPACES.search(text):
        body = rf'(?<!\w){body}(?!\w)'
    try:
        found = re.compile(body, 0 if case else re.IGNORECASE) if text else None
    except re.error:
        found = None
    if len(_patterns) > 20000:
        _patterns.clear()
    _patterns[key] = found
    return found


def _spans(text, words, case, whole_word):
    compiled = pattern(words, case, whole_word)
    return [(match.start(), match.end()) for match in compiled.finditer(text)] if compiled and text else []


def find_terms(text, entries):
    """Where the source words of `entries` ([(term, glossary)]) are in
    `text`: [(start, end, term, glossary)], in order, no two overlapping
    (the longer term first where two start together)."""
    found = []
    for term, glossary in entries:
        if not term.get('source'):
            continue
        for start, end in _spans(text, term['source'], term.get('case'), term.get('whole_word', True)):
            found.append((start, end, term, glossary))
    found.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    kept, reach = [], -1
    for item in found:
        if item[0] >= reach:
            kept.append(item)
            reach = item[1]
    return kept


def hints(text, entries, limit=50):
    """The glossary's terms in `text`, as a translation engine is told them
    (translate.text's `glossary` param): [{'source': the term, 'found': the
    words as the text has them, 'targets': [...], and 'forbidden': [...]
    when it has some}], each term once, in the order they are found."""
    found, seen = [], set()
    for start, end, term, _glossary in find_terms(text, entries):
        if term['id'] in seen or not (term.get('targets') or term.get('forbidden')):
            continue
        seen.add(term['id'])
        # A trailing "*" (any ending) is this glossary's own: an engine is told the word.
        hint = {'source': term['source'].rstrip('*'), 'found': text[start:end],
                'targets': [word.rstrip('*') for word in term.get('targets') or ()]}
        if term.get('forbidden'):
            hint['forbidden'] = [word.rstrip('*') for word in term['forbidden']]
        found.append(hint)
        if len(found) >= limit:
            break
    return found


def contains(text, words, case=False, whole_word=True):
    return bool(_spans(text, words, case, whole_word))


def check(original, translation, entries):
    """What `translation` of `original` misses of the glossary or uses that
    it forbids: [{'kind': MISSING, 'term', 'glossary', 'source': the words
    found in the original}, {'kind': FORBIDDEN, 'term', 'glossary', 'word'}].
    A translation not written yet misses nothing."""
    if not str(translation or '').strip():
        return []
    findings, said = [], set()
    for start, end, term, glossary in find_terms(original or '', entries):
        if not term['targets'] or term['id'] in said:
            continue
        if not any(contains(translation, target, term.get('case'), term.get('whole_word', True))
                   for target in term['targets']):
            said.add(term['id'])
            findings.append({'kind': MISSING, 'term': term, 'glossary': glossary,
                             'source': original[start:end]})
    for term, glossary in entries:
        if not term['forbidden']:
            continue
        if term['source'] and not contains(original or '', term['source'], term.get('case'),
                                           term.get('whole_word', True)):
            continue
        for word in term['forbidden']:
            for start, end in _spans(translation, word, term.get('case'), term.get('whole_word', True)):
                key = (term['id'], translation[start:end].lower())
                if key not in said:
                    said.add(key)
                    findings.append({'kind': FORBIDDEN, 'term': term, 'glossary': glossary,
                                     'word': translation[start:end]})
    return findings


session._document_loaded_callbacks.append(changed)
session._document_closed_callbacks.append(changed)
