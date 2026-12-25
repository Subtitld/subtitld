"""Undo and redo that leave no subtitle selected.

A step remembers the subtitle selected when it began, and undoing it selects
that one again. Where there was none, or it is gone by then, undo said so
with False, and so did a collaborator's change that took the selected
subtitle away; the rest of the program says None. The subtitles list took
the False for a subtitle, looked for it among the subtitles and raised
(ValueError: list.index(x): x not in list), which ended the refresh after
the undo there: the timeline was not repainted and the audio engine was not
given the subtitles again, so their dubs played silent.

Now None is the only "none selected", whatever is given for it.

The real window, with undo and redo run by their shortcuts' own actions
(what Ctrl+Z and Ctrl+Shift+Z trigger), and the subtitles added and removed
as their buttons do it. What an action's command raises Qt does not pass on:
PySide hands it to sys.excepthook, which is where it is caught here. The
audio engine's sync_subtitle_dubs and the timeline's update are counted, then
run as they are. The add-ons catalog fetch is a stand-in, so nothing goes to
the network.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself: the venv holds a NON-editable install, and importing that
instead silently tests stale code.
"""
import os, sys, tempfile, traceback
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
sys.argv = sys.argv[:1]  # subtitld.__main__ parses the command line on import
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import collab_client, history, session, shortcuts, subtitles
from subtitld.modules.addons import installer
from subtitld.modules.segment import Subtitle
from subtitld.interface import left_panel_subtitleslist, playercontrols
from subtitld import __main__ as subtitld_main

installer.fetch_catalog = lambda force_refresh=False, **_kwargs: {}

fails = []


def check(name, got, want):
    # `is` for the three singletons: False == 0 and None is not False, and which of them it is, is the point.
    ok = got is want if want is None or isinstance(want, bool) else got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


print('none selected is None')
subtitle = Subtitle(segments=[{'id': 'a', 'text': 'A'}, {'id': 'b', 'text': 'B'}])
subtitle.selected = subtitle.segments[1]
subtitle.selected = False
check('given False', subtitle.selected, None)
subtitle.selected = subtitle.segments[1]
subtitle['selected'] = False
check('as a key too', subtitle.selected, None)
check('built with it', Subtitle({'segments': [{'id': 'a'}], 'selected': False}).selected, None)
subtitle.selected = subtitle.segments[1]
check('a subtitle still is one', subtitle.selected is subtitle.segments[1], True)


window = subtitld_main.Window()
listview = window.subtitles_panel_qlistwidget
calls = {'timeline': 0, 'dubs': []}
_timeline_update = window.timeline_widget.update
_sync_subtitle_dubs = window.preview_panel_player._audio_device.sync_subtitle_dubs


def _counted_timeline_update(*args):
    calls['timeline'] += 1
    return _timeline_update(*args)


def _counted_sync_subtitle_dubs(segments, *args, **kwargs):
    calls['dubs'].append(segments)
    return _sync_subtitle_dubs(segments, *args, **kwargs)


window.timeline_widget.update = _counted_timeline_update
window.preview_panel_player._audio_device.sync_subtitle_dubs = _counted_sync_subtitle_dubs

# The actions Ctrl+Z and Ctrl+Shift+Z trigger (modules.shortcuts makes one a command, and keeps them).
undo = window._shortcut_actions['history_undo']
redo = window._shortcut_actions['history_redo']
check('undo is on Ctrl+Z', [keys.toString() for keys in undo.shortcuts()], ['Ctrl+Z'])
check('redo on Ctrl+Shift+Z and Ctrl+Y', [keys.toString() for keys in redo.shortcuts()], ['Ctrl+Shift+Z', 'Ctrl+Y'])
check('and they run the undo and redo commands',
      (shortcuts._registry.get_handler('history_undo') is playercontrols.history_undo_command,
       shortcuts._registry.get_handler('history_redo') is playercontrols.history_redo_command), (True, True))

raised_in_slots = []


def _excepthook(kind, error, tb):
    traceback.print_exception(kind, error, tb)
    raised_in_slots.append(f'{kind.__name__} in {traceback.extract_tb(tb)[-1].name}: {error}')


sys.excepthook = _excepthook


def document():
    session.SUBTITLE = Subtitle({'segments': [
        {'id': 'one0000000000001', 'start': 2.0, 'end': 4.0, 'text': 'One', 'speaker': 'A'},
        {'id': 'two0000000000002', 'start': 6.0, 'end': 8.0, 'text': 'Two', 'speaker': 'A'},
        {'id': 'three00000000003', 'start': 10.0, 'end': 12.0, 'text': 'Three', 'speaker': 'A'},
    ], 'selected': None, 'position': 20.0})
    session.SPEAKERS.clear()
    session.SPEAKERS['A'] = {'color': '#ff0000'}
    history.history_clear()
    left_panel_subtitleslist.update(window)
    return session.SUBTITLE.segments


