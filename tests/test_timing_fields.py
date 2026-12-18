"""The start, duration and end fields under the text: typed and let go
(Enter or leaving the field), they move the selected cue, any kind of it,
as one undo step; what is not a time, or not a cue's, puts the field back.
- utils.parse_timeline_time_str reads what get_timeline_time_str writes.
- A start keeps the end; with the duration lock, the length (the cue moves).
- An end keeps the start; with the lock, the length. A duration moves the end.
- A negative start, an end before the start, a locked cue, a viewer: nothing.
- A cue typed past another takes its place in the list.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, sys, tempfile, types
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton
app = QApplication([])
from subtitld.modules import session, history, cue_kinds, utils
from subtitld.modules.segment import Subtitle
from subtitld.interface import left_panel_subtitleslist as panel

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


print('reading a typed time')
for text, want in (('04.180', 4.18), ('4.18', 4.18), ('1:02.5', 62.5), ('01:00:02,000', 3602.0),
                   (' 7 ', 7.0), ('10', 10.0), ('', None), ('abc', None), ('-1', None), ('1:75', None),
                   ('1.5:20', None), ('1:2:3:4', None), ('1::2', None)):
    check(f'{text!r}', utils.parse_timeline_time_str(text), want)
check('reads what it writes', utils.parse_timeline_time_str(utils.get_timeline_time_str(3725.25, ms=True)), 3725.25)

print('the times a typed value makes')
check('start keeps the end', panel.new_times(4, 6, 'start', 3, False), (3, 6))
check('start keeps the length when locked', panel.new_times(4, 6, 'start', 3, True), (3, 5))
check('end keeps the start', panel.new_times(4, 6, 'end', 9, False), (4, 9))
check('end keeps the length when locked', panel.new_times(4, 6, 'end', 9, True), (7, 9))
check('duration moves the end', panel.new_times(4, 6, 'duration', 10, False), (4, 14))
check('a start after the end: none', panel.new_times(4, 6, 'start', 7, False), None)
check('a zero duration: none', panel.new_times(4, 6, 'duration', 0, False), None)
check('a locked end before zero: none', panel.new_times(4, 6, 'end', 1, True), None)


class Window:
    """What timing_edited touches of the main window."""
    def __init__(self):
        self.subtitles_panel_simplelist_properties_start_timing_qlineedit = QLineEdit()
        self.subtitles_panel_simplelist_properties_duration_timing_qlineedit = QLineEdit()
        self.subtitles_panel_simplelist_properties_ending_timing_qlineedit = QLineEdit()
        self.subtitles_panel_simplelist_properties_duration_timing_lock_button = QPushButton()
        self.subtitles_panel_simplelist_properties_duration_timing_lock_button.setCheckable(True)
        self.subtitles_panel_qlistwidget = types.SimpleNamespace(update_content=lambda: None)
        self.timeline_widget = types.SimpleNamespace(_apply_geometry=lambda: None, update=lambda: None)


panel.update = panel.show_timing
window = Window()
fields = {'start': window.subtitles_panel_simplelist_properties_start_timing_qlineedit,
          'duration': window.subtitles_panel_simplelist_properties_duration_timing_qlineedit,
          'end': window.subtitles_panel_simplelist_properties_ending_timing_qlineedit}


def shown():
    return tuple(fields[which].text() for which in ('start', 'duration', 'end'))


def project():
    session.SUBTITLE = Subtitle(segments=[
        {'id': 'a', 'start': 1.0, 'end': 3.0, 'text': 'one'},
        dict(cue_kinds.new_video_layer(4.18, 6.18, layer=1, text='Layer'), id='v'),
        {'id': 'b', 'start': 8.0, 'end': 9.0, 'text': 'two'}])
    history.history_clear()
    session.SUBTITLE.selected = session.SUBTITLE.segments[1]
    panel.show_timing(window)


def typed(which, text):
    fields[which].setText(text)
    panel.timing_edited(window, which)
    cue = session.SUBTITLE.selected
    return (cue['start'], cue['end'])


print('typed in the fields')
project()
check('shown', shown(), ('04.180', '02.000', '06.180'))
check('the duration of the screenshot: the end follows', typed('duration', '10.000'), (4.18, 14.18))
check('the fields agree', shown(), ('04.180', '10.000', '14.180'))
history.history_undo()
layer = next(cue for cue in session.SUBTITLE.segments if cue.get('id') == 'v')
check('one undo step takes it back', (layer['start'], layer['end']), (4.18, 6.18))

project()
check('a start keeps the end', typed('start', '5'), (5.0, 6.18))
window.subtitles_panel_simplelist_properties_duration_timing_lock_button.setChecked(True)
check('locked: a start moves the cue', typed('start', '4'), (4.0, 5.18))
check('locked: an end moves the cue', typed('end', '7'), (5.82, 7.0))
window.subtitles_panel_simplelist_properties_duration_timing_lock_button.setChecked(False)
check('an end keeps the start', typed('end', '7.5'), (5.82, 7.5))

project()
check('not a time: put back', (typed('start', 'soon'), shown()), ((4.18, 6.18), ('04.180', '02.000', '06.180')))
check('an end before the start: put back', (typed('end', '2'), shown()[2]), ((4.18, 6.18), '06.180'))
before = len(history.ALL_HISTORY)
check('the same value: no undo step', (typed('start', '04.180'), len(history.ALL_HISTORY) == before),
      ((4.18, 6.18), True))
session.SUBTITLE.selected['locked'] = True
check('a locked cue: put back', typed('start', '1'), (4.18, 6.18))
session.SUBTITLE.selected.pop('locked')
fields['start'].setReadOnly(True)
check('a viewer (read-only field): nothing', typed('start', '1'), (4.18, 6.18))
fields['start'].setReadOnly(False)

project()
window.subtitles_panel_simplelist_properties_duration_timing_lock_button.setChecked(True)
check('locked: moved past the next cue', typed('start', '8.5'), (8.5, 10.5))
window.subtitles_panel_simplelist_properties_duration_timing_lock_button.setChecked(False)
check('typed past another: the list stays in start order',
      [cue['id'] for cue in session.SUBTITLE.segments], ['a', 'b', 'v'])
check('still the selected cue', session.SUBTITLE.selected.get('id'), 'v')

print()
print('FAILED: ' + repr(fails) if fails else 'ALL PASS')
sys.exit(1 if fails else 0)
