"""Transcription scope: the selection scope's fields and where its text lands.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself: the venv holds a NON-editable install, and importing that
instead silently tests stale code.
"""
import os, sys, tempfile, types
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtWidgets import QApplication, QPushButton, QWidget, QVBoxLayout, QStackedWidget
from PySide6.QtCore import QDir, QTimer
app = QApplication([])
from subtitld.modules import session
from subtitld.modules.segment import Subtitle
QDir.addSearchPath('graphics', str(session.PATH_SUBTITLD_GRAPHICS))
session.set_unsaved = lambda *a, **k: None
from subtitld.interface import left_panel_import as lpi
from subtitld.interface import scope_selector
from subtitld.interface.translation import _

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got}' + ('' if ok else f'   (want {want})'))
    if not ok:
        fails.append(name)


def cue(start, end, text, speaker='A'):
    return {'start': start, 'end': end, 'text': text, 'speaker': speaker}


def fake_panel(target=None, scope_range=None, offset=0.0):
    """Stand-in for a _GenericASRPanel: the attributes its handlers touch."""
    return types.SimpleNamespace(
        _scope_target=target, _scope_target_parts=[], _scope_range=scope_range,
        _scope_offset=offset, window=lambda: types.SimpleNamespace(),
        transcript_finished=types.SimpleNamespace(emit=lambda: None))


finished = lpi._GenericASRPanel._on_finished
partial = lpi._GenericASRPanel._on_partial

print('the selected subtitle is what a selection run targets')
picked = cue(5.0, 8.0, 'old text')
session.SUBTITLE = Subtitle({'segments': [cue(1.0, 2.0, 'before'), picked], 'selected': picked})
picked = session.SUBTITLE.segments[1]
check('selected cue is the target', scope_selector.selected_segment() is picked, True)
session.SUBTITLE.selected = None
check('nothing selected', scope_selector.selected_segment(), None)
session.SUBTITLE.selected = cue(5.0, 8.0, 'a copy, not on the timeline')
check('a cue that is not on the timeline', scope_selector.selected_segment(), None)
session.SUBTITLE.selected = picked
picked['end'] = picked['start']
check('an empty range', scope_selector.selected_segment(), None)
picked['end'] = 8.0

print('a selection run writes the transcript into that subtitle')
picked = cue(5.0, 8.0, 'old text', speaker='B')
outside = cue(1.0, 2.0, 'before')
live = cue(5.2, 6.0, 'live partial')  # appended during the run, inside the range
session.SUBTITLE = Subtitle({'segments': [outside, picked, live], 'selected': picked})
outside = session.SUBTITLE.segments[0]
picked = session.SUBTITLE.segments[1]
live = session.SUBTITLE.segments[2]
session.SPEAKERS = {'A': {}, 'B': {}}
finished(fake_panel(target=picked, scope_range=(5.0, 8.0), offset=5.0),
         [{'start': 0.0, 'end': 1.2, 'text': 'Hello there'}, {'start': 1.2, 'end': 2.5, 'text': 'second part'}])
check('the transcript lands in the selected subtitle', picked['text'], 'Hello there second part')
check('its timing and speaker are untouched', (picked['start'], picked['end'], picked['speaker']), (5.0, 8.0, 'B'))
check('no cues are added; the live partial is gone',
      [s['text'] for s in session.SUBTITLE.segments], ['before', 'Hello there second part'])

print('partials fill the subtitle in as they arrive')
picked = cue(5.0, 8.0, '')
session.SUBTITLE = Subtitle({'segments': [picked], 'selected': picked})
picked = session.SUBTITLE.segments[0]
panel = fake_panel(target=picked, scope_range=(5.0, 8.0), offset=5.0)
partial(panel, {'start': 0.0, 'end': 1.0, 'text': 'Hello'})
partial(panel, {'start': 1.0, 'end': 2.0, 'text': 'there'})
check('text accumulates in place', picked['text'], 'Hello there')
check('still one cue', len(session.SUBTITLE.segments), 1)

print('a subtitle deleted mid-run falls back to a scoped merge')
picked = cue(5.0, 8.0, 'old text')
session.SUBTITLE = Subtitle({'segments': [cue(1.0, 2.0, 'before')], 'selected': picked})
finished(fake_panel(target=picked, scope_range=(5.0, 8.0), offset=5.0),
         [{'start': 0.0, 'end': 1.0, 'text': 'spliced'}])
check('the result is spliced into the range instead',
      [(s['start'], s['text']) for s in session.SUBTITLE.segments], [(1.0, 'before'), (5.0, 'spliced')])

