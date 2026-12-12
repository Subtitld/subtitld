"""The translation memory: the user's translations, original → translation,
suggested again where the same or a like original comes back
(TM_GLOSSARY_PLAN.md).

One SQLite file in the user data folder holds every language pair. It stays
on this computer: nothing here is sent anywhere.

    units(id, source_lang, target_lang, source_main, target_main,
          source, target, source_norm, previous_norm,
          project, client, origin, batch, created, used)

A unit's text is kept as written (line breaks, tags); `source_norm` is its
plain words on one line, what is matched. `previous_norm` is the subtitle
before it, for a context match. `origin` is 'project' (a project saved) or
'tmx' (an import, `batch` naming it, removable as one).

`matches()` gives up to three suggestions for an original: 101 when the
original and the subtitle before it are the same, 100 the same original,
99 the same but for case, then fuzzy matches from the threshold up: found
by an FTS5 trigram search (a LIKE search where SQLite has no trigram) and
scored by how alike the words and the characters are; the project's own
units first where two score the same.

Qt-free; each call opens what it needs and is safe from any thread.
"""

import datetime
import difflib
import os
import re
import sqlite3
import threading

from subtitld.modules import markup, session

FILE_NAME = 'translation_memory.sqlite'
SCHEMA_VERSION = 1
DEFAULT_THRESHOLD = 70
MAX_CANDIDATES = 60
CONTEXT, EXACT, CASE = 101, 100, 99
PROJECT, TMX = 'project', 'tmx'

_lock = threading.RLock()
_connection = None
_connection_path = None
_trigram = None
_revision = 0


def revision():
    """Changes whenever units are added or removed."""
    return _revision


def _changed():
    global _revision
    _revision += 1


def path():
    return session.PATH_SUBTITLD_USER_DATA / FILE_NAME


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def settings():
    """The user's settings: {'enabled', 'threshold', 'approved_only'}."""
    found = (session.CONFIG.get('translation_memory') if session.CONFIG else None) or {}
    try:
        threshold = int(found.get('threshold', DEFAULT_THRESHOLD))
    except (TypeError, ValueError):
        threshold = DEFAULT_THRESHOLD
    return {'enabled': bool(found.get('enabled', True)), 'threshold': max(50, min(100, threshold)),
            'approved_only': bool(found.get('approved_only', True))}


def set_setting(key, value):
    if not isinstance(session.CONFIG.get('translation_memory'), dict):
        session.CONFIG['translation_memory'] = {}
    session.CONFIG['translation_memory'][key] = value


# --------------------------------------------------------------------------- #
# Text                                                                         #
# --------------------------------------------------------------------------- #
def language(code):
    return str(code or '').strip().lower().replace('_', '-')


def main_language(code):
    return language(code).split('-')[0]


def normal(text):
    """What is matched of a text: its plain words, on one line, spaces folded."""
    return re.sub(r'\s+', ' ', markup.plain(str(text or ''))).strip()


def _words(text):
    return re.findall(r'\w+|[^\w\s]', text.lower())


def score(query, found):
    """How alike two normal texts are, 0–100: the words' and the characters'
    likeness, the lower of the two weighing more."""
    if query == found:
        return EXACT
    if query.lower() == found.lower():
        return CASE
    words = difflib.SequenceMatcher(None, _words(query), _words(found), autojunk=False).ratio()
    characters = difflib.SequenceMatcher(None, query.lower(), found.lower(), autojunk=False).ratio()
    value = 100 * (0.65 * min(words, characters) + 0.35 * max(words, characters))
    return min(98, int(value))


def differences(query, found):
    """The words of `found` (a unit's original) that are not in `query`:
    [(word, differs)], in order, spaces kept as words that don't differ."""
    found_words = re.findall(r'\s+|\w+|[^\w\s]', found)
    plain = [word.lower() for word in found_words if not word.isspace()]
    matcher = difflib.SequenceMatcher(None, _words(query), plain, autojunk=False)
    same = set()
    for block in matcher.get_matching_blocks():
        same.update(range(block.b, block.b + block.size))
    result, index = [], 0
    for word in found_words:
        if word.isspace():
            result.append((word, False))
        else:
            result.append((word, index not in same))
            index += 1
    return result


