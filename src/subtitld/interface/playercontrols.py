import logging
import os
import shutil
import time
from bisect import bisect
import subprocess

import shiboken6
from PySide6.QtWidgets import QApplication, QPushButton, QLabel, QDoubleSpinBox, QSlider, QSpinBox, QComboBox, QWidget, QStylePainter, QStyleOptionTab, QStyle, QTabBar, QColorDialog, QHBoxLayout, QSizePolicy, QVBoxLayout, QLayout, QGraphicsOpacityEffect, QMenu, QMessageBox
from PySide6.QtCore import QPropertyAnimation, QEasingCurve, Qt, QRect, QPoint, QThread, QSize, Signal, QEvent, QTimer, QObject, QMimeData
from PySide6.QtGui import QPainter, QColor

# Follow-mode scrolls repaint the viewport, so ignore drift smaller than this
# rather than scrolling on every tick.
_FOLLOW_DEADBAND_PX = 2


class EnterAbsorbingDoubleSpinBox(QDoubleSpinBox):
    """QDoubleSpinBox that fully consumes Return/Enter so neither global
    shortcuts nor the parent widget (e.g. a QPushButton container) reacts."""
    def event(self, ev):
        if ev.type() == QEvent.ShortcutOverride and ev.key() in (Qt.Key_Return, Qt.Key_Enter):
            ev.accept()
            return True
        return super().event(ev)

    def keyPressEvent(self, ev):
        if ev.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.interpretText()
            self.editingFinished.emit()
            ev.accept()
            return
        super().keyPressEvent(ev)

import subtitld.modules.timecode as timecode
from subtitld.interface import theme
from subtitld.interface import timeline, left_panel, player_widgets, subtitle_text_editor
from subtitld.interface import timeline_shapes
from subtitld.interface.translation import _

from subtitld.modules import cue_clipboard
from subtitld.modules import cue_kinds
from subtitld.modules import subtitles
from subtitld.modules import title_themes
from subtitld.modules import config
from subtitld.modules import session
from subtitld.modules import utils
from subtitld.modules import history
from subtitld.modules import markup
from subtitld.modules.segment import text_of
from subtitld.modules.shortcuts import shortcut

log = logging.getLogger(__name__)

# The step units as the settings store them (CONFIG['timeline']['step_unit']),
# held as the step unit items' data; their labels are set in translate().
STEPS_LIST = ['Frames', 'Seconds']


def _attach_collapsible(button, *children):
    """Bind `children` to `button` so they can be hidden together when the
    button is unchecked. The button also gets an `expanded` Qt property that
    QSS reads to swap the wide-form padding for icon-only padding, so the
    button visually shrinks when its controls hide."""
    button._collapsible_children = list(children)


def _set_collapsed(button, collapsed, animate=True):
    children = getattr(button, '_collapsible_children', None)
    if children is None:
        return
    button.setProperty('expanded', not collapsed)
    button.style().unpolish(button)
    button.style().polish(button)
    for child in children:
        child.setVisible(not collapsed)
    button.adjustSize()


class _ShotChangesGridButton(QPushButton):
    """The grid's shot changes button, which also shows how far the search for the
    video's cuts has got (`modules.shot_changes`): a bar along its
    bottom edge, and the percentage in its tooltip. The cuts take a while on
    a long video, and until then the shot changes grid has nothing to draw."""

    # The icon's own colour.
    BAR_COLOR = QColor('#b8cee0')

    def __init__(self, parent=None):
        super().__init__(parent)
        self.progress = None    # 0-1 while the cuts are being found

    def set_progress(self, progress):
        self.progress = progress
        if progress is None:
            self.setToolTip(_('playercontrols.grid_shot_changes'))
        else:
            self.setToolTip(_('playercontrols.grid_shot_changes_finding').format(percent=int(progress * 100)))
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.progress is None:
            return
        painter = QPainter(self)
        track = theme.color(QColor(self.BAR_COLOR))
        track.setAlpha(60)
        painter.fillRect(0, self.height() - 2, self.width(), 2, track)
        painter.fillRect(0, self.height() - 2, round(self.width() * self.progress), 2, theme.color(self.BAR_COLOR))


class _SplitterHandleButton(QPushButton):
    """Acts as the visible drag handle for the main vertical splitter. The
    splitter's own handle is hidden (handleWidth=0); this button replaces it
    and lives at the top-right of the playercontrols panel, slightly
    overlapping the panel's top edge so it visually sits *on* the seam.
    Parented to the top-level window (not the panel) so it isn't clipped by
    the panel's boundary."""

    def __init__(self, splitter, on_drag=None, parent=None):
        super().__init__(parent)
        self._splitter = splitter
        self._on_drag = on_drag
        self._drag_origin_y = None
        self._origin_sizes = None
        self.setObjectName('playercontrols_top_handle')
        self.setCursor(Qt.SizeVerCursor)
        self.setFixedSize(16, 7)
        self.setFocusPolicy(Qt.NoFocus)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag_origin_y = event.globalPosition().y()
            self._origin_sizes = list(self._splitter.sizes())
            # QAbstractButton tracks the pressed state via isDown(); set it
            # explicitly so QSS :pressed selectors apply during the drag.
            self.setDown(True)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_origin_y is not None and self._origin_sizes and len(self._origin_sizes) >= 2:
            delta = event.globalPosition().y() - self._drag_origin_y
            sizes = list(self._origin_sizes)
            sizes[0] = max(0, int(sizes[0] + delta))
            sizes[-1] = max(0, int(sizes[-1] - delta))
            self._splitter.setSizes(sizes)
            if self._on_drag is not None:
                self._on_drag()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_origin_y = None
        self._origin_sizes = None
        self.setDown(False)
        super().mouseReleaseEvent(event)


class _ChildResizeWatcher(QObject):
    """Calls a callback whenever the watched widget resizes. Used to keep the
    floating splitter-handle button glued to the right edge of the panel."""

    def __init__(self, callback, parent=None):
        super().__init__(parent)
        self._cb = callback

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Resize, QEvent.Show, QEvent.Move):
            self._cb()
        return False



class _OriginalDecodeThread(QThread):
    """Decodes the source media to a 48 kHz FLAC sidecar at
    `<cache>/audioseparation/<hash>_original.flac`, mono or stereo as the
    source is, more channels mixed down to stereo. Used as the playback
    track until vocals/background separation finishes — and as the
    fallback audio source for ASR/clone-ref when separation hasn't been
    requested yet. Cheap (a straight ffmpeg copy/decode), so we always
    do this regardless of which separator provider is active."""

    decoded = Signal(str)
    error = Signal(str)

    def __init__(self, filename: str, output_path: str, parent=None):
        super().__init__(parent)
        self.filename = filename
        self.output_path = output_path

    def run(self):
        if not os.path.exists(self.output_path):
            cmd = [
                session.FFMPEG_EXECUTABLE,
                "-hide_banner", "-loglevel", "error",
                "-i", self.filename,
                "-vn",
                # The sound engine plays mono and stereo: a 5.1 film's six
                # channels stopped its mixer, and the sound with it, seconds
                # into playback (issue #59). ffmpeg picks the closer of the two.
                "-af", "aformat=channel_layouts=mono|stereo",
                "-ar", '48000', '-y',
                self.output_path,
            ]
            try:
                subprocess.run(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    startupinfo=session.STARTUPINFO,
                )
            except Exception as exc:  # noqa: BLE001
                self.error.emit(str(exc))
                return
        if os.path.exists(self.output_path):
            self.decoded.emit(self.output_path)
        else:
            self.error.emit('original decode produced no output')


class MusicAudioExtractorThread(QObject):
    """Player-controls helper that emits `original` (the 48 kHz mono
    decode of the source, used for playback) and `response` (vocals +
    background paths for the music/voice slider) signals.

    Historically this was a `QThread` doing the ffmpeg work inline; now
    it's a controller that:

      1. Spawns a small worker thread for the cheap original-decode step
         (always ffmpeg — independent of which separator is active).
      2. Looks up the active `AudioSeparatorProvider` via the addon
         manager and dispatches the vocals/background split to it.

    The user picks the separator provider via the global-options panel
    (`session.CONFIG['audio_separation']['engine']`); when none is
    configured, falls back to the first available provider, which is
    always the built-in `ffmpeg-separator`.
    """

    response = Signal(dict)
    original = Signal(str)
    error = Signal(str)
    # How far the separator has got (0..1) with a video just opened; separator_name names it.
    progress = Signal(float)
    # separate_with(): the stems, still in the run's own folder; its progress (0..1); its failure.
    run_stems_ready = Signal(dict)
    run_progress = Signal(float)
    run_error = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.filename = None
        self._decode_thread: _OriginalDecodeThread | None = None
        self._active_provider = None
        self._connected_provider = None
        self.separator_name = ''
        self._run = None              # the separate_with() in flight: {'provider', 'dir'}

    def start(self):
        if not self.filename:
            return

        filename_hash = utils.get_cache_key(self.filename)
        original_filepath = os.path.join(
            session.PATH_SUBTITLD_DATA_AUDIOSEPARATION,
            f'{filename_hash}_original.flac',
        )
        vocals_filepath = os.path.join(
            session.PATH_SUBTITLD_DATA_AUDIOSEPARATION,
            f'{filename_hash}_vocals.flac',
        )
        background_filepath = os.path.join(
            session.PATH_SUBTITLD_DATA_AUDIOSEPARATION,
            f'{filename_hash}_background.flac',
        )

        # Fast path: all three cache files already exist on disk. This
        # is the normal case when reopening a USFX that bundles its
        # `assets/audio/{original,vocals,background}.flac` (the USFX
        # background extractor copies them to the cache during load) —
        # or when reopening any project whose separation has run before.
        # Without this short-circuit, every project open would re-run
        # ffmpeg decode + provider separation even though the answer is
        # already cached, wasting seconds-to-minutes of CPU.
        if (os.path.exists(original_filepath)
                and os.path.exists(vocals_filepath)
                and os.path.exists(background_filepath)):
            # Match the signal order of the slow path: `original` first
            # (sets up the original playback track), then `response`
            # (sets up the background/vocals tracks).
            self.original.emit(original_filepath)
            self.response.emit({
                'original': original_filepath,
                'vocals': vocals_filepath,
                'background': background_filepath,
            })
            return

        # Step 1: original decode. Always ffmpeg, on a worker thread so
        # the UI stays responsive while we wait. When done, emit
        # `original` and kick off step 2.
        thread = _OriginalDecodeThread(self.filename, original_filepath, parent=self)
        thread.decoded.connect(self._on_original_decoded)
        thread.error.connect(self.error)
        self._decode_thread = thread
        thread.start()

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------
    def _on_original_decoded(self, original_path: str) -> None:
        self.original.emit(original_path)

        # Step 2: dispatch separation to the active provider.
        # Imported lazily so the module-level import graph stays tight
        # (this file already imports a lot of Qt/UI machinery).
        from subtitld.modules import addons
        from subtitld.modules.addons import registry
        from subtitld.modules.addons.provider import TASK_AUDIO_SEPARATE

        manager = addons.get_manager()
        configured_id = registry.default_for_task(TASK_AUDIO_SEPARATE)
        provider = None
        if configured_id:
            candidate = manager.get(configured_id)
            if candidate is not None and TASK_AUDIO_SEPARATE in candidate.tasks:
                provider = candidate
        if provider is None:
            provider = manager.default_for_task(TASK_AUDIO_SEPARATE)
        if provider is None:
            self.error.emit('no audio separator provider available')
            return

        # Disconnect any previous wiring so we don't double-fire when
        # the user runs separation a second time on a new file.
        self._disconnect_provider()
        provider.separation_ready.connect(self._on_separation_ready)
        provider.separation_error.connect(self._on_separation_error)
        provider.progress.connect(self._on_progress)
        self._connected_provider = provider
        self.separator_name = provider.display_name
        self.progress.emit(0.0)

        provider.separate(
            self.filename,
            str(session.PATH_SUBTITLD_DATA_AUDIOSEPARATION),
            options=registry.options_for(provider.id) or None,
        )

    def _on_separation_ready(self, input_path: str, vocals_path: str, background_path: str) -> None:
        # Filter — providers are app-singletons, this slot fires for
        # every separation finish. Drop anything that isn't ours.
        if input_path and self.filename and os.path.abspath(input_path) != os.path.abspath(self.filename):
            return
        default_volume = 0.5
        try:
            default_volume = float(session.CONFIG.get('videoplayer', {}).get('music_voice_separation_volume', 0.5))
        except (TypeError, ValueError):
            default_volume = 0.5
        self.response.emit({
            'vocals': vocals_path,
            'background': background_path,
            'volume': default_volume,
        })
        self._disconnect_provider()

    def _on_separation_error(self, input_path: str, message: str) -> None:
        if input_path and self.filename and os.path.abspath(input_path) != os.path.abspath(self.filename):
            return
        self.error.emit(message)
        self._disconnect_provider()

    def _on_progress(self, value: float, _message: str) -> None:
        self.progress.emit(value)

    def stop(self) -> None:
        """The project was closed: what is still being decoded or separated
        for its video says nothing more. A separator already at work finishes
        into the cache, where the video finds it when it is opened again."""
        self.filename = None
        thread, self._decode_thread = self._decode_thread, None
        if thread is not None:
            try:
                thread.decoded.disconnect(self._on_original_decoded)
            except (TypeError, RuntimeError):
                pass
        self._disconnect_provider()
        if self._run is not None:
            self._end_run()

    def _disconnect_provider(self) -> None:
        provider = self._connected_provider
        if provider is None:
            return
        try:
            provider.separation_ready.disconnect(self._on_separation_ready)
        except (TypeError, RuntimeError):
            pass
        for signal, slot in ((provider.separation_error, self._on_separation_error),
                             (provider.progress, self._on_progress)):
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        self._connected_provider = None

    # ------------------------------------------------------------------
    # Separating the open video again with a separator picked for it
    # ------------------------------------------------------------------
    @property
    def running(self) -> bool:
        return self._run is not None

    def _stem_path(self, kind: str) -> str:
        return os.path.join(session.PATH_SUBTITLD_DATA_AUDIOSEPARATION,
                            f'{utils.get_cache_key(self.filename)}_{kind}.flac')

    def separate_with(self, provider) -> None:
        """Separate `self.filename` again with `provider`, whatever the default
        separator is. The providers hand back stems already in their output
        folder, so this run gets an empty folder of its own; `run_stems_ready`
        brings the stems from there, and `install_stems` moves them into the
        cache once the player has let go of the old ones."""
        if self._run is not None or not self.filename:
            return
        run_dir = os.path.join(session.PATH_SUBTITLD_DATA_AUDIOSEPARATION,
                               f'{utils.get_cache_key(self.filename)}_run')
        shutil.rmtree(run_dir, ignore_errors=True)
        os.makedirs(run_dir, exist_ok=True)
        self._run = {'provider': provider, 'dir': run_dir}
        provider.separation_ready.connect(self._on_run_ready)
        provider.separation_error.connect(self._on_run_error)
        provider.progress.connect(self._on_run_progress)
        from subtitld.modules.addons import registry
        provider.separate(self.filename, run_dir, options=registry.options_for(provider.id) or None)

    def install_stems(self, stems: dict) -> dict:
        """Move a run's stems into the cache, over the ones there, and give
        back their paths there."""
        paths = {}
        for kind in ('vocals', 'background'):
            paths[kind] = self._stem_path(kind)
            os.replace(stems[kind], paths[kind])
        shutil.rmtree(stems['dir'], ignore_errors=True)
        return paths

    def _run_is_for(self, input_path: str) -> bool:
        return self._run is not None and not (input_path and os.path.abspath(input_path) != os.path.abspath(self.filename))

    def _on_run_ready(self, input_path: str, vocals_path: str, background_path: str) -> None:
        if not self._run_is_for(input_path):
            return
        run = self._end_run()
        self.run_stems_ready.emit({'vocals': vocals_path, 'background': background_path,
                                   'provider': run['provider'].id, 'dir': run['dir']})

    def _on_run_error(self, input_path: str, message: str) -> None:
        if not self._run_is_for(input_path):
            return
        shutil.rmtree(self._end_run()['dir'], ignore_errors=True)
        self.run_error.emit(message)

    def _on_run_progress(self, value: float, _message: str) -> None:
        if self._run is not None:
            self.run_progress.emit(value)

    def _end_run(self) -> dict:
        run, self._run = self._run, None
        provider = run['provider']
        for signal, slot in ((provider.separation_ready, self._on_run_ready),
                             (provider.separation_error, self._on_run_error),
                             (provider.progress, self._on_run_progress)):
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        return run


class QLeftTabBar(QTabBar):
    def tabSizeHint(self, index):
        s = QTabBar.tabSizeHint(self, index)
        s.transpose()
        return s

    def paintEvent(self, event):
        painter = QStylePainter(self)
        opt = QStyleOptionTab()

        for i in range(self.count()):
            self.initStyleOption(opt, i)
            painter.drawControl(QStyle.CE_TabBarTabShape, opt)
            painter.save()

            s = opt.rect.size()
            s.transpose()
            r = QRect(QPoint(), s)
            r.moveCenter(opt.rect.center())
            opt.rect = r

            c = self.tabRect(i).center()
            painter.translate(c)
            painter.rotate(90)
            painter.translate(-c)
            painter.drawControl(QStyle.CE_TabBarTabLabel, opt)
            painter.restore()
        event.accept()

