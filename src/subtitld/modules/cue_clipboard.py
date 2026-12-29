"""Copying a cue and pasting it at another time: a subtitle, a mark, a title
or a video layer (modules.cue_kinds), with everything that makes it what it
is: its text and times inside it, its look, its keyframes, its dubs.

A copied cue is JSON (`dump`, `load`), so it can be pasted into another
project or another window of Subtitld, and is the same whatever happens to
the cue it was copied from. The interface keeps it in the system's clipboard
as MIME, with its words beside it as text.

What is pasted is a cue of its own: a new id, dubs of their own over the
same files, no review notes or states (they are about the other one), and
not locked. It has the length of the one copied, and changes no other cue:
subtitles may overlap, and a video layer goes on a layer where it has room.
"""

import json
import math
import secrets

from subtitld.modules import cue_ids, cue_kinds, history, session, subtitles

MIME = 'application/x-subtitld-cue+json'
# What stays with the cue copied.
_ITS_OWN = ('id', 'notes', 'review', 'locked')


def _plain(value):
    """`value` as JSON holds it, without the app's runtime data (the keys
    that start with '_', at any depth)."""
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items() if isinstance(key, str) and not key.startswith('_')}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if hasattr(value, 'tolist'):        # a NumPy number or array
        return value.tolist()
    return value


def dump(cue):
    """`cue` as it is copied, a string."""
    return json.dumps({'cue': {key: value for key, value in _plain(cue).items() if key not in _ITS_OWN}},
                      ensure_ascii=False)


def load(text):
    """The cue in a string `dump` made, or None for anything else."""
    try:
        cue = json.loads(text)['cue']
        start, end = float(cue['start']), float(cue['end'])
    except (KeyError, TypeError, ValueError):
        return None
    if not (math.isfinite(start) and math.isfinite(end) and end >= start):
        return None
    if not isinstance(cue.get('text', ''), (str, list)) or not isinstance(cue.get('dubbing') or [], list):
        return None
    return {key: value for key, value in cue.items() if key not in _ITS_OWN}


def _free(kind, layer, start, end):
    """Whether no video layer (or title, as `kind` says) on `layer` shows between `start` and `end`."""
    return not any(cue_kinds.layer_of(cue) == layer and cue['start'] < end and start < cue['end']
                   for cue in cue_kinds.of_kind(session.SUBTITLE.segments, kind))


def paste(cue, position, safe=(0.1, 0.1)):
    """Put a copy of `cue` (from `load`) in the project from `position`, one
    undo step; the new cue. `safe`: the safe margins, for one that follows a
    guide (modules.guides)."""
    history.history_append(session.SUBTITLE.segments)
    cue = _plain(cue)
    moved = position - cue['start']
    cue.update(id=cue_ids.new_id(), start=position, end=cue['end'] + moved, text=cue.get('text', ''))

    dubs = [dub for dub in cue.get('dubbing') or [] if isinstance(dub, dict)]
    for dub in dubs:
        # A dub's times are the media's, not the subtitle's; the audio engine
        # tells one from another by its uid.
        dub['uid'] = secrets.token_hex(4)
        for key in ('start', 'end'):
            if key in dub:
                dub[key] += moved
    if 'dubbing' in cue:
        cue['dubbing'] = dubs

    kind = cue_kinds.kind_of(cue)
    if kind in (cue_kinds.VIDEO, cue_kinds.TITLE) \
            and not _free(kind, cue_kinds.layer_of(cue), cue['start'], cue['end']):
        cue['layer'] = cue_kinds.layer_for_new(session.SUBTITLE.segments, cue['start'], cue['end'], kind)
    if kind == cue_kinds.SUBTITLE and session.SPEAKERS and cue.get('speaker') not in session.SPEAKERS:
        cue.pop('speaker', None)        # from another project, which has that speaker
    cue = subtitles._insert(cue)

    from subtitld.modules import guides
    if guides.guide_id(cue):
        # What it follows is somewhere else at this time, as when it is moved.
        guides.refresh_moved([cue], session.SUBTITLE.segments, safe)
    return cue
