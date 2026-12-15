"""Changes to a subtitle document

A document is a dict of three parts:

    {'segments': [subtitle dict, ...],    # each with a stable 'id' (modules.cue_ids)
     'speakers': {name: speaker dict},
     'meta': {'language': ..., ...}}      # only META_FIELDS are its document's

A change ("op") is a small JSON-able dict naming one subtitle, speaker or
document field and what to do with it:

    {'op': 'cue.insert', 'cue': {...}}                      # with its 'id'
    {'op': 'cue.delete', 'id': ...}
    {'op': 'cue.set', 'id': ..., 'field': ..., 'value': ...}
    {'op': 'cue.unset', 'id': ..., 'field': ...}
    {'op': 'speaker.insert', 'name': ..., 'speaker': {...}}
    {'op': 'speaker.delete', 'name': ...}
    {'op': 'speaker.set', 'name': ..., 'field': ..., 'value': ...}
    {'op': 'speaker.unset', 'name': ..., 'field': ...}
    {'op': 'meta.set', 'field': ..., 'value': ...}
    {'op': 'meta.unset', 'field': ...}

A subtitle's translations change one language at a time: the field
'translations.pt-br' is that language's text. So do its review notes and
states (Subtitld's modules.review), one note or one track at a time:
'notes.<note id>' is a note, 'review.pt-br' that track's state ('review.'
alone, an empty key, the original's). A list of changes is applied
together, and `apply` returns the list that undoes it.

What a document holds is only what collaborators share: keys starting with
'_' (at any depth) are the app's runtime data, and so are a speaker's
picture and its bytes (SPEAKER_RUNTIME), which travel as media. A file's
place on someone's computer (LOCAL_KEYS: a dub's "path" and "raw_path", at
any depth) is theirs alone: a dub names its files by content ("hash",
"raw_hash"), and each app finds or fetches its own copy.

In a shared project each person has a role (ROLES), and `apply` given one
refuses a change that role may not make (`Refused`), with the same rule
on the server and in the app:

    viewer    nothing (watches and chats)
    reviewer  notes and review states only
    editor    everything but setting a state other than "to review", and
              the document's review settings
    owner     everything

For everyone, a note's words change or go only by its author (resolving
it and opening it again are anyone's), and a new note or state is the
sender's own: its 'author' or 'by' is their handle. A note or state the
document already holds somewhere else (moved, as joining two subtitles
does) or held before (`seen`: an undo) may be put back by anyone whose
role writes notes or states.

Pure Python, standard library only: the subtitld.cc server and Subtitld apply
the same changes with this same module. Its home is the subtitld.cc
repository (packages/collab); Subtitld bundles a copy as modules/docops.py,
made with packages/collab/copy_into_subtitld.py. Change it there, then copy.
"""

import copy
from bisect import bisect

# The document's own fields. "review_settings": how review works in it (Subtitld's modules.review).
# "glossaries": copies of the glossaries the project uses, their terms and all (Subtitld's modules.glossary).
META_FIELDS = ("language", "source_language", "translations", "review_settings", "glossaries")
SPEAKER_RUNTIME = ("image", "image_bytes")
LOCAL_KEYS = ("path", "raw_path")
# A subtitle's fields changed one key at a time, as 'field.key'.
SPLIT_FIELDS = ("translations", "notes", "review")
# What this module's changes can carry beyond the first version: the server says so to the apps that
# connect (its welcome), and an app writes such changes only to a server that knows them. "review": notes
# and review states one at a time (SPLIT_FIELDS); a server without it would keep 'notes.<id>' as a field
# of that very name. "glossaries": the document's field "glossaries" (META_FIELDS); a server without it keeps
# changes to it but leaves it out of the document it gives a newcomer.
FEATURES = ("review", "glossaries")
# Split fields a subtitle has none of when the last key goes: a subtitle without notes has no 'notes'.
# (Translations stay, emptied: the app reads them as a set that is there.)
PRUNED_FIELDS = ("notes", "review")

# Roles in a shared project, least first.
VIEWER, REVIEWER, EDITOR, OWNER = "viewer", "reviewer", "editor", "owner"
ROLES = (VIEWER, REVIEWER, EDITOR, OWNER)
# A note's fields anyone may change: resolving it, opening it again.
RESOLVE_FIELDS = ("resolved", "resolved_by", "resolved_at")


