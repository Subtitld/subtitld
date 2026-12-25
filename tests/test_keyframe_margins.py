"""A subtitle's margins that move (modules.position, modules.keyframes):
each margin has keys of its own; where a subtitle stands at a moment; the
margins menu shows and keys the margins at the playhead, with a key button
beside each; a drag keys a margin that moves and places one that does not;
picking one of the nine places, the reset and clearing take the keys away;
the preview draws the subtitle where it stands; ASS writes the first
stretch of the motion as a {\\move} and reads one back as keys.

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


def sliding():
    """A subtitle at the bottom that rises in, holds and drops out."""
    return {'start': 10.0, 'end': 14.0, 'text': 'Sliding',
            'animation': {'position.v': [{'t': 0, 'value': '0%', 'ease': 'ease-out'}, {'t': 0.5, 'value': '20%'},
                                         {'t': 0.5, 'from': 'end', 'value': '20%', 'ease': 'ease-in'},
                                         {'t': 0, 'from': 'end', 'value': '0%'}]}}


print('the margins may move, each on its own')
check('both registered, as lengths', [(p.path, p.type) for p in kf.properties('subtitle') if p.path in ('position.h', 'position.v')],
      [('position.h', 'length'), ('position.v', 'length')])
cue = sliding()
check('where it stands: at the start', position.at(cue, 0).v, '0%')
check('risen in', position.at(cue, 0.5).v, '20%')
check('holding', position.at(cue, 2.0).v, '20%')
check('dropped out', position.at(cue, 4.0).v, '0%')
check('the other margin untouched', position.at(cue, 2.0).h, '')
check('it moves', position.moves(cue), True)
check('a still one does not', position.moves({'start': 0, 'end': 1, 'position': {'v': '5%'}}), False)
check('a still one stands at its place', position.at({'start': 0, 'end': 1, 'position': {'v': '5%'}}, 0.5).v, '5%')

print('set at the playhead')
cue = sliding()
cue['position'] = {'h': '4%'}
position.set_margins(cue, position.at(cue, 2.0)._replace(v='30%'), 2.0)
check('a margin that moves: a key at the playhead', kf.key_at(cue, 'position.v', 2.0)['value'], '30%')
check('its base untouched', position.of(cue).v, '')
position.set_margins(cue, position.at(cue, 2.0)._replace(h='8%'), 2.0)
check('one that does not: its place', position.of(cue).h, '8%')
check('no key put for it', kf.animates(cue, 'position.h'), False)
check('and none on the unchanged one', [k['t'] for k in kf.of(cue)['position.v']], [0.0, 0.5, 2.0, 0.5, 0.0])
cue = sliding()
position.set_margins(cue, position.at(cue, 3.5)._replace(v='20%'), 3.5)
check('a key from the end, edited there, stays from the end', kf.key_at(cue, 'position.v', 3.5).get('from'), 'end')
position.drop_margin_keys(cue)
check('the keys taken away', 'animation' in cue, False)
other = sliding()
other['animation']['test.other'] = [{'t': 0, 'value': 1}]
position.drop_margin_keys(other)
check('other keys stay', list(other['animation']), ['test.other'])

print('the margins menu')
session.SUBTITLE.segments = []
held = sliding()
editor = QTextEdit()
ste.set_text(editor, held['text'])
bar = ste.FormattingBar(editor, segment=lambda: held)
check('a key button beside each margin, the offset, the turn, the opacity and the size', sorted(bar.place_keys),
      ['horizontal', 'opacity', 'rotation', 'scale', 'vertical', 'x', 'y'])
session.SUBTITLE.position = 12.0                     # 2 s in: risen, holding
bar._show_place()
check('its numbers: where it stands at the playhead', [bar.place_spins[k].value() for k in ('horizontal', 'vertical')],
      [0.0, 20.0])
check('up-down shows it moves, across that it does not',
      (bar.place_keys['vertical'].state, bar.place_keys['horizontal'].state), ('between', 'off'))
steps = len(history.ALL_HISTORY)
bar.place_spins['vertical'].setValue(25)
check('a margin that moves, changed: a key at the playhead', kf.key_at(held, 'position.v', 2.0)['value'], '25%')
check('its button shows the key', bar.place_keys['vertical'].state, 'on_key')
check('one undo step', len(history.ALL_HISTORY) - steps, 1)
session.SUBTITLE.position = 10.0                    # at the start
bar._show_place()
check('at the start it reads the start', bar.place_spins['vertical'].value(), 0.0)
bar.place_keys['horizontal'].click()
check('across, keyed: the first key holds where it sits', kf.of(held)['position.h'], [{'t': 0.0, 'value': '0%'}])
session.SUBTITLE.position = 13.0
bar._show_place()
bar.place_spins['horizontal'].setValue(-10)
check('then changed further on: a second key', [k['value'] for k in kf.of(held)['position.h']], ['0%', '-10%'])
bar.place_keys['horizontal'].remove_animation()
check('its menu takes its keys away', kf.animates(held, 'position.h'), False)
check('the up-down keys stay', kf.animates(held, 'position.v'), True)
bar._pick_position(8)
check('one of the nine places: the margin keys go too', kf.animates(held), False)
held.update(sliding())
bar._reset_place()
check('the reset takes them away', kf.animates(held), False)
held.update(sliding())
bar.clear_button.click()
check('so does clearing', kf.animates(held), False)

print('a drag at the playhead')
cue = sliding()
dragged = position.dragged(position.at(cue, 2.0), 2, 0.0, -0.05)      # up a twentieth
position.set_margins(cue, dragged, 2.0)
check('dragged up: a key 5% higher', kf.key_at(cue, 'position.v', 2.0)['value'], '25%')
check('the rest of the motion kept', [k['value'] for k in kf.of(cue)['position.v']], ['0%', '20%', '25%', '20%', '0%'])
dragged = position.dragged(position.at(cue, 2.0), 1, 0.05, 0.0)       # bottom left, right a twentieth
position.set_margins(cue, dragged, 2.0)
check('dragged across a still margin: placed, not keyed', (position.of(cue).h, kf.animates(cue, 'position.h')), ('15%', False))

print('the preview draws it where it stands')
from subtitld.interface import subtitle_renderer
renderer = subtitle_renderer.SubtitleRenderer.__new__(subtitle_renderer.SubtitleRenderer)
renderer.keyframes = subtitle_renderer.KEYFRAMES_EXACT
check('half way in', position.of(renderer._at_moment(sliding(), 10.25)).v != '0%', True)
check('holding', position.of(renderer._at_moment(sliding(), 12.0)).v, '20%')
renderer.keyframes = subtitle_renderer.KEYFRAMES_BASE
check('a still picture: its place', 'position' in renderer._at_moment(sliding(), 12.0), False)

print('USF keeps the keys (read back in test_keyframes_cues)')
written = usf.USFWriter().write([sliding()], language='en-us')
check('written with its animation', 'subtitldcc:animation' in written and 'position.v' in written, True)

print('ASS: the first stretch of the motion as a \\move')
text = ass.write([sliding()], 1920, 1080)
event = [line for line in text.splitlines() if line.startswith('Dialogue:')][0]
check('rising in from the bottom edge, over its first half second', '{\\move(960,1080,960,864,0,500)}' in event, True)
fly = {'start': 0.0, 'end': 2.0, 'text': '{\\an7}Fly',
       'animation': {'position.h': [{'t': 0.2, 'value': '0%'}, {'t': 1.0, 'value': '50%'}],
                     'position.v': [{'t': 0.2, 'value': '0%'}, {'t': 1.0, 'value': '25%'}]}}
event = [line for line in ass.write([fly], 1920, 1080).splitlines() if line.startswith('Dialogue:')][0]
check('both margins at once, from the top left corner', '\\move(0,0,960,270,200,1000)' in event, True)
still = {'start': 0.0, 'end': 2.0, 'text': 'Still', 'animation': {'position.v': [{'t': 0, 'value': '5%'}]}}
event = [line for line in ass.write([still], 1920, 1080).splitlines() if line.startswith('Dialogue:')][0]
check('a margin that never moves: no \\move', '\\move' in event, False)
check('nothing moving: no \\move', '\\move' in [line for line in ass.write([{'start': 0, 'end': 1, 'text': 'x'}], 1920, 1080)
                                               .splitlines() if line.startswith('Dialogue:')][0], False)

print('ASS: a \\move read back as keys')
segments = ass.segments_of(substation.parse(ass.write([sliding()], 1920, 1080)))
check('up-down keyed, as written', kf.of(segments[0]).get('position.v'),
      [{'t': 0.0, 'value': '0%'}, {'t': 0.5, 'value': '20%'}])
check('across: not moving, no keys', 'position.h' in kf.of(segments[0]), False)
check('its text has no \\move left', '\\move' in segments[0]['text'], False)
check('it rises in as it did', [position.at(segments[0], t).v for t in (0, 0.5, 2)], ['0%', '20%', '20%'])
segments = ass.segments_of(substation.parse(ass.write([fly], 1920, 1080)))
check('both margins read back', (kf.of(segments[0])['position.h'], kf.of(segments[0])['position.v']),
      ([{'t': 0.2, 'value': '0%'}, {'t': 1.0, 'value': '50%'}], [{'t': 0.2, 'value': '0%'}, {'t': 1.0, 'value': '25%'}]))
script = substation.parse(ass.write([{'start': 0, 'end': 2, 'text': 'x'}], 1920, 1080)
                                       .replace(',x', ',{\\an5\\move(960,540,1152,540)}x'))
segments = ass.segments_of(script)
check('no times: over the whole line; from the middle, across only',
      (kf.of(segments[0]).get('position.h'), 'position.v' in kf.of(segments[0])),
      ([{'t': 0.0, 'value': '0%'}, {'t': 2.0, 'value': '10%'}], False))

print()
print('ALL PASS' if not fails else f'FAILED: {fails}')
sys.exit(1 if fails else 0)
