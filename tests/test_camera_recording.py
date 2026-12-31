"""Recording with the camera while the video plays (interface.camera_recording),
with a stand-in for the add-on (addons_mock/mock_camera_addon.py) and a
player that is a clock: the countdown, playing from before the start, the
moments the add-on is told, what ends or drops a recording, the layer it
becomes (corner, length, another try in its place, one step to undo), the
voice cut to the same moments, and a camera that fails.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent / 'addons_mock'))
import numpy as np  # noqa: E402
import soundfile as sf  # noqa: E402
from PySide6.QtCore import QBuffer, QEvent, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QKeyEvent, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton, QWidget  # noqa: E402
app = QApplication([])
import mock_camera_addon  # noqa: E402
from subtitld.interface import camera_recording, left_panel, timeline  # noqa: E402
from subtitld.interface.record_controls import RecordController  # noqa: E402
from subtitld.interface.video_layer_pile import EffectPile  # noqa: E402
from subtitld.modules import (addons, config, cue_ids, cue_kinds, history, recorder, session,  # noqa: E402
                              video_layer_builtin, video_layer_chain)
from subtitld.modules.segment import Subtitle  # noqa: E402

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def near(name, got, want, by):
    check(f'{name} ({got:.3f}, about {want})', abs(got - want) <= by, True)


def wait(condition, seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.005)
    return False


class Player(QWidget):
    """A player whose sound starts STARTS seconds after play()."""
    STARTS = 0.2

    def __init__(self, parent):
        super().__init__(parent)
        self.at, self.since, self.length = 0.0, None, 60.0
        self.synced = 0
        self._live_camera = None
        self._audio_device = type('Device', (), {
            'subtitle_clips': {}, 'sync_subtitle_dubs': lambda _s, _segments: setattr(self, 'synced', self.synced + 1)})()

    def _sound_clock(self):
        if self.since is None:
            return None
        return min(self.length, self.at + max(0.0, time.perf_counter() - self.since - self.STARTS))

    def picture_position(self):
        return self.at

    def is_paused(self):
        if self.since is not None and self._sound_clock() >= self.length:
            self.pause()
        return self.since is None

    def play(self):
        self.since = time.perf_counter()

    def pause(self):
        self.at, self.since = (self.at if self.since is None else self._sound_clock()), None
        session.SUBTITLE.position = self.at

    def seek(self, to):
        self.at = float(to)
        session.SUBTITLE.position = self.at
        if self.since is not None:
            self.since = time.perf_counter() - self.STARTS

    def update_speed(self):
        pass


class Window(QWidget):
    def __init__(self):
        super().__init__()
        self.resize(900, 600)
        self.preview_panel_player = Player(self)
        self.preview_panel_player.resize(640, 360)
        self.timeline_widget = type('Timeline', (), {'update': lambda _s: None, '_apply_geometry': lambda _s: None})()
        self.record_controller = RecordController(self)
        self.pile = EffectPile(lambda: session.SUBTITLE.selected, self)
        self.pile.setGeometry(0, 0, 420, 600)


timeline.update = lambda _window: None
left_panel.update = lambda window: window.pile.refresh()
session.CONFIG = config.Config(os.path.join(_xdg, 'config.json')) if not session.CONFIG else session.CONFIG
session.CONFIG.load_defaults()
session.VIDEO = {'filepath': '', 'width': 1920, 'height': 1080, 'duration': 60.0}
recorder.sd = None          # no microphone of this machine's: the test speaks
recorder.input_available = lambda: True
root = mock_camera_addon.install(session.PATH_SUBTITLD_ADDONS)
addons.get_manager().discover()
layer = cue_kinds.new_video_layer(10.0, 13.0)
session.SUBTITLE = Subtitle({'segments': [{'start': 30.0, 'end': 32.0, 'text': 'Later', 'speaker': 'A'}, layer],
                             'position': 10.0, 'language': 'en-us', 'selected': None})
session.SUBTITLE.segments.sort(key=lambda cue: cue['start'])
cue_ids.ensure_ids(session.SUBTITLE.segments)
window = Window()
window.show()
player = window.preview_panel_player
choices = camera_recording.config()
choices.update(countdown=0, run_up=0)


def told():
    return json.loads((root / 'last_take.json').read_text())


def the_layer():
    return cue_kinds.of_kind(session.SUBTITLE.segments, cue_kinds.VIDEO)[0]


def dubs():
    return [dub for cue in cue_kinds.subtitles(session.SUBTITLE.segments) for dub in cue.get('dubbing') or []]


def shown_in():
    """The section the controls are in: a Video's uid, or what one of their own is."""
    return [section.property('uid') or 'its own' for section in pile.sections
            + [pile.list.itemAt(i).widget() for i in range(len(pile.sections), pile.list.count())]
            if pile.camera is not None and section.isAncestorOf(pile.camera)]


