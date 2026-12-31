"""Waiting for a subtitle's picture on a thread of its own, as an export and
its preview do (interface.subtitle_pictures._wait_a_little), while the main
thread builds widgets: neither ever waits for the other for good.

It did (2026-12-31): the wait ended an event loop with a timer, and
destroying the loop off the main thread took a lock of Qt's and then the
GIL, which the main thread held while it waited for that lock to connect a
combo box's parts. Opening the export window while a preview was still being
drawn froze Subtitld, now and then. Here many threads wait at once and many
combo boxes are built, in a child process: it froze within seconds.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import subprocess, sys, tempfile, os
from pathlib import Path

SRC = str(Path(__file__).resolve().parents[1] / 'src')
CHILD = r'''
import sys, time
sys.path.insert(0, SRC)
from PySide6.QtCore import QProcess, QThread
from PySide6.QtWidgets import QApplication, QComboBox
app = QApplication([])
from subtitld.interface import subtitle_pictures
stop, waits, heard = [], [0], []


class Waiting(QThread):
    def run(self):
        while not stop:
            subtitle_pictures._wait_a_little()
            waits[0] += 1


class Listening(QThread):
    """The wait still lets in what a helper process says, on its thread."""

    def run(self):
        process = QProcess()
        process.readyReadStandardOutput.connect(lambda: heard.append(bytes(process.readAllStandardOutput())))
        process.start(sys.executable, ['-c', 'print("said")'])
        until = time.monotonic() + 30
        while not heard and time.monotonic() < until:
            subtitle_pictures._wait_a_little()
        process.waitForFinished(5000)


listening = Listening()
listening.start()
while not listening.wait(20):
    app.processEvents()
print('heard:', b''.join(heard).strip(), flush=True)
threads = [Waiting() for _ in range(40)]
for thread in threads:
    thread.start()
until, built = time.monotonic() + 10, 0
while time.monotonic() < until:
    QComboBox().view()
    built += 1
stop.append(True)
for thread in threads:
    thread.wait()
print('through:', waits[0] > 1000, built > 100, flush=True)
'''
fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


folder = Path(tempfile.mkdtemp())
env = dict(os.environ, QT_QPA_PLATFORM='offscreen')
for key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    env[key] = str(folder / key.lower())
print('pictures waited for on threads while widgets are built')
try:
    done = subprocess.run([sys.executable, '-c', f'SRC = {SRC!r}\n' + CHILD], env=env, capture_output=True, text=True, timeout=90)
    output, froze = done.stdout + done.stderr, False
except subprocess.TimeoutExpired as expired:
    output, froze = (expired.stdout or b'').decode('utf-8', 'replace'), True
check('it never froze', froze, False)
check('what a helper says is heard', "heard: b'said'" in output, True)
check('both went on', 'through: True True' in output, True)
if fails:
    print(output[-2000:])

print()
print('ALL PASS' if not fails else f'{len(fails)} FAILED: {fails}')
sys.exit(1 if fails else 0)
