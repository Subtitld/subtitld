"""Roles in a shared project, in the app (REVIEW_PLAN.md, milestone 10): the role the server says is kept
(in the project file too, for offline), a change the role may not make leaves the screen before it is sent
and is listed as refused, and the review controls follow it (modules.review.can_write, may_set).

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself: the venv holds a NON-editable install, and importing that
instead silently tests stale code.
"""
import copy, os, random, sys, tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import logging
from subtitld.modules import docops
from subtitld.modules.collab_sync import Engine, Live

# Refused batches are expected here, by the hundred.
logging.getLogger('subtitld.modules.collab_sync').setLevel(logging.ERROR)

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def document(*texts):
    return {'segments': [{'id': f'c{i}', 'start': float(i), 'end': i + 0.5, 'text': t} for i, t in enumerate(texts)],
            'speakers': {}, 'meta': {}}


def norm(doc):
    return {'segments': sorted(doc['segments'], key=lambda s: s['id']), 'speakers': doc['speakers'], 'meta': doc['meta']}


class FakeLive(Live):
    """A collaborator's screen: edits are recorded (queued) as they are made."""

    def __init__(self, name, doc, seq=0):
        self.name = name
        self.screen = copy.deepcopy(doc)
        self.store = {'doc': 'd', 'seq': seq, 'base': copy.deepcopy(doc), 'pending': []}
        self.counter = 0

    def edit(self, ops):
        docops.apply(self.screen, ops)
        self.counter += 1
        self.store['pending'].append({'client_op_id': f'{self.name}-{self.counter}', 'base_seq': self.store['seq'],
                                      'ops': copy.deepcopy(ops)})

    def snapshot(self):
        return copy.deepcopy(self.screen)

    def apply(self, ops):
        for op in ops:
            try:
                docops.apply(self.screen, [op])
            except docops.OpError:
                pass


def client(name, doc, seq=0):
    live = FakeLive(name, doc, seq)
    sent = []
    engine = Engine(sent.append, live, store=live.store)
    return live, engine, sent


def set_text(cue, text):
    return [{'op': 'cue.set', 'id': cue, 'field': 'text', 'value': text}]


def note(cue, note_id, author):
    return [{'op': 'cue.set', 'id': cue, 'field': f'notes.{note_id}',
             'value': {'author': author, 'author_name': author, 'at': '2026-12-10T10:00:00Z', 'text': 'Look'}}]


def state(cue, value, by):
    return [{'op': 'cue.set', 'id': cue, 'field': 'review.',
             'value': {'state': value, 'by': by, 'by_name': by, 'at': '2026-12-10T10:00:00Z', 'text_hash': 'x'}}]


def welcome(engine, role):
    engine.on_message({'type': 'welcome', 'peer': 'p1', 'you': {'handle': 'rita', 'name': 'Rita'}, 'seq': 0,
                       'ice': [], 'features': ['review'], 'role': role})
    engine.on_message({'type': 'changes', 'batches': []})


print('the welcome says the role')
live, engine, sent = client('rita', document('One', 'Two'))
told = []
engine.listeners.append(lambda kind, *args: told.append(kind))
welcome(engine, 'reviewer')
check('kept, with the handle', (live.store['role'], live.store['handle']), ('reviewer', 'rita'))
check('and said', 'role' in told, True)

print('a reviewer: notes and states go, text does not')
live.edit(note('c0', 'n1', 'rita'))
engine.local_changed()
engine.refuse_local()
check('the note is sent', [m['ops'][0]['field'] for m in sent if m['type'] == 'op'], ['notes.n1'])
live.edit(set_text('c1', 'Changed'))
engine.local_changed()
check('the text is not sent', len([m for m in sent if m['type'] == 'op']), 1)
engine.refuse_local()
check('and leaves the screen', live.screen['segments'][1]['text'], 'Two')
check('listed as refused for the role', [(c['reason'], c['detail']) for c in engine.conflicts], [('forbidden', 'reviewer')])
check('the queue keeps the note only', [b['ops'][0]['field'] for b in live.store['pending']], ['notes.n1'])
live.edit(state('c1', 'approved', 'rita'))
engine.local_changed()
engine.refuse_local()
check('approving goes', [m['ops'][0]['field'] for m in sent if m['type'] == 'op'][-1], 'review.')

print('an editor: text and "to review", not approving')
live, engine, sent = client('eddie', document('One', 'Two'))
welcome(engine, 'editor')
live.edit(set_text('c0', 'Uno') + state('c0', 'review', 'rita'))
engine.local_changed()
engine.refuse_local()
check('both go', len([m for m in sent if m['type'] == 'op']), 1)
live.edit(state('c1', 'approved', 'rita'))
engine.local_changed()
engine.refuse_local()
check('approving is refused here', [(c['reason'], c['detail']) for c in engine.conflicts], [('forbidden', 'state')])
check('and its state leaves the screen', 'review' in live.screen['segments'][1], False)

print('the owner gives another role while connected')
live, engine, sent = client('rita', document('One'))
welcome(engine, 'editor')
live.edit(set_text('c0', 'Offline edit'))     # queued, not sent yet: say it was made just before the news
engine.on_message({'type': 'role', 'role': 'viewer'})
check('the new role', live.store['role'], 'viewer')
check('what it may not make goes', (live.store['pending'], live.screen['segments'][0]['text']), ([], 'One'))

print('a server without roles: everything goes')
live, engine, sent = client('rita', document('One'))
welcome(engine, None)
live.edit(set_text('c0', 'Uno') + state('c0', 'approved', 'rita'))
engine.local_changed()
engine.refuse_local()
check('no role', live.store.get('role'), None)
check('sent', len([m for m in sent if m['type'] == 'op']), 1)

print('in the project file, for offline')
from subtitld.modules import collab_state, review
collab_state.start('Dk3pQ9aZ2bT', 'https://subtitld.cc')
collab_state.STATE.update({'role': 'reviewer', 'handle': 'rita', 'features': ['review']})
members = collab_state.export()
back = collab_state.read(members['collab.json'], members['pending.jsonl'])
check('the role and handle come back', (back['role'], back['handle']), ('reviewer', 'rita'))
check('a role it does not know is none', collab_state.read(
    members['collab.json'].replace(b'"reviewer"', b'"admin"'))['role'], None)

print('the review controls follow it')
def rights():
    return (review.can_write(), review.may_set(review.REVIEW), review.may_set(review.APPROVED),
            collab_state.may('settings'), collab_state.may('edit'))
check('reviewer', rights(), (True, True, True, False, False))
collab_state.STATE['role'] = 'editor'
check('editor', rights(), (True, True, False, False, True))
collab_state.STATE['role'] = 'viewer'
check('viewer', rights(), (False, False, False, False, False))
collab_state.STATE['role'] = 'owner'
check('owner', rights(), (True, True, True, True, True))
collab_state.clear()
check('not shared: everything', rights(), (True, True, True, True, True))

print()
print('ALL PASS' if not fails else f'FAILED: {", ".join(fails)}')
sys.exit(1 if fails else 0)