def load(self):
    """Function to load player control widgets"""
    self.playercontrols_widget = QWidget()
    self.playercontrols_widget.setObjectName('playercontrols_widget')
    self.playercontrols_widget.setLayout(QVBoxLayout())
    self.playercontrols_widget.layout().setContentsMargins(0, 0, 0, 0)
    self.playercontrols_widget.layout().setSpacing(0)
    # Preferred across: narrower than its rows' preferred width, they crop (player_widgets.CroppedRow).
    self.playercontrols_widget.setSizePolicy(QSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum))
    self.playercontrols_widget_animation = QPropertyAnimation(self.playercontrols_widget, b'minimumHeight')
    self.playercontrols_widget_animation.setEasingCurve(QEasingCurve.OutQuint)

    # Custom splitter handle: the main_vertical_splitter's own handle is
    # hidden (handleWidth=0 set in productionscreen.py). This button sits at
    # the top-right of the playercontrols panel, straddling the seam between
    # the two panes. Parented to the top-level window so the part above the
    # panel isn't clipped by the panel's boundary.
    def _handle_target_pos():
        panel = self.playercontrols_widget
        btn = self.playercontrols_handle_button
        anchor = panel.mapTo(self, QPoint(panel.width() - btn.width(), 0))
        return QPoint(anchor.x(), anchor.y() - 3)

    def _reposition_handle():
        btn = self.playercontrols_handle_button
        panel = self.playercontrols_widget
        if not panel.isVisible() or panel.width() == 0:
            btn.hide()
            return
        if self._handle_pending_show or self._handle_slidein_anim.state() == QPropertyAnimation.Running:
            # Don't override the slide-in trajectory mid-flight, and don't
            # show prematurely — the bottom_panel's slide-in is still going
            # or about to start.
            return
        if not btn.isVisible():
            return
        target = _handle_target_pos()
        btn.move(target)
        btn.raise_()

    def _slide_in_handle():
        btn = self.playercontrols_handle_button
        panel = self.playercontrols_widget
        if not panel.isVisible() or panel.width() == 0:
            return
        target = _handle_target_pos()
        start = QPoint(target.x() + 32, target.y())
        btn.move(start)
        btn.show()
        btn.raise_()
        anim = self._handle_slidein_anim
        anim.stop()
        anim.setStartValue(start)
        anim.setEndValue(target)
        anim.start()

    self.playercontrols_handle_button = _SplitterHandleButton(
        self.main_vertical_splitter, on_drag=_reposition_handle, parent=self
    )
    self.playercontrols_handle_button.hide()

    self._handle_slidein_anim = QPropertyAnimation(self.playercontrols_handle_button, b'pos', self)
    self._handle_slidein_anim.setDuration(450)
    self._handle_slidein_anim.setEasingCurve(QEasingCurve.OutQuint)

    self._handle_pending_show = False

    def _on_bottom_panel_anim_finished():
        if self._handle_pending_show:
            self._handle_pending_show = False
            _slide_in_handle()

    self.bottom_panel.animation.finished.connect(_on_bottom_panel_anim_finished)
    self._slide_in_handle = _slide_in_handle

    self._playercontrols_handle_watcher = _ChildResizeWatcher(_reposition_handle, self.playercontrols_widget)
    self.playercontrols_widget.installEventFilter(self._playercontrols_handle_watcher)
    self._main_window_handle_watcher = _ChildResizeWatcher(_reposition_handle, self)
    self.installEventFilter(self._main_window_handle_watcher)
    # self.playercontrols_widget_animation.finished.connect(lambda: self.playercontrols_widget.setMinimumHeight(0))

    self.playercontrols_widget_top_line = QWidget()
    self.playercontrols_widget_top_line.setObjectName('playercontrols_widget_top_line')
    self.playercontrols_widget_top_line.setLayout(QHBoxLayout())
    self.playercontrols_widget_top_line.layout().setContentsMargins(0, 0, 0, 0)
    self.playercontrols_widget_top_line.layout().setSpacing(0)
    # self.playercontrols_widget_top_line.setAttribute(Qt.WA_LayoutOnEntireRect)
    self.playercontrols_widget_top_line.setSizePolicy(QSizePolicy(QSizePolicy.Minimum, QSizePolicy.Maximum))

    self.playercontrols_widget_left_top_line = QWidget()
    self.playercontrols_widget_left_top_line.setObjectName('playercontrols_widget_left_top_line')
    # self.playercontrols_widget_left_top_line.setAttribute(Qt.WA_TranslucentBackground)
    self.playercontrols_widget_left_top_line.setSizePolicy(QSizePolicy(QSizePolicy.Minimum, QSizePolicy.Minimum))
    self.playercontrols_widget_left_top_line.setLayout(QHBoxLayout())
    self.playercontrols_widget_left_top_line.layout().setContentsMargins(0, 2, 0, 0)     # under the transport's 2px tabs
    self.playercontrols_widget_left_top_line.layout().setSpacing(8)
    self.playercontrols_widget_left_top_line.setAttribute(Qt.WA_LayoutOnEntireRect)

    self.playercontrols_widget_left_top_line.layout().addStretch()

    # The three groups of editing actions are painted strips (player_widgets.ActionStrip): one raised piece each,
    # whose keys are buttons. Send text draws its four icons as one timeline.
    self.send_text_buttons_container = player_widgets.ActionStrip('send_text_buttons_container', [
        ('send_text_to_last_subtitle_button', None, None),
        ('send_text_to_last_subtitle_and_slice_button', None, None),
        ('send_text_to_next_subtitle_and_slice_button', None, None),
        ('send_text_to_next_subtitle_button', None, None),
    ], picture=player_widgets.send_text_picture, nested=True)
    self.send_text_to_last_subtitle_button = self.send_text_buttons_container.key('send_text_to_last_subtitle_button')
    self.send_text_to_last_subtitle_button.clicked.connect(lambda: send_text_to_last_subtitle_button_clicked(self))
    self.send_text_to_last_subtitle_and_slice_button = self.send_text_buttons_container.key('send_text_to_last_subtitle_and_slice_button')
    self.send_text_to_last_subtitle_and_slice_button.clicked.connect(lambda: send_text_to_last_subtitle_and_slice_button_clicked(self))
    self.send_text_to_next_subtitle_and_slice_button = self.send_text_buttons_container.key('send_text_to_next_subtitle_and_slice_button')
    self.send_text_to_next_subtitle_and_slice_button.clicked.connect(lambda: send_text_to_next_subtitle_and_slice_button_clicked(self))
    self.send_text_to_next_subtitle_button = self.send_text_buttons_container.key('send_text_to_next_subtitle_button')
    self.send_text_to_next_subtitle_button.clicked.connect(lambda: send_text_to_next_subtitle_button_clicked(self))
    self.playercontrols_widget_left_top_line.layout().addWidget(self.send_text_buttons_container, 0, Qt.AlignTop)

    self.merge_slice_frame = player_widgets.ActionStrip('merge_slice_frame', [
        ('merge_back_selected_subtitle_button', 'merge_back_selected_subtitle_icon.svg', 'left'),
        ('slice_selected_subtitle_button', 'slice_selected_subtitle_icon.svg', None),
        ('merge_next_selected_subtitle_button', 'merge_next_selected_subtitle_icon.svg', 'right'),
    ])
    self.merge_back_selected_subtitle_button = self.merge_slice_frame.key('merge_back_selected_subtitle_button')
    self.merge_back_selected_subtitle_button.clicked.connect(lambda: merge_back_selected_subtitle_button_clicked(self))
    self.slice_selected_subtitle_button = self.merge_slice_frame.key('slice_selected_subtitle_button')
    self.slice_selected_subtitle_button.setCheckable(True)
    self.slice_selected_subtitle_button.clicked.connect(lambda: slice_selected_subtitle_button_clicked(self))
    self.merge_next_selected_subtitle_button = self.merge_slice_frame.key('merge_next_selected_subtitle_button')
    self.merge_next_selected_subtitle_button.clicked.connect(lambda: merge_next_selected_subtitle_button_clicked(self))
    self.playercontrols_widget_left_top_line.layout().addWidget(self.merge_slice_frame, 0, Qt.AlignTop)

    # Icons that meet a neighbour's subtitle block are stretched on that side so the blocks run on; the two that
    # meet at a playhead line keep the gap.
    self.start_end_moving_frame = player_widgets.ActionStrip('start_end_moving_frame', [
        ('last_end_to_current_position_button', 'last_end_to_current_position_icon.svg', 'left'),
        ('last_start_to_current_position_button', 'last_start_to_current_position_icon.svg', 'right'),
        ('last_start_last_end_to_current_position_button', 'last_start_last_end_to_current_position_button.svg', 'right'),
        ('next_start_next_end_to_current_position_button', 'next_start_next_end_to_current_position_button.svg', 'left'),
        ('next_end_to_current_position_button', 'next_end_to_current_position_icon.svg', 'left'),
        ('next_start_to_current_position_button', 'next_start_to_current_position_icon.svg', 'right'),
    ])
    for name, handler in (('last_end_to_current_position_button', last_end_to_current_position_button_clicked),
                          ('last_start_to_current_position_button', last_start_to_current_position_button_clicked),
                          ('last_start_last_end_to_current_position_button', last_start_last_end_to_current_position_button_clicked),
                          ('next_start_next_end_to_current_position_button', next_start_next_end_to_current_position_button_clicked),
                          ('next_end_to_current_position_button', next_end_to_current_position_button_clicked),
                          ('next_start_to_current_position_button', next_start_to_current_position_button_clicked)):
        key = self.start_end_moving_frame.key(name)
        key.clicked.connect(lambda _checked=False, handler=handler: handler(self))
        setattr(self, name, key)
    self.playercontrols_widget_left_top_line.layout().addWidget(self.start_end_moving_frame, 0, Qt.AlignTop)

    # The music ↔ voice balance is one painted piece; the music and voice icons at its ends are keys that nudge it.
    self.music_voice_separation_box = player_widgets.BalanceSlider('music_voice_separation_box')
    self.music_voice_separation_slider = self.music_voice_separation_box
    self.music_voice_separation_slider.valueChanged.connect(lambda: music_voice_separation_slider_changed(self))
    self.music_voice_separation_music_icon = self.music_voice_separation_box.music_key
    self.music_voice_separation_music_icon.clicked.connect(lambda: music_voice_separation_music_icon_clicked(self))
    self.music_voice_separation_voice_icon = self.music_voice_separation_box.voice_key
    self.music_voice_separation_voice_icon.clicked.connect(lambda: music_voice_separation_voice_icon_clicked(self))

    def music_voice_separation_thread_finished(response):
        pending_volume = session.VIDEO.pop('music_voice_separation_volume_pending', None)
        if pending_volume is not None:
            try:
                response['volume'] = float(pending_volume)
            except (TypeError, ValueError):
                pass
        session.VIDEO['music_voice_separation'] = response
        self.preview_panel_player._audio_device.original_track.enabled = False
        music_voice_separation_drop_tracks(self)   # a separation run again replaces the tracks of the last

        background_source = self.preview_panel_player._audio_device.load_audio(session.VIDEO['music_voice_separation']['background'])
        background_clip = self.preview_panel_player._audio_device.load_clip(background_source)
        self.preview_panel_player._audio_device.background_sound = self.preview_panel_player._audio_device.generate_track()
        self.preview_panel_player._audio_device.background_sound.add_clip(background_clip)
        self.preview_panel_player._audio_device.add_track(self.preview_panel_player._audio_device.background_sound)

        vocals_source = self.preview_panel_player._audio_device.load_audio(session.VIDEO['music_voice_separation']['vocals'])
        vocals_clip = self.preview_panel_player._audio_device.load_clip(vocals_source)
        self.preview_panel_player._audio_device.vocals_sound = self.preview_panel_player._audio_device.generate_track()
        self.preview_panel_player._audio_device.vocals_sound.add_clip(vocals_clip)
        self.preview_panel_player._audio_device.add_track(self.preview_panel_player._audio_device.vocals_sound)

        # Background/vocals tracks now exist — (re)apply any background/voice
        # audio effects to them.
        try:
            self.preview_panel_player._audio_device.apply_effects()
        except Exception:
            pass

        music_voice_separation_box_update(self)

        # Re-run the timeline's onset detector now that the vocals
        # track exists — it picks up far more plosives on vocals-only
        # audio than on the full mix. Idempotent: if a vocals-onset
        # cache from a prior session is already loaded, this just
        # re-reads it.
        try:
            self.timeline_widget.on_vocals_separation_ready()
        except Exception:
            pass

    def music_voice_separation_thread_original_extracted(response):
        audio_source = self.preview_panel_player._audio_device.load_audio(response)
        clip = self.preview_panel_player._audio_device.load_clip(audio_source)
        self.preview_panel_player._audio_device.original_track = self.preview_panel_player._audio_device.generate_track()
        self.preview_panel_player._audio_device.original_track.add_clip(clip)
        self.preview_panel_player._audio_device.add_track(self.preview_panel_player._audio_device.original_track)
        self.preview_panel_player.hand_sound_to_engine()

    self.music_voice_separation_thread = MusicAudioExtractorThread(parent=self)
    self.music_voice_separation_thread.response.connect(lambda response: music_voice_separation_thread_finished(response))
    self.music_voice_separation_thread.response.connect(lambda _response: music_voice_separation_run_ended(self))
    self.music_voice_separation_thread.error.connect(lambda _message: music_voice_separation_run_ended(self))
    self.music_voice_separation_thread.progress.connect(lambda value: music_voice_separation_opening_progress(self, value))
    self.music_voice_separation_thread.original.connect(lambda response: music_voice_separation_thread_original_extracted(response))   

    def music_voice_separation_run_stems_ready(stems):
        # The player lets go of the old stems before the new ones take their place in the cache.
        music_voice_separation_drop_tracks(self)
        try:
            response = self.music_voice_separation_thread.install_stems(stems)
        except OSError as exc:
            shutil.rmtree(stems['dir'], ignore_errors=True)
            music_voice_separation_run_error(self, str(exc))
            response = dict(session.VIDEO.get('music_voice_separation') or {})
            if not response.get('vocals'):
                return
        else:
            response['provider'] = stems['provider']
            # The onsets found in the old vocals are found again in the new.
            onsets_cache = self.timeline_widget._background_onsets_cache_path(source='vocals')
            if onsets_cache and os.path.exists(onsets_cache):
                os.remove(onsets_cache)
        response['volume'] = (session.VIDEO.get('music_voice_separation') or {}).get('volume', .5)
        music_voice_separation_thread_finished(response)
        music_voice_separation_run_ended(self)
        music_voice_separation_slider_changed(self)   # the new tracks take the balance as it is

    self.music_voice_separation_thread.run_stems_ready.connect(music_voice_separation_run_stems_ready)
    self.music_voice_separation_thread.run_progress.connect(lambda value: music_voice_separation_run_progress(self, value))
    self.music_voice_separation_thread.run_error.connect(lambda message: music_voice_separation_run_error(self, message))
    self.music_voice_separation_box.menu_requested.connect(lambda pos: music_voice_separation_menu(self, pos))

    self.playercontrols_widget_left_top_line.layout().addWidget(self.music_voice_separation_box, 0, Qt.AlignTop)

    self.change_playback_speed = player_widgets.SlantFrameButton('right', 'playback_speed.svg')
    self.change_playback_speed.setObjectName('change_playback_speed')
    self.change_playback_speed.setCheckable(True)
    self.change_playback_speed.setLayout(QHBoxLayout())
    self.change_playback_speed.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed))
    self.change_playback_speed.setIconSize(QSize(22, 22))
    self.change_playback_speed.layout().setContentsMargins(16, 8, 30, 8)      # the joined strip: 26px, centred in the 42px frame
    self.change_playback_speed.layout().setSpacing(0)
    self.change_playback_speed.clicked.connect(lambda: change_playback_speed_clicked(self))

    self.change_playback_speed_decrease = QPushButton()
    self.change_playback_speed_decrease.setObjectName('change_playback_speed_decrease')
    self.change_playback_speed_decrease.setIcon(theme.icon('playback_speed_decrease.svg'))
    self.change_playback_speed_decrease.setIconSize(QSize(10, 10))
    self.change_playback_speed_decrease.setFixedSize(24, 26)
    self.change_playback_speed_decrease.clicked.connect(lambda: change_playback_speed_decrease_clicked(self))
    self.change_playback_speed_decrease.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.change_playback_speed.layout().addWidget(self.change_playback_speed_decrease)

    self.change_playback_speed_slider = QSlider(Qt.Horizontal)
    self.change_playback_speed_slider.setMinimum(5)
    self.change_playback_speed_slider.setMaximum(300)
    self.change_playback_speed_slider.setPageStep(10)
    self.change_playback_speed_slider.setFixedSize(72, 26)
    self.change_playback_speed_slider.setValue(int(session.CONFIG.get('playback_speed', 1) * 100))
    self.change_playback_speed_slider.sliderReleased.connect(lambda: change_playback_speed_slider(self))
    self.change_playback_speed_slider.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.change_playback_speed.layout().addWidget(self.change_playback_speed_slider)

    self.change_playback_speed_increase = QPushButton()
    self.change_playback_speed_increase.setObjectName('change_playback_speed_increase')
    self.change_playback_speed_increase.setIcon(theme.icon('playback_speed_increase.svg'))
    self.change_playback_speed_increase.setIconSize(QSize(10, 10))
    self.change_playback_speed_increase.setFixedSize(24, 26)
    self.change_playback_speed_increase.clicked.connect(lambda: change_playback_speed_increase_clicked(self))
    self.change_playback_speed_increase.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.change_playback_speed.layout().addWidget(self.change_playback_speed_increase)

    self.change_playback_speed_label = QLabel()
    self.change_playback_speed_label.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.change_playback_speed_label.setObjectName('change_playback_speed_label')
    self.change_playback_speed_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    self.change_playback_speed_label.setFixedWidth(46)       # fits the widest value, '0.05×'
    self.change_playback_speed.layout().addWidget(self.change_playback_speed_label)
    self.change_playback_speed.layout().addStretch()         # the frame's spare width goes after the value, not between the keys

    _attach_collapsible(self.change_playback_speed,
                        self.change_playback_speed_decrease,
                        self.change_playback_speed_slider,
                        self.change_playback_speed_increase,
                        self.change_playback_speed_label)

    self.playercontrols_widget_left_top_line.layout().addWidget(self.change_playback_speed, 1, Qt.AlignTop)

    self.playercontrols_widget_top_line.layout().addWidget(self.playercontrols_widget_left_top_line, 1)

    # The transport is one painted piece (player_widgets.Transport): play from the beginning, play/pause with the
    # ▶|▶ group, and record with its mode key. Its parts are buttons, so the handlers below are unchanged.
    self.playercontrols_widget_center_top_line = player_widgets.Transport('playercontrols_widget_center_top_line')
    transport = self.playercontrols_widget_center_top_line
    self.playercontrols_play_from_beginning_button = transport.begin_key
    self.playercontrols_play_from_beginning_button.clicked.connect(lambda: playercontrols_play_from_beginning_button_clicked(self))
    self.playercontrols_playpause_button = transport.play_key
    self.playercontrols_playpause_button.clicked.connect(lambda: playercontrols_playpause_button_clicked(self))
    self.playercontrols_play_from_last_start_button = transport.last_key
    self.playercontrols_play_from_last_start_button.clicked.connect(lambda: playercontrols_play_from_last_start_button_clicked(self))
    self.playercontrols_play_from_next_start_button = transport.next_key
    self.playercontrols_play_from_next_start_button.clicked.connect(lambda: playercontrols_play_from_next_start_button_clicked(self))
    self.playercontrols_record_button = transport.record_key
    self.playercontrols_record_button.setToolTip(_('record_button.tooltip'))
    self.playercontrols_record_button.clicked.connect(lambda: playercontrols_record_button_clicked(self))
    # Transcript or audio: one key that switches between the two.
    self.playercontrols_record_mode_button = transport.mode_key
    self.playercontrols_record_mode_button.clicked.connect(lambda: playercontrols_record_mode_button_clicked(self))

    # Record-mode controller (recording is tied to playback; see
    # record_controls.RecordController). Reflect persisted arm/mode state.
    from subtitld.interface.record_controls import RecordController
    self.record_controller = RecordController(self)
    self.playercontrols_record_button.setChecked(self.record_controller.armed)

    # Pulse while the record button is armed ("hot"), so it's clearly live.
    # Driven by _update_record_pulse from _update_record_mode_buttons.
    #
    # This deliberately does NOT use QGraphicsOpacityEffect. The record button
    # is a container with child widgets (the two mode toggles), and a graphics
    # effect renders that whole subtree through an offscreen pixmap — a path
    # that renders the styled children inconsistently across platforms and
    # showed up as the armed button drawing as an empty block. A dynamic
    # property toggled on a timer repaints the button normally instead.
    self._record_pulse_timer = QTimer(self)
    self._record_pulse_timer.setInterval(550)
    self._record_pulse_timer.timeout.connect(lambda: _toggle_record_pulse(self))
    self._record_pulse_running = False

    _update_record_mode_buttons(self)

    # Re-evaluate when the installed add-on set changes, so installing a
    # transcription engine lights the transcript switch up immediately instead
    # of on the next launch.
    try:
        from subtitld.modules import addons
        from subtitld.interface.record_controls import invalidate_asr_cache
        addons.get_manager().providers_changed.connect(
            lambda: (invalidate_asr_cache(), _update_record_mode_buttons(self)))
    except Exception:
        log.exception('could not watch add-on changes for the record button')
    
    # the side lines run under the transport's margins to its slants' feet, so the playback speed and repeat frames
    # at their ends meet the slants
    overlap = -(transport.MARGIN + round(transport.run))
    self.playercontrols_widget_top_line.layout().addSpacing(overlap)

    self.playercontrols_widget_top_line.layout().addWidget(self.playercontrols_widget_center_top_line, 0)

    self.playercontrols_widget_top_line.layout().addSpacing(overlap)

    self.playercontrols_widget_right_top_line = QWidget()
    self.playercontrols_widget_right_top_line.setObjectName('playercontrols_widget_right_top_line')
    # self.playercontrols_widget_right_top_line.setAttribute(Qt.WA_TranslucentBackground)
    self.playercontrols_widget_right_top_line.setSizePolicy(QSizePolicy(QSizePolicy.Minimum, QSizePolicy.Minimum))
    self.playercontrols_widget_right_top_line.setLayout(QHBoxLayout())
    self.playercontrols_widget_right_top_line.layout().setContentsMargins(0, 2, 0, 0)     # under the transport's 2px tabs
    self.playercontrols_widget_right_top_line.layout().setSpacing(8)
    self.playercontrols_widget_right_top_line.setAttribute(Qt.WA_LayoutOnEntireRect)

    self.repeat_playback = player_widgets.SlantFrameButton('left', 'playback_repeat.svg')
    self.repeat_playback.setObjectName('repeat_playback')
    self.repeat_playback.setCheckable(True)
    self.repeat_playback.setLayout(QHBoxLayout())
    self.repeat_playback.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed))
    self.repeat_playback.setIconSize(QSize(22, 22))
    self.repeat_playback.layout().setContentsMargins(50, 9, 16, 9)
    self.repeat_playback.layout().setSpacing(0)
    self.repeat_playback.clicked.connect(lambda: repeat_playback_clicked(self))

    self.repeat_playback_duration = EnterAbsorbingDoubleSpinBox()
    self.repeat_playback_duration.setProperty('class', 'spin_playercontrols')
    self.repeat_playback_duration.setMinimum(.1)
    self.repeat_playback_duration.setMaximum(60.)
    self.repeat_playback_duration.setFixedHeight(24)
    self.repeat_playback_duration.valueChanged.connect(lambda: repeat_playback_duration_changed(self))
    self.repeat_playback_duration.setSizePolicy(QSizePolicy(QSizePolicy.Minimum, QSizePolicy.Minimum))
    self.repeat_playback.layout().addWidget(self.repeat_playback_duration, 0, alignment=Qt.AlignBottom)

    self.repeat_playback_x_label = QLabel('x')
    self.repeat_playback_x_label.setAlignment(Qt.AlignCenter)
    # self.repeat_playback_x_label.setFixedWidth(10)
    self.repeat_playback_x_label.setObjectName('repeat_playback_x_label')
    self.repeat_playback_x_label.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Maximum))
    self.repeat_playback.layout().addWidget(self.repeat_playback_x_label, 0)

    self.repeat_playback_times = QSpinBox()
    self.repeat_playback_times.setProperty('class', 'spin_playercontrols')
    self.repeat_playback_times.setMinimum(1)
    self.repeat_playback_times.setMaximum(20)
    self.repeat_playback_times.setFixedHeight(24)
    self.repeat_playback_times.valueChanged.connect(lambda: repeat_playback_times_changed(self))
    self.repeat_playback_times.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.repeat_playback.layout().addWidget(self.repeat_playback_times)

    _attach_collapsible(self.repeat_playback,
                        self.repeat_playback_duration,
                        self.repeat_playback_x_label,
                        self.repeat_playback_times)

    self.playercontrols_widget_right_top_line.layout().addWidget(self.repeat_playback, 0, Qt.AlignTop)

    # Add gap · duration · remove gap: one painted piece, the duration field hanging in it as a notch.
    self.gap_subtitle_duration = QDoubleSpinBox()
    self.gap_subtitle_duration.setObjectName('gap_subtitle_duration')
    self.gap_subtitle_duration.setMinimum(.1)
    self.gap_subtitle_duration.setMaximum(60.)
    self.gap_hbox = player_widgets.GapControl('gap_hbox', self.gap_subtitle_duration)
    self.gap_add_subtitle_button = self.gap_hbox.add_key
    self.gap_add_subtitle_button.clicked.connect(lambda: gap_add_subtitle_button_clicked(self))
    self.gap_remove_subtitle_button = self.gap_hbox.remove_key
    self.gap_remove_subtitle_button.clicked.connect(lambda: gap_remove_subtitle_button_clicked(self))

    self.playercontrols_widget_right_top_line.layout().addWidget(self.gap_hbox, 0, Qt.AlignTop)

    # Add a mark · a title · a video layer at the playhead (modules.cue_kinds), as the M, T and V keys on
    # the timeline do. The strip opens the ADD/REMOVE group: everything that adds at the playhead is one piece.
    self.add_mark_title_frame = player_widgets.ActionStrip('add_mark_title_frame', [
        ('add_mark_button', 'add_mark_icon.svg', None),
        ('add_title_button', 'add_title_icon.svg', None),
        ('add_video_layer_button', 'add_video_layer_icon.svg', None),
    ], joined=True)
    self.add_mark_button = self.add_mark_title_frame.key('add_mark_button')
    self.add_mark_button.clicked.connect(lambda: add_mark(self, session.SUBTITLE.position or 0))
    self.add_title_button = self.add_mark_title_frame.key('add_title_button')
    self.add_title_button.clicked.connect(lambda: add_title(self, session.SUBTITLE.position or 0))
    self.add_video_layer_button = self.add_mark_title_frame.key('add_video_layer_button')
    self.add_video_layer_button.clicked.connect(lambda: add_video_layer(self, session.SUBTITLE.position or 0))

    self.add_remove_subtitle_frame = QWidget()
    self.add_remove_subtitle_frame.setLayout(QHBoxLayout())
    self.add_remove_subtitle_frame.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.add_remove_subtitle_frame.layout().setSizeConstraint(QLayout.SetMinimumSize)
    self.add_remove_subtitle_frame.layout().setContentsMargins(0, 0, 0, 0)
    self.add_remove_subtitle_frame.layout().setSpacing(0)
    self.add_remove_subtitle_frame.layout().addWidget(self.add_mark_title_frame)

    # ADD is one painted button: its three switches hang from its top edge as one notch, then the duration field.
    self.add_subtitle_duration = QDoubleSpinBox()
    self.add_subtitle_duration.setObjectName('add_subtitle_duration')
    self.add_subtitle_duration.setMinimum(.1)
    self.add_subtitle_duration.setMaximum(60.)
    self.add_subtitle_duration.setValue(10.0)
    self.add_subtitle_duration.valueChanged.connect(lambda: add_subtitle_duration_changed(self))
    self.add_subtitle_button = player_widgets.AddSubtitleButton('add_subtitle_button', [
        ('add_subtitle_starting_from_last', 'add_from_last.svg', 'add_from_last_checked.svg'),
        ('add_subtitle_and_play', 'add_and_play.svg', None),
        ('add_subtitle_to_next_start', 'add_subtitle_to_next_start.svg', 'add_subtitle_to_next_start_checked.svg'),
    ], self.add_subtitle_duration)
    self.add_subtitle_button.clicked.connect(lambda: add_subtitle_button_clicked(self))
    for name, handler in (('add_subtitle_starting_from_last', add_subtitle_starting_from_last_clicked),
                          ('add_subtitle_and_play', add_subtitle_and_play_clicked),
                          ('add_subtitle_to_next_start', add_subtitle_to_next_start_clicked)):
        key = next(k for k in self.add_subtitle_button.switches if k.objectName() == name)
        key.clicked.connect(lambda _checked=False, handler=handler: handler(self))
        setattr(self, name, key)

    self.add_remove_subtitle_frame.layout().addWidget(self.add_subtitle_button)

    self.remove_selected_subtitle_button = QPushButton()
    self.remove_selected_subtitle_button.setObjectName('remove_selected_subtitle_button')
    self.remove_selected_subtitle_button.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.remove_selected_subtitle_button.setIconSize(QSize(20, 20))
    self.remove_selected_subtitle_button.setFixedHeight(42)
    self.remove_selected_subtitle_button.clicked.connect(lambda: remove_selected_subtitle_button_clicked(self))
    self.add_remove_subtitle_frame.layout().addWidget(self.remove_selected_subtitle_button)

    self.playercontrols_widget_right_top_line.layout().addWidget(self.add_remove_subtitle_frame, 0, Qt.AlignTop)
    
    self.playercontrols_widget_right_top_line.layout().addStretch()

    self.playercontrols_widget_top_line.layout().addWidget(self.playercontrols_widget_right_top_line, 1)
    self.playercontrols_widget_center_top_line.raise_()     # over the side lines, which run under its margins

    # Both rows crop rather than keep the window from being made narrower than they need.
    self.playercontrols_widget.layout().addWidget(player_widgets.CroppedRow(self.playercontrols_widget_top_line), 0)
    
    self.playercontrols_widget_bottom_line = QWidget()
    self.playercontrols_widget_bottom_line.setObjectName('playercontrols_widget_bottom_line')
    # self.playercontrols_widget_bottom_line.setFixedHeight(26)
    self.playercontrols_widget_bottom_line.setLayout(QHBoxLayout())
    self.playercontrols_widget_bottom_line.layout().setContentsMargins(0, 0, 0, 0)
    self.playercontrols_widget_bottom_line.layout().setSpacing(0)
    # self.playercontrols_widget_bottom_line.setAttribute(Qt.WA_LayoutOnEntireRect)
    self.playercontrols_widget_bottom_line.setSizePolicy(QSizePolicy(QSizePolicy.Minimum, QSizePolicy.Maximum))

    self.playercontrols_widget_left_bottom_line = QWidget()
    self.playercontrols_widget_left_bottom_line.setObjectName('playercontrols_widget_left_bottom_line')
    # self.playercontrols_widget_left_bottom_line.setAttribute(Qt.WA_TranslucentBackground)
    # self.playercontrols_widget_left_bottom_line.setAttribute(Qt.WA_LayoutOnEntireRect)
    self.playercontrols_widget_left_bottom_line.setSizePolicy(QSizePolicy(QSizePolicy.Minimum, QSizePolicy.Minimum))
    self.playercontrols_widget_left_bottom_line.setLayout(QHBoxLayout())
    self.playercontrols_widget_left_bottom_line.layout().setContentsMargins(0, 1, 0, 2)     # clear of the 1px edge under them
    self.playercontrols_widget_left_bottom_line.layout().setSpacing(6)

    self.playercontrols_widget_left_bottom_line.layout().addStretch()

    # How the waveform is drawn (timeline_shapes.waveform_setting): one key that steps through the three styles,
    # its icon the current one; the same setting as in the global panel.
    self.timeline_waveform_style_button = QPushButton()
    self.timeline_waveform_style_button.setObjectName('timeline_waveform_style_button')
    self.timeline_waveform_style_button.setIconSize(QSize(16, 16))
    self.timeline_waveform_style_button.setFixedWidth(28)
    self.timeline_waveform_style_button.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.timeline_waveform_style_button.clicked.connect(lambda: timeline_waveform_style_button_clicked(self))
    self.playercontrols_widget_left_bottom_line.layout().addWidget(self.timeline_waveform_style_button)

    self.timeline_speaker_container = QWidget()
    self.timeline_speaker_container.setObjectName('timeline_speaker_container')
    self.timeline_speaker_container.setLayout(QHBoxLayout())
    self.timeline_speaker_container.layout().setContentsMargins(0, 0, 0, 0)
    self.timeline_speaker_container.layout().setSpacing(0)

    self.timeline_show_speaker_color_button = QPushButton()
    self.timeline_show_speaker_color_button.setObjectName('timeline_show_speaker_color_button')
    self.timeline_show_speaker_color_button.setCheckable(True)
    self.timeline_show_speaker_color_button.setIconSize(QSize(16, 16))
    self.timeline_show_speaker_color_button.setFixedWidth(28)
    self.timeline_show_speaker_color_button.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.timeline_show_speaker_color_button.clicked.connect(lambda: timeline_show_speaker_color_button_clicked(self))
    self.timeline_speaker_container.layout().addWidget(self.timeline_show_speaker_color_button)

    self.timeline_show_speaker_tracks_button = QPushButton()
    self.timeline_show_speaker_tracks_button.setObjectName('timeline_show_speaker_tracks_button')
    self.timeline_show_speaker_tracks_button.setCheckable(True)
    self.timeline_show_speaker_tracks_button.setIconSize(QSize(16, 16))
    self.timeline_show_speaker_tracks_button.setFixedWidth(28)
    self.timeline_show_speaker_tracks_button.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.timeline_show_speaker_tracks_button.clicked.connect(lambda: timeline_show_speaker_tracks_button_clicked(self))
    self.timeline_speaker_container.layout().addWidget(self.timeline_show_speaker_tracks_button)

    self.playercontrols_widget_left_bottom_line.layout().addWidget(self.timeline_speaker_container)

    # Whether the timeline shows the subtitles, the marks, the titles, the video layers
    # and the audio clips (modules.cue_kinds).
    self.timeline_kinds_container = QWidget()
    self.timeline_kinds_container.setObjectName('timeline_kinds_container')
    self.timeline_kinds_container.setLayout(QHBoxLayout())
    self.timeline_kinds_container.layout().setContentsMargins(0, 0, 0, 0)
    self.timeline_kinds_container.layout().setSpacing(0)
    for kind in (*cue_kinds.KINDS, cue_kinds.AUDIO_CLIP):
        button = QPushButton()
        button.setObjectName(f'timeline_show_{kind}s_button')
        button.setCheckable(True)
        button.setIconSize(QSize(16, 16))
        button.setFixedWidth(28)
        button.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
        button.clicked.connect(lambda checked, kind=kind: timeline_show_kind_button_clicked(self, kind, checked))
        setattr(self, f'timeline_show_{kind}s_button', button)
        self.timeline_kinds_container.layout().addWidget(button)
    self.playercontrols_widget_left_bottom_line.layout().addWidget(self.timeline_kinds_container)

    self.timelinescrolling_container = QWidget()
    self.timelinescrolling_container.setObjectName('timelinescrolling_container')
    self.timelinescrolling_container.setLayout(QHBoxLayout())
    self.timelinescrolling_container.layout().setContentsMargins(0, 0, 0, 0)
    self.timelinescrolling_container.layout().setSpacing(0)

    self.timelinescrolling_none_button = QPushButton()
    self.timelinescrolling_none_button.setObjectName('timelinescrolling_none_button')
    self.timelinescrolling_none_button.setCheckable(True)
    self.timelinescrolling_none_button.setIconSize(QSize(16, 16))
    self.timelinescrolling_none_button.setFixedWidth(28)
    self.timelinescrolling_none_button.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.timelinescrolling_none_button.clicked.connect(lambda: timelinescrolling_type_changed(self, 'none'))
    self.timelinescrolling_container.layout().addWidget(self.timelinescrolling_none_button)

    self.timelinescrolling_page_button = QPushButton()
    self.timelinescrolling_page_button.setObjectName('timelinescrolling_page_button')
    self.timelinescrolling_page_button.setCheckable(True)
    self.timelinescrolling_page_button.setIconSize(QSize(16, 16))
    self.timelinescrolling_page_button.setFixedWidth(28)
    self.timelinescrolling_page_button.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.timelinescrolling_page_button.clicked.connect(lambda: timelinescrolling_type_changed(self, 'page'))
    self.timelinescrolling_container.layout().addWidget(self.timelinescrolling_page_button)

    self.timelinescrolling_follow_button = QPushButton()
    self.timelinescrolling_follow_button.setObjectName('timelinescrolling_follow_button')
    self.timelinescrolling_follow_button.setCheckable(True)
    self.timelinescrolling_follow_button.setIconSize(QSize(16, 16))
    self.timelinescrolling_follow_button.setFixedWidth(28)
    self.timelinescrolling_follow_button.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.timelinescrolling_follow_button.clicked.connect(lambda: timelinescrolling_type_changed(self, 'follow'))
    self.timelinescrolling_container.layout().addWidget(self.timelinescrolling_follow_button)

    self.playercontrols_widget_left_bottom_line.layout().addWidget(self.timelinescrolling_container)

    self.snap_controls_container = QWidget()
    self.snap_controls_container.setObjectName('snap_controls_container')
    self.snap_controls_container.setLayout(QHBoxLayout())
    self.snap_controls_container.layout().setContentsMargins(0, 0, 0, 0)
    self.snap_controls_container.layout().setSpacing(0)

    self.snap_button = QPushButton()
    self.snap_button.setObjectName('snap_button')
    self.snap_button.setCheckable(True)
    self.snap_button.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.snap_button.clicked.connect(lambda: snap_button_clicked(self))
    self.snap_button.setLayout(QHBoxLayout())
    self.snap_button.layout().setSizeConstraint(QLayout.SetMinimumSize)
    self.snap_button.layout().setContentsMargins(4, 0, 0, 0)
    self.snap_button.layout().setSpacing(4)
    self.snap_controls_container.layout().addWidget(self.snap_button)

    self.snap_button_label = QLabel()
    self.snap_button_label.setObjectName('snap_button_label')
    self.snap_button_label.setAlignment(Qt.AlignCenter)
    self.snap_button_label.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.snap_button.layout().addWidget(self.snap_button_label)

    self.snap_value = QDoubleSpinBox()
    self.snap_value.setProperty('class', 'spin_playercontrols')
    self.snap_value.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.snap_value.valueChanged.connect(lambda: snap_value_changed(self))
    self.snap_button.layout().addWidget(self.snap_value)

    self.snap_grid_button = QPushButton()
    self.snap_grid_button.setObjectName('snap_grid_button')
    self.snap_grid_button.setCheckable(True)
    self.snap_grid_button.setIconSize(QSize(24, 16))
    self.snap_grid_button.setFixedWidth(32)
    self.snap_grid_button.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.snap_grid_button.clicked.connect(lambda: snap_grid_button_clicked(self))
    self.snap_controls_container.layout().addWidget(self.snap_grid_button)

    self.snap_move_button = QPushButton()
    self.snap_move_button.setObjectName('snap_move_button')
    self.snap_move_button.setCheckable(True)
    self.snap_move_button.setIconSize(QSize(24, 16))
    self.snap_move_button.setFixedWidth(28)
    self.snap_move_button.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.snap_move_button.clicked.connect(lambda: snap_move_button_clicked(self))
    self.snap_controls_container.layout().addWidget(self.snap_move_button)

    self.snap_limits_button = QPushButton()
    self.snap_limits_button.setObjectName('snap_limits_button')
    self.snap_limits_button.setCheckable(True)
    self.snap_limits_button.setIconSize(QSize(24, 16))
    self.snap_limits_button.setFixedWidth(28)
    self.snap_limits_button.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.snap_limits_button.clicked.connect(lambda: snap_limits_button_clicked(self))
    self.snap_controls_container.layout().addWidget(self.snap_limits_button)

    self.snap_move_nereast_button = QPushButton()
    self.snap_move_nereast_button.setObjectName('snap_move_nereast_button')
    self.snap_move_nereast_button.setCheckable(True)
    self.snap_move_nereast_button.setIconSize(QSize(24, 16))
    self.snap_move_nereast_button.setFixedWidth(32)
    self.snap_move_nereast_button.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.snap_move_nereast_button.clicked.connect(lambda: snap_move_nereast_button_clicked(self))
    self.snap_controls_container.layout().addWidget(self.snap_move_nereast_button)

    self.playercontrols_widget_left_bottom_line.layout().addWidget(self.snap_controls_container)

    self.move_start_container = QWidget()
    self.move_start_container.setObjectName('move_start_container')
    self.move_start_container.setLayout(QHBoxLayout())
    self.move_start_container.layout().setContentsMargins(0, 0, 0, 0)
    self.move_start_container.layout().setSpacing(0)

    self.move_start_back_subtitle = QPushButton()
    self.move_start_back_subtitle.setObjectName('move_start_back_subtitle')
    self.move_start_back_subtitle.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.move_start_back_subtitle.setFixedWidth(28)
    self.move_start_back_subtitle.clicked.connect(lambda: move_start_back_subtitle_clicked(self))
    self.move_start_container.layout().addWidget(self.move_start_back_subtitle)

    self.move_start_forward_subtitle = QPushButton()
    self.move_start_forward_subtitle.setObjectName('move_start_forward_subtitle')
    self.move_start_forward_subtitle.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.move_start_forward_subtitle.setFixedWidth(28)
    self.move_start_forward_subtitle.clicked.connect(lambda: move_start_forward_subtitle_clicked(self))
    self.move_start_container.layout().addWidget(self.move_start_forward_subtitle)

    self.playercontrols_widget_left_bottom_line.layout().addWidget(self.move_start_container)

    self.move_backward_subtitle = QPushButton()
    self.move_backward_subtitle.setObjectName('move_backward_subtitle')
    self.move_backward_subtitle.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.move_backward_subtitle.setFixedWidth(28)
    self.move_backward_subtitle.clicked.connect(lambda: move_backward_subtitle_clicked(self))
    self.playercontrols_widget_left_bottom_line.layout().addWidget(self.move_backward_subtitle)

    self.timeline_cursor_back_frame = QPushButton()
    self.timeline_cursor_back_frame.setObjectName('timeline_cursor_back_frame')
    self.timeline_cursor_back_frame.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.timeline_cursor_back_frame.setFixedWidth(28)
    self.timeline_cursor_back_frame.clicked.connect(lambda: timeline_cursor_back_frame_clicked(self))
    self.playercontrols_widget_left_bottom_line.layout().addWidget(self.timeline_cursor_back_frame)

    self.playercontrols_widget_bottom_line.layout().addWidget(self.playercontrols_widget_left_bottom_line)

    self.playercontrols_widget_bottom_line.layout().addSpacing(-12)

    self.playercontrols_widget_center_bottom_line = QWidget()
    self.playercontrols_widget_center_bottom_line.setObjectName('playercontrols_widget_center_bottom_line')
    # self.playercontrols_widget_center_bottom_line.setFixedHeight(26)
    # self.playercontrols_widget_center_bottom_line.setAttribute(Qt.WA_TranslucentBackground)
    # self.playercontrols_widget_center_bottom_line.setAttribute(Qt.WA_LayoutOnEntireRect)
    self.playercontrols_widget_center_bottom_line.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.playercontrols_widget_center_bottom_line.setLayout(QHBoxLayout())
    self.playercontrols_widget_center_bottom_line.layout().setContentsMargins(0, 0, 0, 0)
    self.playercontrols_widget_center_bottom_line.layout().setSpacing(0)

    class playercontrols_timecode_label(QLabel):
        def __init__(widget, *args):
            super(playercontrols_timecode_label, widget).__init__(*args)
            widget.setAlignment(Qt.AlignCenter)
            widget.setFixedWidth(136)        # room either side of the time within the tab
            widget.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
            widget.setObjectName('playercontrols_timecode_label')
        
        def update_time(widget):
            # In milliseconds, as frames at 1000: PyTimeCode counts frames
            # from 1 (frame 1 is 00:00:00.000), so its start_seconds came
            # out a millisecond early and 0 as 23:59:59.999.
            milliseconds = round((session.SUBTITLE.position or 0) * 1000)
            widget.setText(str(timecode.Timecode('1000', frames=milliseconds + 1, fractional=True)))

    self.playercontrols_timecode_label = playercontrols_timecode_label()
    self.playercontrols_widget_center_bottom_line.layout().addWidget(self.playercontrols_timecode_label)
    self.preview_panel_player.position_changed_signal.connect(self.playercontrols_timecode_label.update_time)
    # Playhead repaint cadence during playback.
    #
    # Originally this was a direct connect to `timeline.update(self)` per
    # QMediaPlayer position update (~30/sec). Each call invalidates the
    # whole timeline → full paintEvent → 30-60 ms of Python+Qt work
    # holding the GIL, starving the audio callback (42.7 ms block budget).
    # That was the audio-chunkiness root cause.
    #
    # We then throttled to 4 Hz, which fixed the audio but made the
    # playhead visibly jerky (250 ms steps = ~8 px jumps at typical zoom).
    #
    # Now that the audio engine is allocation-free (no SoundFile opens, no
    # np.linspace / np.interp on the realtime thread — see
    # SubtitleDubClip.read fast path), the GIL pressure from a paint
    # event is bounded by the C++ paint pipeline, not the Python loop.
    # We can run at ~30 Hz comfortably AND we ask for a targeted region
    # invalidation — only the old + new playhead strips, not the whole
    # widget — so the paint loop short-circuits early most of the time.
    #
    # Subtle: QMediaPlayer.positionChanged fires at only ~10 Hz on most
    # backends (Qt6 doesn't expose setNotifyInterval). If we just read
    # session.SUBTITLE.position at 30 Hz, we'd be repainting the
    # *same* x three times then jumping a big chunk — visibly chunky.
    # So we extrapolate: anchor (last reported position, wall-clock
    # time) on each QMediaPlayer emit, then advance by (elapsed
    # wall-clock × playback_speed) on every timer tick. Result: the
    # playhead glides instead of stepping.
    import time as _time
    self._timeline_repaint_timer = QTimer(self)
    # 30 Hz: a deliberate trade against the previous 60 Hz. Each tick
    # schedules a paintEvent that runs the full timeline draw pipeline
    # (Qt only clips the output, the Python iteration still runs).
    # On a project with many dubs + onset markers enabled, that paint
    # can take 20-40 ms — at 60 Hz back-to-back paints leave no GIL
    # time for the sounddevice audio callback, so audio cuts when the
    # user also scrolls or drags. 30 Hz halves the paint pressure
    # while still feeling smooth (one frame per 2 display refreshes at
    # 60 Hz; the cursor moves ~2 px per tick at typical zoom, well
    # below the perceptual stepping threshold).
    self._timeline_repaint_timer.setInterval(33)  # ~30 Hz
    self._last_playhead_x = -1.0
    # Anchor state for position extrapolation. Set on every
    # QMediaPlayer positionChanged emit.
    self._pos_anchor_sec = 0.0
    self._pos_anchor_walltime = 0.0
    # Cap extrapolation so that if QMediaPlayer stalls (e.g. seeking,
    # buffering) the playhead doesn't fly off into the future.
    self._pos_extrapolation_cap_sec = 0.25

    def _is_playing():
        """True iff QMediaPlayer is in PlayingState right now. Used to
        gate extrapolation: when the player is paused/stopped, wall
        clock keeps advancing but playback does NOT, so multiplying
        elapsed × speed makes the cursor slide off the click position
        on every timer tick (see bug from 2026-05). Read live each
        call — playbackStateChanged is async and we want the answer
        for THIS tick, not the last one we observed."""
        return self.preview_panel_player.is_playing()

    def _audio_engine():
        """Return the dub audio engine, or None if it's not wired yet
        (very early init / unit-test contexts). The engine's
        ``playhead`` getter is the master clock for the whole app:
        timeline cursor, subtitle highlight, video sync all read from
        here. Audio is first-class — every other clock chases this one."""
        try:
            return self.preview_panel_player._audio_device
        except AttributeError:
            return None

    def _smoothed_position_sec():
        """Return the playhead position to draw *now*, anchored on the
        audio engine's consumer playhead and extrapolated by wall-clock
        between callback ticks.

        The audio engine advances its playhead once per audio callback
        (~85 ms at blocksize=4096). The cursor refresh runs at 30 Hz
        (~33 ms). So between two audio callbacks the cursor would
        otherwise show the same x three times then jump — visibly
        chunky. We anchor on the audio engine's reading and extrapolate
        with wall-clock × speed so the cursor glides instead.

        When the player is NOT playing the anchor is correct and
        wall-clock extrapolation must NOT run, otherwise the cursor
        would drift away from the seek position. Return the raw audio
        engine playhead in that case.

        ``_pos_anchor_*`` are still used as the extrapolation memo so
        we don't have to acquire the audio-engine lock 30 times per
        second — we only re-anchor when the engine actually advanced.
        """
        engine = _audio_engine()
        if engine is None:
            return float(session.SUBTITLE.position or 0)
        if engine.stream is None:
            # No sound device: the engine stands still, and the picture
            # plays on its own (preview_panel._start_picture). The
            # picture is the clock, playing or paused.
            return self.preview_panel_player.picture_position()
        ae_pos = engine.heard_position
        if not _is_playing():
            # Paused — engine playhead is canonical, don't extrapolate.
            self._pos_anchor_sec = ae_pos
            self._pos_anchor_walltime = 0.0
            return ae_pos
        now = _time.perf_counter()
        # If the engine advanced (callback fired), re-anchor.
        if (self._pos_anchor_walltime <= 0
                or ae_pos != self._pos_anchor_sec):
            self._pos_anchor_sec = ae_pos
            self._pos_anchor_walltime = now
            return ae_pos
        elapsed = now - self._pos_anchor_walltime
        if elapsed < 0:
            elapsed = 0.0
        if elapsed > self._pos_extrapolation_cap_sec:
            elapsed = self._pos_extrapolation_cap_sec
        speed = float(session.CONFIG.get('playback_speed', 1.0) or 1.0)
        return self._pos_anchor_sec + elapsed * speed

    def _repaint_playhead_strip():
        from PySide6.QtCore import QRect
        tl_widget = getattr(self, 'timeline_widget', None)
        if tl_widget is None:
            timeline.update(self)
            return
        # Repeat playback goes back here, as the playhead moves: the full
        # `timeline.update(self)` that used to do it no longer runs while
        # playing. A changed stretch is drawn across the timeline.
        repeat_changed = timeline.apply_repeat(self)
        smoothed = _smoothed_position_sec()
        # Write the smoothed value back so timeline.paintEvent draws the
        # cursor at the interpolated x (and so anything else that polls
        # the current position sees the gliding value). The next
        # positionChanged emit will overwrite with the canonical value
        # and re-anchor — see _on_position_changed.
        session.SUBTITLE.position = smoothed
        wpp = getattr(tl_widget, 'width_proportion', 1.0) or 1.0
        new_x = smoothed * wpp
        old_x = self._last_playhead_x
        self._last_playhead_x = new_x
        _apply_timeline_scrolling(self, new_x)
        # Strip wide enough to catch all the playhead paints: its line, and
        # its head, time and speed/repeat badge as the timeline's look has them.
        pad_left, pad_right = tl_widget.playhead_reach()
        h = tl_widget.height()
        if repeat_changed:
            tl_widget.update()
            vtimeline = getattr(self, 'vtimeline_panel', None)
            if vtimeline is not None:
                vtimeline.canvas.update()
        elif old_x < 0:
            # First frame after play() — we don't know the previous x, so
            # invalidate broadly. Still cheaper than full update because
            # we cap the strip width.
            tl_widget.update(QRect(int(new_x) - pad_left, 0,
                                   pad_left + pad_right, h))
        else:
            left = int(min(old_x, new_x)) - pad_left
            right = int(max(old_x, new_x)) + pad_right
            tl_widget.update(QRect(left, 0, right - left, h))

    self._timeline_repaint_timer.timeout.connect(_repaint_playhead_strip)

    def _on_position_changed():
        """Used to drive the cursor anchor. Now the audio engine is the
        master clock (see ``_smoothed_position_sec``), so the only thing
        we do on QMediaPlayer's positionChanged is start the cursor
        refresh timer the first time we see "playing" — the audio
        engine itself provides the position values."""
        if _is_playing() and not self._timeline_repaint_timer.isActive():
            self._last_playhead_x = -1.0
            self._timeline_repaint_timer.start()

    def _stop_timeline_repaint_timer():
        self._timeline_repaint_timer.stop()
        self._last_playhead_x = -1.0
        self._pos_anchor_walltime = 0.0
        # One last full update so the playhead lands on the final frame
        # and any partial-strip artifacts disappear.
        timeline.update(self)
        # Stop the video-sync watchdog too — it has nothing to chase
        # while paused.
        if hasattr(self, '_av_sync_timer') and self._av_sync_timer is not None:
            self._av_sync_timer.stop()

    self.preview_panel_player.position_changed_signal.connect(_on_position_changed)
    # Stop the timer when playback pauses so the timeline isn't repainting
    # forever after.
    self.preview_panel_player.playing_changed.connect(
        lambda playing: None if playing else _stop_timeline_repaint_timer()
    )

    # ---- Audio/video sync watchdog -----------------------------------
    # The audio engine (SoundDeviceAudioEngine) is the master clock for
    # this app. QMediaPlayer runs the video on its own internal clock,
    # which drifts from the audio engine over time (different timebases,
    # different scheduling jitter). This 4 Hz watchdog measures the
    # drift between QMediaPlayer.position() and audio_engine.playhead,
    # and when drift exceeds ``_AV_SYNC_THRESHOLD_MS`` it hard-snaps the
    # video to the audio position. Audio is never touched.
    #
    # Why 4 Hz: the watchdog correction itself is a setPosition() call
    # which forces QMediaPlayer to decode a new keyframe — that's a
    # ~30-100 ms hiccup in the video stream. Doing it more than ~4
    # times a second would make the video visibly stutter. 4 Hz keeps
    # average drift bounded to ~250 ms before the next check, and the
    # threshold (100 ms below) means we only actually correct on real
    # drift, not on every check.
    #
    # The threshold is asymmetric in cost: 100 ms of A/V offset is
    # audible (lipsync). Lower threshold → more frequent video hiccups.
    # 100 ms is the standard pro broadcast tolerance.
    _AV_SYNC_THRESHOLD_MS = 100

    def _av_sync_tick():
        engine = _audio_engine()
        if engine is None:
            return
        preview = self.preview_panel_player
        if not preview.is_playing():
            return
        if not engine.playing:
            # No sound device, so no sound to follow: snapping the picture
            # to the engine's standing playhead held it on one frame.
            return
        # Where the sound is heard, not what has been handed to the device:
        # snapping to that left the picture the device's latency ahead.
        audio_pos = engine.heard_position    # seconds
        video_pos_ms = preview.picture_position() * 1000.0
        drift_ms = video_pos_ms - audio_pos * 1000.0
        if abs(drift_ms) > _AV_SYNC_THRESHOLD_MS:
            # Snap the video to audio. Audio is never touched.
            preview.set_picture_position(audio_pos)

    self._av_sync_timer = QTimer(self)
    self._av_sync_timer.setInterval(250)  # 4 Hz
    self._av_sync_timer.timeout.connect(_av_sync_tick)

    def _on_playback_started():
        # When QMediaPlayer transitions to PlayingState, kick BOTH:
        # the 30 Hz cursor refresh (so the cursor starts moving even
        # if QMediaPlayer hasn't emitted positionChanged yet) and the
        # 4 Hz video-sync watchdog.
        if not self._timeline_repaint_timer.isActive():
            self._last_playhead_x = -1.0
            self._timeline_repaint_timer.start()
        self._av_sync_timer.start()

    self.preview_panel_player.playing_changed.connect(
        lambda playing: _on_playback_started() if playing else None
    )

    self.playercontrols_widget_bottom_line.layout().addWidget(self.playercontrols_widget_center_bottom_line)

    self.playercontrols_widget_left_bottom_line.raise_()

    self.playercontrols_widget_bottom_line.layout().addSpacing(-12)

    self.playercontrols_widget_right_bottom_line = QWidget()
    self.playercontrols_widget_right_bottom_line.setObjectName('playercontrols_widget_right_bottom_line')
    # self.playercontrols_widget_right_bottom_line.setAttribute(Qt.WA_TranslucentBackground)
    self.playercontrols_widget_right_bottom_line.setSizePolicy(QSizePolicy(QSizePolicy.Minimum, QSizePolicy.Minimum))
    self.playercontrols_widget_right_bottom_line.setLayout(QHBoxLayout())
    self.playercontrols_widget_right_bottom_line.layout().setContentsMargins(0, 1, 0, 2)    # clear of the 1px edge under them
    self.playercontrols_widget_right_bottom_line.layout().setSpacing(6)
    
    self.timeline_cursor_next_frame = QPushButton()
    self.timeline_cursor_next_frame.setObjectName('timeline_cursor_next_frame')
    self.timeline_cursor_next_frame.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.timeline_cursor_next_frame.setFixedWidth(28)
    self.timeline_cursor_next_frame.clicked.connect(lambda: timeline_cursor_next_frame_clicked(self))
    self.playercontrols_widget_right_bottom_line.layout().addWidget(self.timeline_cursor_next_frame)

    self.move_forward_subtitle = QPushButton()
    self.move_forward_subtitle.setObjectName('move_forward_subtitle')
    self.move_forward_subtitle.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.move_forward_subtitle.setFixedWidth(28)
    self.move_forward_subtitle.clicked.connect(lambda: move_forward_subtitle_clicked(self))
    self.playercontrols_widget_right_bottom_line.layout().addWidget(self.move_forward_subtitle)

    self.move_end_container = QWidget()
    self.move_end_container.setObjectName('move_end_container')
    self.move_end_container.setLayout(QHBoxLayout())
    self.move_end_container.layout().setContentsMargins(0, 0, 0, 0)
    self.move_end_container.layout().setSpacing(0)

    self.move_end_back_subtitle = QPushButton()
    self.move_end_back_subtitle.setObjectName('move_end_back_subtitle')
    self.move_end_back_subtitle.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.move_end_back_subtitle.setFixedWidth(28)
    self.move_end_back_subtitle.clicked.connect(lambda: move_end_back_subtitle_clicked(self))
    self.move_end_container.layout().addWidget(self.move_end_back_subtitle)

    self.move_end_forward_subtitle = QPushButton()
    self.move_end_forward_subtitle.setObjectName('move_end_forward_subtitle')
    self.move_end_forward_subtitle.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.move_end_forward_subtitle.setFixedWidth(28)
    self.move_end_forward_subtitle.clicked.connect(lambda: move_end_forward_subtitle_clicked(self))
    self.move_end_container.layout().addWidget(self.move_end_forward_subtitle)

    self.playercontrols_widget_right_bottom_line.layout().addWidget(self.move_end_container)

    self.grid_controls_container = QWidget()
    self.grid_controls_container.setObjectName('grid_controls_container')
    self.grid_controls_container.setLayout(QHBoxLayout())
    self.grid_controls_container.layout().setContentsMargins(0, 0, 0, 0)
    self.grid_controls_container.layout().setSpacing(0)

    self.grid_button = QPushButton()
    self.grid_button.setObjectName('grid_button')
    self.grid_button.setCheckable(True)
    self.grid_button.clicked.connect(lambda: grid_button_clicked(self))
    self.grid_button.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.grid_controls_container.layout().addWidget(self.grid_button)

    self.grid_frames_button = QPushButton()
    self.grid_frames_button.setObjectName('grid_frames_button')
    self.grid_frames_button.setCheckable(True)
    self.grid_frames_button.clicked.connect(lambda: grid_type_changed(self, 'frames'))
    self.grid_frames_button.setIconSize(QSize(16, 16))
    self.grid_frames_button.setFixedWidth(28)
    self.grid_frames_button.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.grid_controls_container.layout().addWidget(self.grid_frames_button)

    self.grid_seconds_button = QPushButton()
    self.grid_seconds_button.setObjectName('grid_seconds_button')
    self.grid_seconds_button.setCheckable(True)
    self.grid_seconds_button.clicked.connect(lambda: grid_type_changed(self, 'seconds'))
    self.grid_seconds_button.setIconSize(QSize(16, 16))
    self.grid_seconds_button.setFixedWidth(28)
    self.grid_seconds_button.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.grid_controls_container.layout().addWidget(self.grid_seconds_button)

    self.grid_shot_changes_button = _ShotChangesGridButton()
    self.grid_shot_changes_button.setObjectName('grid_shot_changes_button')
    self.grid_shot_changes_button.setCheckable(True)
    self.grid_shot_changes_button.setIconSize(QSize(16, 16))
    self.grid_shot_changes_button.setFixedWidth(28)
    self.grid_shot_changes_button.clicked.connect(lambda: grid_type_changed(self, 'shot_changes'))
    self.grid_shot_changes_button.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.grid_controls_container.layout().addWidget(self.grid_shot_changes_button)

    self.playercontrols_widget_right_bottom_line.layout().addWidget(self.grid_controls_container)

    # Onset markers (consonant-onset visual aid on the timeline — see
    # `subtitld.modules.onset_detection`). Single checkable toggle; the
    # actual detection runs once per audio file as a background pass and
    # caches to disk.
    self.onset_controls_container = QWidget()
    self.onset_controls_container.setObjectName('onset_controls_container')
    self.onset_controls_container.setLayout(QHBoxLayout())
    self.onset_controls_container.layout().setContentsMargins(0, 0, 0, 0)
    self.onset_controls_container.layout().setSpacing(0)

    self.onset_button = QPushButton()
    self.onset_button.setObjectName('onset_button')
    self.onset_button.setCheckable(True)
    self.onset_button.setIconSize(QSize(16, 16))
    self.onset_button.setFixedWidth(28)
    self.onset_button.clicked.connect(lambda: onset_button_clicked(self))
    self.onset_button.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.onset_controls_container.layout().addWidget(self.onset_button)

    self.playercontrols_widget_right_bottom_line.layout().addWidget(self.onset_controls_container)

    self.step_button_container = QWidget()
    self.step_button_container.setObjectName('step_button_container')
    self.step_button_container.setLayout(QHBoxLayout())
    self.step_button_container.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.step_button_container.layout().setContentsMargins(0, 0, 0, 0)
    self.step_button_container.layout().setSpacing(0)

    self.step_button = QPushButton()
    self.step_button.setObjectName('step_button')   
    self.step_button.setCheckable(True)
    self.step_button.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.step_button.clicked.connect(lambda: update_step_buttons(self))
    self.step_button_container.layout().addWidget(self.step_button)
    
    self.step_value_f = QDoubleSpinBox()
    self.step_value_f.setObjectName('step_value_f')
    self.step_value_f.setMinimum(.001)
    self.step_value_f.setMaximum(999.999)
    self.step_value_f.valueChanged.connect(lambda: step_value_changed(self))
    self.step_value_f.setFixedHeight(24)
    self.step_value_f.setFixedWidth(50)
    self.step_value_f.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.step_button_container.layout().addWidget(self.step_value_f)

    self.step_value_i = QSpinBox()
    self.step_value_i.setObjectName('step_value_i')
    self.step_value_i.setMinimum(1)
    self.step_value_i.setMaximum(999)
    self.step_value_i.setFixedHeight(24)
    self.step_value_i.setFixedWidth(50)
    self.step_value_i.valueChanged.connect(lambda: step_value_changed(self))
    self.step_value_i.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.step_button_container.layout().addWidget(self.step_value_i)

    self.step_unit = QComboBox()
    self.step_unit.setObjectName('step_unit')
    for unit in STEPS_LIST:
        self.step_unit.addItem('', unit)
    self.step_unit.activated.connect(lambda: step_value_changed(self))
    # self.step_unit.setFixedHeight(24)
    # self.step_unit.setFixedWidth(80)
    self.step_unit.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.step_button_container.layout().addWidget(self.step_unit, 1)

    self.playercontrols_widget_right_bottom_line.layout().addWidget(self.step_button_container)

    self.zoom_controls_container = QWidget()
    self.zoom_controls_container.setObjectName('zoom_controls_container')
    self.zoom_controls_container.setLayout(QHBoxLayout())
    self.zoom_controls_container.layout().setContentsMargins(0, 0, 0, 0)
    self.zoom_controls_container.layout().setSpacing(0)

    self.zoomin_button = QPushButton(parent=self.playercontrols_widget)
    self.zoomin_button.setObjectName('zoomin_button')
    self.zoomin_button.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.zoomin_button.clicked.connect(lambda: zoomin_button_clicked(self))
    self.zoom_controls_container.layout().addWidget(self.zoomin_button)

    self.zoomout_button = QPushButton(parent=self.playercontrols_widget)
    self.zoomout_button.setObjectName('zoomout_button')
    self.zoomout_button.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.zoomout_button.clicked.connect(lambda: zoomout_button_clicked(self))
    self.zoom_controls_container.layout().addWidget(self.zoomout_button)

    self.playercontrols_widget_right_bottom_line.layout().addWidget(self.zoom_controls_container)

    self.playercontrols_widget_right_bottom_line.layout().addStretch()

    self.playercontrols_widget_bottom_line.layout().addWidget(self.playercontrols_widget_right_bottom_line)

    self.playercontrols_widget_bottom_line_holder = player_widgets.CroppedRow(self.playercontrols_widget_bottom_line)
    self.playercontrols_widget.layout().addWidget(self.playercontrols_widget_bottom_line_holder, 0)

    self.playercontrols_widget.layout().addSpacing(-timeline.COVERED)

    timeline.load(self)
    
    self.playercontrols_widget.layout().addWidget(self.timeline_scroll, 1)

    self.playercontrols_widget_bottom_line_holder.raise_()


