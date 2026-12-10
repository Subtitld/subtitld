"""Review outside its panel (interface.review_marks): the state bar and the
note badge as they are painted, the hover text, the Review menu and what
its actions do (one undo step each, nothing in a shared project whose
server does not take notes), the timeline's track, and the review keys
registered for the keyboard panel.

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
from PySide6.QtWidgets import QApplication, QMenu, QWidget
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtCore import QRectF
app = QApplication([])
from subtitld.modules import collab_state, history, review, session
from subtitld.modules.segment import Subtitle
from subtitld.modules import shortcuts
from subtitld.interface import review_marks
from subtitld.interface import left_panel_review  # noqa: F401  (registers the keys)

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


session.CONFIG = {'review': {'author_name': 'Ana'}, 'translation': {}}
session.SUBTITLE = Subtitle({'segments': [
    {'id': 'c1', 'start': 1.0, 'end': 2.0, 'text': 'One', 'speaker': 'A', 'translations': {'pt-br': 'Um'}},
    {'id': 'm1', 'start': 2.5, 'end': 2.5, 'text': 'A mark', 'kind': 'mark', 'category': 'note'},
], 'selected': None, 'language': 'en-us'})
collab_state.clear()
session.document_loaded()
history.history_clear()
cue, mark = session.SUBTITLE.segments


def painted(draw, size=(120, 40)):
    image = QImage(*size, QImage.Format_ARGB32)
    image.fill(QColor('#000000'))
    painter = QPainter(image)
    result = draw(painter, QRectF(0, 0, *size))
    painter.end()
    return image, result


print('The state bar')
image, _ = painted(lambda p, r: review_marks.paint_state_bar(p, r, cue))
check('no state: nothing', image.pixelColor(1, 20).name(), '#000000')
review.set_state(cue, review.CHANGES)
image, _ = painted(lambda p, r: review_marks.paint_state_bar(p, r, cue))
check('changes asked: red along the left', (image.pixelColor(1, 20).name(), image.pixelColor(10, 20).name()),
      ('#e0574f', '#000000'))
image, _ = painted(lambda p, r: review_marks.paint_state_bar(p, r, cue, vertical=False))
check('along the bottom', (image.pixelColor(60, 38).name(), image.pixelColor(60, 30).name()), ('#e0574f', '#000000'))
image, _ = painted(lambda p, r: review_marks.paint_state_bar(p, r, cue, 'pt-br'))
check('the translation has its own (none)', image.pixelColor(1, 20).name(), '#000000')
image, _ = painted(lambda p, r: review_marks.paint_state_bar(p, r, mark))
check('a mark has none', image.pixelColor(1, 20).name(), '#000000')

print('The note badge')
_, badge = painted(lambda p, r: review_marks.paint_note_badge(p, r, cue))
check('no notes: none', badge, None)
review.add_note(cue, 'First')
second = review.add_note(cue, 'Second')
image, badge = painted(lambda p, r: review_marks.paint_note_badge(p, r, cue))
check('two open: at the top right', (badge is not None and badge.right() <= 116 and badge.top() == 4), True)
check('in the badge colour', image.pixelColor(int(badge.left()) + 2, int(badge.center().y())).name(), '#4fa3e0')
review.resolve(cue, second)
check('a resolved one is not counted', review_marks.open_count(cue), 1)
_, badge = painted(lambda p, r: review_marks.paint_note_badge(p, r, cue), size=(12, 10))
check('no room: none', badge, None)

print('Hovering')
check('state and the first open note', review_marks.tooltip(cue), 'Changes asked\nAna: First')
review.add_note(cue, 'Third')
check('and how many are open', review_marks.tooltip(cue).splitlines()[-1], 'Open notes: 2')
check('a mark says nothing', review_marks.tooltip(mark), '')

print('The Review menu')
window = QWidget()
menu = QMenu()
sub = review_marks.add_menu(menu, window, cue)
actions = [a.text() for a in sub.actions() if a.text()]
check('its actions', actions, ['Write a note…', 'Not reviewed', 'To review', 'Changes asked', 'Approved'])
check('the state checked', [a.text() for a in sub.actions() if a.isChecked()], ['Changes asked'])
next(a for a in sub.actions() if a.text() == 'Approved').trigger()
check('approved from the menu', review.state_of(cue), review.APPROVED)
history.history_undo()
check('one undo step', review.state_of(cue), review.CHANGES)
check('no menu for a mark', review_marks.add_menu(QMenu(), window, mark), None)

print('The timeline\'s track')
check('the original by default', review_marks.track(), '')
review_marks.remember_track('pt-br')
check('the panel\'s', review_marks.track(), 'pt-br')
review_marks.remember_track('fr')
check('one the project does not have: the original', review_marks.track(), '')
review_marks.remember_track('pt-br')
holder = QMenu()
sub = review_marks.add_menu(holder, window, cue)
next(a for a in sub.actions() if a.text() == 'To review').trigger()
check('the menu sets that track', (review.state_of(cue, 'pt-br'), review.state_of(cue)), (review.REVIEW, review.CHANGES))
review_marks.remember_track('')

print('A shared project whose server does not take notes')
collab_state.start('doc1', 'https://subtitld.cc')
holder = QMenu()
sub = review_marks.add_menu(holder, window, cue)
check('the actions are off', [a.isEnabled() for a in sub.actions() if a.text()], [False] * 5)
review_marks.set_state(window, cue, review.APPROVED)
check('and do nothing', review.state_of(cue), review.CHANGES)
collab_state.clear()

print('Keys')
registered = shortcuts._registry.get_all_commands()
keys = {command: shortcuts._registry.get_default_keys(command) for command in registered}
check('registered', {c: keys.get(c) for c in ('review_next', 'review_previous', 'review_next_unapproved',
                                               'review_approve_next', 'review_add_note', 'review_ask_changes')},
      {'review_next': ['N'], 'review_previous': ['Shift+N'], 'review_next_unapproved': ['Alt+N'],
       'review_approve_next': ['A'], 'review_add_note': ['R'], 'review_ask_changes': ['Shift+R']})
taken = {}
for command, values in keys.items():
    for value in values or []:
        taken.setdefault(value, []).append(command)
check('no key shared with another command', {k: v for k, v in taken.items() if len(v) > 1}, {})

print()
print('FAILED: ' + ', '.join(fails) if fails else 'ALL PASS')
sys.exit(1 if fails else 0)
