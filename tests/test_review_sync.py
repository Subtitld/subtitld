"""Review notes and states in a shared project (modules.review over modules.collab_sync): each note and each
track's state is a change of its own, so two people writing notes, answering, resolving and setting states
at the same moment keep all of it; the server's welcome says whether it takes them, the app remembers that in
the project, and writes none to a server that does not.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import copy, os, sys, tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import logging
from subtitld.modules import collab_state, docops, review
from subtitld.modules.collab_sync import Engine, Live

logging.getLogger('subtitld.modules.collab_sync').setLevel(logging.ERROR)

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


DOC = {'segments': [{'id': 'c0', 'start': 0.0, 'end': 1.0, 'text': 'I never said that.',
                     'translations': {'pt-br': 'Eu nunca disse isso.'}},
                    {'id': 'c1', 'start': 2.0, 'end': 3.0, 'text': 'Never.'}],
        'speakers': {}, 'meta': {}}


class App(Live):
    """A collaborator: edits its screen as the app does (modules.review on the subtitle) and records the
    difference as the journal would (docops.diff)."""

    def __init__(self, name, who):
        self.name, self.who = name, who
        self.screen = copy.deepcopy(DOC)
        self.store = {'doc': 'd', 'seq': 0, 'base': copy.deepcopy(DOC), 'pending': []}
        self.counter = 0
        self.sent = []
        self.engine = Engine(self.sent.append, self, store=self.store)

    def cue(self, cue_id):
        return next(cue for cue in self.screen['segments'] if cue['id'] == cue_id)

    def edit(self, change):
        before = copy.deepcopy(self.screen)
        result = change(self)
        ops = docops.diff(before, self.screen['segments'], self.screen['speakers'], self.screen['meta'])
        if ops:
            self.counter += 1
            self.store['pending'].append({'client_op_id': f'{self.name}-{self.counter}',
                                          'base_seq': self.store['seq'], 'ops': ops})
        return result, ops

    def snapshot(self):
        return copy.deepcopy(self.screen)

    def apply(self, ops):
        for op in ops:
            try:
                docops.apply(self.screen, [op])
            except docops.OpError:
                pass


class Server:
    def __init__(self, apps):
        self.document = copy.deepcopy(DOC)
        self.log = []
        self.apps = apps

    def connect(self):
        for app in self.apps:
            app.engine.connected()
            app.sent.clear()
            app.engine.on_message({'type': 'welcome', 'peer': app.name, 'you': {'handle': app.name}, 'seq': 0,
                                   'ice': [], 'features': list(docops.FEATURES)})
            app.engine.on_message({'type': 'changes', 'batches': []})

    def deliver(self):
        """Every batch the apps sent, in the order they sent them, to everyone."""
        for app in self.apps:
            app.engine.local_changed()
        for app in self.apps:
            for message in [m for m in app.sent if m.get('type') == 'op']:
                try:
                    docops.apply(self.document, message['ops'])
                except docops.OpError as error:
                    app.engine.on_message({'type': 'reject', 'client_op_id': message['client_op_id'],
                                           'reason': 'conflict', 'detail': str(error)})
                    continue
                self.log.append(message)
                seq = len(self.log)
                app.engine.on_message({'type': 'ack', 'client_op_id': message['client_op_id'], 'seq': seq,
                                       'duplicate': False})
                for other in self.apps:
                    if other is not app:
                        other.engine.on_message({'type': 'batch', 'seq': seq, 'author': app.name,
                                                 'client_op_id': message['client_op_id'], 'ops': message['ops']})
            app.sent.clear()


MARIA, JOAO = ('maria', 'Maria'), ('joao', 'João')
maria, joao = App('maria', MARIA), App('joao', JOAO)
server = Server([maria, joao])
server.connect()
check('the welcome\'s features are kept', maria.store['features'], list(docops.FEATURES))

print('Two people write the first notes on one subtitle at once')
(first, ops) = maria.edit(lambda app: review.add_note(app.cue('c0'), 'Too literal?', track='pt-br', who=MARIA))
check('one change, for that note', [op['field'] for op in ops], [f'notes.{first}'])
(second, _) = joao.edit(lambda app: review.add_note(app.cue('c0'), 'Late by 3 frames', who=JOAO))
server.deliver()
check('both have both', (sorted(review.notes(maria.cue('c0'))), sorted(review.notes(joao.cue('c0')))),
      (sorted([first, second]), sorted([first, second])))
check('the server too', sorted(next(c for c in server.document['segments'] if c['id'] == 'c0')['notes']),
      sorted([first, second]))

print('Answering and resolving at the same time')
(answer, _) = joao.edit(lambda app: review.add_note(app.cue('c0'), 'Jamais?', reply_to=first, who=JOAO))
maria.edit(lambda app: review.resolve(app.cue('c0'), second, who=MARIA))
server.deliver()
check('the answer and the resolve both arrive', (answer in review.notes(maria.cue('c0')),
                                                 review.notes(joao.cue('c0'))[second].get('resolved')), (True, True))

print('States per track, set by two people at once')
maria.edit(lambda app: review.set_state(app.cue('c0'), review.CHANGES, track='pt-br', who=MARIA))
joao.edit(lambda app: review.set_state(app.cue('c0'), review.APPROVED, who=JOAO))
server.deliver()
for app in (maria, joao):
    check(f'{app.name}: both tracks', (review.state_of(app.cue('c0')), review.state_of(app.cue('c0'), 'pt-br')),
          (review.APPROVED, review.CHANGES))

print('An approved subtitle edited by someone else reads as to review')
joao.edit(lambda app: app.cue('c0').update(text='I never said this.'))
server.deliver()
check('maria sees it to review', review.state_of(maria.cue('c0')), review.REVIEW)

print('Deleting the last notes while someone adds one')
maria.edit(lambda app: [review.delete_note(app.cue('c0'), key) for key in list(review.notes(app.cue('c0')))])
(late, _) = joao.edit(lambda app: review.add_note(app.cue('c0'), 'One more', who=JOAO))
server.deliver()
check('only the new one is left, everywhere', (list(review.notes(maria.cue('c0'))), list(review.notes(joao.cue('c0')))),
      ([late], [late]))
maria.edit(lambda app: review.delete_note(app.cue('c0'), late))
server.deliver()
check('the last one gone: no notes left', ('notes' in maria.cue('c0'), 'notes' in joao.cue('c0'),
                                           'notes' in server.document['segments'][0]), (False, False, False))

print('Everyone ends with the server\'s document')
for app in (maria, joao):
    check(f'{app.name} = server', app.screen['segments'], server.document['segments'])

print('Whether the project\'s server takes them')
collab_state.clear()
check('not shared: yes', review.can_write(), True)
collab_state.start('doc1', 'https://subtitld.cc')
check('shared, the server said nothing yet: no', review.can_write(), False)
collab_state.STATE['features'] = ['review']
check('shared, the server takes them: yes', review.can_write(), True)
state = collab_state.read(collab_state.export()[collab_state.STATE_MEMBER], b'')
check('remembered in the project file', state['features'], ['review'])
collab_state.opening(state)
collab_state.opened()
check('and again when it is opened', review.can_write(), True)
old = App('old', MARIA)
old.engine.connected()
old.engine.on_message({'type': 'welcome', 'peer': 'old', 'you': {'handle': 'old'}, 'seq': 0, 'ice': []})
check('a server that says nothing takes none', old.store['features'], [])
head = b'{"version": 1, "doc": "d", "server": "s", "seq": 0, "features": "review"}'
check('a project file\'s odd features are none', collab_state.read(head, b'')['features'], [])
collab_state.clear()

print()
print('FAILED: ' + ', '.join(fails) if fails else 'ALL PASS')
sys.exit(1 if fails else 0)
