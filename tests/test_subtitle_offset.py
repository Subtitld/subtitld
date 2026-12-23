"""A subtitle's x and y (modules.appearance): its middle moved from where
its place and margins put it, in percent of the picture, apart from the
margins; registered with keyframes; kept only when not 0; the position
menu shows and keys them; the reset takes them away; the page moves the
cue by them before the rest of its transform; USF keeps them; a motion
track drives them a whole picture's width per 100; and the picture a
moved or sized subtitle is drawn on, for the preview to darken around.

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
from subtitld.modules import appearance, keyframes as kf, position, session, tracking, usf
from subtitld.interface import subtitle_text_editor as ste

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def near(name, got, want, within=1e-3):
    if isinstance(want, (list, tuple)):
        ok = got is not None and len(got) == len(want) and all(
            abs(a - b) <= within for pair_got, pair_want in zip(got, want)
            for a, b in zip(pair_got, pair_want))
    else:
        ok = got is not None and abs(got - want) <= within
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r} ± {within})'))
    if not ok:
        fails.append(name)


print('stored')
cue = {'start': 0.0, 'end': 2.0, 'text': 'Moved'}
check('none at first', (appearance.offset(cue), appearance.moved(cue), appearance.drawn(cue)),
      ((0.0, 0.0), False, None))
appearance.store(cue, appearance.X, 12.5)
check('x kept', cue.get('offset'), {'x': 12.5})
appearance.store(cue, appearance.Y, -4)
check('both', (appearance.offset(cue), appearance.moved(cue)), ((12.5, -4.0), True))
check('drawn', appearance.drawn(cue), {'opacity': 1.0, 'scale': 1.0, 'x': 12.5, 'y': -4.0})
appearance.store(cue, appearance.X, 0)
appearance.store(cue, appearance.Y, 0)
check('back to 0: no offset at all', 'offset' in cue, False)
appearance.store(cue, appearance.X, 900)
check('clamped', appearance.offset(cue)[0], appearance.OFFSET_RANGE[1])
cue.pop('offset')
check('the margins are not touched', position.of(cue).any(), False)

print('keyed')
sliding = dict(cue, animation={'offset.x': [{'t': 0, 'value': -50.0}, {'t': 2.0, 'value': 0.0}]})
near('half way', kf.value_at(sliding, appearance.X, 1.0), -25.0)
check('resolved into its offset', kf.resolved(sliding, 1.0).get('offset'), {'x': -25.0})
check('a key counts as moved', appearance.moved(sliding), True)
appearance.set_offset(sliding, 10.0, 5.0, 1.0)
check('set at the playhead: a key for x, the base for y',
      ([(k['t'], k['value']) for k in kf.of(sliding)['offset.x']], sliding.get('offset')),
      ([(0, -50.0), (1.0, 10.0), (2.0, 0.0)], {'y': 5.0}))

print('the position menu')
session.SUBTITLE.segments = []
held = {'start': 10.0, 'end': 14.0, 'text': 'Held'}
editor = QTextEdit()
ste.set_text(editor, held['text'])
bar = ste.FormattingBar(editor, segment=lambda: held)
session.SUBTITLE.position = 12.0
bar._show_place()
check('its numbers', [bar.place_spins[k].value() for k in ('x', 'y')], [0.0, 0.0])
check('their range', (bar.place_spins['x'].minimum(), bar.place_spins['x'].maximum()), appearance.OFFSET_RANGE)
bar.place_spins['x'].setValue(20)
bar.place_spins['y'].setValue(-10)
check('set as the base, margins untouched', (held.get('offset'), position.of(held).any()),
      ({'x': 20.0, 'y': -10.0}, False))
bar.place_keys['x'].click()
check('a key at the playhead', [(k['t'], k['value']) for k in kf.of(held)['offset.x']], [(2.0, 20.0)])
bar.place_spins['horizontal'].setValue(15)
check('the margin is its own', (position.of(held).h, held['offset']), ('15%', {'x': 20.0, 'y': -10.0}))
bar._reset_place()
check('the reset takes it away', ('offset' in held, kf.animates(held)), (False, False))

print('the page')
host = (Path(__file__).resolve().parents[1] / 'src/subtitld/subtitle_styles/host.js').read_text()
check('moves the cue outermost, by a share of the picture', 'drawn.x / 100' in host.replace('(drawn.x || 0)', 'drawn.x'), True)
check('says the cue\'s middle', 'middle' in host and 'SUBTITLD_RENDERED' in host, True)

print('USF')
written = usf.USFWriter().write([{'start': 1.0, 'end': 2.0, 'text': 'Off', 'offset': {'x': 12.5, 'y': -4.0},
                                  'animation': {'offset.y': [{'t': 0, 'value': -4.0}, {'t': 1.0, 'value': 6.0}]}}],
                                language='en-us')
check('written', ('subtitldcc:x="12.5"' in written, 'subtitldcc:y="-4"' in written), (True, True))
read = usf.USFReader().read(written)[0]
check('read back', (read.get('offset'), [k['value'] for k in kf.of(read)['offset.y']]),
      ({'x': 12.5, 'y': -4.0}, [-4.0, 6.0]))
plain = usf.USFWriter().write([{'start': 1.0, 'end': 2.0, 'text': 'Plain'}], language='en-us')
check('a subtitle not moved writes none', 'subtitldcc:x' in plain or 'subtitldcc:y' in plain, False)

print('a track drives it')
samples = [[i / 25, 0.25 + 0.5 * i / 49, 0.5, 0.1, 0.1, 0.9] for i in range(50)]
track = tracking.clean({'tracker': 't', 'reference': 0.0, 'samples': samples, 'smoothing': 0.0,
                        'links': [{'channel': 'x', 'property': 'offset.x'}]})
check('linkable', [link['property'] for link in track['links']], ['offset.x'])
follower = {'start': 0.0, 'end': 2.0, 'text': 'Follows'}
tracking.apply(follower, track)
near('half a picture across is 50%', kf.value_at(follower, appearance.X, 1.96), 50.0, 0.5)
check('few keys for a straight line', len(kf.of(follower)['offset.x']) <= 4, True)

print('the picture it is drawn on')
plain = {'start': 0.0, 'end': 1.0, 'text': 'Plain'}
check('not moved: none', appearance.picture_frame(plain, (0.5, 0.9), 16 / 9), None)
check('turned alone: none', appearance.picture_frame({'position': {'rotate': {'z': 30}}}, (0.5, 0.9), 16 / 9), None)
near('moved: the picture moved with it', appearance.picture_frame({'offset': {'x': 10, 'y': -20}}, (0.6, 0.7), 16 / 9),
     [(0.1, -0.2), (1.1, -0.2), (1.1, 0.8), (0.1, 0.8)])
near('half the size, about its middle', appearance.picture_frame({'scale': 0.5}, (0.5, 0.9), 16 / 9),
     [(0.25, 0.45), (0.75, 0.45), (0.75, 0.95), (0.25, 0.95)])
square = appearance.picture_frame({'scale': 2.0, 'position': {'rotate': {'z': 90}}}, (0.5, 0.5), 1.0)
near('a quarter turn counter-clockwise: its top left goes to the bottom left', [square[0]], [(-0.5, 1.5)])

print()
if fails:
    print(f'FAILED: {fails}')
    sys.exit(1)
print('ALL PASS')
