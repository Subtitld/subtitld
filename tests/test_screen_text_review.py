"""The review of the text read off a video (interface.screen_text_review) and what the import panel adds of it:
choices changed one by one, several at once and for all that look alike; subtitles, titles and removal layers
added as chosen, as one step to undo; nothing lost when it is cancelled.

Standalone script, like the other suites here. It puts this checkout's src/ on the path itself.
"""
import os, sys, tempfile, time
from pathlib import Path
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

app = QApplication([])
from subtitld.modules import config, cue_kinds, history, screen_titles, session, title_themes  # noqa: E402
from subtitld.modules.segment import Subtitle  # noqa: E402
from subtitld.modules.screen_titles import LEAVE, SUBTITLE, TITLE, Found, Line  # noqa: E402
from subtitld.interface import left_panel_import, screen_text_review, translation  # noqa: E402

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def wait(until, seconds=10):
    end = time.time() + seconds
    while not until() and time.time() < end:
        app.processEvents()
        time.sleep(0.005)
    return until()


session.CONFIG = config.Config(Path(_xdg) / 'test.config')
translation.load_translation_files() if hasattr(translation, 'load_translation_files') else None
RATE, SIZE = 25.0, (640, 360)
film = os.path.join(_xdg, 'film.avi')
out = cv2.VideoWriter(film, cv2.VideoWriter_fourcc(*'MJPG'), RATE, SIZE)
for n in range(300):
    out.write(np.full((360, 640, 3), (n % 250, 90, 40), np.uint8))
out.release()


def one(kind, text, start, end, box, sure=True):
    line = Line(text, 1.0, list(box), int(start * RATE), int(end * RATE), [])
    cue = {'start': start, 'end': end, 'text': text}
    layer = cue_kinds.new_video_layer(start, end, effect='a/b', region={'x': 0, 'y': 0, 'w': 1, 'h': 1}, text=text)
    return Found(kind, sure, cue, [line], layer, line.start, line.end, list(box))


def some():
    return [one(SUBTITLE, 'Hello there', 1, 2, (200, 320, 440, 340)), one(SUBTITLE, 'How are you', 3, 4, (190, 320, 450, 340)),
            one(TITLE, 'LISBON', 2, 6, (60, 60, 260, 110)), one(TITLE, 'PORTO', 7, 9, (60, 60, 240, 110), sure=False),
            one(LEAVE, 'Exit', 5, 6, (500, 40, 560, 60))]


print('The review')
found = some()
dialog = screen_text_review.ScreenTextReview(None, found, film, SIZE, RATE)
dialog.show()
check('every frame shows', wait(lambda: all(row.frame.image is not None for row in dialog.rows)), True)
shown = lambda: [row.found.text for n, row in enumerate(dialog.rows) if not dialog.list.item(n).isHidden()]  # noqa: E731
check('what is left out is not in the first list', shown(), ['Hello there', 'How are you', 'LISBON', 'PORTO'])
dialog.filter.setCurrentIndex(dialog.filter.findData('left_out'))
dialog.fill()
check('... but in its own', shown(), ['Exit'])
dialog.filter.setCurrentIndex(dialog.filter.findData('unsure'))
dialog.fill()
check('and what is not sure in its', shown(), ['PORTO'])
dialog.filter.setCurrentIndex(dialog.filter.findData('to_add'))
dialog.fill()


def choose(number, kind):
    row = dialog.rows[number]
    row.choice.setCurrentIndex(row.choice.findData(kind))
    row.choice.activated.emit(row.choice.currentIndex())


choose(0, LEAVE)
check('one changed', [row.kind for row in dialog.rows], [LEAVE, SUBTITLE, TITLE, TITLE, LEAVE])
check('it stays in the list', shown()[0], 'Hello there')
check('the same is offered for the one alike', dialog.alike_button.isVisible(), True)
dialog.alike_button.click()
check('... and done', [row.kind for row in dialog.rows], [LEAVE, LEAVE, TITLE, TITLE, LEAVE])
dialog.list.item(0).setSelected(True)
dialog.list.item(1).setSelected(True)
dialog.list.item(2).setSelected(True)
choose(1, SUBTITLE)
check('those selected change together', [row.kind for row in dialog.rows], [SUBTITLE, SUBTITLE, SUBTITLE, TITLE, LEAVE])
choose(3, TITLE)
check('one chosen by hand is no longer unsure', dialog.rows[3].note.text(), '')
check('what is kept', [(kind, o.text) for kind, o in dialog.kept()],
      [(SUBTITLE, 'Hello there'), (SUBTITLE, 'How are you'), (SUBTITLE, 'LISBON'), (TITLE, 'PORTO')])
