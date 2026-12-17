"""Tracking motion in the interface (interface.motion_tracking, MOTION_TRACKING_PLAN.md M4): the menu's actions,
the box drawn and adjusted on the preview, Esc and right-click letting it go, tracking with the mock add-on and
its path drawn as samples come, the link dialog (live keys, a crossed link, nothing, smoothing and tolerance, OK
as one undo step, Cancel putting the subtitle back, removing), and a tracked subtitle's path while selected.

Standalone script, like the other suites here. It puts this checkout's src/ on the path itself.
"""
import os, subprocess, sys, tempfile, time
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'src'))
sys.path.insert(0, str(HERE / 'addons_mock'))
from PySide6.QtCore import QEvent, QEventLoop, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QImage, QMouseEvent, QPainter, QKeyEvent
from PySide6.QtWidgets import QApplication, QMenu
app = QApplication([])
import mock_track_addon
from subtitld.modules import config, history, keyframes, position, session, tracking
from subtitld.modules.addons.manager import get_manager
from subtitld.interface import motion_tracking, preview_panel

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def spin(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def wait(condition, seconds=60):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


folder = tempfile.mkdtemp()
clip = os.path.join(folder, 'clip.mp4')
subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=size=640x360:rate=25:duration=3',
                '-pix_fmt', 'yuv420p', clip], check=True)
session.CONFIG = config.Config(Path(tempfile.mkdtemp()) / 'subtitld.config')
mock_track_addon.install(session.PATH_SUBTITLD_ADDONS)
get_manager().discover()
session.VIDEO = {'filepath': clip, 'framerate': 25.0, 'duration': 3.0}
cue = {'id': 'c1', 'start': 0.4, 'end': 2.0, 'text': 'Follow', 'position': {'h': '0%', 'v': '10%'}}
session.SUBTITLE.segments = [cue, {'id': 'm1', 'kind': 'mark', 'start': 2.5, 'end': 2.5, 'text': 'Here'}]
cue = session.SUBTITLE.segments[0]
session.document_loaded()
history.history_clear()

player = preview_panel.PlayerWidget()
player.resize(640, 420)
player.show()
spin(300)
overlay = player._track_overlay
viewport = player._graphics_view.viewport()

print('the menu')
menu = QMenu()
check('a subtitle can be tracked', [action.text() for action in motion_tracking.add_actions(menu, player, cue)],
      ['Track motion…'])
check('a mark cannot', motion_tracking.add_actions(menu, player, session.SUBTITLE.segments[1]), [])


def paint_once():
    image = QImage(640, 420, QImage.Format_ARGB32)
    painter = QPainter(image)
    player._graphics_video_item.paint(painter, None, None)
    painter.end()
    return image


def mouse(kind, point, button=Qt.LeftButton):
    buttons = button if kind != QEvent.MouseButtonRelease else Qt.NoButton
    event = QMouseEvent(kind, QPointF(point), QPointF(viewport.mapToGlobal(point)), button, buttons, Qt.NoModifier)
    return player.eventFilter(viewport, event)


print('the box')
player.set_position(0.8)
overlay.begin(cue)
paint_once()
check('asking: the bar shows, no tracker to pick', (overlay.bar.isVisible(), overlay.bar.trackers.isVisible()),
      (True, True))
