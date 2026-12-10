"""Review: notes on subtitles and a review state for each (REVIEW_PLAN.md)

A subtitle's notes are its 'notes', each by its ID; its review states its
'review', one for each track: '' the original, a translation's language
code ('pt-br') that translation.

    {'id': '9f3a1c0e7b2d4a61', 'start': 62.0, 'end': 64.5, 'text': '...',
     'notes': {'Xk3pQ9aZ2bT0': {
         'author': 'maria', 'author_name': 'Maria Souza',
         'at': '2026-12-10T14:05:40Z', 'text': '"Jamais" is closer...',
         'track': 'pt-br',                 # none: the original
         'reply_to': None,                 # a note of the same subtitle
         'quote': 'nunca', 'quote_start': 4, 'quote_end': 9,
         'resolved': True, 'resolved_by': 'maria', 'resolved_at': '...',
         'edited_at': '...'}},
     'review': {'': {'state': 'approved', 'by': 'maria',
                     'by_name': 'Maria Souza', 'at': '...',
                     'text_hash': '3f9c0a1b2d4e'}}}

A note starts a thread, or answers the note that started one ('reply_to':
one level, an answer to an answer answers its thread). Who wrote it is a
subtitld.cc handle when the person is signed in, else the name they gave
(CONFIG['review']['author_name']), else the computer's user name.

A state is REVIEW (to review), CHANGES (changes asked) or APPROVED; no
state is NONE. Setting one keeps a hash of the track's text: an approved
subtitle whose text is no longer what was approved is to review again
(`state_of`), whoever changed it, undo included.

The quote's place is a hint: the words are looked for where they were,
then anywhere in the text (`quote_span`), and a quote no longer there is
None.

Every change here is to the subtitle given, in place, and returns what it
made; the caller records it for undo (history.history_append() first) and
says the project is unsaved, as any edit does. In a shared project the
journal sends each note and each track's state as a change of its own
(docops SPLIT_FIELDS); `can_write()` says whether the project's server
takes them. Qt-free.
"""

import datetime
import hashlib
import os
import re
import secrets

from subtitld.modules import collab_state, cue_kinds, session
from subtitld.modules.segment import _visible, text_of

NONE, REVIEW, CHANGES, APPROVED = '', 'review', 'changes', 'approved'
STATES = (REVIEW, CHANGES, APPROVED)
# Lowest first: what two subtitles merged into one keep.
_RANK = {CHANGES: 0, REVIEW: 1, APPROVED: 2}

