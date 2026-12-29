"""The process that renders the preview's subtitles (see subtitle_renderer).

Subtitld starts it with --subtitle-render-worker and keeps QtWebEngine out of
its own process: there, any Python event filter on the whole application
(the frameless window has one) and a QtWebEngine view crash PySide, and
Chromium going away cannot take the editor with it.

A style is HTML that may come from anyone, so its page reaches nothing but
local files in the style's own folder and Subtitld's, and data: and blob:
URLs: no network, no other file. Chromium's sandbox is on too, where it can
start: where it cannot (Ubuntu 24.04 on keeps unprivileged user namespaces
from programs it has no AppArmor profile for, an AppImage among them), the
first page dies before it is ready, and the helper exits with
NO_SANDBOX_EXIT for Subtitld to start it again without the sandbox
(--no-sandbox: an argument, which reaches it through any wrapper, a
Flatpak's or a Snap's, where the environment may not). As root (a
container), Chromium will not start with it at all: off from the start.

It draws offscreen and in software: no window, no GPU, the same pixels
everywhere. The fonts Subtitld comes with are declared to every page, so a
style that names Montserrat gets it on a system that has not got it. A few views load the style's template with host.js in it; each
renders one job at a time, checks the capture is that job's (the number
host.js draws under the stage, and the view's size), crops it to the
subtitle and sends it back. An urgent job (a subtitle on screen with no
layer yet) goes before the others, and one view is kept for urgent jobs
alone, so rendering ahead never keeps one waiting.

Commands come on stdin, a JSON line each:

    {"cmd": "template", "path": "/…/style.html"}       load a style
    {"cmd": "render", "id": 7, "size": [w, h], "page": {…}, "urgent": false}
    {"cmd": "render", …, "template": "/…/theme.html"}  one in a template of its own
    {"cmd": "quit"}

A job may name a template other than the style's (a title's theme,
modules.title_themes): it is rendered in views of that template's, two of
them made the first time it is asked for, one kept for its urgent jobs; a
few such templates are kept, the one asked for longest ago given up first.
One with jobs left is not given up for another: the other's jobs wait until
one is done, so any number of templates asked for at once all get drawn.

Results go to stdout: a JSON line, then the pixels it announces (`bytes`
of premultiplied ARGB32, w × h, rows w × 4 bytes long):

    {"hello": {"views": 3}}
    {"ready": true}                                    a page is ready, once
    {"id": 7, "rect": [x, y, w, h] or null, "w": …, "h": …, "bytes": …,
     "middle": [x, y] or null,                          the cue's own middle, unclipped
     "moves": {…}}                                      what moves after its intro (modules.theme_moves)
    {"id": 7, "rect": null, "inspect": {…}}            a job whose page asks to `inspect`: where the
                                                       elements the title editor numbered are, no picture
    {"id": 7, "rect": null, "dropped": true}           its template got nowhere while others waited: ask
                                                       again if it is wanted
"""

import json
import logging
import os
import sys
import threading
import time

log = logging.getLogger(__name__)

STRIP = 12                    # host.js: the strip under the stage with the job's number
VIEWS = 3
OTHER_VIEWS = 2               # views of a template a job names (a title theme's)
OTHER_TEMPLATES = 3           # such templates kept at once, and twice as many while they all have jobs
STUCK = 20.0                  # seconds a template with jobs may get nowhere before one that waits takes its place
PAINT_LOOK_MS = 4             # a capture Chromium has not painted the job in yet: looked at again this soon,
PAINT_WAIT_MS = 800           # for this long, before the job is drawn anew
NO_SANDBOX_EXIT = 75          # Chromium's sandbox cannot start here: start the helper without it
# Qt's scaling, kept out of the helper: the sizes it gets are device pixels
# already, and at another scale it grabs its view at that scale, the crop of
# a cue misses it and the layer comes back empty.
SCALING_VARIABLES = ('QT_SCALE_FACTOR', 'QT_SCREEN_SCALE_FACTORS', 'QT_AUTO_SCREEN_SCALE_FACTOR',
                     'QT_ENABLE_HIGHDPI_SCALING', 'QT_SCALE_FACTOR_ROUNDING_POLICY', 'QT_FONT_DPI')

