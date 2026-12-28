"""Draws one title and times it. Same script for this source, 26.12's and
Haiku: PYTHONPATH says which.

    bench.py export THEME.html [OUT folder]    every frame of a 25 fps export
    bench.py preview THEME.html                played once, never drawn before
Prints one JSON line."""
import hashlib, json, os, sys, tempfile, time
from pathlib import Path
_work = tempfile.mkdtemp()
for name in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[name] = _work
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6 import QtWebEngineWidgets  # noqa: F401
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication
from subtitld.interface import subtitle_pictures, subtitle_renderer
from subtitld.modules import config, session, themes
from subtitld.modules.segment import Segment, Subtitle

FPS, SIZE = 25, tuple(int(n) for n in os.environ.get('SIZE', '1920x1080').split('x'))
mode, path = sys.argv[1], Path(sys.argv[2])
app = QApplication([])
session.CONFIG = config.Config(Path(_work) / 'bench.config')
session.SUBTITLE = Subtitle(segments=[])
session.VIDEO = {'framerate': FPS, 'width': SIZE[0], 'height': SIZE[1]}
theme = themes.load(path)
if not theme.builtin:
    themes.carry({path.name: path.read_bytes()})
SVG = 'data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAxMCAxMCI+PGNpcmNsZSBjeD0iNSIgY3k9IjUiIHI9IjUiIGZpbGw9IiNlNWE4MjMiLz48L3N2Zz4='
slots = {s['key']: SVG if s['type'] == 'image' else ['Ana Lima', 'Rui Costa', 'Eva Melo'] if s['type'] == 'list' else 'Field reporter'
         for s in theme.slots if s['key'] != 'main'}
intro, outro = theme.timing['intro'] / 1000, theme.timing['outro'] / 1000
lead = 2.0 if mode == 'preview' else 0.0
start, end = lead, lead + intro + outro + 1.0
title = Segment({'kind': 'title', 'start': start, 'end': end, 'text': 'Neon midnight city stories',
                 'title_theme': theme.id, 'title_slots': slots, 'title_settings': {}})
session.SUBTITLE.segments = [title]
result = {'title': path.stem, 'mode': mode}
renderer = subtitle_renderer.SubtitleRenderer(disk_cache=None)
renderer.size, renderer.fps = SIZE, FPS
LIMIT = float(os.environ.get('LIMIT', 40))


def wait(ms):
    loop = QEventLoop(); QTimer.singleShot(ms, loop.quit); loop.exec()


style = renderer._style()
# The helper and Chromium started, and the title's own views made: not timed here.
began = time.perf_counter()
warm = Segment(dict(title, text='Warm up', start=1000.0, end=1000.0 + end - start))
warm_key = renderer._job(warm, 1000.0 + intro, *style)[0]
while warm_key not in renderer.cache and time.perf_counter() - began < 120:
    renderer.layers([warm], 1000.0 + intro); wait(20)
result['start_s'] = round(time.perf_counter() - began, 2)

if mode == 'export':
    moments = subtitle_pictures.moments(title, FPS)
    out = Path(sys.argv[3]) if len(sys.argv) > 3 else None
    if out:
        out.mkdir(parents=True, exist_ok=True)
    began, saving, drawn, pixels = time.perf_counter(), 0.0, 0, 0
    digests = []
    for first in range(0, len(moments), subtitle_pictures.BATCH):
        batch = moments[first:first + subtitle_pictures.BATCH]
        keys = [renderer._job(title, at, *style)[0] for at, _a, _b in batch]
        while not all(key in renderer.cache for key in keys):
            for at, _a, _b in batch:
                renderer.layers([title], at)
            wait(5)
            if time.perf_counter() - began > LIMIT * 3:
                sys.exit(f'{path.stem}: gave up')
        for number, key in enumerate(keys, first):
            rect, image = renderer.cache[key]
            drawn += 1
            if image is None:
                digests.append(None); continue
            t = time.perf_counter()
            pixels += image.width() * image.height()
            image.save(str((out or Path(_work)) / f'{number:04d}.png'), 'PNG')
            saving += time.perf_counter() - t
            digests.append(hashlib.sha1(bytes(image.constBits())).hexdigest()[:12] + f' {rect.x():.4f} {rect.y():.4f}')
        for key in set(keys):
            gone = renderer.cache.pop(key)[1]
            renderer.bytes -= gone.sizeInBytes() if gone is not None else 0
        if time.perf_counter() - began > LIMIT:
            break
    spent = time.perf_counter() - began
    result.update(frames=drawn, of=len(moments), fps=round(drawn / spent, 1), png_ms=round(saving / drawn * 1000, 1),
                  draw_fps=round(drawn / (spent - saving), 1), megapixels=round(pixels / drawn / 1e6, 2))
    if out:
        (out / 'digests.json').write_text(json.dumps(digests))
else:
    # As the player asks: a frame at each tick, two seconds before the title on.
    exact = shown = ticks = 0
    began = time.perf_counter()
    while (now := time.perf_counter() - began) < end:
        frame = int(now * FPS)
        at = frame / FPS
        renderer.prefetch([title], at, rate=1.0)
        if start <= at < end - 1e-6:
            ticks += 1
            key = renderer._picture_job(title, at, *style)[0]
            exact += key in renderer.cache
            shown += bool(renderer.layers([title], at, moving=True, rate=1.0)) or key in renderer.cache
        wait(max(1, int(((frame + 1) / FPS - (time.perf_counter() - began)) * 1000)))
    result.update(ticks=ticks, exact=round(exact / ticks, 2), something=round(shown / ticks, 2),
                  pace_ms=round(renderer.pace * 1000, 1))
print(json.dumps(result), flush=True)
renderer.close()
sys.stdout.flush(); os._exit(0)