class OpError(ValueError):
    """A change that does not fit the document: its subtitle or speaker is
    not there, or is there already."""


class Refused(ValueError):
    """A change the sender's role may not make. `reason` says which rule:
    "viewer", "reviewer" (not a note or state), "state" (an editor setting a
    state other than "to review"), "settings" (the review settings, the
    owner's), "not_yours" (another person's note, or a note or state in
    someone else's name)."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def action_of(op, handle=""):
    """What `op` does, as `may` names it: "note", "state:<state>" (a state
    set in `handle`'s name; one in someone else's, moved or put back, and
    clearing one are "state:"), "settings" or "edit"."""
    if not isinstance(op, dict):
        return "edit"
    if op.get("op") in ("meta.set", "meta.unset") and op.get("field") == "review_settings":
        return "settings"
    field = op.get("field")
    if op.get("op") not in ("cue.set", "cue.unset") or not isinstance(field, str):
        return "edit"
    head, dot, _key = field.partition(".")
    if head == "notes":
        return "note"
    if head != "review":
        return "edit"
    value = op.get("value")
    if op["op"] == "cue.set" and dot and isinstance(value, dict) and handle and value.get("by") == handle:
        return f"state:{value.get('state')}"
    return "state:"


def refusal(role, ops, handle=""):
    """Why `role` may not make `ops`, by what each does (`action_of`), or
    None. What the app can tell before sending: whose notes and where a
    state came from are the server's to check (`apply` with a role)."""
    for op in ops:
        action = action_of(op, handle)
        if may(role, action):
            continue
        if role not in ROLES or role == VIEWER:
            return VIEWER
        if action == "settings":
            return "settings"
        return "state" if action.startswith("state:") else REVIEWER
    return None


def may(role, action):
    """Whether `role` may do `action` at all: "edit" (text, times, anything
    but notes and states), "note", "state:<state>" ("state:" alone clears
    one), "settings". No role (a project not shared): everything."""
    if role is None or role == OWNER:
        return True
    if role == VIEWER:
        return False
    if action in ("note", "state:", "state:review"):
        return True
    if action.startswith("state:"):
        return role == REVIEWER
    if action == "settings":
        return False
    return role == EDITOR


def plain(value):
    """`value` as a document holds it: a deep copy without runtime keys or local paths."""
    if isinstance(value, dict):
        return {
            key: plain(item)
            for key, item in value.items()
            if not (isinstance(key, str) and (key.startswith("_") or key in LOCAL_KEYS))
        }
    if isinstance(value, (list, tuple)):
        return [plain(item) for item in value]
    return value


def plain_speaker(speaker):
    if not isinstance(speaker, dict):
        return {}
    return {key: value for key, value in plain(speaker).items() if key not in SPEAKER_RUNTIME}


def snapshot(segments, speakers, meta):
    """A document copied from live state, as a document holds it."""
    return {
        "segments": [plain(segment) for segment in segments or []],
        "speakers": {name: plain_speaker(speaker) for name, speaker in (speakers or {}).items()},
        "meta": {field: plain(meta[field]) for field in META_FIELDS if field in (meta or {})},
    }


# --------------------------------------------------------------------------- #
# Applying                                                                     #
# --------------------------------------------------------------------------- #
def _find(segments, sid):
    for index, segment in enumerate(segments):
        if segment.get("id") == sid:
            return index, segment
    return None, None


def _get(target, field):
    """(present, value) of `field` in `target`, 'field.key' one level down."""
    head, dot, key = field.partition(".")
    if dot and head in SPLIT_FIELDS:
        inner = target.get(head)
        if not isinstance(inner, dict) or key not in inner:
            return False, None
        return True, inner[key]
    if field not in target:
        return False, None
    return True, target[field]


def _put(target, field, value):
    head, dot, key = field.partition(".")
    if dot and head in SPLIT_FIELDS:
        inner = target.get(head)
        if not isinstance(inner, dict):
            inner = target[head] = {}
        inner[key] = copy.deepcopy(value)
    else:
        target[field] = copy.deepcopy(value)


def _drop(target, field):
    head, dot, key = field.partition(".")
    if dot and head in SPLIT_FIELDS:
        inner = target.get(head)
        if isinstance(inner, dict):
            inner.pop(key, None)
            if not inner and head in PRUNED_FIELDS:
                target.pop(head, None)
    else:
        target.pop(field, None)


