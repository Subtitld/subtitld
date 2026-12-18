"""The Glossary panel (interface.left_panel_glossary) and the glossary in the
editor (interface.spelling_highlighter, interface.glossary_ui): the
library listed, ticking a glossary makes the project use it, terms added,
changed, searched and removed, a project's glossary kept in the library;
terms underlined in the original's editor, their tooltip, and the menu's
"Put … in the translation" and "Add to glossary".

The window around the panel is a stand-in.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, sys, tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCharFormat
from PySide6.QtWidgets import QApplication, QMenu, QStackedWidget, QTextEdit, QVBoxLayout, QWidget
app = QApplication([])
from subtitld.modules import glossary, history, session
from subtitld.modules.segment import Subtitle
from subtitld.interface import glossary_ui, spelling_highlighter
from subtitld.interface import left_panel_glossary as panel_module

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


class Host(QWidget):
    def __init__(self):
        super().__init__()
        self.resize(420, 900)
        self.setLayout(QVBoxLayout())
        self.left_panel_navigation = QWidget()
        self.left_panel_navigation.setLayout(QVBoxLayout())
        self.left_panel_navigation.layout().addStretch()
        self.layout().addWidget(self.left_panel_navigation)
        self.left_panel_stackedwidgets = QStackedWidget()
        self.layout().addWidget(self.left_panel_stackedwidgets)


session.CONFIG = {'translation': {'engine_options': {'target_language': 'pt-br', 'show_translations': True}},
                  'spelling': {'enabled': False}}
session.SUBTITLE = Subtitle({'segments': [
    {'id': 'c1', 'start': 1.0, 'end': 2.0, 'text': 'Starfleet, take off.', 'translations': {'pt-br': 'Frota.'}},
], 'selected': None, 'language': 'en-us'})
session.document_loaded()
history.history_clear()
unsaved = []
session.set_unsaved = lambda value=True: unsaved.append(value)

acme = glossary.create('ACME', 'en', 'pt-br', client='ACME Inc.')
glossary.create('Other pair', 'en', 'fr')

host = Host()
panel_module.load(host)
panel_module.translate(host)
host.show()
app.processEvents()

print('the list')
check('both glossaries listed', host.glossary_list.count(), 2)
texts = [host.glossary_list.item(i).text() for i in range(host.glossary_list.count())]
check('name, languages, client, count', 'ACME Inc.' in texts[0] and '0' in texts[0], True)
check('none ticked', [host.glossary_list.item(i).checkState() for i in range(2)], [Qt.Unchecked, Qt.Unchecked])
host.glossary_list.item(0).setCheckState(Qt.Checked)
check('ticking makes the project use it', [g['id'] for g in glossary.project_glossaries()], [acme])
check('and the project is unsaved', bool(unsaved), True)
check('empty terms said', host.glossary_terms_empty.isHidden(), False)

print('terms')
host.glossary_list.setCurrentRow(0)


def answer(dialog_class, values):
    def exec_(dialog):
        for name, value in values.items():
            widget = getattr(dialog, name)
            widget.setChecked(value) if isinstance(value, bool) else widget.setText(value)
        return 1
    dialog_class.exec = exec_


answer(glossary_ui.TermDialog, {'source': 'Starfleet', 'targets': 'Frota Estelar; Frota da Estrela', 'note': 'Caps'})
host.glossary_add_term.click()
check('added', [(t['source'], t['targets']) for t in glossary.get(acme)['terms']],
      [('Starfleet', ['Frota Estelar', 'Frota da Estrela'])])
check('the project copy too', len(glossary.project_glossaries()[0]['terms']), 1)
check('shown', (host.glossary_terms.rowCount(), host.glossary_terms.item(0, 1).text()),
      (1, 'Frota Estelar; Frota da Estrela'))
answer(glossary_ui.TermDialog, {'source': 'take off', 'targets': 'decolar'})
host.glossary_add_term.click()
host.glossary_search.setText('decol')
check('searched', host.glossary_terms.rowCount(), 1)
check('count said', host.glossary_count.text() != '', True)
host.glossary_search.setText('')
host.glossary_terms.selectRow(1)
answer(glossary_ui.TermDialog, {'targets': 'levantar voo'})
host.glossary_edit_term.click()
check('changed', sorted(t['targets'][0] for t in glossary.get(acme)['terms']), ['Frota Estelar', 'levantar voo'])
host.glossary_terms.selectRow(1)
host.glossary_remove_term.click()
check('removed', [t['source'] for t in glossary.get(acme)['terms']], ['Starfleet'])

print('a project glossary not in the library')
stranger = glossary.validate({'id': 'from-maria', 'name': 'Maria', 'source_language': 'en',
                              'target_language': 'pt-br', 'terms': [{'source': 'warp', 'targets': ['dobra']}]})
session.SUBTITLE.glossaries = glossary.project_glossaries() + [stranger]
glossary.changed()
panel_module.refresh(host)
check('listed, ticked', [(host.glossary_list.item(i).data(Qt.UserRole), host.glossary_list.item(i).checkState())
                         for i in range(host.glossary_list.count()) if host.glossary_list.item(i).data(Qt.UserRole)[0] == 'from-maria'],
      [(('from-maria', False), Qt.Checked)])
panel_module._select(host, 'from-maria')
check('read only', (host.glossary_add_term.isEnabled(), host.glossary_keep.isHidden()), (False, False))
host.glossary_keep.click()
check('kept in the library', 'from-maria' in glossary.library(), True)

print('the editor')
editor = QTextEdit()
translation = QTextEdit()
inserted = []


def insert(text):
    inserted.append(text)


insert.can = lambda: True
highlighter = spelling_highlighter.attach(editor, lambda: 'en-us', glossary_terms=True, insert_translation=insert)
editor.resize(400, 120)
editor.show()
editor.setPlainText('Starfleet, take off at warp.')
app.processEvents()
ranges = [(r.start, r.length, r.format.underlineStyle()) for r in editor.document().firstBlock().layout().formats()]
check('terms underlined in dots', sorted((start, length) for start, length, style in ranges
                                         if style == QTextCharFormat.DotLine), [(0, 9), (23, 4)])
cursor = editor.textCursor()
cursor.setPosition(3)
point = editor.cursorRect(cursor).center()
check('the term under the point', [term['source'] for term, _g in highlighter._terms_at(point)], ['Starfleet'])
check('its tooltip', 'Frota Estelar' in glossary_ui.tooltip(highlighter._terms_at(point)), True)
menu = QMenu()
first = menu.addAction('Copy')
highlighter._glossary_actions(menu, first, point, 'Starfleet')
labels = [action.text() for action in menu.actions()]
check('menu: put the translation in', any('Frota Estelar' in text for text in labels), True)
check('menu: add to glossary', any(text == glossary_ui._('glossary.add_to_glossary') for text in labels), True)
next(action for action in menu.actions() if 'Frota Estelar' in action.text()).trigger()
check('put in', inserted, ['Frota Estelar'])
glossary.detach(acme)
glossary.detach('from-maria')
spelling_highlighter.refresh()
app.processEvents()
ranges = [r for r in editor.document().firstBlock().layout().formats() if r.format.underlineStyle() == QTextCharFormat.DotLine]
check('no glossary: nothing underlined', ranges, [])

print('add to glossary from the editor')
glossary.attach(acme)
answer(glossary_ui.TermDialog, {'targets': 'decolar'})
check('added', glossary_ui.add_term(host, 'take  off'), True)
check('in the glossary', [t['source'] for t in glossary.get(acme)['terms']], ['Starfleet', 'take off'])
glossary.detach(acme)
answer(glossary_ui.GlossaryDialog, {'name': 'Made here'})
answer(glossary_ui.TermDialog, {'targets': 'dobra'})
check('no glossary to write in: one is made first', glossary_ui.add_term(host, 'warp'), True)
made = [g for g in glossary.project_glossaries()]
check('made, used, holding the term', [(g['name'], [t['source'] for t in g['terms']]) for g in made],
      [('Made here', ['warp'])])

print()
print('FAILED: ' + ', '.join(fails) if fails else 'All passed.')
sys.exit(1 if fails else 0)