# --------------------------------------------------------------------------- #
# The file                                                                     #
# --------------------------------------------------------------------------- #
_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS units (
    id INTEGER PRIMARY KEY,
    source_lang TEXT NOT NULL, target_lang TEXT NOT NULL,
    source_main TEXT NOT NULL, target_main TEXT NOT NULL,
    source TEXT NOT NULL, target TEXT NOT NULL,
    source_norm TEXT NOT NULL, previous_norm TEXT NOT NULL DEFAULT '',
    project TEXT NOT NULL DEFAULT '', client TEXT NOT NULL DEFAULT '',
    origin TEXT NOT NULL DEFAULT 'project', batch TEXT NOT NULL DEFAULT '',
    created TEXT NOT NULL, used TEXT NOT NULL,
    UNIQUE (source_lang, target_lang, source_norm, target));
CREATE INDEX IF NOT EXISTS units_pair ON units (source_main, target_main, source_norm);
CREATE INDEX IF NOT EXISTS units_project ON units (project);
CREATE INDEX IF NOT EXISTS units_batch ON units (batch);
"""

_FTS = """
CREATE VIRTUAL TABLE IF NOT EXISTS units_fts USING fts5(source_norm, content='units', content_rowid='id',
                                                       tokenize='trigram');
CREATE TRIGGER IF NOT EXISTS units_ai AFTER INSERT ON units BEGIN
    INSERT INTO units_fts(rowid, source_norm) VALUES (new.id, new.source_norm); END;
CREATE TRIGGER IF NOT EXISTS units_ad AFTER DELETE ON units BEGIN
    INSERT INTO units_fts(units_fts, rowid, source_norm) VALUES ('delete', old.id, old.source_norm); END;
CREATE TRIGGER IF NOT EXISTS units_au AFTER UPDATE OF source_norm ON units BEGIN
    INSERT INTO units_fts(units_fts, rowid, source_norm) VALUES ('delete', old.id, old.source_norm);
    INSERT INTO units_fts(rowid, source_norm) VALUES (new.id, new.source_norm); END;
