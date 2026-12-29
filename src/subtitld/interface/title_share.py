"""Sending a theme made in the title editor to subtitld.cc: the window behind
Share in the editor, and on the card of one of the user's own themes.

A page at a time:

1. Sign in, when signed out.
2. What it is: the next version of a theme of theirs, when it came from one
   they may publish to, or a new theme: a remix, when it came from someone
   else's. Its name, a few words, who publishes it, the licence of each font
   in it, and every word and picture in the file, as all of it is public.
3. subtitld.cc checks it and draws it, which can take a minute; then the
   picture it drew, or why it cannot be published.
4. Published: the link to its page.

Nothing is sent before Continue, and nothing public before Publish. The video
behind the design, and the texts it was tried with, are not in the file.
"""

import time
import uuid

from PySide6.QtCore import QSize, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QGuiApplication, QPainter, QPixmap
from PySide6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QRadioButton,
                               QScrollArea, QStackedWidget, QVBoxLayout, QWidget)

from subtitld.interface import utils
from subtitld.interface.translation import _
from subtitld.modules import theme_share, themes
from subtitld.modules import subtitldcc_service as service

ASK_S = 1.5                     # how often subtitld.cc is asked whether it is drawn
GIVE_UP_S = 180
PICTURE = QSize(560, 315)
WORDS = 600                     # characters of the file's texts shown


class Stopped(Exception):
    """The window was closed while subtitld.cc worked."""


def _label(text='', kind=None):
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextFormat(Qt.PlainText)
    label.setMinimumWidth(1)
    if kind:
        label.setProperty('class', kind)
    return label


