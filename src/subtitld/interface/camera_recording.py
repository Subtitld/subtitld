"""Recording with the camera while the video plays: a comment, a sign
language interpretation.

Its controls (`CameraPanel`) are in the section of the layer's Video, in its
pile (interface.video_layer_pile). What the camera sees is on the video
itself, where the recording goes. The camera is on only while the controls
are there to be seen. Their button starts a recording at the playhead: a
countdown first, if one is set, then the
video plays, from the playhead or from some seconds before it, so the person
is in the flow of it when the recording starts. Both show their seconds left
over the video. It ends with the button, with the video paused (Space, as ever) or at its end; Esc throws it away. The
file is then the layer's Video, from where the recording started: a layer
with nothing else takes the lower right corner, where interpreters are. The
controls stay for another try, from the same place.

The add-on (modules.addons, `camera.record`) has the camera; everything else
is here (`CameraRecording`). The two agree on moments: the file's first
frame is the moment the video, as heard, was at the recording's start. That
is worked out while it plays, from the sound's own clock (`_tick`), and the
add-on keeps the pictures of the last seconds meanwhile. So the recording is
in time with the video whatever the camera or the sound device took to start.

A video layer has no sound. The voice, if it is recorded, comes from the
microphone chosen for recording (modules.recorder), cut to the same
moments, and goes on the subtitle there (or a new one) as a recording,
exactly as the record button's Wave mode has it.

For the length of a recording the speed is 1 and Repeat is off; both are put
back after.
"""

import copy
import logging
import os
import secrets
import statistics
import time

from PySide6.QtCore import QEvent, QObject, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication, QCheckBox, QGridLayout, QHBoxLayout, QLabel, QPushButton, \
    QSizePolicy, QSpinBox, QVBoxLayout, QWidget

from subtitld.interface import utils, video_layer_region
from subtitld.interface.translation import _
from subtitld.modules import cue_ids, cue_kinds, history, session, subtitles, video_layer_builtin, \
    video_layer_chain, video_layer_media, video_layer_place
from subtitld.modules.segment import text_of

log = logging.getLogger(__name__)

SIZES = ((640, 480), (1280, 720), (1920, 1080))
DEFAULTS = {'camera': '', 'size': '1280x720', 'countdown': 3, 'run_up': 0, 'voice': False, 'mirror': True}
MOST_SECONDS = 60           # of a countdown, or of playing before the start
CORNER_WIDTH = 0.28         # of the video's width
CORNER_HEIGHT = 0.45        # of its height, at most
CORNER_MARGIN = 0.03
VOICE_RATES = (48000, 16000)    # asked of the microphone, the first it takes
SAMPLES = 8                 # of the sound's clock, before the start's moment is told
SAID_AHEAD = 0.5            # seconds before a start still to come it is told
JUMPED = 0.5                # seconds the playhead may be from where it should: more, and the video was moved

PREVIEW_WIDTH = 640         # of the live picture, as the add-on sends it

IDLE, COUNTDOWN, PLAYING, RECORDING, SAVING = 'idle', 'countdown', 'playing', 'recording', 'saving'


def config():
    """The choices made, kept with the record button's."""
    kept = session.CONFIG.setdefault('record', {}).setdefault('camera', {})
    for key, value in DEFAULTS.items():
        kept.setdefault(key, value)
    return kept


def provider():
    """The camera add-on, or None."""
    from subtitld.modules import addons
    from subtitld.modules.addons.provider import TASK_CAMERA_RECORD
    return addons.get_manager().default_for_task(TASK_CAMERA_RECORD)


def corner_region(width, height, picture_width, picture_height):
    """Where a recording is laid at first: the lower right corner, its shape kept."""
    if min(width, height, picture_width, picture_height) <= 0:
        return None
    w = CORNER_WIDTH
    h = w * picture_width * height / width / picture_height
    if h > CORNER_HEIGHT:
        w, h = w * CORNER_HEIGHT / h, CORNER_HEIGHT
    margin = CORNER_MARGIN * picture_width / picture_height     # as wide below as beside
    return cue_kinds.clean_region({'x': 1 - CORNER_MARGIN - w, 'y': max(0.0, 1 - margin - h), 'w': w, 'h': h})


