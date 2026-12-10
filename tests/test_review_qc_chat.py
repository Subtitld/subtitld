"""Review with the quality check and the chat (interface.review_marks):
approving a subtitle the check finds errors in asks first, or is refused
when the project approves only what passes (a setting kept by the project,
one undo step, sent in a shared project); a quality check problem written
as a note; a chat message about a subtitle written as a note, from its
bubble's button.

The quality check's findings are stood in for; QMessageBox answers are
scripted.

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
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton, QStackedWidget, QVBoxLayout, QWidget
app = QApplication([])
from subtitld.modules import collab_state, history, review, session
from subtitld.modules.segment import Subtitle
from subtitld.interface import left_panel, review_marks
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


from subtitld.modules import docops, quality_check, usf
from subtitld.interface import subtitldcc_chat

host = Host()
panel_module.load(host)
panel_module.translate(host)
host.show()
host.left_panel_stackedwidgets.setCurrentWidget(host.left_panel_review_panel)
app.processEvents()
c1, c2, mark, c3 = session.SUBTITLE.segments

# The check: c1 has a line too long in the original, c3 one in pt-br.
found = {
    'c1': [quality_check.Issue('cpl', 'cpl', c1, None, quality_check.ERROR, {'value': 48, 'limit': 42}),
           quality_check.Issue('cps', 'cps', c1, None, quality_check.WARNING, {'value': 18, 'limit': 17})],
    'c3': [quality_check.Issue('cpl', 'cpl', c3, 'pt-br', quality_check.ERROR, {'value': 50, 'limit': 42})],
}
session.CONFIG['quality_check'] = {'enabled': True}
quality_check.issues_for = lambda cue, ctx=None: found.get(cue.get('id'), [])
c3.setdefault('translations', {})['pt-br'] = 'Terceiro'

asked = []


def answer(reply):
    def question(*args, **kwargs):
        asked.append(('question', args[2]))
        return reply
    QMessageBox.question = question


QMessageBox.information = lambda *args, **kwargs: asked.append(('information', args[2]))

print('Problems')
check('errors only, in words', review_marks.problems(c1), ['48 characters in a line, more than 42'])
check('in the track asked', (review_marks.problems(c3), review_marks.problems(c3, 'pt-br')),
      ([], ['50 characters in a line, more than 42']))
check('none while the check is off', (session.CONFIG['quality_check'].update(enabled=False),
                                      review_marks.problems(c1))[1], [])
session.CONFIG['quality_check']['enabled'] = True

print('Approving a subtitle with problems')
session.SUBTITLE.selected = c1
panel_module.refresh(host)
answer(QMessageBox.No)
host.review_state_buttons[review.APPROVED].click()
check('asked, with the problem', asked[-1][0] == 'question' and '48 characters' in asked[-1][1], True)
check('no: not approved', review.state_of(c1), review.NONE)
check('the button back off', host.review_state_buttons[review.APPROVED].isChecked(), False)
answer(QMessageBox.Yes)
host.review_state_buttons[review.APPROVED].click()
check('yes: approved', review.state_of(c1), review.APPROVED)
asked.clear()
session.SUBTITLE.selected = c2
panel_module.refresh(host)
host.review_state_buttons[review.APPROVED].click()
check('no problems: not asked', (asked, review.state_of(c2)), ([], review.APPROVED))

print('The project approves only what passes')
check('off by default', (host.review_approve_check.isChecked(), review.settings()['approve_needs_check']), (False, False))
host.review_approve_check.click()
check('on', (review.settings()['approve_needs_check'], session.SUBTITLE.review_settings),
      (True, {'approve_needs_check': True}))
answer(QMessageBox.Yes)
review_marks.remember_track('pt-br')
review_marks.set_state(host, c3, review.APPROVED)
check('refused, saying why', (asked[-1][0], '50 characters' in asked[-1][1], review.state_of(c3, 'pt-br')),
      ('information', True, review.NONE))
review_marks.set_state(host, c3, review.CHANGES)
check('other states still set', review.state_of(c3, 'pt-br'), review.CHANGES)
review_marks.remember_track('')
history.history_undo()
history.history_undo()
check('undone: the setting is one step', (session.SUBTITLE.review_settings or {}).get('approve_needs_check', False), False)
panel_module.refresh(host)
check('and the box shows it', host.review_approve_check.isChecked(), False)
host.review_approve_check.click()

print('Approve and next')
asked.clear()
session.SUBTITLE.selected = c1
review.set_state(c1, review.NONE)
panel_module.approve_and_next(host)
check('refused: stays', (review.state_of(c1), session.SUBTITLE.selected is c1), (review.NONE, True))

print('Kept by the project, sent in a shared one')
check('a document field', 'review_settings' in docops.META_FIELDS, True)
snapshot = docops.snapshot(session.SUBTITLE.segments, {}, session.SUBTITLE)
check('in the snapshot', snapshot['meta'].get('review_settings'), {'approve_needs_check': True})
collab_state.start('doc1', 'https://subtitld.cc')
panel_module.refresh(host)
check('a server without review: the box off', host.review_approve_check.isEnabled(), False)
collab_state.clear()
panel_module.refresh(host)

print('A quality check problem as a note')
note_id = review_marks.note_issue(host, found['c1'][0])
check('written on its subtitle', review.notes(c1)[note_id]['text'], '48 characters in a line, more than 42')
check('again: the same note', review_marks.note_issue(host, found['c1'][0]), note_id)
note_id = review_marks.note_issue(host, found['c3'][0])
check('in its track', (review.notes(c3)[note_id]['track'],
                       review.notes(c3)[note_id]['text']), ('pt-br', '50 characters in a line, more than 42'))
history.history_undo()
check('one undo step', note_id in review.notes(c3), False)

print('A chat message as a note')
message = {'id': 'm1', 'text': 'Is "never" right here?', 'cue_id': 'c2', 'at': 0,
           'author': {'handle': 'joao', 'name': 'João Lima'}}
note_id = review_marks.note_message(host, message, me='ana')
check("someone else's, with their name", review.notes(c2)[note_id]['text'], 'João Lima: Is "never" right here?')
mine = dict(message, id='m2', text='Check the timing', author={'handle': 'ana', 'name': 'Ana'})
note_id = review_marks.note_message(host, mine, me='ana')
check('one\'s own as it is', review.notes(c2)[note_id]['text'], 'Check the timing')
check('no subtitle: nothing', review_marks.note_message(host, dict(message, cue_id='gone'), me='ana'), None)
check('deleted: nothing', review_marks.note_message(host, dict(message, deleted=True), me='ana'), None)

print("The bubble's button")
card = subtitldcc_chat.ChatCard(types.SimpleNamespace(window_=host))
card.resize(400, 600)


def buttons(message, me='ana'):
    row = card._message(message, me)
    bubble = row.findChild(subtitldcc_chat._Bubble)
    return [button.toolTip() for button in bubble.buttons]


check("someone else's about a subtitle", buttons(message), ['Make a note of this'])
check('one\'s own: before Edit and Delete', buttons(mine), ['Make a note of this', 'Edit', 'Delete'])
check('about no subtitle', buttons(dict(message, cue_id=None)), [])
check('about one gone', buttons(dict(message, cue_id='gone')), [])
collab_state.start('doc1', 'https://subtitld.cc')
check('a server without review', buttons(message), [])
collab_state.clear()
before = len(review.notes(c2))
row = card._message(dict(message, id='m3', text='A third thought'), 'ana')
row.findChild(subtitldcc_chat._Bubble).buttons[0].click()
check('clicked: written and gone to', (len(review.notes(c2)) - before, session.SUBTITLE.selected is c2), (1, True))

print()
print('FAILED: ' + ', '.join(fails) if fails else 'ALL PASS')
sys.exit(1 if fails else 0)