dialog.accept()

print('Added to the project')


class Provider:
    id = 'screen-text'
    display_name = 'On-screen text'
    config_schema = None
    last_info = {}


class Panel:
    """The panel's own methods, without the rest of the window."""
    _scope_target, _scope_range, _scope_offset = None, None, 0.0
    finished = 0

    def __init__(self):
        self.provider = Provider()
        self.host = QWidget()

        class Emits:
            def emit(_self):
                Panel.finished += 1
        self.transcript_finished = Emits()

    def window(self):
        return self.host


for name in ('_review', '_reviews', '_add_titles', '_show_again', '_add_removal_layers', '_on_finished'):
    setattr(Panel, name, getattr(left_panel_import._ScreenTextPanel, name))
Panel._options = staticmethod(left_panel_import._ScreenTextPanel._options)
Panel._removal_effects = staticmethod(lambda: [])
session.CONFIG['transcription'] = {'screen_text': {'titles': True, 'copy_look': False}}
session.VIDEO = {'filepath': film, 'framerate': RATE, 'width': 640, 'height': 360, 'duration': 12.0}
old = {'start': 0.5, 'end': 0.9, 'text': 'Said before'}


def run(answer, before=()):
    """The end of a scan, the review answered with `answer(dialog)`."""
    session.SUBTITLE = Subtitle(segments=[{'kind': 'title', 'start': 0.0, 'end': 1.0, 'text': 'Mine', 'title_theme': 'subtitld.plain'}])
    history.ALL_HISTORY.clear()
    panel = Panel()
    panel._before = list(before)                     # what the run cleared
    panel.provider.last_info = {'found': some(), 'size': SIZE, 'rate': RATE}

    def reply():
        found = [w for w in app.topLevelWidgets() if isinstance(w, screen_text_review.ScreenTextReview) and w.isVisible()]
        answer(found[0]) if found else QTimer.singleShot(20, reply)
    QTimer.singleShot(20, reply)
    panel._on_finished([o.cue for o in panel.provider.last_info['found']])
    return [(cue_kinds.kind_of(cue), cue['text']) for cue in session.SUBTITLE.segments]


got = run(lambda dialog: dialog.accept(), [old])
check('subtitles and titles, each its kind', [x for x in got if x[0] in ('subtitle', 'title')],
      [('title', 'Mine'), ('subtitle', 'Hello there'), ('title', '{\\an2}LISBON'), ('subtitle', 'How are you'), ('title', '{\\an2}PORTO')])
check('a layer for what is kept only', sorted(text for kind, text in got if kind == 'video'),
      ['Hello there', 'How are you', 'LISBON', 'PORTO'])
check('titles in the theme in use', {cue['title_theme'] for cue in session.SUBTITLE.segments if cue_kinds.kind_of(cue) == 'title' and cue['text'] != 'Mine'},
      {title_themes.current_id()})
check('one step to undo', len(history.ALL_HISTORY), 1)
check('the run is said to be over', Panel.finished, 1)
got = run(lambda dialog: dialog.reject(), [old])
check('cancelled: the subtitles there were come back', got, [('title', 'Mine'), ('subtitle', 'Said before')])


def titles_only(dialog):
    for row in dialog.rows:
        if row.kind == SUBTITLE:
            row.take(LEAVE)
    dialog.accept()


got = run(titles_only, [old])
check('titles alone do not cost the subtitles there were', [x for x in got if x[0] == 'subtitle'], [('subtitle', 'Said before')])
session.CONFIG['transcription']['screen_text']['titles'] = False
panel = Panel()
panel.provider.last_info = {}
session.SUBTITLE = Subtitle(segments=[])
panel._on_finished([{'start': 1.0, 'end': 2.0, 'text': 'As ever'}])
check('without titles, no review', [cue['text'] for cue in session.SUBTITLE.segments], ['As ever'])

print(f'\n{len(fails)} failed: {fails}' if fails else '\nALL PASS')
sys.stdout.flush()
os._exit(1 if fails else 0)
