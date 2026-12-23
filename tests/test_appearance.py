"""A subtitle's opacity, size and turn (modules.appearance): registered
with keyframes and their defaults; kept only when not 1; the position menu
shows and keys them at the playhead; the reset takes them away; the
preview's page is told of them, and a subtitle with neither keeps its
render key; USF keeps them; a motion track's size drives the scale.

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
    ok = got is not None and abs(got - want) <= within
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r} ± {within})'))
    if not ok:
        fails.append(name)


print('registered')
found = {p.path: p for p in kf.properties('subtitle')}
check('the five, as numbers and an angle', [(path, found[path].type) for path in appearance.PATHS],
      [('opacity', 'number'), ('scale', 'number'), ('position.rotate.z', 'angle'), ('offset.x', 'number'),
       ('offset.y', 'number')])
plain = {'start': 0.0, 'end': 2.0, 'text': 'Plain'}
check('a subtitle that says none: the defaults', [kf.value_at(plain, path, 1.0) for path in appearance.PATHS],
      [1.0, 1.0, 0.0, 0.0, 0.0])
check('nothing drawn differently', appearance.drawn(plain), None)
appearance.store(plain, appearance.OPACITY, 0.5)
appearance.store(plain, appearance.SCALE, 1.0)
check('kept only when not 1', (plain.get('opacity'), 'scale' in plain), (0.5, False))
appearance.store(plain, appearance.SCALE, 50)
check('clamped', appearance.scale(plain), appearance.SCALE_RANGE[1])
plain.pop('scale')
fading = dict(plain, animation={'opacity': [{'t': 0, 'value': 0.0}, {'t': 1.0, 'value': 1.0}]})
near('keyed: half way, half', kf.value_at(fading, 'opacity', 0.5), 0.5)
check('as drawn at a moment', appearance.drawn(kf.resolved(fading, 0.5)), {'opacity': 0.5, 'scale': 1.0, 'x': 0.0, 'y': 0.0})

print('the position menu')
session.SUBTITLE.segments = []
held = {'start': 10.0, 'end': 14.0, 'text': 'Held'}
editor = QTextEdit()
ste.set_text(editor, held['text'])
bar = ste.FormattingBar(editor, segment=lambda: held)
check('building it set nothing', ('scale' in held, 'opacity' in held, 'position' in held), (False, False, False))
session.SUBTITLE.position = 12.0
bar._show_place()
check('its numbers', [bar.place_spins[k].value() for k in ('rotation', 'opacity', 'scale')], [0.0, 100.0, 100.0])
bar.place_spins['opacity'].setValue(40)
bar.place_spins['scale'].setValue(150)
bar.place_spins['rotation'].setValue(30)
check('set as the base', (held.get('opacity'), held.get('scale'), position.of(held).rotate[2]), (0.4, 1.5, 30.0))
check('no keys', kf.animates(held), False)
bar.place_keys['opacity'].click()
check('a key at the playhead', [(k['t'], k['value']) for k in kf.of(held)['opacity']], [(2.0, 0.4)])
session.SUBTITLE.position = 13.0
bar._show_place()
bar.place_spins['opacity'].setValue(80)
check('changed further on: a second key, the base kept', ([k['value'] for k in kf.of(held)['opacity']], held['opacity']),
      ([0.4, 0.8], 0.4))
bar.place_keys['rotation'].click()
check('the turn keyed too', [k['value'] for k in kf.of(held)['position.rotate.z']], [30.0])
bar._reset_place()
check('the reset takes it all away', (kf.animates(held), 'opacity' in held, 'scale' in held, position.of(held).any()),
      (False, False, False, False))

print('the preview')
from subtitld.interface import subtitle_renderer
renderer = subtitle_renderer.SubtitleRenderer.__new__(subtitle_renderer.SubtitleRenderer)
renderer.keyframes = subtitle_renderer.KEYFRAMES_EXACT
check('at a moment', appearance.drawn(renderer._at_moment(dict(fading, start=0.0), 0.25)),
      {'opacity': 0.25, 'scale': 1.0, 'x': 0.0, 'y': 0.0})
host = (Path(__file__).resolve().parents[1] / 'src/subtitld/subtitle_styles/host.js').read_text()
check('the page draws them', 'job.appearance' in host and 'style.opacity' in host, True)

print('USF')
cue = {'start': 1.0, 'end': 2.0, 'text': 'Faded', 'opacity': 0.25, 'scale': 2.0,
       'animation': {'scale': [{'t': 0, 'value': 1.0}, {'t': 1.0, 'value': 2.0}]}}
written = usf.USFWriter().write([cue], language='en-us')
check('written', ('subtitldcc:opacity="0.25"' in written, 'subtitldcc:scale="2"' in written), (True, True))
read = usf.USFReader().read(written)[0]
check('read back', (read.get('opacity'), read.get('scale'), [k['value'] for k in kf.of(read)['scale']]),
      (0.25, 2.0, [1.0, 2.0]))

print('a track drives them')
samples = [[i / 25, 0.5, 0.5, 0.1 * (1 + i / 49), 0.1 * (1 + i / 49), 0.9] for i in range(50)]
track = tracking.clean({'tracker': 't', 'reference': 0.0, 'samples': samples, 'smoothing': 0.0,
                        'links': [{'channel': 's', 'property': 'scale'},
                                  {'channel': 'x', 'property': 'opacity'},
                                  {'channel': 's', 'property': 'position.rotate.z', 'factor': 0.25}]})
check('size, across and a turn kept as links', [link['channel'] for link in track['links']], ['s', 'x', 's'])
follower = {'start': 0.0, 'end': 2.0, 'text': 'Grows'}
tracking.apply(follower, track)
near('twice as big where the box is', kf.value_at(follower, 'scale', 1.96), 2.0, 0.01)
near('a quarter of a turn for each time bigger', kf.value_at(follower, 'position.rotate.z', 1.96), 90.0, 0.5)
check('from its value on the reference frame', tracking.of(follower)['anchor']['values'],
      {'scale': 1.0, 'opacity': 1.0, 'position.rotate.z': 0.0})

print()
if fails:
    print(f'FAILED: {fails}')
    sys.exit(1)
print('ALL PASS')
