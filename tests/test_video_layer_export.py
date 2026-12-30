"""Video layers in exported video (VIDEO_LAYERS_PLAN.md, M5): the layers made are burned in under the
subtitles, on their very frames, in the video's own colours (a patch that copies the picture leaves it as
it was, on HD and SD); those not made or out of date are left out and counted; the video and its layers
alone, without the subtitles; and the export dialog's still, a few seconds cut out of the video.

Standalone script, like the other suites here; puts this checkout's src/ on the path itself.
"""
import os
import subprocess
import sys
import tempfile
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

from subtitld.modules import (bounce, config, cue_ids, cue_kinds, session, video_layer_export,  # noqa: E402
                              video_layer_store, video_layers, video_preview)
from subtitld.modules.segment import Subtitle  # noqa: E402

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def png(image):
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    image.save(buffer, 'PNG')
    return bytes(data)


def frame_pixels(path, frame, rect, colors):
    x, y, w, h = rect
    return subprocess.run(['ffmpeg', '-v', 'error', '-i', path, '-vf', f'select=eq(n\\,{frame}),'
                           f'{video_layers.rgb_filter(colors)},crop={w}:{h}:{x}:{y}', '-frames:v', '1',
                           '-f', 'rawvideo', '-pix_fmt', 'rgba', '-'], capture_output=True).stdout


def differ(a, b):
    """The largest difference of colour between two RGBA pictures."""
    if len(a) != len(b) or not a:
        return 999
    return max(abs(p - q) for i, (p, q) in enumerate(zip(a, b)) if i % 4 != 3)


def mean(raw):
    pixels = len(raw) // 4
    return tuple(round(sum(raw[i::4][:pixels]) / pixels) for i in range(3))


session.CONFIG = config.Config()
folder = tempfile.mkdtemp()
RECT = (64, 32, 96, 48)                     # in a 320x180 picture; scaled for the HD one
for name, size in (('sd', '320x180'), ('hd', '1280x720')):
    path = os.path.join(folder, f'{name}.mp4')
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', f'testsrc2=size={size}:rate=25:duration=2',
                    '-pix_fmt', 'yuv420p', path], check=True)

