"""The interface's keyframe pieces (interface.keyframe_widgets, milestone 4):
the key button beside a property's field puts and takes away keys at the
playhead, on the cue's grid of frames, a step to undo each, and shows
where the playhead stands; a field's edit keys an animated property and
sets an unanimated one; the timeline draws a diamond for each key; the
playhead goes to the next and previous key; the words are in every
language.

No property is animatable in Subtitld yet: this suite registers some
itself.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import json, os, sys, tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import history, keyframes as kf, session, shortcuts
from subtitld.modules.segment import Subtitle
from subtitld.interface import keyframe_widgets as kw, playercontrols  # noqa: F401 (its shortcuts)

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


kf.register('test.number', kf.NUMBER)
kf.register('position.v', kf.LENGTH)
session.VIDEO = {'framerate': 10}
session.SUBTITLE = Subtitle(segments=[])

print('Times and edits, for a field')
cue = {'start': 10.0, 'end': 14.0, 'text': 'Hi'}
check('the playhead in the cue, on its grid of frames', kf.time_in(cue, 11.234, 10), 1.2)
check('a moment just under a frame is that frame', kf.time_in(cue, 11.29999, 10), 1.2)
check('kept inside the cue', (kf.time_in(cue, 5.0, 10), kf.time_in(cue, 99.0, 10)), (0.0, 4.0))
check('no frame rate: as it is', kf.time_in(cue, 11.234), 1.234)
plain = {'start': 0.0, 'end': 4.0, 'test': {'number': 1}}
kf.edit_value(plain, 'test.number', 2.0, 5)
check('not animated: an edit sets the base value', (plain['test']['number'], 'animation' in plain), (5, False))
moving = {'start': 0.0, 'end': 4.0, 'test': {'number': 1},
          'animation': {'test.number': [{'t': 0, 'value': 0}, {'t': 0.5, 'from': 'end', 'value': 9}]}}
kf.edit_value(moving, 'test.number', 2.0, 5)
check('animated: an edit puts a key there, the base kept', (kf.key_at(moving, 'test.number', 2.0),
                                                            moving['test']['number']), ({'t': 2.0, 'value': 5}, 1))
kf.edit_value(moving, 'test.number', 3.5, 7)
check('an edit on a key counted from the end changes that key', kf.of(moving)['test.number'][-1],
      {'t': 0.5, 'value': 7, 'from': 'end'})
check('next key', (kf.adjacent_key(moving, 0.0), kf.adjacent_key(moving, 2.0), kf.adjacent_key(moving, 3.5)),
      (2.0, 3.5, None))
check('previous key', (kf.adjacent_key(moving, 2.0, backwards=True), kf.adjacent_key(moving, 0.0, backwards=True)),
      (0.0, None))
check('of one path', kf.adjacent_key(moving, 0.0, path='position.v'), None)

print('The key button')
history.history_clear()
subtitle = {'id': 's1', 'start': 10.0, 'end': 14.0, 'text': 'Hi', 'test': {'number': 3}}
session.SUBTITLE.segments = [subtitle]
subtitle = session.SUBTITLE.segments[0]
shown = {'cue': subtitle}
button = kw.KeyframeButton('test.number', lambda: shown['cue'])
changes = []
button.changed.connect(lambda: changes.append(1))
session.SUBTITLE.position = 11.03
button.refresh()
check('not animated: off', (button.state, button.toolTip()), (kw.OFF, 'Animate this: put a key at the playhead'))
button.click()
check('the first key holds the base value, at the frame', kf.of(subtitle), {'test.number': [{'t': 1.0, 'value': 3}]})
check('on a key now, and it said so', (button.state, button.toolTip(), len(changes)),
      (kw.ON_KEY, 'Take away the key at the playhead', 1))
session.SUBTITLE.position = 12.5
button.refresh()
check('between keys', button.state, kw.BETWEEN)
kf.edit_value(subtitle, 'test.number', button.time_in(), 8)
button.refresh()
check('a field edit put a second key', (kf.key_times(subtitle), button.state), ([1.0, 2.5], kw.ON_KEY))
button.click()
check('clicked on a key: taken away', kf.key_times(subtitle), [1.0])
history.history_undo()
check('one undo brings it back', kf.key_times(session.SUBTITLE.segments[0]), [1.0, 2.5])
history.history_undo()
history.history_undo()
check('and undo goes back to no animation', 'animation' in session.SUBTITLE.segments[0], False)
subtitle = session.SUBTITLE.segments[0]
shown['cue'] = subtitle
session.SUBTITLE.position = 10.0
button.refresh()
button.click()
session.SUBTITLE.position = 13.0
button.refresh()
button.click()
button.remove_animation()
check('removing the animation keeps the base value', (subtitle.get('animation'), subtitle['test']['number']), (None, 3))
check('and it is off again', button.state, kw.OFF)
nothing = kw.KeyframeButton('position.v', lambda: shown['cue'])
nothing.click()
check('no value for it, none given: no key', subtitle.get('animation'), None)
defaulted = kw.KeyframeButton('position.v', lambda: shown['cue'], value=lambda: '10%')
defaulted.click()
check('the panel\'s value for it: the first key', kf.of(subtitle), {'position.v': [{'t': 3.0, 'value': '10%'}]})
shown['cue'] = None
button.refresh()
check('no cue: off, and cannot be clicked', (button.state, button.isEnabled()), (kw.OFF, False))

print('Diamonds on the timeline')
image = QImage(400, 40, QImage.Format_ARGB32)
image.fill(QColor('#202020'))
painter = QPainter(image)
animated = {'start': 0.0, 'end': 4.0, 'animation': {'test.number': [{'t': 1, 'value': 0}, {'t': 3, 'value': 1},
                                                                    {'t': 6, 'value': 2}]}}
kw.paint_diamonds(painter, QRectF(0, 0, 400, 40), animated, selected=True)
painter.end()
y = int(40 - (9 / 2 + 2))


def amber(x):
    colour = image.pixelColor(x, y)
    return colour.red() > 180 and colour.green() > 120 and colour.blue() < 90


check('a diamond at each key', (amber(100), amber(300)), (True, True))
check('none between them', amber(200), False)
check('none for a key past the end', any(amber(x) for x in range(390, 400)), False)

print('Going to a key')
early = {'start': 0.0, 'end': 4.0, 'animation': {'test.number': [{'t': 1, 'value': 0}, {'t': 3, 'value': 1}]}}
later = {'start': 10.0, 'end': 12.0, 'animation': {'test.number': [{'t': 0.5, 'value': 0}, {'t': 1, 'value': 1}]}}
still = {'start': 5.0, 'end': 6.0}
segments = [early, still, later]
check('the next of any cue', kw.next_key_time(segments, None, 3.5), 10.5)
check('the previous', kw.next_key_time(segments, None, 10.5, backwards=True), 3.0)
check('one under half a frame away is the one the playhead is on', kw.next_key_time(segments, None, 0.96), 3.0)
check('the selected cue\'s own, when it animates', kw.next_key_time(segments, early, 3.5), None)
check('a selected cue with none: any cue\'s', kw.next_key_time(segments, still, 3.5), 10.5)
session.SUBTITLE.segments = segments
session.SUBTITLE.selected = None
session.SUBTITLE.position = 2.0


class Player:
    def set_position(self, at):
        session.SUBTITLE.position = at


class Window:
    preview_panel_player = Player()


went = kw.go_to_key(Window())
check('the playhead goes there, on the key\'s frame', (round(went, 4), kf.time_in(early, went, 10)), (3.0001, 3.0))
check('and back', round(kw.go_to_key(Window(), backwards=True), 4), 1.0001)
check('nothing before the first: it stays', (kw.go_to_key(Window(), backwards=True), round(session.SUBTITLE.position, 4)),
      (None, 1.0001))

print('Keys and words')
registered = shortcuts._registry.get_all_commands()
check('next and previous key are keys', (shortcuts._registry.get_default_keys('next_keyframe'),
                                         shortcuts._registry.get_default_keys('previous_keyframe')),
      (['Alt+Right'], ['Alt+Left']))
taken = {}
for command in registered:
    for keys in shortcuts._registry.get_default_keys(command):
        taken.setdefault(keys, []).append(command)
check('no other command has those keys', (taken['Alt+Right'], taken['Alt+Left']), (['next_keyframe'], ['previous_keyframe']))
words = ('keyframes.animate', 'keyframes.add_key', 'keyframes.remove_key', 'keyframes.remove_animation',
         'shortcuts.next_keyframe', 'shortcuts.previous_keyframe')
locales = sorted((Path(__file__).resolve().parents[1] / 'src' / 'subtitld' / 'locale').glob('*.json'))
missing = [f'{path.stem}:{word}' for path in locales for word in words
           if not json.loads(path.read_text(encoding='utf-8')).get(word)]
check('in every language', (len(locales), missing), (17, []))

print()
print('FAILED: ' + ', '.join(fails) if fails else 'all passed')
sys.exit(1 if fails else 0)
