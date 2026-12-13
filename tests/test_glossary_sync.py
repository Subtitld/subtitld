"""Glossaries in a shared project (modules.glossary over modules.collab_sync): the project's copies of its
glossaries are a field of the shared document, sent only to a server that says it takes them; a project
shared before the server did sends its glossaries once when it first meets one that does, instead of losing
them; a collaborator's change reaches the screen, the underlines and the library; editing a glossary
changes the project's copy, as the collaborators have it; reviewers do not edit it; undo leaves it alone.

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
from subtitld.modules import collab_state, docops
from subtitld.modules.collab_sync import Engine, Live

logging.getLogger('subtitld.modules.collab_sync').setLevel(logging.ERROR)

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


TERM = {'id': 't1', 'source': 'Thom', 'targets': ['Thom'], 'forbidden': [], 'note': 'A name', 'case': False,
        'whole': True}
GLOSSARY = {'id': 'tos', 'name': 'Tears of Steel', 'client': 'Blender Studio', 'source_language': 'en',
            'target_language': 'pt-br', 'version': 1, 'modified': '2026-12-13T10:00:00Z', 'terms': [TERM]}
DOC = {'segments': [{'id': 'c0', 'start': 0.0, 'end': 1.0, 'text': "You're a jerk, Thom."}],
       'speakers': {}, 'meta': {}}


class App(Live):
    """A collaborator, as in test_review_sync: edits its screen and records the difference as the journal
    would, leaving out what the server does not take (collab_state.unsupported, here for this app's store)."""

    def __init__(self, name, screen_meta=None, base_meta=None, features=None):
        self.name = name
        self.screen = copy.deepcopy(DOC)
        self.screen['meta'].update(copy.deepcopy(screen_meta or {}))
        base = copy.deepcopy(DOC)
        base['meta'].update(copy.deepcopy(base_meta or {}))
        self.store = {'doc': 'd', 'seq': 0, 'base': base, 'pending': [], 'features': list(features or [])}
        self.counter = 0
        self.sent = []
        self.engine = Engine(self.sent.append, self, store=self.store)

    def edit(self, change):
        before = copy.deepcopy(self.screen)
        change(self)
        ops = docops.diff(before, self.screen['segments'], self.screen['speakers'], self.screen['meta'])
        if ops:
            self.counter += 1
            self.store['pending'].append({'client_op_id': f'{self.name}-{self.counter}',
                                          'base_seq': self.store['seq'], 'ops': ops})
        return ops

    def snapshot(self):
        return copy.deepcopy(self.screen)

    def apply(self, ops):
        for op in ops:
            try:
                docops.apply(self.screen, [op])
            except docops.OpError:
                pass


class Server:
    def __init__(self, apps, features, meta=None):
        self.document = copy.deepcopy(DOC)
        self.document['meta'].update(copy.deepcopy(meta or {}))
        self.features = list(features)
        self.log = []
        self.apps = apps

    def connect(self):
        for app in self.apps:
            app.engine.connected()
            app.sent.clear()
            app.engine.on_message({'type': 'welcome', 'peer': app.name, 'you': {'handle': app.name}, 'seq': 0,
                                   'ice': [], 'features': self.features})
            app.engine.on_message({'type': 'snapshot', 'seq': len(self.log), 'state': copy.deepcopy(self.document)})

    def deliver(self):
        for app in self.apps:
            app.engine.local_changed()
        for app in self.apps:
            for message in [m for m in app.sent if m.get('type') == 'op']:
                docops.apply(self.document, message['ops'])
                self.log.append(message)
                seq = len(self.log)
                app.engine.on_message({'type': 'ack', 'client_op_id': message['client_op_id'], 'seq': seq,
                                       'duplicate': False})
                for other in self.apps:
                    if other is not app:
                        other.engine.on_message({'type': 'batch', 'seq': seq, 'author': app.name,
                                                 'client_op_id': message['client_op_id'], 'ops': message['ops']})
            app.sent.clear()


print('The document carries the glossaries')
check('a field of the document', 'glossaries' in docops.META_FIELDS, True)
check('a feature the server names', 'glossaries' in docops.FEATURES, True)

print('One person adds a term; the other gets it')
maria = App('maria', {'glossaries': [GLOSSARY]}, {'glossaries': [GLOSSARY]}, ['review', 'glossaries'])
joao = App('joao', {'glossaries': [GLOSSARY]}, {'glossaries': [GLOSSARY]}, ['review', 'glossaries'])
server = Server([maria, joao], docops.FEATURES, {'glossaries': [GLOSSARY]})
server.connect()


def add_robot(app):
    changed = copy.deepcopy(app.screen['meta']['glossaries'])
    changed[0]['terms'].append({**TERM, 'id': 't2', 'source': 'robot hand', 'targets': ['mão robótica']})
    changed[0]['version'] += 1
    app.screen['meta']['glossaries'] = changed


ops = maria.edit(add_robot)
check('one change, the whole field', [(op['op'], op['field']) for op in ops], [('meta.set', 'glossaries')])
server.deliver()
check('João has the term', [t['source'] for t in joao.screen['meta']['glossaries'][0]['terms']], ['Thom', 'robot hand'])
check('so does the server', server.document['meta']['glossaries'][0]['version'], 2)

print('A project shared before the server took glossaries')
# Its server document (and the base the app keeps) has none; the screen has the owner's.
ana = App('ana', {'glossaries': [GLOSSARY]}, {}, ['review'])
upgraded = Server([ana], docops.FEATURES)
upgraded.connect()
check('the glossaries are queued once, as a change', [op['field'] for b in ana.store['pending'] for op in b['ops']],
      ['glossaries'])
check('and stay on the screen', ana.screen['meta'].get('glossaries'), [GLOSSARY])
upgraded.deliver()
check('the server has them now', upgraded.document['meta'].get('glossaries'), [GLOSSARY])
upgraded.connect()
check('not sent again on the next connection', ana.store['pending'], [])

print('A collaborator removed every glossary while this person was away: not put back')
bia = App('bia', {'glossaries': [GLOSSARY]}, {'glossaries': [GLOSSARY]}, ['review', 'glossaries'])
cleared = Server([bia], docops.FEATURES)          # its document has no glossaries any more
cleared.connect()
check('nothing queued', bia.store['pending'], [])
check('the screen follows the server', bia.screen['meta'].get('glossaries'), None)

print('A server that does not take them')
collab_state.STATE.update({'doc': 'd', 'features': ['review']})
op = {'op': 'meta.set', 'field': 'glossaries', 'value': [GLOSSARY]}
check('a glossary change is not for it', collab_state.unsupported(op), True)
check('other changes are', collab_state.unsupported({'op': 'meta.set', 'field': 'language', 'value': 'en'}), False)
collab_state.STATE['features'] = list(docops.FEATURES)
check('one that says it does takes them', collab_state.unsupported(op), False)
collab_state.STATE['doc'] = None
check('a project not shared: nothing held back', collab_state.unsupported(op), False)

print('In the app: a collaborator\'s change, the library and the panel')
from PySide6.QtWidgets import QApplication
app = QApplication.instance() or QApplication([])
from subtitld.modules import session, glossary, history, journal
from subtitld.modules.segment import Subtitle
from subtitld.modules import collab_client
session.SUBTITLE = Subtitle({'segments': copy.deepcopy(DOC['segments']), 'glossaries': [copy.deepcopy(GLOSSARY)]})
session.SPEAKERS = {}
glossary.install(copy.deepcopy(GLOSSARY))
collab_state.STATE.update({'doc': 'd', 'features': list(docops.FEATURES), 'role': 'editor'})
newer = copy.deepcopy(GLOSSARY)
newer['version'] = 2
newer['terms'].append({**TERM, 'id': 't2', 'source': 'robot hand', 'targets': ['mão robótica']})
revision = glossary.revision()
journal.reset(session.SUBTITLE.segments, session.SPEAKERS, session.SUBTITLE)
collab_client.SessionLive().apply([{'op': 'meta.set', 'field': 'glossaries', 'value': [newer]}])
check('the project has their term', [t['source'] for t in glossary.project_glossaries()[0]['terms']],
      ['Thom', 'robot hand'])
check('the underlines are drawn again', glossary.revision() != revision, True)
check('the library has it too', glossary.get('tos')['version'], 2)
check('not sent back', collab_state.STATE['pending'], [])

print('Editing takes the project\'s copy, not an older library one')
older = copy.deepcopy(GLOSSARY)
glossary._write(older)                                  # the library behind, as if they had not met
editing = glossary.editable('tos')
check('the project\'s version', editing['version'], 2)
glossary.set_term(editing, {**TERM, 'id': 't3', 'source': 'freaked out', 'targets': ['assustado']})
glossary.save(editing)
check('their term kept', [t['source'] for t in glossary.project_glossaries()[0]['terms']],
      ['Thom', 'robot hand', 'freaked out'])
check('library and project alike', glossary.get('tos') == glossary.project_glossaries()[0], True)

print('A newer library copy is not overwritten by an older project copy')
library_newer = copy.deepcopy(glossary.get('tos'))
library_newer['version'] = 9
glossary._write(library_newer)
check('kept', glossary.take_project_copies(), False)
check('still 9', glossary.get('tos')['version'], 9)

print('Undo leaves the glossaries alone')
history._target = None
history.history_append(session.SUBTITLE.segments) if hasattr(history, 'history_append') else None
step = history.ALL_HISTORY[-1] if history.ALL_HISTORY else None
if step is not None:
    count = len(step.undo)
    history._on_changes([{'op': 'meta.set', 'field': 'glossaries', 'value': []}],
                        [{'op': 'meta.set', 'field': 'glossaries', 'value': [GLOSSARY]}])
    check('nothing to undo for a glossary change', len(step.undo), count)
    history._on_changes([{'op': 'meta.set', 'field': 'language', 'value': 'en'}],
                        [{'op': 'meta.unset', 'field': 'language'}])
    check('other changes still undo', len(step.undo), count + 1)
else:
    check('a history step to test with', step is not None, True)

print('Who may edit')
from subtitld.interface import glossary_ui
for role, want in (('owner', True), ('editor', True), ('reviewer', False), ('viewer', False), (None, True)):
    collab_state.STATE['role'] = role
    check(f'{role}', glossary_ui.can_edit(), want)
collab_state.STATE.update({'doc': None, 'role': 'viewer'})
check('a project not shared: anyone', glossary_ui.can_edit(), True)

if fails:
    print('FAILED: ' + ', '.join(fails))
    sys.exit(1)
print('ALL PASS')