for name in ('sd', 'hd'):
    video = os.path.join(folder, f'{name}.mp4')
    width, height = video_layers.picture_size(video)
    scale = width // 320
    rect = tuple(value * scale for value in RECT)
    colors = video_layers.picture_colors(video)
    print(f'{name} ({width}x{height}, {colors["matrix"]})')
    session.VIDEO = {'filepath': video, 'framerate': 25.0, 'duration': 2.0, 'width': width, 'height': height}
    region = {'x': rect[0] / width, 'y': rect[1] / height, 'w': rect[2] / width, 'h': rect[3] / height}
    copy = cue_kinds.new_video_layer(0.4, 0.8, layer=1, effect='mock/copy', region=region)
    red = cue_kinds.new_video_layer(1.0, 1.4, layer=1, effect='mock/red', region=region)
    stale = cue_kinds.new_video_layer(1.6, 1.8, layer=1, effect='mock/stale', region=region)
    line = {'start': 1.1, 'end': 1.3, 'text': 'Hi'}
    session.SUBTITLE = Subtitle(segments=cue_ids.ensure_ids([copy, red, stale, line]))
    copy, red, stale, line = session.SUBTITLE.segments
    fingerprint = video_layers.media_fingerprint(video)
    store = video_layer_store.for_media(fingerprint)
    segments = session.SUBTITLE.segments
    # A layer whose patches are the picture itself, cut by FFmpeg as the preview shows it.
    key = video_layers.render_key(copy, segments, fingerprint, 25.0, full=True)
    store.begin(key, 'mock/copy', 25.0, width, height, 10, 20)
    for frame in range(10, 20):
        raw = frame_pixels(video, frame, rect, colors)
        image = QImage(raw, rect[2], rect[3], rect[2] * 4, QImage.Format_RGBA8888).copy()
        store.add(key, frame, rect, png(image))
    store.finish(key, copy['id'])
    # A layer of red boxes, frames 25 to 34.
    key = video_layers.render_key(red, segments, fingerprint, 25.0, full=True)
    store.begin(key, 'mock/red', 25.0, width, height, 25, 35)
    box = QImage(rect[2], rect[3], QImage.Format_ARGB32)
    box.fill(QColor('#ffff0000'))
    for frame in range(25, 35):
        store.add(key, frame, rect, png(box))
    store.finish(key, red['id'])
    # One made, then changed: out of date.
    key = video_layers.render_key(stale, segments, fingerprint, 25.0, full=True)
    store.begin(key, 'mock/stale', 25.0, width, height, 40, 45)
    for frame in range(40, 45):
        store.add(key, frame, rect, png(box))
    store.finish(key, stale['id'])
    stale['effects'][0]['settings'] = {'changed': True}

    check('the layers made', len(video_layer_export.ready_layers(segments, video, full=True)), 2)
    check('one left out', video_layer_export.left_out(segments, video), 1)

    out = os.path.join(folder, f'{name}.mkv')
    bounce.write_captioned_video(video, out, 'BURN MKV', {'video_codec': 'ffv1'}, segments, session.VIDEO)
    # A copy goes through 4:2:0 again: its sharp colour edges move a little, the rest does not.
    got, want = frame_pixels(out, 15, rect, colors), frame_pixels(video, 15, rect, colors)
    gaps = sorted(abs(p - q) for i, (p, q) in enumerate(zip(got, want)) if i % 4 != 3)
    check('a copy of the picture leaves it as it was', (len(got) == len(want), sum(gaps) / len(gaps) < 2.0,
                                                        gaps[len(gaps) // 2] <= 1), (True, True, True))
    near = (rect[0] + rect[2] + 8, rect[1], 16, 16)
    check('and the picture around it', differ(frame_pixels(out, 15, near, colors),
                                              frame_pixels(video, 15, near, colors)) <= 3, True)
    check('red on its first frame', mean(frame_pixels(out, 25, rect, colors))[0] > 230 and
          mean(frame_pixels(out, 25, rect, colors))[1] < 25, True)
    check('red on its last', mean(frame_pixels(out, 34, rect, colors))[0] > 230, True)
    check('not on the frame before', differ(frame_pixels(out, 24, rect, colors),
                                            frame_pixels(video, 24, rect, colors)) <= 3, True)
    check('nor the one after', differ(frame_pixels(out, 35, rect, colors),
                                      frame_pixels(video, 35, rect, colors)) <= 3, True)
    check('out of date: left out', differ(frame_pixels(out, 42, rect, colors),
                                          frame_pixels(video, 42, rect, colors)) <= 3, True)
    centre = (width // 2 - 4 * scale, height - 30 * scale, 8 * scale, 8 * scale)
    check('subtitles over them still drawn', differ(frame_pixels(out, 30, (0, 0, width, height), colors),
                                                    frame_pixels(video, 30, (0, 0, width, height), colors)) > 50,
          True)

    alone = os.path.join(folder, f'{name}_alone.mkv')
    bounce.write_captioned_video(video, alone, 'BURN MKV', {'video_codec': 'ffv1', 'subtitles': False}, segments,
                                 session.VIDEO)
    without_box = [frame_pixels(alone, 30, (0, 0, width, height), colors),
                   frame_pixels(video, 30, (0, 0, width, height), colors)]
    inside = frame_pixels(alone, 30, rect, colors)
    check('the video and its layers alone: the red box', mean(inside)[0] > 230, True)
    # Everything but the box as the video: compare a row above the box.
    row = (0, max(0, rect[1] - 4 * scale), width, 2)
    check('and no subtitle', differ(frame_pixels(alone, 30, row, colors), frame_pixels(video, 30, row, colors)) <= 3,
          True)
    try:
        bounce.write_captioned_video(video, alone, 'BURN MKV', {'video_codec': 'ffv1', 'subtitles': False,
                                                                'video_layers': False}, segments, session.VIDEO)
        check('nothing to burn in: refused', False, True)
    except ValueError:
        check('nothing to burn in: refused', True, True)
    plain = os.path.join(folder, f'{name}_plain.mkv')
    bounce.write_captioned_video(video, plain, 'BURN MKV', {'video_codec': 'ffv1', 'video_layers': False}, segments,
                                 session.VIDEO)
    check('layers not asked for: left out', differ(frame_pixels(plain, 26, rect, colors),
                                                   frame_pixels(video, 26, rect, colors)) <= 3, True)

print('the export dialog\'s still')
still = os.path.join(folder, 'still.png')
video_preview.still('BURN MP4', {}, list(session.SUBTITLE.segments), line, 1.2, still)
image = QImage(still)
inside = image.copy(rect[0], rect[1], rect[2], rect[3])
check('the layer in it, where it is', inside.pixelColor(rect[2] // 2, rect[3] // 2).red() > 200 and
      inside.pixelColor(rect[2] // 2, rect[3] // 2).green() < 60, True)

print('an alpha export leaves them out')
clear = os.path.join(folder, 'clear.mkv')
bounce.write_captioned_video(video, clear, 'ALPHA MKV', {'video_codec': 'ffv1', 'width': 320, 'height': 180},
                             segments, session.VIDEO)
check('written', os.path.getsize(clear) > 0, True)

print('the export dialog')
import time  # noqa: E402
from subtitld.interface.export_dialog import ExportDialog  # noqa: E402
dialog = ExportDialog(initial_category='video')
panel = dialog.video_panel
panel.choose('BURN MKV')
dialog.show()
check('its choices, and the layers left out', (panel.video_layers_check.isVisible(),
                                               panel.burn_subtitles_check.isVisible(),
                                               panel.video_layers_note.isVisible(),
                                               '1' in panel.video_layers_note.text()), (True, True, True, True))
check('both, at first', {k: v for k, v in panel.export_choices()[1].items() if k in ('video_layers', 'subtitles')},
      {'video_layers': True, 'subtitles': True})
panel.burn_subtitles_check.setChecked(False)
check('the last one ticked stays', (panel.video_layers_check.isEnabled(), panel.burn_subtitles_check.isEnabled()),
      (False, True))
check('the video and its layers alone', (panel.export_choices()[1]['subtitles'], panel.style_override.isVisible()),
      (False, False))
panel.video_layers_check.setChecked(False)
check('neither (from another project): the subtitles go in', (panel.burn_subtitles_check.isEnabled(),
                                                    panel.export_choices()[1]['subtitles'],
                                                    panel.video_layers_note.isVisible()), (False, True, False))
panel.choose('ALPHA MKV')
check('alone on a clear picture: not offered', (panel.video_layers_check.isVisible(),
                                                'video_layers' in panel.export_choices()[1]), (False, False))
dialog.done(0)
session.SUBTITLE = Subtitle(segments=[{'start': 0, 'end': 1, 'text': 'x'}])
dialog = ExportDialog(initial_category='video')
dialog.video_panel.choose('BURN MP4')
dialog.show()
check('a project with none: not offered', dialog.video_panel.video_layers_check.isVisible(), False)
dialog.done(0)
# Let the dialogs' stills, drawn in the background, finish before the end.
deadline = time.monotonic() + 120
while video_preview._running and time.monotonic() < deadline:
    for thread in list(video_preview._running):
        thread.wait(100)
    app.processEvents()
print('stills still drawn:', len(video_preview._running))

print()
print('FAILED: ' + ', '.join(fails) if fails else 'ALL PASS')
sys.exit(1 if fails else 0)
