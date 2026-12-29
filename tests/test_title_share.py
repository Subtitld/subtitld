"""Sending a theme to subtitld.cc (modules/theme_share.py, interface/title_share.py): what the file says of
where it came from and what in it would be public; the window's pages, signed out and in, a new theme, a
remix and a next version, one refused, the window closed or gone back from; and Share in the title editor
and on a card. subtitld.cc is a fake here; tests/test_theme_api.py of its repository is the real one's.

Standalone script, like the other suites here. It puts this checkout's src/ on the path itself.
"""
import os, sys, tempfile, time
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
try:
    from PySide6 import QtWebEngineWidgets  # noqa: F401  (before the application)
except ImportError:
    pass
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QLabel, QPushButton
app = QApplication([])
from subtitld.modules import config, session, theme_doc, theme_share, theme_store, themes
from subtitld.modules import subtitldcc_service as service
from subtitld.modules.segment import Subtitle
from subtitld.modules.subtitldcc.client import ApiError
from subtitld.interface import html_theme_browser, title_editor, title_share
session.CONFIG = config.Config(Path(tempfile.mkdtemp()) / 'c.config')
session.SUBTITLE = Subtitle(segments=[])
session.VIDEO = {}

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}'[:260] + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


START = theme_doc.set_manifest(title_editor.STARTER.read_text(encoding='utf-8'), 'name', 'Card')
SHARE = 'Xk3pQ9aZ2bT'
SHARE = next(s for s in (SHARE[:10] + c for c in 'AEIMQUYcgkosw048') if theme_store.share_id_from(theme_store.theme_id(s)) == s)

print('the file')
check('says nothing at first', theme_share.origin(START), None)
said = theme_share.with_origin(START, SHARE, 3)
check('says where it came from', theme_share.origin(said), (SHARE, 3))
check('one line, and still a theme', (said.count('\n') - START.count('\n'), themes.parse(said).name), (1, 'Card'))
again = theme_share.with_origin(said, SHARE, 4)
check('said again: in its place', (again.count('subtitld-origin'), theme_share.origin(again), len(again) - len(said)), (1, (SHARE, 4), 0))
check('with no version', theme_share.origin(theme_share.with_origin(said, SHARE)), (SHARE, None))
theme_store.save_file(SHARE, 5, theme_doc.set_manifest(START, 'id', theme_store.theme_id(SHARE)).encode(), owner='marina')
installed = themes.available()[theme_store.theme_id(SHARE)]
check('a copy of one from subtitld.cc says which', theme_share.origin(theme_share.copied(installed)), (SHARE, 5))
check('and so does Edit design', theme_share.origin(title_editor._named(installed, 'Card')), (SHARE, 5))
builtin = themes.available()['subtitld.lower_third']
check("a copy of one of Subtitld's does not", theme_share.origin(theme_share.copied(builtin)), None)
FONT = '@font-face { font-family: "%s"; src: url("data:font/woff2;base64,AAAA"); }'
fonted = START.replace('<style>', '<style>' + FONT % 'Inter' + "@font-face{font-family: 'Lora' ;src:url(data:font/woff2;base64,BBBB)}" + FONT % 'Inter', 1)
check('its fonts', theme_share.fonts(fonted), ['Inter', 'Lora'])
words = START.replace('</body>', '<p title="A tip">Our  secret\nplan</p><!-- no --><img alt="Logo of us" src="data:image/png;base64,AAAA"></body>')
found = theme_share.texts(words)
check('its words', ([w for w in ('A tip', 'Our secret plan', 'Logo of us', 'What they do') if w in found], any('{' in w for w in found)),
      (['A tip', 'Our secret plan', 'Logo of us', 'What they do'], False))
check('its pictures', theme_share.pictures(words), theme_share.pictures(START) + 1)
check('versions', [theme_share.next_version(v) for v in ('26.12.1', '3', '', '1.9')], ['26.12.2', '4', '1', '1.10'])
sent = themes.parse(theme_share.to_send(builtin.html, 'Mine', '@ana'))
check("sent as a new one: whose, and the site's licence", (sent.name, sent.author, sent.licence), ('Mine', '@ana', 'CC-BY-4.0'))
sent = themes.parse(theme_share.to_send(builtin.html, 'Mine'))
check('as a next version: one up', (sent.author, sent.version), ('Subtitld', theme_share.next_version(builtin.version)))


def png():
    image = QImage(64, 36, QImage.Format_ARGB32)
    image.fill(0x80ff0000)
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    image.save(buffer, 'PNG')
    return bytes(data)


