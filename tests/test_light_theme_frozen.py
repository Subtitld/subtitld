"""The light look in a frozen build (interface.theme): PyInstaller's builds
(Windows, macOS, the AppImage) carry no .py files, so the light icons, made
again when theme.py changes, take the program's date instead of the
module's; before, Subtitld stopped at its start when the light look was the
system's or the one picked.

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
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.interface import theme
from subtitld.modules import session

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


print('from the sources')
check('the module\'s own date', theme._module_mtime(), os.path.getmtime(theme.__file__))

print('frozen: no .py file beside the module')
real = theme.__file__
theme.__file__ = os.path.join(_xdg, 'frozen', 'subtitld', 'interface', 'theme.py')
check('the program\'s date instead', theme._module_mtime(), os.path.getmtime(sys.executable))
try:
    theme._current = None
    theme.set_current('light')
    started = True
except OSError as error:
    started = repr(error)
check('the light look starts', started, True)
light = theme._light_dir()
check('its icons written', any(light.glob('*.svg')), True)
check('every graphic has its light one',
      {path.name for path in session.PATH_SUBTITLD_GRAPHICS.glob('*.svg')} - {path.name for path in light.glob('*.svg')},
      set())
theme.__file__ = real

print()
print('FAILED: ' + ', '.join(fails) if fails else 'ALL PASS')
sys.exit(1 if fails else 0)
