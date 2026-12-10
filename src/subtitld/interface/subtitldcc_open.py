"""Opening a project shared for live co-editing from a subtitld:// link (modules/subtitldcc_links.py): the
"Open in Subtitld" of the project's page on subtitld.cc, for someone with no file of it here.

On the start screen, where nothing is open, a card does what is needed, in place and in the background:
connect to subtitld.cc if Subtitld isn't, take the project (its subtitles come from subtitld.cc as the
connection catches up), and get its video from a collaborator who shares it, into a folder the person can
change, or use a copy they choose. Once the video is here the editor opens with it, still co-editing; the
waveform, the separated audio and the dub clips come as they do for anyone in the project (the Live
co-editing card).

With a project open in the editor, the subtitld.cc panel asks first, as its list of projects shared with you
does (LiveCard.open_link).

A link to a subtitle published on subtitld.cc (one that isn't co-edited live) opens it the way a file would:
the card gets its USF, asks for the video it goes with, and the editor opens with both. As when it is opened
from the subtitld.cc panel, it isn't a file yet: saving asks where to put it. With the editor open, the panel
opens it in place of the subtitles there (SubtitldccPanel.open_link_subtitle).
"""

import copy
import html
import os
import tempfile
import urllib.parse

from PySide6.QtCore import QStandardPaths, Qt, QTimer
from PySide6.QtWidgets import QFileDialog, QLabel, QProgressBar, QSizePolicy, QVBoxLayout, QWidget

from subtitld.interface.subtitldcc_live import _button, _row, _size, _text
from subtitld.interface.translation import _
from subtitld.modules import collab_media, collab_service, collab_state, session
from subtitld.modules import subtitldcc_links as links
from subtitld.modules import subtitldcc_service as service
from subtitld.modules import usf

TAB = 'subtitldcc'


def load(window):
    """The card, on the start screen above the recent files (hidden until a link comes)."""
    window.open_link_card = OpenCard(window)
    layout = window.start_screen.layout()
    layout.insertWidget(1, window.open_link_card, 0, Qt.AlignHCenter)
    layout.insertStretch(2)


def editor_shown(window):
    splitter = getattr(window, 'main_vertical_splitter', None)
    central = getattr(window, 'central_widget', None)
    return splitter is not None and central is not None and central.layout().currentWidget() is splitter


def open_link(window, text):
    """Follow a subtitld:// link: from the command line, from another Subtitld it was given to, or from
    macOS."""
    from subtitld.interface import left_panel

    if window.isMinimized():
        window.showMaximized()
    window.raise_()
    window.activateWindow()
    link = links.parse(text)
    problem = None
    if link is None:
        problem = _('open_link.not_a_link')
    elif not links.for_site(link, service.base_url()):
        problem = _('open_link.other_site').format(
            site=html.escape(link['site']), ours=html.escape(urllib.parse.urlsplit(service.base_url()).netloc))
    if link is not None and not problem and 'theme' in link:
        # A timeline theme is the same wherever Subtitld is: offered in a dialog of its own.
        from subtitld.interface import timeline_theme_browser

        timeline_theme_browser.open_link(window, link['theme'])
        return
    if link is not None and not problem and 'preset' in link:
        # A quality preset: in the Quality check panel, or in a dialog of its own on the start screen.
        from subtitld.interface import preset_browser

        preset_browser.open_link(window, link['preset'])
        return
    if editor_shown(window):
        left_panel.show_panel(window, TAB)
        if problem:
            window.subtitldcc_panel.show_message(problem, error=True)
        elif 'subtitle' in link:
            window.subtitldcc_panel.open_link_subtitle(link['subtitle'], link['version'])
        else:
            window.subtitldcc_panel.live_card.open_link(link['project'])
        return
    if link is not None and not problem and 'subtitle' in link:
        window.open_link_card.start_subtitle(link)
        return
    window.open_link_card.start(None if problem else link['project'], problem)


def _video_extensions():
    return [extension for kind in session.LIST_OF_SUPPORTED_VIDEO_EXTENSIONS.values() for extension in kind['extensions']]


