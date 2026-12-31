"""A title's opacity and its X and Y (modules.appearance), with keys on them:
kept in its USFX, through a cut and through a turn from a subtitle and back,
drawn in the preview (one picture carried and faded) and in a video's
pictures, and set in the title's settings dialog at the playhead.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, sys, tempfile, time
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import appearance, config, history, keyframes, session, subtitles, title_themes, usf
from subtitld.modules.segment import Segment, Subtitle
from subtitld.interface import subtitle_pictures, subtitle_renderer
from subtitld.interface.title_panel import TitleSettingsDialog

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def near(name, got, want, off=0.02):
    ok = got is not None and abs(got - want) <= off
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r} (about {want!r})')
    if not ok:
        fails.append(name)


def wait_for(condition, seconds=60):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        loop = QEventLoop()
        QTimer.singleShot(20, loop.quit)
        loop.exec()
    return condition()


session.CONFIG = config.Config(Path(tempfile.mkdtemp()) / 'c.config')
session.VIDEO = {'framerate': 25, 'duration': 10}
FADES = {appearance.OPACITY: [{'t': 0.0, 'value': 0.0}, {'t': 2.0, 'value': 1.0}],
         appearance.X: [{'t': 0.0, 'value': 0.0}, {'t': 4.0, 'value': 20.0}]}


def title(**more):
    return Segment({'kind': 'title', 'start': 1.0, 'end': 5.0, 'text': 'Moved', 'title_theme': 'subtitld.plain', **more})


print('kept')
paths = {found.path for found in keyframes.properties('title')}
check('a title may have keys on the three', {appearance.OPACITY, appearance.X, appearance.Y} <= paths, True)
check('not on a scale or turn of a subtitle\'s', appearance.SCALE in paths, False)
cue = title(opacity=0.5, offset={'x': 10.0, 'y': -5.0})
keyframes.store(cue, FADES)
back = usf.USFReader().read(usf.USFWriter().write([cue]))[0]
check('written and read', (back.get('opacity'), back.get('offset'), sorted(back['animation'])),
      (0.5, {'x': 10.0, 'y': -5.0}, ['offset.x', 'opacity']))
session.SUBTITLE = Subtitle(segments=[title(opacity=0.5, offset={'x': 10.0, 'y': -5.0})])
history.history_clear()
subtitles.slice_subtitle(selected_subtitle=session.SUBTITLE.segments[0], position=3.0, last_text='a', next_text='b')
check('both halves of a cut keep them', [(half.get('opacity'), half.get('offset')) for half in session.SUBTITLE.segments],
      [(0.5, {'x': 10.0, 'y': -5.0})] * 2)
check('their own, not shared',
      session.SUBTITLE.segments[0]['offset'] is session.SUBTITLE.segments[1]['offset'], False)
turned = Segment({'start': 1.0, 'end': 5.0, 'text': 'Was said', 'opacity': 0.5, 'offset': {'x': 10.0}})
keyframes.store(turned, FADES)
title_themes.make_title(turned)
check('a subtitle turned into a title keeps them and their keys',
      (turned.get('opacity'), turned.get('offset'), sorted(turned['animation'])), (0.5, {'x': 10.0}, ['offset.x', 'opacity']))

print('drawn in the preview')
check('QtWebEngine is here', subtitle_renderer.available(), True)
renderer = subtitle_renderer.SubtitleRenderer()
renderer.set_size(1280, 720)


def alpha(image):
    image = image.convertToFormat(QImage.Format_ARGB32)
    return max(image.pixelColor(x, y).alpha() for y in range(0, image.height(), 2) for x in range(0, image.width(), 2)) / 255


def drawn(cue, at):
    style = renderer._style()
    wait_for(lambda: (renderer.layers([cue], at), renderer._picture_job(cue, at, *style)[0] in renderer.cache)[1])
    found = renderer.layers([cue], at)
    return (found[0][0].center().x(), found[0][0].center().y(), alpha(found[0][1])) if found else None


x0, y0, a0 = drawn(title(), 2.0)
x, y, a = drawn(title(opacity=0.5, offset={'x': 10.0, 'y': -20.0}), 2.0)
near('moved across', x - x0, 0.10, 0.005)
near('moved up', y - y0, -0.20, 0.005)
near('half as opaque', a / a0, 0.5)
moving = title()
keyframes.store(moving, FADES)
x, y, a = drawn(moving, 2.0)
near('its keys, a second in: half faded in', a / a0, 0.5)
near('and a quarter of its way', x - x0, 0.05, 0.005)
style = renderer._style()
check('one picture for every moment', len({renderer._job(moving, at, *style)[0] for at in (1.0, 2.0, 4.0)}), 1)
check('known to be one', renderer._carried_only(moving, *style), True)
x, y, a = drawn(title(title_transform={'on': True, 'x': 5}, offset={'x': 10.0}), 2.0)
near('on top of its own move', x - x0, 0.15, 0.005)

# A theme laid over the whole picture, as the titles made in the original's
# look are: its picture was the whole stage, taken for one cut at the edge,
# and drawn again for every frame of the keys (2026-12-30).
from subtitld.modules import themes
WHOLE = '''<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Whole</title>
<script type="application/json" id="subtitld-theme">{"format": 1, "id": "local.whole", "kind": "title", "name": "Whole",
"version": "1", "author": "", "licence": "CC0-1.0", "description": "Over the whole picture.",
"slots": [{"key": "main", "type": "text", "label": "Text", "default": "Text"}], "ignores_position": true}</script><style>
:root { --color-1: #ffffff; } body { margin: 0; } #stage { position: absolute; inset: 0; }
#text1 { position: absolute; margin: 0; left: 0; width: 1920px; top: 900px; text-align: center; font: 60px sans-serif; color: var(--color-1); }
</style></head><body><div id="stage"><p id="text1" data-slot="main">Text</p></div></body></html>'''
whole = themes.add_local(WHOLE).id
large = title(title_theme=whole)
x0, y0, a0 = drawn(large, 2.0)
rect, image = renderer.layers([large], 2.0)[0]
check('its picture is its text, not the whole stage', (image.width() < 600, image.height() < 80), (True, True))
near('where the text is', y0, 930 / 1080, 0.02)
keyframes.store(large, FADES)
x, y, a = drawn(large, 2.0)
near('keys on it: half faded in', a / a0, 0.5)
near('and a quarter of its way', x - x0, 0.05, 0.005)
check('one picture for all of it', renderer._carried_only(large, *style), True)
before = renderer.stats['rendered']
for step in range(100):
    renderer.layers([large], 1.0 + step / 25)
wait_for(lambda: False, 1)
check('nothing rendered again as it plays', renderer.stats['rendered'] - before, 0)
page_key, page_job = renderer._job(large, 3.0, *style, carried=False)
renderer._enqueue(page_key, page_job, first=True)
renderer.schedule()
wait_for(lambda: page_key in renderer.cache)
page_rect = renderer.cache[page_key][0]
mine = renderer.layers([large], 3.0)[0][0]
check('where the page itself draws it, to a pixel', (abs(page_rect.center().x() - mine.center().x()) * 1280 <= 1.5,
                                                      abs(page_rect.center().y() - mine.center().y()) * 720 <= 1.5), (True, True))
edge = QImage(200, 100, QImage.Format_ARGB32_Premultiplied)
edge.fill(0)
for px in range(0, 60):
    edge.setPixel(px, 50, 0xffffffff)
from PySide6.QtCore import QRectF
kept = subtitle_renderer.trimmed((QRectF(0, 0, 1, 1), edge))
check('one that is cut at the edge still is', (kept[0].left(), kept[1].width(), renderer._whole(kept)), (0.0, 60, False))
edge.fill(0)
blank = (QRectF(0, 0, 1, 1), edge)
check('one with nothing on it stays a picture', subtitle_renderer.trimmed(blank) is blank, True)
small = (QRectF(0.6, 0.6, 0.4, 0.4), edge)
check('a line of text at the edge is left as it is', subtitle_renderer.trimmed(small) is small, True)
renderer.close()

print('in a video')
folder = tempfile.mkdtemp()
pictures = subtitle_pictures.draw([moving], (1280, 720), folder, fps=5)
check('a picture as it moves', len(pictures) > 10, True)


def at(moment):
    found = next(p for p in pictures if p['start'] - 1e-6 <= moment < p['end'] - 1e-6)
    return (found['x'] + found['width'] / 2) / 1280, alpha(QImage(found['path']))


x, a = at(2.0)
near('a second in: half faded in', a / a0, 0.5, 0.06)
near('and a quarter of its way', x - x0, 0.05, 0.01)
x, a = at(4.6)
near('later: opaque', a / a0, 1.0)
near('and nearly there', x - x0, 0.18, 0.015)

print('the settings dialog')
cue = title()
session.SUBTITLE = Subtitle(segments=[cue])
cue = session.SUBTITLE.segments[0]
session.SUBTITLE.position = 2.0
dialog = TitleSettingsDialog(cue)
check('nothing said: not moved, opaque', [dialog.margin_spins[key].value() for key in ('x', 'y', 'opacity')], [0.0, 0.0, 100.0])
dialog.margin_spins['x'].setValue(12)
dialog.margin_spins['opacity'].setValue(40)
check('set', (cue.get('offset'), cue.get('opacity')), ({'x': 12.0}, 0.4))
dialog.margin_keys['opacity'].click()
check('its key put at the playhead', [(key['t'], key['value']) for key in keyframes.of(cue)[appearance.OPACITY]], [(1.0, 0.4)])
session.SUBTITLE.position = 3.0
dialog.margin_spins['opacity'].setValue(90)
check('changed further on: another key', [(key['t'], key['value']) for key in keyframes.of(cue)[appearance.OPACITY]],
      [(1.0, 0.4), (2.0, 0.9)])
dialog.reset()
check('Reset: none of it', [key for key in ('offset', 'opacity', 'animation') if key in cue], [])

print()
print('ALL PASS' if not fails else f'FAILED: {fails}')
sys.exit(1 if fails else 0)
