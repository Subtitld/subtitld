import sys
import os
import argparse
import inspect
import logging

# The preview's subtitle renderer runs as this same program in a process of
# its own (interface.subtitle_renderer): nothing else of Subtitld is loaded.
if '--subtitle-render-worker' in sys.argv[1:]:
    from subtitld.interface import subtitle_render_worker
    sys.exit(subtitle_render_worker.main())

# The looks of a video's titles are measured and copied by this program too, a
# few processes of it (modules.title_from_look).
if '--title-look-worker' in sys.argv[1:]:
    from subtitld.modules import title_from_look
    sys.exit(title_from_look.main())

# Stretches of the preview with their video layers in them, made beside the
# window (modules.video_layer_bakes).
if '--video-layer-bake-worker' in sys.argv[1:]:
    from subtitld.modules import video_layer_bakes
    sys.exit(video_layer_bakes.main())

# A package's check of itself: does its Qt show these videos' picture?
# (modules/video_check). Nothing else of Subtitld is loaded either.
if sys.argv[1:2] == ['--video-check']:
    from subtitld.modules import video_check
    sys.exit(video_check.main(sys.argv[2:]))

# A theme's author checking their file (modules/theme_check): its problems,
# or what Subtitld reads in it, and a picture of it with --preview.
if sys.argv[1:2] == ['--check-theme']:
    from subtitld.modules import theme_check
    sys.exit(theme_check.main(sys.argv[2:]))

# Converting and checking subtitle files without a window (modules.cli):
# `subtitld convert`, `check`, `formats`, `presets`.
from subtitld.modules import cli
if cli.wants(sys.argv[1:]):
    sys.exit(cli.main())

from subtitld import __version__
from subtitld.modules import subtitldcc_links


def _existing_file(value):
    """A path on the command line, checked but not opened: argparse's
    FileType kept every file open, and Windows will not replace an open
    file, which is how a project is saved over itself."""
    if not os.path.isfile(value):
        raise argparse.ArgumentTypeError(f"can't open '{value}'")
    return os.path.abspath(value)


def _file_or_link(value):
    """A file (a path, or the file:// URI a desktop entry passes), or a
    subtitld:// link from subtitld.cc, followed once the window is up."""
    if subtitldcc_links.is_link(value):
        return value
    return _existing_file(subtitldcc_links.file_path(value))


# Before the heavy imports below (Qt): --version and --help
# answer at once, and exit without starting the app.
parser = argparse.ArgumentParser(prog='subtitld',
                                 description='Subtitld is a software to create, edit and transcribe subtitles',
                                 epilog='Without a window: subtitld convert, subtitld check, subtitld formats and '
                                        'subtitld presets (each with --help).')
parser.add_argument('file', type=_file_or_link, nargs='*', default=False,
                    help='The path for video or subtitle file, or a subtitld:// link from subtitld.cc')
parser.add_argument('--version', action='version', version=f'Subtitld {__version__}',
                    help='Prints the version of Subtitld and exits.')
parser.add_argument('--debug', action='store_true',
                    help="Shows diagnostic messages in the terminal: Subtitld's, Qt's, the add-ons' and "
                         "the subtitle renderer's. Without it, only warnings and errors.")
args = parser.parse_args()

# Quiet unless --debug, and the terminal left as it was found (modules/console).
# Before Qt and Chromium load: they read their settings from the environment once.
from subtitld.modules import console
console.configure(args.debug)
console.detach_from_terminal()
log = logging.getLogger('subtitld.main')
LINKS = [value for value in args.file or [] if subtitldcc_links.is_link(value)]
FILES = [value for value in args.file or [] if not subtitldcc_links.is_link(value)]

# Before anything loads PortAudio through ctypes (sounddevice): find the
# copy a snap or another bundle carries on LD_LIBRARY_PATH.
from subtitld.modules import library_path
library_path.install()

