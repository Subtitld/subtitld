"""Video layers in a video editor's project (VIDEO_LAYERS_PLAN.md, M7): each layer made a clip of its own,
clear where it changes nothing, on a track for its layer number over the video's, in Kdenlive, Shotcut,
OpenShot and Final Cut Pro / DaVinci Resolve (FCPXML) projects; the clips of the Apple programs ProRes 4444,
the others' QuickTime Animation. A project played by melt (what Kdenlive and Shotcut play with) shows the
layers where the preview shows them and leaves the rest of the picture as it was.

Standalone script, like the other suites here; puts this checkout's src/ on the path itself.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

import numpy  # noqa: E402
from PySide6.QtCore import QBuffer, QByteArray, QIODevice  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
app = QApplication([])

from subtitld.modules import (config, cue_ids, cue_kinds, project_export, session, video_layer_store,  # noqa: E402
                              video_layers)
from subtitld.modules.segment import Subtitle  # noqa: E402

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def png(color, w, h):
    image = QImage(w, h, QImage.Format_ARGB32)
    image.fill(QColor(color))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    image.save(buffer, 'PNG')
    return bytes(data)


def probe(path, entries):
    run = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-count_frames', '-show_entries',
                          f'stream={entries}', '-of', 'json', path], capture_output=True, text=True, check=True)
    return json.loads(run.stdout)['streams'][0]


def frame_rgba(path, index, w, h):
    """Frame `index` of a clip, as RGBA."""
    run = subprocess.run(['ffmpeg', '-v', 'error', '-i', path, '-vf', f'select=eq(n\\,{index})', '-frames:v', '1',
                          '-fps_mode', 'passthrough', '-pix_fmt', 'rgba', '-f', 'rawvideo', '-'],
                         capture_output=True, check=True)
    return numpy.frombuffer(run.stdout, numpy.uint8).reshape(h, w, 4)


session.CONFIG = config.Config()
folder = tempfile.mkdtemp()
W, H, RATE = 320, 180, 25
video = os.path.join(folder, 'clip.mp4')
subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', f'testsrc2=size={W}x{H}:rate={RATE}:duration=3',
                '-f', 'lavfi', '-i', 'sine=frequency=440:duration=3', '-pix_fmt', 'yuv420p', '-shortest', video],
               check=True)
session.VIDEO = {'filepath': video, 'framerate': float(RATE), 'duration': 3.0, 'width': W, 'height': H}
cues = [cue_kinds.new_video_layer(0.4, 1.2, layer=1, effect='mock/red', region={'x': .1, 'y': .1, 'w': .2, 'h': .2}),
        cue_kinds.new_video_layer(1.0, 1.6, layer=2, effect='mock/blue'),
        cue_kinds.new_video_layer(2.0, 2.4, layer=1, effect='mock/never')]          # not made: left out
cues[0]['text'] = 'Logo'
subtitles = [{'start': 0.2, 'end': 2.8, 'text': 'Hello'}]
session.SUBTITLE = Subtitle(segments=cue_ids.ensure_ids(cues + subtitles))
segments = session.SUBTITLE.segments
fingerprint = video_layers.media_fingerprint(video)
store = video_layer_store.for_media(fingerprint)
by_effect = {cue['effects'][0]['id']: cue for cue in cue_kinds.video_layers(segments)}


def make(cue, first, end, rect, color, every=1):
    key = video_layers.render_key(cue, segments, fingerprint, full=True)
    store.begin(key, cue['effects'][0]['id'], float(RATE), W, H, first, end)
    for frame in range(first, end, every):
        store.add(key, frame, rect, png(color, rect[2], rect[3]))
    store.finish(key, cue['id'])
    return key


RED, BLUE = (32, 18, 64, 36), (200, 100, 40, 40)
make(by_effect['mock/red'], 10, 30, RED, '#ffff0000')
make(by_effect['mock/blue'], 25, 40, BLUE, '#ff0000ff', every=2)      # odd frames change nothing

print('the timeline')
timeline = project_export.collect(session.SUBTITLE, session.VIDEO, {}, None,
                                  {'video_layer': 'Camada {number}'})
check('tracks, the layers over the video',
      [(t.name, t.kind, t.layer) for t in timeline.tracks],
      [('Video', 'video', None), ('Camada 1', 'video', 1), ('Camada 2', 'video', 2), ('Audio', 'audio', None)])
clip = timeline.tracks[1].clips[0]
check('a layer from its render\'s first frame to its last', (clip.at, round(clip.length, 6), clip.name),
      (0.4, 0.8, 'Logo'))
check('the layer not made: left out', sum(len(t.clips) for t in timeline.tracks if t.layer), 2)
off = project_export.collect(session.SUBTITLE, session.VIDEO, {'video_layers': False}, None)
check('layers not asked for', [t.layer for t in off.tracks if t.layer], [])
no_video = project_export.collect(session.SUBTITLE, session.VIDEO, {'video': False}, None)
check('no video, no layers', [t.layer for t in no_video.tracks if t.layer], [])

print('Kdenlive: QuickTime Animation clips')
project = os.path.join(folder, 'k', 'p.kdenlive')
os.makedirs(os.path.dirname(project))
project_export.save(project, 'KDENLIVE', session.SUBTITLE, session.VIDEO, {'subtitles': False})
media = project_export.media_folder(project)
movs = sorted(f for f in os.listdir(media) if f.endswith('.mov'))
check('a clip a layer, beside the project', [m.split(' ')[0] for m in movs], ['Video', 'Video'])
first = os.path.join(media, next(m for m in movs if 'layer 1' in m))
second = os.path.join(media, next(m for m in movs if 'layer 2' in m))
found = probe(first, 'codec_name,pix_fmt,nb_read_frames,width,height')
check('Animation, with alpha, a frame each', (found['codec_name'], found['pix_fmt'], found['nb_read_frames'],
                                               found['width'], found['height']), ('qtrle', 'argb', '20', W, H))
picture = frame_rgba(first, 5, W, H)
x, y, w, h = RED
check('the patch where it is', picture[y + 5, x + 5].tolist(), [255, 0, 0, 255])
check('clear elsewhere', int(picture[150, 300, 3]), 0)
blank = frame_rgba(second, 1, W, H)
check('a frame the layer does not change: clear', int(blank[:, :, 3].max()), 0)
text = Path(project).read_text()
check('the clips in the project', all(os.path.basename(m) in text for m in movs), True)
check('their tracks named', ('Video layer 1' in text, 'Video layer 2' in text), (True, True))

print('played by melt')
if shutil.which('melt'):
    out = os.path.join(folder, 'melt_%03d.png')
    subprocess.run(['melt', '-quiet', project, 'in=0', 'out=45', '-consumer', f'avformat:{out}', 'vcodec=png',
                    'pix_fmt=rgb24'], capture_output=True, check=False, timeout=120)
    source = numpy.frombuffer(subprocess.run(
        ['ffmpeg', '-v', 'error', '-i', video, '-frames:v', '46', '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-'],
        capture_output=True, check=True).stdout, numpy.uint8).reshape(-1, H, W, 3)

    def shot(n):
        path = os.path.join(folder, f'melt_{n + 1:03d}.png')
        image = QImage(path).convertToFormat(QImage.Format_RGB888)
        return numpy.frombuffer(bytes(image.constBits()), numpy.uint8).reshape(H, image.bytesPerLine())[:, :W * 3] \
            .reshape(H, W, 3) if not image.isNull() else None

    at15, at5, at26, at27 = shot(15), shot(5), shot(26), shot(27)
    if at15 is None:
        check('melt wrote frames', False, True)
    else:
        check('layer 1 drawn at its time', at15[y + 5, x + 5].tolist(), [255, 0, 0])
        check('before it: the video', int(numpy.abs(at5[y + 5, x + 5].astype(int)
                                                     - source[5][y + 5, x + 5].astype(int)).max()) < 24, True)
        bx, by, bw, bh = BLUE
        check('layer 2 over the video, on its frames', at26[by + 5, bx + 5].tolist(), [0, 0, 255])
        check('a frame layer 2 does not change: the video', int(numpy.abs(
            at27[by + 5, bx + 5].astype(int) - source[27][by + 5, bx + 5].astype(int)).max()) < 24, True)
        check('outside the layers: the video', float(numpy.abs(
            at15[120:170, 10:100].astype(int) - source[15][120:170, 10:100].astype(int)).mean()) < 4, True)
else:
    print('  (melt not here)')

print('Shotcut')
project = os.path.join(folder, 's', 'p.mlt')
os.makedirs(os.path.dirname(project))
project_export.save(project, 'SHOTCUT', session.SUBTITLE, session.VIDEO, {'subtitles': False})
text = Path(project).read_text()
check('layer tracks over V1, each blended', (text.count('shotcut:video'), text.count('qtblend')), (3, 3))
if shutil.which('melt'):
    out = os.path.join(folder, 'shot_%03d.png')
    subprocess.run(['melt', '-quiet', project, 'in=15', 'out=15', '-consumer', f'avformat:{out}', 'vcodec=png',
                    'pix_fmt=rgb24'], capture_output=True, check=False, timeout=120)
    image = QImage(os.path.join(folder, 'shot_001.png'))
    check('played: layer 1 drawn', QColor(image.pixel(x + 5, y + 5)).name(), '#ff0000')

print('OpenShot')
project = os.path.join(folder, 'o', 'p.osp')
os.makedirs(os.path.dirname(project))
project_export.save(project, 'OPENSHOT', session.SUBTITLE, session.VIDEO, {})
data = json.loads(Path(project).read_text())
labels = [layer['label'] for layer in sorted(data['layers'], key=lambda layer: layer['number'])]
check('layers from the bottom up, the video layers on top', labels[-3:], ['Video', 'Video layer 1', 'Video layer 2'])
captioned = [c for c in data['clips'] if c['effects']]
check('the subtitles on the video\'s clip', [c['title'] for c in captioned], ['clip.mp4'])
layer_clips = [c for c in data['clips'] if c['title'].endswith('.mov')]
check('the layer clips, picture only, at their times', sorted((c['position'], c['has_audio']['Points'][0]['co']['Y'])
                                                                for c in layer_clips), [(0.4, 0.0), (1.0, 0.0)])

print('Final Cut Pro / DaVinci Resolve: ProRes 4444')
project = os.path.join(folder, 'r', 'p.fcpxml')
os.makedirs(os.path.dirname(project))
project_export.save(project, 'RESOLVE', session.SUBTITLE, session.VIDEO, {})
media = project_export.media_folder(project)
mov = os.path.join(media, sorted(f for f in os.listdir(media) if f.endswith('.mov'))[0])
found = probe(mov, 'codec_name,profile,pix_fmt,color_space,nb_read_frames')
check('ProRes 4444 with alpha (read back at 12 bits), tagged',
      (found['codec_name'], found['pix_fmt'], found.get('color_space')), ('prores', 'yuva444p12le', 'smpte170m'))
picture = frame_rgba(mov, 5, W, H)
check('the patch, its colour kept', [abs(a - b) <= 6 for a, b in zip(picture[y + 5, x + 5].tolist(),
                                                                       [255, 0, 0, 255])], [True] * 4)
check('clear elsewhere', int(picture[150, 300, 3]), 0)
from lxml import etree  # noqa: E402
tree = etree.parse(project)
from fractions import Fraction  # noqa: E402
lanes = [(c.get('lane'), Fraction(c.get('offset').rstrip('s'))) for c in tree.iter('asset-clip') if c.get('lane')]
check('over the video, lanes 1 and 2, at their times', sorted(lane for lane in lanes if int(lane[0]) > 0),
      [('1', Fraction(2, 5)), ('2', Fraction(1))])
check('the captions above them, the layers\' labels not among them',
      sorted((c.get('lane'), c.get('name')) for c in tree.iter('caption')), [('3', 'Hello')])
check('picture only', sorted({a.get('hasAudio') for a in tree.iter('asset') if a.get('name', '').startswith('Video')}),
      ['0'])

print('the export dialog')
from subtitld.interface import export_dialog  # noqa: E402
panel = export_dialog._ProjectPanel()
panel.choose('KDENLIVE')
check('offered', (panel.layers_check.isHidden(), panel.export_choices()[1]['video_layers']), (False, True))
panel.video_check.setChecked(False)
check('not without the video', (panel.layers_check.isHidden(), panel.export_choices()[1]['video_layers']),
      (True, False))
panel.video_check.setChecked(True)
panel.choose('AUDACITY')
check('not for an audio editor', panel.export_choices()[1]['video_layers'], False)

print()
print('FAILED: ' + ', '.join(fails) if fails else 'ALL PASS')
sys.exit(1 if fails else 0)