print('the controls')
check('the add-on is found', camera_recording.provider().id, 'mock-camera')
pile = window.pile
session.SUBTITLE.selected = the_layer()
pile.refresh()
pile._fill_add_menu()
next(action for action in pile.add_menu.actions() if action.text() == camera_recording._('camera.record_menu')).trigger()
dialog = pile.camera
check('in a section of their own, the project unchanged', (shown_in(), video_layer_chain.effects_of(the_layer())),
      (['its own'], []))
recording = dialog.recording
check('nothing to press before the camera is on', dialog.accept_button.isEnabled(), False)
check('the camera comes on', wait(lambda: recording.live and dialog._image is not None), True)
check('its cameras', [dialog.camera_block.combobox.itemText(i) for i in range(2)], ['First', 'Second'])
check('ready', dialog.accept_button.isEnabled(), True)
pile.record()
check('asked for again, they are the same', pile.camera is dialog, True)

print('live, on the video')
VIDEO = QRectF(100, 0, 1600, 900)


def live():
    place = dialog.live_place(VIDEO)
    return None if place is None else tuple(round(side) for side in place[0].getRect())


corner = camera_recording.corner_region(dialog._image.width(), dialog._image.height(), 1600, 900)
check('the player has it', player._live_camera is dialog, True)
check('a bare layer: in the corner it will be laid in', live(),
      tuple(round(side) for side in (100 + corner['x'] * 1600, corner['y'] * 900, corner['w'] * 1600, corner['h'] * 900)))
the_layer()['region'] = {'x': 0.0, 'y': 0.0, 'w': 0.5, 'h': 0.5}
left, top, wide, high = live()
check('a layer with a place: there, its shape kept', (left + wide / 2, high, top), (500, 450, 0))
player._region_editor = type('Editor', (), {'drag': {'layer': the_layer(), 'rect': QRectF(200, 300, 400, 300)}})()
left, top, wide, high = live()
check('while it is dragged, under the pointer', (left + wide / 2, top + high / 2), (400, 450))
del player._region_editor
shot = QImage(1800, 900, QImage.Format_RGB32)
shot.fill(0)
painter = QPainter(shot)
dialog.paint_live(painter, VIDEO)
painter.end()
check('painted there, and nowhere else', (shot.pixelColor(500, 200).value() > 0, shot.pixelColor(1200, 700).value()), (True, 0))
sent = QImage(64, 36, QImage.Format_RGB32)
sent.fill(0)
sent.setPixelColor(0, 0, QColor(255, 255, 255))
data = QBuffer()
data.open(QBuffer.WriteOnly)
sent.save(data, 'PNG')
sides = []
for choices['mirror'] in (True, False):
    dialog._show_picture(bytes(data.data()))
    sides.append([dialog._image.pixelColor(x, 0).value() for x in (0, 63)])
check('as in a mirror, or not', sides, [[0, 255], [255, 0]])
the_layer().pop('region')

print('a recording, from the playhead')
session.CONFIG['playback_speed'], session.CONFIG['repeat_activated'] = 1.5, True
player.seek(12.0)
began = time.time()
dialog.accept()
check('it plays', player.is_paused(), False)
check('at its own speed, without Repeat', (session.CONFIG['playback_speed'], session.CONFIG['repeat_activated']), (1.0, False))
check('it records', wait(lambda: recording.state == camera_recording.RECORDING), True)
check('it says so over the video', dialog.overlay.isVisible(), True)
check('still live there', live() is not None, True)
wait(lambda: recording.elapsed() >= 1.5)
dialog.accept()
check('the video stops', player.is_paused(), True)
check('speed and Repeat are back', (session.CONFIG['playback_speed'], session.CONFIG['repeat_activated']), (1.5, True))
session.CONFIG['playback_speed'], session.CONFIG['repeat_activated'] = 1.0, False
check('it is saved', wait(lambda: recording.state == camera_recording.IDLE), True)
take = told()
near('it began when the sound did, not when play was pressed', take['begin'] - began, Player.STARTS, 0.06)
cue = the_layer()
entry = video_layer_chain.effects_of(cue)[0]
check('one layer, its Video the file', (entry['id'], entry['settings']['path']),
      (video_layer_builtin.VIDEO, take['params']['output_path']))
