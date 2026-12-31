"""Video's settings (modules.video_layer_builtin), in its section of a video
layer's pile (interface.video_layer_pile): a frame of the file, small, and
beside it its name, size, length, frame rate and whether it has
transparency (or that it is not on this computer), Loop, and buttons that
put another file in its place, give the layer the file's own size, and
make the layer as long as the file.

Video is added to a pile with a file from the computer (`ask_video`):
asked for first, and not added when none is picked. A layer that had no
other effect then takes the file's own size in the middle of the video;
a file that does not loop makes the layer as long as it.
"""

import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QCheckBox, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, \
    QWidget

from subtitld.interface.translation import _
from subtitld.modules import session, video_layer_builtin as builtin, video_layer_media

THUMBNAIL = (96, 64)
_last_folder = ['']
_thumbnails = {}         # (fingerprint, path) -> QPixmap


def ask_video(parent):
    """Video's settings from a file the person picks, or None (none picked,
    or it could not be read: they are told)."""
    folder = _last_folder[0] or os.path.dirname((session.VIDEO or {}).get('filepath') or '') \
        or str(getattr(session, 'PATH_HOME', '') or os.path.expanduser('~'))
    patterns = ' '.join(f'*.{extension}' for extension in video_layer_media.EXTENSIONS)
    path = QFileDialog.getOpenFileName(parent=parent, caption=_('video_layer.video.choose'), dir=folder,
                                       filter=f"{_('video_layer.video.files')} ({patterns});;"
                                              f"{_('video_layer.video.all_files')} (*)")[0]
    if not path:
        return None
    _last_folder[0] = os.path.dirname(path)
    settings, error = video_layer_media.probe(path)
    if settings is None:
        QMessageBox.warning(parent, _('video_layer.video.choose'),
                            _('video_layer.video.failed') + '\n' + os.path.basename(path) + ': ' + error)
    return settings


