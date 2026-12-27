"""Copy and paste on the timeline (modules.cue_clipboard): Ctrl+C copies the
selected cue of any kind, Ctrl+V puts one like it at the playhead, whole and
on its own; neither does anything while a text is being typed.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself, and sets scratch XDG folders before importing subtitld.
"""
import copy, os, sys, tempfile, types, zipfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtWidgets import QApplication, QPushButton, QTextEdit, QVBoxLayout, QWidget
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
app = QApplication([])
from subtitld.modules import config, cue_clipboard, cue_kinds, file_io, guides, history, session, shortcuts, tracking
from subtitld.modules.segment import Subtitle
from subtitld.interface import playercontrols, timeline

fails = []


def check(name, got, want=True):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


class Player:
    def __init__(self):
        self.synced = 0
        self._audio_device = types.SimpleNamespace(sync_subtitle_dubs=self.sync)

    def sync(self, segments):
        self.synced += 1

    def seek(self, position):
        pass

    def is_paused(self):
        return True


class Host(QWidget):
    def __init__(self):
        super().__init__()
        self.resize(900, 300)
        self.setLayout(QVBoxLayout())
        self.preview_panel_player = Player()
        panel = types.SimpleNamespace(update=lambda window: None)
        self.left_panel_stackedwidgets = types.SimpleNamespace(currentWidget=lambda: panel)
        self.subtitles_panel_qlistwidget = types.SimpleNamespace(update_content=lambda: None)
        for kind in ('mark', 'title', 'video'):
            button = QPushButton()
            button.setCheckable(True)
            setattr(self, f'timeline_show_{kind}s_button', button)


session.CONFIG = config.Config()
session.CONFIG['timeline_zoom'] = 20
session.VIDEO = {'duration': 60.0, 'framerate': 25}
session.SPEAKERS = {'A': {}, 'B': {}}
session.SUBTITLE = Subtitle({'segments': [], 'selected': None, 'position': 0.0})
host = Host()
timeline.load(host)
host.layout().addWidget(host.timeline_scroll)
editor = QTextEdit()
host.layout().addWidget(editor)
shortcuts.load(host, {})
host.show()
host.activateWindow()
QTest.qWait(200)
widget = host.timeline_widget


def load(*cues, position=0.0):
    session.SUBTITLE = Subtitle({'segments': [copy.deepcopy(cue) for cue in cues], 'position': position})
    from subtitld.modules import cue_ids
    cue_ids.ensure_ids(session.SUBTITLE.segments)
    session.SUBTITLE.selected = session.SUBTITLE.segments[0] if cues else None
    history.history_clear()
    widget._apply_geometry()
    widget.setFocus()


def key(letter, target=None):
    QTest.keyClick(target or widget, letter, Qt.ControlModifier)
    QTest.qWait(20)


def copy_paste(position):
    """The cue Ctrl+C, then Ctrl+V with the playhead at `position`, add."""
    before = {cue['id'] for cue in session.SUBTITLE.segments}
    key(Qt.Key_C)
    session.SUBTITLE.position = position
    key(Qt.Key_V)
    return next((cue for cue in session.SUBTITLE.segments if cue['id'] not in before), None)


print('every kind')
KEYS = {'offset.x': [{'t': 0.0, 'v': 0}, {'t': 1.0, 'v': 50}]}
CUES = {
    'subtitle': {'start': 2.0, 'end': 4.0, 'speaker': 'B', 'translations': {'pt': 'Olá'}, 'keyframes': KEYS,
                 'text': [{'text': 'Hel', 'start': 0.0, 'end': 0.5}, {'text': 'lo', 'start': 0.5, 'end': 1.0}]},
    'mark': cue_kinds.new_mark(2.0, 'Act two', 'note'),
    'title': dict(cue_kinds.new_title(2.0, 5.0, 'Lisbon', theme='subtitld.plain'), title_settings={'font_size': 72}),
    'video': dict(cue_kinds.new_video_layer(2.0, 5.0, layer=2, effect='subtitld/fill', settings={'color': '#ff0000'},
                                            region={'x': .1, 'y': .1, 'w': .5, 'h': .5}, text='Box'), opacity=0.5),
}
for kind, cue in CUES.items():
    load(cue)
    session.CONFIG['timeline'][f'show_{kind}s'] = False
    original = copy.deepcopy(dict(session.SUBTITLE.segments[0]))
    pasted = copy_paste(20.0)
    check(f'{kind}: pasted', pasted is not None)
    if pasted is None:
        continue
    check(f'{kind}: at the playhead, as long', (pasted['start'], round(pasted['end'], 6)),
          (20.0, 20.0 + cue['end'] - cue['start']))
    check(f'{kind}: the rest the same', {k: v for k, v in pasted.items() if k not in ('id', 'start', 'end')},
          {k: v for k, v in cue.items() if k not in ('start', 'end')})
    check(f'{kind}: the one copied as it was', dict(session.SUBTITLE.segments[0]), original)
    check(f'{kind}: selected, shown, the keyboard still on the timeline',
          (session.SUBTITLE.selected is pasted, cue_kinds.shown(kind), host.focusWidget() is widget), (True,) * 3)
    history.history_undo()
    check(f'{kind}: one undo takes it back', len(session.SUBTITLE.segments), 1)
    history.history_redo()
    check(f'{kind}: redo', len(session.SUBTITLE.segments), 2)