class ShareDialog(utils.SimpleDialog):
    """`html`: the theme's file. After publishing, `result_html` is the file
    as the user should keep it, naming what it was published as."""

    def __init__(self, html, parent=None):
        super().__init__(parent, title=_('title_share.title'))
        self.setObjectName('title_share')
        self.html = html
        self.theme = themes.parse(html)
        self.origin = theme_share.origin(html)
        self.result_html = None
        self.info = None                # what subtitld.cc says of the theme it came from
        self.upload = None
        self.sent = None                # the file as it went up
        self.link = ''
        self.ended = False
        self.asked = 0                  # which question the answer that comes is to
        self.setFixedWidth(620)
        self.pages = QStackedWidget()
        self.content.layout().addWidget(self.pages)
        self.error = _label()
        self.error.setObjectName('subtitldcc_error')
        self.error.hide()
        self.content.layout().addWidget(self.error)

        self.wait_page, page = self._page()
        self.wait_text = _label()
        page.addWidget(self.wait_text)
        page.addStretch()
        self.form_page = QWidget()
        QVBoxLayout(self.form_page).setContentsMargins(0, 0, 0, 0)
        self.pages.addWidget(self.form_page)
        self.check_page, self.check = self._page()
        self.done_page, page = self._page()
        self.done_text = _label()
        page.addWidget(self.done_text)
        self.link_edit = QLineEdit()
        self.link_edit.setObjectName('title_share_link')
        self.link_edit.setReadOnly(True)
        copy = QPushButton(_('subtitldcc.copy_link'))
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.link))
        see = QPushButton(_('title_share.open_page'))
        see.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self.link)))
        row = QHBoxLayout()
        row.addWidget(self.link_edit, 1)
        row.addWidget(copy)
        row.addWidget(see)
        page.addLayout(row)
        page.addWidget(_label(_('title_share.keep_note')))
        page.addStretch()
        # Enter in a field is the field's.
        for button in (self.accept_button, self.reject_button, copy, see):
            button.setAutoDefault(False)
            button.setDefault(False)
        self.resize(620, 560)
        self.begin()

    def _page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.pages.addWidget(page)
        return page, layout

    def _show(self, page, button=None):
        """`page`, with what its button does (none: nothing to press yet)."""
        self.pages.setCurrentWidget(page)
        self.error.hide()
        self.accept_button.setVisible(button is not None)
        self.accept_button.setEnabled(True)
        self.accept_button.setText(button or '')
        self.reject_button.setText(_('title_share.back' if page is self.check_page else 'subtitldcc.cancel'))
        self.reject_button.setVisible(page is not self.done_page)

    def _wait(self, text):
        self.wait_text.setText(text)
        self._show(self.wait_page)

    def _fail(self, error):
        if service.error_code(error) == 'unauthorized':
            service.forget_account()
            self.begin()
        self.error.setText(service.error_message(error, _))
        self.error.show()

    def _call(self, function, done, failed):
        """In the background; an answer that comes after the window closed,
        or after another was asked for, is let go."""
        self.asked += 1
        mine = self.asked

        def current(then):
            return lambda value: None if self.ended or mine != self.asked else then(value)
        service.call(function, current(done), current(failed))
        return lambda: self.ended or mine != self.asked

    # --- 1. Sign in, and what subtitld.cc knows ---------------------------------------
    def begin(self):
        if not service.is_connected():
            self._wait(_('title_share.sign_in'))
            self.accept_button.setText(_('theme_store.sign_in'))
            self.accept_button.show()
            return
        self._wait(_('title_share.asking'))

        def ask():
            client = service.client()
            meta, me = client.meta(), client.me()
            info = None
            if self.origin and meta.get('theme_uploads'):
                try:
                    info = client.theme(self.origin[0])
                except service.ApiError as error:
                    if error.status not in (404, 451):
                        raise           # not there any more is no reason to stop
            return meta, me, info

        def answered(answer):
            self.meta, me, info = answer
            service.remember_account(me)
            if not self.meta.get('theme_uploads'):
                self._wait(_('title_share.not_yet'))
                return
            self.info = info if info and info.get('kind') == self.theme.kind else None
            self.owners = me.get('publish_as') or [me['handle']]
            self._build_form()

        def failed(error):
            self._fail(error)
            if self.pages.currentWidget() is self.wait_page and service.is_connected():
                self.wait_text.setText('')
                self.accept_button.setText(_('title_share.again'))
                self.accept_button.show()
        self._call(ask, answered, failed)

    def _sign_in(self):
        self._wait(_('theme_store.signing_in'))

        def failed(error):
            self.begin()
            if service.error_code(error) != 'canceled':
                self._fail(error)

        def signed_in(me):
            service.remember_account(me)
            self.begin()
        closed = [False]
        self.stop_sign_in = lambda: closed.__setitem__(0, True)
        self._call(lambda: service.sign_in(None, cancelled=lambda: closed[0]), signed_in, failed)

    # --- 2. What it is -----------------------------------------------------------------
    def _build_form(self):
        old = self.form_page.layout().takeAt(0)
        if old is not None and old.widget() is not None:
            old.widget().deleteLater()
        area = QScrollArea()
        area.setObjectName('title_share_form')
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        inside = QWidget()
        inside.setProperty('class', 'transparent_panel')
        area.setWidget(inside)
        self.form_page.layout().addWidget(area)
        form = QVBoxLayout(inside)
        form.setContentsMargins(0, 0, 8, 0)
        form.setSpacing(10)

        self.as_version = self.as_new = None
        if self.info and self.info.get('can_edit'):
            self.as_version = QRadioButton(_('title_share.as_version').format(
                version=self.info['version'] + 1, name=self.info['title']))
            self.as_version.setObjectName('title_share_as_version')
            self.as_new = QRadioButton(_('title_share.as_new'))
            self.as_new.setObjectName('title_share_as_new')
            self.as_version.setChecked(True)
            self.as_version.toggled.connect(self._show_kind)
            form.addWidget(self.as_version)
            form.addWidget(self.as_new)

        self.new_box, new = self._box(form)
        self.name_edit = QLineEdit(self.theme.name)
        self.name_edit.setObjectName('title_share_name')
        self.name_edit.setMaxLength(300)
        self.name_edit.textChanged.connect(self._ready)
        self._field(new, _('title_editor.name'), self.name_edit)
        self.about_edit = self._text('title_share_about', self.theme.description if self._own_words() else '')
        self._field(new, _('subtitldcc.field_description'), self.about_edit)
        self.owner_box = QComboBox()
        self.owner_box.setObjectName('title_share_owner')
        for handle in self.owners:
            self.owner_box.addItem(f'@{handle}', handle)
        owner = self._field(new, _('subtitldcc.field_owner'), self.owner_box)
        owner.setVisible(len(self.owners) > 1)
        if self.info:
            by = f"@{self.info['owner']}" if self.info.get('owner') else _('title_share.nobody')
            new.addWidget(_label(_('title_share.remix_note').format(name=self.info['title'], owner=by)))

        self.version_box, version = self._box(form)
        self.changes_edit = self._text('title_share_changes', '')
        self.changes_edit.textChanged.connect(self._ready)
        self._field(version, _('title_share.what_changed'), self.changes_edit)
        if self.as_version is not None and self.origin[1] and self.origin[1] < self.info['version']:
            version.addWidget(_label(_('title_share.newer_there').format(mine=self.origin[1], version=self.info['version'])))

        self.font_boxes = {}
        families = theme_share.fonts(self.html)
        if families:
            form.addWidget(_label(_('title_share.fonts'), 'widget_label'))
            form.addWidget(_label(_('title_share.fonts_note')))
            known = {one.get('family'): one.get('license') for one in (self.info or {}).get('fonts') or []}
            for family in families:
                box = QComboBox()
                box.setProperty('font_family', family)
                box.addItem(_('title_share.font_choose'), '')
                for licence in self.meta.get('font_licenses') or []:
                    box.addItem(licence, licence)
                box.setCurrentIndex(max(0, box.findData(known.get(family) or '')))
                box.currentIndexChanged.connect(self._ready)
                self._field(form, family, box)
                self.font_boxes[family] = box

        form.addWidget(_label(_('title_share.public'), 'widget_label'))
        form.addWidget(_label(f"{_('title_share.public_note')} {_('title_share.licence')}"))
        words = ' · '.join(theme_share.texts(self.html))
        if words:
            shown = _label(words if len(words) <= WORDS else words[:WORDS] + '…')
            shown.setObjectName('title_share_words')
            form.addWidget(shown)
        pictures = theme_share.pictures(self.html)
        if pictures:
            form.addWidget(_label(_('title_share.pictures').format(count=pictures)))
        form.addStretch()
        self._show_form()
        self._show_kind()

    def _own_words(self):
        """Whether its description is of this theme, not of the one it was
        copied from."""
        return bool(self.info and self.info.get('can_edit')) or not (self.theme.author or self.origin)

    @staticmethod
    def _box(form):
        box = QWidget()
        box.setProperty('class', 'transparent_panel')
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        form.addWidget(box)
        return box, layout

    @staticmethod
    def _text(name, text):
        edit = QPlainTextEdit(text)
        edit.setObjectName(name)
        edit.setTabChangesFocus(True)
        edit.setFixedHeight(64)
        return edit

    @staticmethod
    def _field(form, name, widget):
        box = QWidget()
        box.setProperty('class', 'transparent_panel')
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        layout.addWidget(_label(name, 'widget_label'))
        layout.addWidget(widget)
        widget.setAccessibleName(name)
        form.addWidget(box)
        return box

    def is_version(self):
        return self.as_version is not None and self.as_version.isChecked()

    def _show_kind(self, *_on):
        self.version_box.setVisible(self.is_version())
        self.new_box.setVisible(not self.is_version())
        self._ready()

    def _show_form(self):
        self._show(self.form_page, _('subtitldcc.continue'))
        self._ready()

    def _ready(self, *_changed):
        """Continue once all it needs is there."""
        if self.pages.currentWidget() is not self.form_page:
            return
        needed = self.changes_edit.toPlainText() if self.is_version() else self.name_edit.text()
        self.accept_button.setEnabled(bool(needed.strip()) and all(box.currentData() for box in self.font_boxes.values()))

    # --- 3. Checked and drawn there ------------------------------------------------------
    def send(self):
        version = self.is_version()
        name = self.info['title'] if version else self.name_edit.text().strip()
        target = self.info['share_id'] if version else None
        html = self.html if version else theme_share.theme_doc.set_manifest(
            self.html, 'description', self.about_edit.toPlainText().strip())
        self.sent = theme_share.to_send(html, name, None if version else '@' + self.owner_box.currentData())
        data = self.sent.encode('utf-8')
        self.key = str(uuid.uuid4())    # a publish tried again is the same one
        self._wait(_('title_share.checking'))

        def work():
            client = service.client()
            upload = client.send_theme(theme_share.file_name(name), data, target=target)
            until = time.monotonic() + GIVE_UP_S
            while upload['status'] == 'checking':
                if stopped():
                    client.discard_theme(upload['id'])
                    raise Stopped()
                if time.monotonic() > until:
                    return {**upload, 'status': 'failed'}, b''
                time.sleep(ASK_S)
                upload = client.theme_upload(upload['id'])
            picture = client.theme_upload_preview(upload['id']) if upload.get('preview') else b''
            if stopped():
                client.discard_theme(upload['id'])
                raise Stopped()
            return upload, picture

        def done(answer):
            self.upload, picture = answer
            self._show_check(picture)

        def failed(error):
            self._show_form()
            self._fail(error)
        stopped = lambda: self.ended or self.asked != mine      # noqa: E731
        mine = self.asked + 1
        self._call(work, done, failed)

    def _show_check(self, picture):
        while self.check.count():
            item = self.check.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
        status = self.upload['status']
        self.check.addWidget(_label(_(f'title_share.{status}')))
        if picture:
            shown = QLabel()
            shown.setObjectName('title_share_picture')
            shown.setAlignment(Qt.AlignCenter)
            shown.setPixmap(over_squares(picture, PICTURE, self.devicePixelRatioF()))
            shown.setAccessibleName(_('theme_store.preview_of').format(name=self.name_edit.text()))
            self.check.addWidget(shown)
        reasons = [(one['title'], one['text'], one.get('share_id')) for one in self.upload.get('problems') or []]
        if self.upload.get('error'):
            reasons.insert(0, ('', self.upload['error'], None))
        for title, text, share_id in reasons:
            box = QWidget()
            box.setObjectName('subtitldcc_problem')
            box.setProperty('severity', 'block')
            box.setAttribute(Qt.WA_StyledBackground, True)
            layout = QVBoxLayout(box)
            layout.setContentsMargins(10, 8, 10, 8)
            layout.addWidget(_label(f'{title}\n{text}'.strip()))
            if share_id:
                see = QPushButton(_('title_share.open_page'))
                see.setAutoDefault(False)
                see.clicked.connect(lambda _on=False, one=share_id: QDesktopServices.openUrl(QUrl(service.site_url(one))))
                layout.addWidget(see, 0, Qt.AlignLeft)
            self.check.addWidget(box)
        if status == 'ready':
            self.check.addWidget(_label(_('title_share.licence')))
        self.check.addStretch()
        self._show(self.check_page, _('subtitldcc.publish') if status == 'ready' else None)

    def back(self):
        self._discard()
        self._show_form()

    def _discard(self):
        if self.upload is not None and self.result_html is None:
            upload_id = self.upload['id']
            service.call(lambda: service.client().discard_theme(upload_id))
        self.upload = None

    # --- 4. Published ---------------------------------------------------------------------
    def publish(self):
        fields = {'font_licenses': {family: box.currentData() for family, box in self.font_boxes.items()}}
        upload_id, key = self.upload['id'], self.key
        if self.is_version():
            share_id, parent, changes = self.info['share_id'], self.info['version'], self.changes_edit.toPlainText().strip()[:500]
            work = lambda: service.client().new_theme_version(          # noqa: E731
                share_id, upload_id, parent=parent, changelog=changes, idempotency_key=key, **fields)
        else:
            fields.update(owner=self.owner_box.currentData(), title=self.name_edit.text().strip(),
                          description=self.about_edit.toPlainText().strip()[:5000])
            work = lambda: service.client().publish_theme(upload_id, idempotency_key=key, **fields)     # noqa: E731
        self.accept_button.setEnabled(False)
        self.reject_button.setEnabled(False)

        def done(answer):
            self.reject_button.setEnabled(True)
            theme, version = answer['theme'], answer['version']
            self.result_html = theme_share.with_origin(self.sent, theme['share_id'], version)
            self.link = theme.get('url') or service.site_url(theme['share_id'])
            self.link_edit.setText(self.link)
            self.done_text.setText(_('title_share.published').format(name=theme['title'], version=version))
            self._show(self.done_page, _('theme_store.close'))

        def failed(error):
            self.reject_button.setEnabled(True)
            self.accept_button.setEnabled(True)
            self._fail(error)
        self._call(work, done, failed)

    # --- Its buttons ------------------------------------------------------------------------
    def accept(self):
        page = self.pages.currentWidget()
        if page is self.wait_page:
            self.begin() if service.is_connected() else self._sign_in()
        elif page is self.form_page:
            self.send()
        elif page is self.check_page:
            self.publish()
        else:
            self._end()

    def reject(self):
        """Back from what was checked, else closed. Once Publish is pressed,
        only when it is known how that went."""
        if self.pages.currentWidget() is self.done_page:
            self._end()
        elif not self.reject_button.isEnabled():
            return
        elif self.pages.currentWidget() is self.check_page:
            self.back()
        else:
            self._end()

    stop_sign_in = staticmethod(lambda: None)

    def _end(self):
        self.ended = True
        self.stop_sign_in()
        self._discard()
        self.done(int(self.result_html is not None))


def over_squares(data, size, ratio=1.0):
    """A picture (PNG) with nothing behind it, over the squares that stand
    for that."""
    picture = QPixmap()
    picture.loadFromData(data)
    whole = QPixmap(size * ratio)
    painter = QPainter(whole)
    side = round(12 * ratio)
    for y in range(0, whole.height(), side):
        for x in range(0, whole.width(), side):
            painter.fillRect(x, y, side, side, QColor('#4d5a66' if (x // side + y // side) % 2 else '#5b6975'))
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    shown = picture.scaled(whole.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
    painter.drawPixmap((whole.width() - shown.width()) // 2, (whole.height() - shown.height()) // 2, shown)
    painter.end()
    whole.setDevicePixelRatio(ratio)
    return whole


def share(html, parent):
    """Send a theme's file to subtitld.cc: the file to keep once it is
    published, None when it was not."""
    dialog = ShareDialog(html, parent)
    if parent is not None:
        dialog.setStyleSheet(parent.styleSheet())
    dialog.exec()
    return dialog.result_html
