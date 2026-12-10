"""The Review panel (interface.left_panel_review): progress, the selected
subtitle's state buttons, notes written, answered, resolved, edited and
deleted, quotes taken from the words selected, the filter's list, going to
the next subtitle to look at, approve and next, every change one undo
step, and a shared project whose server does not take notes only shown.

The window around the panel is a stand-in; the timeline only counts its
refreshes.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, sys, tempfile, types
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QStackedWidget, QVBoxLayout, QWidget
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
app = QApplication([])
from subtitld.modules import collab_state, history, review, session
from subtitld.modules.segment import Subtitle
from subtitld.interface import left_panel
from subtitld.interface import left_panel_review as panel_module

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


calls = {'timeline': 0}


class Host(QWidget):
    def __init__(self):
        super().__init__()
        self.resize(420, 1400)
        self.setLayout(QVBoxLayout())
        self.left_panel_navigation = QWidget()
        self.left_panel_navigation.setLayout(QVBoxLayout())
        self.left_panel_navigation.layout().addStretch()
        self.layout().addWidget(self.left_panel_navigation)
        self.left_panel_stackedwidgets = QStackedWidget()
        self.layout().addWidget(self.left_panel_stackedwidgets)
        self.timeline_widget = types.SimpleNamespace(update=lambda: calls.__setitem__('timeline', calls['timeline'] + 1))
        self.preview_panel_player = types.SimpleNamespace(set_position=lambda position: None)


session.CONFIG = {'review': {'author_name': 'Ana'}, 'translation': {}}
session.SUBTITLE = Subtitle({'segments': [
    {'id': 'c1', 'start': 1.0, 'end': 2.0, 'text': 'I <i>never</i> said that.', 'speaker': 'A',
     'translations': {'pt-br': 'Eu nunca disse isso.'}},
    {'id': 'c2', 'start': 3.0, 'end': 4.0, 'text': 'Second', 'speaker': 'A'},
    {'id': 'm1', 'start': 3.5, 'end': 3.5, 'text': 'A mark', 'kind': 'mark', 'category': 'note'},
    {'id': 'c3', 'start': 5.0, 'end': 6.0, 'text': 'Third', 'speaker': 'B'},
], 'selected': None, 'language': 'en-us'})
collab_state.clear()
session.document_loaded()
history.history_clear()

host = Host()
panel_module.load(host)
panel_module.translate(host)
host.show()
host.left_panel_stackedwidgets.setCurrentWidget(host.left_panel_review_panel)
app.processEvents()


def cue(cue_id):
    return next(item for item in session.SUBTITLE.segments if item['id'] == cue_id)


def select(cue_id):
    session.SUBTITLE.selected = cue(cue_id)
    QTest.qWait(320)      # the panel looks at the selection four times a second


def buttons(text):
    app.processEvents()
    return [b for b in host.review_threads.findChildren(QPushButton) if b.text() == text and b.isVisible()]


print('Nothing selected')
check('progress', host.review_summary.text(), '0 of 3 approved · 0 with changes asked · 0 open notes')
check('asks to pick one', host.review_selected_title.text(), 'Pick a subtitle to write a note on it or set its state.')
check('tracks: the original and pt-br', [host.review_track.itemData(i) for i in range(host.review_track.count())],
      ['', 'pt-br'])

print('A note on the selected subtitle')
select('c1')
check('its text, formatting left out', host.review_text.toPlainText(), 'I never said that.')
check('the add button waits for words', host.review_add.isEnabled(), False)
cursor = host.review_text.textCursor()
cursor.setPosition(2)
cursor.setPosition(7, QTextCursor.KeepAnchor)
host.review_text.setTextCursor(cursor)
check('quoting the words selected', host.review_quote.text(), 'Quoting “never”')
host.review_note.setPlainText('Stress this word?')
host.review_add.click()
notes = review.notes(cue('c1'))
(first_id, first), = notes.items()
check('written', (first['text'], first['author_name'], first.get('quote'), first.get('quote_start')),
      ('Stress this word?', 'Ana', 'never', 5))
check('the box is empty again', host.review_note.toPlainText(), '')
app.processEvents()
check('shown', [l.text() for l in host.review_threads.findChildren(QLabel) if l.text() == 'Stress this word?'
                and l.isVisible()],
      ['Stress this word?'])
check('progress counts it', host.review_summary.text(), '0 of 3 approved · 0 with changes asked · 1 open notes')

print('Answering, resolving')
buttons('Answer')[0].click()
check('the box answers', (host.review_add.text(), host.review_cancel_reply.isVisible()), ('Answer', True))
host.review_note.setPlainText('Yes, italic is enough.')
host.review_add.click()
answers = review.threads(cue('c1'))[0][2]
check('an answer to the thread', [(a['text'], a['reply_to']) for _id, a in answers],
      [('Yes, italic is enough.', first_id)])
check('back to new notes', host.review_add.text(), 'Add note')
buttons('Resolve')[0].click()
check('resolved', review.notes(cue('c1'))[first_id].get('resolved'), True)
check('no open notes', host.review_summary.text(), '0 of 3 approved · 0 with changes asked · 0 open notes')
buttons('Reopen')[0].click()
check('open again', review.notes(cue('c1'))[first_id].get('resolved'), None)

print('Undo')
history.history_undo()
check('one undo takes the reopen back', review.notes(cue('c1'))[first_id].get('resolved'), True)
history.history_redo()

print('States')
host.review_state_buttons[review.CHANGES].click()
check('changes asked', review.state_of(cue('c1')), review.CHANGES)
check('the button shows it', [s for s, b in host.review_state_buttons.items() if b.isChecked()], [review.CHANGES])
host.review_state_buttons[review.CHANGES].click()
check('clicked again: none', review.state_of(cue('c1')), review.NONE)
host.review_state_buttons[review.APPROVED].click()
check('approved', host.review_state_info.text().startswith('Approved by Ana'), True)
cue('c1')['text'] = 'I never said this.'
panel_module.refresh(host)
check('edited since', (host.review_state_info.text(), [s for s, b in host.review_state_buttons.items()
                                                       if b.isChecked()]),
      ('Edited since Ana approved it: to review again', [review.REVIEW]))

print('A translation')
host.review_track.setCurrentIndex(1)
panel_module.refresh(host)
check('its text', host.review_text.toPlainText(), 'Eu nunca disse isso.')
check('its own notes and state', (review.threads(cue('c1'), 'pt-br'), review.state_of(cue('c1'), 'pt-br')),
      ([], review.NONE))
host.review_note.setPlainText('Jamais?')
host.review_add.click()
check('a note about pt-br', [n.get('track') for n in review.notes(cue('c1')).values() if n['text'] == 'Jamais?'],
      ['pt-br'])
host.review_track.setCurrentIndex(0)
panel_module.refresh(host)

print('Editing and deleting one\'s own')
panel_module._edit_note = lambda self, item, note_id: panel_module._edit(
    self, lambda: review.edit_note(item, note_id, 'Stress it?'))
buttons('Edit')[0].click()
check('edited', review.notes(cue('c1'))[first_id]['text'], 'Stress it?')
review.notes(cue('c1'))[first_id]['author_name'] = 'Someone else'
panel_module.refresh(host)
check('not mine: no edit or delete on it', len(buttons('Edit')), 1)      # the answer is still mine
review.notes(cue('c1'))[first_id]['author_name'] = 'Ana'

print('The list and going through')
review.add_note(cue('c3'), 'Name?')
review.set_state(cue('c2'), review.CHANGES)
panel_module.refresh(host)
check('attention: open notes and changes asked', [host.review_list.item(i).data(0x0100)['id']
                                                  for i in range(host.review_list.count())], ['c1', 'c2', 'c3'])
host.review_filter.setCurrentIndex(host.review_filter.findData('changes'))
panel_module.refresh_list(host)
check('changes asked only', [host.review_list.item(i).data(0x0100)['id'] for i in range(host.review_list.count())],
      ['c2'])
host.review_list.itemClicked.emit(host.review_list.item(0))
check('picking goes to it', session.SUBTITLE.selected['id'], 'c2')
host.review_next.click()
check('next to look at', session.SUBTITLE.selected['id'], 'c3')
host.review_previous.click()
check('previous', session.SUBTITLE.selected['id'], 'c2')
host.review_approve_next.click()
check('approve and next: the next not approved', (review.state_of(cue('c2')), session.SUBTITLE.selected['id']),
      (review.APPROVED, 'c3'))
check('the mark is never one', all(item.get('kind') != 'mark' for item in [session.SUBTITLE.selected]), True)

print('A shared project whose server does not take notes')
collab_state.start('doc1', 'https://subtitld.cc')
panel_module.refresh(host)
check('says so', host.review_blocked.isVisible(), True)
check('nothing can be written', (host.review_add.isEnabled(), host.review_state_buttons[review.APPROVED].isEnabled(),
                                 len(buttons('Resolve')) + len(buttons('Delete'))), (False, False, 0))
before = dict(review.notes(cue('c1')))
panel_module._set_state(host, review.CHANGES)
check('and nothing is', (review.notes(cue('c1')) == before, review.state_of(cue('c1'))), (True, review.REVIEW))
collab_state.STATE['features'] = ['review']
panel_module.refresh(host)
check('a server that takes them: writable again', (host.review_blocked.isVisible(),
                                                   host.review_state_buttons[review.APPROVED].isEnabled()),
      (False, True))
collab_state.clear()

print('Notes are words, not HTML')
review.add_note(cue('c1'), '<b>bold</b> & <a href="x">link</a>')
select('c1')
panel_module.refresh(host)
app.processEvents()
labels = [l for l in host.review_threads.findChildren(QLabel) if 'bold' in l.text() and l.isVisible()]
check('shown as written', [(l.text(), l.textFormat()) for l in labels][:1],
      [('<b>bold</b> & <a href="x">link</a>', panel_module.Qt.PlainText)])

print()
print('FAILED: ' + ', '.join(fails) if fails else 'ALL PASS')
sys.exit(1 if fails else 0)
