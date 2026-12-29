"""A title's margins (modules.position), set in its settings dialog
(interface/title_panel.py) as a subtitle's are in its position menu: numbers
read and set at the playhead, each with a key button so it can move, gone
with a new placement or Reset, and kept by USF.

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
from subtitld.interface import title_panel
from subtitld.modules import cue_kinds, keyframes, position, session, title_themes, usf
from subtitld.modules.segment import Subtitle

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


session.CONFIG = {}
session.VIDEO = {'duration': 100.0, 'framerate': 25}
title = dict(cue_kinds.new_title(10.0, 14.0, 'Lisbon'), id='t1')
session.SUBTITLE = Subtitle(segments=[title])
title = session.SUBTITLE.segments[0]
session.SUBTITLE.position = 10.0

print('keys')
check('margins are keyable on titles', {p.path for p in keyframes.properties('title')} >= set(position.MARGIN_PATHS.values()),
      True)
check('a plain title stands in the middle', title_themes.keypad(title), 5)
check('its own place wins', title_themes.keypad(dict(title, text='{\\an8}Lisbon')), 8)

print('the dialog')
dialog = title_panel.TitleSettingsDialog(title)
spins, keys = dialog.margin_spins, dialog.margin_keys
check('both margins shown, and how it is moved and faded', sorted(spins), ['horizontal', 'opacity', 'vertical', 'x', 'y'])
check('centred: either way from the middle', (spins['vertical'].minimum(), spins['vertical'].maximum()), (-50.0, 50.0))
spins['vertical'].setValue(12.0)
check('a margin typed is the title\'s', position.of(title).v, '12%')
keys['vertical'].toggle()
check('a key at the playhead', keyframes.of(title), {'position.v': [{'t': 0.0, 'value': '12%'}]})
session.SUBTITLE.position = 12.0
dialog._show_margins()
spins['vertical'].setValue(30.0)
check('a second one, two seconds in', [k['value'] for k in keyframes.of(title)['position.v']], ['12%', '30%'])
check('it moves between them', position.at(title, 1.0).v, '21%')
check('the base stays', position.of(title).v, '12%')

print('saved and opened again')
back = usf.USFReader().read(usf.USFWriter().write(session.SUBTITLE.segments, language='en-us'))[0]
check('kept', (back.get('position'), [k['value'] for k in keyframes.of(back)['position.v']]),
      ({'v': '12%'}, ['12%', '30%']))

print('a new placement')
dialog._set('placement', 'top')
check('margins and their keys gone', (position.of(title).any(), position.moves(title)), (False, False))
check('at the top: inwards only', (spins['vertical'].minimum(), spins['vertical'].maximum()), (0.0, 100.0))
check('where the safe area puts it', spins['vertical'].value(), 10.0)

print('reset')
spins['horizontal'].setValue(5.0)
dialog.reset()
check('margins gone with the settings', (position.of(title).any(), title.get('title_settings')), (False, {}))

print()
print('FAILED: ' + ', '.join(fails) if fails else 'all passed')
sys.exit(1 if fails else 0)
