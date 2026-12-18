"""A shared project's co-editing state

A project shared through subtitld.cc for live co-editing remembers, in its
.usfx:

    collab.json     which shared document it is (`doc`, on `server`), the
                    server's change number its copy is up to (`seq`) and
                    what the server last said it takes beyond the first
                    version of the changes (`features`, docops.FEATURES),
                    and this person's role in it and handle as it last said
                    (`role`, `handle`; docops ROLES: what they may change)
    collab-base.json  the document as of that change, as the server has it
                    (`base`): what the server's later changes are applied to
    pending.jsonl   the changes made here that the server has not yet
                    confirmed, one batch per line, oldest first
    chat.json       the editors' chat as this person has it, only when they
                    chose to keep it in the project (`save_chat`;
                    modules.collab_chat)

so that changes made offline, or before a crash, are sent when it is next
connected. Each batch is {'client_op_id', 'base_seq', 'ops'}: an ID the
server knows it by if it arrives twice, the change number it was made on top
of, and the changes (modules.docops).

While a project is shared, every batch the journal records is queued here,
undo and redo included; changes that come from the server are applied
inside `remote()` and are not.
"""

import contextlib
import copy
import json
import secrets

from subtitld.modules import collab_chat, docops, journal

VERSION = 1
STATE_MEMBER = 'collab.json'
BASE_MEMBER = 'collab-base.json'
PENDING_MEMBER = 'pending.jsonl'
CHAT_MEMBER = 'chat.json'

# Names the batches made in this run of the app: with a counter, unique.
_RUN = secrets.token_hex(6)

# share_media: the person lets collaborators get this project's media from this computer (on by default;
# they can turn it off). share_renders: video layer renders go between this computer and the collaborators,
# both ways (on by default; off, each computer makes its own).
# chat: the editors' chat as this app has it (modules.collab_chat), chat_outbox: messages not sent yet,
# chat_read: when this person last read it (ms), save_chat: keep the chat in the project file (off by default).
# features: what the server said it takes in its last welcome (docops.FEATURES); [] until it has said.
# role: this person's in the project as the server last said (docops ROLES); None: a server without roles, or
# not said yet (everything goes, the server decides). handle: theirs, as the server knows them.
STATE = {'doc': None, 'server': None, 'seq': 0, 'base': None, 'pending': [], 'share_media': True,
         'share_renders': True,
         'chat': [], 'chat_outbox': [], 'chat_read': 0, 'save_chat': False, 'features': [], 'role': None,
         'handle': ''}
_counter = 0
_muted = 0
# What the project file being opened holds, until its open is done.
_opened = None


def shared():
    """Whether the open project is shared for co-editing."""
    return bool(STATE.get('doc'))


def start(doc, server, seq=0, base=None):
    """The open project is now shared document `doc` on `server`, as of the
    server's change `seq`, when its document was `base` (a docops document;
    None until the server sends it)."""
    STATE.update({'doc': doc, 'server': server, 'seq': int(seq), 'base': copy.deepcopy(base), 'pending': [],
                  'share_media': True, 'share_renders': True, 'chat': [], 'chat_outbox': [], 'chat_read': 0,
                  'save_chat': False,
                  'features': [], 'role': None, 'handle': ''})


def clear():
    """The open project is not shared (any more)."""
    STATE.update({'doc': None, 'server': None, 'seq': 0, 'base': None, 'pending': [], 'share_media': True,
                  'share_renders': True,
                  'chat': [], 'chat_outbox': [], 'chat_read': 0, 'save_chat': False, 'features': [],
                  'role': None, 'handle': ''})


def supports(feature):
    """Whether changes of `feature` (docops.FEATURES) may be made: always
    in a project that is not shared; in a shared one, when its server said
    it takes them (the last time it was connected, if offline now)."""
    return not shared() or feature in (STATE.get('features') or ())


def role():
    """This person's role in the open shared project (docops ROLES), or
    None: not shared, or no role said (everything goes)."""
    return STATE.get('role') if shared() else None


def may(action):
    """Whether this person may do `action` (docops.may: "edit", "note",
    "state:<state>", "settings") in the open project."""
    return docops.may(role(), action)


def queue(ops, store=None):
    """Queue a batch of changes made here, to be sent (into `store`, the
    project's shared state; the session's when not given)."""
    global _counter
    store = STATE if store is None else store
    _counter += 1
    store['pending'].append({'client_op_id': f'{_RUN}-{_counter}', 'base_seq': store['seq'],
                             'ops': copy.deepcopy(ops)})


# Fields of the document a server takes only when it says so in its welcome (docops.FEATURES): field -> feature.
META_FEATURES = {'glossaries': 'glossaries'}