def playercontrols_play_from_beginning_button_clicked(self):
    """Back to the start of the timeline, and play (recording too, if armed)."""
    self.preview_panel_player.seek(0)
    if self.preview_panel_player.is_paused():
        playercontrols_playpause_button_clicked(self)
    self.timeline_widget.setFocus(Qt.TabFocusReason)
    update_playercontrols_playpause_button(self)
    timeline.update(self)


@shortcut('playpause', 'shortcuts.playpause', ['Space'])
def playercontrols_playpause_button_pressed(self):
    if self.playercontrols_widget.isVisible():
        playercontrols_playpause_button_clicked(self)
        update_playercontrols_playpause_button(self)


def playercontrols_playpause_button_clicked(self):
    """Function to call when play/pause button is clicked"""
    controller = getattr(self, 'record_controller', None)
    if self.preview_panel_player.is_paused():
        self.preview_panel_player.play()
        if session.CONFIG['repeat_activated']:
            session.REPEAT_DURATION_BUFFER = []
        # Armed record button → recording follows playback.
        if controller is not None and controller.armed:
            controller.on_play()
    else:
        self.preview_panel_player.pause()
        if controller is not None and controller.is_recording:
            controller.on_pause()
    _update_record_pulse(self)


def playercontrols_record_button_clicked(self):
    """Arm / disarm recording. Armed → the next Play records; disarming while a
    take is running stops it. Recording itself is triggered from play/pause."""
    controller = getattr(self, 'record_controller', None)
    if controller is None:
        return
    armed = self.playercontrols_record_button.isChecked()
    controller.armed = armed
    if armed:
        if not self.preview_panel_player.is_paused():
            controller.on_play()   # already playing → start now
    elif controller.is_recording:
        controller.on_pause()      # disarmed mid-take → finalize
    _update_record_mode_buttons(self)