class OpenCard(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window_ = window
        self.setObjectName('subtitldcc_card')
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedWidth(460)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 16)
        layout.setSpacing(8)

        self._doc = None          # the project the link names
        self._project = None      # what subtitld.cc says of it
        self._subtitle = None     # or the subtitle it names: {'subtitle': share_id, 'version'}
        self._info = None         # what subtitld.cc says of that subtitle
        self._usf = None          # and the subtitle itself, as USF
        self._state = None        # 'problem', 'sign_in', 'loading', 'joined'; 'subtitle_loading', 'subtitle_video'
        self._problem = ''
        self._signing_in = None   # the sign-in call, while it runs
        self._cancel_sign_in = False
        self._asked = set()       # videos asked for from the collaborators, by hash
        self._video_error = ''
        self._opening = False
        self._usf_link = None     # (the subtitle's USF, the link its video was downloaded from)

        self.kicker = _text('subtitldcc_kicker')
        layout.addWidget(self.kicker)
        self.title = _text('subtitldcc_card_title')
        layout.addWidget(self.title)
        self.status = _text()
        self.status.setTextFormat(Qt.RichText)
        layout.addWidget(self.status)
        self.video = _text()
        layout.addWidget(self.video)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        layout.addWidget(self.progress)
        self.folder = _text()
        self.folder_button = _button()
        self.folder_button.clicked.connect(self.choose_folder)
        self.folder_row = _row(self.folder, self.folder_button)
        self.folder_row.layout().setStretch(0, 1)
        layout.addWidget(self.folder_row)
        self.error = _text('subtitldcc_error')
        layout.addWidget(self.error)

        self.primary = _button(primary=True, small=False)
        self.primary.clicked.connect(lambda: self._primary_action and self._primary_action())
        self.secondary = _button(small=False)
        self.secondary.clicked.connect(lambda: self._secondary_action and self._secondary_action())
        # The video where it was downloaded from, when the project says (modules/video_link.py).
        self.web_button = _button(small=False)
        self.web_button.clicked.connect(self.download_from_web)
        self.cancel_button = _button(small=False)
        self.cancel_button.clicked.connect(self.cancel)
        layout.addWidget(_row(self.primary, self.secondary, self.web_button, self.cancel_button))
        self._primary_action = None
        self._secondary_action = None

        # Received bytes come many times a second: the card follows at most this often.
        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(250)
        self._render_timer.timeout.connect(self._follow)
        collab_service.listeners.append(self._news)
        self.hide()
        self.retranslate()

    # --- What it is asked -----------------------------------------------------------------------------------

    def start(self, doc_id, problem=None):
        """Open shared project `doc_id` (or say what's wrong with the link)."""
        if doc_id and doc_id == self._doc and self._state in ('loading', 'joined'):
            self.show()
            return
        if self._state == 'joined':
            collab_service.drop()
        self._subtitle = self._info = self._usf = None
        self._doc, self._project, self._problem = doc_id, None, problem or ''
        self._asked.clear()
        self._video_error = ''
        self._opening = False
        self.show()
        if problem:
            self._state = 'problem'
            self.render()
            return
        self._load()

    def start_subtitle(self, link):
        """Open the subtitle `link` names ({'subtitle': share_id, 'version'}): get it, then ask for the video."""
        if self._subtitle == link and self._state in ('subtitle_loading', 'subtitle_video'):
            self.show()
            return
        if self._state == 'joined':
            collab_service.drop()
        self._doc = self._project = None
        self._subtitle, self._info, self._usf = link, None, None
        self._problem = ''
        self._opening = False
        self.show()
        self._load()

    def _load_subtitle(self):
        """Public and unlisted subtitles come without connecting; a private one needs the person it's shared
        with."""
        self._state = 'subtitle_loading'
        self.render()
        link = self._subtitle
        share_id, version = link['subtitle'], link['version']
        service.call(lambda: (service.client().asset(share_id), service.download_usf(share_id, version)),
                     lambda result: self._subtitle_loaded(link, result),
                     lambda error: self._subtitle_failed(link, error))

    def _subtitle_loaded(self, link, result):
        if link != self._subtitle or self._state != 'subtitle_loading':
            return  # given up, or another link came meanwhile
        self._info, self._usf = result
        self._state = 'subtitle_video'
        self.render()
        QTimer.singleShot(0, self.choose_video)  # straight away, as opening a subtitle file does

    def _subtitle_failed(self, link, error):
        if link != self._subtitle or self._state != 'subtitle_loading':
            return
        code = service.error_code(error)
        if code == 'unauthorized':
            service.forget_account()
            self._state, self._problem = 'sign_in', ''
        elif code == 'not_found' and not service.is_connected():
            self._state, self._problem = 'sign_in', ''  # perhaps private, and theirs or shared with them
        elif code == 'not_found':
            self._state, self._problem = 'problem', _('open_link.subtitle_not_found')
        else:
            self._state, self._problem = 'problem', service.error_message(error, _)
        self.render()

    def _load(self):
        if self._subtitle is not None:
            self._load_subtitle()
            return
        if not service.is_connected():
            self._state = 'sign_in'
            self.render()
            return
        self._state = 'loading'
        self.render()
        doc_id = self._doc
        collab_service.project(lambda project: self._loaded(doc_id, project),
                               lambda error: self._load_failed(doc_id, error), doc_id=doc_id)

    def _loaded(self, doc_id, project):
        if doc_id != self._doc or self._state != 'loading':
            return  # given up, or another link came meanwhile
        self._project = project
        self._state = 'joined'
        collab_service.take(project)
        self._follow()

    def _load_failed(self, doc_id, error):
        if doc_id != self._doc or self._state != 'loading':
            return
        code = service.error_code(error)
        if code == 'unauthorized':
            service.forget_account()
            self._state, self._problem = 'sign_in', ''
        elif code == 'missing_scope':
            self._state, self._problem = 'sign_in', _('collab.sign_in_again_text')
        elif code == 'not_found':
            self._state, self._problem = 'problem', _('open_link.not_found')
        else:
            self._state, self._problem = 'problem', service.error_message(error, _)
        self.render()

    # --- Connecting to subtitld.cc ----------------------------------------------------------------------

    def sign_in(self):
        if service.running(self._signing_in):
            return
        self._cancel_sign_in = False
        self._signing_in = service.call(
            lambda: service.sign_in(None, cancelled=lambda: self._cancel_sign_in), self._signed_in, self._sign_in_failed)
        self.render()

    def _signed_in(self, me):
        self._signing_in = None
        service.remember_account(me)
        self._problem = ''
        if self._doc or self._subtitle:
            self._load()

    def _sign_in_failed(self, error):
        self._signing_in = None
        if service.error_code(error) != 'canceled':
            self._problem = service.error_message(error, _)
        self.render()

    def cancel_sign_in(self):
        self._cancel_sign_in = True

    # --- The project, live --------------------------------------------------------------------------------

    def _news(self, kind):
        if self._state != 'joined' or self._opening:
            return
        if kind == 'failed':
            failure = collab_service.failure()
            if failure == 'not_found':
                collab_service.drop()
                self._state, self._problem = 'problem', _('open_link.not_found')
            elif failure in ('missing_scope', 'sign_in_required'):
                collab_service.drop()
                self._state = 'sign_in'
                self._problem = _('collab.sign_in_again_text') if failure == 'missing_scope' else ''
            self.render()
            return
        if not self._render_timer.isActive():
            self._render_timer.start()

    def _video_row(self):
        return next((row for row in collab_service.media_status() if row['kind'] == 'video'), None)

    def _follow(self):
        """Get the video as soon as a collaborator who shares it is online; open the editor once it is here."""
        if self._state != 'joined' or self._opening:
            return
        row = self._video_row()
        if row is not None and row['state'] == 'here' and row['path']:
            self._open_editor(row['path'])
            return
        if (row is not None and row['state'] == 'available' and row['hash'] not in self._asked
                and collab_service.transfers_available()):
            self._get(row)
        self.render()

    def _folder(self):
        folder = service.settings().get('media_folder')
        if folder and os.path.isdir(folder):
            return folder
        return QStandardPaths.writableLocation(QStandardPaths.MoviesLocation) or os.path.expanduser('~')

    def _get(self, row):
        self._asked.add(row['hash'])
        self._video_error = ''
        destination = collab_media.free_path(self._folder(), row['name'])
        collab_service.download_media(row['hash'], destination, lambda error, h=row['hash']: self._get_failed(h, error))

    def _get_failed(self, file_hash, error):
        if isinstance(error, OSError) and str(error) == 'not enough room':
            self._video_error = _('collab.media_no_room')
        else:
            self._video_error = service.error_message(error, _)
        self.render()

    def try_again(self):
        self._asked.clear()
        self._video_error = ''
        self._follow()

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, _('collab.media_where'), self._folder())
        if not folder:
            return
        service.settings()['media_folder'] = folder
        row = self._video_row()
        if row is not None and row['state'] in ('downloading', 'checking'):
            # Into the new folder, from the start.
            collab_service.cancel_download(row['hash'])
            self._asked.discard(row['hash'])
        self._follow()

    def _ask_video(self, caption):
        extensions = ' '.join(f'*.{extension}' for extension in _video_extensions())
        return QFileDialog.getOpenFileName(self, caption, self._folder(),
                                           f"{_('file_io.video_files')} ({extensions})")[0]

    def choose_video(self):
        if self._subtitle is not None:
            if self._state != 'subtitle_video':
                return
            path = self._ask_video(_('open_link.subtitle_choose_video'))
            if path:
                self._open_subtitle(path)
            return
        path = self._ask_video(_('open_link.choose_video'))
        if not path:
            return
        row = self._video_row()
        if row is not None and row['state'] in ('downloading', 'checking'):
            collab_service.cancel_download(row['hash'])
        self._open_editor(path)

    def _video_url(self):
        """Where the video was downloaded from, as the project's media list (or the subtitle) says: '' when
        it doesn't, or the video is here already."""
        if self._subtitle is not None:
            if self._state != 'subtitle_video' or not self._usf:
                return ''
            if self._usf_link is None or self._usf_link[0] is not self._usf:
                reader = usf.USFReader()
                try:
                    reader.read(self._usf)
                except ValueError:
                    pass
                self._usf_link = (self._usf, reader.video_url or '')
            return self._usf_link[1]
        if self._state != 'joined':
            return ''
        row = self._video_row()
        return row['source_url'] if row is not None and row['state'] != 'here' else ''

    def download_from_web(self):
        """Download the video where it came from, with the "Open a link" card (interface/open_url.py), in
        place of waiting for a collaborator to send it."""
        from subtitld.interface import open_url

        url = self._video_url()
        if not url:
            return
        if self._subtitle is None:
            row = self._video_row()
            if row is not None and row['state'] in ('downloading', 'checking'):
                collab_service.cancel_download(row['hash'])
                self._asked.add(row['hash'])  # not again from the collaborators while the web gets it
        self.hide()
        open_url.offer_video(self.window_, url, lambda path: self._downloaded(path, url),
                             cancelled=self._web_cancelled, start=True)

    def _downloaded(self, path, url):
        if self._subtitle is not None:
            if self._state == 'subtitle_video':
                self._open_subtitle(path)
        elif self._state == 'joined':
            self._open_editor(path, url)

    def _web_cancelled(self):
        """Not from the web after all: the card again, as it was."""
        if self._state in ('joined', 'subtitle_video'):
            self.show()
            if self._state == 'joined':
                self.try_again()  # from the collaborators again, as before
            else:
                self.render()

    def _open_editor(self, path, video_url=None):
        """The video is here: the editor opens with it and the project, which stays shared and connected."""
        from subtitld.interface import left_panel, startscreen

        self._opening = True
        self._state = None
        self.hide()
        row = self._video_row()
        video_url = video_url or (row or {}).get('source_url')
        session.VIDEO = {'filepath': path, 'source_url': video_url} if video_url else {'filepath': path}
        session.SUBTITLE.filepath = ''
        # Opening the editor starts the project anew: it is still this shared project.
        startscreen.load_productionscreen(self.window_, collab=copy.deepcopy(collab_state.STATE))
        QTimer.singleShot(0, lambda: left_panel.show_panel(self.window_, TAB))

    def _open_subtitle(self, path):
        """The subtitle and its video: the editor opens with them, as for a subtitle file and its video."""
        from subtitld.interface import left_panel, startscreen, top_bar

        link, info = self._subtitle, self._info or {}
        handle, temporary = tempfile.mkstemp(suffix='.usf', dir=session.PATH_TEMP)
        with os.fdopen(handle, 'wb') as file:
            file.write(self._usf)
        self._opening = True
        self.hide()
        session.VIDEO = {'filepath': path}
        session.SUBTITLE.filepath = temporary
        try:
            startscreen.load_productionscreen(self.window_)
        finally:
            os.unlink(temporary)
        if not editor_shown(self.window_):  # it couldn't be read (the start screen said why)
            session.SUBTITLE.filepath = ''
            self._opening = False
            self._state, self._problem = 'problem', _('open_link.subtitle_not_opened')
            self.show()
            self.render()
            return
        self._state = None
        # Not a file yet, as when opened from the subtitld.cc panel: saving asks where to put it.
        session.SUBTITLE.filepath = ''
        session.CONFIG['format_to_save'] = 'USFX'
        if not service.origin():
            service.set_origin(link['subtitle'], link['version'] or info.get('version'))
        session.set_unsaved(False)
        top_bar.update(self.window_)
        QTimer.singleShot(0, lambda: left_panel.show_panel(self.window_, TAB))

    def cancel(self):
        """Give up: nothing stays open."""
        if self._signing_in is not None:
            self.cancel_sign_in()
        if self._state == 'joined':
            row = self._video_row()
            if row is not None and row['state'] in ('downloading', 'checking'):
                collab_service.cancel_download(row['hash'])
            collab_service.drop()
        self._doc, self._project, self._state = None, None, None
        self._subtitle = self._info = self._usf = None
        self.hide()

    # --- What it shows ------------------------------------------------------------------------------------------

    def _actions(self, primary=None, secondary=None, cancel=True):
        for button, action in ((self.primary, primary), (self.secondary, secondary)):
            button.setVisible(action is not None)
            if action is not None:
                button.setText(action[0])
        self._primary_action = primary[1] if primary else None
        self._secondary_action = secondary[1] if secondary else None
        self.web_button.setVisible(bool(self._video_url()))
        self.cancel_button.setVisible(cancel)

    def render(self):
        project = self._project or {}
        if self._subtitle is not None:
            self.kicker.setText(_('open_link.subtitle_kicker'))
            self.title.setText(html.escape((self._info or {}).get('title') or '') or _('open_link.subtitle_title'))
        else:
            self.kicker.setText(_('collab.title'))
            self.title.setText(html.escape(project.get('title') or '') or _('open_link.title'))
        self.video.hide()
        self.progress.hide()
        self.folder_row.hide()
        self.error.setVisible(bool(self._problem) and self._state != 'problem')
        self.error.setText(self._problem)
        state = self._state
        if state == 'problem':
            self.status.setText(self._problem)
            again = self._doc or self._subtitle is not None
            self._actions(secondary=(_('open_link.try_again'), self._load) if again else None)
        elif state == 'sign_in':
            waiting = self._signing_in is not None
            connect_text = 'open_link.subtitle_connect' if self._subtitle is not None else 'open_link.connect_text'
            self.status.setText(_('subtitldcc.browser_wait') if waiting else _(connect_text))
            if waiting:
                self._actions(primary=(_('subtitldcc.cancel'), self.cancel_sign_in), cancel=False)
            else:
                self._actions(primary=(_('subtitldcc.connect'), self.sign_in))
        elif state == 'loading':
            self.status.setText(_('open_link.loading'))
            self._actions()
        elif state == 'joined':
            self._render_joined(project)
        elif state == 'subtitle_loading':
            self.status.setText(_('open_link.subtitle_loading'))
            self._actions()
        elif state == 'subtitle_video':
            owner = (self._info or {}).get('owner') or ''
            by = _('open_link.subtitle_by').format(handle=html.escape(owner)) + '<br>' if owner else ''
            self.status.setText(by + _('open_link.subtitle_video'))
            self._actions(primary=(_('open_link.subtitle_choose_video'), self.choose_video))

    def _render_joined(self, project):
        owner = (project.get('owner') or {}).get('handle', '')
        connection_state = collab_service.state()
        if connection_state == 'live':
            subtitles = _('open_link.subtitles').format(count=len(session.SUBTITLE.segments))
        elif connection_state == 'joining':
            subtitles = _('open_link.subtitles_coming')
        else:
            subtitles = _('open_link.offline')
        self.status.setText(_('open_link.shared_by').format(handle=html.escape(owner)) + '<br>' + subtitles)

        row = self._video_row()
        choose = (_('open_link.choose_video'), self.choose_video)
        self.video.show()
        if self._video_error and row is not None:
            self.video.setText(_('open_link.video_failed').format(name=html.escape(row['name'])) + ' ' + self._video_error)
            self._actions(primary=(_('open_link.try_again'), self.try_again), secondary=choose)
            self.folder_row.show()
        elif row is None:
            listed = collab_service.media_listed()
            self.video.setText(_('open_link.video_none') if listed else _('open_link.video_looking'))
            self.video.setVisible(connection_state == 'live')
            self._actions(secondary=choose)
        elif not collab_service.transfers_available():
            self.video.setText(_('open_link.video_no_links'))
            self._actions(primary=choose)
        elif row['state'] in ('downloading', 'checking'):
            key = 'open_link.video_checking' if row['state'] == 'checking' else 'open_link.video_receiving'
            self.video.setText(_(key).format(name=html.escape(row['name']), size=_size(row['size']),
                                             percent=int(row['fraction'] * 100)))
            self.progress.setValue(int(row['fraction'] * 1000))
            self.progress.show()
            self.folder_row.show()
            self._actions(secondary=choose)
        else:  # no one who shares it is online
            self.video.setText(_('open_link.video_waiting').format(name=html.escape(row['name']), size=_size(row['size'])))
            self.folder_row.show()
            self._actions(secondary=choose)
        self.folder.setText(_('open_link.folder').format(folder=html.escape(self._folder())))

    def retranslate(self):
        self.kicker.setText(_('open_link.subtitle_kicker') if self._subtitle is not None else _('collab.title'))
        self.folder_button.setText(_('open_link.change_folder'))
        self.web_button.setText(_('open_link.video_from_web'))
        self.cancel_button.setText(_('subtitldcc.cancel'))
        if not self.isHidden():
            self.render()
