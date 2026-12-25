"""Subtitles on screen at once: all of them show, in the preview and in the
exports that draw them, and one that would cover another is moved clear of
it, the later one, unless it was placed by hand (modules.stacking).

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself, and sets scratch XDG folders before importing subtitld.
"""
import os, sys, tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtCore import QEvent, QEventLoop, QPointF, QTimer, Qt
from PySide6.QtGui import QImage, QMouseEvent
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import burned_video, canvas, config, session, stacking, video_preview

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {str(got)[:90]}' + ('' if ok else f'   (want {want})'))
    if not ok:
        fails.append(name)


def cue(start, end, text='Words', **more):
    return dict(more, start=float(start), end=float(end), text=text)


BOTTOM = (0.3, 0.8, 0.7, 0.9)


def shifts(cues, area=lambda cue: BOTTOM, wanted=None):
    found = stacking.shifts(wanted or cues, cues, area)
    return [found[id(c)] and tuple(round(v, 3) + 0.0 for v in found[id(c)]) for c in wanted or cues]


print('the rule')
A, B, C = cue(0, 10), cue(5, 15), cue(12, 20)
check('one alone stays', shifts([A]), [(0, 0)])
check('the later goes up, and the next takes the place left', shifts([A, B, C]), [(0, 0), (0, -.1), (0, 0)])
check('three at once: each on the one before', shifts([A, cue(1, 10), cue(2, 10)]), [(0, 0), (0, -.1), (0, -.2)])
check('the same once the first is gone', shifts([A, B], wanted=[B]), [(0, -.1)])
top = lambda c: (0.3, 0.1, 0.7, 0.2)
check('down, at the top', shifts([A, cue(5, 15, '{\\an8}Words')], top), [(0, 0), (0, .1)])
apart = {id(A): BOTTOM, id(B): (0.3, 0.1, 0.7, 0.2)}
check('in two places: neither moves', shifts([A, B], lambda c: apart[id(c)]), [(0, 0), (0, 0)])
for name, more in (('margins', {'position': {'v': '10%'}}), ('an offset', {'offset': {'x': 5}}), ('a turn', {'position': {'rotate': {'z': 20}}}),
                   ('moving by keys', {'animation': {'offset.y': [{'t': 0, 'value': 0}, {'t': 1, 'value': 9}]}})):
    check(f'placed by hand ({name}): it stays', shifts([A, cue(5, 15, **more)]), [(0, 0), (0, 0)])
check('a fade does not place it', shifts([A, cue(5, 15, animation={'opacity': [{'t': 0, 'value': 0}, {'t': 1, 'value': 1}]})])[1], (0, -.1))
check('not known yet: said so', shifts([A, B], lambda c: False), [(0, 0), None])
tall = {id(A): (0.3, 0.1, 0.7, 0.6), id(B): (0.3, 0.3, 0.7, 0.5)}
check('no room up: down', shifts([A, B], lambda c: tall[id(c)]), [(0, 0), (0, .3)])
full = shifts([A, B], lambda c: (0.1, 0.05, 0.9, 0.95))
check('no room at all: never off the picture', full, [(0, 0), (0, -.05)])
check('a column goes sideways', shifts([A, cue(5, 15, '{\\an6}Words', writing='vertical-rl')], lambda c: (0.8, 0.1, 0.9, 0.9)), [(0, 0), (-.1, 0)])
check('a long run of them, quickly', shifts([cue(n, n + 1.5) for n in range(3000)])[-1], (0, -.1))

print('one that starts just before the other ends')
near = [cue(0, 5.04), cue(5, 9)]
check('waits for it', ([len(stacking.showing(near, at)) for at in (4, 5.02, 6)], stacking.waits(near)), ([1, 1, 1], {id(near[1]): 5.04}))
check('and is not moved', shifts(near), [(0, 0), (0, 0)])
check('two at once show', [len(stacking.showing([A, B], at)) for at in (1, 7, 12)], [1, 2, 1])

from subtitld.interface import subtitle_pictures, subtitle_renderer
if not subtitle_renderer.available():
    print('  [SKIP] no QtWebEngine to draw with')