def playercontrols_record_transcript_button_clicked(self):
    # Guard regardless of how the click arrived. Qt does not deliver clicks
    # to a disabled widget, but the record button is a checkable PARENT with
    # these two as laid-out children, so a click landing on a disabled child
    # can still be routed somewhere useful. Refusing here means the mode can
    # never be set to something that produces nothing.
    from subtitld.interface.record_controls import any_asr_provider
    if not any_asr_provider():
        _update_record_mode_buttons(self)
        return
    from subtitld.interface.record_controls import MODE_TRANSCRIPT
    if getattr(self, 'record_controller', None) is not None:
        self.record_controller.mode = MODE_TRANSCRIPT
    _update_record_mode_buttons(self)


def playercontrols_record_audio_button_clicked(self):
    from subtitld.interface.record_controls import MODE_WAVE
    if getattr(self, 'record_controller', None) is not None:
        self.record_controller.mode = MODE_WAVE
    _update_record_mode_buttons(self)


def playercontrols_record_mode_button_clicked(self):
    """The mode key switches between transcript and audio. Transcript needs an
    engine: without one the key stays on audio (its tooltip says why)."""
    from subtitld.interface.record_controls import MODE_TRANSCRIPT
    controller = getattr(self, 'record_controller', None)
    if controller is None:
        return
    if controller.mode == MODE_TRANSCRIPT:
        playercontrols_record_audio_button_clicked(self)
    else:
        playercontrols_record_transcript_button_clicked(self)