def texts():
    return [segment['text'] for segment in session.SUBTITLE.segments]


def raised_by(function, *args):
    """What `function` raised, with the function it was raised in, or None."""
    try:
        function(*args)
    except Exception as error:
        traceback.print_exc()
        return f'{type(error).__name__} in {traceback.extract_tb(error.__traceback__)[-1].name}: {error}'
    return None


def run(action):
    """Trigger a shortcut's action with the timeline focused, as after a click on it (in a text box Ctrl+Z
    is the box's own). Returns what its command raised, whether the timeline was repainted and whether the
    audio engine was given the subtitles there are now."""
    window.timeline_widget.setFocus()
    repaints, syncs = calls['timeline'], len(calls['dubs'])
    raised_in_slots.clear()
    action.trigger()
    raised = raised_in_slots[0] if raised_in_slots else None
    synced = len(calls['dubs']) > syncs and calls['dubs'][-1] is session.SUBTITLE.segments
    return raised, calls['timeline'] > repaints, synced


def shown():
    """The row the list shows as selected, or None."""
    rows = [index.row() for index in listview.selectionModel().selectedIndexes()]
    return rows[0] if rows else None


print('a change made with none selected')
segments = document()
subtitles.add_subtitle(position=30.0, duration=2.0)
check('a subtitle added, none selected', (len(segments), session.SUBTITLE.selected), (4, None))
raised, repainted, synced = run(undo)
check('undo raises nothing', raised, None)
check('the subtitle is gone', texts(), ['One', 'Two', 'Three'])
check('none is selected', session.SUBTITLE.selected, None)
check('nor in the list', shown(), None)
check('the timeline is repainted', repainted, True)
check('the audio engine is given the subtitles again', synced, True)
raised, repainted, synced = run(redo)
check('redo raises nothing', raised, None)
check('the subtitle is back', len(segments), 4)
check('none is selected', session.SUBTITLE.selected, None)
check('the timeline is repainted', repainted, True)
check('the audio engine is given the subtitles again', synced, True)

print('a subtitle added with the button, none selected before')
segments = document()
playercontrols.add_subtitle_button_clicked(window)
added = session.SUBTITLE.selected
check('the new one is selected', added is not None and added is segments[-1], True)
raised, repainted, synced = run(undo)
check('undo raises nothing', raised, None)
check('the subtitle is gone', texts(), ['One', 'Two', 'Three'])
check('none is selected, as before it', session.SUBTITLE.selected, None)
check('nor in the list', shown(), None)
check('the timeline is repainted', repainted, True)
check('the audio engine is given the subtitles again', synced, True)
raised, repainted, synced = run(redo)
check('redo raises nothing', raised, None)
check('the subtitle is back, and selected', session.SUBTITLE.selected is segments[-1] and len(segments) == 4, True)
check('in the list too', shown(), 3)

print('the selected subtitle removed, undone and redone')
segments = document()
session.SUBTITLE.selected = segments[1]
playercontrols.remove_selected_subtitle_button_clicked(window)
check('removed, none selected', (texts(), session.SUBTITLE.selected), (['One', 'Three'], None))
raised, repainted, synced = run(undo)
check('undo raises nothing', raised, None)
check('it is back, and selected', (texts(), session.SUBTITLE.selected is segments[1]), (['One', 'Two', 'Three'], True))
check('in the list too', shown(), 1)
raised, repainted, synced = run(redo)
check('redo raises nothing', raised, None)
check('it is gone again', texts(), ['One', 'Three'])
check('none is selected', session.SUBTITLE.selected, None)
check('nor in the list', shown(), None)
check('the timeline is repainted', repainted, True)
check('the audio engine is given the subtitles again', synced, True)

print('the subtitle selected when the step began is gone')
segments = document()
two = segments[1]
session.SUBTITLE.selected = two
history.history_append()
two['text'] = 'Two, changed'
session.set_unsaved()
# A collaborator removes it: not a step of this person's undo.
collab_client.SessionLive().apply([{'op': 'cue.delete', 'id': two['id']}])
check('it is gone, and none is selected', (texts(), session.SUBTITLE.selected), (['One', 'Three'], None))
check('the list takes it', raised_by(left_panel_subtitleslist.update, window), None)
check('showing none selected', shown(), None)
raised, repainted, synced = run(undo)
check('undo raises nothing', raised, None)
check('what is there stays', texts(), ['One', 'Three'])
check('none is selected', session.SUBTITLE.selected, None)
check('nor in the list', shown(), None)
check('the timeline is repainted', repainted, True)
check('the audio engine is given the subtitles again', synced, True)
raised, repainted, synced = run(redo)
check('redo raises nothing', raised, None)
check('none is selected', session.SUBTITLE.selected, None)

print()
print('FAILED:' if fails else 'ALL PASS', fails if fails else '')
sys.exit(1 if fails else 0)