# The fonts Subtitld comes with (graphics/), by file name: family, weight, italic.
_WEIGHTS = {'Thin': 100, 'ExtraLight': 200, 'Light': 300, 'Regular': 400, 'Medium': 500, 'SemiBold': 600,
            'Bold': 700, 'ExtraBold': 800, 'Black': 900}
_UBUNTU = {'Th': 100, 'L': 300, 'R': 400, 'M': 500, 'B': 700}


def _font_face(path):
    """(family, weight, italic) of a font Subtitld comes with, or None."""
    family, _, style = path.stem.partition('-')
    if family == 'Montserrat':
        italic = style.endswith('Italic')
        weight = _WEIGHTS.get(style[:-len('Italic')] if italic else style) or (400 if style == 'Italic' else None)
        return (family, weight, italic) if weight else None
    if family in ('Ubuntu', 'UbuntuMono'):
        if style == 'C':
            return 'Ubuntu Condensed', 400, False
        italic = style.endswith('I') and style != 'I'
        weight = _UBUNTU.get(style[:-1] if italic else style)
        return ('Ubuntu Mono' if family == 'UbuntuMono' else 'Ubuntu', weight, italic) if weight else None
    return None


def bundled_font_faces(folder):
    """@font-face rules for the fonts in `folder`: Chromium finds fonts
    through the system, and these are Subtitld's own (Qt has them; the
    system may not), so a style that names one gets it everywhere."""
    rules = []
    for path in sorted(folder.glob('*.ttf')):
        face = _font_face(path)
        if face is None:
            continue
        family, weight, italic = face
        rules.append(f'@font-face {{ font-family: "{family}"; src: url("{path.as_uri()}"); '
                     f'font-weight: {weight}; font-style: {"italic" if italic else "normal"}; }}')
    return '\n'.join(rules)


def nothing_drawn(data, html):
    """Whether a capture has nothing of a cue that was to have text in it:
    Chromium has a cue laid out before it can draw it (a font of the style's
    still loading draws no glyph at all), and the strip under the stage draws
    meanwhile, so nothing but the pixels says a capture is early. A cue with
    no text of its own draws nothing by rights.

    `data` is premultiplied ARGB32, where a pixel drawn over nothing is four
    zero bytes whichever way round they go. Stripped from the left, which stops
    at the first pixel drawn: a whole picture is 8 MB to go through."""
    return bool(data) and bool(html) and not data.lstrip(b'\0')


def _read_stamp(image, height):
    number = 0
    for k in range(16):
        x, y = 4 + 10 * k + 4, height + 6
        if 0 <= x < image.width() and 0 <= y < image.height():
            colour = image.pixelColor(x, y)
            if colour.alpha() > 128 and colour.lightness() > 128:
                number |= 1 << k
    return number


