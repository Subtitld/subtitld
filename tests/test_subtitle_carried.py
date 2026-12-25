"""A subtitle moved by its offset or faded (modules.appearance) is one
picture in the preview, with the offset and the opacity put on it as it is
drawn (interface.subtitle_renderer): the helper renders it once, every
frame of it is in its place at once however far the playhead jumps, it is
where the page itself would draw it and as opaque, cut at the picture's
edge as the page cuts it, and an export still has the page draw it.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, sys, tempfile, time
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['QT_QUICK_BACKEND'] = 'software'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import appearance, config, keyframes as kf, session
from subtitld.interface import subtitle_renderer

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def wait_for(condition, seconds=60):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        loop = QEventLoop()
        QTimer.singleShot(20, loop.quit)
        loop.exec()
    return condition()


def rendered(renderer, segment, at):
    """The layers for `segment` at `at`, once its picture is in memory."""
    def ready():
        renderer.layers([segment], at)
        return renderer._picture_job(segment, at, *renderer._style())[0] in renderer.cache
    if not wait_for(ready):
        print(f'    (not rendered in time: {segment["text"]!r} at {at})')
    return renderer.layers([segment], at)


def pixels(rect, size=(960, 540)):
    return (round(rect.x() * size[0]), round(rect.y() * size[1]), round(rect.width() * size[0]),
            round(rect.height() * size[1]))


def weight(image):
    """How much is drawn: the sum of its alpha, sampled."""
    return sum(image.pixelColor(x, y).alpha() for y in range(0, image.height(), 3) for x in range(0, image.width(), 3))


session.CONFIG = config.Config(Path(tempfile.mkdtemp()) / 'subtitld.config')
session.VIDEO = {'framerate': 25}
check('QtWebEngine is here', subtitle_renderer.available(), True)
preview = subtitle_renderer.SubtitleRenderer(disk_cache=None)
preview.set_size(960, 540)
page = subtitle_renderer.SubtitleRenderer(disk_cache=None)        # as an export has it drawn: by the page
page.keyframes = subtitle_renderer.KEYFRAMES_EXACT
page.set_size(960, 540)

print('a subtitle that slides and fades: one picture')
cue = {'start': 10.0, 'end': 14.0, 'text': 'Carried along', 'id': 'c1'}
kf.store(cue, {appearance.X: [{'t': 0, 'value': -30.0}, {'t': 4, 'value': 30.0}],
               appearance.Y: [{'t': 0, 'value': 0.0}, {'t': 4, 'value': -40.0}],
               appearance.OPACITY: [{'t': 0, 'value': 1.0}, {'t': 4, 'value': 0.2}]})
first = rendered(preview, cue, 10.0)
made = preview.stats['rendered']
check('drawn', len(first), 1)
places = []
for step in range(0, 100, 5):
    found = preview.layers([cue], 10.0 + step / 25)
    places.append(pixels(found[0][0])[:2] if found else None)
check('every frame of it there at once', all(place is not None for place in places), True)
check('each at its own place', len(set(places)), len(places))
check('to the right and up, as its keys take it',
      (places == sorted(places, key=lambda place: place[0]), places == sorted(places, key=lambda place: -place[1])),
      (True, True))
wait_for(lambda: False, 0.5)
check('and the helper drew one picture for all of it', preview.stats['rendered'] - made, 0)
check('nothing stood in for any', preview.stats['stand_ins'], 0)

print('where and as the page itself draws it')
for at in (10.0, 11.0, 12.52, 13.6):
    ours = preview.layers([cue], at)[0]
    theirs = rendered(page, cue, at)[0]
    a, b = pixels(ours[0]), pixels(theirs[0])
    check(f'at {at}: its place, to a pixel', all(abs(one - other) <= 1 for one, other in zip(a, b)), True)
    drawn, wanted = weight(ours[1]), weight(theirs[1])
    check(f'at {at}: as opaque', abs(drawn - wanted) <= 0.04 * wanted, True)

print('the playhead dragged far, and back')
before = dict(preview.stats)
far = preview.layers([cue], 13.9, moving=True)
back = preview.layers([cue], 10.1, moving=True)
check('in its place at once, both ways', (pixels(far[0][0])[:2] == pixels(rendered(page, cue, 13.88)[0][0])[:2],
                                          abs(pixels(back[0][0])[0] - pixels(rendered(page, cue, 10.08)[0][0])[0]) <= 1),
      (True, True))
check('no other frame standing in, nothing asked of the helper',
      (preview.stats['stand_ins'] - before['stand_ins'], preview.stats['rendered'] - before['rendered'],
       len(preview.queue)), (0, 0, 0))

print('rendered ahead')
later = {'start': 20.0, 'end': 24.0, 'text': 'Carried later', 'id': 'c2'}
kf.store(later, {appearance.X: [{'t': 0, 'value': -20.0}, {'t': 4, 'value': 20.0}]})
preview.prefetch([cue, later], 19.5, rate=1.0)
check('one layer asked for it, not one a frame', len(preview.queue) + len(preview.sent), 1)
wait_for(lambda: not preview.queue and not preview.sent)
check('there when its time comes', len(preview.layers([later], 20.0, moving=True, rate=1.0)), 1)

print('its middle goes with it')
plain = {'start': 30.0, 'end': 34.0, 'text': 'Carried along', 'id': 'c3'}
rendered(preview, plain, 30.0)
unmoved = preview.middle(plain)
moved = dict(plain, id='c4')
appearance.store(moved, appearance.X, 25.0)
appearance.store(moved, appearance.Y, -10.0)
rendered(preview, moved, 30.0)
middle = preview.middle(moved)
check('the middle of what is drawn, moved by its offset',
      (round(middle[0] - unmoved[0], 2), round(middle[1] - unmoved[1], 2)), (0.25, -0.1))
check('a cue not moved: as it was', preview.middle(plain), unmoved)

print('the picture\'s edge')
edge = dict(plain, id='c5')
appearance.store(edge, appearance.X, 45.0)
ours, theirs = rendered(preview, edge, 30.0)[0], rendered(page, edge, 30.0)[0]
check('cut at it, as the page cuts it', (pixels(ours[0]), ours[1].width() == pixels(ours[0])[2]),
      (pixels(theirs[0]), True))
check('nothing of it past the edge', round(ours[0].right(), 6) <= 1.0, True)
gone = dict(plain, id='c6')
appearance.store(gone, appearance.X, 150.0)
check('all of it off the picture: nothing to draw', (rendered(preview, gone, 30.0), rendered(page, gone, 30.0)), ([], []))
unseen = dict(plain, id='c7')
appearance.store(unseen, appearance.OPACITY, 0.0)
check('not opaque at all: nothing to draw', rendered(preview, unseen, 30.0), [])

print('a cue its place puts across the edge: the page draws it')
across = {'start': 40.0, 'end': 44.0, 'text': '{\\an7}Carried along, from out of the picture', 'id': 'c8',
          'position': {'h': '-12%', 'v': '-2%'}}
kf.store(across, {appearance.X: [{'t': 0, 'value': 0.0}, {'t': 4, 'value': 30.0}]})
base_key = preview._job(across, 42.0, *preview._style())[0]
rendered(preview, across, 42.0)
wait_for(lambda: base_key in preview.cache)
check('its picture is cut by the edge', preview._whole(preview.cache[base_key]), False)
ours, theirs = rendered(preview, across, 42.0)[0], rendered(page, across, 42.0)[0]
check('so it is the page\'s own drawing of it', (pixels(ours[0]), abs(weight(ours[1]) - weight(theirs[1])) <= 0.02 * weight(theirs[1])),
      (pixels(theirs[0]), True))

print('an export')
check('has the page draw the offset and the opacity', 'carry' in page._job(cue, 12.0, *page._style())[1], False)
check('the preview does not', preview._job(cue, 12.0, *preview._style())[1].get('carry') is not None, True)
check('one key for all of it in the preview', len({preview._job(cue, 10.0 + step / 25, *preview._style())[0]
                                                   for step in range(100)}), 1)
sized = dict(plain, id='c9')
kf.store(sized, {appearance.SCALE: [{'t': 0, 'value': 1.0}, {'t': 4, 'value': 2.0}]})
check('a cue that grows is still drawn a frame at a time',
      len({preview._job(sized, 30.0 + step / 25, *preview._style())[0] for step in range(50)}) > 40, True)

preview.close()
page.close()
print()
print('FAILED:' if fails else 'ALL PASS', fails if fails else '')
sys.exit(1 if fails else 0)