MAX_TEXT = 5000
_ID = re.compile(r'[A-Za-z0-9_-]{6,32}')
_TIME = re.compile(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ')

NOTE_FIELDS = ('author', 'author_name', 'at', 'text', 'track', 'reply_to', 'quote', 'quote_start', 'quote_end',
               'resolved', 'resolved_by', 'resolved_at', 'edited_at')
STATE_FIELDS = ('state', 'by', 'by_name', 'at', 'text_hash')


# What a shared project's server must take for notes and states to be
# written in it (docops.FEATURES): one that does not would keep
# 'notes.<id>' as a field of that very name.
FEATURE = 'review'


def can_write():
    """Whether notes may be written in the open project: always, unless it
    is shared through a server that does not take them, or this person
    only watches it (a viewer: collab_state.role)."""
    return collab_state.supports(FEATURE) and collab_state.may('note')


def may_set(state):
    """Whether this person may set review state `state` (NONE: clear one)
    in the open project: an editor in a shared one only marks subtitles to
    review (docops ROLES)."""
    return can_write() and collab_state.may(f'state:{state}')


# --------------------------------------------------------------------------- #
# Who and when                                                                 #
# --------------------------------------------------------------------------- #
def now():
    """This moment, UTC, as notes and states keep it."""
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def new_id():
    """A note's ID: 12 characters of [A-Za-z0-9_-], as chat messages have;
    never starting with "_", which marks a key the app keeps to itself
    (docops.plain drops it: the note would not be sent, nor undone)."""
    while True:
        found = secrets.token_urlsafe(9)
        if not found.startswith('_'):
            return found


def _system_user():
    return os.environ.get('USER') or os.environ.get('USERNAME') or os.environ.get('LOGNAME') or ''


def me():
    """(handle, name) of the person using the app: their subtitld.cc
    account when signed in, else the name they gave, else the computer's
    user name. The handle is '' when not signed in."""
    config = session.CONFIG if isinstance(session.CONFIG, dict) else {}
    account = (config.get('subtitldcc') or {}).get('account') or {}
    handle = str(account.get('handle') or '')
    if handle:
        return handle, str(account.get('name') or handle)
    name = str((config.get('review') or {}).get('author_name') or '').strip() or _system_user()
    return '', name


def is_mine(note, who=None):
    """Whether `note` was written by `who` ((handle, name), this person by
    default): the same handle, or, with no handle on either side, the same
    name."""
    handle, name = who or me()
    if handle or note.get('author'):
        return bool(handle) and note.get('author') == handle
    return bool(name) and note.get('author_name') == name


# --------------------------------------------------------------------------- #
# Tracks and text                                                              #
# --------------------------------------------------------------------------- #
def track_text(cue, track=''):
    """The words of `cue` in `track`: '' the original, else its
    translation into that language."""
    if not track:
        return text_of(cue)
    return text_of((cue.get('translations') or {}).get(track) or '')


def tracks(segments):
    """The tracks of `segments` there is something to review in: '' (the
    original), then each language a subtitle is translated into."""
    found = []
    for cue in reviewed(segments):
        for language in (cue.get('translations') or {}):
            if language and language not in found:
                found.append(language)
    return [''] + sorted(found)


def visible(text):
    """(the words of `text` without its formatting, [the place in `text` of
    each of their characters]): to show a text and quote from it."""
    places = _visible(str(text or ''))
    return ''.join(character for _index, character in places), [index for index, _character in places]


def quote_from_visible(text, start, end):
    """(start, end) in `text` of the characters `start` to `end` of its
    visible words (visible()), or None for none."""
    _words, places = visible(text)
    start, end = max(0, min(start, end)), min(len(places), max(start, end))
    if start >= end:
        return None
    return places[start], places[end - 1] + 1


def text_hash(text):
    return hashlib.sha1(str(text or '').encode('utf-8')).hexdigest()[:12]


# --------------------------------------------------------------------------- #
# Notes                                                                        #
# --------------------------------------------------------------------------- #
def notes(cue):
    """{note ID: note} of `cue` ({} for none)."""
    found = cue.get('notes')
    return found if isinstance(found, dict) else {}


def _thread_of(cue, note_id):
    """The ID of the note that starts the thread `note_id` is in."""
    seen = set()
    while note_id in notes(cue) and notes(cue)[note_id].get('reply_to') in notes(cue) and note_id not in seen:
        seen.add(note_id)
        note_id = notes(cue)[note_id]['reply_to']
    return note_id


def add_note(cue, text, track='', reply_to=None, quote=None, who=None):
    """Write a note on `cue`, about `track`, answering `reply_to` (a note of
    `cue`) if given; `quote` is (start, end) in the track's text. Returns
    the note's ID."""
    handle, name = who or me()
    note = {'author': handle, 'author_name': name, 'at': now(), 'text': str(text or '')[:MAX_TEXT]}
    if not handle:
        note.pop('author')
    if reply_to and reply_to in notes(cue):
        reply_to = _thread_of(cue, reply_to)
        note['reply_to'] = reply_to
        # An answer is about what its thread is about.
        track = notes(cue)[reply_to].get('track') or ''
    if track:
        note['track'] = track
    if quote and not note.get('reply_to'):
        start, end = int(quote[0]), int(quote[1])
        words = track_text(cue, track)
        start, end = max(0, min(start, end)), min(len(words), max(start, end))
        if words[start:end].strip():
            note.update({'quote': words[start:end], 'quote_start': start, 'quote_end': end})
    note_id = new_id()
    while note_id in notes(cue):
        note_id = new_id()
    cue['notes'] = dict(notes(cue), **{note_id: note})
    return note_id


def edit_note(cue, note_id, text):
    """Give note `note_id` new words. Returns whether it is there."""
    note = notes(cue).get(note_id)
    if note is None:
        return False
    cue['notes'] = dict(notes(cue), **{note_id: dict(note, text=str(text or '')[:MAX_TEXT], edited_at=now())})
    return True


def delete_note(cue, note_id):
    """Delete note `note_id`, and its answers when it starts a thread.
    Returns the IDs deleted."""
    gone = {note_id} if note_id in notes(cue) else set()
    gone |= {other for other, note in notes(cue).items() if gone and note.get('reply_to') == note_id}
    kept = {key: note for key, note in notes(cue).items() if key not in gone}
    if kept:
        cue['notes'] = kept
    else:
        cue.pop('notes', None)
    return gone


def resolve(cue, note_id, resolved=True, who=None):
    """Resolve the thread `note_id` is in (or open it again). Returns the
    thread's ID, or None."""
    if note_id not in notes(cue):
        return None
    thread = _thread_of(cue, note_id)
    note = {key: value for key, value in notes(cue)[thread].items()
            if key not in ('resolved', 'resolved_by', 'resolved_at')}
    if resolved:
        handle, name = who or me()
        note.update({'resolved': True, 'resolved_by': handle or name, 'resolved_at': now()})
    cue['notes'] = dict(notes(cue), **{thread: note})
    return thread


def threads(cue, track=None):
    """[(first note's ID, first note, [(ID, answer), ...])] of `cue`, in
    the order they were written; only those about `track` when given ('' the
    original)."""
    found = notes(cue)
    # Written in the same second: in the order they were put in.
    order = {key: number for number, key in enumerate(found)}

    def written(item):
        return item[1].get('at') or '', order[item[0]]

    starts = [(key, note) for key, note in found.items() if not note.get('reply_to') or note['reply_to'] not in found]
    if track is not None:
        starts = [(key, note) for key, note in starts if (note.get('track') or '') == track]
    starts.sort(key=written)
    out = []
    for key, note in starts:
        answers = sorted(((other, answer) for other, answer in found.items() if answer.get('reply_to') == key),
                         key=written)
        out.append((key, note, answers))
    return out


def open_threads(cue, track=None):
    """The threads of `cue` that are not resolved."""
    return [thread for thread in threads(cue, track) if not thread[1].get('resolved')]


def quote_span(cue, note):
    """(start, end) of what `note` quotes in its track's text as it is now:
    where it was, else nearest to it; None when it is gone or there is no
    quote."""
    quote = note.get('quote')
    if not quote:
        return None
    words = track_text(cue, note.get('track') or '')
    start = note.get('quote_start')
    if isinstance(start, int) and words[start:start + len(quote)] == quote:
        return start, start + len(quote)
    places = [match.start() for match in re.finditer(re.escape(quote), words)]
    if not places:
        return None
    best = min(places, key=lambda place: abs(place - start)) if isinstance(start, int) else places[0]
    return best, best + len(quote)


# --------------------------------------------------------------------------- #
# States                                                                       #
# --------------------------------------------------------------------------- #
def states(cue):
    """{track: state entry} of `cue` ({} for none)."""
    found = cue.get('review')
    return found if isinstance(found, dict) else {}


def set_state(cue, state, track='', who=None):
    """Set `cue`'s review state in `track` (NONE clears it). Returns the
    entry, or None when cleared."""
    if state not in STATES:
        kept = {key: entry for key, entry in states(cue).items() if key != track}
        if kept:
            cue['review'] = kept
        else:
            cue.pop('review', None)
        return None
    handle, name = who or me()
    entry = {'state': state, 'by': handle or name, 'by_name': name, 'at': now(),
             'text_hash': text_hash(track_text(cue, track))}
    cue['review'] = dict(states(cue), **{track: entry})
    return entry


def state_of(cue, track=''):
    """`cue`'s review state in `track` as it stands: an approved subtitle
    whose text changed since is REVIEW again."""
    entry = states(cue).get(track)
    if not isinstance(entry, dict) or entry.get('state') not in STATES:
        return NONE
    if entry['state'] == APPROVED and entry.get('text_hash') != text_hash(track_text(cue, track)):
        return REVIEW
    return entry['state']


def edited_since_approved(cue, track=''):
    entry = states(cue).get(track)
    return (isinstance(entry, dict) and entry.get('state') == APPROVED
            and entry.get('text_hash') != text_hash(track_text(cue, track)))


# --------------------------------------------------------------------------- #
# The project                                                                  #
# --------------------------------------------------------------------------- #
def reviewed(segments):
    """The cues review is about: subtitles (marks and titles are left out)."""
    return cue_kinds.subtitles(segments)


def progress(segments, track=''):
    """{'total', NONE, REVIEW, CHANGES, APPROVED, 'open_notes'} of the
    subtitles in `segments`, in `track`."""
    counts = {'total': 0, NONE: 0, REVIEW: 0, CHANGES: 0, APPROVED: 0, 'open_notes': 0}
    for cue in reviewed(segments):
        counts['total'] += 1
        counts[state_of(cue, track)] += 1
        counts['open_notes'] += len(open_threads(cue, track))
    return counts


def needs_attention(cue, track=''):
    """Whether `cue` has an open note or changes asked in `track`."""
    return bool(open_threads(cue, track)) or state_of(cue, track) == CHANGES


def next_cue(segments, after, track='', test=needs_attention, backwards=False):
    """The first subtitle after (or before) time `after` for which `test`
    holds, going round to the other end; None if there is none."""
    cues = sorted((cue for cue in reviewed(segments) if test(cue, track)), key=lambda cue: cue['start'])
    if not cues:
        return None
    if backwards:
        earlier = [cue for cue in cues if cue['start'] < after - 1e-6]
        return earlier[-1] if earlier else cues[-1]
    later = [cue for cue in cues if cue['start'] > after + 1e-6]
    return later[0] if later else cues[0]


def not_approved(cue, track=''):
    return state_of(cue, track) != APPROVED


# --------------------------------------------------------------------------- #
# Cutting and joining                                                          #
# --------------------------------------------------------------------------- #
def merge_into(first, second):
    """Give `first` the notes and states of `second`, which is joined into
    it: every note, and in each track the lower of the two states (a track
    only one of them has a state in keeps none: half of it is not
    reviewed). The joined text no longer matches an approval, so approved
    tracks read as to review (`state_of`)."""
    if notes(second):
        joined = dict(notes(first))
        for key, note in notes(second).items():
            while key in joined:
                key = new_id()
            joined[key] = note
        first['notes'] = joined
    if states(first) or states(second):
        kept = {}
        for track in set(states(first)) & set(states(second)):
            one, other = states(first)[track], states(second)[track]
            if not isinstance(one, dict) or not isinstance(other, dict):
                continue
            kept[track] = min((one, other), key=lambda entry: _RANK.get(entry.get('state'), -1))
        if kept:
            first['review'] = kept
        else:
            first.pop('review', None)


# --------------------------------------------------------------------------- #
# Reading back what a file holds                                               #
# --------------------------------------------------------------------------- #
def clean_note(note):
    """A note as a file gave it, with only what a note holds, or None."""
    if not isinstance(note, dict) or not str(note.get('text') or '').strip():
        return None
    out = {}
    for key in ('author', 'author_name', 'track', 'reply_to', 'quote', 'resolved_by'):
        if isinstance(note.get(key), str) and note[key]:
            out[key] = note[key]
    out['text'] = str(note['text'])[:MAX_TEXT]
    for key in ('at', 'resolved_at', 'edited_at'):
        if isinstance(note.get(key), str) and _TIME.fullmatch(note[key]):
            out[key] = note[key]
    out.setdefault('at', '')
    for key in ('quote_start', 'quote_end'):
        if isinstance(note.get(key), int) and not isinstance(note.get(key), bool) and note[key] >= 0:
            out[key] = note[key]
    if note.get('resolved') is True:
        out['resolved'] = True
    return out


def clean_notes(found):
    """{ID: note} as a file gave them: bad IDs replaced, answers to a note
    not there made threads of their own."""
    out = {}
    for key, note in (found.items() if isinstance(found, dict) else ()):
        note = clean_note(note)
        if note is None:
            continue
        if not isinstance(key, str) or not _ID.fullmatch(key) or key in out:
            key = new_id()
        out[key] = note
    for note in out.values():
        if note.get('reply_to') and (note['reply_to'] not in out or out[note['reply_to']].get('reply_to')):
            note.pop('reply_to')
    return out


def clean_states(found):
    """{track: entry} as a file gave them, only the entries that make sense."""
    out = {}
    for track, entry in (found.items() if isinstance(found, dict) else ()):
        if not isinstance(track, str) or not isinstance(entry, dict) or entry.get('state') not in STATES:
            continue
        out[track] = {key: str(entry[key]) for key in STATE_FIELDS if isinstance(entry.get(key), str)}
    return out


SETTINGS_DEFAULTS = {'approve_needs_check': False}


def settings():
    """The project's review settings (SUBTITLE.review_settings), with the
    defaults for what it does not set."""
    found = getattr(session.SUBTITLE, 'review_settings', None) if session.SUBTITLE is not None else None
    return dict(SETTINGS_DEFAULTS, **(found if isinstance(found, dict) else {}))


def clean_settings(found):
    """Project settings as a file gave them: only the known ones, of the
    right type; None when nothing is left."""
    if not isinstance(found, dict):
        return None
    out = {key: found[key] for key, default in SETTINGS_DEFAULTS.items()
           if key in found and type(found[key]) is type(default)}
    return out or None


# --------------------------------------------------------------------------- #
# Notes in other formats (ASS Comment lines, WebVTT NOTE blocks, TTML         #
# ttm:desc): written when an export asks, read back as notes                  #
# --------------------------------------------------------------------------- #
def export_lines(cue, tracks=('',)):
    """`cue`'s open threads in `tracks` as other formats write notes: one
    text each, "Name: text" (what it quotes in quotation marks before it),
    its answers a line each, "↳ Name: text"; with more than one track, a
    translation's named first, "[pt-br]"."""
    tracks = list(tracks)
    out = []

    def said(note):
        who = str(note.get('author_name') or note.get('author') or '').strip()
        text = ' '.join(str(note.get('text') or '').split())
        if note.get('quote'):
            text = f'“{" ".join(str(note["quote"]).split())}” — {text}'
        return f'{who}: {text}' if who else text

    for track in tracks:
        for _thread_id, first, answers in open_threads(cue, track):
            lines = [('[' + track + '] ' if track and len(tracks) > 1 else '') + said(first)]
            lines += [f'↳ {said(answer)}' for _answer_id, answer in answers]
            out.append('\n'.join(line for line in lines if line.strip()))
    return [text for text in out if text.strip()]


def attach_read_notes(segments, found, nearest=True):
    """Put the notes a file had, `found` as [(start, end, text)] (end None
    for "the cue that follows"), on the subtitles of `segments`: a note
    with times on the subtitle with the same times, else the one it starts
    in, else (`nearest`) the nearest; one with no end on the first subtitle
    starting at or after its start, else the last. Each is a note of the
    person opening the file, written as the file has it."""
    cues = [cue for cue in segments if cue_kinds.kind_of(cue) == cue_kinds.SUBTITLE]
    if not cues:
        return 0
    cues.sort(key=lambda cue: (float(cue.get('start', 0)), float(cue.get('end', 0))))
    who = me()
    count = 0
    for start, end, text in found:
        text = '\n'.join(line.rstrip() for line in str(text or '').split('\n')).strip()
        if not text:
            continue
        start = float(start)
        if end is None:
            cue = next((cue for cue in cues if float(cue['start']) >= start - 1e-3), cues[-1])
        else:
            cue = next((cue for cue in cues if abs(float(cue['start']) - start) < 1e-3
                        and abs(float(cue['end']) - float(end)) < 1e-3), None) \
                or next((cue for cue in cues if float(cue['start']) - 1e-3 <= start < float(cue['end'])), None)
            if cue is None and nearest:
                cue = min(cues, key=lambda cue: abs(float(cue['start']) - start))
        if cue is None:
            continue
        add_note(cue, text, who=who)
        count += 1
    return count