class Site:
    """subtitld.cc, answering from memory."""

    def __init__(self):
        self.meta_says = {'theme_uploads': True, 'font_licenses': ['OFL-1.1', 'MIT']}
        self.theme_says = None
        self.publish_as = ['ana', 'studio']
        self.asks, self.answer = 1, {'status': 'ready', 'preview': {'width': 64, 'height': 36}, 'problems': []}
        self.files, self.published, self.discarded = [], [], []
        self.fail_publish = None

    def meta(self):
        return self.meta_says

    def me(self):
        return {'handle': 'ana', 'name': 'Ana', 'publish_as': self.publish_as}

    def theme(self, share_id):
        if self.theme_says is None:
            raise ApiError(404, 'not_found', 'Not found.')
        return self.theme_says

    def send_theme(self, name, data, target=None):
        self.files.append((name, data.decode(), target))
        self.left = self.asks
        return {'id': f'u{len(self.files)}', 'status': 'checking'}

    def theme_upload(self, upload_id):
        self.left -= 1
        return {'id': upload_id, 'status': 'checking'} if self.left > 0 else {'id': upload_id, **self.answer}

    def theme_upload_preview(self, upload_id):
        return png()

    def discard_theme(self, upload_id):
        self.discarded.append(upload_id)

    def _publish(self, title, version, fields):
        self.published.append(fields)
        if self.fail_publish:
            error, self.fail_publish = self.fail_publish, None
            raise error
        return {'theme': {'share_id': SHARE, 'title': title, 'url': f'https://subtitld.cc/{SHARE}'}, 'version': version}

    def publish_theme(self, upload_id, **fields):
        return self._publish(fields['title'], 1, {'upload': upload_id, **fields})

    def new_theme_version(self, share_id, upload_id, **fields):
        return self._publish('Card on the site', fields['parent'] + 1, {'share_id': share_id, 'upload': upload_id, **fields})


connected = [True]
site = Site()
service.client = lambda token=None: site
service.is_connected = lambda: connected[0]
service.sign_in = lambda shown=None, cancelled=None: connected.__setitem__(0, True) or site.me()
title_share.ASK_S = 0.02


def until(does, seconds=10):
    end = time.monotonic() + seconds
    while not does() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.005)
    return bool(does())


def opened(html):
    global site
    site = Site()
    return title_share.ShareDialog(html)


def on(dialog, page):
    return until(lambda: dialog.pages.currentWidget() is getattr(dialog, page))


def shown(dialog):
    return ' | '.join(label.text() for label in dialog.pages.currentWidget().findChildren(QLabel) if label.isVisibleTo(dialog) and label.text())


def info(can_edit, version=3, **more):
    return {'share_id': SHARE, 'kind': 'title', 'title': 'Card on the site', 'owner': 'marina', 'version': version,
            'can_edit': can_edit, 'fonts': [{'family': 'Inter', 'license': 'MIT'}], **more}


print('a new theme')
d = opened(fonted)
check('the form', (on(d, 'form_page'), d.as_version, d.name_edit.text(), d.accept_button.isEnabled()), (True, None, 'Card', False))
check('who to publish as', [d.owner_box.itemText(n) for n in range(d.owner_box.count())], ['@ana', '@studio'])
for box in d.font_boxes.values():
    box.setCurrentIndex(1)
check('each font has a licence: on', d.accept_button.isEnabled(), True)
d.name_edit.setText('  ')
check('no name: not', d.accept_button.isEnabled(), False)
d.name_edit.setText('My "card"')
d.about_edit.setPlainText('For names.')
check('nothing sent yet', site.files, [])
site.asks = 3
d.accept_button.click()
check('drawn there', (on(d, 'check_page'), d.accept_button.isVisibleTo(d), d.findChild(QLabel, 'title_share_picture').pixmap().isNull()), (True, True, False))
name, html, target = site.files[0]
sent = themes.parse(html)
check('what was sent', (name, sent.name, sent.author, sent.description, target), ('My  card.html', 'My "card"', '@ana', 'For names.', None))
check('nothing public yet', site.published, [])
site.fail_publish = ApiError(503, 'x', 'Try later.')
d.accept_button.click()
until(lambda: d.error.isVisibleTo(d))
check('it failed: said, and tried again', (d.error.text(), d.accept_button.isEnabled()), ('Try later.', True))
d.accept_button.click()
check('published', (on(d, 'done_page'), d.link_edit.text(), d.reject_button.isVisibleTo(d)), (True, f'https://subtitld.cc/{SHARE}', False))
first, second = site.published
check('the same one both times', first == second, True)
check('as asked', {k: second[k] for k in ('owner', 'title', 'description', 'font_licenses')},
      {'owner': 'ana', 'title': 'My "card"', 'description': 'For names.', 'font_licenses': {'Inter': 'OFL-1.1', 'Lora': 'OFL-1.1'}})
check('the file to keep names it', (theme_share.origin(d.result_html), themes.parse(d.result_html).name), ((SHARE, 1), 'My "card"'))
d.accept_button.click()
check('closed, nothing thrown away', (d.result(), site.discarded), (1, []))

print('a remix')
d = opened(theme_share.with_origin(START, SHARE, 2))
site.theme_says = info(False)
on(d, 'form_page')
check('says of what', ('Card on the site' in shown(d), '@marina' in shown(d), d.as_version), (True, True, None))
d.accept_button.click()
on(d, 'check_page')
check('the line goes with it', theme_share.origin(site.files[0][1]), (SHARE, 2))
d.reject_button.click()
check('back: what was sent is thrown away', (until(lambda: site.discarded == ['u1']), d.pages.currentWidget() is d.form_page), (True, True))
d.reject()
check('closed without it', d.result_html, None)
d = opened(theme_share.with_origin(START, SHARE, 2))
check('of one that is gone: a theme like any', (on(d, 'form_page'), d.info), (True, None))
d.reject()