check('kept with the user\'s data, not in the cache',
      entry['settings']['path'].startswith(os.path.join(str(session.PATH_SUBTITLD_USER_DATA), 'recordings')), True)
check('the controls are in its section now', (pile.camera is dialog, wait(dialog.isVisible, 2), shown_in()), (True, True, [entry['uid']]))
check('from where it started', cue['start'], 12.0)
near('as long as the recording', cue['end'] - cue['start'], take['stop'] - take['begin'], 0.05)
region = cue['region']
check('in the lower right corner', region['x'] + region['w'] > 0.95 and region['y'] + region['h'] > 0.9, True)
near('its shape kept', region['w'] * 1920 / (region['h'] * 1080), 4 / 3, 0.01)
check('no voice unless asked', dubs(), [])
check('the playhead is back at the start, for another try', session.SUBTITLE.position, 12.0)
check('the camera is on again', wait(lambda: recording.live), True)
check('live again where it was laid', live() is not None, True)
player.play()
check('played, the recording is seen instead', live(), None)
player.pause()
player.seek(12.0)

print('played from before the start, after a countdown')
choices.update(countdown=1, run_up=1)
the_layer()['region'] = {'x': 0.1, 'y': 0.1, 'w': 0.2, 'h': 0.2}
first = entry['uid']
key = video_layer_chain.new_entry(video_layer_builtin.KEY, {'color': '#00b140'})
video_layer_chain.set_effects(the_layer(), video_layer_chain.effects_of(the_layer()) + [key])
began, lefts = time.time(), []
recording.changed.connect(lambda: lefts.append(recording.left))
dialog.accept()
check('counting, the video waits a second before the start', (player.is_paused(), player.at), (True, 11.0))
check('it records', wait(lambda: recording.state == camera_recording.RECORDING), True)
near('a second of countdown and one played, then', take_start := time.time() - began, 2.0 + Player.STARTS, 0.15)
check('the seconds left go down', sorted(set(lefts), reverse=True)[:3], [2, 1, 0])
wait(lambda: recording.elapsed() >= 0.6)
player.pause()          # Space in the main window
check('pausing the video ends it', wait(lambda: recording.state == camera_recording.IDLE), True)
near('told the moment the video was at the start', told()['begin'] - began, 2.0 + Player.STARTS, 0.08)
cue = the_layer()
check('in the first one\'s place, the effect after it kept',
      [(entry['uid'], (entry['settings'] or {}).get('color')) for entry in video_layer_chain.effects_of(cue)],
      [(first, None), (key['uid'], '#00b140')])
check('the layer stays where it was put', cue['region'], {'x': 0.1, 'y': 0.1, 'w': 0.2, 'h': 0.2})
check('from the same start', cue['start'], 12.0)
near('its new length', cue['end'] - cue['start'], 0.65, 0.12)
length = cue['end']
history.history_undo()
check('undone in one step', the_layer()['end'] != length, True)
choices.update(countdown=0, run_up=0)