def unsupported(op):
    """Whether `op` changes a field the server has not said it takes: neither sent to it nor taken from it."""
    feature = META_FEATURES.get(op.get('field')) if str(op.get('op', '')).startswith('meta.') else None
    return feature is not None and not supports(feature)


def _on_changes(ops, _undo):
    if _muted or not shared():
        return
    ops = [op for op in ops if not unsupported(op)]
    if ops:
        queue(ops)


journal.add_listener(_on_changes)


@contextlib.contextmanager
def remote():
    """Changes made inside this block came from the server: the journal
    still records them, but they are not queued to be sent back."""
    global _muted
    _muted += 1
    try:
        yield
    finally:
        _muted -= 1


def acknowledge(client_op_id, seq):
    """The server confirmed the batch `client_op_id` as its change `seq`."""
    STATE['pending'] = [batch for batch in STATE['pending'] if batch['client_op_id'] != client_op_id]
    STATE['seq'] = max(STATE['seq'], int(seq))


# --------------------------------------------------------------------------- #
# In the project file                                                          #
# --------------------------------------------------------------------------- #
def export():
    """The state as the project file keeps it: {member name: bytes}, or {}
    for a project that is not shared. A copy, safe to write from another
    thread."""
    if not shared():
        return {}
    save_chat = bool(STATE.get('save_chat'))
    head = {'version': VERSION, 'doc': STATE['doc'], 'server': STATE['server'], 'seq': STATE['seq'],
            'share_media': bool(STATE.get('share_media')), 'share_renders': bool(STATE.get('share_renders', True)),
            'save_chat': save_chat,
            'chat_read': int(STATE.get('chat_read') or 0) if save_chat else 0,
            'features': [str(name) for name in STATE.get('features') or []],
            'role': STATE.get('role'), 'handle': STATE.get('handle') or ''}
    lines = ''.join(json.dumps(batch, ensure_ascii=False) + '\n' for batch in STATE['pending'])
    members = {STATE_MEMBER: json.dumps(head, ensure_ascii=False, indent=2).encode('utf-8'),
               PENDING_MEMBER: lines.encode('utf-8')}
    if STATE.get('base') is not None:
        members[BASE_MEMBER] = json.dumps(STATE['base'], ensure_ascii=False).encode('utf-8')
    if save_chat:
        members[CHAT_MEMBER] = collab_chat.export(list(STATE.get('chat') or []))
    return members


def read(state_bytes, pending_bytes=b'', base_bytes=None, chat_bytes=None):
    """The state in a project file's members, or None when they do not hold
    one this version understands. A pending line that does not read (a write
    cut short) ends the queue there. A base that does not read is none: the
    server sends the whole document again."""
    try:
        head = json.loads(state_bytes.decode('utf-8'))
    except (ValueError, UnicodeDecodeError, AttributeError):
        return None
    if not isinstance(head, dict) or head.get('version') != VERSION or not head.get('doc'):
        return None
    pending = []
    for line in (pending_bytes or b'').decode('utf-8', 'replace').splitlines():
        if not line.strip():
            continue
        try:
            batch = json.loads(line)
        except ValueError:
            break
        if not isinstance(batch, dict) or not isinstance(batch.get('ops'), list) or not batch.get('client_op_id'):
            break
        pending.append(batch)
    base = None
    if base_bytes:
        try:
            base = json.loads(base_bytes.decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            base = None
        if not (isinstance(base, dict) and isinstance(base.get('segments'), list)):
            base = None
    save_chat = bool(head.get('save_chat'))
    return {'doc': head['doc'], 'server': head.get('server'), 'seq': int(head.get('seq') or 0) if base else 0,
            'base': base, 'pending': pending, 'share_media': bool(head.get('share_media', True)),
            'share_renders': bool(head.get('share_renders', True)),
            'chat': collab_chat.read(chat_bytes) if save_chat and chat_bytes else [], 'chat_outbox': [],
            'chat_read': int(head.get('chat_read') or 0) if save_chat else 0, 'save_chat': save_chat,
            'features': [name for name in head.get('features') or [] if isinstance(name, str)]
            if isinstance(head.get('features'), list) else [],
            'role': head.get('role') if head.get('role') in docops.ROLES else None,
            'handle': str(head.get('handle') or '')}


def opening(state):
    """The project file being opened holds `state` (from read(), or None)."""
    global _opened
    _opened = state


def opened():
    """The open is done: the project takes the state its file held, or is
    not shared."""
    global _opened
    state, _opened = _opened, None
    if state:
        STATE.update(copy.deepcopy(state))
    else:
        clear()


def forget_opening():
    """A new open starts: nothing read earlier belongs to it."""
    global _opened
    _opened = None