print('a copy of its own')
load(dict(CUES['subtitle'], locked=True, _rec=object(), notes={'n': {'text': 'why?'}}, review={'': {'state': 'approved'}}))
pasted = copy_paste(20.0)
check('no notes, state, lock or runtime data', [k for k in ('locked', '_rec', 'notes', 'review') if k in pasted], [])
pasted['text'][0]['text'] = 'Yel'
pasted['keyframes']['offset.x'][0]['v'] = 9
key(Qt.Key_V)
again = session.SUBTITLE.selected
check('edits to it reach neither the original nor the clipboard',
      [(cue['text'][0]['text'], cue['keyframes']['offset.x'][0]['v']) for cue in (session.SUBTITLE.segments[0], again)],
      [('Hel', 0)] * 2)
check('pasted twice, both there', len({cue['id'] for cue in session.SUBTITLE.segments}), 3)

print('where there is something already')
load({'start': 2.0, 'end': 4.0, 'text': 'One'}, {'start': 9.0, 'end': 12.0, 'text': 'Two'}, {'start': 13.0, 'end': 15.0, 'text': 'Three'})
pasted = copy_paste(11.5)
check('no subtitle cut or shortened', [(cue['start'], cue['end']) for cue in session.SUBTITLE.segments],
      [(2.0, 4.0), (9.0, 12.0), (11.5, 13.5), (13.0, 15.0)])
load(CUES['video'])
check('a video layer over itself goes a layer up', copy_paste(3.0)['layer'], 3)
load(CUES['video'])
check('and with room stays on its own', copy_paste(30.0)['layer'], 2)

print('dubs')
folder = tempfile.mkdtemp()
wav = os.path.join(folder, 'dub.wav')
import numpy, soundfile
soundfile.write(wav, numpy.zeros(4800), 48000)
load({'start': 2.0, 'end': 4.0, 'text': 'Hi', 'speaker': 'A',
      'dubbing': [{'uid': 'aa11', 'path': wav, 'start': 2.1, 'end': 2.2}]})
synced = host.preview_panel_player.synced
pasted = copy_paste(20.0)
dub = pasted['dubbing'][0]
check('moved with it', (round(dub['start'], 6), round(dub['end'], 6)), (20.1, 20.2))
check('a dub of its own over the same file', (dub['uid'] != 'aa11', dub['path']), (True, wav))
check('the audio engine told', host.preview_panel_player.synced, synced + 1)
project = os.path.join(folder, 'project.usfx')
session.VIDEO['filepath'] = ''
file_io.save_file(project, 'USFX', 'en')
import re
with zipfile.ZipFile(project) as zipped:
    names = set(zipped.namelist())
    texts = b''.join(zipped.read(name) for name in names if not name.endswith('.wav')).decode('utf-8', 'replace')
referenced = set(re.findall(r'assets/dubs/[\w.]+', texts))
check('saved: every dub named is in the project', (bool(referenced), referenced - names), (True, set()))

print('one that follows a guide')
guide = guides.new_guide(2.0, 12.0)
guide['id'] = 'guide'
guide['tracking'] = tracking.make('t', 0.0, [.4, .4, .1, .1], 25.0,
                                  [[i / 5, i / 100, 0.0, 1.0, 0.0, 1.0] for i in range(51)], links=[])
load({'start': 3.0, 'end': 5.0, 'text': 'Sign'}, guide)
follower = session.SUBTITLE.segments[0]
made = guides.follow(follower, session.SUBTITLE.segments[1], links=tracking.default_links(follower))
tracking.apply(follower, made)
check('it follows', guides.guide_id(follower), 'guide')
check('pasted inside the guide, follows it there', guides.guide_id(copy_paste(8.0)), 'guide')
check('pasted off it, does not', guides.guide_id(copy_paste(30.0)), '')

print('what else is in the clipboard, or has the keyboard')
load({'start': 2.0, 'end': 4.0, 'text': '<i>One</i>'})
key(Qt.Key_C)
check('its words as text', QApplication.clipboard().text(), 'One')
session.SUBTITLE.selected = None
key(Qt.Key_C)
check('nothing selected: the clipboard stays', playercontrols.copied_cue() is not None)
editor.setFocus()
key(Qt.Key_V, editor)
check('in a text, the words', (editor.toPlainText(), len(session.SUBTITLE.segments)), ('One', 1))
editor.selectAll()
key(Qt.Key_C, editor)
widget.setFocus()
key(Qt.Key_V)
check('words are not a cue', len(session.SUBTITLE.segments), 1)
for name, text in (('not JSON', '{'), ('no times', '{"cue": {}}'), ('a list', '[]'), ('not a dict', '{"cue": 3}'),
                   ('backwards', '{"cue": {"start": 2, "end": 1}}'), ('no number', '{"cue": {"start": NaN, "end": 1}}')):
    check(f'{name}: refused', cue_clipboard.load(text), None)
session.SPEAKERS = {'A': {}}
load(dict(CUES['subtitle'], speaker='Z'))
check('a speaker the project does not have', 'speaker' in copy_paste(20.0), False)

load({'start': 2.0, 'end': 4.0, 'text': 'Last'})
key(Qt.Key_C)
playercontrols.release_clipboard()      # without it Python crashes when this script ends
check('at quit, only the words stay', (playercontrols.copied_cue(), QApplication.clipboard().text()), (None, 'Last'))

QApplication.clipboard().setText('Mine')
playercontrols.release_clipboard()
check('what was copied elsewhere since stays', QApplication.clipboard().text(), 'Mine')

print()
print('FAILED: ' + ', '.join(fails) if fails else 'ALL PASS')
sys.exit(1 if fails else 0)
