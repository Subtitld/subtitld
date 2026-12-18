"""A subtitle's rotation that turns (modules.position, modules.keyframes):
registered as an angle at 'position.rotate.z'; what it is turned by at a
moment; the margins menu shows and keys it at the playhead with a key
button beside it; picking one of the nine places keeps its keys, the reset
and clearing take them away; a drag keeps the base turn; the preview turns
the subtitle as it stands; ASS writes the first stretch of the turn as
{\\frzA\\t(t1,t2,\\frzB)} and reads one back as keys; the animation dialog
draws it.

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
from PySide6.QtWidgets import QApplication, QTextEdit
app = QApplication([])
from subtitld.modules import ass, history, keyframes as kf, position, session, substation, usf
from subtitld.interface import subtitle_text_editor as ste

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def spinning():
    """A subtitle that turns a quarter round in its first second, then stays."""
    return {'start': 10.0, 'end': 14.0, 'text': 'Spinning',
            'animation': {'position.rotate.z': [{'t': 0, 'value': 0}, {'t': 1.0, 'value': 90}]}}


print('the rotation may turn')
found = kf.registered(position.ROTATION_PATH)
check('registered, an angle, for subtitles', (found.path, found.type, found.cues), ('position.rotate.z', 'angle', ('subtitle',)))
cue = spinning()
check('at the start', position.at(cue, 0).rotate, (0.0, 0.0, 0.0))
check('half way', position.at(cue, 0.5).rotate[2], 45.0)
check('turned, and staying', [position.at(cue, t).rotate[2] for t in (1.0, 3.0)], [90.0, 90.0])
check('it turns', position.turns(cue), True)
check('the margins do not move', position.moves(cue), False)
check('a still one stands at its turn', position.at({'start': 0, 'end': 1, 'position': {'rotate': {'z': 30}}}, 0.5).rotate[2], 30.0)
check('past a turn: no wrapping', position.at({'start': 0, 'end': 2, 'animation': {'position.rotate.z': [
    {'t': 0, 'value': 0}, {'t': 2, 'value': 720}]}}, 1).rotate[2], 360.0)

print('set at the playhead')
cue = spinning()
position.set_rotation(cue, 120, 3.0)
check('one that turns: a key at the playhead', kf.key_at(cue, position.ROTATION_PATH, 3.0)['value'], 120)
check('its base untouched', position.of(cue).rotate, (0.0, 0.0, 0.0))
keys = list(kf.of(cue)[position.ROTATION_PATH])
position.set_rotation(cue, 120, 3.0)
check('the same again: nothing new', kf.of(cue)[position.ROTATION_PATH], keys)
still = {'start': 0, 'end': 1, 'text': 'x'}
position.set_rotation(still, 15, 0.5)
check('a still one: its base turn, no keys', (position.of(still).rotate[2], kf.animates(still)), (15.0, False))
cue = dict(spinning(), position={'v': '5%', 'rotate': {'z': 10}})
position.set_margins(cue, position.at(cue, 0.5)._replace(v='8%'), 0.5)
check('margins set mid-turn: the base turn kept, not where it had turned to', (position.of(cue).v, position.of(cue).rotate[2]),
      ('8%', 10.0))
position.drop_rotation_keys(cue)
check('its keys taken away, the rest kept', (kf.animates(cue), position.of(cue).rotate[2]), (False, 10.0))

print('the margins menu')
session.SUBTITLE.segments = []
held = spinning()
editor = QTextEdit()
ste.set_text(editor, held['text'])
bar = ste.FormattingBar(editor, segment=lambda: held)
check('a key button beside the turn', 'rotation' in bar.place_keys, True)
session.SUBTITLE.position = 10.4                     # ten frames in, at 25 a second
bar._show_place()
check('its number: the turn at the playhead', bar.place_spins['rotation'].value(), 36.0)
check('its button shows it turns there', bar.place_keys['rotation'].state, 'between')
steps = len(history.ALL_HISTORY)
bar.place_spins['rotation'].setValue(30)
check('changed: a key at the playhead', kf.key_at(held, position.ROTATION_PATH, 0.4)['value'], 30.0)
check('its button shows the key', bar.place_keys['rotation'].state, 'on_key')
check('one undo step', len(history.ALL_HISTORY) - steps, 1)
check('the position button lit', bar._placed(held), True)
plain = {'start': 0.0, 'end': 2.0, 'text': 'Plain'}
other = ste.FormattingBar(QTextEdit(), segment=lambda: plain)
session.SUBTITLE.position = 0.4
other._show_place()
other.place_keys['rotation'].click()
check('a still one keyed: the first key holds its turn', kf.of(plain)[position.ROTATION_PATH], [{'t': 0.4, 'value': 0.0}])
bar._pick_position(8)
check('one of the nine places: the turn keeps its keys', kf.animates(held, position.ROTATION_PATH), True)
bar._reset_place()
check('the reset takes them away', kf.animates(held), False)
held.update(spinning())
bar.clear_button.click()
check('so does clearing', kf.animates(held), False)

print('the preview turns it as it stands')
from subtitld.interface import subtitle_renderer
renderer = subtitle_renderer.SubtitleRenderer.__new__(subtitle_renderer.SubtitleRenderer)
renderer.keyframes = subtitle_renderer.KEYFRAMES_EXACT
check('half way', position.of(renderer._at_moment(spinning(), 10.5)).rotate[2], 45.0)
check('turned', position.of(renderer._at_moment(spinning(), 12.0)).rotate[2], 90.0)
check('it moves while it turns', kf.motion(spinning())[1], [(0.0, 1.0)])

print('USF keeps the keys')
written = usf.USFWriter().write([spinning()], language='en-us')
check('written with its animation', 'subtitldcc:animation' in written and 'position.rotate.z' in written, True)

print('ASS: the first stretch of the turn')


def event_of(cue):
    return [line for line in ass.write([cue], 1920, 1080).splitlines() if line.startswith('Dialogue:')][0]


check('\\frz then \\t', '{\\frz0\\t(0,1000,\\frz90)}' in event_of(spinning()), True)
there_and_back = {'start': 0, 'end': 3, 'text': 'x', 'position': {'rotate': {'z': 5}}, 'animation': {'position.rotate.z': [
    {'t': 0.5, 'value': 10}, {'t': 1, 'value': -20}, {'t': 2, 'value': -20}, {'t': 2.5, 'value': 10}]}}
line = event_of(there_and_back)
check('of a turn there and back, the first stretch; no base \\frz besides', ('\\frz10\\t(500,1000,\\frz-20)' in line,
                                                                          line.count('\\frz')), (True, 2))
check('a still one: its \\frz alone', '\\frz15' in event_of({'start': 0, 'end': 1, 'text': 'x', 'position': {'rotate': {'z': 15}}})
      and '\\t(' not in event_of({'start': 0, 'end': 1, 'text': 'x', 'position': {'rotate': {'z': 15}}}), True)

print('ASS: read back as keys')
segment = ass.segments_of(substation.parse(ass.write([spinning()], 1920, 1080)))[0]
check('two keys on the turn', kf.of(segment)[position.ROTATION_PATH], [{'t': 0.0, 'value': 0.0}, {'t': 1.0, 'value': 90.0}])
check('its base the turn before', position.of(segment).rotate[2], 0.0)
script = substation.parse(ass.write([{'start': 0, 'end': 2, 'text': 'x'}], 1920, 1080)
                          .replace(',,x', ',,{\\t(200,800,\\frz30)}x'))
segment = ass.segments_of(script)[0]
check('a \\t with no \\frz before: from no turn, not from where it ends',
      (position.of(segment).rotate[2], kf.of(segment)[position.ROTATION_PATH]),
      (0.0, [{'t': 0.2, 'value': 0.0}, {'t': 0.8, 'value': 30.0}]))
check('and the margins do not move', position.moves(segment), False)

print('the animation dialog draws it')
from subtitld.interface import animation_dialog as ad
check('a curve it can draw', ad.graphable(position.ROTATION_PATH), True)
dialog = ad.AnimationDialog(spinning(), None, position.ROTATION_PATH, 1.0)
check('its channel, by name', [dialog.channels.item(i).text() for i in range(dialog.channels.count())], ['Rotation'])
check('the key at 1 s chosen; its value in degrees', (dialog.graph.selected, dialog.value_spin.value(), dialog.value_spin.suffix()),
      ({(position.ROTATION_PATH, 1)}, 90.0, ' °'))
dialog.reject()

print()
print('ALL PASS' if not fails else f'FAILED: {fails}')
sys.exit(1 if fails else 0)
