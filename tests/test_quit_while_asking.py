"""Quitting Subtitld while subtitld.cc is still being asked about the video:
a clean exit, though a request cannot be interrupted.

The server here takes the request and never answers. Its thread outlives the
wait on quit (subtitldcc_service.wait_for_calls), and a QThread destroyed
while its thread runs aborts the process (exit 134): main() has to leave
without the teardown (_threads_still_running). A child process starts the
real main(), opens a video and quits while the request hangs.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself. Skipped without FFmpeg.
"""
import os, shutil, socket, subprocess, sys, tempfile
from pathlib import Path

SRC = str(Path(__file__).resolve().parents[1] / 'src')
CHILD = r'''
import sys, time
sys.path.insert(0, SRC)
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from subtitld.modules import subtitldcc_service
from subtitld.modules.addons import installer
from subtitld.interface import startscreen
from subtitld import __main__ as subtitld_main
installer.fetch_catalog = lambda force_refresh=False, **_kwargs: {}
real_window, still_running = subtitld_main.Window, subtitld_main._threads_still_running
quit_at = []


class Window(real_window):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.looking = QTimer(self)
        self.looking.timeout.connect(self.look)
        self.looking.start(50)
        QTimer.singleShot(500, lambda: startscreen.open_files(self, [VIDEO]))

    def look(self):
        if subtitldcc_service._running:
            self.looking.stop()
            QTimer.singleShot(300, self.leave)

    def leave(self):
        print('asking at quit:', len(subtitldcc_service._running), flush=True)
        quit_at.append(time.monotonic())
        QApplication.quit()


def left():
    found = still_running()
    print('left running:', found, 'soon:', time.monotonic() - quit_at[0] < 15, flush=True)
    return found


subtitld_main.Window, subtitld_main._threads_still_running = Window, left
sys.argv = ['subtitld']
subtitld_main.main()
'''
fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


if not shutil.which('ffmpeg'):
    print('  [SKIP] no FFmpeg')
    sys.exit(0)
folder = Path(tempfile.mkdtemp())
video = folder / 'clip.mp4'
subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=gray:size=640x360:rate=25',
                '-t', '3', '-c:v', 'mpeg4', str(video)], check=True)
# Connections are taken by the system and never answered.
server = socket.socket()
server.bind(('127.0.0.1', 0))
server.listen(16)
env = dict(os.environ, QT_QPA_PLATFORM='offscreen', NO_PROXY='127.0.0.1', no_proxy='127.0.0.1',
           SUBTITLDCC_BASE_URL=f'http://127.0.0.1:{server.getsockname()[1]}')
for key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    env[key] = str(folder / key.lower())

print('quitting while subtitld.cc does not answer')
done = subprocess.run([sys.executable, '-c', f'SRC = {SRC!r}\nVIDEO = {str(video)!r}\n' + CHILD],
                      env=env, capture_output=True, text=True, timeout=120)
output = done.stdout + done.stderr
check('it was being asked', 'asking at quit: 0' not in output and 'asking at quit:' in output, True)
check('its thread outlived the wait, which was short', 'left running: True soon: True' in output, True)
check('exit code', done.returncode, 0)
check('no abort', 'Destroyed while thread' in output, False)
if fails:
    print(output[-3000:])
server.close()

print()
print('FAILED:' if fails else 'ALL PASS', fails if fails else '')
sys.exit(1 if fails else 0)