def cut_voice(source, target, start, length):
    """`length` seconds of the WAV `source` from `start` seconds into it
    (silence for what comes before it, `start` negative), in `target`."""
    import numpy as np
    import soundfile as sf
    with sf.SoundFile(source) as read:
        rate = read.samplerate
        first, count = round(start * rate), max(0, round(length * rate))
        silence = min(count, max(0, -first))
        read.seek(min(max(0, first), read.frames))
        with sf.SoundFile(target, 'w', samplerate=rate, channels=1, subtype='PCM_16') as write:
            write.write(np.zeros(silence, dtype='float32'))
            left = count - silence
            while left > 0:
                block = read.read(min(left, rate), dtype='float32', always_2d=True)
                if not len(block):
                    break
                write.write(block[:, 0])
                left -= len(block)
    return target


def take_voice_away(path):
    """The voice `path` of an earlier try off its subtitle, and the
    subtitle too when it was made for it and says nothing."""
    for cue in cue_kinds.subtitles(session.SUBTITLE.segments):
        dubs = cue.get('dubbing') or []
        kept = [dub for dub in dubs if dub.get('path') != path]
        if len(kept) == len(dubs):
            continue
        cue['dubbing'] = kept
        if not kept and not text_of(cue).strip():
            session.SUBTITLE.segments.remove(cue)
        return


def put_recording(window, cue_id, uid, take, start, voice='', replaces=''):
    """The recording `take` (what the add-on answered) as the Video `uid` of
    the video layer `cue_id` (a Video added on top of its pile with none, a
    layer added without the layer), the layer from `start` for as long as
    it; `voice`, a WAV, as a recording on the subtitle there, in place of
    `replaces`, the last try's. One step to undo. Returns (the layer, the Video's uid), or raises ValueError."""
    settings, why = video_layer_media.probe(take['path'])
    if settings is None:
        raise ValueError(why)
    segments = session.SUBTITLE.segments
    length = float(settings.get('duration') or take.get('duration') or 0)
    end = round(start + length, 3)
    media = float((session.VIDEO or {}).get('duration') or 0)
    if media > start:
        end = min(end, media)
    history.history_append()
    cue = cue_ids.find(segments, cue_id) if cue_id else None
    if cue is None or cue_kinds.kind_of(cue) != cue_kinds.VIDEO:
        cue = subtitles._insert(cue_kinds.new_video_layer(
            start, end, layer=cue_kinds.layer_for_new(segments, start, end)))
        cue_ids.ensure_ids(segments)
        uid = ''
    entries = copy.deepcopy(video_layer_chain.effects_of(cue))
    bare = not entries
    entry = next((entry for entry in entries if entry['uid'] == uid), None)
    if entry is not None:
        entry['settings'] = settings
    else:
        entry = video_layer_chain.new_entry(video_layer_builtin.VIDEO, settings)
        entries.append(entry)
    video_layer_chain.set_effects(cue, entries)
    if bare and not cue.get('region'):
        from subtitld.interface.video_layer_image import video_size
        cue['region'] = corner_region(settings['width'], settings['height'], *video_size())
    if not str(cue.get('text') or '').strip():
        cue['text'] = _('camera.layer_name')
    others = [other for other in segments if other is not cue]
    if any(cue_kinds.layer_of(other) == cue_kinds.layer_of(cue) and float(other['start']) < end
           and start < float(other['end']) for other in cue_kinds.of_kind(others, cue_kinds.VIDEO)):
        cue['layer'] = cue_kinds.layer_for_new(others, start, end)
    cue['start'], cue['end'] = round(start, 3), max(end, round(start + 0.04, 3))
    segments.sort(key=lambda other: other['start'])
    if replaces:
        take_voice_away(replaces)
    controller = getattr(window, 'record_controller', None)
    if voice and controller is not None:
        session.SUBTITLE.selected = None        # the subtitle there, not one selected elsewhere
        controller._attach_dub(voice, round(start, 3))
    elif replaces:
        window.preview_panel_player._audio_device.sync_subtitle_dubs(segments)
    session.SUBTITLE.selected = cue
    session.set_unsaved()
    return cue, entry['uid']


