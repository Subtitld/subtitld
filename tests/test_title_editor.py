"""The title editor (interface/title_editor.py): a theme's code changed with
its preview and problems beside it, a version of its own for one title and
no other, kept in the project's file, and the user's own themes from the
Interface panel's cards.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, sys, tempfile, time
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['QTWEBENGINE_CHROMIUM_FLAGS'] = os.environ.get('QTWEBENGINE_CHROMIUM_FLAGS', '') + ' --disable-gpu'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.interface import animation_dialog, html_theme_browser, subtitle_renderer, title_canvas, title_editor, title_panel
from subtitld.modules import config, file_io, history, session, subtitle_styles, theme_store, themes, title_themes
from subtitld.modules.segment import Segment, Subtitle

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}'[:200] + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def until(condition, seconds=15):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        loop = QEventLoop()
        QTimer.singleShot(20, loop.quit)
        loop.exec()
    return condition()


def replace_in(editor, old, new):
    """`old` in the code made `new`, as typing over it does."""
    editor.code.moveCursor(QTextCursor.Start)
    assert editor.code.find(old), old
    editor.code.textCursor().insertText(new)
    editor.check()


session.CONFIG = config.Config(Path(tempfile.mkdtemp()) / 'c.config')
session.SUBTITLE = Subtitle(segments=[])
session.VIDEO = {'framerate': 25}
LOWER = themes.available()['subtitld.lower_third']

print('the code, as it came')
editor = title_editor.TitleEditor(LOWER.html, 'title')
check('nothing changed: the same bytes', (editor.changed(), editor.text() == LOWER.html), (False, True))
check('it works, and may be saved', (editor.ok, editor.accept_button.isEnabled()), (True, True))
check('its name', editor.name_edit.text(), LOWER.name)
check('the draft is no theme to pick', themes.DRAFT in themes.available() or themes.DRAFT in title_themes.available(), False)
editor.name_edit.setText('Ação 🎬')
editor.name_edit.editingFinished.emit()
different = [(a, b) for a, b in zip(LOWER.html.split('\n'), editor.text().split('\n')) if a != b]
check('renamed: one line of it', (len(different), themes.parse(editor.text()).name), (1, 'Ação 🎬'))
editor.name_edit.setText('Again 🎬 x')
editor.name_edit.editingFinished.emit()
check('and again, past an emoji', themes.parse(editor.text()).name, 'Again 🎬 x')
editor.code.undo()
editor.code.undo()
check('undone: as it came', editor.text() == LOWER.html, True)

print('broken, and put right')
worked = editor.theme
replace_in(editor, '"slice"', '"slise"')
check('it says so, at the line', (editor.ok, editor.problems.count(), editor.problems.item(0).data(Qt.UserRole)),
      (False, 1, LOWER.html[:LOWER.html.index('"slice"')].count('\n') + 1))
check('cannot be saved', editor.accept_button.isEnabled(), False)
editor.accept()
check('not by the way round either', editor.result_html, None)
check('the preview keeps the last that worked', editor.theme is worked and themes.drafts[themes.DRAFT][0].slice, worked.slice)
editor.code.undo()
editor.check()
check('put right', (editor.ok, editor.problems.count()), (True, 0))
for css, says in (('} .a { color: red }', '}'), ('.a { color: red', '{'), ('.a { animation: gone 1s }', 'gone')):
    replace_in(editor, '</style>', css + ' </style>')
    check(f'{css}: told, and may be saved', (editor.problems.count() > 0 and says in editor.problems.item(0).text().split(':', 1)[1],
                                             editor.ok), (True, True))
    editor.code.undo()
    editor.check()
replace_in(editor, '"kind": "title"', '"kind": "subtitle"')
check('a title does not become a subtitle theme', editor.ok, False)
editor.code.undo()
editor.check()

print('typing')
editor.code.moveCursor(QTextCursor.Start)
editor.code.find('<style>')
editor.code.moveCursor(QTextCursor.EndOfBlock)
editor.resize(1000, 700)
editor.show()
QTest.keyClick(editor.code, Qt.Key_Return)
QTest.keyClicks(editor.code, '  .x {')
QTest.keyClick(editor.code, Qt.Key_Return)
check('the line after a { is further in', editor.code.textCursor().block().text(), '    ')
QTest.keyClicks(editor.code, 'width: var(--stage-w')
check('a name offered', (editor.code.completer.popup().isVisible(), editor.code.completer.currentCompletion()), (True, '--stage-width'))
editor.code.complete(editor.code.completer.currentCompletion())
check('and taken', editor.code.textCursor().block().text(), '    width: var(--stage-width')
editor.code.completer.popup().hide()
title_editor.ask, asked = (lambda *a: asked.append(a) or False), []
editor.reject()
check('closing asks first, when something would be lost', (len(asked), editor.isVisible()), (1, True))
title_editor.ask = lambda *a: True
editor.reject()
check('closed: no draft left', (editor.isVisible(), themes.drafts), (False, {}))
check('nor its files', list((session.PATH_SUBTITLD_USER_CACHE / 'themes').glob('draft.*')), [])

print('line ends')
windows = LOWER.html.replace('\n', '\r\n')
editor = title_editor.TitleEditor(windows, 'title')
check('Windows\' kept as they came', editor.text() == windows, True)
replace_in(editor, '"slice"', '"slice" ')
check('and in what is changed', editor.text(), windows.replace('"slice"', '"slice" '))
editor.code.undo()
editor.reject()
spaced = LOWER.html.replace('"name": "', '"name": "\u00a0')
editor = title_editor.TitleEditor(spaced, 'title')
replace_in(editor, '"slice"', '"slice" ')
check('no-break spaces too', editor.text(), spaced.replace('"slice"', '"slice" '))
editor.reject()

if not subtitle_renderer.available():
    print('  [SKIP] no QtWebEngine to draw with')
else:
    print('the preview')
    cue = Segment({'kind': 'title', 'start': 10, 'end': 14, 'text': 'Maria Souza', 'title_theme': LOWER.id,
                   'title_slots': {'role': 'Reporter'}, 'title_settings': {}})
    editor = title_editor.TitleEditor(LOWER.html, 'title', cue=cue)
    editor.show()

    def layer():
        renderer = editor.preview.renderer
        hits = renderer.stats['hits']
        found = renderer.layers([editor.preview.cue], editor.preview.at)
        return found[0] if found and renderer.stats['hits'] > hits else None
    check('drawn', until(lambda: layer() is not None), True)
    before = layer()
    check('as long as the title', editor.length(), 4.0)
    replace_in(editor, 'data-slot="main"', 'data-slot="main" ')
    replace_in(editor, '</style>', '[data-slot="main"] { letter-spacing: 20px !important } </style>')
    check('drawn as it is typed: wider', until(lambda: layer() is not None and layer()[0].width() > before[0].width()), True)
    wide = layer()[0].width()
    editor.sample_box.setCurrentIndex(1)
    check('a shorter text to try', until(lambda: layer() is not None and layer()[0].width() < wide), True)
    check('which is not in the file', 'Ana' in editor.text(), False)
    editor.empty_check.setChecked(True)
    check('the other parts empty', editor.preview.cue['title_slots']['role'], '')
    picture = editor.preview.still(editor._middle())
    check('a picture for its card', picture is not None and picture.size().toTuple(), title_canvas.PICTURE)
    editor.reject()
    check('its helper is closed', editor.preview.renderer, None)

print('Edit design: a version for one title')
history.ALL_HISTORY.clear()
first = Segment({'kind': 'title', 'start': 0, 'end': 4, 'text': 'One', 'title_theme': LOWER.id, 'title_slots': {},
                 'title_settings': {'name_size': 80}})
second = Segment({'kind': 'title', 'start': 5, 'end': 9, 'text': 'Two', 'title_theme': LOWER.id, 'title_slots': {},
                  'title_settings': {}})
session.SUBTITLE.segments += [first, second]
session.capture_changes()


def run(change, save=True):
    """animation_dialog.run in the person's place: `change` the editor, then Save or Cancel."""
    def act(editor, _window=None):
        if change is not None:
            change(editor)
        editor.accept() if save else editor.reject()
        return bool(editor.result())
    title_editor.animation_dialog.run, was = act, animation_dialog.run
    return was


