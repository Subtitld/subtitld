"""An add-on's error reaches the person whichever way it is written: its code
and message at the top of the frame, as the protocol has them, or under
`data`, as some released add-ons write them (audio-separator up to 26.12.1,
whose errors read "[internal]" and nothing more). So does its progress.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, sys, tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtCore import QCoreApplication
app = QCoreApplication([])
from subtitld.modules.addons.process import AddonRequest

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def heard(frame):
    request, said = AddonRequest('1', 'audio.separate'), []
    request.error.connect(lambda *what: said.append(what))
    request.progress.connect(lambda *what: said.append(what))
    request.result.connect(lambda what: said.append(what))
    return request._deliver(frame), said


for name, body in (('as the protocol has it', lambda **f: f), ('under data', lambda **f: {'data': f})):
    print(name)
    check('an error', heard({'id': '1', 'type': 'error', **body(code='disk_full', message='No room')}),
          (True, [('disk_full', 'No room')]))
    check('progress', heard({'id': '1', 'type': 'progress', **body(value=0.5, message='Half')}), (False, [(0.5, 'Half')]))
print('the rest')
check('an error that says nothing', heard({'id': '1', 'type': 'error'}), (True, [('internal', '')]))
check('a result is its data', heard({'id': '1', 'type': 'result', 'data': {'message': 'kept', 'vocals': 'v'}}),
      (True, [{'message': 'kept', 'vocals': 'v'}]))

print()
if fails:
    print(f'FAILED: {fails}')
    sys.exit(1)
print('ALL PASS')