def main():
    # Quiet unless Subtitld was started with --debug (modules/console): the
    # flag comes in the environment. Before Qt and Chromium load.
    from subtitld.modules import console
    console.configure()
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    # No display at all: Qt's offscreen platform still reaches for GLX when
    # there is an X display, and aborts where it has none (Xvfb, some VMs).
    os.environ['QT_QPA_OFFSCREEN_NO_GLX'] = '1'
    for name in ('DISPLAY', 'WAYLAND_DISPLAY'):
        os.environ.pop(name, None)
    # Nor a platform theme: the Flatpak sets gtk3 for the app, and Qt's gtk3
    # theme calls gtk_init(), which ends the process with no display to open
    # (an X11 session, a CI runner; on Wayland GDK finds wayland-0 anyway).
    os.environ.pop('QT_QPA_PLATFORMTHEME', None)
    # At scale 1, whatever started it (SCALING_VARIABLES).
    for name in SCALING_VARIABLES:
        os.environ.pop(name, None)
    if '--no-sandbox' in sys.argv[1:] or (hasattr(os, 'geteuid') and os.geteuid() == 0):
        os.environ['QTWEBENGINE_DISABLE_SANDBOX'] = '1'
    os.environ['QT_QUICK_BACKEND'] = 'software'
    flags = os.environ.get('QTWEBENGINE_CHROMIUM_FLAGS', '')
    if '--disable-gpu' not in flags:
        os.environ['QTWEBENGINE_CHROMIUM_FLAGS'] = (flags + ' --disable-gpu').strip()

    from PySide6 import QtWebEngineWidgets  # noqa: F401  (before the application)
    from PySide6.QtCore import QObject, QRect, QTimer, QUrl, Qt, Signal
    from PySide6.QtGui import QImage
    from PySide6.QtWebEngineCore import (QWebEnginePage, QWebEngineProfile, QWebEngineScript,
                                         QWebEngineUrlRequestInterceptor)
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWidgets import QApplication
    from shiboken6 import isValid

    from subtitld.modules import session

    host_script = (session.PATH_SUBTITLD / 'subtitle_styles' / 'host.js').read_text(encoding='utf-8')
    fonts_script = ('(() => { const css = document.createElement("style"); css.id = "subtitld-fonts"; '
                    f'css.textContent = {json.dumps(bundled_font_faces(session.PATH_SUBTITLD_GRAPHICS))}; '
                    'document.head.prepend(css); })();')
    out = sys.stdout.buffer

    def send(header, payload=b''):
        out.write(json.dumps(header).encode() + b'\n')
        if payload:
            out.write(payload)
        out.flush()

    class Interceptor(QWebEngineUrlRequestInterceptor):
        """Local files of the style and of Subtitld, data: and blob:;
        nothing else."""

        def __init__(self):
            super().__init__()
            self.roots = (os.path.realpath(session.PATH_SUBTITLD),)

        def allow(self, *folders):
            self.roots = (os.path.realpath(session.PATH_SUBTITLD),) + tuple(os.path.realpath(f) for f in folders)

        def interceptRequest(self, info):
            url = info.requestUrl()
            scheme = url.scheme()
            if scheme in ('data', 'blob', 'about'):
                return
            if scheme == 'file':
                path = os.path.realpath(url.toLocalFile())
                if any(path == root or path.startswith(root + os.sep) for root in self.roots):
                    return
            log.info('a style asked for %s: refused', url.toDisplayString()[:200])
            info.block(True)

    class Page(QWebEnginePage):
        def __init__(self, on_message, parent):
            super().__init__(parent)
            self.on_message = on_message

        def javaScriptConsoleMessage(self, level, message, line, source):
            self.on_message(message)

    class View(QObject):
        def __init__(self, worker):
            super().__init__()
            self.worker = worker
            self.job = None
            self.tries = 0
            self.runs = 0               # times a job was drawn: a look at an earlier one is off
            self.answered = None        # when the page said this one was drawn, while it is not painted yet
            self.stampless = False      # the theme hides host.js's strip: a capture cannot be told by it
            self.ready = False
            self.since = time.monotonic()   # when it last got anywhere: loading, loaded, given a job
            self.template = None
            self.crashes = 0
            self.view = QWebEngineView()
            self.page = Page(self.on_message, self.view)
            self.view.setPage(self.page)
            self.page.setBackgroundColor(Qt.transparent)
            self.view.setAttribute(Qt.WA_DontShowOnScreen)
            self.view.setAttribute(Qt.WA_TranslucentBackground)
            self.view.resize(16, 16 + STRIP)
            self.view.show()
            self.page.renderProcessTerminated.connect(self.on_terminated)
            script = QWebEngineScript()
            script.setName('subtitld-host')
            script.setSourceCode(fonts_script + '\n' + host_script)
            script.setInjectionPoint(QWebEngineScript.DocumentReady)
            script.setWorldId(QWebEngineScript.MainWorld)
            script.setRunsOnSubFrames(False)
            self.page.scripts().insert(script)

        def load(self, template):
            if self.job is not None:
                self.worker.pending.insert(0, self.job)
            self.template, self.ready, self.job, self.stampless = template, False, None, False
            self.since = time.monotonic()
            self.view.load(QUrl.fromLocalFile(template))

        def on_message(self, message):
            if message == 'SUBTITLD_READY':
                # The first layout and the fonts settle before the first capture.
                QTimer.singleShot(300, self.on_ready)
            elif message.startswith('SUBTITLD_RENDERED ') and self.job is not None:
                self.on_rendered(json.loads(message.split(' ', 1)[1]))

        def on_ready(self):
            self.ready = True
            self.since = time.monotonic()
            if not self.worker.ever_ready:
                self.worker.ever_ready = True
                send({'ready': True})
            self.worker.schedule()

        def on_terminated(self, status, code):
            # Chromium's renderer went away: load again, a few times.
            self.crashes += 1
            log.warning('a subtitle renderer stopped (%s, %s)', status, code)
            if not self.worker.ever_ready and not os.environ.get('QTWEBENGINE_DISABLE_SANDBOX'):
                # Before any page was ready: the sandbox cannot start here.
                QApplication.exit(NO_SANDBOX_EXIT)
                return
            if self.job is not None:
                self.worker.pending.insert(0, self.job)
                self.job = None
            if self.template is not None and self.crashes <= 3:
                self.load(self.template)

        def start(self, job):
            self.job, self.tries = job, 0
            self.since = time.monotonic()
            self.run()

        def run(self):
            self.runs += 1
            self.answered = None
            width, height = self.job['size']
            if self.view.size().toTuple() != (width, height + STRIP):
                self.view.resize(width, height + STRIP)
            page = dict(self.job['page'], id=self.job['id'] & 0xffff, view=[width, height + STRIP])
            self.page.runJavaScript(f'window.subtitld && subtitld.render({json.dumps(page)})')

        def look_again(self, run, answer):
            if self.job is not None and run == self.runs and isValid(self.view):    # not while it closes
                self.on_rendered(answer)

        def on_rendered(self, answer):
            job = self.job
            width, height = job['size']
            if answer.get('id') != job['id'] & 0xffff:
                return                     # an answer to a job before (one dropped by a reload)
            # Asked where its elements are, not for its picture.
            if job['page'].get('inspect') and answer.get('view') == [width, height + STRIP]:
                self.job = None
                send({'id': job['id'], 'rect': None, 'inspect': answer.get('inspect')})
                self.worker.schedule()
                return
            image = self.view.grab().toImage()
            viewed = answer.get('view') == [width, height + STRIP]
            stamped = _read_stamp(image, height) == job['id'] & 0xffff
            if stamped:
                self.stampless = False
            elif viewed and not self.stampless:
                # Drawn, but Chromium has not painted it yet: look again in a
                # moment. Drawing it anew would only put the painting off.
                if self.answered is None:
                    self.answered = time.monotonic()
                if time.monotonic() - self.answered < PAINT_WAIT_MS / 1000:
                    QTimer.singleShot(PAINT_LOOK_MS, lambda run=self.runs: self.look_again(run, answer))
                    return
            rect = answer.get('rect')
            crop = data = None
            if rect is not None:
                x, y, w, h = rect
                crop = image.copy(QRect(x, y, w, h)).convertToFormat(QImage.Format_ARGB32_Premultiplied)
                data = bytes(crop.constBits())[:crop.width() * crop.height() * 4]
            # The capture has to be this job's frame, at the view's size,
            # and a cue with text has to be in it. A style that draws
            # nothing visible is taken at its word in the end, rather than
            # rendered over and over.
            if (not viewed or not stamped or nothing_drawn(data, job['page'].get('html'))) and self.tries < 5:
                # Captured before Chromium drew the job, or at another size: again.
                self.tries += 1
                self.run()
                return
            if viewed and not stamped:
                # A theme that hides the strip: no use waiting for it with the next job.
                self.stampless = True
            self.job = None
            if rect is None:
                send({'id': job['id'], 'rect': None, 'moves': answer.get('moves')})
            else:
                send({'id': job['id'], 'rect': rect, 'w': crop.width(), 'h': crop.height(), 'bytes': len(data),
                      'middle': answer.get('middle'), 'moves': answer.get('moves')}, data)
            self.worker.schedule()

    class Worker(QObject):
        command = Signal(object)

        def __init__(self):
            super().__init__()
            self.pending = []
            self.ever_ready = False
            self.template = None            # the style's
            self.views = [View(self) for _ in range(VIEWS)]
            self.others = {}                # another template a job named -> its views, the latest asked last
            self.command.connect(self.on_command)
            self.placing = QTimer(self)     # out of a page's own message, where its view cannot be let go
            self.placing.setSingleShot(True)
            self.placing.timeout.connect(self.place)

        def allow(self):
            interceptor.allow(*[os.path.dirname(path) for path in [self.template, *self.others] if path])

        def on_command(self, message):
            if message is None or message.get('cmd') == 'quit':
                QApplication.quit()
            elif message.get('cmd') == 'template':
                # Jobs for the style before are of no use now.
                self.pending = [job for job in self.pending if job.get('template')]
                self.template = message['path']
                self.allow()
                for view in self.views:
                    view.job = None
                    view.load(message['path'])
            elif message.get('cmd') == 'render':
                template = message.get('template')
                if not template or template == self.template:
                    message.pop('template', None)
                elif template in self.others:
                    self.others[template] = self.others.pop(template)     # the latest asked for
                if message.get('urgent'):
                    # After the urgent ones already waiting, before the rest.
                    at = next((i for i, job in enumerate(self.pending) if not job.get('urgent')), len(self.pending))
                    self.pending.insert(at, message)
                else:
                    self.pending.append(message)
                self.schedule()

        def place(self):
            """Views for the templates jobs wait for that have none, in the
            order of the jobs (urgent ones first), as far as there is room."""
            for template in dict.fromkeys(job.get('template') for job in self.pending):
                if template is None or template in self.others:
                    continue
                if not self.make_room():
                    # Again when a view is done with its job (schedule), or in a moment: one may be stuck.
                    self.placing.start(1000)
                    break
                views = self.others[template] = [View(self) for _ in range(OTHER_VIEWS)]
                self.allow()
                for view in views:
                    view.load(template)

        def make_room(self):
            """Whether there is room for one more template: the one asked
            for longest ago given up for it, of those with nothing to draw.
            While all have something there may be twice as many, and then
            none goes but one that is stuck (a page that never loads), what
            it had said to be `dropped`."""
            while len(self.others) >= OTHER_TEMPLATES:
                wanted = {job.get('template') for job in self.pending}
                idle = [one for one, its in self.others.items() if one not in wanted
                        and all(view.job is None for view in its)]
                if not idle:
                    if len(self.others) < 2 * OTHER_TEMPLATES:
                        return True
                    now = time.monotonic()
                    idle = [one for one, its in self.others.items() if all(now - view.since > STUCK for view in its)]
                    if not idle:
                        return False
                self.give_up(idle[0])
            return True

        def give_up(self, template):
            lost = [job for job in self.pending if job.get('template') == template]
            for view in self.others.pop(template):
                if view.job is not None:
                    lost.append(view.job)
                    view.job = None
                view.view.deleteLater()
            self.pending = [job for job in self.pending if job.get('template') != template]
            for job in lost:
                send({'id': job['id'], 'rect': None, 'dropped': True})

        def schedule(self):
            for template, views in [(None, self.views), *self.others.items()]:
                waiting = [job for job in self.pending if job.get('template') == template]
                for index, view in enumerate(views):
                    if not waiting:
                        break
                    if not view.ready or view.job is not None:
                        continue
                    if index == 0:
                        # Kept for urgent jobs.
                        if waiting[0].get('urgent'):
                            job = waiting.pop(0)
                            self.pending.remove(job)
                            view.start(job)
                    else:
                        job = waiting.pop(0)
                        self.pending.remove(job)
                        view.start(job)
            if any(job.get('template') and job['template'] not in self.others for job in self.pending):
                self.placing.start(0)

    from PySide6.QtCore import qInstallMessageHandler
    qInstallMessageHandler(console.qt_message)
    app = QApplication([sys.argv[0]])
    app.setQuitOnLastWindowClosed(False)
    interceptor = Interceptor()
    QWebEngineProfile.defaultProfile().setUrlRequestInterceptor(interceptor)
    worker = Worker()

    def read():
        try:
            for line in sys.stdin.buffer:
                try:
                    worker.command.emit(json.loads(line))
                except ValueError:
                    continue
            worker.command.emit(None)     # Subtitld is gone
        except RuntimeError:
            pass                          # the worker went first: the helper is closing anyway

    threading.Thread(target=read, daemon=True, name='subtitle-render-commands').start()
    send({'hello': {'views': VIEWS}})
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