else:
    from subtitld.interface import preview_panel
    session.CONFIG = config.Config(Path(tempfile.mkdtemp()) / 'subtitld.config')
    SIZE = (640, 360)
    cues = [cue(1, 4, 'Surface water'), cue(2, 6, '217 atmospheres'), cue(2, 3, '{\\an8}Elsewhere')]

    def spin(ms):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def inked(image, name=None):
        """The rows of the picture with something on them, as bands [(top, bottom)]."""
        rows = [y for y in range(image.height()) if any(image.pixelColor(x, y).alpha() > 40 and image.pixelColor(x, y).lightness() > 128
                                                        for x in range(0, image.width(), 2))]
        bands = []
        for y in rows:
            if bands and y - bands[-1][1] <= 2:
                bands[-1][1] = y
            else:
                bands.append([y, y])
        return [band for band in bands if band[1] - band[0] > 4]

    print('the exports')
    folder = Path(tempfile.mkdtemp())
    video = subtitle_pictures.draw(cues, SIZE, str(folder / 'video'), fps=25)
    place = {p['alt']: p['y'] for p in video}
    alone = {c['text']: subtitle_pictures.draw([c], SIZE, str(folder / 'alone'))[0]['y'] for c in cues}
    check('the first is where it is alone', place['Surface water'], alone['Surface water'])
    check('the second is above it', place['217 atmospheres'] < alone['217 atmospheres'] - 10, True)
    check('one elsewhere does not move', place['Elsewhere'], alone['{\\an8}Elsewhere'])
    files = subtitle_pictures.draw(cues, SIZE, str(folder / 'files'))
    check('picture subtitles go to the same places', {p['alt']: p['y'] for p in files}, place)
    late = subtitle_pictures.draw(cues, SIZE, str(folder / 'late'), fps=25, span=(5.0, 6.0))
    check('a clip that starts after the first is gone: the same place', [(p['alt'], p['y']) for p in late], [('217 atmospheres', place['217 atmospheres'])])
    check('so for the still the dialog shows', len(video_preview.shifted(cues, 5.0, 1.0, clip=False)), 3)
    burned_video.concat_list(video, SIZE, 6.0, str(folder))
    both = [bands for bands in (inked(QImage(str(path))) for path in sorted(folder.glob('frame*.png')))]
    check('frames: one line, three, two, one', [len(b) for b in both], [1, 3, 2, 1])

    print('the preview')
    # Sound alone, over its canvas: a picture with no video to decode.
    session.VIDEO = {'framerate': 25, 'duration': 10, 'kind': 'audio'}
    session.SUBTITLE.canvas = dict(canvas.default(), width=SIZE[0], height=SIZE[1])
    session.SUBTITLE.segments = cues
    cues = list(session.SUBTITLE.segments)      # as the session holds them
    session.SUBTITLE.selected = None
    player = preview_panel.PlayerWidget()
    player.resize(*SIZE)
    player.show()

    def show(at):
        for _try in range(200):
            session.SUBTITLE.position = at
            player._graphics_video_item.update()
            spin(50)
            hits = {h['segment']['text']: h for h in player._subtitle_hits}
            if len(hits) == len(stacking.showing(session.SUBTITLE.segments, at)) and not player._subtitle_renderer.waiting:
                return hits
        return hits

    def top_of(hit):
        return round((hit['rect'].top() - hit['video'].top()) / hit['video'].height(), 2)
    hits = show(2.5)
    check('every one of them is drawn', len(hits), 3)
    check('where the export puts them, to the pixel', {t: abs((h['rect'].top() - h['video'].top()) / h['video'].height() * SIZE[1]
                                                              - place[t.replace('{\\an8}', '')]) <= 1 for t, h in hits.items()},
          {c['text']: True for c in cues})
    second = top_of(hits['217 atmospheres'])
    check('the second stays there when the first is gone', top_of(show(5.0)['217 atmospheres']), second)

    print('dragging them in it')
    hits = show(2.5)
    for c in cues:
        check(f'the pointer takes {c["text"]}', (player._draggable(hits[c['text']]['rect'].center()) or {}).get('segment') is c, True)
    moving = hits['217 atmospheres']
    at = moving['rect'].center()
    player._point_on_item = lambda pos: QPointF(pos)
    viewport = player._graphics_view.viewport()

    def mouse(kind, point, button=Qt.LeftButton):
        where = QPointF(round(point.x()), round(point.y()))
        player._subtitle_drag_event(viewport, QMouseEvent(kind, where, where, button, button, Qt.NoModifier))
    mouse(QEvent.MouseButtonPress, at)
    mouse(QEvent.MouseMove, at + QPointF(0, -72), Qt.NoButton)
    mouse(QEvent.MouseButtonRelease, at + QPointF(0, -72))
    check('it is placed', stacking.movable(cues[1]), False)
    spin(2200)
    hits = show(2.5)
    moved = (moving['rect'].top() - hits['217 atmospheres']['rect'].top())
    check('where it was let go, from where it was seen', abs(moved - 72) <= 3, True)
    check('the first did not move', top_of(hits['Surface water']), round(place['Surface water'] / SIZE[1], 2))

    print('one moved by its offset, another over it')
    # The preview puts an offset on the picture as it is drawn: where the
    # subtitle is measured has to have it all the same, as an export has.
    for name, offset, text in (('moved out of the way: the other keeps its place', -45.0, 'Surface water'),
                               ('moved into the way: the other is moved clear of it', 78.0, '{\\an8}Surface water')):
        first, second = cue(1, 4, text), cue(2, 6, '217 atmospheres')
        first['offset'] = {'x': 0.0, 'y': offset}
        session.SUBTITLE.segments = [first, second]
        session.SUBTITLE.selected = None
        folder = str(Path(tempfile.mkdtemp()))
        drawn = {p['alt']: p['y'] for p in subtitle_pictures.draw([first, second], SIZE, folder, fps=25)}
        own = subtitle_pictures.draw([second], SIZE, folder)[0]['y']
        check(name, abs(drawn['217 atmospheres'] - own) <= 1, offset < 0)
        hits = show(2.5)
        check('  the preview, as the export', {t: abs((h['rect'].top() - h['video'].top()) / h['video'].height() * SIZE[1]
                                                      - drawn[t.replace('{\\an8}', '')]) <= 1.5 for t, h in hits.items()},
              {text: True, '217 atmospheres': True})
    player._subtitle_renderer.close()

print()
print('ALL PASS' if not fails else f'{len(fails)} FAILED: {fails}')
sys.stdout.flush()
os._exit(1 if fails else 0)