print('the next version')
d = opened(theme_share.with_origin(fonted, SHARE, 2))
site.theme_says = info(True)
on(d, 'form_page')
check('offered first', (d.is_version(), d.changes_edit.isVisibleTo(d), d.name_edit.isVisibleTo(d), '4' in d.as_version.text()), (True, True, False, True))
check('another was published since', '3' in shown(d) and any('2' in label.text() and '3' in label.text() for label in d.version_box.findChildren(QLabel)), True)
check("last time's licences", {family: box.currentData() for family, box in d.font_boxes.items()}, {'Inter': 'MIT', 'Lora': ''})
d.font_boxes['Lora'].setCurrentIndex(1)
check('what changed is asked for', d.accept_button.isEnabled(), False)
d.changes_edit.setPlainText('Bigger.')
d.accept_button.click()
on(d, 'check_page')
sent = themes.parse(site.files[0][1])
check('sent as that', (site.files[0][2], sent.name, sent.version), (SHARE, 'Card on the site', theme_share.next_version(themes.parse(START).version)))
site.fail_publish = ApiError(409, 'version_conflict', 'Someone published v4 since.')
d.accept_button.click()
until(lambda: d.error.isVisibleTo(d))
check('someone was first: said', d.error.text(), 'Someone published v4 since.')
d.accept_button.click()
on(d, 'done_page')
check('published', ({k: site.published[-1][k] for k in ('share_id', 'parent', 'changelog')}, theme_share.origin(d.result_html)),
      ({'share_id': SHARE, 'parent': 3, 'changelog': 'Bigger.'}, (SHARE, 4)))
d.reject()
d = opened(theme_share.with_origin(START, SHARE, 3))
site.theme_says = info(True)
on(d, 'form_page')
d.as_new.setChecked(True)
check('or a new one of it', (d.is_version(), d.name_edit.isVisibleTo(d), d.accept_button.isEnabled()), (False, True, True))
d.reject()

print('when it cannot be')
d = opened(START)
site.answer = {'status': 'blocked', 'error': None, 'preview': None,
               'problems': [{'code': 'duplicate', 'title': 'This theme is already on subtitld.cc', 'text': 'As “Other”.', 'share_id': SHARE}]}
on(d, 'form_page')
d.accept_button.click()
on(d, 'check_page')
check('refused: why, and no Publish', ('already on subtitld.cc' in shown(d), d.accept_button.isVisibleTo(d), len(d.check_page.findChildren(QPushButton))), (True, False, 1))
d.back()
site.answer = {'status': 'failed', 'preview': None}
d.accept_button.click()
on(d, 'check_page')
check("the site's own trouble", (title_share._('title_share.failed') in shown(d), d.accept_button.isVisibleTo(d)), (True, False))
d.back()
site.asks = 10 ** 6
d.accept_button.click()
until(lambda: len(site.files) == 3)
d.reject()
check('closed while it is drawn: thrown away there', until(lambda: 'u3' in site.discarded), True)
d = opened(START)
site.meta_says = {}
check('a site that cannot yet', (until(lambda: d.wait_text.text() == title_share._('title_share.not_yet')), d.accept_button.isVisibleTo(d)), (True, False))
d.reject()

print('signed out')
connected[0] = False
d = opened(START)
check('asked to sign in', (d.pages.currentWidget() is d.wait_page, d.accept_button.text()), (True, title_share._('theme_store.sign_in')))
d.accept_button.click()
check('then the form', on(d, 'form_page'), True)
d.reject()

print('in the editor')
asked = []


def published(html, parent):
    asked.append(html)
    return theme_share.with_origin(theme_doc.set_manifest(html, 'name', 'On the site'), SHARE, 1)


title_share.share, was = published, title_share.share
made = themes.save_own(START)
e = title_editor.TitleEditor(made.html, 'title')
before = e.code.text()
e.share_button.click()
check('the file as it is', asked[-1], made.html)
check('kept in the code', (theme_share.origin(e.text()), e.name_edit.text(), e.ok, e.changed()), ((SHARE, 1), 'On the site', True, True))
e.undo()
check('a step of its undo', e.code.text(), before)
e.code.setPlainText(before.replace('</style>', ''))
check('while it is typed: not', e.share_button.isEnabled(), False)
e._closed(0)
print('on a card')
card = html_theme_browser.installed_info(made)
check('one made here', (card['shareable'], html_theme_browser.installed_info(builtin)['shareable'], html_theme_browser.installed_info(installed)['shareable']),
      (True, False, False))
browser = html_theme_browser.HtmlThemeBrowser('title')
mine = next(c for c in browser.mine if c.info['theme_id'] == made.id)
mine.share.click()
check('sent, and kept in its place', (theme_share.origin(themes.available()[made.id].html), themes.available()[made.id].name), ((SHARE, 1), 'On the site'))
print('FAILED: %s' % fails if fails else 'ALL PASS')
sys.stdout.flush()
os._exit(1 if fails else 0)
