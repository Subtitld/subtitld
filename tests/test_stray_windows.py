"""Nothing but Subtitld's own window shows while it starts and opens a project.

A widget shown before it has a parent is a window of its own until it gets
one: the add-on store's cards showed two each, so that 134 small windows came
and went as Subtitld started, plain to see on Windows. And a program started
there without session.STARTUPINFO opens a console window.

Standalone script, like the other suites here; puts this checkout's src/ on the path itself.
"""
import ast, os, subprocess, sys, tempfile, time
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
SRC = Path(__file__).resolve().parents[1] / 'src'
sys.path.insert(0, str(SRC))
sys.argv = sys.argv[:1]  # subtitld.__main__ parses the command line on import
from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication, QWidget
app = QApplication([])
from subtitld.modules import session
from subtitld.modules.addons import installer
from subtitld.interface import left_panel, startscreen, translation
from subtitld import __main__ as subtitld_main

# Opening a video, or its panel, asks subtitld.cc, on a thread. Refused here,
# and waited for at the end (it is tried again a few times): one still at it
# when the suite ends would abort it (exit 134).
import urllib.error
from subtitld.modules import subtitldcc_service


def offline(request, timeout):
    raise urllib.error.URLError('offline in this test')


subtitldcc_service._open = offline

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def wait(seconds):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


class Watch(QObject):
    """Every widget that shows as a window, by its class and name."""

    def __init__(self):
        super().__init__()
        self.shown = []

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Show and watched.isWidgetType() and watched.isWindow():
            self.shown.append(f'{type(watched).__name__} {watched.objectName()}'.strip())
        return False

    def take(self):
        shown, self.shown = sorted(set(self.shown)), []
        return shown


watch = Watch()
app.installEventFilter(watch)

print('the watch sees a widget shown before it has a parent')
stray = QWidget()
stray.setObjectName('stray')
stray.setVisible(True)
stray.setParent(QWidget())
check('seen', watch.take(), ['QWidget stray'])

print('Subtitld starts, with add-ons to install in the store')
installer.fetch_catalog = lambda force_refresh=False, **_kwargs: {'addons': [
    {'id': f'mock-{n}', 'display_name': f'Mock {n}', 'summary': 'Speaks.', 'tasks': ['tts.synthesize'],
     'languages': ['en'], 'license': 'MIT', 'latest_version': '26.10.1', 'releases': [{'version': '26.10.1'}]}
    for n in range(3)]}
translation.system_language = lambda ui_languages=None: 'en_US'   # not this machine's language
window = subtitld_main.Window()
window.resize(1600, 900)
window.show()
wait(2)
check('the store has its cards', sorted(window.left_panel_global_addons_panel._cards_by_id), ['mock-0', 'mock-1', 'mock-2'])
check('windows shown', watch.take(), ['Window'])

print('a project with speakers opens')
folder = Path(tempfile.mkdtemp())
video, vtt = folder / 'clip.mp4', folder / 'clip.vtt'
subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=gray:size=640x360:rate=25',
                '-t', '3', '-c:v', 'mpeg4', str(video)], check=True)
vtt.write_text('WEBVTT\n\n00:01.000 --> 00:02.000\n<v Ana>Hello.\n\n00:02.000 --> 00:02.800\n<v Rui>Hi.\n', encoding='utf-8')
startscreen.open_files(window, [str(vtt), str(video)])
wait(3)
for button in window.findChildren(left_panel.navigation_button):
    left_panel.show_panel(window, button.tab_name)
    wait(0.2)
check('its speakers', sorted({s.get('speaker') for s in session.SUBTITLE.segments}), ['Ana', 'Rui'])
check('their cards', len(window._speakers_list_widgets), 2)
check('windows shown', watch.take(), [])

print('every program is started with its console window hidden on Windows')
# Never run on Windows: Haiku's package manager, the AppImage's desktop entry,
# the video engine built from a checkout.
ELSEWHERE = {'platforms.py', 'appimage_integration.py', 'source_build.py'}
launches, bare, gathered = 0, [], set()
for path in sorted(SRC.rglob('*.py')):
    if path.name in ELSEWHERE:
        continue
    text = path.read_text(encoding='utf-8')
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and isinstance(node.func.value, ast.Name) and node.func.value.id == 'subprocess' \
                and node.func.attr in ('run', 'Popen', 'call', 'check_call', 'check_output'):
            launches += 1
            names = [keyword.arg for keyword in node.keywords]
            if 'startupinfo' in names:
                continue
            if None in names and "['startupinfo'] = session.STARTUPINFO" in text:   # **options, gathered before
                gathered.add(path.name)
                continue
            bare.append(f'{path.name}:{node.lineno}')
check('launches found', launches > 40, True)
check('without startupinfo', bare, [])
check('given it among their options', sorted(gathered), ['process.py', 'scrub_copy.py', 'video_layer_bakes.py', 'video_layer_copies.py'])

window.left_panel_global_addons_panel.shutdown()
subtitldcc_service.wait_for_calls(30000)
window.preview_panel_player._audio_device.shutdown()
print()
print('FAILED:' if fails else 'ALL PASS', fails if fails else '')
sys.exit(1 if fails else 0)
