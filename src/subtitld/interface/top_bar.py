import logging
import pathlib
import os
import datetime

import math

from PySide6.QtWidgets import QHBoxLayout, QPushButton, QWidget, QSizePolicy, QLabel, QSpacerItem, QGraphicsOpacityEffect, QFileDialog, QDialog, QCheckBox, QRadioButton, QButtonGroup, QApplication
from PySide6.QtCore import Qt, QObject, QPropertyAnimation, QEasingCurve, QSize, Signal, QEvent, Property, QPointF
from PySide6.QtGui import QPainter, QColor, QRadialGradient

import subtitld
from subtitld.interface import theme
from subtitld.interface import utils
from subtitld.interface.translation import _

from subtitld.modules import session
from subtitld.modules import file_io
from subtitld.modules import utils as modules_utils

log = logging.getLogger(__name__)


class _SaveWaveOverlay(QWidget):
    """Radial wave that ripples outward from a point when the document is
    saved. Painted on a transparent overlay covering the host (e.g., the main
    window) — transparent for mouse so it never blocks input. Tracks the host
    via an event filter so geometry stays in sync on resize."""

    def __init__(self, host, color='#5de845'):
        super().__init__(host)
        self._host = host
        self._progress = 0.0
        self._origin = QPointF(0.0, 0.0)
        self._max_radius = 0.0
        self._wave_width = 360.0  # ring thickness — keep wide for a soft sweep
        self._color = QColor(color)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setGeometry(host.rect())
        host.installEventFilter(self)
        self._anim = QPropertyAnimation(self, b'progress', self)
        self._anim.setDuration(1100)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.finished.connect(self.hide)
        self.hide()

    def _get_progress(self):
        return self._progress

    def _set_progress(self, value):
        self._progress = value
        self.update()

    progress = Property(float, _get_progress, _set_progress)

    def eventFilter(self, obj, event):
        if obj is self._host and event.type() == QEvent.Resize:
            self.setGeometry(self._host.rect())
        return False

    def trigger(self, origin_x, origin_y):
        self._origin = QPointF(float(origin_x), float(origin_y))
        w = self._host.width()
        h = self._host.height()
        # Distance to the farthest corner — the ring needs to reach there
        # before we stop drawing.
        corners = ((0, 0), (w, 0), (0, h), (w, h))
        self._max_radius = max(
            math.hypot(origin_x - cx, origin_y - cy) for cx, cy in corners
        )
        if self._max_radius <= 0.0:
            return
        self._anim.stop()
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self.setGeometry(self._host.rect())
        self.show()
        self.raise_()
        self._anim.start()

    def paintEvent(self, event):
        if self._progress <= 0.0 or self._progress >= 1.0 or self._max_radius <= 0.0:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        # Ring: the leading edge sweeps from origin to max_radius. The
        # envelope decays sharply near the end so the ring fades out as it
        # reaches the opposite edge instead of clipping.
        radius = self._max_radius * self._progress
        half = self._wave_width / 2.0

        envelope = (1.0 - self._progress) ** 1.5
        peak = QColor(self._color)
        peak.setAlphaF(0.20 * envelope)
        edge = QColor(self._color)
        edge.setAlphaF(0.0)

        outer = radius + half
        inner_stop = max(0.0, (radius - half) / outer) if outer > 0 else 0.0
        mid_stop = radius / outer if outer > 0 else 0.0

        gradient = QRadialGradient(self._origin, outer)
        gradient.setColorAt(0.0, edge)
        gradient.setColorAt(inner_stop, edge)
        gradient.setColorAt(mid_stop, peak)
        gradient.setColorAt(1.0, edge)
        painter.fillRect(self.rect(), gradient)
        painter.end()


