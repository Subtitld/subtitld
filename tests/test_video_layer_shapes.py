"""Shapes, Subtitld's own video layer effect (VIDEO_LAYERS_PLAN.md, Shapes):
kept as an SVG document (modules.video_layer_svg): basic forms read,
edited and written with their other attributes kept, any other SVG read
and drawn, unsafe ones refused, files brought in as drawings; its shapes
drawn (colour, softness, polygons), live by the preview and by a mask's
matte, its render, its editor in the pile, and the shapes moved, resized,
drawn and selected on the preview.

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
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QImage, QMouseEvent
from PySide6.QtWidgets import QApplication, QWidget
app = QApplication([])
from subtitld.modules import (cue_ids, cue_kinds, history, session, video_layer_builtin as builtin, video_layer_chain,
                              video_layer_effects, video_layer_masks)
from subtitld.modules.segment import Subtitle

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def shapes_in(cue_or_settings):
    settings = cue_or_settings['effects'][0]['settings'] if 'effects' in cue_or_settings else cue_or_settings
    return builtin.shapes_of(settings)


def rgba(image, x, y):
    color = image.pixelColor(x, y)
    return color.red(), color.green(), color.blue(), color.alpha()


print('settings')
check('offered among Subtitld\'s own, after Fill', [e.id for e in builtin.effects()],
      [builtin.FILL, builtin.SHAPES, builtin.IMAGE, builtin.VIDEO, builtin.KEY, builtin.BLUR])
check('none by default', builtin.shapes_of(None), [])
check('kept as an SVG document', builtin.shapes_settings(None)['svg'].startswith('<svg'), True)
cleaned = builtin.clean_shape({'kind': 'star', 'x': 0.9, 'y': -1, 'w': 0.5, 'h': 2, 'color': 'nonsense', 'softness': 999})
check('a shape cleaned: kind, kept inside, colour, softness',
      cleaned, {'kind': 'rect', 'x': 0.5, 'y': 0.0, 'w': 0.5, 'h': 1.0, 'color': '#ffffffff', 'softness': 200.0})
check('a polygon has three points or more', builtin.clean_shape({'kind': 'polygon', 'points': [[0, 0]]})['points'],
      builtin.DEFAULT_POINTS)
asked = video_layer_effects.options(video_layer_effects.get(builtin.SHAPES), {'shapes': [{'kind': 'ellipse'}], 'x': 1})
check('settings from before (a list) read as that document',
      (list(asked), [shape['kind'] for shape in builtin.shapes_of(asked)]), (['svg'], [builtin.ELLIPSE]))

print('drawn')
red_rect = {'kind': 'rect', 'x': 0.25, 'y': 0.25, 'w': 0.5, 'h': 0.5, 'color': '#ffff0000'}
image = builtin.live_image([(builtin.SHAPES, {'shapes': [red_rect]})], 100, 100)
check('a rectangle in its colour, clear outside', (rgba(image, 50, 50), rgba(image, 10, 10)),
      ((255, 0, 0, 255), (0, 0, 0, 0)))
half = builtin.live_image([(builtin.SHAPES, {'shapes': [dict(red_rect, color='#80ff0000')]})], 100, 100)
check('see-through', 120 <= rgba(half, 50, 50)[3] <= 136, True)
ellipse = builtin.live_image([(builtin.SHAPES, {'shapes': [dict(red_rect, kind='ellipse')]})], 100, 100)
check('an ellipse: its corners clear', (rgba(ellipse, 50, 50)[3], rgba(ellipse, 27, 27)[3]), (255, 0))
triangle = dict(red_rect, kind='polygon', points=[[0.5, 0], [1, 1], [0, 1]])
drawn = builtin.live_image([(builtin.SHAPES, {'shapes': [triangle]})], 100, 100)
check('a polygon by its points', (rgba(drawn, 50, 70)[3], rgba(drawn, 28, 30)[3]), (255, 0))
soft = builtin.live_image([(builtin.SHAPES, {'shapes': [dict(red_rect, softness=108)]})], 100, 100)
check('softened: the edge fades, the middle stays', (0 < rgba(soft, 25, 50)[3] < 255, rgba(soft, 50, 50)[3] > 200),
      (True, True))
two = builtin.live_image([(builtin.SHAPES, {'shapes': [red_rect, dict(red_rect, x=0.5, color='#ff0000ff')]})], 100, 100)
check('first to last: the second over the first', (rgba(two, 30, 50), rgba(two, 60, 50)),
      ((255, 0, 0, 255), (0, 0, 255, 255)))
patches = builtin.patches(builtin.SHAPES, {'shapes': [red_rect]}, 64, 36, 10, 13)
check('its render: the whole picture each frame', [(frame, rect) for frame, rect, _data, _codec in patches],
      [(10, (0, 0, 64, 36)), (11, (0, 0, 64, 36)), (12, (0, 0, 64, 36))])

print('live')
layer = dict(cue_kinds.new_video_layer(1.0, 3.0, layer=1), id='v1')
video_layer_chain.set_effects(layer, [video_layer_chain.new_entry(builtin.SHAPES, {'shapes': [red_rect]})])
check('a pile of Shapes is drawn by the preview', builtin.live(layer), True)
video_layer_chain.set_effects(layer, video_layer_chain.effects_of(layer) + [video_layer_chain.new_entry(builtin.FILL)])
check('with Fill too', builtin.live(layer), True)

mask = dict(cue_kinds.new_video_layer(0.0, 5.0, layer=2), id='m1', role=cue_kinds.MASK_ROLE)
video_layer_chain.set_effects(mask, [video_layer_chain.new_entry(builtin.SHAPES, {'shapes': [red_rect]})])
picture = dict(cue_kinds.new_video_layer(0.0, 5.0, layer=1), id='p1', mask={'id': 'm1'})
video_layer_chain.set_effects(picture, [video_layer_chain.new_entry(builtin.FILL)])
segments = [mask, picture]
matte = video_layer_masks.matte_for(picture, segments, 25.0, store=None, fingerprint='media')
alpha = matte.image(10, 100, 100)
check('a mask of Shapes: its matte drawn from them, no render needed',
      (alpha.pixelColor(50, 50).alpha(), alpha.pixelColor(10, 10).alpha()), (255, 0))
uid = mask['effects'][0]['uid']
builtin.preview(uid, {'shapes': [dict(red_rect, x=0.0, y=0.0)]})
dragged = video_layer_masks.matte_for(picture, segments, 25.0, store=None, fingerprint='media')
exported = video_layer_masks.matte_for(picture, segments, 25.0, store=None, fingerprint='media', full=True)
check('a shape being dragged: the preview\'s matte follows it, an export\'s not',
      (dragged.image(10, 100, 100).pixelColor(10, 10).alpha(), exported.image(10, 100, 100).pixelColor(10, 10).alpha()),
      (255, 0))
builtin.end_preview(uid)
# A mask of shapes that moves, as one following a guide does on every frame:
# its shapes (and their soft edges) drawn once, then carried.
from subtitld.modules import keyframes as _keys  # noqa: E402
moving = dict(cue_kinds.new_video_layer(0.0, 5.0, layer=2), id='m2', role=cue_kinds.MASK_ROLE)
video_layer_chain.set_effects(moving, [video_layer_chain.new_entry(
    builtin.SHAPES, {'shapes': [dict(red_rect, softness=40)]})])
_keys.store(moving, {'region.x': [{'t': 0, 'value': 0.0}, {'t': 4, 'value': 0.4}]})
shown = dict(cue_kinds.new_video_layer(0.0, 5.0, layer=1), id='p2', mask={'id': 'm2'})
video_layer_chain.set_effects(shown, [video_layer_chain.new_entry(builtin.FILL)])
carried = video_layer_masks.matte_for(shown, [moving, shown], 25.0, store=None, fingerprint='media')
drawn_times, drawing = [], builtin.live_image
builtin.live_image = lambda *args, **kwargs: (drawn_times.append(1), drawing(*args, **kwargs))[1]
try:
    mattes = [carried.image(frame, 200, 100) for frame in range(0, 100, 10)]
finally:
    builtin.live_image = drawing
edges = [next((x for x in range(200) if image.pixelColor(x, 50).alpha() > 127), None) for image in mattes]
check('a mask of shapes that moves: its shapes drawn once for all its frames', len(drawn_times), 1)
check('and carried to where it is on each', (edges == sorted(edges), len(set(edges)) > 5), (True, True))
inverted = dict(shown, id='p3', mask={'id': 'm2', 'invert': True})
still = dict(moving, id='m3')
still.pop('animation')
flipped = video_layer_masks.matte_for(dict(inverted, mask={'id': 'm3', 'invert': True}), [still, inverted], 25.0,
                                      store=None, fingerprint='media')
once, twice = flipped.image(10, 200, 100), flipped.image(20, 200, 100)
check('an inverted mask that stays: the one kept as drawn is not the one turned inside out',
      (once.pixelColor(100, 50).alpha(), twice.pixelColor(100, 50).alpha()), (0, 0))

print('SVG')
from subtitld.modules import video_layer_svg  # noqa: E402
hand = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100">'
        '<defs><linearGradient id="g"><stop offset="0" stop-color="red"/><stop offset="1" stop-color="blue"/>'
        '</linearGradient></defs>'
        '<rect x="20" y="10" width="40" height="20" rx="4" fill="#00ff00" stroke="#000000" stroke-width="2"/>'
        '<circle cx="100" cy="50" r="10" style="fill: blue; fill-opacity: 0.5"/>'
        '<polygon points="150,10 190,90 110,90" fill="red"/>'
        '<path d="M 0 0 L 20 0 L 0 20 Z" fill="black"/>'
        '<rect x="0" y="80" width="200" height="20" fill="url(#g)"/>'
        '<g transform="rotate(10)"><rect x="5" y="5" width="5" height="5"/></g>'
        '</svg>')
read = builtin.shapes_of({'svg': hand})
check('any SVG read: its basic forms editable, the rest kept as they are',
      [shape['kind'] for shape in read], ['rect', 'ellipse', 'polygon', 'other', 'other', 'other'])
check('a form\'s box and colour, from its viewBox and fill (a circle is an ellipse)',
      ([read[0][k] for k in ('x', 'y', 'w', 'h', 'color')], [read[1][k] for k in ('x', 'y', 'w', 'h', 'color')]),
      ([0.1, 0.1, 0.2, 0.2, '#ff00ff00'], [0.45, 0.4, 0.1, 0.2, '#800000ff']))
check('a polygon\'s points, in its box', read[2]['points'], [[0.5, 0.0], [1.0, 1.0], [0.0, 1.0]])
moved = builtin.with_shapes({'svg': hand}, [dict(read[0], x=0.5)] + read[1:])
check('edited: moved, its other attributes kept, its defs kept, the rest as it was',
      ('x="100"' in moved['svg'], 'rx="4"' in moved['svg'], 'stroke-width="2"' in moved['svg'],
       'linearGradient' in moved['svg'], 'd="M 0 0 L 20 0 L 0 20 Z"' in moved['svg'], 'viewBox="0 0 200 100"' in moved['svg']),
      (True,) * 6)
soft = builtin.with_shapes({'svg': hand}, [dict(read[0], softness=8)])
check('softness: Subtitld\'s own attribute, not a filter', ('subtitld:softness="8"' in soft['svg'],
                                                          'filter' in soft['svg']), (True, False))
check('read back', builtin.shapes_of(soft)[0]['softness'], 8.0)
picture = builtin.live_image([(builtin.SHAPES, {'svg': hand})], 200, 100)
check('drawn: the forms, the path, the gradient', (rgba(picture, 40, 20)[1], rgba(picture, 3, 3)[3] > 200,
                                                  rgba(picture, 5, 95)[0] > 150, rgba(picture, 195, 95)[2] > 150),
      (255, True, True, True))
for name, unsafe in (('a script', '<svg xmlns="http://www.w3.org/2000/svg"><script>x()</script><rect width="5" height="5"/></svg>'),
                     ('an image', '<svg xmlns="http://www.w3.org/2000/svg"><image href="http://x/y.png"/></svg>'),
                     ('an entity', '<!DOCTYPE svg [<!ENTITY a "b">]><svg xmlns="http://www.w3.org/2000/svg"/>')):
    check(f'{name}: refused, no shapes', builtin.shapes_of({'svg': unsafe}), [])
art = tempfile.NamedTemporaryFile('w', suffix='.svg', delete=False)
art.write('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><circle cx="5" cy="5" r="5" fill="#ff00ff"/></svg>')
art.close()
data = open(art.name, 'rb').read()
drawing = video_layer_svg.drawing(data, (0.25, 0.25, 0.5, 0.5))
settings = builtin.with_shapes(None, [drawing])
check('a file brought in: a drawing on its box', [(s['kind'], s['x'], s['w']) for s in builtin.shapes_of(settings)],
      [('drawing', 0.25, 0.5)])
image = builtin.live_image([(builtin.SHAPES, settings)], 100, 100)
check('drawn on its box', (rgba(image, 50, 50), rgba(image, 10, 10)[3]), ((255, 0, 255, 255), 0))
moved = builtin.with_shapes(settings, [dict(builtin.shapes_of(settings)[0], x=0.0, y=0.0)])
image = builtin.live_image([(builtin.SHAPES, moved)], 100, 100)
check('its box moved: drawn there', (rgba(image, 25, 25)[3], rgba(image, 75, 75)[3]), (255, 0))

print('the editor')
from subtitld.interface import video_layer_region, video_layer_shapes  # noqa: E402
from subtitld.interface.video_layer_panel import VideoLayerPanel  # noqa: E402
session.VIDEO = {'duration': 20.0, 'framerate': 25.0}
cue = cue_kinds.new_video_layer(1.0, 3.0, layer=1)
session.SUBTITLE = Subtitle(segments=[cue])
cue_ids.ensure_ids(session.SUBTITLE.segments)
cue = session.SUBTITLE.segments[0]
session.SUBTITLE.selected = cue
panel = VideoLayerPanel(lambda: cue)
panel.resize(500, 400)
panel.show()
panel.refresh()
panel.pile.add(builtin.SHAPES)
check('added with one shape, its section open',
      ([e['id'] for e in cue['effects']], len(shapes_in(cue)), panel.pile.sections[0].is_expanded()),
      ([builtin.SHAPES], 1, True))
app.processEvents()
editor = panel.pile.findChild(video_layer_shapes.ShapesEditor)
check('its editor: one line, the shape selected', (len(editor.lines), editor.selected), (1, 0))
check('the open editor is the one the preview edits', video_layer_shapes.editing(cue) is editor, True)
editor.add()
check('a shape added: kept, selected, a little lower and to the right',
      (len(shapes_in(cue)), editor.selected,
       shapes_in(cue)[1]['x'] > shapes_in(cue)[0]['x']), (2, 1, True))
kind = editor.lines[0]['kind']
kind.setCurrentIndex(kind.findData(builtin.ELLIPSE))
kind.activated.emit(kind.currentIndex())
check('its kind changed: kept, that one selected', (shapes_in(cue)[0]['kind'], editor.selected),
      (builtin.ELLIPSE, 0))
editor.lines[1]['softness'].setValue(12)
check('its softness', shapes_in(cue)[1]['softness'], 12.0)
history.history_undo()
cue = session.SUBTITLE.segments[0]
check('one undo takes it back', shapes_in(cue)[1]['softness'], 0.0)
session.SUBTITLE.selected = cue
panel.layer = lambda: cue
panel.refresh()
app.processEvents()
editor = video_layer_shapes.editing(cue)
editor.remove(0)
check('a shape removed',[shape['kind'] for shape in shapes_in(cue)], [builtin.RECT])
panel.pile.sections[0].set_expanded(False)
app.processEvents()
check('its section closed: the preview edits the region again', video_layer_shapes.editing(cue), None)
panel.pile.sections[0].set_expanded(True)
app.processEvents()
app.processEvents()
editor = video_layer_shapes.editing(cue)

print('on the preview')
viewport = QWidget()
updates = []
preview = type('Preview', (), {'_point_on_item': staticmethod(QPointF),
                               '_graphics_video_item': type('Item', (), {'update': lambda self: updates.append(1)})()})()
region = video_layer_region.RegionEditor(preview)
region.video = QRectF(0, 0, 100, 100)
region.active = lambda: cue


def mouse(kind, x, y, button=Qt.LeftButton):
    app.processEvents()             # sections built again are gone
    buttons = Qt.NoButton if kind in (QEvent.MouseMove, QEvent.MouseButtonRelease) else button
    event = QMouseEvent(kind, QPointF(x, y), QPointF(x, y), button if kind != QEvent.MouseMove else Qt.NoButton,
                        buttons, Qt.NoModifier)
    return region.event(viewport, event)


def stored():
    return shapes_in(cue)


first = dict(stored()[0])
box = video_layer_region.to_rect(first, region.video)
check('hovering the shape: it moves', (mouse(QEvent.MouseMove, box.center().x(), box.center().y()),
                                       viewport.cursor().shape()), (True, Qt.SizeAllCursor))
mouse(QEvent.MouseButtonPress, box.center().x(), box.center().y())
mouse(QEvent.MouseMove, box.center().x() + 10, box.center().y())
check('dragged: shown on the preview, not kept yet',
      (round(builtin.shapes_of(builtin.live_settings(cue)[0][1])[0]['x'], 2), stored()[0]['x']),
      (round(first['x'] + 0.1, 2), first['x']))
mouse(QEvent.MouseButtonRelease, box.center().x() + 10, box.center().y())
check('let go: kept, nothing left being shown', (round(stored()[0]['x'], 2), str(editor.uid) in builtin._previewing),
      (round(first['x'] + 0.1, 2), False))
history.history_undo()
cue = session.SUBTITLE.segments[0]
session.SUBTITLE.selected = cue
check('one undo step', stored()[0]['x'], first['x'])
panel.layer = lambda: cue
panel.refresh()
app.processEvents()
app.processEvents()
editor = video_layer_shapes.editing(cue)
box = video_layer_region.to_rect(stored()[0], region.video)
mouse(QEvent.MouseButtonPress, box.right(), box.bottom())
mouse(QEvent.MouseMove, box.right() + 10, box.bottom() + 5)
mouse(QEvent.MouseButtonRelease, box.right() + 10, box.bottom() + 5)
check('by its corner: resized', (round(stored()[0]['w'], 2), round(stored()[0]['h'], 2)),
      (round(first['w'] + 0.1, 2), round(first['h'] + 0.05, 2)))
mouse(QEvent.MouseButtonPress, 2, 2)
mouse(QEvent.MouseMove, 20, 12)
mouse(QEvent.MouseButtonRelease, 20, 12)
check('dragged where there is no shape: drawn there again',
      {key: round(stored()[0][key], 2) for key in ('x', 'y', 'w', 'h')}, {'x': 0.02, 'y': 0.02, 'w': 0.18, 'h': 0.1})
app.processEvents()
editor = video_layer_shapes.editing(cue)
editor.add()
app.processEvents()
editor = video_layer_shapes.editing(cue)
check('another shape: selected', editor.selected, 1)
mouse(QEvent.MouseButtonPress, 10, 6)
mouse(QEvent.MouseButtonRelease, 10, 6)
check('a press on the other shape selects it', video_layer_shapes.editing(cue).selected, 0)
app.processEvents()
editor = video_layer_shapes.editing(cue)
editor.lines[0]['kind'].setCurrentIndex(2)
editor.lines[0]['kind'].activated.emit(2)
app.processEvents()
editor = video_layer_shapes.editing(cue)
editor.keep_shape(0, dict(stored()[0], x=0.1, y=0.1, w=0.8, h=0.8))      # room for its points
shape = stored()[0]
points = len(shape['points'])
box = video_layer_region.to_rect(shape, region.video)
left = QPointF(box.x() + 0.25 * box.width(), box.y() + 0.5 * box.height())     # on the left edge of the triangle
mouse(QEvent.MouseButtonDblClick, left.x(), left.y())
check('a polygon: a double-click on its outline adds a point', len(stored()[0]['points']), points + 1)
corner = QPointF(box.x() + box.width(), box.y() + box.height())
mouse(QEvent.MouseButtonDblClick, corner.x(), corner.y())
check('and on a point takes it away', len(stored()[0]['points']), points)

print('a layer that moves carries its shapes')
from PySide6.QtGui import QPainter  # noqa: E402
from subtitld.modules import keyframes, video_layer_place  # noqa: E402
app.processEvents()
editor = video_layer_shapes.editing(cue)
editor.lines[0]['kind'].setCurrentIndex(0)
editor.lines[0]['kind'].activated.emit(0)
app.processEvents()
editor = video_layer_shapes.editing(cue)
editor.keep_shape(0, dict(stored()[0], x=0.4, y=0.4, w=0.2, h=0.2))
app.processEvents()
editor = video_layer_shapes.editing(cue)
editor.select(0)
was_at = session.SUBTITLE.position
# The whole picture, 0.2 to the right a second into the layer (as one that follows a guide is).
keyframes.store(cue, {'region.x': [{'t': 0, 'value': 0.0}, {'t': 2, 'value': 0.4}]})
session.SUBTITLE.position = 2.0


def painted():
    image = QImage(100, 100, QImage.Format_ARGB32_Premultiplied)
    image.fill(0)
    painter = QPainter(image)
    region.paint(painter, QRectF(0, 0, 100, 100))
    painter.end()
    return image


image = painted()
check('outlined where the layer stands at the frame on screen, not where they are stored',
      (image.pixelColor(60, 50).alpha() > 0, image.pixelColor(80, 50).alpha() > 0, image.pixelColor(40, 50).alpha()),
      (True, True, 0))
mouse(QEvent.MouseMove, 70, 50)
there = viewport.cursor().shape()
mouse(QEvent.MouseMove, 45, 50)
check('taken there', (there, viewport.cursor().shape()), (Qt.SizeAllCursor, Qt.CrossCursor))
mouse(QEvent.MouseButtonPress, 70, 50)
mouse(QEvent.MouseMove, 80, 55)
mouse(QEvent.MouseButtonRelease, 80, 55)
check('dragged there: moved by as much on its own picture',
      {key: round(stored()[0][key], 2) for key in ('x', 'y', 'w', 'h')}, {'x': 0.5, 'y': 0.45, 'w': 0.2, 'h': 0.2})
app.processEvents()
editor = video_layer_shapes.editing(cue)
mouse(QEvent.MouseButtonPress, 90, 55)          # its right side, now at 90
mouse(QEvent.MouseMove, 300, 55)
mouse(QEvent.MouseButtonRelease, 300, 55)
check('resized: held inside its own picture, which ends past the video\'s edge',
      (round(stored()[0]['x'], 2), round(stored()[0]['x'] + stored()[0]['w'], 2)), (0.5, 1.0))
session.SUBTITLE.position = 1.0
image = painted()
check('at another frame: where the layer is then', (image.pixelColor(50, 55).alpha() > 0, image.pixelColor(70, 55).alpha()),
      (True, 0))
app.processEvents()
editor = video_layer_shapes.editing(cue)
editor.keep_shape(0, dict(stored()[0], x=0.6, y=0.3, w=0.3, h=0.4))
app.processEvents()
editor = video_layer_shapes.editing(cue)
editor.remove(1)                                 # the one shape, to tell where it is
app.processEvents()
editor = video_layer_shapes.editing(cue)
editor.select(0)
keyframes.store(cue, {})
video_layer_place.set_rotation(cue, 90)
# Turned a quarter about the picture's middle: the shape's middle, (75, 50), goes to (50, 75).
mouse(QEvent.MouseMove, 50, 75)
there = viewport.cursor().shape()
mouse(QEvent.MouseMove, 80, 40)
check('a layer turned: its shapes turned with it', (there, viewport.cursor().shape()), (Qt.SizeAllCursor, Qt.CrossCursor))
mouse(QEvent.MouseButtonPress, 50, 75)
mouse(QEvent.MouseMove, 50, 85)                  # down the screen: along the turned picture's own width
mouse(QEvent.MouseButtonRelease, 50, 85)
check('dragged: along its own turned picture', {key: round(stored()[0][key], 2) for key in ('x', 'y')},
      {'x': 0.7, 'y': 0.3})
video_layer_place.set_rotation(cue, 0)
session.SUBTITLE.position = was_at
image = painted()
check('laid where it was made again: where they are stored', image.pixelColor(70, 50).alpha() > 0, True)
app.processEvents()
editor = video_layer_shapes.editing(cue)
editor.add()
app.processEvents()
editor = video_layer_shapes.editing(cue)

print('brought in')
app.processEvents()
editor = video_layer_shapes.editing(cue)
check('a file brought in', editor.import_file(art.name), '')
app.processEvents()
editor = video_layer_shapes.editing(cue)
check('a drawing, last, selected; its line: its name and softness, no kind or colour',
      (stored()[-1]['kind'], editor.selected == len(stored()) - 1, editor.lines[-1]['kind'], editor.lines[-1]['color'],
       editor.lines[-1]['softness'] is not None), ('drawing', True, None, None, True))
bad = tempfile.NamedTemporaryFile('w', suffix='.svg', delete=False)
bad.write('<svg xmlns="http://www.w3.org/2000/svg"><script>x()</script></svg>')
bad.close()
check('an unsafe file: refused, why said', bool(editor.import_file(bad.name)), True)
box = video_layer_region.to_rect(stored()[-1], region.video)
mouse(QEvent.MouseButtonPress, box.center().x(), box.center().y())
mouse(QEvent.MouseMove, box.center().x() - 5, box.center().y() - 5)
mouse(QEvent.MouseButtonRelease, box.center().x() - 5, box.center().y() - 5)
check('moved on the preview like a shape', round(stored()[-1]['x'], 2), round(box.x() / 100 - 0.05, 2))
app.processEvents()
editor = video_layer_shapes.editing(cue)
entry = cue['effects'][0]
history.history_append()
entry['settings'] = {'svg': '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
                            '<path d="M0 0 L50 0 L0 50 Z"/></svg>'}
check('an element it does not edit: listed, not selectable, no handles',
      (editor.shapes()[0]['kind'], editor.lines[0]['number'].isEnabled(), editor.editable(0), editor.selected >= 0 and
       editor.editable(editor.selected)), ('other', False, False, False))
mouse(QEvent.MouseButtonPress, 60, 60)
mouse(QEvent.MouseMove, 90, 90)
mouse(QEvent.MouseButtonRelease, 90, 90)
check('drawn on the picture: a new rectangle, the path kept', [shape['kind'] for shape in stored()], ['other', 'rect'])
panel.close()

print()
print('FAILED:' if fails else 'ALL PASS', fails if fails else '')
sys.exit(1 if fails else 0)