def _update_record_mode_buttons(self):
    """Show which mode switch is active, and gate transcript on having an engine.

    Transcription is served entirely by add-ons, so a fresh install may have
    none. Leaving the switch enabled there means arming, pressing play, and
    getting nothing at all — no recorder, no error, while the button keeps
    pulsing. Disabling it with an explanatory tooltip says what to do instead.
    """
    controller = getattr(self, 'record_controller', None)
    if controller is None:
        return
    from subtitld.interface.record_controls import (
        MODE_TRANSCRIPT, any_asr_provider)

    has_engine = any_asr_provider()
    # `controller.mode` already reports audio when no engine is installed.
    mode = controller.mode
    key = self.playercontrols_record_mode_button
    if mode == MODE_TRANSCRIPT:
        key.setToolTip(_('record_button.transcript_tooltip'))
    elif has_engine:
        key.setToolTip(_('record_button.wave_tooltip'))
    else:
        key.setToolTip(_('record_button.wave_tooltip') + '\n' + _('record_button.transcript_unavailable_tooltip'))
    self.playercontrols_widget_center_top_line.set_mode('transcript' if mode == MODE_TRANSCRIPT else 'audio')
    _update_record_pulse(self)


def _toggle_record_pulse(self):
    """Flip the `pulse` property so the QSS alternates the record glyph."""
    button = self.playercontrols_record_button
    button.setProperty('pulse', not bool(button.property('pulse')))
    self.playercontrols_widget_center_top_line.set_pulse(bool(button.property('pulse')))


def _update_record_pulse(self):
    """Run the pulse only while a take is actually running — armed AND the
    transport playing — so the blink means "recording now" rather than merely
    "armed". Guarded so repeated calls don't restart an already-running pulse
    (which would make it visibly jump)."""
    timer = getattr(self, '_record_pulse_timer', None)
    controller = getattr(self, 'record_controller', None)
    if timer is None or controller is None:
        return
    button = self.playercontrols_record_button
    # Read the play/pause button rather than the player: it is the state the
    # user sees, and update_playercontrols_playpause_button keeps it in sync
    # with the player from every path (click, spacebar, end of media).
    rolling = bool(self.playercontrols_playpause_button.isChecked())
    if controller.armed and rolling:
        if not self._record_pulse_running:
            timer.start()
            self._record_pulse_running = True
    else:
        if self._record_pulse_running:
            timer.stop()
            self._record_pulse_running = False
        if button.property('pulse'):
            button.setProperty('pulse', False)
            self.playercontrols_widget_center_top_line.set_pulse(False)



def _apply_timeline_scrolling(self, cursor_x):
    """Keep the timeline view following the playhead while it plays.

    This used to happen inside `timeline.update(self)`, which was called on
    every QMediaPlayer position update. That call was replaced by the much
    cheaper strip repaint below (it was the audio-chunkiness root cause), and
    the scrolling went with it — so both `follow` and `page` silently stopped
    working during playback. The scroll *decision* is pure arithmetic, so it
    is cheap to make here; only an actual scroll costs a repaint.
    """
    mode = session.CONFIG.get('timeline', {}).get('scrolling', 'page')
    if mode == 'none':
        return
    scroll = getattr(self, 'timeline_scroll', None)
    if scroll is None:
        return
    if self.timeline_widget.pan_x is not None:
        return      # the view is in the user's hand (middle-button drag)
    bar = scroll.horizontalScrollBar()
    viewport = scroll.width()
    if viewport <= 0:
        return

    if mode == 'follow':
        # Centre the cursor. The deadband keeps sub-pixel drift from
        # scrolling (and therefore repainting) on every single tick.
        target = int(cursor_x - viewport * 0.5)
        if abs(bar.value() - target) >= _FOLLOW_DEADBAND_PX:
            timeline.update_scrollbar(self, position='middle')
    elif mode == 'page':
        # Cursor has run past the right edge — bring the next chunk into view.
        if cursor_x > viewport + bar.value():
            timeline.update_scrollbar(self)


def update_playercontrols_playpause_button(self):
    self.playercontrols_playpause_button.setChecked(not self.preview_panel_player.is_paused())
    # The record pulse follows the transport, so re-evaluate it here — this is
    # the one place the checked state is maintained.
    _update_record_pulse(self)


def show(self):
    update(self)
    # Hide the splitter handle while the bottom_panel slides up; the
    # bottom_panel.animation.finished hook (set up in load) will animate it
    # in once the panel is in place.
    self.playercontrols_handle_button.hide()
    self._handle_pending_show = True


def update(self):
    self.preview_panel_player.update_speed()
    self.playercontrols_timecode_label.update_time()
    update_playback_speed_buttons(self)
    update_playback_repeat_buttons(self)
    # self.add_subtitle_duration.setEnabled(not session.CONFIG.get('new_subtitle_to_next_start', False))
    self.add_subtitle_duration.setValue(session.CONFIG.get('default_new_subtitle_duration', 3.0))
    self.add_subtitle_starting_from_last.setChecked(session.CONFIG.get('new_subtitle_start_from_last', False))
    self.add_subtitle_and_play.setChecked(session.CONFIG.get('new_subtitle_and_play', False))
    self.add_subtitle_to_next_start.setChecked(session.CONFIG.get('new_subtitle_to_next_start', False))
    self.timeline_show_speaker_tracks_button.setChecked(session.CONFIG['timeline'].get('show_speaker_tracks', False))
    self.timeline_show_speaker_color_button.setChecked(session.CONFIG['timeline'].get('show_speaker_color', False))
    update_waveform_style_button(self)
    for kind in (*cue_kinds.KINDS, cue_kinds.AUDIO_CLIP):
        getattr(self, f'timeline_show_{kind}s_button').setChecked(cue_kinds.shown(kind))
    timelinescrolling_type_update(self)
    update_snap_buttons(self)
    update_grid_buttons(self)
    update_onset_button(self)
    update_step_buttons(self)
    music_voice_separation_box_update(self)


def _focus_is_text_widget(self):
    """Return True when an editable text widget owns focus — Ctrl+Z then
    belongs to that widget's own undo, not the document undo."""
    from PySide6.QtWidgets import QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox
    fw = self.focusWidget()
    if fw is None:
        return False
    return isinstance(fw, (QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox))


def _refresh_after_history(self):
    """Fan out UI refresh after an undo/redo flips the document state."""
    from subtitld.interface import left_panel_subtitleslist
    left_panel_subtitleslist.update(self)
    self.timeline_widget.update()
    # The history restore deep-copies every subtitle dict, so each
    # `id(sub)` changes. The audio engine keys its `subtitle_clips`
    # map on those ids — without resyncing here, the engine still
    # holds clips bound to the pre-undo (orphaned) dicts and the
    # newly-restored dicts have no clip at all. Result: silent dub
    # playback after every undo/redo. Re-sync from the live segments
    # so each restored subtitle gets a fresh clip pointing at its
    # current dub data.
    preview = getattr(self, 'preview_panel_player', None)
    if preview is not None:
        device = getattr(preview, '_audio_device', None)
        if device is not None and hasattr(device, 'sync_subtitle_dubs'):
            device.sync_subtitle_dubs(session.SUBTITLE.segments)


@shortcut('history_undo', 'shortcuts.history_undo', ['Ctrl+Z'])
def history_undo_command(self):
    if _focus_is_text_widget(self):
        return
    if history.history_undo():
        _refresh_after_history(self)


@shortcut('history_redo', 'shortcuts.history_redo', ['Ctrl+Shift+Z', 'Ctrl+Y'])
def history_redo_command(self):
    if _focus_is_text_widget(self):
        return
    if history.history_redo():
        _refresh_after_history(self)


def _dub_segment_at_cursor(self):
    """Locate the dub segment that contains the playback cursor. Returns
    (subtitle, dub, segment_index, offset_within_segment, segment) or None."""
    from subtitld.modules import dub_clip
    cursor = float(session.SUBTITLE.position or 0.0)
    for subtitle in session.SUBTITLE.segments:
        if not subtitle.get('dubbing'):
            continue
        dub = subtitle['dubbing'][0]
        for idx, (t0, t1, seg) in enumerate(dub_clip.iter_segment_ranges(dub)):
            if t0 <= cursor < t1:
                return (subtitle, dub, idx, cursor - t0, seg)
    return None


def _refresh_dub_after_edit(self):
    """Push the updated dub state to the audio engine and repaint the
    timeline. Mirrors Timeline._refresh_dub_after_edit so the split
    shortcut behaves like the right-click menu items."""
    self.timeline_widget.update()
    preview = getattr(self, 'preview_panel_player', None)
    if preview is not None:
        device = getattr(preview, '_audio_device', None)
        if device is not None and hasattr(device, 'sync_subtitle_dubs'):
            device.sync_subtitle_dubs(session.SUBTITLE.segments)


@shortcut('split_dub_at_cursor', 'shortcuts.split_dub_at_cursor', ['Shift+S'])
def split_dub_at_cursor(self):
    if _focus_is_text_widget(self):
        return
    from subtitld.modules import dub_clip
    hit = _dub_segment_at_cursor(self)
    if hit is None:
        return
    _subtitle, dub, idx, offset, seg = hit
    if seg.get('type', 'audio') != 'audio':
        return
    history.history_append()
    if dub_clip.split_audio_segment(dub, idx, offset):
        session.set_unsaved()
        _refresh_dub_after_edit(self)


@shortcut('tap_piece', 'shortcuts.tap_piece', ['K'])
def tap_piece(self):
    """Tapped while a subtitle timed word by word plays: its next piece
    starts here (interface.timeline_pieces.tap)."""
    if _focus_is_text_widget(self):
        return
    from subtitld.interface import timeline_pieces
    timeline_pieces.tap(self)


@shortcut('zoom_in', 'shortcuts.zoom_in', ['+'])
def zoomin_button_clicked(self):
    """Function to call when zoonin button is clicked"""
    # Button/keyboard zoom has no meaningful pointer position over the
    # timeline — pivot on the playhead (clear any mouse pivot left by a
    # prior wheel-zoom).
    self._zoom_mouse_pivot_x = None
    session.CONFIG['timeline_zoom'] = min(config.TIMELINE_ZOOM_MAX, session.CONFIG['timeline_zoom'] + 10.0)
    zoom_buttons_update(self)


@shortcut('zoom_out', 'shortcuts.zoom_out', ['-'])
def zoomout_button_clicked(self):
    """Function to call when zoonout button is clicked"""
    self._zoom_mouse_pivot_x = None
    # The key works when the button is greyed out: it must stop there too.
    session.CONFIG['timeline_zoom'] = max(config.TIMELINE_ZOOM_MIN, session.CONFIG['timeline_zoom'] - 10.0)
    zoom_buttons_update(self)


def zoom_buttons_update(self):
    """Function to update zoom buttons. Throttles the heavy `setGeometry` +
    repaint so continuous wheel-scroll feels smooth: applies immediately if
    the previous apply finished more than ~16ms ago (≈60fps), otherwise
    schedules a single follow-up apply for the remaining gap. Earlier
    versions debounced via timer.start() on every call, but that meant the
    geometry never applied while the user kept scrolling — felt stuck."""
    self.zoomout_button.setEnabled(session.CONFIG['timeline_zoom'] > config.TIMELINE_ZOOM_MIN)
    self.zoomin_button.setEnabled(session.CONFIG['timeline_zoom'] < config.TIMELINE_ZOOM_MAX)

    if not hasattr(self, '_zoom_apply_timer') or self._zoom_apply_timer is None:
        self._zoom_apply_timer = QTimer(self)
        self._zoom_apply_timer.setSingleShot(True)
        self._zoom_apply_timer.timeout.connect(lambda: _apply_zoom_geometry(self))
        self._zoom_last_apply_ms = 0

    interval_ms = 16
    now_ms = int(time.monotonic() * 1000)
    elapsed = now_ms - getattr(self, '_zoom_last_apply_ms', 0)
    if elapsed >= interval_ms and not self._zoom_apply_timer.isActive():
        self._zoom_last_apply_ms = now_ms
        _apply_zoom_geometry(self)
    elif not self._zoom_apply_timer.isActive():
        self._zoom_apply_timer.start(max(0, interval_ms - elapsed))


def _apply_zoom_geometry(self):
    self._zoom_last_apply_ms = int(time.monotonic() * 1000)
    scroll = self.timeline_scroll
    width_new = int(round(session.VIDEO.get('duration', 0.01) * session.CONFIG['timeline_zoom']))
    mouse_pivot_x = getattr(self, '_zoom_mouse_pivot_x', None)

    if mouse_pivot_x is not None:
        # Mouse-pivoted zoom: keep the timeline point under the cursor fixed
        # on screen. Work in whole-timeline fractions (zoom-invariant), so
        # this stays correct even when several wheel notches collapse into a
        # single throttled apply.
        width_old = max(1, self.timeline_widget.width())
        scroll_old = scroll.horizontalScrollBar().value()
        frac = (scroll_old + mouse_pivot_x) / width_old
        self.timeline_widget.setGeometry(0, 0, width_new, scroll.height() - 20)
        scroll.horizontalScrollBar().setValue(int(round(frac * width_new - mouse_pivot_x)))
        self.timeline_widget.update()
        return

    # Buttons/keyboard: pivot on the playhead (its viewport fraction is held).
    proportion = (((session.SUBTITLE.position or 0) * self.timeline_widget.width_proportion) - scroll.horizontalScrollBar().value()) / scroll.width()
    self.timeline_widget.setGeometry(0, 0, width_new, scroll.height() - 20)
    timeline.update_scrollbar(self, position=proportion)


def snap_button_clicked(self):
    """Function to call when snap button is clicked"""
    session.CONFIG['timeline']['snap'] = self.snap_button.isChecked()
    update_snap_buttons(self)


def snap_move_button_clicked(self):
    """Function to call when snap move button is clicked"""
    session.CONFIG['timeline']['snap_moving'] = self.snap_move_button.isChecked()


def snap_move_nereast_button_clicked(self):
    """Function to call when snap move next button is clicked"""
    session.CONFIG['timeline']['snap_move_nereast'] = self.snap_move_nereast_button.isChecked()


def snap_limits_button_clicked(self):
    """Function to call when snap limits button is clicked"""
    session.CONFIG['timeline']['snap_limits'] = self.snap_limits_button.isChecked()


def snap_grid_button_clicked(self):
    """Function to call when snap to grid button is clicked"""
    session.CONFIG['timeline']['snap_grid'] = self.snap_grid_button.isChecked()


def snap_value_changed(self):
    """Function to call when snap value is changed"""
    session.CONFIG['timeline']['snap_value'] = self.snap_value.value() if self.snap_value.value() else .1


def step_value_changed(self):
    """Function to set variables to settings"""
    session.CONFIG['timeline']['step_unit'] = self.step_unit.currentData()
    if session.CONFIG['timeline'].get('step_unit', 'Frames') == 'Seconds':
        session.CONFIG['timeline']['step_value'] = self.step_value_f.value()
    else:
        session.CONFIG['timeline']['step_value'] = self.step_value_i.value()
    update_step_information(self)


def update_step_buttons(self):
    """Function to update step widgets"""
    self.step_value_f.setEnabled(self.step_button.isChecked())
    self.step_value_i.setEnabled(self.step_button.isChecked())
    self.step_unit.setEnabled(self.step_button.isChecked())
    update_step_information(self)


def update_step_information(self):
    """Updates the widgets information"""
    self.step_unit.setCurrentIndex(max(0, self.step_unit.findData(session.CONFIG['timeline'].get('step_unit', 'Frames'))))
    self.step_value_f.setValue(float(session.CONFIG['timeline'].get('step_value', 1.0)))
    self.step_value_i.setValue(int(session.CONFIG['timeline'].get('step_value', 1)))
    self.step_value_f.setVisible(session.CONFIG['timeline'].get('step_unit', 'Frames') == 'Seconds')
    self.step_value_i.setVisible(session.CONFIG['timeline'].get('step_unit', 'Frames') == 'Frames')


def timelinescrolling_type_changed(self, scrollingtype='page'):
    session.CONFIG['timeline']['scrolling'] = scrollingtype
    timelinescrolling_type_update(self)
    

def timelinescrolling_type_update(self):
    self.timelinescrolling_none_button.setChecked(session.CONFIG['timeline'].get('scrolling', 'page') == 'none')
    self.timelinescrolling_page_button.setChecked(session.CONFIG['timeline'].get('scrolling', 'page') == 'page')
    self.timelinescrolling_follow_button.setChecked(session.CONFIG['timeline'].get('scrolling', 'page') == 'follow')


def add_subtitle_duration_changed(self):
    """Function to call when subtitle default duration is changed"""
    session.CONFIG['default_new_subtitle_duration'] = self.add_subtitle_duration.value()


def add_subtitle_starting_from_last_clicked(self):
    session.CONFIG['new_subtitle_start_from_last'] = self.add_subtitle_starting_from_last.isChecked()
    self.timeline_widget.setFocus(Qt.TabFocusReason)


def add_subtitle_and_play_clicked(self):
    session.CONFIG['new_subtitle_and_play'] = self.add_subtitle_and_play.isChecked()
    self.timeline_widget.setFocus(Qt.TabFocusReason)


def add_subtitle_to_next_start_clicked(self):
    session.CONFIG['new_subtitle_to_next_start'] = self.add_subtitle_to_next_start.isChecked()
    self.add_subtitle_duration.setEnabled(not session.CONFIG.get('new_subtitle_to_next_start', False))
    self.timeline_widget.setFocus(Qt.TabFocusReason)


def gap_add_subtitle_button_clicked(self):
    """Function to call when add gap button is clicked"""
    subtitles.set_gap(position=session.SUBTITLE.position or 0, gap=self.gap_subtitle_duration.value())
    left_panel.update(self)
    session.SUBTITLE.selected = None
    timeline.update(self)
    self.timeline_widget.setFocus(Qt.TabFocusReason)
    session.set_unsaved()


def gap_remove_subtitle_button_clicked(self):
    """Function to call when remove gap button is clicked"""
    subtitles.set_gap(position=session.SUBTITLE.position or 0, gap=-(self.gap_subtitle_duration.value()))
    left_panel.update(self)
    session.SUBTITLE.selected = None
    timeline.update(self)
    self.timeline_widget.setFocus(Qt.TabFocusReason)
    session.set_unsaved()


def update_snap_buttons(self):
    """Function to update snap buttons"""
    self.snap_button.setChecked(bool(session.CONFIG['timeline'].get('snap', True)))
    self.snap_limits_button.setEnabled(self.snap_button.isChecked())
    self.snap_limits_button.setChecked(bool(session.CONFIG['timeline'].get('snap_limits', True)))
    self.snap_move_button.setEnabled(self.snap_button.isChecked())
    self.snap_move_button.setChecked(bool(session.CONFIG['timeline'].get('snap_moving', True)))
    self.snap_grid_button.setEnabled(self.snap_button.isChecked())
    self.snap_grid_button.setChecked(bool(session.CONFIG['timeline'].get('snap_grid', False)))
    self.snap_move_nereast_button.setEnabled(self.snap_button.isChecked())
    self.snap_move_nereast_button.setChecked(bool(session.CONFIG['timeline'].get('snap_move_nereast', False)))
    self.snap_value.setEnabled(self.snap_button.isChecked())
    self.snap_value.setValue(float(session.CONFIG['timeline'].get('snap_value', .1)))
    self.timeline_widget.update()


def update_playback_speed_buttons(self, animate=False):
    if not session.CONFIG['playback_speed'] == 1.0 and not self.change_playback_speed.isChecked():
        self.change_playback_speed.setChecked(True)
    speed = f"{session.CONFIG['playback_speed']:.2f}".rstrip('0')
    self.change_playback_speed_label.setText((speed + '0' if speed.endswith('.') else speed) + '×')
    self.change_playback_speed_slider.setValue(int(session.CONFIG['playback_speed'] * 100))
    _set_collapsed(self.change_playback_speed,
                   not self.change_playback_speed.isChecked(),
                   animate=animate)