check('Track waits for a box', overlay.bar.track_button.isEnabled(), False)
video = overlay.video
start = QPoint(int(video.x() + video.width() * 0.4), int(video.y() + video.height() * 0.4))
end = QPoint(int(video.x() + video.width() * 0.6), int(video.y() + video.height() * 0.6))
check('a press on the picture is the box\'s', mouse(QEvent.MouseButtonPress, start), True)
mouse(QEvent.MouseMove, end)
mouse(QEvent.MouseButtonRelease, end)
check('drawn: about a fifth of the picture', [round(value, 1) for value in overlay.box], [0.4, 0.4, 0.2, 0.2])
check('Track can go', overlay.bar.track_button.isEnabled(), True)
inside = QPoint(int(video.x() + video.width() * 0.5), int(video.y() + video.height() * 0.5))
mouse(QEvent.MouseButtonPress, inside)
mouse(QEvent.MouseMove, inside + QPoint(int(video.width() * 0.1), 0))
mouse(QEvent.MouseButtonRelease, inside + QPoint(int(video.width() * 0.1), 0))
check('dragged inside: moved', round(overlay.box[0], 1), 0.5)
corner = QPoint(int(video.x() + video.width() * 0.7), int(video.y() + video.height() * 0.6))
mouse(QEvent.MouseButtonPress, corner)
mouse(QEvent.MouseMove, corner + QPoint(int(video.width() * 0.1), 0))
mouse(QEvent.MouseButtonRelease, corner + QPoint(int(video.width() * 0.1), 0))
check('by a handle: resized', round(overlay.box[2], 1), 0.3)
check('the subtitle is not dragged meanwhile', player._subtitle_drag, None)
player.eventFilter(viewport, QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
check('Esc lets it go', (overlay.mode, overlay.bar.isVisible()), ('idle', False))
overlay.begin(cue)
mouse(QEvent.MouseButtonPress, start, Qt.RightButton)
check('so does a right click', overlay.mode, 'idle')

print('tracking')
opened = []
motion_tracking.LinkDialog.edit = classmethod(lambda cls, cue, found, window=None, new=False: opened.append((cue, found, new)))
overlay.begin(cue)
overlay.box = [0.4, 0.4, 0.2, 0.2]
index = overlay.bar.trackers.findData('mock-track/steady')
overlay.bar.trackers.setCurrentIndex(index)
seen = []
overlay.track()
check('tracking: the bar shows how far', (overlay.mode, overlay.bar.progress.isVisible()), ('tracking', True))
original_samples = overlay._samples
wait(lambda: opened or overlay.samples, 60)
if overlay.samples:
    seen.append(len(overlay.samples))
    image = paint_once()
    check('the path is drawn as it comes', image.isNull(), False)
check('then the link dialog', wait(lambda: opened, 60), True)
check('on the subtitle, a new track', (opened[0][0] is cue, opened[0][2]), (True, True))
check('the bar goes', (overlay.mode, overlay.bar.isVisible()), ('idle', False))

from PySide6.QtWidgets import QVBoxLayout, QWidget  # noqa: E402
host = QWidget()
host.left_panel_subtitleslist_bottom_panel = QWidget(host)
host.left_panel_subtitleslist_bottom_panel.setLayout(QVBoxLayout())
host.left_panel_subtitleslist_bottom_panel.layout().addWidget(QWidget())
real_window = motion_tracking._window
motion_tracking._window = lambda widget: host
overlay.begin(cue)
panel = host.left_panel_subtitleslist_bottom_panel
check('with a subtitle list: the bar at the top of its bottom area',
      (overlay.bar.parent() is panel, panel.layout().indexOf(overlay.bar)), (True, 0))
check('and no longer above the picture', player.layout().indexOf(overlay.bar), -1)
overlay.cancel()
motion_tracking._window = real_window
made = opened[0][1]
check('the reference is the frame on screen', made['reference'], 0.4)
from subtitld.modules import cue_kinds, guides  # noqa: E402
made_guides = guides.guides(session.SUBTITLE.segments)
check('the track kept by a new guide over the subtitle, its id on the link',
      (len(made_guides), made_guides[0]['start'] == cue['start'] and made_guides[0]['end'] == cue['end'],
       len(guides.track_of(made_guides[0])['samples']), guides.track_of(made_guides[0])['links'],
       made['guide'] == made_guides[0]['id']), (1, True, 40, [], True))
check('the guide is never drawn', cue_kinds.picture_layers(session.SUBTITLE.segments), [])

print('the link dialog')
del motion_tracking.LinkDialog.edit
before_steps = len(history.ALL_HISTORY)
dialog = motion_tracking.LinkDialog(cue, made, None, new=True)
check('it keys the margins live', keyframes.animates(cue, 'position.h'), True)
check('one step to undo', len(history.ALL_HISTORY), before_steps + 1)
check('it says how many keys', 'keys from 40 tracked frames' in dialog.summary.text(), True)
check('and how long it was lost', 'Lost for' in dialog.summary.text(), True)
check('defaults: across to h, down to v',
      [(row['channel'].currentData(), row['target'].currentData()) for row in dialog.rows],
      [('x', 'position.h'), ('y', 'position.v')])
check('the targets a subtitle may drive', [dialog.rows[0]['target'].itemData(i)
                                           for i in range(dialog.rows[0]['target'].count())],
      ['position.h', 'position.v', 'opacity', 'scale', 'position.rotate.z'])
check('the channels', [dialog.rows[0]['channel'].itemData(i) for i in range(dialog.rows[0]['channel'].count())],
      ['x', 'y', 'w', 'h', 's'])
dialog.rows[0]['target'].setCurrentIndex(dialog.rows[0]['target'].findData('position.v'))
dialog.rows[1]['remove'].click()
dialog.timer.timeout.emit()
check('crossed: x drives v', tracking.of(cue)['links'], [{'channel': 'x', 'property': 'position.v'}])
check('h no longer moves', keyframes.animates(cue, 'position.h'), False)
check('a row less', (len(dialog.rows), dialog.links_grid.count()), (1, 3 + 4))
dialog.rows[0]['factor'].setValue(-0.5)
dialog.timer.timeout.emit()
check('an amount', tracking.of(cue)['links'], [{'channel': 'x', 'property': 'position.v', 'factor': -0.5}])
dialog.add_button.click()
dialog.timer.timeout.emit()
check('a link added: a property nothing drives yet', [(row['channel'].currentData(), row['target'].currentData())
                                                      for row in dialog.rows], [('x', 'position.v'), ('x', 'position.h')])
check('h moves again', keyframes.animates(cue, 'position.h'), True)
for row in list(dialog.rows):
    row['remove'].click()
dialog.timer.timeout.emit()
check('no links: said so', (dialog.empty.isHidden(), dialog.links_box.isHidden()), (False, True))
check('and no keys', keyframes.animates(cue, 'position.v'), False)
check('still one step', len(history.ALL_HISTORY), before_steps + 1)
dialog.reject()
check('Cancel puts it back', ('tracking' in cue, 'animation' in cue), (False, False))
check('and no step left', len(history.ALL_HISTORY), before_steps)

dialog = motion_tracking.LinkDialog(cue, made, None, new=True)
dialog.smoothing.setValue(0)
dialog.tolerance.setValue(0.5)
dialog.accept()
check('OK keeps it', tracking.of(cue)['smoothing'], 0.0)
check('the tolerance in pixels of 1080', round(tracking.of(cue)['tolerance'], 6), round(0.5 / 1080, 6))
check('it moves', round(position.as_percent(position.at(cue, 0.6).h), 1), 5.0)
history.history_undo()
cue = session.SUBTITLE.segments[0]
check('undo takes it all away', ('tracking' in cue, 'animation' in cue), (False, False))
history.history_redo()
cue = session.SUBTITLE.segments[0]
check('redo brings it back', tracking.tracked(cue), True)

print('a tracked subtitle')
menu = QMenu()
check('its menu offers its guide (followed), editing and removing',
      [(action.text(), action.isChecked()) for action in motion_tracking.add_actions(menu, player, cue)],
      [('Track motion…', False), ('Guide (layer 1)', True), ('Edit the tracking…', False),
       ('Remove the tracking', False)])
guide = guides.guides(session.SUBTITLE.segments)[0]
guide_menu = QMenu()
check('the guide\'s menu: track again, remove its track',
      [action.text() for action in motion_tracking.add_actions(guide_menu, player, guide)],
      ['Track motion…', 'Remove the track'])
session.SUBTITLE.selected = cue
player.set_position(0.8)
spin(100)
shown, samples = overlay._shown_track()
check('selected and paused: its path shows', (shown is cue, len(samples)), (True, 40))
paint_once()
dialog = motion_tracking.LinkDialog(cue, tracking.of(cue), None, new=False)
dialog.remove_button.click()
check('removing from the dialog', ('tracking' in cue, keyframes.animates(cue, 'position.h')), (False, False))
check('the place stays', cue['position'], {'h': '0%', 'v': '10%'})

print('a guide')
guide = guides.guides(session.SUBTITLE.segments)[0]
opened.clear()
motion_tracking.LinkDialog.edit = classmethod(lambda cls, cue, found, window=None, new=False: opened.append((cue, found, new)))
check('following it again: the dialog on a link to it', (motion_tracking.follow(player, cue, guide), opened[0][1]['guide']),
      (None, guide['id']))
tracking.apply(cue, opened[0][1])
del motion_tracking.LinkDialog.edit
moved_before = position.as_percent(position.at(cue, 0.6).h)
steps = len(history.ALL_HISTORY)
guide['start'] += 0.2
guide['end'] += 0.2
check('the guide moved: its follower made again from where both are',
      ([c is cue for c in guides.refresh_moved([guide], session.SUBTITLE.segments)],
       tracking.of(cue)['samples'][0][0]), ([True], 0.2))
check('the guide\'s track removed: one step, its follower stops following',
      (motion_tracking.remove_guide_track(player, guide), len(history.ALL_HISTORY) - steps, tracking.tracked(cue),
       keyframes.animates(cue, 'position.h'), guides.track_of(guide)), (True, 1, False, False, None))
session.SUBTITLE.selected = guide
overlay.begin(guide)
overlay.box = [0.4, 0.4, 0.2, 0.2]
player.set_position(guide['start'] + 0.4)
spin(100)
overlay.track()
check('tracked again from the guide: kept on it, no dialog', wait(lambda: guides.track_of(guide), 60), True)
check('the same guide, nothing new', len(guides.guides(session.SUBTITLE.segments)), 1)

if player._subtitle_renderer is not None:
    player._subtitle_renderer.close()
print('FAILED:' if fails else 'ALL PASS', fails if fails else '')
sys.exit(1 if fails else 0)