print('thrown away')
wait(lambda: recording.live)
before = json.dumps(the_layer(), default=str)
steps = len(history.ALL_HISTORY)
dialog.accept()
wait(lambda: recording.state == camera_recording.RECORDING)
QApplication.sendEvent(window, QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
check('Esc drops it, the controls stay', (recording.state, dialog.isVisible()), ('idle', True))
wait(lambda: recording.live)
check('nothing changed', (json.dumps(the_layer(), default=str), len(history.ALL_HISTORY)), (before, steps))
choices['countdown'] = 5
dialog.accept()
dialog.accept()
check('stopped in the countdown, nothing is kept', (recording.state, player.is_paused(), len(history.ALL_HISTORY)),
      ('idle', True, steps))
choices['countdown'] = 0

print('the video moved, and its end')
wait(lambda: recording.live)
dialog.accept()
wait(lambda: recording.elapsed() >= 0.7)
player.seek(40.0)
check('moving the playhead ends it', wait(lambda: recording.state == camera_recording.IDLE), True)
near('with what was before', the_layer()['end'] - the_layer()['start'], 0.65, 0.15)
player.length = 41.0
player.seek(40.2)
wait(lambda: recording.live)
dialog.accept()
check('the end of the video ends it', wait(lambda: recording.state == camera_recording.IDLE), True)
near('there', the_layer()['end'], 41.0, 0.1)
player.length = 60.0

print('the voice')
choices['voice'] = True
player.seek(20.0)
wait(lambda: recording.live)
dialog.accept()
voice, spoken, sound_starts = recording._voice, 0, time.time()
RATE = camera_recording.VOICE_RATES[0]


def speak():
    """The microphone's blocks as time goes: silence, then a tone from half a second into the recording."""
    global spoken
    while spoken / RATE < time.time() - sound_starts:
        at = sound_starts + spoken / RATE
        loud = recording._zero is not None and at >= recording._zero + 0.5
        voice['recorder'].feed(np.full(480, 0.5 if loud else 0.0, dtype='float32'))
        spoken += 480
    return recording.elapsed() >= 1.2


wait(speak)
dialog.accept()
wait(lambda: recording.state == camera_recording.IDLE)
check('one recording on a subtitle there', [(dub['engine'], dub['start']) for dub in dubs()], [('recording', 20.0)])
sound, rate = sf.read(dubs()[0]['path'])
near('as long as the layer', len(sound) / rate, the_layer()['end'] - the_layer()['start'], 0.1)
near('the word is where it was said', int(np.argmax(sound > 0.25)) / rate, 0.5, 0.06)
kept = dubs()[0]['path']
wait(lambda: recording.live)
dialog.accept()
wait(lambda: recording.state == camera_recording.RECORDING)
choices['voice'] = False
wait(lambda: recording.elapsed() >= 0.3)
dialog.accept()
wait(lambda: recording.state == camera_recording.IDLE)
check('another try takes the last one\'s voice away', kept in [dub['path'] for dub in dubs()], False)
check('and leaves no empty subtitle of its', [cue['text'] for cue in cue_kinds.subtitles(session.SUBTITLE.segments)
                                              if cue['start'] == 20.0 and not cue.get('dubbing')], [])

print('a layer taken away meanwhile')
session.SUBTITLE.segments.remove(the_layer())
wait(lambda: recording.live)
dialog.accept()
wait(lambda: recording.elapsed() >= 0.3)
dialog.accept()
wait(lambda: recording.state == camera_recording.IDLE)
check('the recording has a new one', len(cue_kinds.of_kind(session.SUBTITLE.segments, cue_kinds.VIDEO)), 1)

print('a camera that fails')
wait(lambda: recording.live)
dialog.camera_block.combobox.setCurrentIndex(1)
dialog._pick('camera', dialog.camera_block)
check('it is said', wait(lambda: bool(dialog._message)), True)
check('and there is nothing to press', dialog.accept_button.isEnabled(), False)
dialog.camera_block.combobox.setCurrentIndex(0)
dialog._pick('camera', dialog.camera_block)
check('another camera works', wait(lambda: recording.live), True)

print('not seen')
dialog.accept()
wait(lambda: recording.state == camera_recording.RECORDING)
layer, other = session.SUBTITLE.selected, cue_kinds.new_video_layer(50.0, 52.0)
session.SUBTITLE.segments.append(other)
cue_ids.ensure_ids(session.SUBTITLE.segments)
session.SUBTITLE.selected = other
pile.refresh()
wait(lambda: recording.elapsed() >= 0.6)
check('another layer selected, it goes on recording', (recording.state, dialog.isVisible()), ('recording', False))
dialog.accept()
wait(lambda: recording.state == camera_recording.IDLE)
check('and goes in its own layer', (session.SUBTITLE.selected is layer, wait(dialog.isVisible, 2)), (True, True))
wait(lambda: recording.live)
section = pile.sections[0]
section.set_expanded(False)
check('its section folded, the camera is let go', wait(lambda: pile.camera is None), True)
check('for real', recording.camera._take, None)
check('and no more on the video', player._live_camera, None)
check('nothing is left of them', (pile.list.count(), len(pile.sections)), (1, 1))

print('closed')
pile.sections[0].findChild(QPushButton, 'video_layer_video_record').click()
dialog = pile.camera
recording = dialog.recording
check('from the Video\'s button, in its section', shown_in(), [pile.sections[0].property('uid')])
wait(lambda: recording.live)
dialog.accept()
wait(lambda: recording.state == camera_recording.RECORDING)
window.left_panel_subtitleslist_video_layer_panel = type('Panel', (), {'pile': pile})()
camera_recording.let_go(window)
check('with the project: the video stops, the camera is let go', (player.is_paused(), recording.camera._take, pile.camera),
      (True, None, None))
camera_recording.provider = lambda: None
said = []
camera_recording.utils.SimpleDialog.exec = lambda self: said.append(self)
check('without the add-on, how to get it is said', (camera_recording.open_for(window, the_layer()), len(said)), (None, 1))
window.record_controller.shutdown()
addons.get_manager().get('mock-camera').shutdown()

print()
print('FAILED:' if fails else 'ALL PASS', fails if fails else '')
sys.exit(1 if fails else 0)
