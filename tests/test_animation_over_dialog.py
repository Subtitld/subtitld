"""The animation dialog opened from a dialog that is open (a title's
settings, by a key button's menu): it can be used and closed, the one under
it waits meanwhile and can be used and closed after.

Clicks go to the windows, as the system sends them: Qt drops those to a
window another one blocks.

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
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget
app = QApplication([])
from subtitld.modules import appearance, config, history, keyframes, session
from subtitld.modules.segment import Segment, Subtitle
from subtitld.interface import animation_dialog
from subtitld.interface.title_panel import TitleSettingsDialog

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def click(button):
    """A click on `button` through its window."""
    window = button.window()
    QTest.mouseClick(window.windowHandle(), Qt.LeftButton, Qt.NoModifier,
                     button.mapTo(window, QPoint(button.width() // 2, button.height() // 2)))
    QTest.qWait(100)


session.CONFIG = config.Config(Path(tempfile.mkdtemp()) / 'c.config')
session.VIDEO = {'framerate': 25, 'duration': 10}
cue = Segment({'kind': 'title', 'start': 1.0, 'end': 5.0, 'text': 'x', 'title_theme': 'subtitld.plain'})
session.SUBTITLE = Subtitle(segments=[cue])
cue = session.SUBTITLE.segments[0]
session.SUBTITLE.position = 2.0
keyframes.store(cue, {appearance.OPACITY: [{'t': 0.0, 'value': 0.0}, {'t': 2.0, 'value': 1.0}]})
history.history_clear()
window = QWidget()
window.resize(1000, 700)
window.timeline_widget = QWidget(window)
window.show()
QTest.qWait(100)


def found(kind):
    return next((top for top in app.topLevelWidgets() if isinstance(top, kind) and top.isVisible()), None)


log = {}


def way_out():
    """What someone does: the settings are open, the key button's menu opens the animation."""
    settings = found(TitleSettingsDialog)
    QTimer.singleShot(400, in_animation)
    settings.margin_keys['opacity'].edit()
    log['after'] = settings.isVisible(), settings.isEnabled()
    click(settings.accept_button)
    log['settings closed'] = not settings.isVisible()
    settings.reject_button.window().done(0)


def in_animation():
    settings, dialog = found(TitleSettingsDialog), found(animation_dialog.AnimationDialog)
    log['open'] = dialog is not None
    click(settings.accept_button)
    log['settings wait'] = settings.isVisible()
    click(dialog.accept_button)
    log['closed'] = not dialog.isVisible()
    if dialog.isVisible():
        dialog.done(0)


settings = TitleSettingsDialog(cue, window)
QTimer.singleShot(300, way_out)
settings.exec()
check('it opens', log.get('open'), True)
check('the settings wait under it', log.get('settings wait'), True)
check('OK closes it', log.get('closed'), True)
check('the settings are there again, to be used', log.get('after'), (True, True))
check('and close', log.get('settings closed'), True)
check('the main window is back', window.isEnabled(), True)

print('ALL PASS' if not fails else f'FAILED: {fails}')
sys.exit(1 if fails else 0)
