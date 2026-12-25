"""Updating an add-on while Subtitld is open: the new copy takes over at once.

The manager used to skip an add-on it already knew, so after an update the
old version's process went on answering until it was idle or Subtitld closed.

Standalone script, like the other suites here. Real zips, a real process.
"""
import json, os, sys, tempfile, zipfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_tmp = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_tmp, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtCore import QCoreApplication
app = QCoreApplication([])
from subtitld.modules import session
from subtitld.modules.addons import installer
from subtitld.modules.addons.manager import AddonManager

session.PATH_SUBTITLD_ADDONS = os.path.join(_tmp, 'addons')
MOCK = Path(__file__).parent / 'addons_mock' / 'mock_tts_addon.py'
fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got}' + ('' if ok else f'   (want {want})'))
    if not ok:
        fails.append(name)


def package(version):
    path = Path(_tmp) / f'mock-{version}.zip'
    with zipfile.ZipFile(path, 'w') as zf:
        zf.writestr('manifest.json', json.dumps({
            'id': 'mock-update', 'version': version, 'tasks': ['tts.synthesize'], 'executable': 'run',
            'voices': [{'id': f'voice-{version}'}]}))
        zf.writestr('run', f'#!/bin/sh\nexec "{sys.executable}" "{MOCK}"\n')
    return path


manager = AddonManager()
changes = []
manager.providers_changed.connect(lambda: changes.append(manager.get('mock-update')))

print('an update replaces the running add-on')
installer.install_from_zip(package('1'))
check('first install registers', manager.discover(), ['mock-update'])
old = manager.get('mock-update')
old_process = old._ensure_process()
check('version 1 runs', old_process.is_running(), True)
check('looking again changes nothing', (manager.discover(), manager.get('mock-update') is old,
                                        old_process.is_running()), ([], True, True))
installer.install_from_zip(package('2'))
check('the update registers', manager.discover(), ['mock-update'])
new = manager.get('mock-update')
check('version 1 is stopped', old_process.is_running(), False)
check('the new voices are offered', new.list_voices(), [{'id': 'voice-2'}])
check('version 2 runs', new._ensure_process().is_running(), True)
check('the panels hear about the new one', changes[-1] is new, True)

print('the same version installed again counts too')
installer.install_from_zip(package('2'))
check('registers', manager.discover(), ['mock-update'])
check('is another provider', manager.get('mock-update') is new, False)

print('a provider that did not come from the folder is left alone')
manager.shutdown_all()
manager.register(new)
check('not replaced', (manager.discover(), manager.get('mock-update') is new), ([], True))
manager.shutdown_all()

print('FAILED: ' + ', '.join(fails) if fails else 'ALL PASS')
sys.exit(1 if fails else 0)
