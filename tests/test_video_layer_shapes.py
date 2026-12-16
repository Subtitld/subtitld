"""Shapes, Subtitld's own video layer effect (VIDEO_LAYERS_PLAN.md, Shapes):
its settings cleaned, its shapes drawn (colour, softness, polygons), drawn
live by the preview and by a mask's matte, its render, its editor in the
pile, and the shapes moved, resized, drawn and selected on the preview.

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


def rgba(image, x, y):
    color = image.pixelColor(x, y)
    return color.red(), color.green(), color.blue(), color.alpha()


print('settings')
check('offered among Subtitld\'s own, after Fill', [e.id for e in builtin.effects()], [builtin.FILL, builtin.SHAPES])
check('none by default', builtin.shapes_settings(None), {'shapes': []})
cleaned = builtin.clean_shape({'kind': 'star', 'x': 0.9, 'y': -1, 'w': 0.5, 'h': 2, 'color': 'nonsense', 'softness': 999})
check('a shape cleaned: kind, kept inside, colour, softness',
      cleaned, {'kind': 'rect', 'x': 0.5, 'y': 0.0, 'w': 0.5, 'h': 1.0, 'color': '#ffffffff', 'softness': 200.0})
check('a polygon has three points or more', builtin.clean_shape({'kind': 'polygon', 'points': [[0, 0]]})['points'],
      builtin.DEFAULT_POINTS)
check('what an effect is asked with', video_layer_effects.options(video_layer_effects.get(builtin.SHAPES),
                                                                  {'shapes': [{'kind': 'ellipse'}], 'x': 1}),
      {'shapes': [builtin.clean_shape({'kind': 'ellipse'})]})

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
      ([e['id'] for e in cue['effects']], len(cue['effects'][0]['settings']['shapes']), panel.pile.sections[0].is_expanded()),
      ([builtin.SHAPES], 1, True))
app.processEvents()
editor = panel.pile.findChild(video_layer_shapes.ShapesEditor)
check('its editor: one line, the shape selected', (len(editor.lines), editor.selected), (1, 0))
check('the open editor is the one the preview edits', video_layer_shapes.editing(cue) is editor, True)
editor.add()
check('a shape added: kept, selected, a little lower and to the right',
      (len(cue['effects'][0]['settings']['shapes']), editor.selected,
       cue['effects'][0]['settings']['shapes'][1]['x'] > cue['effects'][0]['settings']['shapes'][0]['x']), (2, 1, True))
kind = editor.lines[0]['kind']
kind.setCurrentIndex(kind.findData(builtin.ELLIPSE))
kind.activated.emit(kind.currentIndex())
check('its kind changed: kept, that one selected', (cue['effects'][0]['settings']['shapes'][0]['kind'], editor.selected),
      (builtin.ELLIPSE, 0))
editor.lines[1]['softness'].setValue(12)
check('its softness', cue['effects'][0]['settings']['shapes'][1]['softness'], 12.0)
history.history_undo()
cue = session.SUBTITLE.segments[0]
check('one undo takes it back', cue['effects'][0]['settings']['shapes'][1]['softness'], 0.0)
session.SUBTITLE.selected = cue
panel.layer = lambda: cue
panel.refresh()
app.processEvents()
editor = video_layer_shapes.editing(cue)
editor.remove(0)
check('a shape removed', [shape['kind'] for shape in cue['effects'][0]['settings']['shapes']], [builtin.RECT])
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
    return cue['effects'][0]['settings']['shapes']


first = dict(stored()[0])
box = video_layer_region.to_rect(first, region.video)
check('hovering the shape: it moves', (mouse(QEvent.MouseMove, box.center().x(), box.center().y()),
                                       viewport.cursor().shape()), (True, Qt.SizeAllCursor))
mouse(QEvent.MouseButtonPress, box.center().x(), box.center().y())
mouse(QEvent.MouseMove, box.center().x() + 10, box.center().y())
check('dragged: shown on the preview, not kept yet',
      (round(builtin.live_settings(cue)[0][1]['shapes'][0]['x'], 2), stored()[0]['x']),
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
panel.close()

print()
print('FAILED:' if fails else 'ALL PASS', fails if fails else '')
sys.exit(1 if fails else 0)