print('a range run still replaces what is inside the range')
session.SUBTITLE = Subtitle({'segments': [cue(1.0, 2.0, 'before'), cue(6.0, 7.0, 'inside'), cue(9.0, 10.0, 'after')],
                    'selected': None})
finished(fake_panel(target=None, scope_range=(5.0, 8.0), offset=5.0),
         [{'start': 0.0, 'end': 1.0, 'text': 'new'}])
check('inside replaced, outside kept',
      [(s['start'], s['text']) for s in session.SUBTITLE.segments],
      [(1.0, 'before'), (5.0, 'new'), (9.0, 'after')])

print('the scope bar shows labels for selection, inputs for range')


class Host(QWidget):
    def __init__(self):
        super().__init__()
        # The whole-media path repaints the timeline; a selection run must
        # never reach it, but the stub keeps a mutation from crashing here
        # instead of failing a check below.
        self.timeline_widget = types.SimpleNamespace(update=lambda: None)
        self.setLayout(QVBoxLayout())
        self.left_panel_navigation = QWidget()
        self.left_panel_navigation.setLayout(QVBoxLayout())
        self.left_panel_navigation.layout().addStretch()
        self.left_panel_stackedwidgets = QStackedWidget()
        self.layout().addWidget(self.left_panel_stackedwidgets)


picked = cue(5.0, 8.0, 'old text')
session.SUBTITLE = Subtitle({'segments': [picked], 'selected': picked, 'language': 'en-us', 'position': 0.0})
picked = session.SUBTITLE.segments[0]
session.CONFIG = {'transcription': {'scope': 'range', 'scope_from': 0.0, 'scope_to': 30.0, 'scope_expanded': True}}
host = Host()
host.resize(520, 560)
host.show()
lpi.load(host)
app.processEvents()
sc = host.transcription_scope
check('range: the inputs are the editable fields',
      (sc.from_input.isVisible(), sc.from_value.isVisible()), (True, False))
check('range: each input carries a playhead-capture button',
      (sc.from_capture_button.isVisible(), sc.to_capture_button.isVisible()), (True, True))
session.CONFIG['transcription']['scope'] = 'selection'
sc.refresh()
app.processEvents()
check('selection: labels instead of inputs',
      (sc.from_input.isVisible(), sc.from_value.isVisible(),
       sc.to_input.isVisible(), sc.to_value.isVisible()),
      (False, True, False, True))
check('selection: no capture buttons either',
      (sc.from_capture_button.isVisible(), sc.to_capture_button.isVisible()), (False, False))
check('they show the selected subtitle',
      (sc.from_value.text(), sc.duration_value.text(), sc.to_value.text()),
      ('00:00:05.000', '00:00:03.000', '00:00:08.000'))
check('the value labels shrink instead of widening the panel',
      sc.from_value.minimumSizeHint().width(), 0)
check('the value labels share one style',
      {w.property('class') for w in (sc.from_value, sc.duration_value, sc.to_value)},
      {'transcription_scope_value'})
check('a usable selection leaves Start enabled',
      host.global_panel_import_start_transcription_button.isEnabled(), True)
session.SUBTITLE.selected = None
sc.refresh()
check('no selection shows dashes', (sc.from_value.text(), sc.to_value.text()), ('—', '—'))
check('and there is nothing to transcribe', sc.current_range(), None)

print('selection with nothing selected says so and disables Start')
lpi._reconcile_start_button(host)
check('Start is disabled', host.global_panel_import_start_transcription_button.isEnabled(), False)
check('the hint explains why', sc.hint_label.isVisible(), True)
check('it is the selection hint', sc.hint_label.text(), _('panel_scope.selection_empty'))
session.SUBTITLE.selected = picked
session.SUBTITLE.segments = [picked]
sc.refresh()
lpi._reconcile_start_button(host)
check('selecting a subtitle re-enables Start',
      host.global_panel_import_start_transcription_button.isEnabled(), True)
check('and the hint goes away', sc.hint_label.isVisible(), False)
session.CONFIG['transcription']['scope'] = 'all'
session.SUBTITLE.selected = None
sc.refresh()
lpi._reconcile_start_button(host)
check('scope "all" never needs a selection',
      (host.global_panel_import_start_transcription_button.isEnabled(), sc.hint_label.isVisible()),
      (True, False))

