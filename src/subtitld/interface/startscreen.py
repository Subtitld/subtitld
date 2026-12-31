import pathlib
import datetime

from PySide6.QtWidgets import QPushButton, QLabel, QListWidget, QVBoxLayout, QWidget, QHBoxLayout, QSizePolicy, QFileDialog, QListWidgetItem, QAbstractItemView, QGraphicsOpacityEffect
from PySide6.QtCore import QPropertyAnimation, Qt, QEasingCurve, QTimer, QSize, QUrl
from PySide6.QtGui import QIcon, QPixmap

from subtitld.modules import canvas
from subtitld.modules import cue_kinds
from subtitld.modules import collab_state
from subtitld.modules import file_io
from subtitld.modules import session
from subtitld.modules import history
from subtitld.modules import media_links

from subtitld.interface import productionscreen
from subtitld.interface import utils
from subtitld.interface import top_bar
from subtitld.interface import playercontrols
from subtitld.interface import recent_cards
from subtitld.interface import open_url
from subtitld.interface import theme
from subtitld.interface import missing_themes_dialog

from subtitld.interface.translation import _

from subtitld import __version__


list_of_supported_extensions = []
list_of_supported_subtitle_extensions = []
list_of_supported_video_extensions = []
for extensions in (session.LIST_OF_SUPPORTED_SUBTITLE_EXTENSIONS, session.LIST_OF_PICTURE_SUBTITLE_EXTENSIONS,
                   session.LIST_OF_READ_ONLY_SUBTITLE_EXTENSIONS):
    for exttype in extensions:
        for ext in extensions[exttype]['extensions']:
            list_of_supported_extensions.append(ext)
            list_of_supported_subtitle_extensions.append(ext)
# Sound alone opens as a video does, shown on a canvas (modules.canvas).
for extensions in (session.LIST_OF_SUPPORTED_VIDEO_EXTENSIONS, session.LIST_OF_SUPPORTED_AUDIO_EXTENSIONS):
    for exttype in extensions:
        for ext in extensions[exttype]['extensions']:
            list_of_supported_extensions.append(ext)
            list_of_supported_video_extensions.append(ext)


def _show_corrupted_project_dialog(window, filepath, detail):
    """Friendly error dialog for a corrupted USFX. Used by the open
    flow when `file_io.process_subtitles_file` raises
    `CorruptedProjectFileError` — covers the Bad CRC / truncated /
    not-a-zip cases. Also drops the file from the recent-files list
    so the user doesn't keep clicking it and re-hitting the error."""
    try:
        recent = session.CONFIG.get('recent_files') if isinstance(session.CONFIG, dict) else None
        if isinstance(recent, dict) and str(filepath) in recent:
            del recent[str(filepath)]
    except Exception:
        pass
    dialog = utils.SimpleDialog(window, title=_('startscreen.corrupted_project_title'))
    msg = QLabel(_('startscreen.corrupted_project_message').format(filepath=filepath))
    msg.setWordWrap(True)
    dialog.content.layout().addWidget(msg)
    if detail:
        detail_label = QLabel(detail)
        detail_label.setWordWrap(True)
        detail_label.setProperty('class', 'dialog_detail')
        dialog.content.layout().addWidget(detail_label)
    if hasattr(dialog, 'reject_button'):
        dialog.reject_button.hide()
    dialog.exec()


