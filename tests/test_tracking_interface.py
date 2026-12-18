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
from subtitld.modules import cue_kinds, guides  # noqa: E402
from subtitld.interface import keyframe_widgets  # noqa: E402
overlay.begin(cue)
overlay.box = [0.4, 0.4, 0.2, 0.2]
index = overlay.bar.trackers.findData('mock-track/steady')
overlay.bar.trackers.setCurrentIndex(index)
overlay.track()
check('tracking: the bar shows how far', (overlay.mode, overlay.bar.progress.isVisible()), ('tracking', True))
wait(lambda: overlay.samples or guides.guides(session.SUBTITLE.segments), 60)
if overlay.samples:
    image = paint_once()
    check('the path is drawn as it comes', image.isNull(), False)
check('then a guide holds it', wait(lambda: guides.guides(session.SUBTITLE.segments), 60), True)
check('the bar goes', (overlay.mode, overlay.bar.isVisible()), ('idle', False))
check('nothing linked: the subtitle as it was', (tracking.tracked(cue), keyframes.animates(cue)), (False, False))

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
guide = guides.guides(session.SUBTITLE.segments)[0]
made = guides.track_of(guide)
check('the reference is the frame on screen', made['reference'], 0.4)
check('a new guide over the subtitle, its track with no links',
      (guide['start'] == cue['start'] and guide['end'] == cue['end'], len(made['samples']), made['links']),
      (True, 40, []))
check('the guide is never drawn', cue_kinds.picture_layers(session.SUBTITLE.segments), [])

print('a value linked from its key button')
button = keyframe_widgets.KeyframeButton('position.h', lambda: cue)
player.set_position(2.5)
spin(100)
menu = QMenu()
found = button.add_link_actions(menu)
check('no guide under the playhead: said, not offered', [(a.text(), a.isEnabled()) for a in found],
      [('No tracked guide under the playhead', False)])
player.set_position(0.8)
spin(100)
menu = QMenu()
check('under the playhead: offered', [(a.text(), a.isEnabled()) for a in button.add_link_actions(menu)],
      [('Link to a guide…', True)])
mark_button = keyframe_widgets.KeyframeButton('position.h', lambda: session.SUBTITLE.segments[1])
mark_menu = QMenu()
check('not on a mark', mark_button.add_link_actions(mark_menu), [])
before_steps = len(history.ALL_HISTORY)
offered = motion_tracking.guides_for(cue, 'position.h', 0.8)
dialog = motion_tracking.PropertyLinkDialog(cue, 'position.h', offered, None)
check('the guide under the playhead, across by default', (dialog.guide_box.count(), dialog.channel_box.currentData(),
                                                        dialog.factor.value()), (1, 'x', 1.0))
check('it keys the value live', keyframes.animates(cue, 'position.h'), True)
check('only that value', keyframes.animates(cue, 'position.v'), False)
check('one step to undo', len(history.ALL_HISTORY), before_steps + 1)
check('it says how many keys', 'keys from 40 tracked frames' in dialog.summary.text(), True)
dialog.channel_box.setCurrentIndex(dialog.channel_box.findData('y'))
dialog.factor.setValue(-0.5)
dialog.timer.timeout.emit()
check('down, the other way, half', tracking.linked(cue, 'position.h')[1],
      {'channel': 'y', 'property': 'position.h', 'factor': -0.5})
check('still one step', len(history.ALL_HISTORY), before_steps + 1)
dialog.reject()
check('Cancel puts it back', ('tracking' in cue, 'animation' in cue), (False, False))
check('and no step left', len(history.ALL_HISTORY), before_steps)
dialog = motion_tracking.PropertyLinkDialog(cue, 'position.h', offered, None)
dialog.smoothing.setValue(0)
dialog.tolerance.setValue(0.5)
dialog.accept()
check('OK keeps it, linked to the guide', (tracking.key_of(tracking.linked(cue, 'position.h')[0]), tracking.of(cue)['smoothing']),
      (guide['id'], 0.0))
check('it moves', round(position.as_percent(position.at(cue, 0.6).h), 1), 5.0)
scale_dialog = motion_tracking.PropertyLinkDialog(cue, 'scale', motion_tracking.guides_for(cue, 'scale', 0.8), None)
check('a size: how much bigger, by default; the shared smoothing', (scale_dialog.channel_box.currentData(),
                                                                  scale_dialog.smoothing.value()), ('s', 0))
scale_dialog.accept()
check('both values from the one copy of the guide', [link['property'] for link in tracking.of(cue)['links']],
      ['position.h', 'scale'])
menu = QMenu()
check('linked: change it, or unlink', [a.text() for a in button.add_link_actions(menu)],
      ['Change the link to the guide…', 'Unlink from the guide'])
check('unlinked from the key button: one step', (motion_tracking.unlink_property(player, cue, 'position.h'),
                                                 keyframes.animates(cue, 'position.h'),
                                                 tracking.linked(cue, 'scale')[0] is not None), (True, False, True))
history.history_undo()
cue = session.SUBTITLE.segments[0]
check('undo links it again', tracking.linked(cue, 'position.h')[0] is not None, True)

print('a tracked subtitle')
menu = QMenu()
check('its menu: track, unlink from all',
      [action.text() for action in motion_tracking.add_actions(menu, player, cue)],
      ['Track motion…', 'Unlink from all guides'])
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

print('a track of its own, from before guides')
own = dict(made, links=list(tracking.DEFAULT_LINKS))
plain = {'id': 'c2', 'start': 0.4, 'end': 2.0, 'text': 'Old', 'position': {'h': '0%', 'v': '10%'}}
session.SUBTITLE.segments.append(plain)
plain = next(c for c in session.SUBTITLE.segments if c.get('id') == 'c2')    # the list keeps its own
dialog = motion_tracking.LinkDialog(plain, own, None, new=True)
check('the old dialog keys both margins', (keyframes.animates(plain, 'position.h'), keyframes.animates(plain, 'position.v')),
      (True, True))
check('the channels', [dialog.rows[0]['channel'].itemData(i) for i in range(dialog.rows[0]['channel'].count())],
      ['x', 'y', 'w', 'h', 's'])
dialog.accept()
plain_menu = QMenu()
check('its menu: edit it still', [a.text() for a in motion_tracking.add_actions(plain_menu, player, plain)],
      ['Track motion…', 'Edit the tracking…', 'Unlink from all guides'])
dialog = motion_tracking.LinkDialog(plain, tracking.of(plain), None, new=False)
dialog.remove_button.click()
check('removing from the dialog', ('tracking' in plain, keyframes.animates(plain, 'position.h')), (False, False))
session.SUBTITLE.segments = [c for c in session.SUBTITLE.segments if c.get('id') != 'c2']

print('a guide')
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
check('tracked again from the guide: kept on it', wait(lambda: guides.track_of(guide), 60), True)
check('the same guide, nothing new', len(guides.guides(session.SUBTITLE.segments)), 1)

if player._subtitle_renderer is not None:
    player._subtitle_renderer.close()
print('FAILED:' if fails else 'ALL PASS', fails if fails else '')
sys.exit(1 if fails else 0)
