"""Video layer renders shared (VIDEO_LAYERS_PLAN.md, M6): a render as a file of its own (the same bytes for
the same render), read back on another computer, everything in it checked before any of it is kept; the
renders a project does not use cleared; and renders between co-editors: put on the project's media list
and announced when the media are shared, fetched by whoever lacks one (its layer "receiving" meanwhile),
and nothing listed when subtitld.cc does not take them.

Standalone script, like the other suites here; puts this checkout's src/ on the path itself.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
import zipfile
from pathlib import Path

_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from PySide6.QtCore import QBuffer, QByteArray, QIODevice  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
app = QApplication([])

from subtitld.modules import (collab_service, collab_state, config, cue_ids, cue_kinds, session,  # noqa: E402
                              video_layer_bundles, video_layer_render, video_layer_store, video_layers)
from subtitld.modules import subtitldcc_service as service  # noqa: E402
from subtitld.modules.segment import Subtitle  # noqa: E402

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def wait(condition, seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


def png(color, w=16, h=8):
    image = QImage(w, h, QImage.Format_ARGB32)
    image.fill(QColor(color))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    image.save(buffer, 'PNG')
    return bytes(data)


session.CONFIG = config.Config()
folder = tempfile.mkdtemp()
video = os.path.join(folder, 'clip.mp4')
subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=25:duration=2',
                '-pix_fmt', 'yuv420p', video], check=True)
session.VIDEO = {'filepath': video, 'framerate': 25.0, 'duration': 2.0, 'width': 320, 'height': 180}
layer = cue_kinds.new_video_layer(0.4, 0.8, layer=1, effect='mock/red', region={'x': .1, 'y': .1, 'w': .2, 'h': .2})
session.SUBTITLE = Subtitle(segments=cue_ids.ensure_ids([layer]))
layer = session.SUBTITLE.segments[0]
fingerprint = video_layers.media_fingerprint(video)
store = video_layer_store.for_media(fingerprint)
key = video_layers.render_key(layer, session.SUBTITLE.segments, fingerprint)
red, blue = png('#ffff0000'), png('#ff0000ff')


def make():
    store.begin(key, 'mock/red', 25.0, 320, 180, 10, 20)
    for frame in range(10, 20):
        store.add(key, frame, (32, 18, 16, 8), red if frame % 2 else blue)
    store.finish(key, layer['id'])


make()

print('a render as a file')
one, two = os.path.join(folder, 'one.svlr'), os.path.join(folder, 'two.svlr')
video_layer_bundles.write(store, key, one, fingerprint)
video_layer_bundles.write(store, key, two, fingerprint)
digest = lambda path: hashlib.sha256(Path(path).read_bytes()).hexdigest()  # noqa: E731
check('the same render, the same bytes', digest(one) == digest(two), True)
with zipfile.ZipFile(one) as bundle:
    check('each picture once', sorted(name.split('.')[-1] for name in bundle.namelist()),
          ['json', 'png', 'png'])
check('what it says it is', video_layer_bundles.peek(one), (key, fingerprint))
check('its name', video_layer_bundles.file_name(key), f'{key}.svlr')
try:
    video_layer_bundles.write(store, 'f' * 40, os.path.join(folder, 'none.svlr'), fingerprint)
    check('a render not made: not written', False, True)
except video_layer_bundles.BundleError:
    check('a render not made: not written', True, True)

print('read on another computer')
patches = {frame: store.patch(key, frame) for frame in range(10, 20)}
store.discard(key)
check('not here', video_layer_render.state(layer), video_layer_render.NOT_MADE)
made = []
video_layer_render.hub.made.connect(made.append)
video_layer_render.came(video_layer_bundles.bring_in(one))
check('read in, as it was', {frame: store.patch(key, frame) for frame in range(10, 20)} == patches, True)
check('its layer shows it at once', (video_layer_render.state(layer), made[-1:]), (video_layer_render.READY, [key]))
check('read again: left as it is', video_layer_bundles.bring_in(one), key)


def tampered(name, change):
    path = os.path.join(folder, f'{name}.svlr')
    with zipfile.ZipFile(one) as source:
        items = {item: source.read(item) for item in source.namelist()}
    about = json.loads(items['render.json'])
    change(about, items)
    items['render.json'] = json.dumps(about).encode()
    with zipfile.ZipFile(path, 'w') as bundle:
        for item, data in items.items():
            bundle.writestr(item, data)
    return path


def refused(name, path):
    try:
        video_layer_bundles.read(path)
        check(f'{name}: refused', False, True)
    except video_layer_bundles.BundleError as error:
        check(f'{name}: refused', bool(str(error)), True)


picture = lambda items: next(item for item in items if item.startswith('images/'))  # noqa: E731
refused('not one at all', Path(folder, 'junk.svlr').write_bytes(b'junk') and str(Path(folder, 'junk.svlr')))
refused('another format', tampered('format', lambda about, items: about.update(format='x')))
refused('a newer one', tampered('newer', lambda about, items: about.update(version=2)))
refused('a frame outside its own', tampered('frame', lambda about, items: about['frames'][0].__setitem__(0, 99)))
refused('a patch outside the picture', tampered('outside', lambda about, items: about['frames'][0].__setitem__(1, 315)))
refused('a picture not what it says', tampered('picture', lambda about, items: items.__setitem__(
    picture(items), b'\x89PNG\r\n\x1a\n' + b'0' * 40)))
refused('a name of its own', tampered('name', lambda about, items: items.__setitem__('../escape.png', red)))
refused('a key that is not one', tampered('key', lambda about, items: about.update(key='../../x')))
refused('one frame twice', tampered('twice', lambda about, items: about['frames'].append(about['frames'][0])))

print('clearing what the project does not use')
other = os.path.join(folder, 'other.svlr')
store.begin('a' * 40, 'mock/x', 25.0, 320, 180, 0, 5)
store.add('a' * 40, 1, (0, 0, 16, 8), red)
store.finish('a' * 40)
check('kept until cleared', store.ready('a' * 40), True)
store.clear(keep={key})
check('cleared, the project\'s kept', (store.ready('a' * 40), store.ready(key)), (False, True))

print('between co-editors')
calls, announced = [], []
REFUSE = {}


class FakeClient:
    def add_project_media(self, doc_id, **description):
        if REFUSE.get('kind'):
            raise RuntimeError('kind: "video_layer" is not a valid choice.')
        calls.append(('listed', description['kind'], description['name']))
        return dict(description, chunks=description['chunks'])

    def project_media_file(self, doc_id, file_hash):
        return dict(MEDIA[file_hash])

    def media_received(self, doc_id, file_hash, handle):
        calls.append(('received', file_hash))


MEDIA = {}
HOLDERS = set()
service.client = lambda token=None: FakeClient()
engine = types.SimpleNamespace(media={}, have_hashes=[], peers={}, holders=lambda h: ['p1'] if h in HOLDERS else [],
                               have=lambda hashes: (announced.append(list(hashes)),
                                                    setattr(engine, 'have_hashes', list(hashes))))
collab_service._connection = types.SimpleNamespace(engine=engine)


class FakeTransfers:
    def __init__(self):
        self.downloads = {}

    def download(self, media, destination):
        calls.append(('download', media['hash']))
        self.downloads[media['hash']] = types.SimpleNamespace(
            state='downloading', kind=media['kind'], size=media['size'], chunk_size=media['chunk_size'],
            chunks=media['chunks'], sources={'p1': media['size']}, destination=destination)

    def arrive(self, file_hash, source):
        download = self.downloads[file_hash]
        shutil.copy(source, download.destination)
        download.state = 'done'
        collab_service._received(file_hash, download.destination)


collab_service._transfers = FakeTransfers()
collab_state.STATE['doc'] = 'doc1'
collab_state.STATE['share_media'] = False
collab_service.sync_renders()
check('media not shared: renders not listed', calls, [])
collab_state.STATE['share_media'] = True
collab_service.sync_renders()
check('shared: the render listed, by its key', wait(lambda: calls), True)
check('as a video layer', calls[:1], [('listed', 'video_layer', key)])
bundle_hash = collab_service._renders.get(key)
check('and announced', bundle_hash in (announced[-1] if announced else []), True)
check('sent from its bundle', collab_service._shareable(bundle_hash) is not None, True)
listed = os.path.join(collab_service._render_folder(), video_layer_bundles.file_name(key))
check('the bundle the same as one written by hand', digest(listed), digest(one))

print('fetched by whoever lacks it')
MEDIA[bundle_hash] = {'hash': bundle_hash, 'kind': 'video_layer', 'name': key, 'size': os.path.getsize(listed),
                      'chunk_size': 4 * 2**20, 'chunks': ['c' * 64]}
engine.media = {bundle_hash: MEDIA[bundle_hash]}
saved = shutil.copy(listed, os.path.join(folder, 'sent.svlr'))
store.discard(key)
collab_service._renders.clear()
calls.clear()
HOLDERS.add(bundle_hash)
# One that just joined: nothing here has shown a layer or made a render, so the video's fingerprint is not
# known yet. The transfer ticks work it out.
video_layers._fingerprints.clear()
collab_service.sync_renders()
check('fingerprint unknown: nothing asked for yet', calls, [])
check('asked for', wait(lambda: (collab_service.sync_renders(), ('download', bundle_hash) in calls)[1]), True)
collab_service.sync_renders()
video_layer_render.forget_states()
check('its layer: receiving', video_layer_render.state(layer), video_layer_render.RECEIVING)
collab_service._transfers.arrive(bundle_hash, saved)
check('came: its layer shows it', video_layer_render.state(layer), video_layer_render.READY)
check('and this app can pass it on', collab_service._renders.get(key), bundle_hash)
check('asked once', [call for call in calls if call[0] == 'download'], [('download', bundle_hash)])

print('renders not shared')
collab_state.STATE['share_renders'] = False
store.discard(key)
calls.clear()
collab_service._render_asked.clear()
collab_service.sync_renders()
video_layer_render.forget_states()
check('off: nothing asked for, made here instead', (calls, video_layer_render.state(layer)),
      ([], video_layer_render.NOT_MADE))
collab_service._announce()
check('off: nothing announced', bundle_hash in announced[-1], False)
check('saved with the project', json.loads(collab_state.export()[collab_state.STATE_MEMBER])['share_renders'], False)
collab_state.STATE['share_renders'] = True
collab_service._renders.clear()
video_layer_bundles.bring_in(saved)

print('an older subtitld.cc')
other_layer = cue_kinds.new_video_layer(1.0, 1.2, layer=2, effect='mock/blue')
session.SUBTITLE.segments.append(other_layer)
cue_ids.ensure_ids(session.SUBTITLE.segments)
other_layer = session.SUBTITLE.segments[-1]
other_key = video_layers.render_key(other_layer, session.SUBTITLE.segments, fingerprint)
store.begin(other_key, 'mock/blue', 25.0, 320, 180, 25, 30)
store.add(other_key, 26, (0, 0, 16, 8), blue)
store.finish(other_key)
REFUSE['kind'] = True
calls.clear()
collab_service.sync_renders()
check('refused: kept here, not asked again', (wait(lambda: collab_service._renders_refused, 10), calls),
      (True, []))
collab_service._connection = None
collab_service._transfers = None
service.wait_for_calls()

print()
print('FAILED: ' + ', '.join(fails) if fails else 'ALL PASS')
sys.exit(1 if fails else 0)
