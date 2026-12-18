"""The translation memory in the interface (interface.memory_ui and the
Glossary and memory panel): the strip's suggestions for the selected
subtitle, one taken by a click or Ctrl+1 as an undo step and broken into
lines, hidden when translations aren't shown, the project put into the
memory after a save, filling exact matches, and the panel's numbers,
settings, Remove this project and Clear.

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
from PySide6.QtWidgets import QApplication, QStackedWidget, QTextEdit, QVBoxLayout, QWidget
app = QApplication([])
from subtitld.modules import history, session
from subtitld.modules import translation_memory as tm
from subtitld.modules.segment import Subtitle
from subtitld.interface import memory_ui, utils
from subtitld.interface import left_panel_glossary as panel_module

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
        time.sleep(0.02)
    return False


class Host(QWidget):
    def __init__(self):
        super().__init__()
        self.resize(420, 1200)
        self.setLayout(QVBoxLayout())
        self.left_panel_navigation = QWidget()
        self.left_panel_navigation.setLayout(QVBoxLayout())
        self.left_panel_navigation.layout().addStretch()
        self.layout().addWidget(self.left_panel_navigation)
        self.left_panel_stackedwidgets = QStackedWidget()
        self.layout().addWidget(self.left_panel_stackedwidgets)
        self.translation = QTextEdit()
        self.left_panel_subtitleslist_memory_strip = memory_ui.MemoryStrip(self.translation)
        self.layout().addWidget(self.translation)
        self.layout().addWidget(self.left_panel_subtitleslist_memory_strip)


session.CONFIG = {'translation': {'engine_options': {'target_language': 'pt-br', 'show_translations': True}},
                  'spelling': {'enabled': False}}
session.SUBTITLE = Subtitle({'segments': [
    {'id': 'c1', 'start': 1.0, 'end': 2.0, 'text': 'Hello there.'},
    {'id': 'c2', 'start': 3.0, 'end': 5.0,
     'text': 'We are going to need a much bigger boat if we want to catch that thing out there.'},
    {'id': 'c3', 'start': 6.0, 'end': 7.0, 'text': 'Good night.', 'translations': {'pt-br': 'Boa noite.'}},
], 'language': 'en-us', 'filepath': os.path.join(_xdg, 'ep2.usfx')})
session.document_loaded()
history.history_clear()
session.set_unsaved = lambda value=True: None

tm.add([{'source': 'Hello there.', 'target': 'Olá.', 'source_lang': 'en-us', 'target_lang': 'pt-br', 'project': 'ep1'},
        {'source': 'Hello there!', 'target': 'Olá!', 'source_lang': 'en-us', 'target_lang': 'pt-br', 'project': 'ep1'},
        {'source': 'We are going to need a bigger boat if we want to catch that thing out there.',
         'target': 'Vamos precisar de um barco maior se quisermos pegar aquela coisa lá fora.',
         'source_lang': 'en', 'target_lang': 'pt-br', 'project': 'ep1'}])

host = Host()
panel_module.load(host)
panel_module.translate(host)
host.show()
strip = host.left_panel_subtitleslist_memory_strip

print('the strip')
session.SUBTITLE.selected = session.SUBTITLE.segments[0]
strip._look_up()
check('shown', strip.isVisible(), True)
check('the exact match first', [(m['score'], m['target']) for m in strip.matches][:1], [(100, 'Olá.')])
check('a row each, with its key', [(row.isVisible(), row.key.text() if row.isVisible() else '') for row in strip.rows],
      [(True, 'Ctrl+1'), (True, 'Ctrl+2'), (False, '')])
memory_ui._use(host, 0)
check('Ctrl+1 takes the first', host.translation.toPlainText(), 'Olá.')
session.SUBTITLE.selected = session.SUBTITLE.segments[1]
strip._look_up()
check('a fuzzy match', strip.matches[0]['score'] < 100, True)
check('the memory\'s original shown under it', 'bigger boat' in strip.rows[0].text.text(), True)
strip.rows[0].clicked.emit(0)
check('clicked: taken, broken into lines', '\n' in host.translation.toPlainText(), True)
check('every line fits', all(len(line) <= 42 for line in host.translation.toPlainText().split('\n')), True)
session.CONFIG['translation']['engine_options']['show_translations'] = False
strip._shown_for = None
strip._look_up()
check('translations hidden: no strip', strip.isVisible(), False)
check('and nothing taken', strip.apply(0), False)
session.CONFIG['translation']['engine_options']['show_translations'] = True
session.CONFIG['translation_memory'] = {'enabled': False}
strip._look_up()
check('memory off: no strip', strip.isVisible(), False)
session.CONFIG['translation_memory'] = {}

print('fill exact matches')
session.SUBTITLE.segments[0].pop('translations', None)
filled = memory_ui.fill_exact(QWidget())
check('one filled', (filled, session.SUBTITLE.segments[0]['translations']['pt-br']), (1, 'Olá.'))
check('one undo step', bool(history.ALL_HISTORY), True)

print('saved: into the memory')
before = tm.stats()['units']
session.SUBTITLE.segments[1]['translations'] = {'pt-br': 'Precisamos de um barco bem maior.'}
session.notify_save_success()
check('added off the GUI thread', wait(lambda: tm.stats()['units'] > before), True)
check('the project named by its file', tm.project_count('ep2') >= 2, True)

print('the panel')
panel_module.refresh(host)
check('numbers', str(tm.stats()['units']) in host.memory_stats.text(), True)
check('settings shown', (host.memory_enabled.isChecked(), host.memory_approved_only.isChecked(),
                         host.memory_threshold.value()), (True, True, 70))
host.memory_threshold.setValue(85)
check('threshold kept', tm.settings()['threshold'], 85)
host.memory_approved_only.setChecked(False)
check('approved only kept', tm.settings()['approved_only'], False)
utils.SimpleDialog.exec = lambda dialog: 1
here = tm.project_count('ep2')
host.memory_remove_project.click()
check('this project removed', (tm.project_count('ep2'), str(here) in host.memory_said.text()), (0, True))
host.memory_clear.click()
check('cleared', tm.stats()['units'], 0)
check('said empty', host.memory_stats.text(), panel_module._('memory.empty'))
tm.close()

print()
print('FAILED: ' + ', '.join(fails) if fails else 'All passed.')
sys.exit(1 if fails else 0)