class CameraRecording(QObject):
    """A camera open for a recording, and the recording: played, timed and
    written. `begin()` starts it, `end()` ends it, `drop()` throws it away;
    the camera is open again after each, until `close()`."""

    changed = Signal()              # its state, or its seconds left
    preview = Signal(bytes)
    failed = Signal(str, str)       # code, message: the camera is closed
    made = Signal(dict, float, str) # the take, where it starts, the voice's WAV ('')

    def __init__(self, window, camera, parent=None):
        super().__init__(parent)
        self.window, self.camera = window, camera
        self.player = window.preview_panel_player
        self.state = IDLE
        self.live = False
        self.open_for_use = False
        self.start = 0.0
        self.left = 0               # seconds left before the recording starts
        self._zero = None           # the moment (time.time()) the video is at `start`
        self._samples = []
        self._told = False
        self._from = 0.0
        self._wait_until = 0.0
        self._kept = None           # the speed and Repeat, to put back
        self._voice = None          # {'recorder', 'path', 'since'}
        self._voice_file = ''
        self.last_voice = ''        # the last try's, which is not heard during the next one
        self._quiet = None
        self._timer = QTimer(self)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self._tick)
        camera.live.connect(self._on_live)
        camera.preview.connect(self.preview)
        camera.recorded.connect(self._on_recorded)
        camera.error.connect(self._on_error)

    # -- the camera ---------------------------------------------------------
    def open(self):  # noqa: A003
        self.live, self.open_for_use = False, True
        width, height = (int(side) for side in config()['size'].split('x'))
        self.camera.open({'camera': config()['camera'], 'width': width, 'height': height, 'fps': 30,
                          'output_path': self._path('camera', 'mp4'), 'preview_width': PREVIEW_WIDTH, 'preview_fps': 15})
        self.changed.emit()

    def close(self):
        self.drop(reopen=False)
        self.open_for_use = self.live = False
        self.camera.cancel()
        for signal, slot in ((self.camera.live, self._on_live), (self.camera.preview, self.preview),
                             (self.camera.recorded, self._on_recorded), (self.camera.error, self._on_error)):
            signal.disconnect(slot)

    @staticmethod
    def _path(name, extension):
        # Not the cache: the project says only where the file is, and it cannot be made again.
        folder = os.path.join(str(session.PATH_SUBTITLD_USER_DATA), 'recordings')
        os.makedirs(folder, exist_ok=True)
        return os.path.join(folder, f"{name}_{time.strftime('%Y%m%d_%H%M%S')}_{secrets.token_hex(2)}.{extension}")

    def _on_live(self, _size):
        self.live = True
        self.changed.emit()

    # -- a recording --------------------------------------------------------
    def busy(self):
        return self.state != IDLE

    def begin(self, start):
        """Record from `start` seconds into the video."""
        if self.busy() or not self.live:
            return
        self.start = float(start)
        self.player.pause()
        self._kept = (session.CONFIG.get('playback_speed', 1.0), session.CONFIG.get('repeat_activated', False))
        session.CONFIG['playback_speed'], session.CONFIG['repeat_activated'] = 1.0, False
        self.player.update_speed()
        for clip in list(self.player._audio_device.subtitle_clips.values()):
            if self.last_voice and (clip._current_dub() or {}).get('path') == self.last_voice:
                clip.enabled, self._quiet = False, clip
        self._from = max(0.0, self.start - config()['run_up'])
        self.player.seek(self._from)
        self._zero, self._samples, self._told, self._voice_file = None, [], False, ''
        self._wait_until = time.monotonic() + config()['countdown']
        self._set(COUNTDOWN)
        self._timer.start()
        self._tick()

    def end(self):
        """End it here; before it started, there is nothing to keep."""
        if self.state in (COUNTDOWN, PLAYING):
            self.drop()
        elif self.state == RECORDING:
            self._finish(time.time())

    def drop(self, reopen=True):
        if not self.busy():
            return
        saving = self.state == SAVING
        self._stop_playing()
        self._stop_voice(None)
        if self._voice_file and os.path.exists(self._voice_file):
            os.unlink(self._voice_file)
        self._voice_file = ''
        if not saving:
            self.player.seek(self.start)
        self.camera.cancel()
        self.live = False
        self._set(IDLE)
        if reopen:
            self.open()

    def _set(self, state):
        self.state = state
        self.changed.emit()

    def _position(self):
        """Where the video is, as heard; the picture's where there is no sound."""
        clock = self.player._sound_clock()
        return self.player.picture_position() if clock is None else clock

    def _tick(self):
        if self.state == COUNTDOWN:
            left = self._wait_until - time.monotonic()
            if left > 0:
                self._count(left + self.start - self._from)
                return
            self._start_voice()
            self.player.play()
            self._refresh_transport()
            self._set(PLAYING)
        now, at = time.time(), self._position()
        if self.player.is_paused():             # Space, a click, or the video's end
            if self.state == RECORDING:
                self._finish(min(now, self._zero + max(0.0, at - self.start) + 0.05))
            else:
                self.drop()
            return
        if self._zero is None:
            if at > self._from + 0.05:          # it moves: the sound has started
                self._samples.append(now - (at - self.start))
            if len(self._samples) < SAMPLES:
                self._count(self.start - at)
                return
            self._zero = statistics.median(self._samples)
        elif abs(at - self.start - (now - self._zero)) > JUMPED:
            # The video was moved, or stood still: what there is ends before that.
            if self.state == RECORDING:
                self._finish(now - 0.1)
            else:
                self.drop()
            return
        elif not self._told:
            self._samples.append(now - (at - self.start))
            self._zero = statistics.median(self._samples[-60:])
        if not self._told and self._zero - now < SAID_AHEAD:
            self._told = True
            self.camera.begin(self._zero)
        if self.state == PLAYING:
            if now >= self._zero:
                self.left = 0
                self._set(RECORDING)
            else:
                self._count(self._zero - now)

    def _count(self, left):
        left = max(0, int(-(-left // 1)))
        if left != self.left:
            self.left = left
            self.changed.emit()

    def elapsed(self):
        return max(0.0, time.time() - self._zero) if self.state == RECORDING and self._zero else 0.0

    def _finish(self, at):
        at = max(at, self._zero + 0.1)
        self._stop_playing()
        self._set(SAVING)
        if not self._told:
            self.camera.begin(self._zero)
        self.camera.stop(at)
        self._stop_voice(at)

    def _stop_playing(self):
        self._timer.stop()
        self.left = 0
        if self.state in (PLAYING, RECORDING):
            self.player.pause()
        if self._quiet is not None:
            self._quiet.enabled, self._quiet = True, None
        if self._kept is not None:
            session.CONFIG['playback_speed'], session.CONFIG['repeat_activated'] = self._kept
            self._kept = None
            self.player.update_speed()
        self._refresh_transport()

    def _refresh_transport(self):
        from subtitld.interface import playercontrols
        try:
            playercontrols.update_playercontrols_playpause_button(self.window)
        except AttributeError:      # a window without its controls
            pass

    def _on_recorded(self, take):
        if self.state != SAVING:
            # The camera went away before anything was told: nothing was asked for.
            return
        voice, self._voice_file = self._voice_file, ''
        self.live = False
        self._set(IDLE)
        self.made.emit(take, self.start, voice)
        if self.open_for_use:
            self.open()

    def _on_error(self, code, message):
        if self.busy():
            self.drop(reopen=False)
        self.live = False
        self.changed.emit()
        self.failed.emit(code, message)

    # -- the voice ----------------------------------------------------------
    def _start_voice(self):
        from subtitld.modules import recorder
        self._voice = None
        if not config()['voice']:
            return
        voice = {'path': self._path('voice', 'wav'), 'since': None}
        for rate in VOICE_RATES:
            def heard(block, rate=rate):
                if voice['since'] is None:
                    voice['since'] = time.time() - len(block) / rate
            made = recorder.AudioRecorder(voice['path'], device=session.CONFIG['record'].get('device'),
                                          chunk_callback=heard, samplerate=rate)
            try:
                made.start()
            except Exception as exc:
                log.warning('The microphone did not open at %s Hz: %s', rate, exc)
                continue
            try:
                late = float(made._stream.latency)
            except (AttributeError, TypeError, ValueError):
                late = 0.0
            voice['recorder'], voice['late'] = made, late if 0 <= late < 0.5 else 0.0
            self._voice = voice
            return

    def _stop_voice(self, at):
        """The microphone closed; its sound from the start to `at` kept as `_voice_file` (None: not kept)."""
        voice, self._voice = self._voice, None
        if voice is None:
            return
        try:
            voice['recorder'].stop()
            if at is not None and voice['since'] is not None:
                self._voice_file = cut_voice(voice['path'], self._path('recording', 'wav'),
                                             self._zero - voice['since'] + voice['late'], at - self._zero)
        except Exception:
            log.exception('The voice could not be kept')
        finally:
            if os.path.exists(voice['path']):
                os.unlink(voice['path'])


class Countdown(QLabel):
    """The seconds left, or that it is recording, over the video."""

    def __init__(self, player):
        super().__init__(player)
        self.setObjectName('camera_countdown')
        self.setAlignment(Qt.AlignCenter)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.hide()

    def show_state(self, recording):
        if recording.state in (COUNTDOWN, PLAYING):
            text, size, color = str(recording.left or ''), 72, '#ffffff'
        elif recording.state == RECORDING:
            text, size, color = '● ' + _('camera.recording'), 13, '#ff5a50'
        else:
            text = ''
        if not text:
            self.hide()
            return
        self.setText(text)
        self.setStyleSheet(f'color: {color}; background: rgba(0, 0, 0, 150); border-radius: 6px;'
                           f' font-size: {size}px; font-weight: bold; padding: 4px 12px;')
        self.adjustSize()
        around = self.parentWidget().rect()
        if recording.state == RECORDING:
            self.move(12, 12)
        else:
            self.move(around.center() - self.rect().center())
        self.show()
        self.raise_()


class CameraPanel(QWidget):
    """The controls: how a recording starts, and its button; the camera's
    picture is painted on the video (`paint_live`). `closed` when they are
    done with, the camera let go. For the
    Video `uid` of the video layer `cue_id`; '' until there is one."""

    closed = Signal()

    def __init__(self, window, camera, cue_id='', uid='', parent=None):
        super().__init__(parent)
        self.setObjectName('camera_panel')
        self.main, self.camera = window, camera
        self.cue_id, self.uid = cue_id, uid
        self.placed_in = None       # the uid whose section the pile has put them in
        self.start = None           # where the last try started: the next one does too
        self._start_shown = None
        self._image = None
        self._message = ''
        self._shut = False
        self._unseen = 0            # looks in a row that did not find them on screen
        kept = config()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 8)
        layout.setSpacing(6)
        self.status = QLabel(objectName='camera_status')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        buttons = QHBoxLayout()
        buttons.setSpacing(4)
        self.accept_button = QPushButton(objectName='camera_record')
        self.accept_button.clicked.connect(self.accept)
        self.reject_button = QPushButton(objectName='camera_close')
        self.reject_button.clicked.connect(self.reject)
        for button in (self.accept_button, self.reject_button):
            button.setCursor(Qt.PointingHandCursor)
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.camera_block, self.size_block = utils.LabeledComboBox(), utils.LabeledComboBox()
        self.camera_block.setLabel(_('camera.camera'))
        self.camera_block.combobox.addItem(_('camera.looking'), kept['camera'])
        self.camera_block.combobox.activated.connect(lambda: self._pick('camera', self.camera_block))
        self.size_block.setLabel(_('camera.size'))
        for width, height in SIZES:
            self.size_block.combobox.addItem(f'{width} × {height}', f'{width}x{height}')
        self.size_block.combobox.setCurrentIndex(max(0, self.size_block.combobox.findData(kept['size'])))
        self.size_block.combobox.activated.connect(lambda: self._pick('size', self.size_block))
        layout.addWidget(self.camera_block)
        layout.addWidget(self.size_block)

        grid = QGridLayout()
        grid.setColumnStretch(0, 1)
        self.countdown = self._seconds('countdown')
        self.run_up = self._seconds('run_up')
        for row, (spin, words) in enumerate(((self.countdown, 'camera.countdown'), (self.run_up, 'camera.run_up'))):
            label = QLabel(_(words))
            label.setToolTip(_(words + '_tip'))
            spin.setToolTip(_(words + '_tip'))
            label.setBuddy(spin)
            grid.addWidget(label, row, 0)
            grid.addWidget(spin, row, 1)
        layout.addLayout(grid)
        self.voice = self._switch('voice')
        self.mirror = self._switch('mirror')
        layout.addWidget(self.voice)
        layout.addWidget(self.mirror)
        from subtitld.modules import recorder
        if not recorder.input_available():
            self.voice.setEnabled(False)
            self.voice.setToolTip(_('camera.no_microphone'))

        layout.addStretch(1)
        self.overlay = Countdown(window.preview_panel_player)
        self.recording = CameraRecording(window, camera, self)
        self.recording.changed.connect(self._show)
        self.recording.preview.connect(self._show_picture)
        self.recording.failed.connect(self._failed)
        self.recording.made.connect(self._made)
        camera.cameras_found.connect(self._cameras)
        self._clock = QTimer(self)
        self._clock.setInterval(200)
        self._clock.timeout.connect(self._look)
        self._clock.start()
        QApplication.instance().installEventFilter(self)
        window.preview_panel_player._live_camera = self
        self._show()
        # Shown first: an add-on takes a moment to start.
        QTimer.singleShot(50, self._start_camera)

    def _seconds(self, key):
        spin = QSpinBox(objectName=f'camera_{key}')
        spin.setRange(0, MOST_SECONDS)
        spin.setSuffix(' s')
        spin.setValue(int(config()[key]))
        spin.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        spin.valueChanged.connect(lambda value: config().__setitem__(key, value))
        return spin

    def _switch(self, key):
        box = QCheckBox(_(f'camera.{key}'), objectName=f'camera_{key}')
        box.setToolTip(_(f'camera.{key}_tip'))
        box.setChecked(bool(config()[key]))
        box.toggled.connect(lambda on: config().__setitem__(key, on))
        return box

    def _start_camera(self):
        if not self._shut:
            self.camera.list_cameras()

    def eventFilter(self, watched, event):
        # Esc, wherever the keyboard is, throws away the recording being made.
        if event.type() in (QEvent.ShortcutOverride, QEvent.KeyPress) and event.key() == Qt.Key_Escape \
                and self.recording.busy() and QApplication.activePopupWidget() is None \
                and QApplication.activeModalWidget() is None:
            event.accept()
            if event.type() == QEvent.KeyPress:
                self.reject()
            return True
        return super().eventFilter(watched, event)

    def _look(self):
        self._unseen = 0 if self.recording.busy() or self.isVisible() else self._unseen + 1
        if self._unseen >= 3:
            # Its section folded, another cue selected, another panel shown: no camera on unseen.
            # (Not at once: a section built again is out of sight for a moment.)
            self.shut()
            return
        self._show_time()

    def _cameras(self, found):
        combo = self.camera_block.combobox
        combo.clear()
        for camera in found:
            combo.addItem(camera['name'], camera['id'])
        if not found:
            self._failed('camera_missing', '')
            QTimer.singleShot(2000, self._start_camera)     # it may be connected now
            return
        index = combo.findData(config()['camera'])
        combo.setCurrentIndex(max(0, index))
        config()['camera'] = combo.currentData()
        self._message = ''
        self.recording.open()

    def _pick(self, key, block):
        if config()[key] == block.combobox.currentData() and self.recording.live:
            return
        config()[key] = block.combobox.currentData()
        self._message, self._image = '', None
        self.recording.open()

    # -- shown --------------------------------------------------------------
    def _show(self):
        state = self.recording.state
        for widget in (self.camera_block, self.size_block, self.countdown, self.run_up):
            widget.setEnabled(state == IDLE)
        from subtitld.modules import recorder
        self.voice.setEnabled(state == IDLE and recorder.input_available())
        self.accept_button.setText(_('camera.stop') if state in (COUNTDOWN, PLAYING, RECORDING)
                                   else _('camera.record'))
        self.accept_button.setEnabled(state in (COUNTDOWN, PLAYING, RECORDING)
                                      or (state == IDLE and self.recording.live))
        self.reject_button.setText(_('camera.discard') if state != IDLE else _('title_bar.close'))
        self.overlay.show_state(self.recording)
        self._show_time()

    def _from(self):
        """Where a recording would start: the playhead; right after a try, where that one did."""
        now = float(session.SUBTITLE.position or 0)
        if self.start is not None and self._start_shown is not None and abs(now - self._start_shown) < 0.02:
            return self.start
        return now

    def _show_time(self):
        state = self.recording.state
        if state == RECORDING:
            text = _('camera.recording') + '  ' + clock_text(self.recording.elapsed())
        elif state in (COUNTDOWN, PLAYING):
            text = _('camera.starts_in').format(seconds=self.recording.left)
        elif state == SAVING:
            text = _('camera.saving')
        elif self._image is None:
            text = self._message or _('camera.starting')
        else:
            text = _('camera.starts_at').format(time=clock_text(self._from()))
            if self._message:
                text = self._message + ' ' + text
        if self.status.text() != text:
            self.status.setText(text)

    def _show_picture(self, jpeg):
        image = QImage.fromData(jpeg)
        if image.isNull():
            return
        if config()['mirror']:
            image = image.flipped(Qt.Horizontal) if hasattr(image, 'flipped') else image.mirrored(True, False)
        self._image = image
        self._repaint_video()

    def _failed(self, code, message):
        words = {'camera_missing': 'camera.error_missing', 'camera_busy': 'camera.error_busy',
                 'camera_denied': 'camera.error_denied'}.get(code)
        self._message = _(words) if words else _('camera.error') + ' ' + message
        self._image = None
        self._show()
        self._repaint_video()

    # -- on the video -------------------------------------------------------
    def _repaint_video(self):
        item = getattr(self.main.preview_panel_player, '_graphics_video_item', None)
        if item is not None:
            item.update()

    def live_place(self, video_rect):
        """(rect, the point it turns about, turn, opacity) of the live picture over the video painted at
        `video_rect`: where the recording is laid (`put_recording`), its
        region as it is dragged too. None when it is not shown: no picture
        yet, or the last try is being played."""
        if self._shut or self._image is None:
            return None
        player = self.main.preview_panel_player
        cue = cue_ids.find(session.SUBTITLE.segments, self.cue_id) if self.cue_id else None
        if not self.recording.busy() and self.uid and not player.is_paused():
            return None
        rect, turn, opacity = None, 0.0, 1.0
        if cue is not None:
            into = float(session.SUBTITLE.position or 0) - float(cue.get('start') or 0)
            editor = getattr(player, '_region_editor', None)
            if editor is not None and editor.drag is not None and editor.drag['layer'] is cue:
                rect = editor.drag['rect']
            region = video_layer_place.region_at(cue, into) if video_layer_place.animates(cue) \
                else cue_kinds.clean_region(cue.get('region'))
            if rect is None and region:
                rect = video_layer_region.to_rect(region, video_rect)
            turn, opacity = video_layer_place.rotation_at(cue, into), video_layer_place.opacity_at(cue, into)
        if rect is None and (cue is None or not video_layer_chain.effects_of(cue)):
            corner = corner_region(self._image.width(), self._image.height(), video_rect.width(), video_rect.height())
            rect = video_layer_region.to_rect(corner, video_rect) if corner else None
        if rect is None:
            rect = video_rect
        fitted = video_layer_builtin.fitted(self._image.width(), self._image.height(), rect.getRect())
        return QRectF(*fitted), rect.center(), turn, opacity

    def paint_live(self, painter, video_rect):
        """What the camera sees, on the video painted at `video_rect`."""
        place = self.live_place(video_rect)
        if place is None:
            return
        rect, centre, turn, opacity = place
        painter.save()
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.setClipRect(video_rect)
        painter.setOpacity(opacity)
        painter.translate(centre)
        painter.rotate(turn)
        painter.translate(-centre)
        painter.drawImage(rect, self._image)
        painter.restore()

    # -- done ---------------------------------------------------------------
    def accept(self):
        if self.recording.busy():
            self.recording.end()
            return
        self._message = ''
        self.start = self._from()
        self.recording.begin(self.start)

    def reject(self):
        """Discard, or Esc: throw the recording away; with none, close."""
        if self.recording.busy():
            self.recording.drop()
            self._start_shown = self.start
            return
        self.shut()

    def shut(self):
        """Done with: a recording under way thrown away, the camera let go."""
        if self._shut:
            return
        self._shut = True
        if self.main.preview_panel_player._live_camera is self:
            self.main.preview_panel_player._live_camera = None
        self._repaint_video()
        QApplication.instance().removeEventFilter(self)
        self._clock.stop()
        self.camera.cameras_found.disconnect(self._cameras)
        self.recording.close()
        self.overlay.hide()
        self.overlay.deleteLater()
        self.hide()
        self.closed.emit()
        self.deleteLater()

    def _made(self, take, start, voice):
        try:
            cue, self.uid = put_recording(self.main, self.cue_id, self.uid, take, start, voice,
                                          self.recording.last_voice)
        except ValueError as why:
            self._message = _('camera.error') + ' ' + str(why)
            self._show()
            return
        self.cue_id = cue.get('id') or ''
        self.recording.last_voice = voice
        # Another try starts where this one did, unless the playhead is moved.
        self.main.preview_panel_player.seek(start)
        self._start_shown = start
        self._message = _('camera.added')
        from subtitld.interface import left_panel, timeline
        if not cue_kinds.shown(cue_kinds.VIDEO):
            cue_kinds.set_shown(cue_kinds.VIDEO, True)
            self.main.timeline_show_videos_button.setChecked(True)
        self.main.timeline_widget._apply_geometry()
        left_panel.update(self.main)
        timeline.update(self.main)
        self.main.timeline_widget.update()
        self._show()


def clock_text(seconds):
    minutes, seconds = divmod(max(0.0, float(seconds)), 60)
    hours, minutes = divmod(int(minutes), 60)
    return (f'{hours}:' if hours else '') + f'{minutes:02d}:{seconds:04.1f}'


def open_for(widget, cue, uid=''):
    """The controls for the video layer `cue` (its Video `uid`), for its pile
    to show; None without the add-on, how to get it said."""
    from subtitld.interface import keyframe_widgets
    window = keyframe_widgets.main_window(widget)
    if window is None or not isinstance(cue, dict):
        return None
    camera = provider()
    if camera is None:
        dialog = utils.SimpleDialog(window, title=_('camera.title'))
        dialog.content.layout().addWidget(QLabel(_('camera.no_addon')))
        dialog.reject_button.hide()
        dialog.exec()
        return None
    cue_ids.ensure_ids(session.SUBTITLE.segments)
    return CameraPanel(window, camera, cue.get('id') or '', uid, widget)


def let_go(window):
    """The project or Subtitld closes: a recording under way thrown away, the camera off."""
    panel = getattr(window, 'left_panel_subtitleslist_video_layer_panel', None)
    if panel is not None and panel.pile.camera is not None:
        panel.pile.camera.shut()