def _undo_field(kind, ref, target, field):
    """The change that puts `field` of `target` back as it is now."""
    head, dot, key = field.partition(".")
    if dot and head in SPLIT_FIELDS and not isinstance(target.get(head), dict):
        # No translations yet: undoing the first one leaves none, not an
        # empty set of them.
        field = head
    present, value = _get(target, field)
    if present:
        return {"op": f"{kind}.set", **ref, "field": field, "value": copy.deepcopy(value)}
    return {"op": f"{kind}.unset", **ref, "field": field}


def _apply_one(document, op):
    """Apply `op` in place; return the change that undoes it."""
    kind = op.get("op")
    segments = document["segments"]

    if kind == "cue.insert":
        cue = op["cue"]
        if not cue.get("id"):
            raise OpError("A subtitle to insert needs an id")
        if _find(segments, cue["id"])[1] is not None:
            raise OpError(f"Subtitle {cue['id']} is there already")
        new = copy.deepcopy(cue)
        # In time order, after any starting at the same time (as
        # modules.subtitles.add_subtitle places a new one).
        index = bisect([segment.get("start", 0.0) for segment in segments], new.get("start", 0.0))
        segments.insert(index, new)
        return {"op": "cue.delete", "id": cue["id"]}

    if kind in ("cue.delete", "cue.set", "cue.unset"):
        index, segment = _find(segments, op.get("id"))
        if segment is None:
            raise OpError(f"Subtitle {op.get('id')} is not there")
        if kind == "cue.delete":
            del segments[index]
            return {"op": "cue.insert", "cue": plain(segment)}
        field = op["field"]
        if field == "id":
            raise OpError("A subtitle's id does not change")
        undo = _undo_field("cue", {"id": op["id"]}, segment, field)
        if kind == "cue.set":
            _put(segment, field, op["value"])
        else:
            _drop(segment, field)
        return undo

    speakers = document["speakers"]
    if kind == "speaker.insert":
        if op["name"] in speakers:
            raise OpError(f"Speaker {op['name']} is there already")
        speakers[op["name"]] = copy.deepcopy(op.get("speaker") or {})
        return {"op": "speaker.delete", "name": op["name"]}

    if kind in ("speaker.delete", "speaker.set", "speaker.unset"):
        speaker = speakers.get(op.get("name"))
        if speaker is None:
            raise OpError(f"Speaker {op.get('name')} is not there")
        if kind == "speaker.delete":
            del speakers[op["name"]]
            return {"op": "speaker.insert", "name": op["name"], "speaker": plain_speaker(speaker)}
        field = op["field"]
        undo = _undo_field("speaker", {"name": op["name"]}, speaker, field)
        if kind == "speaker.set":
            _put(speaker, field, op["value"])
        else:
            _drop(speaker, field)
        return undo

    if kind in ("meta.set", "meta.unset"):
        meta = document["meta"]
        field = op["field"]
        undo = _undo_field("meta", {}, meta, field)
        if kind == "meta.set":
            _put(meta, field, op["value"])
        else:
            _drop(meta, field)
        return undo

    raise OpError(f"Unknown change {kind!r}")


def apply(document, ops, role=None, handle="", seen=None):
    """Apply `ops`, in order, to `document` in place. Returns the changes that
    undo them (apply those to get the document back). Raises OpError on a
    change that does not fit, leaving the ones before it applied.

    With a `role`, each change is checked first and one that role may not
    make raises Refused, likewise; `handle` is the sender's, and `seen(cue
    id, field, value)` says whether the document held that note or state
    before (its history: undoing puts back what was)."""
    if role is not None:
        context = _Context(document, ops, role, handle, seen)
    undo = []
    for op in ops:
        if role is not None:
            context.check(op)
        undo.append(_apply_one(document, op))
    undo.reverse()
    return undo


# --------------------------------------------------------------------------- #
# Roles                                                                        #
# --------------------------------------------------------------------------- #
def _key(value):
    return repr(_sorted(value))


def _sorted(value):
    if isinstance(value, dict):
        return tuple(sorted((str(key), _sorted(item)) for key, item in value.items()))
    if isinstance(value, (list, tuple)):
        return tuple(_sorted(item) for item in value)
    return value