def thumbnail(settings):
    """A frame of the file, THUMBNAIL at most (kept once made); a null pixmap when it is not here."""
    path = video_layer_media.resolve(settings)
    marker = (settings.get('fingerprint'), path)
    if marker in _thumbnails:
        return _thumbnails[marker]
    width, height = int(settings.get('width') or 0), int(settings.get('height') or 0)
    pixmap = QPixmap()
    if path and width > 0 and height > 0:
        _x, _y, w, h = builtin.fitted(width, height, (0, 0) + THUMBNAIL)
        image = video_layer_media.first_frame(settings, (max(2, int(w) // 2 * 2), max(2, int(h) // 2 * 2)), path=path)
        if not image.isNull():
            pixmap = QPixmap.fromImage(image)
    _thumbnails[marker] = pixmap
    return pixmap


def describe(settings):
    """The file's size, length, frame rate and transparency, in a line."""
    parts = []
    width, height = settings.get('width') or 0, settings.get('height') or 0
    if width and height:
        parts.append(f'{width} × {height} px')
    if settings.get('duration'):
        parts.append(f"{float(settings['duration']):.1f} s")
    if settings.get('fps'):
        parts.append(f"{float(settings['fps']):g} fps")
    if settings.get('alpha'):
        parts.append(_('video_layer.video.transparent'))
    return ' · '.join(parts)


class VideoEditor(QWidget):
    """Video's settings; `changed(settings)` after a change (another file,
    Loop), `own_size_asked(settings)` for the layer to take the file's own
    size, `fit_length_asked(settings)` for it to be as long as the file,
    `record_asked()` for a recording made with the camera to take its place."""

    changed = Signal(dict)
    own_size_asked = Signal(dict)
    fit_length_asked = Signal(dict)
    record_asked = Signal()

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.setObjectName('video_layer_video')
        self.settings = video_layer_media.video_settings(settings)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 8)
        layout.setSpacing(8)
        self.thumbnail = QLabel(objectName='video_layer_video_thumbnail')
        self.thumbnail.setFixedSize(*THUMBNAIL)
        self.thumbnail.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.thumbnail, 0, Qt.AlignTop)
        about = QVBoxLayout()
        about.setSpacing(2)
        self.name_label = QLabel(objectName='video_layer_video_name')
        self.name_label.setWordWrap(True)
        about.addWidget(self.name_label)
        self.info_label = QLabel(objectName='video_layer_video_info')
        self.info_label.setProperty('class', 'widget_label')
        self.info_label.setWordWrap(True)
        about.addWidget(self.info_label)
        self.missing_label = QLabel(_('video_layer.video.missing'), objectName='video_layer_video_missing')
        self.missing_label.setWordWrap(True)
        self.missing_label.setStyleSheet('color: #e0574f;')
        about.addWidget(self.missing_label)
        buttons = QHBoxLayout()
        buttons.setSpacing(4)
        self.replace_button = QPushButton(_('video_layer.image.replace'), objectName='video_layer_video_replace')
        self.replace_button.setToolTip(_('video_layer.video.replace_tip'))
        self.replace_button.clicked.connect(self._replace)
        self.own_size_button = QPushButton(_('video_layer.image.own_size'), objectName='video_layer_video_own_size')
        self.own_size_button.setToolTip(_('video_layer.video.own_size_tip'))
        self.own_size_button.clicked.connect(lambda: self.own_size_asked.emit(dict(self.settings)))
        self.record_button = QPushButton(_('camera.record_again'), objectName='video_layer_video_record')
        self.record_button.setToolTip(_('camera.record_again_tip'))
        self.record_button.clicked.connect(self.record_asked)
        for button in (self.replace_button, self.record_button, self.own_size_button):
            button.setCursor(Qt.PointingHandCursor)
            buttons.addWidget(button)
        buttons.addStretch(1)
        about.addLayout(buttons)
        # Its time: Loop, and the layer as long as it.
        timing = QHBoxLayout()
        timing.setSpacing(8)
        self.loop_box = QCheckBox(_('video_layer.video.loop'), objectName='video_layer_video_loop')
        self.loop_box.setToolTip(_('video_layer.video.loop_tip'))
        self.loop_box.toggled.connect(self._loop_toggled)
        timing.addWidget(self.loop_box)
        self.fit_button = QPushButton(_('video_layer.video.fit_length'), objectName='video_layer_video_fit')
        self.fit_button.setToolTip(_('video_layer.video.fit_length_tip'))
        self.fit_button.setCursor(Qt.PointingHandCursor)
        self.fit_button.clicked.connect(lambda: self.fit_length_asked.emit(dict(self.settings)))
        timing.addWidget(self.fit_button)
        timing.addStretch(1)
        about.addLayout(timing)
        about.addStretch(1)
        layout.addLayout(about, 1)
        self._show()

    def _show(self):
        pixmap = thumbnail(self.settings)
        if pixmap.isNull():
            self.thumbnail.setPixmap(QPixmap())
            self.thumbnail.setText(_('video_layer.video.none'))
        else:
            self.thumbnail.setPixmap(pixmap)
        self.name_label.setText(self.settings.get('name') or _('video_layer.video.none'))
        self.info_label.setText(describe(self.settings))
        self.missing_label.setVisible(bool(self.settings.get('path')) and video_layer_media.resolve(self.settings) is None)
        self.loop_box.blockSignals(True)
        self.loop_box.setChecked(bool(self.settings.get('loop')))
        self.loop_box.blockSignals(False)
        self.loop_box.setEnabled(float(self.settings.get('duration') or 0) > 0)
        self.own_size_button.setEnabled(bool(self.settings.get('width') and self.settings.get('height')))
        self.fit_button.setEnabled(float(self.settings.get('duration') or 0) > 0)

    def _loop_toggled(self, on):
        if bool(self.settings.get('loop')) == bool(on):
            return
        self.settings = dict(self.settings, loop=bool(on))
        self.changed.emit(dict(self.settings))

    def _replace(self):
        settings = ask_video(self)
        if settings is None:
            return
        self.settings = settings
        self._show()
        self.changed.emit(dict(settings))