real_run = run(None, save=False)
check('Cancel: nothing made', (title_editor.edit_title(first), first['title_theme'], len(themes._carried)), (False, LOWER.id, 0))
run(None)
check('Save with nothing changed: nothing made either', (title_editor.edit_title(first), len(themes._carried)), (False, 0))
run(lambda editor: replace_in(editor, '</style>', '.a { color: red } </style>'))
check('saved', title_editor.edit_title(first), True)
made = first['title_theme']
check('the title\'s own, by a name of its own', (made.startswith(themes.LOCAL), title_themes.of(first).name != LOWER.name), (True, True))
check('its settings go on', title_themes.values(first)['name_size'], 80)
check('the other title and the theme as they were', (second['title_theme'], themes.available()[LOWER.id].html == LOWER.html), (LOWER.id, True))
name = title_themes.of(first).name
check('edited again', title_editor.edit_title(first), True)
again = first['title_theme']
check('a new version, its name the same', (again != made, title_themes.of(first).name), (True, name))
history.history_undo()
check('undo: the version before', session.SUBTITLE.segments[0]['title_theme'], made)
history.history_undo()
check('and the theme it came from', session.SUBTITLE.segments[0]['title_theme'], LOWER.id)
history.history_redo()
history.history_redo()
check('redo', session.SUBTITLE.segments[0]['title_theme'], again)
panel = title_panel.TitlePanel(lambda: session.SUBTITLE.segments[1])
panel.refresh()
check('not offered to another title', any(str(panel.combobox.itemData(n)).startswith(themes.LOCAL) for n in range(panel.combobox.count())), False)
panel.title = lambda: session.SUBTITLE.segments[0]
panel.refresh()
check('its own title has it', panel.combobox.currentData(), again)