def update_playback_repeat_buttons(self, animate=False):
    if session.CONFIG['repeat_activated']:
        self.repeat_playback.setChecked(True)
    self.repeat_playback_duration.setValue(float(session.CONFIG.get('playback_repeat_duration', 10.0)))
    self.repeat_playback_times.setValue(int(session.CONFIG.get('playback_repeat_times', 3)))
    _set_collapsed(self.repeat_playback,
                   not self.repeat_playback.isChecked(),
                   animate=animate)
    timeline.update(self)


def grid_button_clicked(self):
    """Function to call when grid button is clicked"""
    session.CONFIG['timeline']['show_grid'] = self.grid_button.isChecked()
    if not session.CONFIG['timeline'].get('grid_type', False):
        session.CONFIG['timeline']['grid_type'] = 'seconds'
    update_grid_buttons(self)
    _repaint_grids(self)


def grid_type_changed(self, gridtype):
    """Function to call when grid type button is clicked"""
    session.CONFIG['timeline']['grid_type'] = gridtype
    update_grid_buttons(self)
    _repaint_grids(self)


def shot_changes_progress(self, progress):
    """How far the search for the video's cuts has got, 0-1, shown on
    the grid's shot changes button; None when none is running."""
    self.grid_shot_changes_button.set_progress(progress)


def _repaint_grids(self):
    """Both timelines draw the grid: show the one just picked now, not at
    their next repaint."""
    self.timeline_widget.update()
    vtimeline = getattr(self, 'vtimeline_panel', None)
    if vtimeline is not None:
        vtimeline.canvas.update()


def update_grid_buttons(self):
    """Function to update grid buttons"""
    self.grid_button.setChecked(session.CONFIG['timeline'].get('show_grid', False))
    self.grid_frames_button.setEnabled(session.CONFIG['timeline'].get('show_grid', False))
    self.grid_frames_button.setChecked(True if session.CONFIG['timeline'].get('grid_type', False) == 'frames' else False)
    self.grid_seconds_button.setEnabled(session.CONFIG['timeline'].get('show_grid', False))
    self.grid_seconds_button.setChecked(True if session.CONFIG['timeline'].get('grid_type', False) == 'seconds' else False)
    self.grid_shot_changes_button.setEnabled(session.CONFIG['timeline'].get('show_grid', False))
    self.grid_shot_changes_button.setChecked(True if session.CONFIG['timeline'].get('grid_type', False) == 'shot_changes' else False)


def onset_button_clicked(self):
    """Function to call when the onset-markers (plosive view) button is clicked"""
    enabled = self.onset_button.isChecked()
    session.CONFIG['timeline']['show_onset_markers'] = enabled
    if not enabled:
        # Drop any selected plosive mark so a stale pivot doesn't linger
        # when the overlay is turned back on.
        self.timeline_widget.selected_onset = None
    self.timeline_widget.update()


def update_onset_button(self):
    """Sync the onset-markers toggle to CONFIG. Called from the same
    startup pass that syncs grid/snap buttons."""
    self.onset_button.setChecked(bool(session.CONFIG['timeline'].get('show_onset_markers', False)))
    self.timeline_widget.update()


def playercontrols_play_from_last_start_button_clicked(self):
    """Function to call when stop button is clicked"""
    segments = cue_kinds.subtitles(session.SUBTITLE.segments)
    if not segments:
        return
    subt = [item['start'] for item in segments]
    last_subtitle = segments[bisect(subt, (session.SUBTITLE.position or 0)) - 1]
    self.preview_panel_player.seek(last_subtitle['start'])
    self.preview_panel_player.play()
    self.timeline_widget.setFocus(Qt.TabFocusReason)
    update_playercontrols_playpause_button(self)


def playercontrols_play_from_next_start_button_clicked(self):
    """Function to call when play from next subtitle button is clicked"""
    segments = cue_kinds.subtitles(session.SUBTITLE.segments)
    subt = [item['start'] for item in segments]
    i = bisect(subt, (session.SUBTITLE.position or 0))
    if i < len(segments):
        next_subtitle = segments[i]
        self.preview_panel_player.seek(next_subtitle['start'])
        self.preview_panel_player.play()
        self.timeline_widget.setFocus(Qt.TabFocusReason)
    update_playercontrols_playpause_button(self)


@shortcut('next_keyframe', 'shortcuts.next_keyframe', ['Alt+Right'])
def next_keyframe_command(self):
    """The playhead to the next key (interface.keyframe_widgets): of the
    selected cue when it animates anything, else of any cue."""
    if _focus_is_text_widget(self):
        return
    from subtitld.interface import keyframe_widgets
    keyframe_widgets.go_to_key(self)


@shortcut('previous_keyframe', 'shortcuts.previous_keyframe', ['Alt+Left'])
def previous_keyframe_command(self):
    if _focus_is_text_widget(self):
        return
    from subtitld.interface import keyframe_widgets
    keyframe_widgets.go_to_key(self, backwards=True)


# What arrow keys move in the widget that has them: a list's row, a
# slider, a combo's item. The frame step leaves the key to those.
_ARROW_WIDGETS = ('QAbstractItemView', 'QAbstractSlider', 'QComboBox', 'QAbstractSpinBox',
                  'QLineEdit', 'QTextEdit', 'QPlainTextEdit', 'QTabBar')


def _frame_step_or_arrow(self, frames):
    """Step the playhead a frame, unless the focused widget moves with the
    arrows: the shortcut is the window's, so pass the key on to it."""
    from PySide6 import QtWidgets
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QKeyEvent
    fw = self.focusWidget()
    if fw is not None and isinstance(fw, tuple(getattr(QtWidgets, name) for name in _ARROW_WIDGETS)):
        key = Qt.Key_Right if frames > 0 else Qt.Key_Left
        modifiers = QApplication.keyboardModifiers()
        for kind in (QEvent.KeyPress, QEvent.KeyRelease):
            QApplication.sendEvent(fw, QKeyEvent(kind, key, modifiers))
        return
    self.preview_panel_player.frameStep(frames)
    self.timeline_widget.update()


@shortcut('next_frame', 'shortcuts.next_frame', ['Right'])
def next_frame_command(self):
    _frame_step_or_arrow(self, 1)


@shortcut('previous_frame', 'shortcuts.previous_frame', ['Left'])
def previous_frame_command(self):
    _frame_step_or_arrow(self, -1)


@shortcut('add_mark_to_current_position', 'shortcuts.add_mark_to_current_position', ['M'])
def add_mark_command(self):
    if self.focusWidget() is not self.timeline_widget:
        return
    add_mark(self, session.SUBTITLE.position or 0)


@shortcut('add_title_to_current_position', 'shortcuts.add_title_to_current_position', ['T'])
def add_title_command(self):
    if self.focusWidget() is not self.timeline_widget:
        return
    add_title(self, session.SUBTITLE.position or 0)


@shortcut('add_video_layer_to_current_position', 'shortcuts.add_video_layer_to_current_position', ['V'])
def add_video_layer_command(self):
    if self.focusWidget() is not self.timeline_widget:
        return
    add_video_layer(self, session.SUBTITLE.position or 0)


def _focus_is_timeline(self):
    """Whether the person is working on the timeline, or on the one on its
    side in the left panel."""
    focused = self.focusWidget()
    return focused is not None and (focused is self.timeline_widget or focused.objectName() == 'vtimeline_canvas')


@shortcut('copy_cue', 'shortcuts.copy_cue', ['Ctrl+C'])
def copy_cue_command(self):
    if _focus_is_timeline(self):
        copy_cue(session.SUBTITLE.selected)


@shortcut('paste_cue', 'shortcuts.paste_cue', ['Ctrl+V'])
def paste_cue_command(self):
    if _focus_is_timeline(self):
        paste_cue(self, session.SUBTITLE.position or 0)


_copied = None      # the QMimeData copy_cue() made last, the clipboard's


def copy_cue(cue):
    """Put `cue`, of any kind, in the clipboard (modules.cue_clipboard), and
    its words as text for other programs."""
    global _copied
    if not cue:
        return
    data = _copied = QMimeData()
    data.setData(cue_clipboard.MIME, cue_clipboard.dump(cue).encode('utf-8'))
    words = markup.plain(text_of(cue))
    if words:
        data.setText(words)
    QApplication.clipboard().setMimeData(data)


def copied_cue():
    """The cue in the clipboard, or None."""
    data = QApplication.clipboard().mimeData()
    if data is None or not data.hasFormat(cue_clipboard.MIME):
        return None
    return cue_clipboard.load(bytes(data.data(cue_clipboard.MIME)).decode('utf-8', 'replace'))


def release_clipboard():
    """At quit: leave only the words of a cue copied here. The clipboard
    outlives Python, and Qt crashes letting go of a QMimeData made in it."""
    if _copied is not None and shiboken6.isValid(_copied):      # else another copy took its place
        QApplication.clipboard().setText(_copied.text())


def paste_cue(self, position):
    """The cue in the clipboard again from `position`, selected. The keyboard
    stays with the timeline: what is pasted already has its text."""
    cue = copied_cue()
    if cue is None:
        return
    kind = cue_kinds.kind_of(cue)
    show_kind(self, kind)
    if cue.get('dubbing'):
        show_kind(self, cue_kinds.AUDIO_CLIP)
    from subtitld.interface import motion_tracking
    session.SUBTITLE.selected = cue_clipboard.paste(cue, position, motion_tracking._safe())
    self.timeline_widget._apply_geometry()
    left_panel.update(self)
    timeline.update(self)
    if session.SUBTITLE.selected.get('dubbing'):
        self.preview_panel_player._audio_device.sync_subtitle_dubs(session.SUBTITLE.segments)
    session.set_unsaved()


def add_mark(self, position, category=None):
    """A mark at `position`, selected, its text to be typed (modules.cue_kinds)."""
    if not cue_kinds.shown(cue_kinds.MARK):
        cue_kinds.set_shown(cue_kinds.MARK, True)
        self.timeline_show_marks_button.setChecked(True)
        self.timeline_widget._apply_geometry()
    session.SUBTITLE.selected = subtitles.add_mark(position=position, category=category)
    _added_cue(self)


def add_title(self, position):
    """A title from `position`, selected, its text to be typed."""
    if not cue_kinds.shown(cue_kinds.TITLE):
        cue_kinds.set_shown(cue_kinds.TITLE, True)
        self.timeline_show_titles_button.setChecked(True)
        self.timeline_widget._apply_geometry()
    session.SUBTITLE.selected = subtitles.add_title(position=position,
                                                    duration=session.CONFIG['default_new_subtitle_duration'] or 3.0)
    _added_cue(self)


def make_title(self, cue):
    """Turn a subtitle into a title (modules.title_themes.make_title), selected."""
    history.history_append(session.SUBTITLE.segments)
    title_themes.make_title(cue)
    if not cue_kinds.shown(cue_kinds.TITLE):
        cue_kinds.set_shown(cue_kinds.TITLE, True)
        self.timeline_show_titles_button.setChecked(True)
    _turned(self, cue)


def make_subtitle(self, cue):
    """Turn a title into a subtitle (modules.title_themes.make_subtitle), selected."""
    history.history_append(session.SUBTITLE.segments)
    title_themes.make_subtitle(cue)
    show_kind(self, cue_kinds.SUBTITLE)
    _turned(self, cue)


def _turned(self, cue):
    session.SUBTITLE.selected = cue
    self.timeline_widget._apply_geometry()
    left_panel.update(self)
    timeline.update(self)
    self.timeline_widget.update()
    session.set_unsaved()


def add_turn_actions(menu, window, cue):
    """In a cue's menu: turn a subtitle into a title, or a title into a
    subtitle. Not one the person locked, nor one being edited by another."""
    if cue is None or cue_kinds.kind_of(cue) not in cue_kinds.TEXT_KINDS:
        return
    if cue_kinds.is_subtitle(cue):
        action = menu.addAction(_('timeline.make_title'))
        action.setEnabled(title_themes.can_be_title(cue) and not cue.get('locked'))
        action.triggered.connect(lambda: make_title(window, cue))
    else:
        action = menu.addAction(_('timeline.make_subtitle'))
        action.setEnabled(not cue.get('locked'))
        action.triggered.connect(lambda: make_subtitle(window, cue))


def add_video_layer(self, position):
    """A video layer from `position`, selected, its label to be typed; its
    region is drawn on the picture (VIDEO_LAYERS_PLAN.md). It goes on a layer
    of its own above any video layer it would overlap
    (cue_kinds.layer_for_new), not over it on the same layer."""
    if not cue_kinds.shown(cue_kinds.VIDEO):
        cue_kinds.set_shown(cue_kinds.VIDEO, True)
        self.timeline_show_videos_button.setChecked(True)
    duration = session.CONFIG['default_new_subtitle_duration'] or 3.0
    session.SUBTITLE.selected = subtitles.add_video_layer(
        position=position, duration=duration,
        layer=cue_kinds.layer_for_new(session.SUBTITLE.segments, position, position + duration))
    self.timeline_widget._apply_geometry()
    _added_cue(self)


def _added_cue(self):
    left_panel.update(self)
    timeline.update(self)
    self.timeline_widget.update()
    self.left_panel_subtitleslist_textedit.setFocus(Qt.TabFocusReason)
    session.set_unsaved()


@shortcut('add_new_subtitle_to_current_position', 'shortcuts.add_new_subtitle_to_current_position', ['Enter'])
def add_subtitle_command(self):
    if self.focusWidget() is not self.timeline_widget:
        return
    add_subtitle_button_clicked(self)


def add_subtitle_button_clicked(self):
    duration = session.CONFIG['default_new_subtitle_duration']
    if session.CONFIG.get('new_subtitle_to_next_start', False):
        next_subtitle = subtitles.next_subtitle_current_position(position=session.SUBTITLE.position or 0)
        if next_subtitle:
            duration = max(duration, next_subtitle['start'] - (session.SUBTITLE.position or 0))
    session.SUBTITLE.selected = subtitles.add_subtitle(position=session.SUBTITLE.position or 0, duration=duration, from_last_subtitle=self.add_subtitle_starting_from_last.isChecked())
    show_kind(self, cue_kinds.SUBTITLE)
    self.left_panel_subtitleslist_textedit.setFocus(Qt.TabFocusReason)
    if self.add_subtitle_and_play.isChecked():
        self.preview_panel_player.play()
        self.timeline_widget.setFocus(Qt.TabFocusReason)
        update_playercontrols_playpause_button(self)
    timeline.update(self)
    self.timeline_widget.update()
    session.set_unsaved()


@shortcut('remove_current_subtitle', 'shortcuts.remove_current_subtitle', ['*'])
def remove_selected_subtitle_button_clicked(self):
    """Function to call when remove selected subtitle button is clicked"""
    subtitles.remove_subtitle(selected_subtitle=session.SUBTITLE.selected)
    session.SUBTITLE.selected = None
    left_panel.update(self)
    timeline.update(self)
    self.timeline_widget.setFocus(Qt.TabFocusReason)
    self.preview_panel_player._audio_device.sync_subtitle_dubs(session.SUBTITLE.segments)
    session.set_unsaved()


@shortcut('toggle_lock_current_subtitle', 'shortcuts.toggle_lock_current_subtitle', ['L'])
def toggle_lock_selected_subtitle(self):
    """Lock / unlock the selected subtitle. Locked subtitles and their dub
    clips cannot be dragged or resized on the timeline."""
    selected = session.SUBTITLE.selected
    if not selected:
        return
    selected['locked'] = not selected.get('locked', False)
    self.timeline_widget.update()
    session.set_unsaved()


@shortcut('slice_current_subtitle', 'shortcuts.slice_current_subtitle', ['/'])
def slice_selected_subtitle_command(self):
    if self.focusWidget() is not self.timeline_widget:
        return
    self.slice_selected_subtitle_button.toggle()
    slice_selected_subtitle_button_clicked(self)
    slice_selected_subtitle_button_update(self)


def slice_selected_subtitle_button_clicked(self):
    """Function to call when slice selected subtitle button is clicked"""
    if self.slice_selected_subtitle_button.isChecked() and session.SUBTITLE.selected is not None and self.left_panel_subtitleslist_textedit.textCursor().position():
        pos = self.left_panel_subtitleslist_textedit.textCursor().position()
        last_text, next_text = subtitle_text_editor.halves(self.left_panel_subtitleslist_textedit, pos)
        session.SUBTITLE.selected = subtitles.slice_subtitle(selected_subtitle=session.SUBTITLE.selected, position=session.SUBTITLE.position or 0, next_text=next_text, last_text=last_text)
        timeline.update(self)
        left_panel.update(self)
        self.timeline_widget.setFocus(Qt.TabFocusReason)
        session.set_unsaved()
    elif not self.slice_selected_subtitle_button.isChecked():
        self.timeline_widget.is_smart_splicing = False
    else:
        show_kind(self, cue_kinds.SUBTITLE)      # it is split there, with the mouse
        self.timeline_widget.is_smart_splicing = {'mode': 'words'}
    self.timeline_widget.update()


def slice_selected_subtitle_button_update(self):
    self.slice_selected_subtitle_button.setChecked(bool(self.timeline_widget.is_smart_splicing))


@shortcut('select_subtitle_in_current_position', 'shortcuts.select_subtitle_in_current_position', ['5'])
def select_subtitle_in_current_position(self):
    """Function to call when actual subtitle under cursor need to be selected"""
    subtitle = subtitles.subtitle_under_current_position(position=session.SUBTITLE.position or 0)
    if subtitle:
        session.SUBTITLE.selected = subtitle
        timeline.update(self)


@shortcut('select_next_subtitle_over_current_position', 'shortcuts.select_next_subtitle_over_current_position', ['8'])
def select_next_subtitle_over_current_position(self):
    """Function to call when next subtitle under cursor need to be selected"""
    subtitle = subtitles.next_subtitle_current_position(position=session.SUBTITLE.position or 0)
    if subtitle:
        session.SUBTITLE.selected = subtitle
        timeline.update(self)


@shortcut('select_last_subtitle_over_current_position', 'shortcuts.select_last_subtitle_over_current_position', ['2'])
def select_last_subtitle_over_current_position(self):
    """Function to call when last subtitle under cursor need to be selected"""
    subtitle = subtitles.last_subtitle_current_position(position=session.SUBTITLE.position or 0)
    if subtitle:
        session.SUBTITLE.selected = subtitle
        timeline.update(self)


def merge_back_selected_subtitle_button_clicked(self):
    """Function to merge selected subtitle with the last subtitle"""
    if session.SUBTITLE.selected is not None:
        session.SUBTITLE.selected = subtitles.merge_back_subtitle(selected_subtitle=session.SUBTITLE.selected)
        timeline.update(self)
        left_panel.update(self)
        self.preview_panel_player._audio_device.sync_subtitle_dubs(session.SUBTITLE.segments)
        self.timeline_widget.setFocus(Qt.TabFocusReason)
        session.set_unsaved()


def merge_next_selected_subtitle_button_clicked(self):
    """Function to merge selected subtitle with the next subtitle"""
    if session.SUBTITLE.selected is not None:
        session.SUBTITLE.selected = subtitles.merge_next_subtitle(selected_subtitle=session.SUBTITLE.selected)
        timeline.update(self)
        left_panel.update(self)
        self.preview_panel_player._audio_device.sync_subtitle_dubs(session.SUBTITLE.segments)
        self.timeline_widget.setFocus(Qt.TabFocusReason)
        session.set_unsaved()


class _NudgeHold(QObject):
    """Keeps a held nudge key to one undo step.

    A nudge shortcut repeats while its key is held, and each repeat would
    push its own snapshot. The first nudge of a press records; the repeats
    add to that step. The press ends when the key is let go, another key or
    a mouse button is pressed, or the window loses focus — watched by a
    filter on the application, which sees every event, so it is only
    installed while a press is on. A nudge button click is a press with no
    key to let go: the next click or key ends it, and if none comes it
    lapses, so the filter does not linger."""

    LAPSE_MS = 1500     # longer than the usual delay before a key repeats

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pressed = False
        self._snapshot = None   # the undo step this press made
        self._lapse = QTimer(self)
        self._lapse.setSingleShot(True)
        self._lapse.setInterval(self.LAPSE_MS)
        self._lapse.timeout.connect(self.end)

    def holding(self):
        """Whether a press is on and its step is still the latest one."""
        return self._pressed and self._snapshot is history.top_snapshot()

    def start(self):
        if not self._pressed:
            QApplication.instance().installEventFilter(self)
            self._pressed = True
        self._snapshot = history.top_snapshot()
        self._lapse.start()

    def end(self):
        if self._pressed:
            QApplication.instance().removeEventFilter(self)
            self._pressed = False
        self._snapshot = None
        self._lapse.stop()

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind in (QEvent.ShortcutOverride, QEvent.KeyPress, QEvent.KeyRelease):
            if not event.isAutoRepeat():
                self.end()
        elif kind in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick, QEvent.WindowDeactivate):
            self.end()
        return False


