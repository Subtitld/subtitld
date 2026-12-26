"""The video engine's own effects on the frame (VIDEO_ENGINE_PLAN.md): the
library's blur, pixelate, soft edges and its blend faded and through a
selection, each against the same thing worked out here another way.

- `soften`: the three box blurs modules.video_layer_masks.soften does with
  numpy, value for value (a level at most between them); a selection that
  touches the picture's edge; one that is the whole picture; none at all.
- `bounds`: where a selection is.
- `blur`: against a true Gaussian of the same reach worked out with numpy
  (near it, as three box blurs are); a flat picture stays flat whatever
  the reach; what is outside the rectangle is never written; through a
  selection, the picture shows as much of the blur as the selection lets;
  `amount` fades it; a wide blur, worked out on the picture made smaller,
  is near the Gaussian too, and does not crawl when its rectangle moves.
- `pixelate`: each square the mean of what it covers, counted from the
  picture's corner.
- `blend`: faded and through a selection, against Qt's own painting.
- `place`: a selection moved, sized and turned onto a picture, against the
  same worked out with numpy; the path for one that is not turned against
  the one for any; nothing written past the picture; places that cannot be.
- a mask that is carried (modules.video_layer_masks.Matte) and a layer's
  own region (the preview's painter): drawn and softened once, laid by the
  library at each frame's place, against Qt's drawing of the same.

Skipped without the library (packaging/video-engine/build.sh).

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import ctypes, os, sys, tempfile, time
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import numpy
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import video_layer_masks
from subtitld.modules.video_engine import library

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def most(name, got, limit):
    ok = got <= limit
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want at most {limit!r})'))
    if not ok:
        fails.append(name)


if library.load() is None or not library.on_frame():
    print(f'SKIP: no video engine library with the frame\'s effects here ({library.error()})')
    sys.exit(0)

rng = numpy.random.default_rng(7)


def buffer(array):
    """A numpy array's bytes as the library takes them (shared, writable)."""
    return (ctypes.c_ubyte * array.nbytes).from_buffer(array)


def grey_image(array):
    """A selection (2D uint8) as an Alpha8 QImage of its own."""
    height, width = array.shape
    image = QImage(width, height, QImage.Format_Alpha8)
    image.fill(0)
    line = image.bytesPerLine()
    view = numpy.frombuffer(image.bits(), numpy.uint8, count=line * height).reshape(height, line)
    view[:, :width] = array
    return image


def as_array(image):
    height, width, line = image.height(), image.width(), image.bytesPerLine()
    return numpy.frombuffer(image.constBits(), numpy.uint8, count=line * height).reshape(height, line)[:, :width].copy()


def gauss(picture, sigma):
    """A true Gaussian of `sigma` of a float picture (h, w[, c]), edges held."""
    reach = max(1, int(sigma * 4 + 1))
    kernel = numpy.exp(-0.5 * (numpy.arange(-reach, reach + 1) / sigma) ** 2)
    kernel /= kernel.sum()
    out = picture.astype(numpy.float64)
    for axis in (0, 1):
        pad = [(0, 0)] * out.ndim
        pad[axis] = (reach, reach)
        padded = numpy.pad(out, pad, mode='edge')
        out = sum(weight * numpy.take(padded, range(shift, shift + out.shape[axis]), axis=axis)
                  for shift, weight in enumerate(kernel))
    return out