def load(self):
    self.start_screen = QWidget()
    self.start_screen.setLayout(QVBoxLayout())
    self.start_screen.layout().addStretch()
    self.start_screen.layout().setContentsMargins(0, 0, 0, 0)

    self.start_screen_bottom_line_container = QWidget()
    self.start_screen_bottom_line_container.setLayout(QVBoxLayout())
    self.start_screen_bottom_line_container.layout().setContentsMargins(0, 0, 0, 0)
    
    self.start_screen_bottom_line = QWidget()
    self.start_screen_bottom_line.setObjectName('start_screen_bottom_line')
    self.start_screen_bottom_line.setSizePolicy(QSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum))
    self.start_screen_bottom_line.setLayout(QHBoxLayout())
    self.start_screen_bottom_line.layout().setContentsMargins(0, 2, 0, 0)
    self.start_screen_bottom_line_animation = QPropertyAnimation(self.start_screen_bottom_line, b'pos')
    self.start_screen_bottom_line_animation.setEasingCurve(QEasingCurve.OutCubic)
    self.start_screen_bottom_line_container.layout().addWidget(self.start_screen_bottom_line)

    self.start_screen_bottom_open_file_column = QWidget()
    self.start_screen_bottom_open_file_column.setLayout(QVBoxLayout())

    self.start_screen_open_label = QLabel()
    self.start_screen_open_label.setAlignment(Qt.AlignRight)
    self.start_screen_open_label.setObjectName('start_screen_open_label')
    self.start_screen_bottom_open_file_column.layout().addWidget(self.start_screen_open_label)

    # Open, as two buttons side by side: a file on this computer, and a link (a video from the internet).
    self.start_screen_open_buttons = QWidget()
    self.start_screen_open_buttons.setObjectName('start_screen_open_buttons')
    self.start_screen_open_buttons.setLayout(QHBoxLayout())
    self.start_screen_open_buttons.layout().setContentsMargins(0, 0, 0, 40)
    self.start_screen_open_buttons.layout().setSpacing(0)

    self.start_screen_open_button = QPushButton()
    self.start_screen_open_button.setObjectName('start_screen_open_button')
    self.start_screen_open_button.setProperty('position', 'first')
    self.start_screen_open_button.setLayoutDirection(Qt.RightToLeft)          # the icon after the text
    self.start_screen_open_button.setIcon(theme.icon('start_screen_open_file.svg'))
    self.start_screen_open_button.setIconSize(QSize(18, 14))           # the drawing leaves room after the text
    self.start_screen_open_button.clicked.connect(lambda: start_screen_open_button_clicked(self))
    self.start_screen_open_buttons.layout().addWidget(self.start_screen_open_button)

    self.start_screen_open_link_button = QPushButton()
    self.start_screen_open_link_button.setObjectName('start_screen_open_link_button')
    self.start_screen_open_link_button.setProperty('position', 'last')
    self.start_screen_open_link_button.setIcon(theme.icon('start_screen_open_link.svg'))
    self.start_screen_open_link_button.setIconSize(QSize(14, 14))
    self.start_screen_open_link_button.clicked.connect(lambda: open_url.show(self))
    self.start_screen_open_buttons.layout().addWidget(self.start_screen_open_link_button)

    self.start_screen_bottom_open_file_column.layout().addWidget(self.start_screen_open_buttons, 0, Qt.AlignRight)

    self.start_screen_bottom_open_file_column.layout().addStretch()

    self.start_screen_bottom_line.layout().addWidget(self.start_screen_bottom_open_file_column, 1)

    self.start_screen_recentfiles_background = QLabel()
    self.start_screen_recentfiles_background.setObjectName('start_screen_recentfiles_background')
    self.start_screen_recentfiles_background.setLayout(QVBoxLayout())
    self.start_screen_recentfiles_background.layout().setContentsMargins(10, 10, 10, 10)
    self.start_screen_recentfiles_background.setAutoFillBackground(True)
    self.start_screen_recentfiles_background.setFixedSize(350, 200)

    self.start_screen_recent_label = QLabel()
    self.start_screen_recent_label.setAlignment(Qt.AlignCenter)
    self.start_screen_recent_label.setObjectName('start_screen_recent_label')
    self.start_screen_recentfiles_background.layout().addWidget(self.start_screen_recent_label)

    self.start_screen_recent_listwidget = QListWidget()
    self.start_screen_recent_listwidget.setObjectName('start_screen_recent_listwidget')
    self.start_screen_recent_listwidget.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    self.start_screen_recent_listwidget.setFocusPolicy(Qt.NoFocus)
    self.start_screen_recent_listwidget.setUniformItemSizes(False)
    self.start_screen_recent_listwidget.setViewportMargins(0, 0, 10, 0)
    self.start_screen_recent_listwidget.setSpacing(recent_cards.GAP // 2)    # around each card, so cards are GAP apart
    self.start_screen_recent_listwidget.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
    self.start_screen_recent_listwidget.itemDoubleClicked.connect(lambda item: start_screen_recent_listwidget_item_clicked(self, item))
    self.start_screen_recentfiles_background.layout().addWidget(self.start_screen_recent_listwidget)

    self.start_screen_bottom_line.layout().addWidget(self.start_screen_recentfiles_background, 0)

    self.start_screen_bottom_version_column = QWidget()
    self.start_screen_bottom_version_column.setLayout(QVBoxLayout())

    self.start_screen_adver_label = QLabel()
    self.start_screen_adver_label.setObjectName('start_screen_adver_label')
    self.start_screen_bottom_version_column.layout().addWidget(self.start_screen_adver_label, 0, Qt.AlignLeft)

    self.start_screen_adver_label_details = QLabel()
    self.start_screen_adver_label_details.setObjectName('start_screen_adver_label_details')
    self.start_screen_bottom_version_column.layout().addWidget(self.start_screen_adver_label_details, 0, Qt.AlignLeft)
    self.start_screen_bottom_version_column.layout().addStretch()

    self.start_screen_bottom_line.layout().addWidget(self.start_screen_bottom_version_column, 1)

    self.start_screen.layout().addWidget(self.start_screen_bottom_line_container, 0)

    # A project shared on subtitld.cc, opened from a link (no file of it here).
    from subtitld.interface import subtitldcc_open
    subtitldcc_open.load(self)
    open_url.load(self)

    self.central_widget.layout().addWidget(self.start_screen)


def show(self):
    utils.animate_element(self.start_screen_bottom_line_animation, duration=1000, effect='slide_from_bottom')
    update_recent_files_list(self)


def hide(self):
    utils.animate_element(self.start_screen_bottom_line_animation, duration=200, effect='slide_to_bottom')
    

def start_screen_open_button_clicked(self):
    all_supported_subtitle_files = _('file_io.all_supported_files') + ' ({})'.format(" ".join(["*.{}".format(fo) for fo in list_of_supported_extensions]))
    
    selected_files = QFileDialog.getOpenFileNames(
        parent=self, 
        caption=_('file_io.all_supported_files'), 
        dir=str(session.PATH_HOME), 
        filter=all_supported_subtitle_files
    )[0]

    open_files(self, selected_files)


def open_files(self, filepaths, ask=True, offer_download=True):
    """Open the first subtitle and the first video among `filepaths`: what
    the Open button picked, or what the command line passed (a file
    association passes the one file). A .usfx names its own video; a
    subtitle without one asks for it, unless `ask` is False: one that says
    where its video was downloaded from offers to download it again
    (interface/open_url.py), unless `offer_download` is False. True if the
    project opened."""
    selected_subtitle_filepath = False
    selected_video_filepath = False

    # By extension, not by format name: a .smi is SAMI, a .ssa ASS.
    for filepath in filepaths:
        if filepath.rsplit('.', 1)[-1].lower() in list_of_supported_subtitle_extensions:
            selected_subtitle_filepath = filepath
            break

    for filepath in filepaths:
        if filepath.rsplit('.', 1)[-1].lower() in list_of_supported_video_extensions:
            selected_video_filepath = filepath
            break

    # A TMX without times is another tool's translation memory, not
    # subtitles: offered to the user's own memory instead (modules/tmx_memory.py).
    if selected_subtitle_filepath and selected_subtitle_filepath.lower().endswith('.tmx'):
        from subtitld.modules import tmx_memory
        if tmx_memory.is_memory(selected_subtitle_filepath):
            offer_memory_import(self, selected_subtitle_filepath)
            return False

    if not selected_video_filepath and selected_subtitle_filepath and selected_subtitle_filepath.lower().endswith('.usfx'):
        peeked = file_io.peek_usfx_video(selected_subtitle_filepath)
        if peeked:
            selected_video_filepath = peeked

    if not selected_video_filepath and selected_subtitle_filepath and ask and offer_download:
        link = file_io.peek_video_url(selected_subtitle_filepath)
        if link:
            open_url.offer_project_video(self, selected_subtitle_filepath, link)
            return False

    if not selected_video_filepath and selected_subtitle_filepath and ask:
        supported_video_files = _('file_io.video_files') + ' ({})'.format(" ".join(["*.{}".format(fo) for fo in list_of_supported_video_extensions]))
        selected_video_filepath = QFileDialog.getOpenFileName(
            parent=self,
            caption=_('file_io.all_supported_files'),
            dir=str(pathlib.Path(selected_subtitle_filepath).parent),
            filter=supported_video_files
        )[0]

    if not selected_video_filepath:
        return False
    session.VIDEO['filepath'] = selected_video_filepath
    if selected_subtitle_filepath:
        session.SUBTITLE.filepath = selected_subtitle_filepath
    load_productionscreen(self)
    return True


def offer_memory_import(self, path):
    """Ask whether to put the translation memory in `path` (a TMX without
    times) into the user's, and do it on a yes."""
    from subtitld.interface import memory_ui
    dialog = utils.SimpleDialog(self, title=_('memory.import_title'))
    label = QLabel(_('memory.open_offer').format(name=pathlib.Path(path).name))
    label.setWordWrap(True)
    dialog.content.layout().addWidget(label)
    if dialog.exec():
        memory_ui.import_tmx(self, path)


def load_productionscreen(self, collab=None):
    """Open the editor with session.VIDEO's video and session.SUBTITLE's
    file. `collab`: the co-editing state of a shared project opened from a
    link, which has no file (interface/subtitldcc_open.py); it stays shared
    as the editor opens."""
    # Fresh project means a fresh undo stack — otherwise Ctrl+Z could
    # restore segments from the previously-loaded document.
    history.history_clear()
    if collab is not None:
        collab_state.opening(collab)
    if not session.VIDEO.get('filepath', False):
        return

    # `top_bar.show` runs AFTER the synchronous blocking calls below
    # rather than before them — see line just before `productionscreen.show`
    # for the reason. Starting top_bar's QTimer/animation here used to
    # leave an overdue timer that fired the moment the event loop ran
    # again, producing the one-frame flash at the final position.

    # Kick the video into the preview player early — QMediaPlayer.setSource
    # is async (queues onto the player thread), so it costs us nothing to
    # start it now. The first frame paints once the player thread is ready
    # — usually after this function returns.
    self.preview_panel_player.loadfile(session.VIDEO['filepath'])

    # Synchronous data load: this is the minimum the production-screen
    # widgets need before their first paint. Both calls are
    # main-thread-blocking and there's no good way to truly background
    # them without a multi-stage refactor of the widget rendering — but
    # neither does heavy I/O anymore:
    #   * `process_subtitles_file` does Phase 1 USFX extract
    #     (subtitles.usf + manifest.xml + speakers — small) + USF XML
    #     parse, then spawns `_USFXBackgroundExtractor` for the rest.
    #   * `process_video_file` is one ffprobe call (~50-300 ms).
    # Total budget ~200 ms - 1 s on big projects; small enough that the
    # user perceives the open as "instant" rather than the multi-second
    # freeze of the pre-refactor path.
    # Where the video was downloaded from, when the opener knows (a collaborator's, interface/subtitldcc_open.py).
    video_url = session.VIDEO.get('source_url')
    session.VIDEO = file_io.process_video_file(session.VIDEO['filepath'])
    # A project opened from its media alone has no canvas of its own yet.
    session.SUBTITLE.canvas = None

    if session.SUBTITLE.filepath and pathlib.Path(session.SUBTITLE.filepath).exists():
        try:
            try:
                session.SUBTITLE.segments, session.CONFIG['format_to_save'] = file_io.process_subtitles_file(session.SUBTITLE.filepath)
            except file_io.PictureSubtitlesError as pictures:
                # VobSub, PGS, a BDN's, IMSC's or a DCP's pictures: read by an OCR add-on, which the dialog runs
                # (or says to install). Stopped, the open stops as for a
                # file that cannot be read, with nothing more to say.
                from subtitld.interface import picture_ocr_dialog
                read = picture_ocr_dialog.read_file(self, pictures.path)
                if read is None:
                    session.SUBTITLE.filepath = ''
                    session.SUBTITLE.segments = []
                    session.VIDEO = {}
                    return
                session.SUBTITLE.segments, info = read
                # Saved as text: TTML again for an IMSC file, DCP subtitles
                # again (in text) for a DCP's, Kate (in text) for a Kate's, SRT for a disc's and a BDN's
                # (saved as BDN, its own PNGs would be drawn over).
                session.CONFIG['format_to_save'] = {'imsc': 'TTML', 'dcp': 'DCP', 'kate': 'KATE'}.get(pictures.kind, 'SRT')
                if info.get('language'):
                    session.SUBTITLE.language = info['language']
        except file_io.CorruptedProjectFileError as exc:
            # Bail out of the open before any production-screen widgets
            # try to render against half-loaded data. Clear the project
            # paths so the start screen is what the user sees next, and
            # show a dialog explaining why we couldn't open the file.
            _show_corrupted_project_dialog(self, session.SUBTITLE.filepath, str(exc))
            session.SUBTITLE.filepath = ''
            session.SUBTITLE.segments = []
            session.VIDEO = {}
            return
        for name in {segment.get('speaker', 'A') for segment in cue_kinds.subtitles(session.SUBTITLE.segments)}:
            session.SPEAKERS.setdefault(name, {})
    # Where the video was downloaded from: as the project says, else as the opener or this computer knows
    # (media_links.remember), kept with the project when it is saved (modules/video_link.py).
    if not session.SUBTITLE.video_url:
        session.SUBTITLE.video_url = video_url or media_links.link_for(session.VIDEO.get('filepath')) or None
    # Sound alone: shown on the project's canvas, or the audio file's own
    # (modules.canvas), whose size and rate are the "video's". A video has none.
    if canvas.is_audio():
        session.SUBTITLE.canvas = canvas.normalized(session.SUBTITLE.canvas, session.VIDEO.get('cover'))
        canvas.apply(session.VIDEO, session.SUBTITLE.canvas)
    else:
        session.SUBTITLE.canvas = None
    session.document_loaded()

    # Show the production screen NOW — data the widgets need for first
    # paint is on hand. Previous code scheduled the show on a 200 ms
    # QTimer, which was at best wasted time and at worst doubled the
    # apparent freeze (the timer can't fire until the main thread is
    # idle, which is after all the synchronous work above). Calling
    # `productionscreen.show` directly lets the start-screen → production-
    # screen transition begin within one paint of data being ready.
    # Start top_bar's animation in the same tick as the production panels
    # so all the QTimers have fresh deadlines — moving top_bar.show()
    # back to before the blocking calls would leave its 200 ms timer
    # overdue and fire the moment the event loop resumes, producing a
    # one-frame top-bar flash at full opacity at its final position.
    top_bar.show(self)
    productionscreen.show(self)

    # Everything below is non-blocking (sync_subtitle_dubs is now async
    # via the bg loader queue) or already deferred — but defer the whole
    # block via singleShot(0) so the production-screen paint happens on
    # the very next event-loop tick instead of waiting for these to
    # finish first.
    def _post_show_setup():
        has_audio = bool(session.VIDEO.get('audio_is_present', False))
        self.music_voice_separation_box.setVisible(has_audio)
        if hasattr(self, 'global_panel_import_start_transcription_button'):
            self.global_panel_import_start_transcription_button.setEnabled(has_audio)
            self.global_panel_import_start_transcription_button.setToolTip('' if has_audio else _('startscreen.no_audio_in_video'))
        if has_audio:
            self.music_voice_separation_thread.filename = session.VIDEO['filepath']
            self.music_voice_separation_thread.start()

        if session.SUBTITLE.filepath and pathlib.Path(session.SUBTITLE.filepath).exists():
            self.preview_panel_player._audio_device.sync_subtitle_dubs(session.SUBTITLE.segments)
            # Load this project's saved audio effects into the engine (applies to
            # existing speaker tracks now; the separation-finished handler
            # re-applies once the background/vocals tracks appear).
            from subtitld.modules import audio_effects as _fx
            _fx.apply_to_engine(self.preview_panel_player._audio_device, _fx.load_effects())

            if session.CONFIG.get('recent_files', False) and session.SUBTITLE.filepath in session.CONFIG['recent_files']:
                last_position = session.CONFIG['recent_files'][str(session.SUBTITLE.filepath)].get('last_position', 0)
                self.preview_panel_player.seek(last_position)

                # One-time exception to the "no timeline scrolling" option:
                # on project open, scroll the timeline so the restored
                # cursor is visible. That option governs playback-follow
                # behavior, not project open — a user reopening a file
                # expects to see where they left off, not to hand-scroll
                # to a cursor sitting off-screen. Deferred one more tick so
                # the production splitter has laid out the timeline scroll
                # viewport (needed for the centering math); update_size()
                # forces the timeline's true width (duration * zoom) first.
                if last_position and last_position > 0:
                    from subtitld.interface import timeline as _timeline

                    def _center_on_restored_position():
                        self.timeline_widget.update_size()
                        _timeline.update_scrollbar(self, position='middle')

                    QTimer.singleShot(0, _center_on_restored_position)

            session.add_to_recent_files(session.SUBTITLE.filepath, session.VIDEO.get('filepath', ''))
            recent_cards.remember(self)

        self.timeline_widget.load_waveform()

        # Subtitles on subtitld.cc for this video (by fingerprint; unless turned off).
        from subtitld.interface import left_panel_subtitldcc
        left_panel_subtitldcc.video_opened(self)

        # Themes it draws with that are not here: said, and offered from subtitld.cc.
        QTimer.singleShot(400, lambda: missing_themes_dialog.offer(self, lambda: themes_installed(self)))

    QTimer.singleShot(0, _post_show_setup)


def close_project(self):
    """Close the open project and go back to the start screen, where another
    is opened. Unsaved changes are saved first, or not, or the close is called
    off (the dialog's close button), as the person says."""
    if not session.UNSAVED:
        _close_project(self)
        return

    # Two answers, as on quitting: save, or don't. The dialog's own close
    # button calls the close off.
    dialog = utils.SimpleDialog(self, title=_('confirm_exit_dialog.title'))
    dialog.content.layout().addWidget(QLabel(_('confirm_exit_dialog.text')))
    dialog.accept_button.setText(_('close_project_dialog.save_button'))
    dialog.reject_button.setText(_('close_project_dialog.dont_save_button'))

    chosen = {'action': 'cancel'}

    def _choose(action):
        chosen['action'] = action
        dialog.accept()

    for button in (dialog.accept_button, dialog.reject_button):
        try:
            button.clicked.disconnect()
        except Exception:
            pass
    dialog.accept_button.clicked.connect(lambda: _choose('save'))
    dialog.reject_button.clicked.connect(lambda: _choose('discard'))
    dialog.exec()

    if chosen['action'] == 'discard':
        _close_project(self)
    elif chosen['action'] == 'save':
        # Closed once it is saved: not if the save failed or no place was picked for it.
        top_bar.toppanel_save_button_clicked(self, after=lambda: _close_project(self))


def _close_project(self):
    """Nothing open, nothing of it left for the next project, and the start
    screen up. What a project leaves running, its video and sound in the
    player, its waveform and the loads behind it, stops here."""
    from subtitld.interface import camera_recording
    from subtitld.modules import collab_service

    camera_recording.let_go(self)
    session.persist_current_playback_position()
    recent_cards.remember(self, look_ahead=True)
    session.CONFIG.save()

    self.autosave_backup_timer.stop()
    self.autosave_original_timer.stop()
    if collab_state.shared():
        collab_service.drop()

    player = self.preview_panel_player
    player.stop()
    player.unload()
    player._audio_device.sync_subtitle_dubs([])
    playercontrols.music_voice_separation_close(self)
    self.timeline_widget.close_project()
    for loader in (session.USFX_BACKGROUND_LOAD, session.SPEAKER_IMAGE_LOAD):
        if loader is not None and loader.isRunning():
            loader.requestInterruption()

    history.history_clear()
    session.document_closed()
    playercontrols.music_voice_separation_box_update(self)

    top_bar.hide(self)
    # Not productionscreen.hide(): the panels it slides away are slid in from
    # where they are when the next project opens, and would stay away.
    self.central_widget.layout().setCurrentWidget(self.start_screen)
    show(self)


def themes_installed(self):
    """Themes a project draws with were installed: its subtitles and titles drawn with them now."""
    from subtitld.interface import left_panel_interface, left_panel_subtitleslist
    left_panel_interface.update(self)
    left_panel_subtitleslist.update(self)
    self.timeline_widget.update()
    if hasattr(self, 'preview_panel_player'):
        self.preview_panel_player._graphics_video_item.update()

def start_screen_recent_listwidget_item_clicked(self, item):
    # Previously this handler did `process_subtitles_file`,
    # `process_video_file`, and `sync_subtitle_dubs` directly — then called
    # `load_productionscreen`, which calls all three again. The duplicated
    # work was the main reason recent-file open felt frozen: Phase 1 USFX
    # extract + USF parse twice, ffprobe twice. The Phase 2 extractor
    # spawned by the first redundant call would even finish (progress bar
    # hitting 100%) before the second redundant call had returned and the
    # production screen had a chance to paint.
    #
    # Keep this handler thin: it only resolves the paths from the recent-
    # files entry and delegates to the unified open flow, which is the
    # same path the "Open" button uses.
    config = item.data(Qt.UserRole)
    session.VIDEO['filepath'] = config['video_filepath']
    session.SUBTITLE.filepath = config['subtitle_filepath']
    load_productionscreen(self)
    

def translate(self):
    self.start_screen_open_label.setText(_('startscreen.open_subtitle_or_video'))
    self.start_screen_open_button.setText(_('startscreen.open'))
    self.start_screen_open_button.setToolTip(_('startscreen.open_tooltip'))
    self.start_screen_open_link_button.setAccessibleName(_('startscreen.open_link'))
    self.start_screen_open_link_button.setToolTip(_('startscreen.open_link_tooltip'))
    self.start_screen_recent_label.setText(_('startscreen.recent_subtitles'))
    self.start_screen_adver_label.setText((_('startscreen.version_number').format(__version__)))
    self.start_screen_adver_label_details.setText(_('startscreen.visit_website'))
    self.open_link_card.retranslate()
    self.open_url_card.retranslate()
    for card in self.start_screen_recent_listwidget.findChildren(recent_cards.RecentCard):
        card.retranslate()


def update_recent_files_list(self):
    self.start_screen_recentfiles_background.setVisible(bool(session.CONFIG.get('recent_files', False)))
    
    recent_files = session.CONFIG.get('recent_files', {})
    if recent_files:
        sorted_files = sorted(
            recent_files.items(),
            key=lambda item: float(item[1].get('last_opened', 0)),
            reverse=True
        )

        for filepath, config in sorted_files:
            subtitle_path = pathlib.Path(filepath)
            video_path = pathlib.Path(config['video_filepath'])
            
            config['subtitle_filepath'] = str(subtitle_path)

            if subtitle_path.exists() and video_path.exists():    
                try:
                    card = recent_cards.RecentCard(config)
                    list_widget_item = QListWidgetItem(self.start_screen_recent_listwidget)
                    list_widget_item.setData(Qt.UserRole, config)
                    list_widget_item.setSizeHint(QSize(0, recent_cards.ROW_H))
                    self.start_screen_recent_listwidget.addItem(list_widget_item)
                    self.start_screen_recent_listwidget.setItemWidget(list_widget_item, card)
                except Exception as e:
                    continue