"""


def _connect():
    """The open file (made when there is none)."""
    global _connection, _connection_path, _trigram
    target = path()
    if _connection is not None and _connection_path == target:
        return _connection
    target.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(target), timeout=30, check_same_thread=False)
    connection.execute('PRAGMA journal_mode=WAL')
    connection.executescript(_SCHEMA)
    try:
        connection.executescript(_FTS)
        _trigram = True
    except sqlite3.OperationalError:
        _trigram = False
    connection.execute("INSERT OR IGNORE INTO meta (key, value) VALUES ('schema', ?)", (str(SCHEMA_VERSION),))
    connection.commit()
    _connection, _connection_path = connection, target
    return connection


def close():
    global _connection, _connection_path
    with _lock:
        if _connection is not None:
            _connection.close()
        _connection, _connection_path = None, None


def has_trigram():
    with _lock:
        _connect()
        return bool(_trigram)


# --------------------------------------------------------------------------- #
# Adding and removing                                                          #
# --------------------------------------------------------------------------- #
def add(units, origin=PROJECT, batch=''):
    """Put `units` in the memory: dicts with 'source', 'target',
    'source_lang', 'target_lang' and maybe 'previous', 'project', 'client'.
    One already there (same languages, original and translation) is marked
    used now. How many were new."""
    stamp = now()
    rows = []
    for unit in units:
        source, target = str(unit.get('source') or ''), str(unit.get('target') or '')
        source_norm = normal(source)
        if not source_norm or not normal(target):
            continue
        source_lang, target_lang = language(unit.get('source_lang')), language(unit.get('target_lang'))
        if not source_lang or not target_lang:
            continue
        rows.append((source_lang, target_lang, main_language(source_lang), main_language(target_lang), source,
                     target.strip(), source_norm, normal(unit.get('previous')), str(unit.get('project') or ''),
                     str(unit.get('client') or ''), origin, batch, stamp, stamp))
    if not rows:
        return 0
    with _lock:
        connection = _connect()
        before = connection.total_changes
        count = connection.execute('SELECT COUNT(*) FROM units').fetchone()[0]
        with connection:
            connection.executemany(
                'INSERT INTO units (source_lang, target_lang, source_main, target_main, source, target, source_norm, '
                'previous_norm, project, client, origin, batch, created, used) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) '
                'ON CONFLICT (source_lang, target_lang, source_norm, target) DO UPDATE SET used = excluded.used, '
                'previous_norm = CASE WHEN excluded.previous_norm != \'\' THEN excluded.previous_norm '
                'ELSE previous_norm END, project = CASE WHEN excluded.origin = \'project\' THEN excluded.project '
                'ELSE project END', rows)
            new = connection.execute('SELECT COUNT(*) FROM units').fetchone()[0] - count
        changed = connection.total_changes != before
    if changed:
        _changed()
    return new


def remove_project(project):
    """Every unit a project put in. How many."""
    return _delete('DELETE FROM units WHERE project = ? AND origin = ?', (str(project or ''), PROJECT))


def remove_batch(batch):
    """Every unit of an import."""
    return _delete('DELETE FROM units WHERE batch = ?', (str(batch or ''),))


def clear():
    """Every unit there is."""
    return _delete('DELETE FROM units', ())


def _delete(query, values):
    with _lock:
        connection = _connect()
        with connection:
            count = connection.execute(query, values).rowcount
    if count:
        _changed()
    return count


# --------------------------------------------------------------------------- #
# What it holds                                                                #
# --------------------------------------------------------------------------- #
def stats():
    """{'units': how many, 'pairs': [(source_lang, target_lang, count)],
    'projects': how many projects, 'imports': [(batch, count)]}."""
    with _lock:
        connection = _connect()
        units = connection.execute('SELECT COUNT(*) FROM units').fetchone()[0]
        pairs = connection.execute('SELECT source_lang, target_lang, COUNT(*) FROM units GROUP BY 1, 2 '
                                   'ORDER BY 3 DESC').fetchall()
        projects = connection.execute("SELECT COUNT(DISTINCT project) FROM units WHERE origin = 'project' "
                                      "AND project != ''").fetchone()[0]
        imports = connection.execute("SELECT batch, COUNT(*) FROM units WHERE origin = 'tmx' GROUP BY 1 "
                                     "ORDER BY 1").fetchall()
    return {'units': units, 'pairs': [tuple(pair) for pair in pairs], 'projects': projects,
            'imports': [tuple(item) for item in imports]}


def project_count(project):
    with _lock:
        return _connect().execute("SELECT COUNT(*) FROM units WHERE project = ? AND origin = 'project'",
                                  (str(project or ''),)).fetchone()[0]


def units(source_lang=None, target_lang=None):
    """Every unit, for an export: dicts, oldest first."""
    query, values = 'SELECT source_lang, target_lang, source, target, project, client, origin, created, used ' \
                    'FROM units', []
    where = []
    if source_lang:
        where.append('source_main = ?')
        values.append(main_language(source_lang))
    if target_lang:
        where.append('target_main = ?')
        values.append(main_language(target_lang))
    if where:
        query += ' WHERE ' + ' AND '.join(where)
    query += ' ORDER BY id'
    keys = ('source_lang', 'target_lang', 'source', 'target', 'project', 'client', 'origin', 'created', 'used')
    with _lock:
        rows = _connect().execute(query, values).fetchall()
    return [dict(zip(keys, row)) for row in rows]


# --------------------------------------------------------------------------- #
# Looking up                                                                   #
# --------------------------------------------------------------------------- #
def _fts_query(text):
    """An FTS5 trigram query finding units sharing words with `text`."""
    words = sorted({word for word in re.findall(r'\w{3,}', text.lower())}, key=len, reverse=True)[:12]
    return ' OR '.join('"' + word.replace('"', '""') + '"' for word in words)


def matches(text, source_lang, target_lang, previous='', project='', limit=3, threshold=None):
    """Suggestions for translating `text`: dicts {'score', 'source', 'target',
    'project', 'client', 'origin', 'used', 'differences'}, the best first."""
    query = normal(text)
    if not query:
        return []
    threshold = settings()['threshold'] if threshold is None else threshold
    source_lang, target_lang = language(source_lang), language(target_lang)
    previous = normal(previous)
    pair = (main_language(source_lang), main_language(target_lang))
    columns = 'id, source_lang, target_lang, source, target, source_norm, previous_norm, project, client, origin, used'
    with _lock:
        connection = _connect()
        rows = connection.execute(f'SELECT {columns} FROM units WHERE source_main = ? AND target_main = ? '
                                  'AND source_norm = ? COLLATE NOCASE', (*pair, query)).fetchall()
        if len(rows) < limit:
            if _trigram and len(query) >= 3:
                fts = _fts_query(query)
                if fts:
                    rows += connection.execute(
                        f'SELECT {", ".join("u." + c.strip() for c in columns.split(","))} FROM units_fts f '
                        'JOIN units u ON u.id = f.rowid WHERE units_fts MATCH ? AND u.source_main = ? '
                        'AND u.target_main = ? ORDER BY bm25(units_fts) LIMIT ?',
                        (fts, *pair, MAX_CANDIDATES)).fetchall()
            else:
                words = sorted(set(re.findall(r'\w+', query.lower())), key=len, reverse=True)[:3]
                for word in words:
                    rows += connection.execute(
                        f'SELECT {columns} FROM units WHERE source_main = ? AND target_main = ? AND source_norm LIKE ? '
                        'LIMIT ?', (*pair, f'%{word}%', MAX_CANDIDATES // max(1, len(words)))).fetchall()
    found, seen = [], set()
    for (unit_id, unit_source_lang, unit_target_lang, source, target, source_norm, previous_norm, unit_project,
         client, origin, used) in rows:
        if unit_id in seen:
            continue
        seen.add(unit_id)
        value = score(query, source_norm)
        if value == EXACT and previous and previous_norm == previous:
            value = CONTEXT
        if value < threshold:
            continue
        exact_languages = (unit_source_lang == source_lang) + (unit_target_lang == target_lang)
        found.append({'score': value, 'source': source, 'target': target, 'project': unit_project, 'client': client,
                      'origin': origin, 'used': used, 'target_lang': unit_target_lang,
                      'rank': (value, bool(project) and unit_project == project, exact_languages, used)})
    found.sort(key=lambda item: item['rank'], reverse=True)
    result, targets = [], set()
    for item in found:
        key = normal(item['target'])
        if key in targets:
            continue
        targets.add(key)
        item.pop('rank')
        item['differences'] = differences(query, normal(item['source'])) if item['score'] < EXACT else []
        result.append(item)
        if len(result) >= limit:
            break
    return result


def best_exact(text, source_lang, target_lang, previous='', project=''):
    """The best match of 100 or more for `text`, or None."""
    found = matches(text, source_lang, target_lang, previous, project, limit=1, threshold=EXACT)
    return found[0] if found else None


# --------------------------------------------------------------------------- #
# A project                                                                    #
# --------------------------------------------------------------------------- #
_machine = {}


def mark_machine(cue, track, text):
    """`text` was put in `cue`'s `track` by machine translation: unless
    someone changes it, it does not go into the memory."""
    if isinstance(cue, dict) and cue.get('id'):
        _machine[(cue['id'], language(track))] = normal(text)


def is_machine(cue, track, text):
    return isinstance(cue, dict) and _machine.get((cue.get('id'), language(track))) == normal(text)


def project_name(subtitle=None):
    """What the memory calls the open project: its file's name."""
    subtitle = subtitle or session.SUBTITLE
    filepath = str(getattr(subtitle, 'filepath', None) or '')
    return os.path.splitext(os.path.basename(filepath))[0] if filepath else ''


