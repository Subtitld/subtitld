"""What moves in the middle of a title, told by the page (needs the scratch
copy whose host.js reports it). detect.py N/M THEME.html..."""
import json, os, sys, tempfile, time
from pathlib import Path
_work = tempfile.mkdtemp()
for name in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[name] = _work
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6 import QtWebEngineWidgets  # noqa: F401
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication
from subtitld.interface import subtitle_renderer
from subtitld.modules import config, session, themes
from subtitld.modules.segment import Segment, Subtitle
app = QApplication([])
session.CONFIG = config.Config(Path(_work) / 'c.config')
session.SUBTITLE = Subtitle(segments=[])
session.VIDEO = {'framerate': 25, 'width': 960, 'height': 540}
shard, shards = (int(n) for n in sys.argv[1].split('/'))
renderer = subtitle_renderer.SubtitleRenderer(disk_cache=None)
renderer.size, renderer.fps = (960, 540), 25
for path in map(Path, sys.argv[2:][shard::shards]):
    try:
        theme = themes.load(path)
    except themes.ThemeError as error:
        print(json.dumps([path.name, 'refused', str(error)[:80]])); continue
    if theme.kind != 'title' or not theme.timing:
        continue
    if not theme.builtin:
        themes.carry({path.name: path.read_bytes()})
    slots = {s['key']: ['Ana Lima', 'Rui Costa'] if s['type'] == 'list' else 'Field reporter' for s in theme.slots
             if s['key'] != 'main' and s['type'] != 'image'}
    intro, outro = theme.timing['intro'], theme.timing['outro']
    length = (intro + outro) / 1000 + 6
    title = Segment({'kind': 'title', 'start': 0, 'end': length, 'text': 'Neon midnight city', 'title_theme': theme.id,
                     'title_slots': slots, 'title_settings': {}})
    style = renderer._style()
    key = renderer._job(title, intro / 1000 + 1, *style)[0]
    began = time.perf_counter()
    while key not in renderer.cache and time.perf_counter() - began < 15:
        renderer.layers([title], intro / 1000 + 1)
        loop = QEventLoop(); QTimer.singleShot(15, loop.quit); loop.exec()
    moves = getattr(renderer, 'moves', {}).get(key)
    if not moves:
        print(json.dumps([path.name, 'no answer', ''])); continue
    late = {}
    for name, end in moves['ends']:
        if end > intro + 1:
            late[name] = max(late.get(name, 0), round(end - intro))
    loops = {name: [period, delay] for name, period, delay in moves['loops']}
    print(json.dumps([path.name, 'moves' if late or loops else 'still', {'past the intro, ms': late, 'loops': loops, 'middle': 6000}]), flush=True)
sys.stdout.flush(); os._exit(0)