def step_amount(self):
    """How far a nudge steps: a frame, or the step set beside the step
    button while it is on."""
    framerate = session.VIDEO['framerate']
    if self.step_button.isChecked():
        if session.CONFIG['timeline'].get('step_unit', 'Frames') == 'Frames':
            return int(session.CONFIG['timeline'].get('step_value', 1)) / framerate
        return float(session.CONFIG['timeline'].get('step_value', 1.0))
    return 1.0 / framerate


def nudge(self, move, **kwargs):
    """Step the selected subtitle with `move`, one undo step a key press."""
    hold = getattr(self, '_nudge_hold', None)
    if hold is None:
        hold = self._nudge_hold = _NudgeHold(self)
    move(selected_subtitle=session.SUBTITLE.selected, record=not hold.holding(), **kwargs)
    hold.start()


@shortcut('move_step_backward_subtitle', 'shortcuts.move_step_backward_subtitle', ['4'])
def move_backward_subtitle_clicked(self):
    """Function to move subtitle backward"""
    if session.SUBTITLE.selected is not None:
        amount = step_amount(self)
        nudge(self, subtitles.move_subtitle, amount=-amount)
        timeline.update(self)
        left_panel.update(self)
        self.timeline_widget.setFocus(Qt.TabFocusReason)
        session.set_unsaved()


@shortcut('move_step_forward_subtitle', 'shortcuts.move_step_forward_subtitle', ['6'])
def move_forward_subtitle_clicked(self):
    """Function to move subtitle forward"""
    if session.SUBTITLE.selected is not None:
        amount = step_amount(self)
        nudge(self, subtitles.move_subtitle, amount=amount)
        timeline.update(self)
        left_panel.update(self)
        self.timeline_widget.setFocus(Qt.TabFocusReason)
        session.set_unsaved()


@shortcut('subtract_step_subtitle_start', 'shortcuts.subtract_step_subtitle_start', ['1'])
def move_start_back_subtitle_clicked(self):
    """Function to move starting position of selected subtitle backward"""
    if session.SUBTITLE.selected is not None:
        amount = step_amount(self)
        nudge(self, subtitles.move_start_subtitle, amount=-amount, move_nereast=bool(session.CONFIG['timeline'].get('snap_move_nereast', False)), lane=subtitles.speaker_lane(getattr(self.timeline_widget, 'show_speaker_tracks', False)))
        timeline.update(self)
        left_panel.update(self)
        self.timeline_widget.setFocus(Qt.TabFocusReason)
        session.set_unsaved()


@shortcut('add_step_subtitle_start', 'shortcuts.add_step_subtitle_start', ['7'])
def move_start_forward_subtitle_clicked(self):
    """Function to move starting position of selected subtitle forward"""
    if session.SUBTITLE.selected is not None:
        amount = step_amount(self)
        nudge(self, subtitles.move_start_subtitle, amount=amount, move_nereast=bool(session.CONFIG['timeline'].get('snap_move_nereast', False)), lane=subtitles.speaker_lane(getattr(self.timeline_widget, 'show_speaker_tracks', False)))
        timeline.update(self)
        left_panel.update(self)
        self.timeline_widget.setFocus(Qt.TabFocusReason)
        session.set_unsaved()


@shortcut('subtract_step_subtitle_end', 'shortcuts.subtract_step_subtitle_end', ['3'])
def move_end_back_subtitle_clicked(self):
    """Function to move ending position of selected subtitle backwards"""
    if session.SUBTITLE.selected is not None:
        amount = step_amount(self)
        nudge(self, subtitles.move_end_subtitle, amount=-amount)
        timeline.update(self)
        left_panel.update(self)
        self.timeline_widget.setFocus(Qt.TabFocusReason)
        session.set_unsaved()


@shortcut('add_step_subtitle_end', 'shortcuts.add_step_subtitle_end', ['9'])
def move_end_forward_subtitle_clicked(self):
    """Function to move ending position of selected subtitle forward"""
    if session.SUBTITLE.selected is not None:
        amount = step_amount(self)
        nudge(self, subtitles.move_end_subtitle, amount=amount)
        timeline.update(self)
        left_panel.update(self)
        self.timeline_widget.setFocus(Qt.TabFocusReason)
        session.set_unsaved()


def timeline_cursor_back_frame_clicked(self):
    """Function to move cursor one frame backward"""
    self.preview_panel_player.frameBackStep()
    self.timeline_widget.setFocus(Qt.TabFocusReason)
    session.set_unsaved()


def timeline_cursor_next_frame_clicked(self):
    """Function to move cursor one frame forward"""
    self.preview_panel_player.frameStep()
    self.timeline_widget.setFocus(Qt.TabFocusReason)
    session.set_unsaved()


def next_start_to_current_position_button_clicked(self):
    """Function to move cursor one frame backward"""
    subtitles.next_start_to_current_position(position=session.SUBTITLE.position or 0)
    timeline.update(self)
    left_panel.update(self)
    self.timeline_widget.setFocus(Qt.TabFocusReason)
    session.set_unsaved()


def last_end_to_current_position_button_clicked(self):
    """Function to move last ending position of selected subtitle to current cursor position"""
    subtitles.last_end_to_current_position(position=session.SUBTITLE.position or 0)
    timeline.update(self)
    left_panel.update(self)
    self.timeline_widget.setFocus(Qt.TabFocusReason)
    session.set_unsaved()


def last_start_to_current_position_button_clicked(self):
    """Function to move last starting position subtitle to current cursor position"""
    subtitles.last_start_to_current_position(position=session.SUBTITLE.position or 0)
    timeline.update(self)
    left_panel.update(self)
    self.timeline_widget.setFocus(Qt.TabFocusReason)
    session.set_unsaved()


def last_start_last_end_to_current_position_button_clicked(self):
    """Function to move starting position subtitle to current cursor position"""
    subtitles.subtitle_start_to_current_position(position=session.SUBTITLE.position or 0)
    subtitles.last_end_to_current_position(position=(session.SUBTITLE.position or 0) - .001)
    timeline.update(self)
    left_panel.update(self)
    self.timeline_widget.setFocus(Qt.TabFocusReason)
    session.set_unsaved()


def next_start_next_end_to_current_position_button_clicked(self):
    """Function to move ending position subtitle to current cursor position"""
    subtitles.subtitle_end_to_current_position(position=session.SUBTITLE.position or 0)
    subtitles.next_start_to_current_position(position=session.SUBTITLE.position or 0)
    timeline.update(self)
    left_panel.update(self)
    self.timeline_widget.setFocus(Qt.TabFocusReason)
    session.set_unsaved()


def next_end_to_current_position_button_clicked(self):
    """Function to move next ending position to current cursor position"""
    subtitles.next_end_to_current_position(position=session.SUBTITLE.position or 0)
    timeline.update(self)
    left_panel.update(self)
    self.timeline_widget.setFocus(Qt.TabFocusReason)
    session.set_unsaved()


def change_playback_speed_clicked(self):
    """Function to call when playback speed button is clicked"""
    if not self.change_playback_speed.isChecked():
        session.CONFIG['playback_speed'] = 1.0
        self.preview_panel_player.update_speed()
    update_playback_speed_buttons(self, animate=True)
    self.timeline_widget.setFocus(Qt.TabFocusReason)


def change_playback_speed_decrease_clicked(self):
    """Function to call when playback speed decrease button is clicked"""
    self.change_playback_speed_slider.setValue(self.change_playback_speed_slider.value() - 10)
    session.CONFIG['playback_speed'] = self.change_playback_speed_slider.value() / 100.0
    self.preview_panel_player.update_speed()
    update_playback_speed_buttons(self)
    self.timeline_widget.setFocus(Qt.TabFocusReason)


def change_playback_speed_slider(self):
    """Function to call when playback speed slider button is changed"""
    session.CONFIG['playback_speed'] = self.change_playback_speed_slider.value() / 100.0
    self.preview_panel_player.update_speed()
    update_playback_speed_buttons(self)
    self.timeline_widget.setFocus(Qt.TabFocusReason)


def change_playback_speed_increase_clicked(self):
    """Function to call when playback speed increase button is clicked"""
    self.change_playback_speed_slider.setValue(self.change_playback_speed_slider.value() + 10)
    session.CONFIG['playback_speed'] = self.change_playback_speed_slider.value() / 100.0
    self.preview_panel_player.update_speed()
    update_playback_speed_buttons(self)
    self.timeline_widget.setFocus(Qt.TabFocusReason)


def repeat_playback_clicked(self):
    session.CONFIG['repeat_activated'] = self.repeat_playback.isChecked()
    session.REPEAT_DURATION_BUFFER = []
    update_playback_repeat_buttons(self, animate=True)
    self.timeline_widget.setFocus(Qt.TabFocusReason)


def repeat_playback_duration_changed(self):
    """Function to call when playback repeat duration is changed"""
    session.CONFIG['playback_repeat_duration'] = self.repeat_playback_duration.value()
    session.REPEAT_DURATION_BUFFER = []
    timeline.update(self)


def repeat_playback_times_changed(self):
    """Function to call when playback repeat number of times is changed"""
    session.CONFIG['playback_repeat_times'] = self.repeat_playback_times.value()
    session.REPEAT_DURATION_BUFFER = []
    timeline.update(self)
    self.timeline_widget.setFocus(Qt.TabFocusReason)


def playercontrols_properties_panel_tabwidget_subtitles_update_widgets(self):
    self.playercontrols_properties_panel_tabwidget_subtitles_selected_subtitle_border_color_button.setStyleSheet('background-color: {color};'.format(color=session.CONFIG['timeline'].get('selected_subtitle_border_color', '#cc3e5363')))
    self.playercontrols_properties_panel_tabwidget_subtitles_selected_subtitle_fill_color_button.setStyleSheet('background-color: {color};'.format(color=session.CONFIG['timeline'].get('selected_subtitle_fill_color', '#cc3e5363')))
    self.playercontrols_properties_panel_tabwidget_subtitles_selected_subtitle_text_color_button.setStyleSheet('background-color: {color};'.format(color=session.CONFIG['timeline'].get('selected_subtitle_text_color', '#ffffffff')))
    self.playercontrols_properties_panel_tabwidget_subtitles_subtitle_border_color_button.setStyleSheet('background-color: {color};'.format(color=session.CONFIG['timeline'].get('subtitle_border_color', '#ff6a7483')))
    self.playercontrols_properties_panel_tabwidget_subtitles_subtitle_fill_color_button.setStyleSheet('background-color: {color};'.format(color=session.CONFIG['timeline'].get('subtitle_fill_color', '#ccb8cee0')))
    self.playercontrols_properties_panel_tabwidget_subtitles_subtitle_text_color_button.setStyleSheet('background-color: {color};'.format(color=session.CONFIG['timeline'].get('subtitle_text_color', '#ff304251')))
    self.playercontrols_properties_panel_tabwidget_subtitles_subtitle_arrow_normal_button.setStyleSheet('background-color: {color};'.format(color=session.CONFIG['timeline'].get('subtitle_arrow_color', '#ff969696')))
    self.playercontrols_properties_panel_tabwidget_subtitles_selected_subtitle_arrow_normal_button.setStyleSheet('background-color: {color};'.format(color=session.CONFIG['timeline'].get('selected_subtitle_arrow_color', '#ff969696')))
    self.playercontrols_properties_panel_tabwidget_waveform_border_color_button.setStyleSheet('background-color: {color};'.format(color=session.CONFIG['timeline'].get('waveform_border_color', '#ff153450')))
    self.playercontrols_properties_panel_tabwidget_waveform_fill_color_button.setStyleSheet('background-color: {color};'.format(color=session.CONFIG['timeline'].get('waveform_fill_color', '#cc153450')))
    self.playercontrols_properties_panel_tabwidget_background_grid_color_button.setStyleSheet('background-color: {color};'.format(color=session.CONFIG['timeline'].get('grid_color', '#336a7483')))
    self.playercontrols_properties_panel_tabwidget_background_time_text_color_button.setStyleSheet('background-color: {color};'.format(color=session.CONFIG['timeline'].get('time_text_color', '#b8b8cee0')))
    self.playercontrols_properties_panel_tabwidget_background_cursor_color_button.setStyleSheet('background-color: {color};'.format(color=session.CONFIG['timeline'].get('cursor_color', '#ccff0000')))


def show_or_hide_playercontrols_properties_panel(self):
    """Function to show playercontrol properties panel"""
    panel_width = 365
    if self.playercontrols_properties_panel_toggle.isChecked():
        self.playercontrols_properties_panel_placeholder.setGeometry(self.playercontrols_widget.width() - panel_width, 5, panel_width, 180)
        self.playercontrols_properties_panel.setGeometry(0, 56, self.playercontrols_properties_panel_placeholder.width(), 140)
        # self.playercontrols_properties_panel_toggle.setGeometry(self.playercontrols_widget_bottom_right_corner.x(), self.playercontrols_widget_bottom_right_corner.y() + 100, self.playercontrols_widget_bottom_right_corner.width(), self.playercontrols_widget_bottom_right_corner.height())
    else:
        self.playercontrols_properties_panel_placeholder.setGeometry(self.playercontrols_widget.width() - panel_width, 5, panel_width, 80)
        self.playercontrols_properties_panel.setGeometry(0, 56, self.playercontrols_properties_panel_placeholder.width(), 140)
        # self.playercontrols_properties_panel_toggle.setGeometry(self.playercontrols_widget_bottom_right_corner.x(), self.playercontrols_widget_bottom_right_corner.y(), self.playercontrols_widget_bottom_right_corner.width(), self.playercontrols_widget_bottom_right_corner.height())


def playercontrols_properties_panel_toggle_pressed(self):
    playercontrols_properties_panel_tabwidget_subtitles_update_widgets(self)
    show_or_hide_playercontrols_properties_panel(self)


def playercontrols_properties_panel_tabwidget_subtitles_subtitle_border_color_button_clicked(self):
    """Function to show qcolordialog to choose subtitle border color"""
    color = QColorDialog.getColor(options=QColorDialog.ShowAlphaChannel)
    if color.isValid():
        session.CONFIG['timeline']['subtitle_border_color'] = color.name(1)
    playercontrols_properties_panel_tabwidget_subtitles_update_widgets(self)
    self.timeline_widget.update()


def playercontrols_properties_panel_tabwidget_subtitles_subtitle_fill_color_button_clicked(self):
    """Function to show qcolordialog to choose subtitle fill color"""
    color = QColorDialog.getColor(options=QColorDialog.ShowAlphaChannel)
    if color.isValid():
        session.CONFIG['timeline']['subtitle_fill_color'] = color.name(1)
    playercontrols_properties_panel_tabwidget_subtitles_update_widgets(self)
    self.timeline_widget.update()


def playercontrols_properties_panel_tabwidget_subtitles_subtitle_text_color_button_clicked(self):
    """Function to show qcolordialog to choose subtitle text color"""
    color = QColorDialog.getColor(options=QColorDialog.ShowAlphaChannel)
    if color.isValid():
        session.CONFIG['timeline']['subtitle_text_color'] = color.name(1)
    playercontrols_properties_panel_tabwidget_subtitles_update_widgets(self)
    self.timeline_widget.update()


def playercontrols_properties_panel_tabwidget_subtitles_selected_subtitle_border_color_button_clicked(self):
    """Function to show qcolordialog to choose selected subtitle border color"""
    color = QColorDialog.getColor(options=QColorDialog.ShowAlphaChannel)
    if color.isValid():
        session.CONFIG['timeline']['selected_subtitle_border_color'] = color.name(1)
    playercontrols_properties_panel_tabwidget_subtitles_update_widgets(self)
    self.timeline_widget.update()


def playercontrols_properties_panel_tabwidget_subtitles_selected_subtitle_fill_color_button_clicked(self):
    """Function to show qcolordialog to choose selected subtitle fill color"""
    color = QColorDialog.getColor(options=QColorDialog.ShowAlphaChannel)
    if color.isValid():
        session.CONFIG['timeline']['selected_subtitle_fill_color'] = color.name(1)
    playercontrols_properties_panel_tabwidget_subtitles_update_widgets(self)
    self.timeline_widget.update()


def playercontrols_properties_panel_tabwidget_subtitles_selected_subtitle_text_color_button_clicked(self):
    """Function to show qcolordialog to choose selected subtitle text color"""
    color = QColorDialog.getColor(options=QColorDialog.ShowAlphaChannel)
    if color.isValid():
        session.CONFIG['timeline']['selected_subtitle_text_color'] = color.name(1)
    playercontrols_properties_panel_tabwidget_subtitles_update_widgets(self)
    self.timeline_widget.update()


def playercontrols_properties_panel_tabwidget_subtitles_subtitle_arrow_normal_button_clicked(self):
    """Function to show qcolordialog to choose selected subtitle arrow color"""
    color = QColorDialog.getColor(options=QColorDialog.ShowAlphaChannel)
    if color.isValid():
        session.CONFIG['timeline']['subtitle_arrow_color'] = color.name(1)
    playercontrols_properties_panel_tabwidget_subtitles_update_widgets(self)
    self.timeline_widget.update()


def playercontrols_properties_panel_tabwidget_subtitles_selected_subtitle_arrow_normal_button_clicked(self):
    """Function to show qcolordialog to choose selected selected subtitle arrow color"""
    color = QColorDialog.getColor(options=QColorDialog.ShowAlphaChannel)
    if color.isValid():
        session.CONFIG['timeline']['selected_subtitle_arrow_color'] = color.name(1)
    playercontrols_properties_panel_tabwidget_subtitles_update_widgets(self)
    self.timeline_widget.update()


def playercontrols_properties_panel_tabwidget_waveform_border_color_button_clicked(self):
    """Function to show qcolordialog to choose waveform border color"""
    color = QColorDialog.getColor(options=QColorDialog.ShowAlphaChannel)
    if color.isValid():
        for available_zoom in session.VIDEO['waveform']:
            if session.VIDEO['waveform'][available_zoom].get('qimages', []):
                session.VIDEO['waveform'][available_zoom]['qimages'] = []
        session.CONFIG['timeline']['waveform_border_color'] = color.name(1)
        self.thread_get_qimages.border_color = session.CONFIG['timeline'].get('waveform_border_color', '#ff153450')
        self.thread_get_qimages.fill_color = session.CONFIG['timeline'].get('waveform_fill_color', '#cc153450')
        self.thread_get_qimages.start(QThread.IdlePriority)
    playercontrols_properties_panel_tabwidget_subtitles_update_widgets(self)
    self.timeline_widget.update()


def playercontrols_properties_panel_tabwidget_waveform_fill_color_button_clicked(self):
    """Function to show qcolordialog to choose waveform fill color"""
    color = QColorDialog.getColor(options=QColorDialog.ShowAlphaChannel)
    if color.isValid():
        for available_zoom in session.VIDEO['waveform']:
            if session.VIDEO['waveform'][available_zoom].get('qimages', []):
                session.VIDEO['waveform'][available_zoom]['qimages'] = []
        session.CONFIG['timeline']['waveform_fill_color'] = color.name(1)
        self.thread_get_qimages.border_color = session.CONFIG['timeline'].get('waveform_border_color', '#ff153450')
        self.thread_get_qimages.fill_color = session.CONFIG['timeline'].get('waveform_fill_color', '#cc153450')
        self.thread_get_qimages.start(QThread.IdlePriority)
    playercontrols_properties_panel_tabwidget_subtitles_update_widgets(self)
    self.timeline_widget.update()


def playercontrols_properties_panel_tabwidget_background_grid_color_button_clicked(self):
    """Function to show qcolordialog to choose background start color"""
    color = QColorDialog.getColor(options=QColorDialog.ShowAlphaChannel)
    if color.isValid():
        session.CONFIG['timeline']['grid_color'] = color.name(1)
    playercontrols_properties_panel_tabwidget_subtitles_update_widgets(self)
    self.timeline_widget.update()


def playercontrols_properties_panel_tabwidget_background_time_text_color_button_clicked(self):
    """Function to show qcolordialog to choose background end color"""
    color = QColorDialog.getColor(options=QColorDialog.ShowAlphaChannel)
    if color.isValid():
        session.CONFIG['timeline']['time_text_color'] = color.name(1)
    playercontrols_properties_panel_tabwidget_subtitles_update_widgets(self)
    self.timeline_widget.update()


def playercontrols_properties_panel_tabwidget_background_cursor_color_button_clicked(self):
    """Function to show qcolordialog to choose background end color"""
    color = QColorDialog.getColor(options=QColorDialog.ShowAlphaChannel)
    if color.isValid():
        session.CONFIG['timeline']['cursor_color'] = color.name(1)
    playercontrols_properties_panel_tabwidget_subtitles_update_widgets(self)
    self.timeline_widget.update()


def send_text_to_last_subtitle_button_clicked(self):
    """Function to call when send text to last subtitle is clicked"""
    if session.SUBTITLE.selected is not None:
        if self.left_panel_subtitleslist_textedit.textCursor().position():
            pos = self.left_panel_subtitleslist_textedit.textCursor().position()
            last_text, next_text = (half.strip() for half in subtitle_text_editor.halves(self.left_panel_subtitleslist_textedit, pos))
            subtitles.send_text_to_last_subtitle(selected_subtitle=session.SUBTITLE.selected, last_text=last_text, next_text=next_text)
        elif self.left_panel_subtitleslist_translation_textedit.textCursor().position():
            pos = self.left_panel_subtitleslist_translation_textedit.textCursor().position()
            last_text = self.left_panel_subtitleslist_translation_textedit.toPlainText()[:pos].strip()
            next_text = self.left_panel_subtitleslist_translation_textedit.toPlainText()[pos:].strip()
            subtitles.send_translated_text_to_last_subtitle(selected_subtitle=session.SUBTITLE.selected, last_text=last_text, next_text=next_text)
        timeline.update(self)
        left_panel.update(self)
        self.timeline_widget.setFocus(Qt.TabFocusReason)
        session.set_unsaved()