def project_units(segments, source_lang, project='', client='', approved_only=None):
    """The units a project's subtitles give: each subtitle with an original
    and a translation, every translation language. With `approved_only`
    (the setting when not given), a project that uses review states gives
    only its approved translations; one that uses none gives them all.
    Machine translations no one changed are left out."""
    from subtitld.modules import cue_kinds, review
    approved_only = settings()['approved_only'] if approved_only is None else approved_only
    subtitles = sorted(cue_kinds.subtitles(segments), key=lambda cue: (cue['start'], cue['end']))
    uses_review = any(review.states(cue) for cue in subtitles)
    found, previous = [], ''
    for cue in subtitles:
        original = review.track_text(cue, '')
        for track, text in (cue.get('translations') or {}).items():
            if not str(text or '').strip() or not original.strip():
                continue
            if approved_only and uses_review and review.state_of(cue, track) != review.APPROVED:
                continue
            if is_machine(cue, track, text):
                continue
            found.append({'source': original, 'target': text, 'source_lang': source_lang, 'target_lang': track,
                          'previous': previous, 'project': project, 'client': client})
        previous = original
    return found


def add_project(subtitle=None, approved_only=None):
    """Put the open project's translations into the memory. How many units were new."""
    subtitle = subtitle or session.SUBTITLE
    source_lang = getattr(subtitle, 'language', None) or 'en'
    client = next((item.get('client') for item in (getattr(subtitle, 'glossaries', None) or [])
                   if item.get('client')), '')
    return add(project_units(subtitle.segments, source_lang, project_name(subtitle), client, approved_only))


