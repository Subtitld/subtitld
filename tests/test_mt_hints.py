"""Machine translation with the glossary and the memory: the glossary's
terms in a line and the subtitles around it sent to an engine whose
manifest lists "glossary" and "context" (and to no other), exact memory
matches used instead of asking the engine, and what the Translation panel
says afterwards.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, sys, tempfile, time
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import glossary, session
from subtitld.modules import translation_memory as tm
from subtitld.modules.addons.addon_provider import AddonTranslationProvider
from subtitld.modules.addons.provider import TranslationProvider
from subtitld.modules.segment import Subtitle

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def wait(test, seconds=5):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        if test():
            return True
        time.sleep(0.01)
    return False


ACME = glossary.validate({'id': 'acme', 'name': 'ACME', 'source_language': 'en', 'target_language': 'pt-br', 'terms': [
    {'id': 't1', 'source': 'Starfleet', 'targets': ['Frota Estelar'], 'forbidden': ['Esquadra Estelar']},
    {'id': 't2', 'source': 'captain*', 'targets': ['capitão', 'capitã']},
    {'id': 't3', 'source': 'warp', 'targets': []},
]})

print('the glossary\'s terms in a line')
entries = glossary.entries_for('en-us', 'pt-br', [ACME])
check('found, each once, as the line has them', glossary.hints('Starfleet captains and Starfleet warp.', entries),
      [{'source': 'Starfleet', 'found': 'Starfleet', 'targets': ['Frota Estelar'], 'forbidden': ['Esquadra Estelar']},
       {'source': 'captain', 'found': 'captains', 'targets': ['capitão', 'capitã']}])
check('none', glossary.hints('Hello.', entries), [])
starred = glossary.validate({'id': 's', 'terms': [{'id': 's1', 'source': 'laptop*', 'targets': ['notebook*'],
                                                  'forbidden': ['laptopzinho*']}]})
check('"any ending" stars left out', glossary.hints('Two laptops.', glossary.entries_for(None, None, [starred])),
      [{'source': 'laptop', 'found': 'laptops', 'targets': ['notebook'], 'forbidden': ['laptopzinho']}])
check('another pair: none', glossary.hints('Starfleet', glossary.entries_for('en', 'es', [ACME])), [])

print('the subtitles around one')
segments = [{'id': 'c2', 'start': 3.0, 'end': 4.0, 'text': 'Engage.'},
            {'id': 'c1', 'start': 1.0, 'end': 2.0, 'text': '<i>Starfleet</i> needs you, captain.'},
            {'id': 'c3', 'start': 5.0, 'end': 6.0, 'text': 'Good night.'}]
check('before and after, in time, plain', tm.neighbours(segments, segments[0]),
      {'previous': 'Starfleet needs you, captain.', 'next': 'Good night.'})
check('the first has none before', tm.neighbours(segments, segments[1])['previous'], '')


print('what an add-on engine is sent')


class FakeRequest(QObject):
    result = Signal(dict)
    error = Signal(str, str)
    progress = Signal(float, str)


class FakeProcess:
    def __init__(self):
        self.sent = []

    def request(self, task, params):
        self.sent.append((task, params))
        request = FakeRequest()
        QTimer.singleShot(0, lambda: request.result.emit({'text': 'ok'}))
        self.last = request
        return request


def sent_with(features):
    manifest = {'id': 'fake', 'display_name': 'Fake', 'tasks': ['translate.text']}
    if features is not None:
        manifest['features'] = features
    provider = AddonTranslationProvider('fake', manifest, '/bin/false')
    process = FakeProcess()
    provider._ensure_process = lambda: process
    provider._saved_options = lambda options: {}
    provider.translate('r1', 'Starfleet.', 'en', 'pt-br', hints={
        'glossary': [{'source': 'Starfleet', 'found': 'Starfleet', 'targets': ['Frota Estelar']}],
        'context': {'previous': 'a', 'next': 'b'}})
    return provider, process.sent[0][1]


provider, params = sent_with(['glossary', 'context'])
check('both, when listed', (params['glossary'][0]['targets'], params['context']),
      (['Frota Estelar'], {'previous': 'a', 'next': 'b'}))
check('features', provider.features, ['glossary', 'context'])
_provider, params = sent_with(['context'])
check('only what is listed', ('glossary' in params, 'context' in params), (False, True))
_provider, params = sent_with(None)
check('an engine that lists none: the line alone', sorted(params), ['options', 'source', 'target', 'text'])
_provider, params = sent_with('glossary')
check('a malformed list: nothing', ('glossary' in params, _provider.features), (False, []))


print('translating: the memory first, then the engine')
from subtitld.interface import left_panel_translation as panel_module


class FakeEngine(TranslationProvider):
    def __init__(self, features):
        super().__init__()
        self._features = features
        self.calls = []

    @property
    def id(self):
        return 'fake'

    @property
    def display_name(self):
        return 'Fake engine'

    @property
    def features(self):
        return self._features

    def start(self):
        pass

    def translate(self, request_id, text, source, target, options=None, hints=None):
        self.calls.append((text, hints))
        QTimer.singleShot(0, lambda: self.translation_ready.emit(request_id, f'[{text}]'))


session.CONFIG = {'translation': {'engine_options': {'target_language': 'pt-br', 'show_translations': True}}}
session.SUBTITLE = Subtitle({'segments': [
    {'id': 'c1', 'start': 1.0, 'end': 2.0, 'text': 'Starfleet needs you, captain.'},
    {'id': 'c2', 'start': 3.0, 'end': 4.0, 'text': 'Engage.'},
    {'id': 'c3', 'start': 5.0, 'end': 6.0, 'text': 'Good night.'},
    {'id': 'c4', 'start': 7.0, 'end': 8.0, 'text': 'Engage.'},
], 'language': 'en-us', 'filepath': os.path.join(_xdg, 'ep3.usfx'), 'glossaries': [ACME]})
session.document_loaded()
session.set_unsaved = lambda value=True: None
tm.add([{'source': 'Engage.', 'target': 'Acione.', 'source_lang': 'en-us', 'target_lang': 'pt-br', 'project': 'ep1'},
        {'source': 'Good night!', 'target': 'Boa noite!', 'source_lang': 'en-us', 'target_lang': 'pt-br',
         'project': 'ep1'}])
engine = FakeEngine(['glossary', 'context'])
panel = panel_module.AddonTranslatorPanel(engine)
panel.translate()
check('says what the engine is told', panel.features_label.text(),
      panel_module._('translation_panel.uses_glossary') + ' ' + panel_module._('translation_panel.uses_context'))
finished = []
panel.translation_finished.connect(lambda: finished.append(True))
panel.translate_process()
check('finished', wait(lambda: finished), True)
check('the engine asked only for lines the memory has no exact match of',
      [text for text, _hints in engine.calls], ['Starfleet needs you, captain.', 'Good night.'])
check('exact matches from the memory', [s['translations']['pt-br'] for s in session.SUBTITLE.segments],
      ['[Starfleet needs you, captain.]', 'Acione.', '[Good night.]', 'Acione.'])
check('counted, each subtitle', panel.from_memory, 2)
hints = engine.calls[0][1]
check('the line\'s glossary terms sent', [(h['found'], h['targets']) for h in hints['glossary']],
      [('Starfleet', ['Frota Estelar']), ('captain', ['capitão', 'capitã'])])
check('and the subtitles around it', engine.calls[1][1]['context'], {'previous': 'Engage.', 'next': 'Engage.'})
check('a machine translation marked, a memory one not',
      tuple(tm.is_machine(s, 'pt-br', s['translations']['pt-br']) for s in session.SUBTITLE.segments[:2]),
      (True, False))

print('the memory off: the engine for every line')
session.CONFIG['translation_memory'] = {'enabled': False}
engine.calls.clear()
finished.clear()
panel.translate_process()
wait(lambda: finished)
check('every line asked', len(engine.calls), 4)
check('none from the memory', panel.from_memory, 0)
session.CONFIG['translation_memory'] = {}

print('the panel says how many came from the memory')
from PySide6.QtWidgets import QLabel
host = type('Host', (), {})()
host.translation_footer = type('Footer', (), {'show_progress': lambda self, on: None})()
host.global_panel_translation_memory_label = QLabel()
panel_module.update = lambda self: None
panel.from_memory = 2
panel_module.global_panel_translation_start_translation_progress_finish(host, panel)
check('said', (host.global_panel_translation_memory_label.isHidden(), host.global_panel_translation_memory_label.text()),
      (False, panel_module._('translation_panel.from_memory').format(count=2)))
panel.from_memory = 0
panel_module.global_panel_translation_start_translation_progress_finish(host, panel)
check('nothing to say: hidden', host.global_panel_translation_memory_label.isHidden(), True)
tm.close()

print()
print('FAILED: ' + ', '.join(fails) if fails else 'All passed.')
sys.exit(1 if fails else 0)