def load(self):
    self.titleBar_left_container = QWidget(self)
    self.titleBar_left_container.setObjectName('titleBar_left_container')
    self.titleBar_left_container.setLayout(QHBoxLayout())
    self.titleBar_left_container.layout().setContentsMargins(0, 0, 0, 1)
    self.titleBar_left_container.layout().setSpacing(0)
    self.titleBar_left_container.setSizePolicy(QSizePolicy(QSizePolicy.MinimumExpanding, QSizePolicy.MinimumExpanding))
    self.titleBar_left_container.setAttribute(Qt.WA_StyledBackground, True)
    self.titleBar_left_container.opacity = QGraphicsOpacityEffect()
    self.titleBar_left_container.opacity.setOpacity(0)
    self.titleBar_left_container.setGraphicsEffect(self.titleBar_left_container.opacity)
    self.titleBar_left_container.setEnabled(False)    # unseen until a project opens: nothing to click either
    self.titleBar_left_container.animation = QPropertyAnimation(self.titleBar_left_container, b'pos')
    self.titleBar_left_container.animation.setEasingCurve(QEasingCurve.OutQuint)
    
    self.titleBar.layout().setAlignment(Qt.AlignTop)
    self.titleBar.setFixedHeight(37)
    self.titleBar.setObjectName('titleBar')
    self.titleBar.setAttribute(Qt.WA_StyledBackground, True)

    self.app_save_wave = _SaveWaveOverlay(self)

    def _trigger_save_wave():
        save_btn = getattr(self, 'titleBar_left_save_button', None)
        if save_btn is None:
            return
        origin = save_btn.mapTo(self, save_btn.rect().center())
        self.app_save_wave.trigger(origin.x(), origin.y())

    self._trigger_save_wave = _trigger_save_wave
    session._save_success_callbacks.append(_trigger_save_wave)

    # The frameless window supplies its own min/max/close buttons. Haiku's
    # native decorator provides them instead, so there is nothing to restyle.
    if hasattr(self.titleBar, 'minBtn'):
        # Rearrange icons to top
        self.titleBar.layout().setAlignment(self.titleBar.minBtn, Qt.AlignTop)
        self.titleBar.layout().setAlignment(self.titleBar.maxBtn, Qt.AlignTop)
        self.titleBar.layout().setAlignment(self.titleBar.closeBtn, Qt.AlignTop)

        # Min/Max/Close are QAbstractButton subclasses (qframelesswindow) painted
        # manually — they don't pick up QSS. Their defaults are black-on-dark,
        # so the hover state (low-alpha black overlay) is invisible against our
        # titleBar. Apply the app's light palette and a very subtle white-overlay
        # hover/press tint so the buttons react gently.
        def _paint_buttons(_name=None):
            _icon_color = theme.color('#77b8cee0')
            _hover_bg = theme.color(QColor(255, 255, 255, 6))
            _pressed_bg = theme.color(QColor(255, 255, 255, 12))
            for _btn in (self.titleBar.minBtn, self.titleBar.maxBtn):
                _btn.setNormalColor(_icon_color)
                _btn.setHoverColor(_icon_color)
                _btn.setPressedColor(_icon_color)
                _btn.setHoverBackgroundColor(_hover_bg)
                _btn.setPressedBackgroundColor(_pressed_bg)

            # qframelesswindow's SvgTitleBarButton.paintEvent drops the alpha of the
            # configured icon color (it calls QColor.name() which is RGB-only), so
            # the close button's dimming has to live in the SVG itself via
            # stroke-opacity. The colour still tints the stroke so hover/press tints
            # work — share the same `_icon_color` as min/max for consistency.
            self.titleBar.closeBtn.setIcon(theme.graphic('titleBar_close.svg'))
            self.titleBar.closeBtn.setNormalColor(_icon_color)
            self.titleBar.closeBtn.setHoverColor(_icon_color)
            self.titleBar.closeBtn.setPressedColor(_icon_color)
            self.titleBar.closeBtn.setHoverBackgroundColor(_hover_bg)
            self.titleBar.closeBtn.setPressedBackgroundColor(_pressed_bg)

        _paint_buttons()
        theme.notifier.changed.connect(_paint_buttons)

    # Remove spacer
    for i in range(self.titleBar.layout().count()):
        item = self.titleBar.layout().itemAt(i)
        if isinstance(item, QSpacerItem):
            self.titleBar.layout().removeItem(item)

    # Add our bar
    self.titleBar.layout().insertWidget(0, self.titleBar_left_container)

    class titleBar_left_save_button(QPushButton):
        def update_state(widget):
            widget.setProperty(
                'class',
                'unsaved' if session.UNSAVED else 'saved'
            )
            widget.style().unpolish(widget)
            widget.style().polish(widget)
            super().update()

    self.titleBar_left_save_button = titleBar_left_save_button(self)
    self.titleBar_left_save_button.setObjectName('titleBar_left_save_button')
    self.titleBar_left_save_button.setProperty('class', 'saved')
    self.titleBar_left_save_button.setIconSize(QSize(16, 16))
    self.titleBar_left_save_button.setFixedWidth(50)
    self.titleBar_left_save_button.setFixedHeight(36)     # the bar's full height, over its bottom line, as the export tab
    self.titleBar_left_save_button.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Maximum))
    self.titleBar_left_save_button.clicked.connect(lambda: toppanel_save_button_clicked(self))
    session._unsaved_change_callbacks.append(self.titleBar_left_save_button.update_state)
    self.titleBar_left_container.layout().addWidget(self.titleBar_left_save_button, alignment=Qt.AlignLeft | Qt.AlignTop)

    # Save is gated on the USFX background extractor: if the user hits
    # Save while dubs/FLAC/waveform are still inside the original zip,
    # the new USFX writer would try to re-zip files that don't exist on
    # disk yet. Disabling the button is the simplest, most predictable
    # answer — and the auto-restore on `finished` keeps the UI honest
    # without a manual "saved-once-extraction-done" handler elsewhere.
    try:
        from subtitld.modules.signals import SIGNALS as _SESSION_SIGNALS

        def _on_extraction_started():
            self.titleBar_left_save_button.setEnabled(False)
            self.titleBar_left_save_button.setToolTip(_('top_bar.save_busy'))

        def _on_extraction_finished():
            self.titleBar_left_save_button.setEnabled(True)
            self.titleBar_left_save_button.setToolTip(_('top_bar.save'))

        # Keep refs so Qt doesn't drop the lambda-like callbacks.
        self._save_extraction_started_slot = _on_extraction_started
        self._save_extraction_finished_slot = _on_extraction_finished
        _SESSION_SIGNALS.usfx_background_load_started.connect(_on_extraction_started)
        _SESSION_SIGNALS.usfx_background_load_finished.connect(_on_extraction_finished)
    except Exception:
        pass

    class titleBar_left_export_button(QPushButton):
        clicked = Signal()
        def __init__(widget, parent=None):
            super().__init__(parent)
            widget.setObjectName('titleBar_left_export_button')
            widget.setLayout(QHBoxLayout())
            # widget.setAttribute(Qt.WA_LayoutOnEntireRect, True)
            widget.setAutoFillBackground(True)
            widget.layout().setContentsMargins(0, 0, 0, 0)
            widget.layout().setSpacing(0)
            widget.setMinimumWidth(48)        # the icon and the slant; quick export, when shown, widens it
            widget.setSizePolicy(QSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed))
            widget_icon = QLabel()
            widget_icon.setObjectName('titleBar_left_export_button_icon')
            widget_icon.setFixedSize(QSize(36, 36))
            widget.layout().addWidget(widget_icon, 0, alignment=Qt.AlignLeft)
            # widget.layout().addSpacing(10)

        def sizeHint(widget):
            return widget.layout().sizeHint() if widget.layout() else super().sizeHint()

        def minimumSizeHint(widget):
            return widget.layout().minimumSize() if widget.layout() else super().minimumSizeHint()
        
        # def enterEvent(widget, event):
        #     widget.setProperty('class', 'hover')
        #     widget.style().unpolish(widget)
        #     widget.style().polish(widget)
        #     super().enterEvent(event)
        
        # def leaveEvent(widget, event):
        #     widget.setProperty('class', 'normal')
        #     widget.style().unpolish(widget)
        #     widget.style().polish(widget)
        #     super().leaveEvent(event)
        
        # def mousePressEvent(widget, event):
        #     if event.button() == Qt.LeftButton:
        #         widget.setProperty('class', 'pressed')
        #         widget.style().unpolish(widget)
        #         widget.style().polish(widget)
        #         widget.clicked.emit()

    self.titleBar_left_export_button = titleBar_left_export_button(self)
    self.titleBar_left_export_button.clicked.connect(lambda: toppanel_export_button_clicked(self))
    self.titleBar_left_container.layout().addWidget(self.titleBar_left_export_button, 0)

    self.titleBar_left_export_quick_button = QPushButton('SRT')
    self.titleBar_left_export_quick_button.setObjectName('titleBar_left_export_quick_button')
    self.titleBar_left_export_quick_button.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Maximum))
    self.titleBar_left_export_quick_button.clicked.connect(lambda: toppanel_export_quick_button_clicked(self))
    self.titleBar_left_export_quick_button.setFixedHeight(14)
    self.titleBar_left_export_quick_button.setVisible(False)
    self.titleBar_left_export_button.layout().addWidget(self.titleBar_left_export_quick_button, 1)

    def _refresh_quick_export_button():
        info = session.LAST_EXPORT
        if info and info.get('extension'):
            self.titleBar_left_export_quick_button.setText(info['extension'].upper())
            self.titleBar_left_export_quick_button.setToolTip(_('top_bar.quick_export').format(path=info['filepath']))
            self.titleBar_left_export_quick_button.setVisible(True)
        else:
            self.titleBar_left_export_quick_button.setVisible(False)
        self.titleBar_left_export_button.adjustSize()
        self.titleBar_left_export_button.updateGeometry()

    self._refresh_quick_export_button = _refresh_quick_export_button
    session._last_export_callbacks.append(_refresh_quick_export_button)
    _refresh_quick_export_button()

    self.titleBar_left_information_container = QWidget(self)
    self.titleBar_left_information_container.setObjectName('titleBar_left_information_container')
    self.titleBar_left_information_container.setSizePolicy(QSizePolicy(QSizePolicy.MinimumExpanding, QSizePolicy.MinimumExpanding))
    self.titleBar_left_information_container.setLayout(QHBoxLayout())
    self.titleBar_left_information_container.layout().setContentsMargins(10, 0, 0, 0)
    self.titleBar_left_container.layout().addWidget(self.titleBar_left_information_container)

    self.titleBar_left_information_label = QLabel(self)
    self.titleBar_left_information_label.setObjectName('titleBar_left_information_label')
    self.titleBar_left_information_label.setAlignment(Qt.AlignCenter)
    self.titleBar_left_information_label.setSizePolicy(QSizePolicy(QSizePolicy.MinimumExpanding, QSizePolicy.MinimumExpanding))
    self.titleBar_left_information_container.layout().addWidget(self.titleBar_left_information_label, 1)
    self.titleBar_left_information_label.setText('<b>filename.usf</b><br /><small>subtitle format</small>')

    self.tilteBar_subtitld_label = QLabel(self)
    self.tilteBar_subtitld_label.setObjectName('tilteBar_subtitld_label')
    self.tilteBar_subtitld_label.setFixedHeight(36)
    # self.tilteBar_subtitld_label.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.MinimumExpanding))
    self.titleBar.layout().insertWidget(1, self.tilteBar_subtitld_label, alignment=Qt.AlignRight | Qt.AlignVCenter)
    # The mark before the name. Its file is 11 px tall; Qt takes the @2x one
    # beside it on a high-DPI screen. On the light look its bar is dark
    # (subtitld_mark_light.png), as subtitld.cc's favicon draws it.
    def _set_mark(_name=None):
        mark = os.path.join(session.PATH_SUBTITLD_GRAPHICS,
                            'subtitld_mark_light.png' if theme.is_light() else 'subtitld_mark.png')
        self.tilteBar_subtitld_label.setText(
            f'<img src="{mark}" width="13" height="11" style="vertical-align: middle">'
            f'&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;<b>SUBTITLD</b>&nbsp; v{subtitld.__version__}')

    _set_mark()
    theme.notifier.changed.connect(_set_mark)

    # Close the project: in the version tab, before the mark, while the
    # pointer is on the title bar and a project is open. The tab widens to
    # its left to take it, so the mark and the name stay where they are.
    self.titleBar_close_project_button = QPushButton(self.tilteBar_subtitld_label)
    self.titleBar_close_project_button.setObjectName('titleBar_close_project_button')
    self.titleBar_close_project_button.setIconSize(QSize(16, 16))
    self.titleBar_close_project_button.setFixedSize(QSize(22, 22))
    self.titleBar_close_project_button.move(21, 7)
    self.titleBar_close_project_button.setVisible(False)
    self.titleBar_close_project_button.clicked.connect(lambda: _close_project_clicked(self))
    self._title_bar_hover = _TitleBarHover(self)
    self.titleBar.installEventFilter(self._title_bar_hover)


