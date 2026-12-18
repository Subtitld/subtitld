"""Left and Right step the playhead one frame (interface.preview_panel,
interface.playercontrols): steps land on the frame grid and never drift,
whatever the frame rate; mid-frame they go to the neighbouring frames;
nothing goes before zero; the commands are in the keyboard panel; a list
or slider that has focus keeps its arrows.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import math, os, sys, tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtWidgets import QApplication, QListWidget, QPushButton
app = QApplication([])
from subtitld.interface.preview_panel import frame_step_position
from subtitld.interface import playercontrols
from subtitld.modules import shortcuts

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def frame_of(seconds, fps):
    return math.floor(seconds * fps + 1e-6)


for fps in (23.976, 24, 25, 29.97, 30, 50, 59.94, 60):
    position, wrong = 0.0, []
    for frame in range(1, 3001):
        position = frame_step_position(position, fps, 1)
        # The player seeks whole milliseconds: that must still be this frame.
        if frame_of(int(position * 1000) / 1000, fps) != frame:
            wrong.append(frame)
    for frame in range(2999, -1, -1):
        position = frame_step_position(position, fps, -1)
        if frame_of(position, fps) != frame:
            wrong.append(-frame)
    check(f'{fps} fps: 3000 frames on and back, each one shown', wrong, [])

check('mid-frame, on goes to the next frame', frame_of(frame_step_position(1.02, 25, 1), 25), 26)
check('mid-frame, back goes to the frame before', frame_of(frame_step_position(1.02, 25, -1), 25), 24)
check('never before zero', (frame_step_position(0.0, 25, -1), frame_step_position(0.01, 25, -3)), (0.0, 0.0))
check('no frame rate: 25', frame_of(frame_step_position(0, 0, 1), 25), 1)

check('in the keyboard panel', (shortcuts._registry.get_default_keys('next_frame'),
                                shortcuts._registry.get_default_keys('previous_frame')), (['Right'], ['Left']))
check('described', (shortcuts._registry.get_description('next_frame'),
                    shortcuts._registry.get_description('previous_frame')),
      ('shortcuts.next_frame', 'shortcuts.previous_frame'))


class Player:
    def __init__(self):
        self.steps = []

    def frameStep(self, frames=1):
        self.steps.append(frames)


class Window:
    def __init__(self, focus):
        self._focus = focus
        self.preview_panel_player = Player()
        self.timeline_widget = QPushButton()

    def focusWidget(self):
        return self._focus


window = Window(QPushButton())
playercontrols.next_frame_command(window)
playercontrols.previous_frame_command(window)
check('a button in focus: the playhead steps', window.preview_panel_player.steps, [1, -1])

items = QListWidget()
items.addItems(['a', 'b', 'c'])
items.setCurrentRow(1)
window = Window(items)
playercontrols.next_frame_command(window)
check('a list in focus keeps the arrow', window.preview_panel_player.steps, [])

print()
print('ALL PASS' if not fails else f'FAILED: {fails}')
sys.exit(1 if fails else 0)
