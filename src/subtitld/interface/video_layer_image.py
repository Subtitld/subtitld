"""Image's settings (modules.video_layer_builtin), in its section of a video
layer's pile (interface.video_layer_pile): the picture, small, and beside
it its file's name and size, a button that puts another picture in its
place and one that gives the layer the picture's own size again.

Image is added to a pile with a picture from the computer (`ask_picture`):
asked for first, and not added when none is picked. A layer that had no
other effect then takes the picture's own size, in the middle of the video
(`own_region`), at most nine tenths of it; it is moved, sized and turned
from the placement under the pile, as any layer.
"""

import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget

from subtitld.interface.translation import _
from subtitld.modules import canvas, session, video_layer_builtin as builtin

FILTER_PATTERNS = '*.png *.jpg *.jpeg *.webp *.bmp *.gif *.tif *.tiff'
THUMBNAIL = (96, 64)
_last_folder = ['']


def ask_picture(parent):
    """Image's settings from a picture file the person picks, or None (none
    picked, or it could not be read: they are told)."""
    folder = _last_folder[0] or os.path.dirname((session.VIDEO or {}).get('filepath') or '') \
        or str(getattr(session, 'PATH_HOME', '') or os.path.expanduser('~'))
    path = QFileDialog.getOpenFileName(parent=parent, caption=_('video_layer.image.choose'), dir=folder,
                                       filter=_('video_layer.image.pictures') + f' ({FILTER_PATTERNS})')[0]
    if not path:
        return None
    _last_folder[0] = os.path.dirname(path)
    settings, error = builtin.image_from_file(path)
    if settings is None:
        QMessageBox.warning(parent, _('video_layer.image.choose'),
                            _('video_layer.image.failed') + '\n' + os.path.basename(path) + ': ' + error)
    return settings


def video_size():
    """(width, height) of the picture the layers are laid on: the video's,
    the canvas's for a file with no picture, else 1920 x 1080."""
    video = session.VIDEO if isinstance(session.VIDEO, dict) else {}
    try:
        width, height = int(video.get('width') or 0), int(video.get('height') or 0)
    except (TypeError, ValueError):
        width = height = 0
    if (width <= 0 or height <= 0) and video.get('filepath') and not canvas.is_audio(video):
        from subtitld.modules import video_layers
        width, height = video_layers.picture_size(video['filepath'])
    if width <= 0 or height <= 0:
        shown = getattr(session.SUBTITLE, 'canvas', None) if session.SUBTITLE is not None else None
        if isinstance(shown, dict):
            width, height = int(shown.get('width') or 0), int(shown.get('height') or 0)
    return (width, height) if width > 0 and height > 0 else canvas.DEFAULT_SIZE


def own_region(settings):
    """The region the picture of `settings` takes at its own size, in the
    middle of the video (builtin.natural_region); None when it has no size."""
    return builtin.natural_region(int(settings.get('width') or 0), int(settings.get('height') or 0), *video_size())


class ImageEditor(QWidget):
    """Image's settings; `changed(settings)` when another picture is put in
    its place, `own_size_asked(settings)` for the layer to take the
    picture's own size."""

    changed = Signal(dict)
    own_size_asked = Signal(dict)

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.setObjectName('video_layer_image')
        self.settings = builtin.image_settings(settings)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 8)
        layout.setSpacing(8)
        self.thumbnail = QLabel(objectName='video_layer_image_thumbnail')
        self.thumbnail.setFixedSize(*THUMBNAIL)
        self.thumbnail.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.thumbnail, 0, Qt.AlignTop)
        about = QVBoxLayout()
        about.setSpacing(2)
        self.name_label = QLabel(objectName='video_layer_image_name')
        self.name_label.setWordWrap(True)
        about.addWidget(self.name_label)
        self.size_label = QLabel(objectName='video_layer_image_size')
        self.size_label.setProperty('class', 'widget_label')
        about.addWidget(self.size_label)
        about.addStretch(1)
        buttons = QHBoxLayout()
        buttons.setSpacing(4)
        self.replace_button = QPushButton(_('video_layer.image.replace'), objectName='video_layer_image_replace')
        self.replace_button.setToolTip(_('video_layer.image.replace_tip'))
        self.replace_button.setCursor(Qt.PointingHandCursor)
        self.replace_button.clicked.connect(self._replace)
        buttons.addWidget(self.replace_button)
        self.own_size_button = QPushButton(_('video_layer.image.own_size'), objectName='video_layer_image_own_size')
        self.own_size_button.setToolTip(_('video_layer.image.own_size_tip'))
        self.own_size_button.setCursor(Qt.PointingHandCursor)
        self.own_size_button.clicked.connect(lambda: self.own_size_asked.emit(dict(self.settings)))
        buttons.addWidget(self.own_size_button)
        buttons.addStretch(1)
        about.addLayout(buttons)
        layout.addLayout(about, 1)
        self._show()

    def _show(self):
        image = builtin.picture(self.settings)
        if image.isNull():
            self.thumbnail.setPixmap(QPixmap())
            self.thumbnail.setText(_('video_layer.image.none'))
        else:
            pixmap = QPixmap.fromImage(image).scaled(*THUMBNAIL, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self.thumbnail.setPixmap(pixmap)
        self.name_label.setText(self.settings.get('name') or _('video_layer.image.none'))
        width, height = self.settings.get('width') or 0, self.settings.get('height') or 0
        self.size_label.setText(f'{width} × {height} px' if width and height else '')
        self.own_size_button.setEnabled(bool(width and height))

    def _replace(self):
        settings = ask_picture(self)
        if settings is None:
            return
        self.settings = settings
        self._show()
        self.changed.emit(dict(settings))