print('the range fields can never describe an inverted or empty range')
session.VIDEO['duration'] = 60.0
session.CONFIG['transcription'].update({'scope': 'range', 'scope_from': 10.0, 'scope_to': 40.0})
sc.refresh()
sc.from_input.setText('00:00:50.000')          # From dragged PAST To
sc._field_edited('range_from')
check('From past To pushes To out, keeping the width',
      (sc.from_input.text(), sc.to_input.text()), ('00:00:50.000', '00:01:00.000'))
check('the duration follows', sc.duration_value.text(), '00:00:10.000')
sc.to_input.setText('00:00:20.000')            # To pulled BEFORE From
sc._field_edited('range_to')
check('To before From pulls From back, keeping the width',
      (sc.from_input.text(), sc.to_input.text()), ('00:00:10.000', '00:00:20.000'))
sc.from_input.setText('00:01:00.000')          # From at the very end of the media
sc._field_edited('range_from')
check('From at the end backs off instead of collapsing',
      sc.current_range(), (50.0, 60.0))
sc.to_input.setText('00:00:00.000')            # To at zero
sc._field_edited('range_to')
check('To at zero still leaves a usable range', sc.current_range() is not None, True)
check('and it starts at zero', sc.current_range()[0], 0.0)
sc.from_input.setText('00:09:99.000')          # past the end of a 60s media
sc._field_edited('range_from')
check('out-of-bounds input is clamped into the media',
      sc.current_range()[1] <= 60.0, True)

print('the capture buttons stamp the playhead')
session.CONFIG['transcription'].update({'scope': 'range', 'scope_from': 0.0, 'scope_to': 30.0})
sc.refresh()
session.SUBTITLE.position = 12.5
sc.from_capture_button.click()
check('From takes the playback position', sc.from_input.text(), '00:00:12.500')
session.SUBTITLE.position = 25.0
sc.to_capture_button.click()
check('To takes the playback position', sc.to_input.text(), '00:00:25.000')
check('the range is what was captured', sc.current_range(), (12.5, 25.0))
session.SUBTITLE.position = 5.0
sc.to_capture_button.click()                   # capture To BEFORE From
check('capturing To before From self-corrects rather than inverting',
      sc.current_range()[1] > sc.current_range()[0], True)
check('and To is where the playhead was', sc.current_range()[1], 5.0)

session.CONFIG['transcription']['scope'] = 'selection'
sc.refresh()

print('selection with nothing selected never falls through to a whole-media run')
session.SUBTITLE = Subtitle({'segments': [cue(1.0, 2.0, 'keep me')], 'selected': None, 'language': 'en-us'})
session.CONFIG['transcription']['scope'] = 'selection'
warned = []


class FakeDialog:
    def __init__(self, parent=None, title=''):
        warned.append(title)
        self.content = QWidget()
        self.content.setLayout(QVBoxLayout())
        self.reject_button = QWidget()

    def exec(self):
        return 1

    def result(self):
        # "Yes, replace every subtitle" — what the whole-media confirmation
        # would get. The guard must return before ever asking.
        return 1


real_dialog = lpi.utils.SimpleDialog
lpi.utils.SimpleDialog = FakeDialog
try:
    lpi.global_panel_import_start_transcription_button_clicked(host)
finally:
    lpi.utils.SimpleDialog = real_dialog
check('it warns instead of starting', warned, [_('transcription_panel.error')])
check('the subtitles are untouched', [s['text'] for s in session.SUBTITLE.segments], ['keep me'])

print('marks and titles outlive a transcription')


def marked_project():
    mark = {'kind': 'mark', 'start': 5.5, 'end': 5.5, 'text': 'Act two', 'category': 'chapter', 'open_end': True}
    title = {'kind': 'title', 'start': 6.0, 'end': 7.0, 'text': 'Lisbon', 'title_theme': 'subtitld.plain'}
    session.SUBTITLE = Subtitle({'segments': [cue(1.0, 2.0, 'before'), cue(5.0, 8.0, 'inside'), mark, title]})
    session.SPEAKERS = {'A': {}}


def kinds_and_texts():
    return [(s.get('kind', 'subtitle'), s['text']) for s in session.SUBTITLE.segments]


marked_project()
finished(fake_panel(scope_range=(5.0, 8.0), offset=5.0), [{'start': 0.5, 'end': 1.5, 'text': 'new'}])
check('a scoped run replaces only the subtitles in its range', kinds_and_texts(),
      [('subtitle', 'before'), ('mark', 'Act two'), ('subtitle', 'new'), ('title', 'Lisbon')])

