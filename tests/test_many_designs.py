"""Many designs one after another: titles each with a theme of its own, as the
title editor makes them, are all drawn, however many there are (the helper
that draws them keeps a few at a time: subtitle_render_worker).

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
try:
    from PySide6 import QtWebEngineWidgets  # noqa: F401  (before the application)
except ImportError:
    print('ALL PASS (no QtWebEngine: nothing drawn)')
    sys.exit(0)
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.interface import subtitle_pictures, subtitle_renderer
from subtitld.modules import config, session, themes
from subtitld.modules.segment import Segment, Subtitle

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}'[:220] + ('' if ok else f'   (want {want!r})'), flush=True)
    if not ok:
        fails.append(name)


session.CONFIG = config.Config(Path(tempfile.mkdtemp()) / 'c.config')
session.SUBTITLE = Subtitle(segments=[])
session.VIDEO = {'framerate': 10}
SIZE, FPS, WAIT = (640, 360), 10, 20.0
THEME = '''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Design</title>
<script type="application/json" id="subtitld-theme">
{"format": 1, "id": "test.design%(n)d", "kind": "%(kind)s", "name": "Design %(n)d", "version": "26.12.1",
 "min_subtitld": "26.12", %(timing)s"slots": [{"key": "main", "type": "text", "label": "Text"}], "fields": []}
</script>
<style>
  #card { background: %(colour)s; padding: 30px 60px; opacity: 1; %(moving)s }
  #text { margin: 0; font-size: 60px; color: #ffffff; }
  .theme-out #card { animation: card-out 200ms both; }
  @keyframes card-in { 0%% { opacity: 0; } }
  @keyframes card-out { 100%% { opacity: 0; } }
</style></head>
<body><div id="stage"><div id="card"><p id="text" data-slot="main">Text</p></div></div></body></html>
'''


def colour(n):
    """A colour of its own for each, told apart with room to spare."""
    return 40 + 60 * (n % 4), 40 + 60 * (n // 4 % 4), 40 + 60 * (n // 16 % 4)


def cues(count, moving=False, kind='title', together=False):
    """`count` cues, each in a design of its own, one after another (or all on screen at once)."""
    files = {}
    for n in range(count):
        files[f'test.design{n}.html'] = (THEME % {
            'n': n, 'kind': kind, 'colour': 'rgb(%d, %d, %d)' % colour(n),
            'timing': '"timing": {"intro": 300, "outro": 200}, ' if moving else '',
            'moving': 'animation: card-in 300ms both;' if moving else ''}).encode()
    themes.carry(files)
    check('every design is one Subtitld can use', themes.carried_problems, {})
    named = {'kind': 'title', 'title_slots': {}, 'title_settings': {}} if kind == 'title' else {}
    return [Segment({'start': n * (0.1 if together else 2), 'end': 100 if together else n * 2 + 2, 'text': 'Text',
                     'title_theme' if kind == 'title' else 'theme': f'test.design{n}', **named}) for n in range(count)]


def colour_of(image):
    pixel = image.convertToFormat(QImage.Format_RGBA8888).pixelColor(image.width() // 2, image.height() // 4)
    return pixel.red(), pixel.green(), pixel.blue()


def draw(segments, **more):
    """(the pictures, None), or (None, what went wrong)."""
    began = time.monotonic()
    try:
        return subtitle_pictures.draw(segments, SIZE, tempfile.mkdtemp(), wait=WAIT, **more), None
    except RuntimeError as error:
        return None, str(error)
    finally:
        print(f'  {time.monotonic() - began:.1f} s', flush=True)


for count in (1, 6, 8, 20):
    print(f'{count} designs, one after another')
    pictures, error = draw(cues(count))
    check('drawn in time', error, None)
    if not error:
        check('each in its own', [colour_of(QImage(p['path'])) for p in pictures], [colour(n) for n in range(count)])
    print(f'{count} designs that move, for a video')
    pictures, error = draw(cues(count, moving=True), fps=FPS)
    check('drawn in time', error, None)
    if not error:
        # The picture of the middle, over in between: 0.3 s after each comes in.
        middles = [next(p for p in pictures if p['start'] <= n * 2 + 1 < p['end']) for n in range(count)]
        check('each in its own', [colour_of(QImage(p['path'])) for p in middles], [colour(n) for n in range(count)])
        check('its intro, middle and outro', len(pictures), count * (3 + 1 + 2))

print('8 subtitles on screen at once, each in a theme of its own')
pictures, error = draw(cues(8, kind='subtitle', together=True))
check('measured and drawn in time', error, None)

print('8 designs on screen at once in the preview')
renderer = subtitle_renderer.SubtitleRenderer(disk_cache=None)
renderer.size, renderer.fps = SIZE, FPS
showing, deadline = cues(8, together=True), time.monotonic() + WAIT
while len(renderer.layers(showing, 5.0)) < 8 and time.monotonic() < deadline:
    subtitle_pictures._wait_a_little()
check('all there', len(renderer.layers(showing, 5.0)), 8)
renderer.close()
print('FAILED: %s' % fails if fails else 'ALL PASS')
sys.stdout.flush()
os._exit(1 if fails else 0)