class _Context:
    """What checking a batch needs: where each note and state of the
    document and of the subtitles the batch inserts is, and which notes the
    batch deletes."""

    def __init__(self, document, ops, role, handle, seen):
        if role not in ROLES:
            raise Refused(VIEWER)
        self.document, self.role, self.handle, self.seen = document, role, handle or "", seen
        self.where = {}  # (head, entry key) -> {subtitle ids holding it}
        for segment in document.get("segments") or []:
            self._index(segment)
        for op in ops:
            if isinstance(op, dict) and op.get("op") == "cue.insert" and isinstance(op.get("cue"), dict):
                self._index(op["cue"])
        self.deleting = set()
        for op in ops:
            for _kind, sid, head, key, _value in self._split(op):
                if head == "notes" and _kind == "cue.unset":
                    self.deleting.add((sid, key))

    def _index(self, segment):
        for head in ("notes", "review"):
            entries = segment.get(head)
            if isinstance(entries, dict):
                for entry in entries.values():
                    self.where.setdefault((head, _key(entry)), set()).add(segment.get("id"))

    def _segment(self, sid):
        return _find(self.document.get("segments") or [], sid)[1]

    def _split(self, op):
        """[(kind, subtitle id, head, key, value)]: `op` as changes to one
        note or state each, when it changes notes or states."""
        if not isinstance(op, dict) or op.get("op") not in ("cue.set", "cue.unset"):
            return []
        field = op.get("field")
        if not isinstance(field, str):
            return []
        head, dot, key = field.partition(".")
        if head not in ("notes", "review"):
            return []
        sid, kind = op.get("id"), op["op"]
        if dot:
            return [(kind, sid, head, key, op.get("value"))]
        # The whole field at once: each of its entries.
        segment = self._segment(sid)
        now = (segment or {}).get(head)
        now = now if isinstance(now, dict) else {}
        new = op.get("value") if kind == "cue.set" and isinstance(op.get("value"), dict) else {}
        return [("cue.set", sid, head, inner, value) for inner, value in new.items()] + [
            ("cue.unset", sid, head, inner, None) for inner in now if inner not in new
        ]

    def check(self, op):
        role = self.role
        if role == VIEWER:
            raise Refused(VIEWER)
        parts = self._split(op)
        if not parts:
            if (
                isinstance(op, dict)
                and op.get("field") == "review_settings"
                and op.get("op", "").startswith("meta.")
            ):
                if role != OWNER:
                    raise Refused("settings")
            elif role == REVIEWER:
                raise Refused(REVIEWER)
            return
        for kind, sid, head, key, value in parts:
            segment = self._segment(sid)
            entries = (segment or {}).get(head)
            current = entries.get(key) if isinstance(entries, dict) else None
            if kind == "cue.set" and current is not None and value == current:
                continue
            if head == "notes":
                self._note(kind, sid, key, current, value)
            else:
                self._state(kind, sid, key, value)

    def _held(self, head, sid, field, value, elsewhere_only=False):
        """Whether the document holds `value` (or a subtitle the batch
        inserts does), or held it before."""
        places = self.where.get((head, _key(value)), set())
        if (places - {sid}) if elsewhere_only else places:
            return True
        return not elsewhere_only and self.seen is not None and bool(self.seen(sid, field, value))

    def _note(self, kind, sid, key, current, value):
        handle, field = self.handle, f"notes.{key}"
        if kind == "cue.unset":
            if current is None or not isinstance(current, dict):
                return
            if handle and current.get("author") == handle:
                return
            # Moved: it is in another subtitle (joining two puts theirs into one, undoing it takes them out).
            if self._held("notes", sid, field, current, elsewhere_only=True):
                return
            # An answer in a thread its author deletes with the thread.
            start = (self._segment(sid) or {}).get("notes", {}).get(current.get("reply_to") or "")
            if (
                (sid, current.get("reply_to")) in self.deleting
                and isinstance(start, dict)
                and handle
                and (start.get("author") == handle)
            ):
                return
            raise Refused("not_yours")
        if not isinstance(value, dict):
            raise Refused("not_yours")
        if self._note_allowed(current, value) or self._held("notes", sid, field, value):
            return
        raise Refused("not_yours")

    def _note_allowed(self, current, value):
        """A new note in the sender's name, or a change to a note that is
        theirs, or resolving or opening one again."""
        handle = self.handle
        if not isinstance(current, dict):
            return bool(handle) and value.get("author") == handle
        if value.get("author") != current.get("author"):
            return False
        words = {k: v for k, v in value.items() if k not in RESOLVE_FIELDS}
        if words != {k: v for k, v in current.items() if k not in RESOLVE_FIELDS} and not (
            handle and current.get("author") == handle
        ):
            return False
        return not (
            value.get("resolved")
            and value.get("resolved_by") != handle
            and ({k: value.get(k) for k in RESOLVE_FIELDS} != {k: current.get(k) for k in RESOLVE_FIELDS})
        )

    def _state(self, kind, sid, key, value):
        if kind == "cue.unset":
            return  # clearing a state: anyone who writes states
        if not isinstance(value, dict):
            raise Refused("not_yours")
        if self.handle and value.get("by") == self.handle and may(self.role, f"state:{value.get('state')}"):
            return
        if self._held("review", sid, f"review.{key}", value):
            return
        raise Refused("not_yours" if value.get("by") != self.handle else "state")