print('in the project\'s file')
check('always, without asking to include themes', [t.id for t in themes.to_embed(session.SUBTITLE.segments)], [again])
project = Path(tempfile.mkdtemp()) / 'p.usfx'
file_io.save_file(str(project), 'USFX')
html = themes.available()[again].html
themes.carry({})
check('gone with the project', again in themes.available(), False)
session.SUBTITLE.segments = file_io.process_subtitles_file(str(project))[0]
check('back with it', again in themes.available() and themes.available()[again].html == html, True)

print('the Interface panel\'s cards')
browser = html_theme_browser.HtmlThemeBrowser('title')
check('a title\'s own version is no card', [c for c in browser.mine if c.info['theme_id'].startswith(themes.LOCAL)], [])
check('every one has a pencil', all(card.edit is not None for card in browser.mine), True)
browser.new_title()
own = [theme for theme in themes.available('title').values() if theme.id.startswith(themes.OWN)]
check('New title: one of the user\'s', (len(own), own[0].path.parent == themes.folders()[1][0]), (1, True))
if subtitle_renderer.available():
    check('with its picture', html_theme_browser.picture(own[0]) is not None, True)
card = next(c for c in browser.mine if c.info['theme_id'] == own[0].id)
check('on a card, which can go', card.remove is not None, True)
card.edit.click()
check('edited in its place', [t.id for t in themes.available('title').values() if t.id.startswith(themes.OWN)], [own[0].id])
check('its code changed', '.a { color: red }' in themes.available()[own[0].id].html, True)
title_editor.ask = lambda *a: False
card = next(c for c in browser.mine if c.info['theme_id'] == own[0].id)
card.remove.click()
check('removing asks', own[0].id in themes.available(), True)
title_editor.ask = lambda *a: True
card.remove.click()
check('and then does', (own[0].id in themes.available(), own[0].path.exists()), (False, False))
theme_store.use_file('subtitld.clear_sight')
subtitle_styles.set_value('font_size', 77)
made = title_editor.edit_theme('subtitld.clear_sight')
check('a subtitle theme: a new one of the user\'s', made.startswith(themes.OWN), True)
check('in use in its place, with its settings', (subtitle_styles.current_id(), subtitle_styles.values()['font_size']), (made, 77))
title_editor.animation_dialog.run = real_run

print()
print('ALL PASS' if not fails else f'{len(fails)} FAILED: {fails}')
sys.stdout.flush()
os._exit(1 if fails else 0)