def neighbours(segments, cue):
    """The originals of the subtitles before and after `cue` in time, as a
    translation engine is told them (translate.text's `context` param):
    {'previous': '', 'next': ''}."""
    from subtitld.modules import cue_kinds, markup
    from subtitld.modules.segment import text_of
    ordered = sorted((other for other in cue_kinds.subtitles(segments) if other is not cue),
                     key=lambda other: (other['start'], other['end']))
    key = (cue['start'], cue['end'])
    before = [other for other in ordered if (other['start'], other['end']) < key]
    after = [other for other in ordered if (other['start'], other['end']) >= key]
    return {'previous': markup.plain(text_of(before[-1])) if before else '',
            'next': markup.plain(text_of(after[0])) if after else ''}


def previous_original(segments, cue):
    """The original of the subtitle before `cue` in time, or ''."""
    from subtitld.modules import cue_kinds
    from subtitld.modules.segment import text_of
    before = [other for other in cue_kinds.subtitles(segments) if other is not cue
              and (other['start'], other['end']) < (cue['start'], cue['end'])]
    return text_of(max(before, key=lambda other: (other['start'], other['end']))) if before else ''


def fill_exact(segments, source_lang, target_lang, project='', fit=None):
    """Every subtitle without a `target_lang` translation given its best
    match of 100 or more (`fit(text)` breaks it into lines). The subtitles
    filled. The caller records the change for undo first."""
    from subtitld.modules import cue_kinds
    from subtitld.modules.segment import text_of
    filled = []
    subtitles = sorted(cue_kinds.subtitles(segments), key=lambda cue: (cue['start'], cue['end']))
    previous = ''
    for cue in subtitles:
        original = text_of(cue)
        if not str((cue.get('translations') or {}).get(target_lang) or '').strip():
            match = best_exact(original, source_lang, target_lang, previous, project)
            if match:
                text = fit(match['target']) if fit else match['target']
                cue.setdefault('translations', {})[target_lang] = text
                filled.append(cue)
        previous = original
    return filled