def send_text_to_next_subtitle_button_clicked(self):
    """Function to call when send text to last subtitle is clicked"""
    if session.SUBTITLE.selected is not None:
        if self.left_panel_subtitleslist_textedit.textCursor().position():
            pos = self.left_panel_subtitleslist_textedit.textCursor().position()
            last_text, next_text = (half.strip() for half in subtitle_text_editor.halves(self.left_panel_subtitleslist_textedit, pos))
            subtitles.send_text_to_next_subtitle(selected_subtitle=session.SUBTITLE.selected, last_text=last_text, next_text=next_text)
        elif self.left_panel_subtitleslist_translation_textedit.textCursor().position():
            pos = self.left_panel_subtitleslist_translation_textedit.textCursor().position()
            last_text = self.left_panel_subtitleslist_translation_textedit.toPlainText()[:pos].strip()
            next_text = self.left_panel_subtitleslist_translation_textedit.toPlainText()[pos:].strip()            
            subtitles.send_translated_text_to_next_subtitle(selected_subtitle=session.SUBTITLE.selected, last_text=last_text, next_text=next_text)
        timeline.update(self)
        left_panel.update(self)
        self.timeline_widget.setFocus(Qt.TabFocusReason)
        session.set_unsaved()


def send_text_to_last_subtitle_and_slice_button_clicked(self):
    """Function to call when send text to last subtitle is clicked"""
    if session.SUBTITLE.selected is not None:
        pos = self.left_panel_subtitleslist_textedit.textCursor().position()
        last_text, next_text = (half.strip() for half in subtitle_text_editor.halves(self.left_panel_subtitleslist_textedit, pos))
        subtitles.send_text_to_last_subtitle(selected_subtitle=session.SUBTITLE.selected, last_text=last_text, next_text=next_text)
        subtitles.subtitle_start_to_current_position(position=session.SUBTITLE.position or 0)
        subtitles.last_end_to_current_position(position=(session.SUBTITLE.position or 0) - .001)
        timeline.update(self)
        left_panel.update(self)
        self.timeline_widget.setFocus(Qt.TabFocusReason)
        session.set_unsaved()



def send_text_to_next_subtitle_and_slice_button_clicked(self):
    """Function to call when send text to last subtitle is clicked"""
    if session.SUBTITLE.selected is not None:
        pos = self.left_panel_subtitleslist_textedit.textCursor().position()
        last_text, next_text = (half.strip() for half in subtitle_text_editor.halves(self.left_panel_subtitleslist_textedit, pos))
        subtitles.send_text_to_next_subtitle(selected_subtitle=session.SUBTITLE.selected, last_text=last_text, next_text=next_text)
        subtitles.subtitle_end_to_current_position(position=session.SUBTITLE.position or 0)
        subtitles.next_start_to_current_position(position=session.SUBTITLE.position or 0)
        timeline.update(self)
        left_panel.update(self)
        self.timeline_widget.setFocus(Qt.TabFocusReason)
        session.set_unsaved()


def music_voice_separation_activate_button_clicked(self):
    self.music_voice_separation_activate_button.setEnabled(False)
    self.music_voice_separation_activate_button.setText('...')
    self.music_voice_separation_thread.filename = session.VIDEO['filepath']
    self.music_voice_separation_thread.start()


def music_voice_separation_menu(self, global_pos):
    """The separators there are for the open video, when the default is the
    built-in one and an add-on separates too: picking one separates this video
    again with it, the default staying as it is."""
    from subtitld.modules import addons
    from subtitld.modules.addons.provider import TASK_AUDIO_SEPARATE

    manager = addons.get_manager()
    providers = manager.providers_for_task(TASK_AUDIO_SEPARATE)
    default = manager.default_for_task(TASK_AUDIO_SEPARATE)
    if default is None or not default.is_builtin or not any(not provider.is_builtin for provider in providers):
        return
    if not session.VIDEO or not session.VIDEO.get('filepath'):
        return
    providers.sort(key=lambda provider: (not provider.is_builtin, provider.display_name.lower()))
    current = (session.VIDEO.get('music_voice_separation') or {}).get('provider') or default.id
    running = self.music_voice_separation_thread.running

    menu = QMenu(self.music_voice_separation_box)
    title = menu.addAction(_('playercontrols.separate_with'))
    title.setEnabled(False)
    for provider in providers:
        action = menu.addAction(provider.display_name)
        action.setCheckable(True)
        action.setChecked(provider.id == current)
        action.setEnabled(not running)
        action.triggered.connect(lambda _checked=False, provider=provider: music_voice_separation_separate_with(self, provider))
    menu.exec(global_pos)


def music_voice_separation_separate_with(self, provider):
    thread = self.music_voice_separation_thread
    thread.filename = session.VIDEO['filepath']
    thread.separate_with(provider)
    if thread.running:
        self._separation_run_name = provider.display_name
        music_voice_separation_run_progress(self, 0.0)


def music_voice_separation_run_progress(self, value):
    """How far the separator has got shows as a bar along the knob's bottom;
    its tooltip names the separator."""
    self.music_voice_separation_box.set_progress(value)
    self.music_voice_separation_box.setToolTip(_('playercontrols.separating_with').format(
        name=getattr(self, '_separation_run_name', '')))


def music_voice_separation_opening_progress(self, value):
    """The separation run when a video is opened: its progress on the knob too."""
    self._separation_run_name = self.music_voice_separation_thread.separator_name
    music_voice_separation_run_progress(self, value)


def music_voice_separation_run_ended(self):
    self.music_voice_separation_box.set_progress(None)
    self.music_voice_separation_box.setToolTip('')


def music_voice_separation_run_error(self, message):
    music_voice_separation_run_ended(self)
    QMessageBox.warning(self, _('playercontrols.music_voice_separation'),
                        _('playercontrols.separation_failed').format(name=getattr(self, '_separation_run_name', ''), message=message))


def music_voice_separation_drop_tracks(self):
    """Take the separated background and vocals out of the player."""
    audio_device = self.preview_panel_player._audio_device
    for name in ('background_sound', 'vocals_sound'):
        track = getattr(audio_device, name, None)
        if track is not None and track in audio_device.tracks:
            audio_device.tracks.remove(track)


def music_voice_separation_close(self):
    """The project was closed: its video's sound, whole and separated, out
    of the player, and nothing more comes for it."""
    self.music_voice_separation_thread.stop()
    music_voice_separation_drop_tracks(self)
    audio_device = self.preview_panel_player._audio_device
    track = getattr(audio_device, 'original_track', None)
    if track is not None and track in audio_device.tracks:
        audio_device.tracks.remove(track)
    audio_device.original_track = audio_device.background_sound = audio_device.vocals_sound = None
    music_voice_separation_run_ended(self)


def music_voice_separation_music_icon_clicked(self):
    if not 'volume' in session.VIDEO.get('music_voice_separation', {}):
        session.VIDEO['music_voice_separation']['volume'] = .5    
    session.VIDEO['music_voice_separation']['volume'] -= .05
    music_voice_separation_slider_update(self)
    music_voice_separation_buttons_update(self)

def music_voice_separation_box_update(self):
    self.music_voice_separation_box.setEnabled(bool(session.VIDEO.get('music_voice_separation', {})))
    music_voice_separation_slider_update(self)
    music_voice_separation_buttons_update(self)

def music_voice_separation_voice_icon_clicked(self):
    if not 'volume' in session.VIDEO.get('music_voice_separation', {}):
        session.VIDEO['music_voice_separation']['volume'] = .5
    session.VIDEO['music_voice_separation']['volume'] += .05
    music_voice_separation_slider_update(self)
    music_voice_separation_buttons_update(self)

def music_voice_separation_buttons_update(self):
    self.music_voice_separation_voice_icon.setEnabled(session.VIDEO.get('music_voice_separation', {}).get('volume', .5) < 1.0)
    self.music_voice_separation_music_icon.setEnabled(session.VIDEO.get('music_voice_separation', {}).get('volume', .5) > 0.0)

def music_voice_separation_slider_update(self):
    self.music_voice_separation_slider.setValue(int(session.VIDEO.get('music_voice_separation', {}).get('volume', .5) * 100))
    self.music_voice_separation_slider.setProperty('class', 'middle' if session.VIDEO.get('music_voice_separation', {}).get('volume', .5) == .5 else '')
    self.music_voice_separation_slider.style().unpolish(self.music_voice_separation_slider)
    self.music_voice_separation_slider.style().polish(self.music_voice_separation_slider)

def music_voice_separation_slider_changed(self):
    new_volume = self.music_voice_separation_slider.value() / 100.0
    if session.VIDEO.get('music_voice_separation', False):
        session.VIDEO['music_voice_separation']['volume'] = new_volume
    if not isinstance(session.CONFIG.get('videoplayer'), dict):
        session.CONFIG['videoplayer'] = {}
    session.CONFIG['videoplayer']['music_voice_separation_volume'] = new_volume
    session.set_unsaved()

    music_voice_separation_buttons_update(self)
    # the timelines draw the background and the voice as loud as they play
    if hasattr(self, 'timeline_widget'):
        self.timeline_widget._waveforms_changed()

    audio_device = self.preview_panel_player._audio_device
    original_track = getattr(audio_device, 'original_track', None)
    background_sound = getattr(audio_device, 'background_sound', None)
    vocals_sound = getattr(audio_device, 'vocals_sound', None)
    if original_track is None or background_sound is None or vocals_sound is None:
        return

    if session.VIDEO['music_voice_separation']['volume'] == .5:
        original_track.enabled = True
        background_sound.enabled = False
        vocals_sound.enabled = False
        self.music_voice_separation_slider.setProperty('class', 'middle')
        self.music_voice_separation_slider.style().unpolish(self.music_voice_separation_slider)
        self.music_voice_separation_slider.style().polish(self.music_voice_separation_slider)

        # At neutral we're playing the original mix as-is. Dubs sit on
        # top at full volume — matches behavior before the separation
        # slider was introduced.
        background_volume = 1.0
    else:
        original_track.enabled = False
        background_sound.enabled = True
        vocals_sound.enabled = True
        self.music_voice_separation_slider.setProperty('class', '')
        self.music_voice_separation_slider.style().unpolish(self.music_voice_separation_slider)
        self.music_voice_separation_slider.style().polish(self.music_voice_separation_slider)

        background_volume = 1 if session.VIDEO['music_voice_separation']['volume'] < .5 else (1 - ((session.VIDEO['music_voice_separation']['volume'] - .5) * 2))
        voice_volume = 1 if session.VIDEO['music_voice_separation']['volume'] > .5 else (session.VIDEO['music_voice_separation']['volume'] * 2)

        background_sound.gain = background_volume
        vocals_sound.gain = voice_volume

    # Dubs ride the background gain: at neutral / "music only" they
    # play full, at "voice only" they fade out so the user can hear the
    # isolated original vocals without the dubbed version on top.
    if hasattr(audio_device, 'set_dub_separation_gain'):
        audio_device.set_dub_separation_gain(background_volume)


def timeline_waveform_style_button_clicked(self):
    style, opacity = timeline_shapes.waveform_setting()
    styles = timeline_shapes.WAVEFORM_STYLES
    session.CONFIG['waveform'] = {'style': styles[(styles.index(style) + 1) % len(styles)], 'opacity': round(opacity * 100)}
    update_waveform_style_button(self)
    waveform_combobox = getattr(self, 'global_panel_waveform_style_combobox', None)     # the same setting there
    if waveform_combobox is not None:
        waveform_combobox.combobox.setCurrentIndex(max(0, waveform_combobox.combobox.findData(session.CONFIG['waveform']['style'])))
    self.timeline_widget.update()
    vtimeline_panel = getattr(self, 'vtimeline_panel', None)
    if vtimeline_panel is not None:
        vtimeline_panel.scroll.canvas.update()


def update_waveform_style_button(self):
    """The waveform key's icon (from the stylesheet, by its style property) and tooltip: the current style."""
    style = timeline_shapes.waveform_setting()[0]
    button = self.timeline_waveform_style_button
    button.setProperty('waveform_style', style)
    button.style().unpolish(button)
    button.style().polish(button)
    button.setToolTip('{}: {}'.format(_('global_panel.waveform_style'), _(f'global_panel.waveform_style_{style}')))


def timeline_show_speaker_color_button_clicked(self):
    self.timeline_widget.show_speaker_color = self.timeline_show_speaker_color_button.isChecked()
    session.CONFIG['timeline']['show_speaker_color'] = self.timeline_show_speaker_color_button.isChecked()
    self.timeline_widget.update()


def timeline_show_speaker_tracks_button_clicked(self):
    self.timeline_widget.show_speaker_tracks = self.timeline_show_speaker_tracks_button.isChecked()
    session.CONFIG['timeline']['show_speaker_tracks'] = self.timeline_show_speaker_tracks_button.isChecked()
    self.timeline_widget.update()


def show_kind(self, kind):
    """Cues of `kind` (or the audio clips) on the timeline again, if they were hidden: one was just made."""
    if cue_kinds.shown(kind):
        return
    cue_kinds.set_shown(kind, True)
    button = getattr(self, f'timeline_show_{kind}s_button', None)
    if button is not None:
        button.setChecked(True)
    self.timeline_widget._apply_geometry()
    self.timeline_widget.update()


def timeline_show_kind_button_clicked(self, kind, checked):
    """Show or hide a kind of cue on the timeline (or the audio clips): its band and its cues,
    which the mouse no longer takes while hidden."""
    cue_kinds.set_shown(kind, checked)
    selected = session.SUBTITLE.selected
    if kind == cue_kinds.SUBTITLE:
        # The selected one stays so: the subtitles list still has it. A split on the timeline is over.
        if not checked:
            self.timeline_widget.is_smart_splicing = False
            slice_selected_subtitle_button_update(self)
    elif not checked and isinstance(selected, dict) and cue_kinds.kind_of(selected) == kind:
        session.SUBTITLE.selected = None
    self.timeline_widget._apply_geometry()
    self.timeline_widget.update()


@shortcut('timeline_escape_action', 'shortcuts.timeline_escape_action', ['Escape'])
def escape_actions(self):
    if self.timeline_widget.is_smart_splicing:
        self.timeline_widget.is_smart_splicing = False
        self.timeline_widget.update()
    slice_selected_subtitle_button_update(self)


def translate(self):
    self.snap_button_label.setText(_('playercontrols.snap'))
    self.step_button.setText(_('playercontrols.step'))
    self.grid_button.setText(_('playercontrols.grid'))

    self.send_text_to_last_subtitle_button.setToolTip(_('playercontrols.send_text_to_last_subtitle'))
    self.send_text_to_last_subtitle_and_slice_button.setToolTip(_('playercontrols.send_text_to_last_subtitle_and_slice'))
    self.send_text_to_next_subtitle_button.setToolTip(_('playercontrols.send_text_to_next_subtitle'))
    self.send_text_to_next_subtitle_and_slice_button.setToolTip(_('playercontrols.send_text_to_next_subtitle_and_slice'))
    self.slice_selected_subtitle_button.setToolTip(_('playercontrols.slice_selected_subtitle'))
    self.merge_next_selected_subtitle_button.setToolTip(_('playercontrols.merge_next_selected_subtitle'))
    self.merge_back_selected_subtitle_button.setToolTip(_('playercontrols.merge_back_selected_subtitle'))
    self.playercontrols_handle_button.setToolTip(_('playercontrols.resize_handle'))
    self.last_end_to_current_position_button.setToolTip(_('playercontrols.last_end_to_current_position'))
    self.last_start_to_current_position_button.setToolTip(_('playercontrols.last_start_to_current_position'))
    self.last_start_last_end_to_current_position_button.setToolTip(_('playercontrols.last_start_last_end_to_current_position'))
    self.next_start_next_end_to_current_position_button.setToolTip(_('playercontrols.next_start_next_end_to_current_position'))
    self.next_end_to_current_position_button.setToolTip(_('playercontrols.next_end_to_current_position'))
    self.next_start_to_current_position_button.setToolTip(_('playercontrols.next_start_to_current_position'))
    self.change_playback_speed.setToolTip(_('playercontrols.change_playback_speed'))
    self.change_playback_speed_decrease.setToolTip(_('playercontrols.change_playback_speed_decrease'))
    self.change_playback_speed_increase.setToolTip(_('playercontrols.change_playback_speed_increase'))
    self.playercontrols_play_from_beginning_button.setToolTip(_('playercontrols.play_from_beginning'))
    self.playercontrols_playpause_button.setToolTip(_('playercontrols.playpause'))
    self.playercontrols_play_from_last_start_button.setToolTip(_('playercontrols.play_from_last_start'))
    self.playercontrols_play_from_next_start_button.setToolTip(_('playercontrols.play_from_next_start'))
    self.repeat_playback.setToolTip(_('playercontrols.repeat_playback'))
    self.add_mark_button.setToolTip(_('shortcuts.add_mark_to_current_position'))
    self.add_title_button.setToolTip(_('shortcuts.add_title_to_current_position'))
    self.add_video_layer_button.setToolTip(_('shortcuts.add_video_layer_to_current_position'))
    self.gap_add_subtitle_button.setToolTip(_('playercontrols.gap_add_subtitle'))
    self.gap_remove_subtitle_button.setToolTip(_('playercontrols.gap_remove_subtitle'))
    self.add_subtitle_button.setToolTip(_('playercontrols.add_subtitle'))
    self.add_subtitle_starting_from_last.setToolTip(_('playercontrols.add_subtitle_starting_from_last'))
    self.add_subtitle_and_play.setToolTip(_('playercontrols.add_subtitle_and_play'))
    self.add_subtitle_to_next_start.setToolTip(_('playercontrols.add_subtitle_to_next_start'))
    self.remove_selected_subtitle_button.setToolTip(_('playercontrols.remove_selected_subtitle'))
    self.timelinescrolling_none_button.setToolTip(_('playercontrols.timelinescrolling_none'))
    self.timelinescrolling_page_button.setToolTip(_('playercontrols.timelinescrolling_page'))
    self.timelinescrolling_follow_button.setToolTip(_('playercontrols.timelinescrolling_follow'))
    self.snap_button.setToolTip(_('playercontrols.snap'))
    self.snap_limits_button.setToolTip(_('playercontrols.snap_limits'))
    self.snap_grid_button.setToolTip(_('playercontrols.snap_grid'))
    self.snap_move_button.setToolTip(_('playercontrols.snap_move'))
    self.snap_move_nereast_button.setToolTip(_('playercontrols.snap_move_nereast'))
    self.move_start_back_subtitle.setToolTip(_('playercontrols.move_start_back_subtitle'))
    self.move_start_forward_subtitle.setToolTip(_('playercontrols.move_start_forward_subtitle'))
    self.move_backward_subtitle.setToolTip(_('playercontrols.move_backward_subtitle'))
    self.timeline_cursor_back_frame.setToolTip(_('playercontrols.timeline_cursor_back_frame'))
    self.timeline_cursor_next_frame.setToolTip(_('playercontrols.timeline_cursor_next_frame'))
    self.move_forward_subtitle.setToolTip(_('playercontrols.move_forward_subtitle'))
    self.move_end_back_subtitle.setToolTip(_('playercontrols.move_end_back_subtitle'))
    self.move_end_forward_subtitle.setToolTip(_('playercontrols.move_end_forward_subtitle'))
    self.grid_button.setToolTip(_('playercontrols.grid'))
    self.onset_button.setToolTip(_('playercontrols.onset_tooltip'))
    self.grid_frames_button.setToolTip(_('playercontrols.grid_frames'))
    self.grid_seconds_button.setToolTip(_('playercontrols.grid_seconds'))
    self.grid_shot_changes_button.set_progress(self.grid_shot_changes_button.progress)   # its tooltip, with the progress if any
    self.step_button.setToolTip(_('playercontrols.step'))
    for unit, label in (('Frames', _('units.frames')), ('Seconds', _('units.seconds'))):
        self.step_unit.setItemText(self.step_unit.findData(unit), label)
    self.zoomin_button.setToolTip(_('playercontrols.zoom_in'))
    self.zoomout_button.setToolTip(_('playercontrols.zoom_out'))
    update_waveform_style_button(self)
    self.timeline_show_speaker_color_button.setToolTip(_('playercontrols.timeline_show_speaker_color'))
    self.timeline_show_speaker_tracks_button.setToolTip(_('playercontrols.timeline_show_speaker_tracks'))
    self.timeline_show_subtitles_button.setToolTip(_('playercontrols.timeline_show_subtitles'))
    self.timeline_show_audio_clips_button.setToolTip(_('playercontrols.timeline_show_audio_clips'))
    self.timeline_show_marks_button.setToolTip(_('playercontrols.timeline_show_marks'))
    self.timeline_show_titles_button.setToolTip(_('playercontrols.timeline_show_titles'))
    self.timeline_show_videos_button.setToolTip(_('playercontrols.timeline_show_video_layers'))
    self.playercontrols_record_button.setToolTip(_('record_button.tooltip'))
    # The transcript switch's tooltip depends on whether an engine is installed.
    _update_record_mode_buttons(self)


