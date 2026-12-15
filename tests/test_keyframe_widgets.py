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

print('Keys on the timeline, as the look draws them')
from subtitld.modules import timeline_style, timeline_svg


def box(**settings):
    return timeline_style.BoxLook(dict(timeline_style.BOX_DEFAULTS, **settings))


animated = {'start': 0.0, 'end': 4.0, 'animation': {'test.number': [{'t': 1, 'value': 0}, {'t': 3, 'value': 1},
                                                                    {'t': 6, 'value': 2}]}}


def painted(look, selected=False, background='#202020', height=40):
    image = QImage(400, height, QImage.Format_ARGB32)
    image.fill(QColor(background))
    painter = QPainter(image)
    kw.paint_keys(painter, QRectF(0, 0, 400, height), animated, look, selected)
    painter.end()
    return image


def near(image, x, y, colour, spread=2):
    want = QColor(colour)
    return any(abs(image.pixelColor(x + dx, y + dy).red() - want.red()) < 40 and
               abs(image.pixelColor(x + dx, y + dy).green() - want.green()) < 40 and
               abs(image.pixelColor(x + dx, y + dy).blue() - want.blue()) < 40
               for dx in range(-spread, spread + 1) for dy in range(-spread, spread + 1))


defaults = box()
check('every look has them: shown, diamonds, 9 px, along the bottom, in the text colours',
      tuple(defaults[k] for k in ('show_keys', 'key_shape', 'key_size', 'key_position', 'key_color_from')),
      (True, 'diamond', 9, 'bottom', 'text'))
check('the colours are the box text\'s', [c.name() for c in kw.key_colors(defaults)],
      [defaults.color('text_color').name(), defaults.color('selected_text_color').name()])
y = int(kw.key_center_y(defaults, QRectF(0, 0, 400, 40)))
check('clear of the review bar along the bottom', 40 - (y + 9 / 2.0) >= 3, True)
selected = painted(defaults, selected=True, background='#3e5363')
check('a key at each key\'s time, filled on the selected box', (near(selected, 100, y, '#b8cee0', 0),
                                                                 near(selected, 300, y, '#b8cee0', 0)), (True, True))
check('none between them', near(selected, 200, y, '#b8cee0'), False)
check('none for a key past the end', any(near(selected, x, y, '#b8cee0', 0) for x in range(390, 400)), False)
hollow = painted(defaults, background='#c8dbe9')
check('hollow on another box: its middle is the box', (near(hollow, 100, y, '#c8dbe9', 0),
                                                        near(hollow, 100 - 4, y, '#304251', 1)), (True, True))
own = box(key_color_from='own', key_color='#ffff00ff', selected_key_color='#ff00ff00')
check('a look\'s own colours', (near(painted(own), 100 - 4, y, '#ff00ff', 1), near(painted(own, True), 100, y, '#00ff00', 0)),
      (True, True))
check('hidden when the look says so', near(painted(box(show_keys=False), True, '#3e5363'), 100, y, '#b8cee0', 3), False)
top = box(key_position='top', key_size=12)
check('at the top', near(painted(top, True, '#3e5363'), 100, int(kw.key_center_y(top, QRectF(0, 0, 400, 40))),
                         '#b8cee0', 0), True)
middle = box(key_position='middle')
check('in the middle', near(painted(middle, True, '#3e5363'), 100, 20, '#b8cee0', 0), True)
for shape in kw.SHAPES:
    image = painted(box(key_shape=shape), True, '#3e5363')
    check(f'{shape}: drawn at the key', near(image, 100, y, '#b8cee0', 0), True)
# A point 11 px across and up from the middle: inside a square 24 px wide
# (30 x 0.8), outside a circle 30 px across (15.6 px from its middle).
circle, square = painted(box(key_shape='circle', key_size=30), True, '#3e5363', 80), \
    painted(box(key_shape='square', key_size=30), True, '#3e5363', 80)
centre = int(kw.key_center_y(box(key_size=30), QRectF(0, 0, 400, 80)))
check('a circle is round, a square is not', (near(circle, 100 + 11, centre - 11, '#b8cee0', 0),
                                             near(square, 100 + 11, centre - 11, '#b8cee0', 0)), (False, True))
star = timeline_svg.keep(b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
                         b'<rect width="10" height="10" fill="currentColor"/></svg>')
drawn = painted(box(key_svg=star, key_size=10), True, '#3e5363')
check('a look\'s own SVG, in the key colour', near(drawn, 100, int(kw.key_center_y(box(key_size=10),
                                                                                    QRectF(0, 0, 400, 40))),
                                                    '#b8cee0', 0), True)
check('too small a box: none', near(painted(defaults, True, '#3e5363', height=8), 100, 4, '#b8cee0', 3), False)
check('what is drawn is inside keys_rect', kw.keys_rect(defaults, QRectF(0, 0, 400, 40)).contains(QRectF(95, y - 4.5, 10, 9)),
      True)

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