# --------------------------------------------------------------------------- #
# Diffing                                                                      #
# --------------------------------------------------------------------------- #
def _diff_fields(kind, ref, old, new, runtime=()):
    """Changes making the fields of `old` (as a document holds them) those of
    `new` (live)."""
    ops = []
    keys = [key for key in new if not (isinstance(key, str) and key.startswith("_")) and key not in runtime]
    for key in keys:
        if key == "id":
            continue
        value = new[key]
        if key in old and old[key] == value:
            continue
        if not isinstance(value, (str, int, float, bool, type(None))):
            value = plain(value)
        # One key at a time, the first ones too for fields that two people may start at once (notes).
        if (
            key in SPLIT_FIELDS
            and isinstance(value, dict)
            and (isinstance(old.get(key), dict) or (key in PRUNED_FIELDS and key not in old))
        ):
            before = old.get(key) or {}
            for inner, text in value.items():
                if inner not in before or before[inner] != text:
                    ops.append({"op": f"{kind}.set", **ref, "field": f"{key}.{inner}", "value": text})
            for inner in before:
                if inner not in value:
                    ops.append({"op": f"{kind}.unset", **ref, "field": f"{key}.{inner}"})
        elif key not in old or old[key] != value:
            ops.append({"op": f"{kind}.set", **ref, "field": key, "value": value})
    for key in old:
        if key != "id" and key not in keys:
            if key in PRUNED_FIELDS and isinstance(old[key], dict) and old[key]:
                # Its last ones gone: each of them, so as not to take a collaborator's new one with them.
                ops.extend({"op": f"{kind}.unset", **ref, "field": f"{key}.{inner}"} for inner in old[key])
            else:
                ops.append({"op": f"{kind}.unset", **ref, "field": key})
    return ops


def diff(old, segments, speakers, meta):
    """The changes that turn document `old` into the live state given.

    `old` is a document as `snapshot` makes it; the live state is what the
    app holds (runtime keys and all). Every live subtitle needs an id."""
    ops = []

    old_by_id = {segment["id"]: segment for segment in old["segments"]}
    new_ids = set()
    for segment in segments:
        sid = segment["id"]
        new_ids.add(sid)
        before = old_by_id.get(sid)
        if before is None:
            ops.append({"op": "cue.insert", "cue": plain(segment)})
        else:
            ops.extend(_diff_fields("cue", {"id": sid}, before, segment))
    deleted = [{"op": "cue.delete", "id": sid} for sid in old_by_id if sid not in new_ids]

    for name, speaker in speakers.items():
        before = old["speakers"].get(name)
        if before is None:
            ops.append({"op": "speaker.insert", "name": name, "speaker": plain_speaker(speaker)})
        else:
            ops.extend(
                _diff_fields(
                    "speaker",
                    {"name": name},
                    before,
                    speaker if isinstance(speaker, dict) else {},
                    SPEAKER_RUNTIME,
                )
            )
    for name in old["speakers"]:
        if name not in speakers:
            ops.append({"op": "speaker.delete", "name": name})

    live_meta = {field: meta[field] for field in META_FIELDS if field in meta}
    ops.extend(_diff_fields("meta", {}, old["meta"], live_meta))

    return deleted + ops