def update(self):
    filename = _('top_bar.untitled_file')
    filepath = pathlib.Path(session.VIDEO.get('filepath', '')).parent
    if (session.SUBTITLE.filepath or ''):
        filename = pathlib.Path(session.SUBTITLE.filepath or '').name
        filepath = pathlib.Path(session.SUBTITLE.filepath or '').parent
            
    self.titleBar_left_information_label.setText(f'<small>{filepath}</small><br /><b>{filename}</b>')


def show(self):
    update(self)
    # Opacity = 1 immediately — see preview_panel.show() for rationale.
    self.titleBar_left_container.opacity.setOpacity(1.0)
    self.titleBar_left_container.setEnabled(True)
    # animate_element keeps it from painting until the slide's first tick.
    utils.animate_element(self.titleBar_left_container.animation, duration=1000, effect='slide_from_left')


def hide(self):
    """No project is open: the save and export tabs go, and so does Close."""
    self.titleBar_left_container.opacity.setOpacity(0)
    self.titleBar_left_container.setEnabled(False)
    show_close_project_button(self, False)


class _TitleBarHover(QObject):
    """The pointer on the title bar shows the Close button, while a project is open."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Enter:
            window = self.window
            show_close_project_button(window, window.central_widget.layout().currentWidget() is not window.start_screen)
        elif event.type() == QEvent.Leave:
            show_close_project_button(self.window, False)
        return False


def show_close_project_button(self, shown):
    button = self.titleBar_close_project_button
    if button.isVisible() == shown:
        return
    button.setVisible(shown)
    label = self.tilteBar_subtitld_label
    label.setProperty('project_close', shown)
    # Polishing it again keeps a label's old padding: its style sheet set again takes the new one.
    label.setStyleSheet(label.styleSheet())


def _close_project_clicked(self):
    from subtitld.interface import startscreen
    startscreen.close_project(self)


def translate(self):
    self.titleBar_left_save_button.setToolTip(_('top_bar.save'))
    self.titleBar_left_export_button.setToolTip(_('top_bar.export'))
    self.titleBar_close_project_button.setToolTip(_('top_bar.close_project'))


def _show_save_error_dialog(window, path, detail):
    """Friendly error dialog when the async USFX writer reports failure.
    The atomic-rename guarantee means the on-disk file (if any) is
    still the previous good version — so the message frames it as
    "save did not land" rather than "your project is now broken"."""
    dialog = utils.SimpleDialog(window, title=_('top_bar.save_error_title'))
    msg = QLabel(_('top_bar.save_error_message').format(filepath=path or ''))
    msg.setWordWrap(True)
    dialog.content.layout().addWidget(msg)
    if detail:
        detail_label = QLabel(str(detail))
        detail_label.setWordWrap(True)
        detail_label.setProperty('class', 'dialog_detail')
        dialog.content.layout().addWidget(detail_label)
    if hasattr(dialog, 'reject_button'):
        dialog.reject_button.hide()
    dialog.exec()


def toppanel_save_button_clicked(self, after=None):
    """Save the project as USFX. Prompts for a path the first time (or when
    the current file isn't .usfx); subsequent clicks save in place.
    `after` is called once it is saved; not if it wasn't."""
    # Defensive guard: the button is also disabled by the signal-wired
    # gate in `load()`, but if a keyboard shortcut or programmatic click
    # ever bypasses that path while the background extractor is still
    # streaming dubs/FLAC/waveform out of the original zip, the USFX
    # writer would re-zip half-extracted assets. Bail early.
    extractor = getattr(session, 'USFX_BACKGROUND_LOAD', None)
    if extractor is not None and extractor.isRunning():
        return

    usfx_filter = session.LIST_OF_SUPPORTED_SUBTITLE_EXTENSIONS['USFX']['description'] + ' (*.usfx)'

    current_filepath = session.SUBTITLE.filepath or ''
    needs_dialog = not current_filepath or not current_filepath.lower().endswith('.usfx')

    if needs_dialog:
        suggested_dir = os.path.dirname(current_filepath) if current_filepath else os.path.dirname(session.VIDEO.get('filepath', ''))
        base_source = current_filepath or session.VIDEO.get('filepath', '')
        suggested_filename = (os.path.splitext(os.path.basename(base_source))[0] or 'subtitle') + '.usfx'
        suggested = os.path.join(suggested_dir, suggested_filename)

        filedialog = QFileDialog.getSaveFileName(parent=self, caption='Save subtitle', dir=suggested, filter=usfx_filter)
        if not filedialog[0]:
            return
        filepath = filedialog[0]
        if not filepath.lower().endswith('.usfx'):
            filepath += '.usfx'
        session.SUBTITLE.filepath = filepath

    session.FORMAT['format'] = 'USFX'

    self.titleBar_left_save_button.setEnabled(False)
    session.set_unsaved(False)
    session.AUTOSAVE_BACKUP_DIRTY = False

    def _on_save_done(_path, success, _error):
        self.titleBar_left_save_button.setEnabled(True)
        if success:
            session.add_to_recent_files(session.SUBTITLE.filepath, session.VIDEO.get('filepath', ''))
            session.persist_current_playback_position()
            from subtitld.interface import recent_cards
            recent_cards.remember(self)
            session.notify_save_success()
            # Re-render the title bar so the path/filename labels pick
            # up `session.SUBTITLE.filepath` (just set by the
            # save-as dialog above). Without this, a first-time save
            # leaves the title showing the parent dir + "Untitled".
            update(self)
            if after is not None:
                after()
        else:
            # Atomic-rename guarantees the original .usfx on disk is
            # untouched — but the in-memory document is still unsaved.
            # Flag it and tell the user explicitly so they know the
            # last save did NOT land.
            session.set_unsaved(True)
            _show_save_error_dialog(self, _path, _error)

    file_io.save_file_async(
        session.SUBTITLE.filepath,
        'USFX',
        session.CONFIG['selected_language'],
        on_done=_on_save_done,
        parent=self,
    )


def toppanel_export_button_clicked(self):
    """Open the unified export dialog, then prompt for a save path filtered to
    the chosen format and run the appropriate exporter."""
    from subtitld.interface.export_dialog import ExportDialog
    from subtitld.modules import bounce as _bounce

    has_background = _bounce._background_audio_path() is not None
    has_vocals = _bounce._vocals_audio_path() is not None
    last = session.LAST_EXPORT or {}
    initial_category = last.get('category')

    dialog = ExportDialog(parent=self,
                          has_background=has_background,
                          has_vocals=has_vocals,
                          initial_category=initial_category,
                          audio_engine=getattr(self.preview_panel_player, '_audio_device', None))
    config = dialog.exec_and_get_values()
    if not config:
        return

    fmt = config.get('format')
    category = config.get('category')

    extensions = []
    description = fmt
    if category == 'subtitles' and fmt in session.LIST_OF_SUPPORTED_SUBTITLE_EXTENSIONS:
        info = session.LIST_OF_SUPPORTED_SUBTITLE_EXTENSIONS[fmt]
        extensions = info['extensions']
        description = info['description']
    elif category == 'subtitles' and fmt in session.LIST_OF_PICTURE_SUBTITLE_EXTENSIONS:
        # VobSub and PGS: pictures, written by the export alone.
        info = session.LIST_OF_PICTURE_SUBTITLE_EXTENSIONS[fmt]
        extensions = info['extensions']
        description = info['description']
    elif category == 'subtitles' and fmt in session.LIST_OF_WRITE_ONLY_SUBTITLE_EXTENSIONS:
        # TextST, in a .m2ts: written by the export alone.
        info = session.LIST_OF_WRITE_ONLY_SUBTITLE_EXTENSIONS[fmt]
        extensions = info['extensions']
        description = info['description']
    elif category == 'video' and fmt in session.LIST_OF_SUPPORTED_VIDEO_EXPORT_EXTENSIONS:
        info = session.LIST_OF_SUPPORTED_VIDEO_EXPORT_EXTENSIONS[fmt]
        extensions = info['extensions']
        description = info['description']
    elif category in ('audio', 'video') and fmt in session.LIST_OF_SUPPORTED_AUDIO_EXPORT_EXTENSIONS:
        info = session.LIST_OF_SUPPORTED_AUDIO_EXPORT_EXTENSIONS[fmt]
        extensions = info['extensions']
        description = info['description']
    elif category == 'documents' and fmt in session.LIST_OF_SUPPORTED_EXPORT_EXTENSIONS:
        info = session.LIST_OF_SUPPORTED_EXPORT_EXTENSIONS[fmt]
        extensions = info['extensions']
        description = info['description']
    elif category == 'project' and fmt in session.LIST_OF_SUPPORTED_PROJECT_EXTENSIONS:
        info = session.LIST_OF_SUPPORTED_PROJECT_EXTENSIONS[fmt]
        extensions = info['extensions']
        description = info['description']
    elif category == 'marks':
        # The marks as chapters or a marker list (modules.chapters).
        from subtitld.modules import chapters
        if fmt in chapters.FORMATS:
            extensions = chapters.FORMATS[fmt]['extensions']
            description = chapters.FORMATS[fmt]['description']

    if not extensions:
        return

    file_filter = description + ' (' + ' '.join(f'*.{e}' for e in extensions) + ')'

    suggested_dir = os.path.dirname((session.SUBTITLE.filepath or '') or session.VIDEO.get('filepath', ''))
    base = os.path.basename((session.SUBTITLE.filepath or '') or session.VIDEO.get('filepath', '')) or 'subtitle'
    suggested = os.path.join(suggested_dir, os.path.splitext(base)[0] + '.' + extensions[0])
    # The project is named after its video: an export of the video's own kind
    # would be offered the video's name, and written over it.
    beside = os.path.join(suggested_dir, os.path.splitext(base)[0] + '-subtitld.' + extensions[0])
    if _bounce.is_open_video(suggested):
        suggested = beside

    # Force Qt's own dialog (not the native GTK/portal one): this save picker
    # opens right after the frameless modal ExportDialog is dismissed, and on
    # X11 the native dialog frequently fails to map while that modal grab is
    # still releasing — the symptom being "the export save dialog never shows".
    while True:
        filedialog = QFileDialog.getSaveFileName(parent=self, caption=f'Export {fmt}', dir=suggested, filter=file_filter, options=QFileDialog.Option.DontUseNativeDialog)
        if not filedialog[0]:
            return

        filepath = filedialog[0]
        if filepath.rsplit('.', 1)[-1].lower() not in extensions:
            filepath += f'.{extensions[0]}'
        if not _bounce.is_open_video(filepath):
            break
        suggested = beside                        # never over the open video: asked again
    selected_extension = filepath.rsplit('.', 1)[-1].lower()

    # Tell the user the click "took". The export dialog has already
    # closed itself (exec returned Accepted); re-show it as a busy
    # surface — same widget the user just clicked Export in, now
    # animated. Cleared by `_finish_export` on the worker's done
    # signal. See ExportDialog.enter_processing_state for the swap.
    try:
        dialog.enter_processing_state(_('export_dialog.processing').format(fmt=os.path.basename(filepath)))
    except Exception:
        # Translation key/dialog gone → fail open, keep the export
        # running headless rather than aborting on a UI glitch.
        pass

    def _finish_export(_path, success, error):
        try:
            dialog.finish_processing()
        except Exception:
            pass
        if not success:
            # Surface failures in the status bar instead of silently
            # dropping them. `session` has the notification hooks.
            try:
                session.notify_save_success  # smoke probe; reuse infra
            except Exception:
                pass
            # No dedicated export-error channel yet; logged so devs can
            # see what blew up. (A toast/banner would be nicer; punted to
            # a follow-up.)
            log.error('export failed: %s', error)
            return

    if category == 'video' and fmt in session.LIST_OF_SUPPORTED_VIDEO_EXPORT_EXTENSIONS:
        # The video written out with its subtitles inside it, as closed
        # captions: the picture copied (QuickTime) or re-encoded (MXF).
        captions = dict(config.get('captions') or {})
        captions.setdefault('speakers', (session.CONFIG.get('export_subtitles') or {}).get('speakers'))

        def _on_captions_done(path, success, error):
            if success:
                session.set_last_export({
                    'filepath': path,
                    'extension': selected_extension,
                    'category': category,
                    'format': fmt,
                    'audio_format': None,
                    'audio_config': None,
                    'captions': captions,
                })
            _finish_export(path, success, error)

        _bounce.captioned_video_async(filepath, fmt, captions, on_done=_on_captions_done, parent=self,
                                       audio_engine=getattr(self.preview_panel_player, '_audio_device', None),
                                       on_progress=dialog.show_progress)
        return

    if category in ('audio', 'video'):
        audio_config = config.get('audio_config') or {'mode': 'mixdown', 'include_background': False}
        engine = getattr(self.preview_panel_player, '_audio_device', None)

        def _on_bounce_done(path, success, error):
            if success:
                session.set_last_export({
                    'filepath': path,
                    'extension': selected_extension,
                    'category': category,
                    'format': fmt,
                    'audio_format': fmt,
                    'audio_config': audio_config,
                })
            _finish_export(path, success, error)

        _bounce.bounce_async(
            filepath, fmt, audio_config['mode'],
            audio_engine=engine,
            include_background=audio_config.get('include_background', False),
            on_done=_on_bounce_done,
            parent=self,
        )
        return

    if category == 'subtitles' and 'options' in config:
        session.FORMAT['options'] = config['options']
    elif category in ('documents', 'project', 'marks') and 'options' in config:
        # Added to what the subtitles were opened with (a frame rate...).
        session.FORMAT['options'] = dict(session.FORMAT.get('options') or {}, **config['options'])

    def _on_save_done(path, success, error):
        if success:
            session.set_last_export({
                'filepath': path,
                'extension': selected_extension,
                'category': category,
                'format': fmt,
                'audio_format': None,
                'audio_config': None,
                'options': config.get('options'),
            })
        _finish_export(path, success, error)

    file_io.save_file_async(
        filepath, fmt, session.CONFIG['selected_language'],
        on_done=_on_save_done,
        parent=self,
    )


def toppanel_export_quick_button_clicked(self):
    """Re-run the most recent export using its stored format/path. No dialogs."""
    info = session.LAST_EXPORT
    if not info or not info.get('filepath'):
        return

    filepath = info['filepath']
    category = info.get('category')

    if category == 'video' and info.get('format') in session.LIST_OF_SUPPORTED_VIDEO_EXPORT_EXTENSIONS:
        # A video with its captions in it, written again: off the main
        # thread, since FFmpeg rewrites the whole file.
        from subtitld.modules import bounce as _bounce
        _bounce.captioned_video_async(filepath, info['format'], info.get('captions') or {}, parent=self,
                                       audio_engine=getattr(self.preview_panel_player, '_audio_device', None))
        return

    if category in ('audio', 'video'):
        from subtitld.modules import bounce as _bounce
        audio_format = info.get('audio_format') or info.get('format')
        config = info.get('audio_config') or {'mode': 'mixdown', 'include_background': False}
        engine = getattr(self.preview_panel_player, '_audio_device', None)
        _bounce.bounce(filepath, audio_format, config['mode'],
                       audio_engine=engine,
                       include_background=config.get('include_background', False))
        return

    if info.get('options'):
        session.FORMAT['options'] = info['options']

    selected_format = info.get('format')
    if not selected_format:
        return
    file_io.save_file(filepath, selected_format, session.CONFIG['selected_language'])


class export_audio_dialog(utils.SimpleDialog):
    def __init__(self, parent=None, title='', is_mp4=False, has_background=False, has_vocals=False):
        super().__init__(parent, title)

        self.mode_group = QButtonGroup(self)
        self.mode_mixdown = QRadioButton(_('export_audio_dialog.mode_mixdown'))
        self.mode_stems = QRadioButton(_('export_audio_dialog.mode_stems'))
        self.mode_clips = QRadioButton(_('export_audio_dialog.mode_clips'))
        self.mode_background_only = QRadioButton(_('export_audio_dialog.mode_background_only'))
        self.mode_vocals_only = QRadioButton(_('export_audio_dialog.mode_vocals_only'))
        self.mode_mixdown.setChecked(True)
        for btn in (self.mode_mixdown, self.mode_stems, self.mode_clips,
                    self.mode_background_only, self.mode_vocals_only):
            self.mode_group.addButton(btn)
            self.content.layout().addWidget(btn)

        if is_mp4:
            self.mode_clips.setEnabled(False)

        self.mode_background_only.setEnabled(has_background)
        if not has_background:
            self.mode_background_only.setToolTip(_('export_audio_dialog.background_unavailable'))

        self.mode_vocals_only.setEnabled(has_vocals)
        if not has_vocals:
            self.mode_vocals_only.setToolTip(_('export_audio_dialog.vocals_unavailable'))

        self.include_background_checkbox = QCheckBox(_('export_audio_dialog.include_background'))
        self.include_background_checkbox.setEnabled(has_background)
        if not has_background:
            self.include_background_checkbox.setToolTip(_('export_audio_dialog.background_unavailable'))
        self.content.layout().addWidget(self.include_background_checkbox)

        # Hide the "include background" checkbox for the two pass-through modes
        # since mixing doesn't make sense when exporting a single track.
        def _refresh_checkbox_state():
            is_passthrough = self.mode_background_only.isChecked() or self.mode_vocals_only.isChecked()
            self.include_background_checkbox.setDisabled(is_passthrough or not has_background)
        for btn in (self.mode_mixdown, self.mode_stems, self.mode_clips,
                    self.mode_background_only, self.mode_vocals_only):
            btn.toggled.connect(_refresh_checkbox_state)

    def exec_and_get_values(self):
        if self.exec() == QDialog.Accepted:
            mode = 'mixdown'
            if self.mode_stems.isChecked():
                mode = 'stems'
            elif self.mode_clips.isChecked():
                mode = 'clips'
            elif self.mode_background_only.isChecked():
                mode = 'background_only'
            elif self.mode_vocals_only.isChecked():
                mode = 'vocals_only'
            return {
                'mode': mode,
                'include_background': self.include_background_checkbox.isChecked() and self.include_background_checkbox.isEnabled(),
            }
        return None


class export_usf_dialog(utils.SimpleDialog):
    def __init__(self, parent=None, title=''):
        super().__init__(parent, title)

        self.embed_images_checkbox = QCheckBox(_('export_usf_dialog.embed_speaker_images'))
        self.content.layout().addWidget(self.embed_images_checkbox)

        self.embed_dubs_checkbox = QCheckBox(_('export_usf_dialog.embed_audio_clips'))
        self.content.layout().addWidget(self.embed_dubs_checkbox)

    def exec_and_get_values(self):
        if self.exec() == QDialog.Accepted:
            return {
                'embed_speaker_images': self.embed_images_checkbox.isChecked(),
                'embed_audio_clips': self.embed_dubs_checkbox.isChecked(),
            }
        return None