from PySide6.QtWidgets import QApplication, QWidget, QStackedLayout, QHBoxLayout, QLabel, QDialog, QMenu, QAbstractItemView, QComboBox, QAbstractScrollArea
from PySide6.QtGui import QFont, QFontDatabase, QGuiApplication, QShortcut, QKeySequence, QIcon
from PySide6.QtCore import QDir, QEvent, QObject, QTimer, Qt
# Haiku draws every window with its own native decorator (the yellow tab),
# which already provides minimise/zoom/close. Using the frameless window
# there would either hide that decorator or duplicate its buttons, so fall
# back to a plain QMainWindow and let the system draw the frame.
IS_HAIKU = sys.platform.startswith('haiku')
if IS_HAIKU:
    from PySide6.QtWidgets import QMainWindow as _MainWindowBase
else:
    from qframelesswindow import FramelessMainWindow as _MainWindowBase

from subtitld.interface import top_bar
from subtitld.interface import startscreen
from subtitld.interface import subtitldcc_open
from subtitld.interface import playercontrols
from subtitld.interface import appimage_prompt
from subtitld.interface import productionscreen
from subtitld.interface import actionmanager
from subtitld.interface import utils
from subtitld.interface import theme
from subtitld.interface import translation
from subtitld.interface.translation import _
# Imported for the side-effect of registering its ``@shortcut`` handler
# at module load time — `shortcuts.load(self, ...)` below picks it up
# from the global registry and wires the Ctrl+H / Ctrl+F binding.
from subtitld.interface import find_replace_dialog as _find_replace_dialog  # noqa: F401

from subtitld.modules import session
from subtitld.modules import config
from subtitld.modules import file_io
from subtitld.modules import link_handover
from subtitld.modules import shortcuts
from subtitld.modules import timeline_themes
from subtitld.modules import addons
from subtitld.modules.addons import registry as addons_registry
from subtitld.modules.addons.builtin import captions_provider as _captions_provider
from subtitld.modules.addons.builtin import edge_tts_provider as _edge_tts_provider
from subtitld.modules.addons.builtin import ffmpeg_separator_provider as _ffmpeg_separator_provider
from subtitld.modules.addons.builtin import gtts_provider as _gtts_provider
from subtitld.modules.addons.builtin import import_provider as _import_provider
from subtitld.modules.addons.builtin import screen_text_provider as _screen_text_provider
from subtitld.modules.addons.builtin import subtitles_provider as _subtitles_provider


def _set_class_icon(window):
    """Windows: Subtitld's icon on the window's class too, not only on the
    window. The taskbar asks the window for its icon as the button appears;
    started with a file, the app is busy opening it right then, the taskbar
    gives up waiting and takes the class's icon instead: Windows' generic
    one, as Qt looks for an IDI_ICON1 resource the PyInstaller build does
    not have. Before the window is shown, so the button never sees another."""
    if sys.platform != 'win32':
        return
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    user32.LoadImageW.restype = wintypes.HANDLE
    user32.LoadImageW.argtypes = (wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int,
                                  wintypes.UINT)
    user32.SetClassLongPtrW.restype = ctypes.c_void_p
    user32.SetClassLongPtrW.argtypes = (wintypes.HWND, ctypes.c_int, ctypes.c_void_p)
    IMAGE_ICON, LR_LOADFROMFILE = 1, 0x10
    SM_CXICON, SM_CYICON, SM_CXSMICON, SM_CYSMICON = 11, 12, 49, 50
    GCLP_HICON, GCLP_HICONSM = -14, -34
    path = os.path.join(session.PATH_SUBTITLD_GRAPHICS, 'subtitld.ico')
    hwnd = int(window.winId())
    for index, width, height in ((GCLP_HICON, SM_CXICON, SM_CYICON), (GCLP_HICONSM, SM_CXSMICON, SM_CYSMICON)):
        icon = user32.LoadImageW(None, path, IMAGE_ICON, user32.GetSystemMetrics(width),
                                 user32.GetSystemMetrics(height), LR_LOADFROMFILE)
        if icon:
            user32.SetClassLongPtrW(hwnd, index, icon)