marked_project()
picked = session.SUBTITLE.segments[1]
finished(fake_panel(target=picked, scope_range=(5.0, 8.0), offset=5.0), [{'start': 0.0, 'end': 1.0, 'text': 'rewritten'}])
check('a selection run keeps the marks and titles inside it', kinds_and_texts(),
      [('subtitle', 'before'), ('subtitle', 'rewritten'), ('mark', 'Act two'), ('title', 'Lisbon')])

marked_project()
host.timeline_widget = types.SimpleNamespace(update=lambda: None)
real_panel = lpi._current_engine_panel
lpi._current_engine_panel = lambda self: None
real_progress = lpi.global_panel_import_start_transcription_progress_start
lpi.global_panel_import_start_transcription_progress_start = lambda self: None
real_ask = lpi._ask_replace_or_keep
lpi._ask_replace_or_keep = lambda self: lpi.REPLACE_SUBTITLES
try:
    lpi._start_transcription(host, None)
finally:
    lpi._ask_replace_or_keep = real_ask
    lpi._current_engine_panel = real_panel
    lpi.global_panel_import_start_transcription_progress_start = real_progress
check('a whole-media run clears only the subtitles', kinds_and_texts(), [('mark', 'Act two'), ('title', 'Lisbon')])
finished(fake_panel(), [{'start': 0.0, 'end': 5.8, 'text': 'one'}, {'start': 9.0, 'end': 10.0, 'text': 'two'}])
check('and its transcript lands around them', kinds_and_texts(),
      [('subtitle', 'one'), ('mark', 'Act two'), ('title', 'Lisbon'), ('subtitle', 'two')])
check('marks and titles add no speaker', sorted(session.SPEAKERS), ['A'])

print('asked before a whole-media run: replace the subtitles there are, or add to them')


def answered(press):
    """_start_transcription with the real dialog, `press` given it once it
    shows; the engine's panel, and whether it was started."""
    panel = fake_panel()
    panel.window = lambda: host
    started = []
    panel.transcript_callback = lambda: started.append(True)
    lpi._current_engine_panel = lambda self: panel
    lpi.global_panel_import_start_transcription_progress_start = lambda self: None
    QTimer.singleShot(0, lambda: press(app.activeModalWidget()))
    try:
        lpi._start_transcription(host, None)
    finally:
        lpi._current_engine_panel = real_panel
        lpi.global_panel_import_start_transcription_progress_start = real_progress
    return panel, bool(started)


def button(text):
    return lambda dialog: next(b for b in dialog.findChildren(QPushButton) if b.text() == _(text)).click()


marked_project()
panel, started = answered(button('transcription_panel.keep_and_add'))
check('keep and add: started, everything still there', (started, kinds_and_texts()),
      (True, [('subtitle', 'before'), ('subtitle', 'inside'), ('mark', 'Act two'), ('title', 'Lisbon')]))
partial(panel, {'start': 3.0, 'end': 4.0, 'text': 'as it com'})
check('shown as it comes', ('subtitle', 'as it com') in kinds_and_texts(), True)
session.SUBTITLE.segments.append(cue(20.0, 21.0, 'typed meanwhile'))
finished(panel, [{'start': 3.0, 'end': 4.0, 'text': 'as it comes'}, {'start': 9.0, 'end': 10.0, 'text': 'two'}])
check('done: the new ones among the ones there were, none twice', kinds_and_texts(),
      [('subtitle', 'before'), ('subtitle', 'as it comes'), ('subtitle', 'inside'), ('mark', 'Act two'),
       ('title', 'Lisbon'), ('subtitle', 'two'), ('subtitle', 'typed meanwhile')])

marked_project()
panel, started = answered(button('transcription_panel.replace_all'))
check('replace all: started, the subtitles gone', (started, kinds_and_texts()), (True, [('mark', 'Act two'), ('title', 'Lisbon')]))
partial(panel, {'start': 3.0, 'end': 4.0, 'text': 'as it com'})
finished(panel, [{'start': 3.0, 'end': 4.0, 'text': 'as it comes'}])
check('done: only the transcript, after a run that kept them', kinds_and_texts(),
      [('subtitle', 'as it comes'), ('mark', 'Act two'), ('title', 'Lisbon')])

marked_project()
before = kinds_and_texts()
panel, started = answered(lambda dialog: dialog.reject())
check('cancel: nothing started, nothing changed', (started, kinds_and_texts()), (False, before))

print()
print('FAILED:' if fails else 'ALL PASS', fails if fails else '')
sys.exit(1 if fails else 0)
