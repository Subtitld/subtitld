"""Fades: opacity's key button offers Fade in, Fade out and Fade in and
out (modules.appearance.fade), on a subtitle and a video element alike; no
other key button does.

Standalone script, like the other suites here.
"""
import os, sys, tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtWidgets import QApplication, QMenu
app = QApplication([])
from subtitld.modules import appearance, cue_kinds, keyframes, session
from subtitld.modules.segment import Subtitle
from subtitld.interface import keyframe_widgets

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def at(cue, seconds):
    return round(keyframes.value_at(cue, appearance.OPACITY, seconds), 3)


session.CONFIG = {}
session.VIDEO = {'duration': 100.0, 'framerate': 25}
session.SUBTITLE = Subtitle(segments=[])

print('a subtitle')
cue = {'start': 10.0, 'end': 14.0, 'text': 'Hi'}
appearance.fade(cue, appearance.FADE_IN)
check('in: from nothing to whole over half a second', (at(cue, 0.0), at(cue, 0.5), at(cue, 3.0)), (0.0, 1.0, 1.0))
appearance.fade(cue, appearance.FADE_OUT)
check('out too: to nothing at its end', (at(cue, 3.5), at(cue, 4.0), at(cue, 0.0)), (1.0, 0.0, 0.0))
cue['end'] = 16.0
check('made longer: the fade-out stays at its end', (at(cue, 5.5), at(cue, 6.0), at(cue, 3.9)), (1.0, 0.0, 1.0))

cue = {'start': 0.0, 'end': 0.6, 'text': 'Short', 'opacity': 0.6}
appearance.fade(cue, appearance.FADE_BOTH)
check('both on a short one: half each, to its own opacity', (at(cue, 0.0), at(cue, 0.3), at(cue, 0.6)), (0.0, 0.6, 0.0))

cue = {'start': 0.0, 'end': 4.0, 'text': 'Keyed'}
keyframes.store(cue, keyframes.set_key(keyframes.set_key(None, 'opacity', 0.2, 0.3), 'opacity', 2.0, 0.8))
appearance.fade(cue, appearance.FADE_IN)
check('its own key inside the fade gives way, the rest stay',
      [round(k['t'], 3) for k in keyframes.of(cue)['opacity']], [0.0, 0.5, 2.0])

print('a video element')
layer = cue_kinds.new_video_layer(0.0, 3.0, region={'x': 0.1, 'y': 0.1, 'w': 0.2, 'h': 0.2})
appearance.fade(layer, appearance.FADE_BOTH, seconds=1.0)
check('fades in and out', (at(layer, 0.0), at(layer, 1.0), at(layer, 2.0), at(layer, 3.0)), (0.0, 1.0, 1.0, 0.0))

print('the key button')
session.SUBTITLE = Subtitle(segments=[{'start': 0.0, 'end': 4.0, 'text': 'Hi'}])
target = session.SUBTITLE.segments[0]
button = keyframe_widgets.KeyframeButton('opacity', lambda: target, value=lambda: 1.0)
menu = QMenu()
offered = [action.text() for action in button.add_fade_actions(menu)]
check('opacity\'s: the three fades', offered, ['Fade in', 'Fade out', 'Fade in and out'])
button.fade(appearance.FADE_OUT)
check('chosen: keys put, the button shows it animates', (at(target, 4.0), button.state != keyframe_widgets.OFF),
      (0.0, True))
other = keyframe_widgets.KeyframeButton('scale', lambda: target, value=lambda: 1.0)
check('another\'s: none', other.add_fade_actions(QMenu()), [])

print()
print('FAILED: ' + ', '.join(fails) if fails else 'all passed')
sys.exit(1 if fails else 0)