class FileOpenFilter(QObject):
    """macOS (Finder) and Haiku (Tracker) open a file with an event, not on
    the command line. On the start screen it opens as the Open button opens
    it; with a project open, the window comes to the front instead, so the
    project is not replaced unasked. macOS sends subtitld:// links the same
    way."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window

    def eventFilter(self, watched, event):
        if event.type() != QEvent.FileOpen:
            return False
        url = event.url().toString()
        if subtitldcc_links.is_link(url):
            QTimer.singleShot(0, lambda: subtitldcc_open.open_link(self.window, url))
            return True
        path = event.file()
        if path and os.path.isfile(path):
            QTimer.singleShot(0, lambda: self.open(path))
        return True

    def open(self, path):
        window = self.window
        if window.central_widget.layout().currentWidget() is window.start_screen:
            startscreen.open_files(window, [path])
        else:
            window.raise_()
            window.activateWindow()


class RoundedPopups(QObject):
    """Menus and combo box lists are windows of their own: on a transparent
    window the stylesheet's 3px corners show, instead of square ones behind
    them."""

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind not in (QEvent.Polish, QEvent.Show) or not isinstance(watched, QWidget) or not watched.isWindow():
            return False
        is_list = watched.inherits('QComboBoxPrivateContainer')
        if kind == QEvent.Polish and (is_list or isinstance(watched, QMenu)):
            watched.setAttribute(Qt.WA_TranslucentBackground)
        elif kind == QEvent.Show and is_list:
            # a list dropping below its box is as wide as the box: widen it to its longest item, as a list
            # opening over the box was
            view = watched.findChild(QAbstractItemView)
            if view is not None:
                scrollbar = view.verticalScrollBar()
                need = view.sizeHintForColumn(0) + 2 * view.frameWidth() + 8 \
                    + (scrollbar.sizeHint().width() if scrollbar.isVisible() else 0)
                if watched.width() < need:
                    watched.resize(need, watched.height())
        return False


class WheelSkipsComboBoxes(QObject):
    """The mouse wheel over a combo box never changes its choice: it scrolls
    the panel the box is in, if any. The open list is a window of its own, so
    the wheel still scrolls it."""

    def eventFilter(self, watched, event):
        if event.type() != QEvent.Wheel or not isinstance(watched, QComboBox):
            return False
        parent = watched.parentWidget()
        while parent is not None and not isinstance(parent, QAbstractScrollArea):
            parent = parent.parentWidget()
        if parent is not None:
            delta = event.angleDelta()
            scrollbar = parent.horizontalScrollBar() if abs(delta.x()) > abs(delta.y()) else parent.verticalScrollBar()
            QApplication.sendEvent(scrollbar, event)
        return True


class Window(_MainWindowBase):
    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.setWindowTitle("Subtitld")
        session.CONFIG = config.Config()

        # The look picked in the global settings, or else the system's; a
        # change of the system's is followed while it is the one picked.
        theme.apply()
        self.setStyleSheet(theme.stylesheet())
        theme.notifier.changed.connect(lambda _name: self.setStyleSheet(theme.stylesheet()))
        QGuiApplication.instance().styleHints().colorSchemeChanged.connect(theme.system_changed)

        # The language picked in the global settings, or else the system's.
        # Set before any widget is built: some take their texts as they are.
        translation.set_language(translation.pick_language(session.CONFIG.get('interface_language')))

        # Normalise the add-ons config against the CONFIG that was just loaded
        # from disk. The manager seeds it too, but the manager is built back in
        # `main()` BEFORE this line runs, when `session.CONFIG` is still the
        # empty placeholder from `session.py` — so anything it did there was
        # written to a dict that this assignment throws away. `ensure_seeded`
        # is idempotent, and its one-shot migration is revision-guarded, so
        # calling it from both places is safe; this is the call that reaches
        # the dict `CONFIG.save()` actually writes back.
        addons_registry.ensure_seeded()

        # A timeline look no one picked or changed is the default theme's;
        # a theme drawn for the other look gives way to its counterpart.
        # A theme's look kept from before it drew marks and titles takes them.
        timeline_themes.catch_up()
        timeline_themes.use_default(theme.current()) or timeline_themes.follow_look(theme.current())

        self.autosave_backup_timer = QTimer(self)
        self.autosave_backup_timer.setInterval(int(session.CONFIG['autosave'].get('backup_interval', 300000)))
        self.autosave_backup_timer.timeout.connect(lambda: file_io.autosave_backup_timer_timeout())

        self.autosave_original_timer = QTimer(self)
        self.autosave_original_timer.setInterval(int(session.CONFIG['autosave'].get('original_interval', 300000)))
        self.autosave_original_timer.timeout.connect(lambda: file_io.autosave_original_timer_timeout())

        if IS_HAIKU:
            # No frameless base class here, so stand in for the `titleBar`
            # widget that top_bar.load() expects. It overlays the top of the
            # window; resizeEvent() keeps it full-width.
            self.titleBar = QWidget(self)
            self.titleBar.setLayout(QHBoxLayout())
            self.titleBar.layout().setContentsMargins(0, 0, 0, 0)
            self.titleBar.layout().setSpacing(0)

        top_bar.load(self)

        self.central_widget = QWidget(self)
        self.central_widget.setLayout(QStackedLayout())
        self.central_widget.layout().setContentsMargins(0, self.titleBar.minimumHeight(), 0, 0)
        self.setCentralWidget(self.central_widget)

        startscreen.load(self)
        try:
            productionscreen.load(self)
        except BaseException:
            # The add-ons panel is built first and starts its catalog fetch
            # at once. If a later panel fails, this half-built window is
            # destroyed with that QThread still running, and Qt aborts the
            # process over it, burying the real traceback: stop it first.
            addons_panel = getattr(self, 'left_panel_global_addons_panel', None)
            if addons_panel is not None:
                addons_panel.shutdown()
            raise

        shortcuts.load(self, session.CONFIG['shortcuts'])

        self.titleBar.raise_()
        _set_class_icon(self)
        self.showMaximized()

        # The files on the command line, which is how a file association
        # passes the one file double-clicked: opened as the Open button opens
        # them. A subtitle and its video, a video, or a .usfx (it names its
        # video) open at once; a subtitle alone asks for its video once the
        # start screen is up.
        # `load_productionscreen` itself runs `process_subtitles_file`
        # + `process_video_file` + `sync_subtitle_dubs`. Don't run them
        # here first — doing so would double the Phase 1 zip extract,
        # ffprobe, and USF parse on the main thread before the screen
        # transition. See the matching note in
        # `start_screen_recent_listwidget_item_clicked`.
        files = list(FILES)
        if not (files and startscreen.open_files(self, files, ask=False)):
            startscreen.show(self)
            if files:
                QTimer.singleShot(0, lambda: startscreen.open_files(self, files))
        # A link from subtitld.cc's "Open in Subtitld": a shared project,
        # with no file of it here (interface/subtitldcc_open.py).
        if LINKS:
            QTimer.singleShot(0, lambda: subtitldcc_open.open_link(self, LINKS[0]))

        # self.action_manager.register("open", "open_file", "Ctrl+O", self.open_file)
        # self.action_manager.register("save", "save_file", "Ctrl+S", self.save_file)
        
        # session.action_manager = actionmanager.ActionManager(parent=self.central_widget)

        # actionmanager.register(self, "play_pause", "play_pause", "Space", playercontrols_playpause_button_clicked(self))


        
        
        # qshortcut = QShortcut(QKeySequence("Space"), self)
        
        # qshortcut.activated.connect(lambda: playercontrols_playpause_button_clicked(self))

        # self.register_shortcut("Ctrl+O", self.open_button_clicked, self.title_widget_load_line_button, "Open")
        # self.register_shortcut("Ctrl+S", self.save_entities, None, "Save entities")
        # self.register_shortcut("Left", self.previous_button_clicked, self.previous_button, "Previous")
        # self.register_shortcut("Right", self.next_button_clicked, self.next_button, "Next")
        # self.register_shortcut("Esc", self.close, self.close_button, "Close window")
        # self.register_shortcut("1", lambda: self.type_button_clicked('blue'), self.blue_button, "Blue type")
        # self.register_shortcut("2", lambda: self.type_button_clicked('red'), self.red_button, "Red type")
        # self.register_shortcut("3", lambda: self.type_button_clicked('vip'), self.vip_button, "VIP type")
        # self.register_shortcut("4", lambda: self.type_button_clicked('noncombatant'), self.noncombatant_button, "Non combatant type")
        # self.register_shortcut("Space", playercontrols_playpause_button_clicked(self), self.playercontrols_playpause_button, "Play/Pause")


        # def register_shortcut(self, keyseq, handler, button, description):
        #     shortcut = QShortcut(QKeySequence(keyseq), self)
        #     shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
        #     shortcut.activated.connect(handler)

        #     if button:
        #         text = button.toolTip() or description or ""
        #         key_hint = f" ({keyseq})"
        #         if key_hint not in text:
        #             button.setToolTip(text + key_hint)
            
        #     return shortcut


        # def keyPressEvent(self, event):
        #     if event.key() == Qt.Key_Space:
        #         playercontrols_playpause_button_clicked(self)
                # self.player_widget.pause()
                # self.playercontrols_playpause_button.setChecked(not self.playercontrols_playpause_button.isChecked())
                # playercontrols.playercontrols_playpause_button_update(self)

        # if event.key() == Qt.Key_F1:
        #     playercontrols.add_subtitle_button_clicked(self)

        # if event.key() == Qt.Key_F12:
        #     playercontrols.add_subtitle_button_clicked(self)

        # if event.key() == Qt.Key_Z:
        #     if event.modifiers() == Qt.ControlModifier | Qt.ShiftModifier:
        #         history.history_redo()
        #     elif event.modifiers() == Qt.ControlModifier:
        #         history.history_undo()
        #     session.SUBTITLE.selected = None
        #     subtitles_panel.update_subtitles_panel_widget_vision_content(self)
        #     # self.properties.update_properties_widget(self)
        #     timeline.update(self)

        # if event.key() == Qt.Key_Left:
        #     self.player_widget.frameBackStep()

        # if event.key() == Qt.Key_Right:
        #     self.player_widget.frameStep()

        # methods = [name for name in dir(actionmanager) if callable(getattr(actionmanager, name))]

        # for name, fn in inspect.getmembers(actionmanager, inspect.ismethod):
        #     function_name = getattr(fn, "name", None)
        #     function_default_shortcut = getattr(fn, "default_shortcut", None)

        for name, fn in inspect.getmembers(actionmanager, inspect.isfunction):
            function_name = getattr(fn, "name", None)
            function_default_shortcut = getattr(fn, "default_shortcut", None)
        
        self.confirm_exit_dialog = confirm_exit_dialog(self)



        self.translate()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if IS_HAIKU and getattr(self, 'titleBar', None) is not None:
            # A plain QMainWindow does not lay the overlay out for us.
            self.titleBar.setGeometry(0, 0, self.width(), self.titleBar.height())

    def translate(self):
        startscreen.translate(self)
        productionscreen.translate(self)

        self.confirm_exit_dialog.set_title(_('confirm_exit_dialog.title'))
        self.confirm_exit_dialog.main_label.setText(_('confirm_exit_dialog.text'))
        self.confirm_exit_dialog.accept_button.setText(_('confirm_exit_dialog.save_button'))
        self.confirm_exit_dialog.reject_button.setText(_('confirm_exit_dialog.dont_save_button'))
        title_bar = getattr(self, 'titleBar', None)
        for name, key in (('minBtn', 'title_bar.minimize'), ('maxBtn', 'title_bar.maximize'), ('closeBtn', 'title_bar.close')):
            button = getattr(title_bar, name, None)
            if button is not None:
                button.setToolTip(_(key))
        # Icon-only buttons are named after their tooltips, in this language.
        utils.name_icon_buttons(self)
        

    def closeEvent(self, event):
        if session.UNSAVED:
            ret = self.confirm_exit_dialog.exec_()
            if ret:
                top_bar.toppanel_save_button_clicked(self)

        # self.thread_get_waveform.quit()
        # self.thread_get_qimages.quit()
        # # self.thread_extract_scene_time_positions.quit()
        # self.thread_generated_burned_video.quit()
        # self.thread_extract_waveform.quit()
        # if session.SUBTITLE.get('subtitle_filepath', False) and 'hash' in session.VIDEO:
        #     self.player_widget.grab().save(os.path.join(session.PATH_SUBTITLD_DATA_THUMBNAILS, session.VIDEO['hash'] + '.png'))

        # session.CONFIG['window_position'] = {'x': self.x(), 'y': self.y(), 'width': self.width(), 'height': self.height()}

        # config.save(session.CONFIG, session.PATH_SUBTITLD_USER_CONFIG_FILE)
        # self.player_widget.close()

        self.hide()
        from subtitld.interface import camera_recording
        camera_recording.let_go(self)

        if self.timeline_widget.audio_thread.isRunning():
            self.timeline_widget.audio_thread.cancel()
            self.timeline_widget.audio_thread.wait()
        self.timeline_widget.stop_shot_change_detection()

        file_io.wait_for_save_threads()

        from subtitld.modules import proxy
        proxy.cancel_all_proxy_encodes()
        from subtitld.modules import scrub_copy
        scrub_copy.cancel_all()
        from subtitld.modules import video_layer_copies
        video_layer_copies.cancel_all()
        proxy.wait_for_proxy_threads()

        if hasattr(self, 'record_controller'):
            self.record_controller.shutdown()

        session.persist_current_playback_position()
        from subtitld.interface import recent_cards
        recent_cards.remember(self, look_ahead=True)
        session.CONFIG.save()

        event.accept()


class confirm_exit_dialog(utils.SimpleDialog):
    def __init__(self, parent=None, title=''):
        super().__init__(parent, title)

        self.input_line = QWidget()
        self.input_line.setLayout(QHBoxLayout())
        self.input_line.layout().setContentsMargins(0, 0, 0, 0)

        self.main_label = QLabel()
        self.input_line.layout().addWidget(self.main_label)

        self.content.layout().addWidget(self.input_line)


def main():
    # Qt's messages follow --debug from the start, its own start-up included
    # (the handler below takes over once the window exists).
    from PySide6.QtCore import qInstallMessageHandler
    qInstallMessageHandler(console.qt_message)
    app = QApplication(sys.argv)
    from subtitld.modules import gui_gc
    gui_gc.install()    # before any other thread is there

    # Started for a subtitld.cc link while Subtitld runs: the running one
    # opens it, in its window.
    if LINKS and link_handover.hand_over(LINKS):
        sys.exit(0)

    # ---- Paint-conflict guard -----------------------------------------
    # If any widget's paintEvent ever leaves a QPainter open on its device
    # (e.g. a paint body that raised before end()), Qt's backing-store
    # compositor then fails to paint that widget every frame and floods the
    # console with "A paint device can only be painted by one painter at a
    # time" / "Painter not active". That spam is useless once seen. This
    # handler swallows exactly those two messages (passing everything else
    # through unchanged) and, on the FIRST occurrence, logs which widget is
    # holding the stuck painter so the real leak can be fixed.
    from PySide6.QtCore import qInstallMessageHandler as _install_msg_handler

    _paint_conflict_state = {'diagnosed': False}

    def _subtitld_message_handler(mode, context, message):
        if ('one painter at a time' in message) or ('Painter not active' in message):
            if not _paint_conflict_state['diagnosed']:
                _paint_conflict_state['diagnosed'] = True
                try:
                    culprits = []
                    for _wdg in QApplication.allWidgets():
                        try:
                            if _wdg.paintingActive():
                                _chain, _x = [], _wdg
                                for _ in range(5):
                                    if _x is None:
                                        break
                                    _chain.append('{}({})'.format(type(_x).__name__, _x.objectName() or '-'))
                                    _x = _x.parentWidget()
                                culprits.append(' < '.join(_chain))
                        except Exception:
                            pass
                    log.debug('paint-conflict suppressed. Widget holding a stuck painter: %s',
                              culprits or ['<none found>'])
                except Exception:
                    pass
            return  # swallow the repeated flood
        console.qt_message(mode, context, message)

    _install_msg_handler(_subtitld_message_handler)

    # ---- Add-on registry bootstrap ------------------------------------
    # Built-in providers are registered first so they're always available
    # right after install, even before the user discovers the add-ons
    # panel. Today's set:
    #   - Edge TTS — speech synthesis, no credentials required (where edge-tts is installed)
    #   - FFmpeg separator — audio source separation, no model required
    # No speech-to-text engine ships as a built-in. Offline whisper.cpp and
    # RealtimeSTT are add-ons, which keeps the app download small; the cloud
    # ones are add-ons so a stock Subtitld carries no third-party service
    # integration the user did not ask for. The cloud plumbing itself
    # (subtitld_cloud_shared, the account dashboard) stays — it is what an
    # installed cloud add-on authenticates through.
    # Subprocess add-ons under ~/.local/share/subtitld/addons/ are
    # discovered next; they may depend on a QApplication being live
    # (provider QObjects are auto-parented to it), so this happens
    # after `QApplication(sys.argv)`.
    addon_manager = addons.get_manager()
    if _edge_tts_provider.available():
        addon_manager.register_builtin(_edge_tts_provider.get_provider())
    addon_manager.register_builtin(_ffmpeg_separator_provider.get_provider())
    addon_manager.register_builtin(_gtts_provider.get_provider())
    addon_manager.register_builtin(_import_provider.get_provider())
    addon_manager.register_builtin(_captions_provider.get_provider())
    addon_manager.register_builtin(_subtitles_provider.get_provider())
    addon_manager.register_builtin(_screen_text_provider.get_provider())
    try:
        discovered = addon_manager.discover()
        if discovered:
            log.info('loaded add-ons: %s', ', '.join(discovered))
    except Exception as exc:
        log.warning('add-on discovery failed: %s', exc)
    app.aboutToQuit.connect(addon_manager.shutdown_all)
    # The loaders a project open starts (USFX assets, speaker thumbnails)
    # would still be running if Subtitld closed right after the open.
    app.aboutToQuit.connect(file_io.stop_background_loaders)
    app.aboutToQuit.connect(playercontrols.release_clipboard)

    QDir.addSearchPath('graphics', session.PATH_SUBTITLD_GRAPHICS)

    for font_file in os.listdir(session.PATH_SUBTITLD_GRAPHICS):
        if font_file.endswith('.ttf'):
            QFontDatabase.addApplicationFont(os.path.join(session.PATH_SUBTITLD_GRAPHICS, font_file))

    app.setApplicationName("Subtitld")
    app.setFont(QFont('Montserrat', 10))
    # The window's icon (title bar, taskbar, alt-tab). Packaged builds also
    # name it in their desktop entry; run from source, this is the only one.
    app.setWindowIcon(QIcon(os.path.join(session.PATH_SUBTITLD_GRAPHICS, 'subtitld.png')))

    app.installEventFilter(RoundedPopups(app))
    app.installEventFilter(WheelSkipsComboBoxes(app))
    main_window = Window()
    main_window.show()
    # Ctrl+C in the terminal closes the window, as its close button does
    # (asking about unsaved changes first).
    interrupt = console.on_interrupt(main_window.close)  # noqa: F841 (kept alive)
    app.installEventFilter(FileOpenFilter(main_window))
    links_listener = link_handover.Listener(main_window)
    links_listener.received.connect(lambda link: subtitldcc_open.open_link(main_window, link))
    links_listener.listen()
    app.aboutToQuit.connect(links_listener.close)
    # Run from an AppImage: ask once to join the applications menu (and so open subtitld.cc's links).
    QTimer.singleShot(1500, lambda: appimage_prompt.check(main_window))

    code = app.exec()
    # The waits on aboutToQuit are bounded, and a network read can't be
    # interrupted: a thread still in one would be destroyed running in the
    # teardown, and Qt aborts the process over it. Everything worth keeping
    # (config, saves) is on disk by now, so leave without the teardown.
    if _threads_still_running():
        sys.stdout.flush()
        sys.stderr.flush()
        console.restore_terminal()      # os._exit skips atexit
        os._exit(code)
    sys.exit(code)


def _threads_still_running():
    import gc
    from PySide6.QtCore import QThread
    main_thread = QThread.currentThread()
    for obj in gc.get_objects():
        try:
            if isinstance(obj, QThread) and obj is not main_thread and obj.isRunning():
                return True
        except RuntimeError:  # its C++ side is already gone
            pass
    return False

if __name__ == '__main__':
    main()