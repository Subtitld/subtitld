"""Paths, gradients, filters and masks as values (modules/theme_path.py,
theme_effects.py), and as they are written in a theme file and moved
(theme_drawing.py, theme_motion.py).

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import math, os, sys, tempfile
from pathlib import Path
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from subtitld.modules import theme_design, theme_drawing, theme_effects as fx, theme_motion, theme_path as tp, themes

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}'[:220] + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def near(name, got, want, by=0.11):
    ok = len(got) == len(want) and all(abs(a - b) <= by for a, b in zip(got, want))
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {[round(v, 2) for v in got]}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


print('Paths')
for d, want in (('M 0 0 L 10 0 L 10 10 Z', 'M 0 0 L 10 0 L 10 10 Z'), ('m5,5h10v10H5z', 'M 5 5 L 15 5 L 15 15 L 5 15 Z'),
                ('M0 0 10 10 20 0', 'M 0 0 L 10 10 L 20 0'), ('M0 0c10-10 20-10 30 0s20 10 30 0', 'M 0 0 C 10 -10 20 -10 30 0 C 40 10 50 10 60 0'),
                ('M0 0Q15 30 30 0T60 0', 'M 0 0 C 10 20 20 20 30 0 C 40 -20 50 -20 60 0'),
                ('M0 0 L10 0 L10 10 L0 0 Z', 'M 0 0 L 10 0 L 10 10 Z')):
    check(d, tp.text(tp.parse(d)), want)
for d in ('', None, 'L 1 1', 'M 0 0 L 1', 'M 0 0 L 9 9 M 5 5 L 6 6', 'M 0 0 Z L 1 1', 'M 0 0 X', '3 4', 'M 0 0 Z 4'):
    check(f'not read: {d!r}', tp.parse(d), None)
arc = tp.parse('M 0 0 A 50 50 0 0 1 100 0')
near('an arc goes over the top', tp.bounds(arc), (0, -50, 100, 0))
near('a flat arc of the other side', tp.bounds(tp.parse('M 0 0 A 50 50 0 0 0 100 0')), (0, 0, 100, 50))
round_ = tp.ellipse(100, 60)
near('an ellipse fills its box', tp.bounds(round_), (0, 0, 100, 60))
more, at = tp.with_point(round_, 0, 0.3)
check('a point more', (len(more.nodes), at), (5, 1))
near('draws the same', tp.nearest(more, tp._point(tp.lines(round_)[0], 0.7))[:1], (0,), 0.02)
check('goes round the end', tp.with_point(round_, 3, 0.5)[1], 4)
check('corner of a curve', tp.turned(round_, 1).nodes[1], tp.Node((100, 30)))
check('and a curve of a corner', tp.turned(tp.turned(round_, 1), 1).nodes[1].smooth, True)
check('the first of an open one has one handle', tp.turned(tp.parse('M 0 0 L 9 9 L 20 0'), 0).nodes[0].before, None)
moved = tp.handle_moved(round_, 1, 'after', (120, 60))
check('a smooth point stays smooth', moved.nodes[1].smooth, True)
check('unless alone', tp.handle_moved(round_, 1, 'after', (120, 60), True).nodes[1].smooth, False)
check('two points are the least', len(tp.without_point(tp.parse('M 0 0 L 9 9'), 0).nodes), 2)
check('css and back', tp.of_css(tp.css(round_)) is not None, True)
near('sets off at', [tp.start_angle(tp.parse('M 0 0 C 0 0 10 10 20 0'))], [45])
near('a star fills its box', tp.bounds(tp.star(200, 100)), (0, 0, 200, 100))

print('Gradients')
for css in ('linear-gradient(90deg, #ff0000 0%, #0000ff 100%)', 'linear-gradient(33.5deg, var(--a) 0%, rgba(1, 2, 3, 0.5) 40%, #ffffff 100%)',
            'radial-gradient(#ffffff 0%, #000000 80%)'):
    check(css[:40], fx.css_gradient(fx.gradient(css)), css)
check('sides and no places', fx.gradient('linear-gradient(to left, red, lime, blue)').stops, (('red', 0.0), ('lime', 0.5), ('blue', 1.0)))
check('as the page has it', fx.gradient('radial-gradient(rgb(1, 2, 3) 0%, rgb(4, 5, 6) 100%)').kind, 'radial')
for css in ('none', 'conic-gradient(red, blue)', 'linear-gradient(red, blue), linear-gradient(red, blue)', 'linear-gradient(red 0%, 20%, blue)',
            'radial-gradient(circle 20px, red, blue)', 'repeating-linear-gradient(red, blue)', 'url(#a)'):
    check(f'not read: {css[:40]}', fx.gradient(css), None)
half = fx.gradient('linear-gradient(90deg, #000000 0%, #ffffff 100%)')
check('the colour between', fx.color_at(half, 0.5), '#ff808080')
for angle in (0, 45, 90, 200, 315):
    back = fx.of_svg(theme_design.Design('<body><svg>' + fx.svg_gradient(fx.replace(half, angle=float(angle)), 'a') + '</svg></body>').elements[2])
    near(f'a drawing\'s, {angle} degrees', [back.angle], [angle], 0.2)

print('Filters')
check('read', fx.filters('blur(4px) brightness(120%) drop-shadow(rgb(255, 0, 0) 1px 2px 3px)'),
      [('blur', 4.0), ('brightness', 1.2), ('drop-shadow', ((1.0, 2.0, 3.0), '#ffff0000'))])
check('none', (fx.filters('none'), fx.css_filters([])), ([], 'none'))
for css in ('url(#a)', 'blur(1em)', 'blur(2px) url(#a)', 'blur(1px) blur(2px)', 'opacity(0.5)', 'drop-shadow(1em 1px red)'):
    check(f'not read: {css}', fx.filters(css), None)
check('made even', fx.even(['brightness(0.8)', 'blur(20px)', 'none']),
      ['brightness(0.8) blur(0px)', 'brightness(1) blur(20px)', 'brightness(1) blur(0px)'])
check('between two', theme_motion.between('filter', 'none', 'blur(20px)', 0.5), 'blur(10px)')

print('Masks')
for one in (fx.Mask('ellipse', fx.shape('ellipse', 300, 200, 10), 300, 200, 10), fx.Mask('star', fx.shape('star', 80, 80), 80, 80, out=True),
            fx.Mask('drawn', tp.parse('M 0 0 L 9 0 L 9 9 Z'), 10, 10), fx.Mask('left', soft=0.4)):
    css = fx.css_mask(one)
    back = fx.mask(css)
    check(f'{one.kind} and back', (back.kind, back.soft, back.out, back.width, back.path and tp.text(back.path)),
          (one.kind, one.soft, one.out, one.width, one.path and tp.text(one.path)))
    check('no markup a theme may not have', '<' in css, False)
check('not one of these', (fx.mask('url(#m)'), fx.mask('linear-gradient(red, blue)'), fx.mask('none')), (None, None, None))

print('In a file')
START = (Path(themes.__file__).parents[1] / 'themes' / 'starter.title').read_text(encoding='utf-8')


def ok(design):
    themes.parse(design.text)
    return design


def boxed(design, n, x, y, w, h, m=(1, 0, 0, 1)):
    home = {'c': [x + w / 2, y + h / 2], 'w': w, 'h': h, 'm': list(m), 'p': [1, 0, 0, 1], 'shown': True}
    return {n: {'base': {'position': 'absolute', 'translate': design.declared(n, 'translate') or 'none'}, 'n': n, 'parent': -1,
                'home': home, 'at': dict(home), 'held': []}}


whole = theme_design.Design(START)
whole.cover_picture(True, {}, (1920, 1080))
n = theme_drawing.add(whole, tp.parse('M 100 200 C 200 100 300 300 400 200'), 'Drawing', -1, {})
ok(whole)
check('a drawing is a layer', whole.layer(n).kind, 'drawing')
check('that the pen can change', theme_drawing.path_number(whole, n) > n, True)
near('where it was drawn', [theme_design.as_px(whole.declared(n, name)) for name in ('left', 'top', 'width')], [100, 171.1, 300])
check('a line has no surface', whole.declared(n, 'fill'), 'none')
was = whole.text
boxes = boxed(whole, n, 100, 171.1, 300, 57.7)
drawn = theme_drawing.path(whole, n)
whole.apply(theme_drawing.redrawn(whole, n, boxes, drawn))
near('the same points: the same place', [theme_design.as_px(whole.declared(n, name)) for name in ('left', 'top', 'width', 'height')],
     [100, 171.1, 300, 57.7], 0.21)
whole.apply(theme_drawing.redrawn(whole, n, boxes, tp.point_moved(theme_drawing.path(whole, n), 0, (-50, 28.9))))
near('a point further left', [theme_design.as_px(whole.declared(n, name)) for name in ('left', 'width')], [50, 350], 0.3)
quarter = theme_design.Design(was)
boxes = boxed(quarter, n, 100, 100, 200, 200, (0, 1, -1, 0))
square = tp.parse('M 0 0 L 200 0 L 200 200 L 0 200 Z')
quarter.apply(theme_drawing.redrawn(quarter, n, boxes, tp.point_moved(tp.point_moved(square, 1, (300, 0)), 2, (300, 200))))
# Turned a quarter: wider in itself is longer down the picture, its middle 50 px lower: left 50 less, top 50 more.
near('turned, what was drawn stays put', [theme_design.as_px(quarter.declared(n, name)) for name in ('left', 'top', 'width', 'height')],
     [50, 221.1, 300, 200], 0.2)
more = theme_drawing.followed(whole, [(n, 'width', '700px')], boxed(whole, n, 50, 171, 350, 57.7))
near('a bigger box has bigger points', tp.bounds(tp.of_css(more[-1][2]))[2:], (700, 57.7), 0.3)

for kind in (theme_design.DRAWING,):
    theme_drawing.set_gradient(whole, n, kind, half)
    ok(whole)
    check('a drawing\'s gradient', theme_drawing.gradient(whole, n, kind), half)
    copy = whole.duplicate(n)
    ok(whole)
    check('a copy\'s is its own', whole.declared(copy, 'fill') != whole.declared(n, 'fill') and theme_drawing.gradient(whole, copy, kind), half)
    whole.remove(copy)
    theme_drawing.set_gradient(whole, n, kind, None)
    check('and gone', (theme_drawing.gradient(whole, n, kind), 'defs' in whole.text, whole.declared(n, 'fill')), (None, False, '#000000'))

title = theme_design.Design(START)
name = next(layer.n for layer in title.layers() if layer.slot == 'main')
title.ensure_id(name)
before = title.text
theme_drawing.set_gradient(title, name, 'letters', half)
ok(title)
check('letters', theme_drawing.gradient(title, name, 'letters'), half)
theme_drawing.set_gradient(title, name, 'letters', fx.replace(half, angle=10.0))
check('once in the file', title.text.count('background-clip'), 1)
theme_drawing.set_gradient(title, name, 'letters', None)
check('gone without a trace', title.text == before, True)

theme_drawing.set_mask(title, name, fx.Mask('ellipse', fx.shape('ellipse', 300, 200), 300, 200))
ok(title)
check('a mask', fx.mask(title.declared(name, 'mask-image')).kind, 'ellipse')
theme_drawing.set_mask(title, name, None)
check('gone', 'mask' in title.text, False)

print('What moves')
title = theme_design.Design(START)
motion = theme_motion.Motion(title)
n = name
motion.apply([(n, 'filter', 'brightness(0.8)')])
made = motion.preset(n, 'in', 'blur')
ok(title)
check('out of a blur, as bright as it is', motion.track(made[0].id).keys[0].values, {'filter': 'brightness(0.8) blur(24px)'})
track = motion.track(made[0].id)
check('half of it', motion.value_at(track, 'filter', track.begin + track.length / 2, {'filter': 'brightness(0.8)'}).startswith('brightness(0.8) blur('), True)
motion.apply([(n, 'filter', 'brightness(0.8) saturate(2)')])
check('one more of its own: the keys have it too', motion.track(made[0].id).keys[0].values['filter'], 'brightness(0.8) saturate(2) blur(24px)')
motion.preset(n, 'in', '')
made = motion.preset(n, 'in', 'along')
ok(title)
check('along a path: it is given one', theme_drawing.way_of(title, n) is not None, True)
check('it comes from its end', (made[0].names, motion.track(made[0].id).keys[0].values), (('offset-distance',), {'offset-distance': '100%'}))
check('to where it is', theme_drawing.way_of(title, n).nodes[0].at, (0, 0))
made = motion.preset(n, 'out', 'along')
check('and leaves by it', motion.track(made[0].id).keys[-1].values, {'offset-distance': '100%'})
made = motion.preset(n, 'mid', 'along')
ok(title)
check('there and back while it is shown', motion.track(made[0].id).kind, 'loop')
box = boxed(title, n, 0, 0, 200, 100)[n]
title.apply([(n, 'width', '200px'), (n, 'height', '100px')])
title.apply(theme_drawing.way_changes(title, n, box, theme_drawing.way_of(title, n), True))
check('one that turns goes by its middle', (theme_drawing.way_of(title, n).nodes[0].at, theme_drawing.turns(title, n)), ((100, 50), True))
follow = theme_drawing.followed(title, [(n, 'width', '300px')], {n: box})
check('and by its new middle when it grows', tp.of_css(follow[-1][2]).nodes[0].at, (150, 50))
n = theme_drawing.add(whole, square, 'Square', -1, {})
motion = theme_motion.Motion(whole)
made = motion.preset(n, 'in', 'draw')
ok(whole)
check('a line drawn on, then its surface', [t.names for t in made], [('stroke-dashoffset',), ('fill-opacity',)])
line = theme_drawing.add(whole, tp.parse('M 0 0 L 50 50'), 'Line', -1, {})
check('a line has none', [t.names for t in theme_motion.Motion(whole).preset(line, 'in', 'draw')], [('stroke-dashoffset',)])
check('and is undrawn again', theme_motion.Motion(whole).preset(line, 'out', 'draw')[0].keys[-1].values, {'stroke-dashoffset': '1'})
ok(whole)

print('ALL PASS' if not fails else f'{len(fails)} FAILED: {fails}')
sys.stdout.flush()
os._exit(1 if fails else 0)