def frame(width, height, kind='noise'):
    """An opaque BGRA frame (h, w, 4) uint8."""
    picture = numpy.zeros((height, width, 4), numpy.uint8)
    if kind == 'noise':
        picture[:, :, :3] = rng.integers(0, 256, (height, width, 3), dtype=numpy.uint8)
    elif kind == 'smooth':
        ys, xs = numpy.mgrid[0:height, 0:width]
        picture[:, :, 0] = (127 + 120 * numpy.sin(xs / 9.0)).astype(numpy.uint8)
        picture[:, :, 1] = (127 + 120 * numpy.cos(ys / 7.0)).astype(numpy.uint8)
        picture[:, :, 2] = ((xs * 3 + ys * 5) % 256).astype(numpy.uint8)
    elif kind == 'edges':
        picture[:, :, :3] = 20
        picture[height // 3:2 * height // 3, width // 4:3 * width // 4, :3] = 230
        picture[:, width // 2:width // 2 + 3, :3] = (0, 255, 0)
    picture[:, :, 3] = 255
    return numpy.ascontiguousarray(picture)


# --------------------------------------------------------------------------- #
print("soften: the three box blurs numpy does, value for value")
for name, width, height, side, draw in (
        ('a box in the middle', 201, 123, 6, lambda a: a.__setitem__((slice(40, 80), slice(60, 140)), 255)),
        ('a selection at the edge', 160, 90, 9, lambda a: a.__setitem__((slice(0, 30), slice(120, 160)), 255)),
        ('the whole picture but a hole', 97, 65, 4, lambda a: (a.fill(255), a.__setitem__((slice(20, 40), slice(30, 60)), 0))),
        ('grey levels', 140, 100, 3, lambda a: a.__setitem__((slice(10, 90), slice(10, 130)),
                                                          rng.integers(0, 256, (80, 120), dtype=numpy.uint8))),
        ('a wide reach', 320, 180, 40, lambda a: a.__setitem__((slice(60, 120), slice(100, 220)), 255))):
    selection = numpy.zeros((height, width), numpy.uint8)
    draw(selection)
    # numpy's own, as modules.video_layer_masks has it (radius 0.8 times of which is the side).
    values = selection.astype(numpy.float32)
    for axis in (0, 1, 0, 1, 0, 1):
        values = video_layer_masks._box(values, side, axis)
    want = numpy.clip(numpy.rint(values), 0, 255).astype(numpy.uint8)
    got = selection.copy()
    check(f'{name}: softened', library.soften(buffer(got), width, height, width, (side, side, side)), True)
    most(f'{name}: levels between the library and numpy at most', int(numpy.abs(got.astype(int) - want.astype(int)).max()), 1)

empty = numpy.zeros((40, 60), numpy.uint8)
check('nothing selected: softened to nothing', library.soften(buffer(empty), 60, 40, 60, (5, 5, 5)) and int(empty.max()), 0)
padded = numpy.zeros((50, 64), numpy.uint8)        # 61 wide, 64 a row: the bytes past a row's end are not its
padded[10:30, 20:40] = 255
padded[:, 61:] = 7
library.soften(buffer(padded), 61, 50, 64, (3, 3, 3))
check('the bytes past a row\'s end are left as they were', bool((padded[:, 61:] == 7).all()), True)

print("the selection's edge as the masks draw it: the library's when it is here")
image = grey_image(numpy.pad(numpy.full((40, 60), 255, numpy.uint8), ((30, 30), (50, 50))))
soft = video_layer_masks.soften(image, 10.0)
values = as_array(image).astype(numpy.float32)
for axis in (0, 1, 0, 1, 0, 1):
    values = video_layer_masks._box(values, 8, axis)
most('masks.soften against numpy, a level at most', int(numpy.abs(as_array(soft).astype(int)
                                                                 - numpy.rint(values).astype(int)).max()), 1)
check('it is a picture of its own (the one given is as it was)', int(as_array(image)[35, 55]), 255)
check('and of the same kind', soft.format(), QImage.Format_Alpha8)

# --------------------------------------------------------------------------- #
print("soften_by: a Gaussian of the selection")
for sigma in (1.5, 2.4, 6.0, 20.0):
    selection = numpy.zeros((200, 260), numpy.uint8)
    selection[70:130, 80:180] = 255
    selection[90:110, 100:130] = 120
    want = gauss(selection, sigma)
    got = selection.copy()
    check(f'sigma {sigma}: softened', library.soften_by(buffer(got), 260, 200, 260, sigma), True)
    most(f'sigma {sigma}: levels from the Gaussian at worst', round(float(numpy.abs(got.astype(float) - want).max()), 1), 4.0)
for sigma in (0.5, 0.8, 1.0, 3.0, 9.0):
    # A square of light spreads as far as a Gaussian of that reach does (its variance, in both ways).
    selection = numpy.zeros((161, 161), numpy.uint8)
    selection[78:83, 78:83] = 255
    got = selection.copy()
    library.soften_by(buffer(got), 161, 161, 161, sigma)
    values = got.astype(float)
    ys, xs = numpy.mgrid[0:161, 0:161]
    spread = ((values * (xs - 80) ** 2).sum() / values.sum() + (values * (ys - 80) ** 2).sum() / values.sum()) / 2
    most(f'sigma {sigma}: how far it spreads, off by (in pixels)', round(abs((spread - 2.0) ** 0.5 - sigma), 2),
         0.12 if sigma < 4 else 0.3)
    most(f'sigma {sigma}: light lost or gained, in a thousand', round(abs(values.sum() / selection.sum() - 1) * 1000, 1), 20.0)
got = numpy.full((30, 40), 200, numpy.uint8)
library.soften_by(buffer(got), 40, 30, 40, 5.0)
check('a flat selection stays flat', bool((got == 200).all()), True)

print("bounds: where a selection is")
selection = numpy.zeros((90, 160), numpy.uint8)
check('nothing', library.bounds(buffer(selection), 160, 90, 160), None)
selection[12, 150] = 1
selection[70, 3] = 200
check('two pixels far apart', library.bounds(buffer(selection), 160, 90, 160), (3, 12, 148, 59))
selection[:] = 255
check('all of it', library.bounds(buffer(selection), 160, 90, 160), (0, 0, 160, 90))

# --------------------------------------------------------------------------- #
print("blur: near a true Gaussian of the same reach")
for sigma in (1.0, 1.6, 2.5, 3.5, 5.0, 7.3, 12.0, 30.0):
    for kind in ('smooth', 'edges'):
        width, height = 240, 136
        picture = frame(width, height, kind)
        want = gauss(picture[:, :, :3], sigma)
        got = picture.copy()
        check(f'sigma {sigma}, {kind}: done', library.blur(buffer(got), width, height, width * 4, (0, 0, width, height),
                                                          library.BLUR, sigma), True)
        difference = numpy.abs(got[:, :, :3].astype(float) - want)
        # Three box blurs are a Gaussian within a few levels, at the picture's edges too; a wide
        # one, worked out on the picture made smaller, as well.
        most(f'sigma {sigma}, {kind}: mean levels from the Gaussian', round(float(difference.mean()), 2), 2.0)
        most(f'sigma {sigma}, {kind}: at worst', round(float(difference.max()), 1), 6.0)
        check(f'sigma {sigma}, {kind}: still opaque', bool((got[:, :, 3] == 255).all()), True)

print("blur: a large rectangle, worked out a step smaller, is still near it")
for sigma in (2.5, 5.0, 9.0, 20.0):
    width, height = 520, 340
    picture = frame(width, height, 'edges')
    want = gauss(picture[:, :, :3], sigma)
    got = picture.copy()
    library.blur(buffer(got), width, height, width * 4, (0, 0, width, height), library.BLUR, sigma)
    difference = numpy.abs(got[:, :, :3].astype(float) - want)
    most(f'sigma {sigma}: mean levels from the Gaussian', round(float(difference.mean()), 2), 1.0)
    most(f'sigma {sigma}: at worst', round(float(difference.max()), 1), 12.0)

print("blur: a flat picture stays flat, and nothing outside its rectangle is written")
for sigma in (0.6, 3.0, 9.0, 60.0):
    picture = numpy.zeros((70, 110, 4), numpy.uint8)
    picture[:, :, :3] = (37, 141, 222)
    picture[:, :, 3] = 255
    got = picture.copy()
    library.blur(buffer(got), 110, 70, 440, (0, 0, 110, 70), library.BLUR, sigma)
    check(f'sigma {sigma}: flat', bool((got == picture).all()), True)
picture = frame(200, 120)
got = picture.copy()
library.blur(buffer(got), 200, 120, 800, (50, 30, 60, 40), library.BLUR, 6.0)
outside = numpy.ones((120, 200), bool)
outside[30:70, 50:110] = False
check('outside the rectangle: as it was', bool((got[outside] == picture[outside]).all()), True)
check('inside it: blurred', bool((got[30:70, 50:110, :3] != picture[30:70, 50:110, :3]).any()), True)
# The blur inside reads what is around it: the same as blurring it all and cutting the rectangle out.
whole = picture.copy()
library.blur(buffer(whole), 200, 120, 800, (0, 0, 200, 120), library.BLUR, 6.0)
most('the rectangle alone against the whole picture blurred, levels',
     int(numpy.abs(got[30:70, 50:110, :3].astype(int) - whole[30:70, 50:110, :3].astype(int)).max()), 0)
for rect in ((-20, -10, 60, 50), (170, 100, 80, 60), (0, 0, 0, 10), (300, 300, 10, 10)):
    got = picture.copy()
    check(f'a rectangle partly or wholly outside {rect}: no harm', library.blur(
        buffer(got), 200, 120, 800, rect, library.BLUR, 4.0), True)

print("blur: through a selection, and faded")
picture = frame(180, 100, 'edges')
blurred = picture.copy()
library.blur(buffer(blurred), 180, 100, 720, (0, 0, 180, 100), library.BLUR, 5.0)
selection = numpy.zeros((100, 180), numpy.uint8)
selection[20:80, 30:150] = 255
selection[20:80, 90:150] = 128
got = picture.copy()
library.blur(buffer(got), 180, 100, 720, (0, 0, 180, 100), library.BLUR, 5.0, mask=buffer(selection), mask_stride=180)
check('where nothing is selected: the picture', bool((got[selection == 0] == picture[selection == 0]).all()), True)
most('where all is: the blur, levels', int(numpy.abs(got[selection == 255][:, :3].astype(int)
                                                     - blurred[selection == 255][:, :3].astype(int)).max()), 1)
half = (picture[:, :, :3].astype(float) + blurred[:, :, :3].astype(float)) / 2
most('where half is: half of each, levels',
     float(numpy.abs(got[:, :, :3].astype(float) - half)[selection == 128].max()), 2.0)
got = picture.copy()
library.blur(buffer(got), 180, 100, 720, (0, 0, 180, 100), library.BLUR, 5.0, amount=0.25)
most('a quarter of it: a quarter of the way, levels',
     float(numpy.abs(got[:, :, :3].astype(float) - (picture[:, :, :3] * 0.75 + blurred[:, :, :3] * 0.25)).max()), 2.0)
got = picture.copy()
library.blur(buffer(got), 180, 100, 720, (0, 0, 180, 100), library.BLUR, 5.0, amount=0.0)
check('none of it: the picture', bool((got == picture).all()), True)

print("blur: a wide one does not crawl as its rectangle moves")
picture = frame(260, 150, 'edges')
whole = picture.copy()
library.blur(buffer(whole), 260, 150, 1040, (0, 0, 260, 150), library.BLUR, 9.0)
worst = 0
for dx in range(0, 9):
    got = picture.copy()
    library.blur(buffer(got), 260, 150, 1040, (40 + dx, 30 + dx, 90, 60), library.BLUR, 9.0)
    worst = max(worst, int(numpy.abs(got[30 + dx:90 + dx, 40 + dx:130 + dx, :3].astype(int)
                                     - whole[30 + dx:90 + dx, 40 + dx:130 + dx, :3].astype(int)).max()))
most('the same pixels whatever the rectangle, levels', worst, 0)

# --------------------------------------------------------------------------- #
print("pixelate: each square the mean of what it covers, counted from the corner")
picture = frame(100, 64)
got = picture.copy()
check('done', library.blur(buffer(got), 100, 64, 400, (0, 0, 100, 64), library.PIXELATE, 8), True)
want = picture.copy()
for top in range(0, 64, 8):
    for left in range(0, 100, 8):
        block = picture[top:top + 8, left:left + 8, :3].reshape(-1, 3).astype(float)
        want[top:top + 8, left:left + 8, :3] = numpy.floor(block.mean(axis=0) + 0.5).astype(numpy.uint8)
most('against the means, levels', int(numpy.abs(got[:, :, :3].astype(int) - want[:, :, :3].astype(int)).max()), 0)
got = picture.copy()
library.blur(buffer(got), 100, 64, 400, (13, 9, 30, 20), library.PIXELATE, 8)
check('a rectangle that cuts squares: the same squares inside it',
      bool((got[9:29, 13:43] == want[9:29, 13:43]).all()), True)
outside = numpy.ones((64, 100), bool)
outside[9:29, 13:43] = False
check('and the picture outside it', bool((got[outside] == picture[outside]).all()), True)
selection = numpy.zeros((64, 100), numpy.uint8)
selection[16:40, 24:56] = 255
got = picture.copy()
library.blur(buffer(got), 100, 64, 400, (0, 0, 100, 64), library.PIXELATE, 8, mask=buffer(selection), mask_stride=100)
check('through a selection: squares where it is', bool((got[16:40, 24:56] == want[16:40, 24:56]).all()), True)
check('the picture where it is not', bool((got[selection == 0] == picture[selection == 0]).all()), True)
got = picture.copy()
library.blur(buffer(got), 100, 64, 400, (0, 0, 100, 64), library.PIXELATE, 1.2)
check('squares are two pixels at least', bool((got[0:2, 0:2, 0] == got[0, 0, 0]).all()), True)

# --------------------------------------------------------------------------- #
print("blend: faded and through a selection, against Qt's own painting")


def qt_blend(under, over, rect, amount=1.0, selection=None):
    """`over` laid on `under` in `rect` as Qt paints it, `amount` of it, through `selection`."""
    width, height = under.width(), under.height()
    layer = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
    layer.fill(0)
    painter = QPainter(layer)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    painter.drawImage(rect, over)
    if selection is not None:
        painter.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        painter.drawImage(0, 0, selection)
    painter.end()
    out = under.copy()
    painter = QPainter(out)
    painter.setOpacity(amount)
    painter.drawImage(0, 0, layer)
    painter.end()
    return out


def bgra(image):
    height, width, line = image.height(), image.width(), image.bytesPerLine()
    return numpy.frombuffer(image.constBits(), numpy.uint8, count=line * height).reshape(height, line // 4, 4)[:, :width].copy()


under = QImage(160, 90, QImage.Format_RGB32)
under.fill(QColor(30, 90, 160))
painter = QPainter(under)
painter.fillRect(40, 20, 60, 40, QColor(200, 210, 40))
painter.end()
over = QImage(64, 36, QImage.Format_ARGB32_Premultiplied)
over.fill(0)
painter = QPainter(over)
painter.fillRect(4, 4, 56, 28, QColor(250, 40, 60, 255))
painter.fillRect(20, 10, 24, 16, QColor(20, 240, 80, 128))
painter.end()
selection = numpy.zeros((90, 160), numpy.uint8)
selection[10:70, 20:120] = 255
selection[10:70, 80:120] = 100
selection_image = grey_image(selection)
plain = bytes(selection_image.constBits())
for name, rect, amount, masked in (('unscaled, faded', QRectF(30, 20, 64, 36), 0.5, False),
                                   ('unscaled, through a selection', QRectF(30, 20, 64, 36), 1.0, True),
                                   ('stretched, faded, through a selection', QRectF(10, 5, 128, 72), 0.3, True),
                                   ('stretched, whole', QRectF(10, 5, 128, 72), 1.0, False),
                                   ('none of it', QRectF(10, 5, 128, 72), 0.0, False)):
    want = bgra(qt_blend(under, over, rect, amount, selection_image if masked else None))
    got = under.copy()
    library.blend(library.pixels(got), 160, 90, got.bytesPerLine(), library.pixels(over), 64, 36, over.bytesPerLine(),
                  rect.x(), rect.y(), rect.width(), rect.height(), amount=amount,
                  mask=library.pixels(selection_image) if masked else None, mask_stride=selection_image.bytesPerLine())
    most(f'{name}: levels from Qt', int(numpy.abs(bgra(got)[:, :, :3].astype(int) - want[:, :, :3].astype(int)).max()), 3)
check('the selection is as it was', bytes(selection_image.constBits()) == plain, True)

# --------------------------------------------------------------------------- #
print("place: a selection carried where it is laid, against the same worked out with numpy")


def carried_by_numpy(selection, matrix, width, height):
    """A selection laid on a `width` x `height` picture as `library.place`
    says: each pixel between the four of the selection nearest the place
    `matrix` takes its middle to, nothing past its edges."""
    rows, columns = selection.shape
    ys, xs = numpy.mgrid[0:height, 0:width]
    u = matrix[0] * (xs + 0.5) + matrix[2] * (ys + 0.5) + matrix[4] - 0.5
    v = matrix[1] * (xs + 0.5) + matrix[3] * (ys + 0.5) + matrix[5] - 0.5
    inside = (u > -1) & (u < columns) & (v > -1) & (v < rows)
    u, v = numpy.clip(u, -1, columns), numpy.clip(v, -1, rows)
    left, top = numpy.floor(u).astype(int), numpy.floor(v).astype(int)
    fu, fv = u - left, v - top
    room = numpy.zeros((rows + 3, columns + 3))
    room[1:rows + 1, 1:columns + 1] = selection
    value = (room[top + 1, left + 1] * (1 - fu) + room[top + 1, left + 2] * fu) * (1 - fv) \
        + (room[top + 2, left + 1] * (1 - fu) + room[top + 2, left + 2] * fu) * fv
    return numpy.where(inside, value, 0.0)


def place(selection, matrix, width, height, rect=None, amount=1.0, invert=False, stride=None):
    """(the picture `library.place` makes, where it says it is anything)."""
    stride = stride or width
    out = numpy.full((height, stride), 77, numpy.uint8)
    where = library.place(buffer(selection), selection.shape[1], selection.shape[0], selection.shape[1], buffer(out),
                          width, height, stride, matrix, rect or (0, 0, width, height), amount, invert)
    return out, where


def where_it_is(picture):
    rows, columns = numpy.nonzero(picture)
    if not len(rows):
        return None
    return int(columns.min()), int(rows.min()), int(columns.max() - columns.min() + 1), int(rows.max() - rows.min() + 1)


noise = rng.integers(0, 256, (90, 140), dtype=numpy.uint8)
block = numpy.zeros((90, 140), numpy.uint8)
block[20:60, 30:100] = 255
got, where = place(noise, (1, 0, 0, 1, 0, 0), 140, 90)
check('where it was made: the selection itself', (bool((got == noise).all()), where), (True, where_it_is(noise)))
got, where = place(block, (1, 0, 0, 1, -17, 9), 140, 90)
check('moved by whole pixels: pixel for pixel', (bool((got[11:69, 47:117] == block[20:78, 30:100]).all()), where),
      (True, (47, 11, 70, 40)))
got, where = place(block, (1, 0, 0, 1, -0.5, 0), 140, 90)
check('moved by half a pixel: half of it at each edge', ([int(value) for value in got[30, 29:32]],
                                                         [int(value) for value in got[30, 99:102]], where),
      ([0, 128, 255], [255, 128, 0], (30, 20, 71, 40)))
turn = numpy.radians(28.0)
cos, sin = float(numpy.cos(turn)), float(numpy.sin(turn))
for label, matrix, size in (
        ('moved by parts of a pixel', (1, 0, 0, 1, -10.3, 7.6), (140, 90)),
        ('made larger', (0.31, 0, 0, 0.42, 5.5, 2.25), (300, 200)),
        ('made smaller', (1.7, 0, 0, 2.2, -20, -30), (140, 90)),
        ('turned over', (-1, 0, 0, 1, 140, 0), (140, 90)),
        ('turned', (cos, -sin, sin, cos, 70 - cos * 70 - sin * 45, 45 + sin * 70 - cos * 45), (140, 90)),
        ('turned and sized', (cos * 0.6, -sin * 0.6, sin * 0.8, cos * 0.8, 3.3, 1.2), (200, 160))):
    for name, selection in (('noise', noise), ('a block', block)):
        got, where = place(selection, matrix, *size)
        want = carried_by_numpy(selection, matrix, *size)
        most(f'{label}, {name}: levels from numpy\'s', int(numpy.abs(got.astype(float) - want).max()), 2)
        check(f'{label}, {name}: where it says it is', where, where_it_is(got))
    if matrix[1] == 0:
        # Not turned: a path of its own. A turn too small to move anything takes the other.
        straight = place(noise, matrix, *size)[0]
        other = place(noise, (matrix[0], 1e-300, 1e-300, matrix[3], matrix[4], matrix[5]), *size)[0]
        check(f'{label}: the path for one not turned gives what the other does', bool((straight == other).all()), True)
got, where = place(block, (1, 0, 0, 1, -17, 9), 140, 90, amount=0.5, invert=True)
check('inside out and half of it: nothing where it was, half around', (int(got[30, 80]), int(got[2, 2]), int(got[80, 130]), where),
      (0, 128, 128, (0, 0, 140, 90)))
got, where = place(block, (1, 0, 0, 1, 0, 0), 140, 90, rect=(40, 25, 30, 20))
check('a rectangle of it: nothing around the rectangle', (where, int(got.sum()) == 255 * 30 * 20), ((40, 25, 30, 20), True))
got, where = place(block, (1, 0, 0, 1, 0, 0), 140, 90, rect=(-20, -20, 500, 500), stride=150)
check('a rectangle past the picture, and a row longer than the picture: nothing written past it',
      (bool((got[:, :140] == block).all()), bool((got[:, 140:] == 77).all())), (True, True))
for label, matrix in (('a place that is no number', (1, 0, 0, 1, float('nan'), 0)),
                      ('a place without end', (1, 0, 0, 1, float('inf'), 0)),
                      ('a place far off', (1, 0, 0, 1, 1e13, -1e13)),
                      ('a selection made into nothing', (50000, 0, 0, 50000, 0, 0)),
                      ('a selection turned into nothing', (0, 50000, 50000, 0, 0, 0))):
    got, where = place(noise, matrix, 140, 90)
    check(f'{label}: nothing, and nothing read past the selection', (where, int(got.sum())), (None, 0))
check('no picture to lay it on: said so', library.place(buffer(noise), 140, 90, 140, buffer(noise.copy()), 0, 0, 0,
                                                        (1, 0, 0, 1, 0, 0), (0, 0, 0, 0)), False)

print("a mask that is carried: drawn and softened once, laid by the library on each frame")
from subtitld.modules import cue_kinds, keyframes, video_layer_builtin, video_layer_chain  # noqa: E402


def moving_mask(link=None, keys=None, softness=0):
    """(a mask of one rectangle that moves 2 pixels a frame on a 400 x 200 picture, the layer shown through it)."""
    mask = dict(cue_kinds.new_video_layer(0.0, 5.0, layer=2), id='mask', role=cue_kinds.MASK_ROLE)
    video_layer_chain.set_effects(mask, [video_layer_chain.new_entry(video_layer_builtin.SHAPES, {'shapes': [
        {'kind': 'rect', 'x': 0.2, 'y': 0.25, 'w': 0.3, 'h': 0.5, 'fill': '#ff0000', 'softness': softness}]})])
    keyframes.store(mask, keys or {'region.x': [{'t': 0, 'value': 0.0}, {'t': 4, 'value': 0.5}]})
    shown = dict(cue_kinds.new_video_layer(0.0, 5.0, layer=1), id='shown', mask=dict({'id': 'mask'}, **(link or {})))
    video_layer_chain.set_effects(shown, [video_layer_chain.new_entry(video_layer_builtin.FILL)])
    return mask, shown


def matte_of(mask, shown):
    return video_layer_masks.matte_for(shown, [mask, shown], 25.0, store=None, fingerprint='media')


def by_qt(mask, shown, frame, more=0.0):
    """The matte as Qt draws it and numpy softens it: the way without the library."""
    keep = video_layer_masks._engine
    video_layer_masks._engine = lambda: None
    try:
        return matte_of(mask, shown).softened(frame, 400, 200, more)
    finally:
        video_layer_masks._engine = keep


def counted(module, name, into):
    """`module.name` counted into `into` while it is this; gives how to put it back."""
    kept = getattr(module, name)
    setattr(module, name, lambda *args, **kwargs: (into.append(name), kept(*args, **kwargs))[1])
    return lambda: setattr(module, name, kept)


frames = list(range(5, 100, 5))
for label, link, more, limit in (('as it is', {}, 0.0, 3), ('its edge softened', {'feather': 30}, 0.0, 6),
                                 ('softened by the effect too', {'feather': 30}, 3.0, 6),
                                 ('inside out', {'feather': 30, 'invert': True}, 0.0, 6)):
    mask, shown = moving_mask(link)
    matte = matte_of(mask, shown)
    calls = []
    undo = [counted(video_layer_builtin, 'live_image', calls), counted(library, 'soften_by', calls),
            counted(library, 'soften', calls)]
    try:
        found = [matte.softened(number, 400, 200, more) for number in frames]
    finally:
        for put_back in undo:
            put_back()
    soft = 1 if link.get('feather') or more else 0
    check(f'{label}: drawn once and softened {"once" if soft else "never"} for {len(frames)} frames',
          (calls.count('live_image'), calls.count('soften_by') + calls.count('soften')), (1, soft))
    worst = max(int(numpy.abs(as_array(image).astype(int) - as_array(by_qt(mask, shown, number, more)[0]).astype(int)).max())
                for number, (image, _where) in zip(frames, found))
    most(f'{label}: levels from the one Qt draws', worst, limit)
    check(f'{label}: where it says it is', [where for _image, where in found],
          [where_it_is(as_array(image)) for image, _where in found])
    check(f'{label}: the same picture when asked again', matte.softened(frames[3], 400, 200, more)[0] is found[3][0], True)
mask, shown = moving_mask({'feather': 30}, {'region.x': [{'t': 0, 'value': 0.0}, {'t': 4, 'value': 0.5}],
                                            'opacity': [{'t': 0, 'value': 1.0}, {'t': 4, 'value': 0.0}]})
matte = matte_of(mask, shown)
levels = [int(as_array(matte.softened(number, 400, 200)[0]).max()) for number in (0, 25, 50, 75)]
check('one that fades as it goes: as much of it', [abs(level - want) <= 2 for level, want in zip(levels, (255, 191, 128, 64))],
      [True] * 4)
check('and nothing of it once it is gone', matte.softened(100, 400, 200)[1], None)
mask, shown = moving_mask({'feather': 30}, {'region.w': [{'t': 0, 'value': 1.0}, {'t': 4, 'value': 1.8}]})
matte, calls = matte_of(mask, shown), []
put_back = counted(library, 'place', calls)
try:
    stretched = matte.softened(50, 400, 200)
finally:
    put_back()
check('one stretched one way more than the other: softened where it is laid, as Qt draws it',
      (calls, int(numpy.abs(as_array(stretched[0]).astype(int) - as_array(by_qt(mask, shown, 50)[0]).astype(int)).max())),
      ([], 0))
mask, shown = moving_mask({'feather': 30}, {'region.w': [{'t': 0, 'value': 1.0}, {'t': 4, 'value': 1.8}],
                                            'region.h': [{'t': 0, 'value': 1.0}, {'t': 4, 'value': 1.8}]})
matte = matte_of(mask, shown)
grown = [matte.softened(number, 400, 200) for number in (25, 50, 75)]
most('one that grows evenly: its edge as soft laid as Qt softens it there',
     max(int(numpy.abs(as_array(image).astype(int) - as_array(by_qt(mask, shown, number)[0]).astype(int)).max())
         for number, (image, _where) in zip((25, 50, 75), grown)), 8)
mask, shown = moving_mask({'feather': 30}, {'rotation': [{'t': 0, 'value': 0.0}, {'t': 4, 'value': 40.0}]})
matte = matte_of(mask, shown)
turned = matte.softened(50, 400, 200)
most('one that turns: as Qt turns it', int(numpy.abs(as_array(turned[0]).astype(int)
                                                     - as_array(by_qt(mask, shown, 50)[0]).astype(int)).max()), 6)

print("a layer's own region as its selection: a block laid by the library")
import types  # noqa: E402
from subtitld.interface import video_layer_patches  # noqa: E402
from subtitld.modules import video_layer_render  # noqa: E402


def region_layer(keys):
    layer = dict(cue_kinds.new_video_layer(0.0, 5.0, layer=1, region={'x': 0.1, 'y': 0.2, 'w': 0.3, 'h': 0.4}), id='own')
    keyframes.store(layer, keys)
    return layer


def drawn_selection(layer, number, feather):
    """The selection as it is drawn (video_layer_render.selection_image) and softened where it is."""
    image = video_layer_render.selection_image(layer, None, number, 25.0, 400, 200)
    if feather:
        pixels = library.pixels(image)
        library.soften_by(pixels, 400, 200, image.bytesPerLine(), feather)
        del pixels
    return as_array(image)


for label, keys, feather, limit in (
        ('moved', {'region.x': [{'t': 0, 'value': 0.1}, {'t': 4, 'value': 0.6}]}, 0.0, 3),
        ('moved, its edge soft', {'region.x': [{'t': 0, 'value': 0.1}, {'t': 4, 'value': 0.6}]}, 3.0, 4),
        ('turned, its edge soft', {'rotation': [{'t': 0, 'value': 0.0}, {'t': 4, 'value': 70.0}]}, 3.0, 6)):
    layer = region_layer(keys)
    painter = types.SimpleNamespace(blocks={})
    calls = []
    put_back = counted(video_layer_masks, 'soft_source', calls)
    try:
        found = [video_layer_patches.PatchPainter._block(painter, layer, number, 25.0, 400, 200, feather) for number in frames]
    finally:
        put_back()
    check(f'{label}: one block for {len(frames)} frames', len(calls), 1)
    most(f'{label}: levels from the selection as it is drawn',
         max(int(numpy.abs(as_array(mask.image).astype(int) - drawn_selection(layer, number, feather).astype(int)).max())
             for number, (mask, _where) in zip(frames, found)), limit)
    check(f'{label}: where it says it is', [where for _mask, where in found],
          [where_it_is(as_array(mask.image)) for mask, _where in found])
layer = region_layer({'region.w': [{'t': 0, 'value': 0.3}, {'t': 4, 'value': 0.6}],
                      'region.h': [{'t': 0, 'value': 0.4}, {'t': 4, 'value': 0.5}]})
painter, calls, every = types.SimpleNamespace(blocks={}), [], list(range(1, 100))
put_back = counted(video_layer_masks, 'soft_source', calls)
try:
    found = [video_layer_patches.PatchPainter._block(painter, layer, number, 25.0, 400, 200, 3.0) for number in every]
finally:
    put_back()
check(f'one that grows to twice its width in {len(every)} frames: another block now and then, not for each frame',
      1 < len(calls) < len(every) // 4, True)
most('one that grows: levels from the selection as it is drawn',
     max(int(numpy.abs(as_array(mask.image).astype(int) - drawn_selection(layer, number, 3.0).astype(int)).max())
         for number, (mask, _where) in zip(every, found)), 6)
gone = region_layer({'region.x': [{'t': 0, 'value': 0.1}, {'t': 4, 'value': 3.0}]})
check('one that has left the picture: nothing', video_layer_patches.PatchPainter._block(
    types.SimpleNamespace(blocks={}), gone, 99, 25.0, 400, 200, 3.0), None)

print("how long they take (a look, nothing asked of it)")
for name, width, height in (('640x360', 640, 360), ('1166x656', 1166, 656), ('1920x1080', 1920, 1080)):
    picture = frame(width, height, 'smooth')
    selection = numpy.zeros((height, width), numpy.uint8)
    selection[height // 3:height // 3 + height // 4, width // 3:width // 3 + width // 4] = 255
    timings = []
    for label, work in (
            ('soft edge of a quarter', lambda: library.soften(buffer(selection.copy()), width, height, width, (8, 8, 8))),
            ('blur 7 px of a quarter', lambda: library.blur(buffer(picture), width, height, width * 4,
                                                           (width // 3, height // 3, width // 4, height // 4), library.BLUR, 7.3,
                                                           mask=buffer(selection), mask_stride=width)),
            ('blur 7 px of it all', lambda: library.blur(buffer(picture), width, height, width * 4, (0, 0, width, height),
                                                        library.BLUR, 7.3)),
            ('blur 2.5 px of it all', lambda: library.blur(buffer(picture), width, height, width * 4, (0, 0, width, height),
                                                          library.BLUR, 2.5)),
            ('squares of it all', lambda: library.blur(buffer(picture), width, height, width * 4, (0, 0, width, height),
                                                      library.PIXELATE, 12))):
        best = None
        for _again in range(5):
            start = time.perf_counter()
            work()
            took = time.perf_counter() - start
            best = took if best is None or took < best else best
        timings.append(f'{label} {best * 1000:.1f} ms')
    print(f'  {name}: ' + ', '.join(timings))

print()
if fails:
    print(f'{len(fails)} FAILED:')
    for name in fails:
        print('  -', name)
    sys.exit(1)
print('ALL PASS')
