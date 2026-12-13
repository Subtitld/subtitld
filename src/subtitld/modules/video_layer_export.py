"""Video layers in an exported video (VIDEO_LAYERS_PLAN.md, M5).

The layers whose render is made (its key now ready in the store, as the
preview draws them) go into the burned-in export as a clear picture track,
laid over the video under the subtitles and titles: a frame for each of the
video's frames a layer changes, its layers' patches drawn on it lowest
first, held for that frame; nothing between them. Like the subtitles'
track (burned_video.concat_list), an FFmpeg concat list of PNGs.

The patches were made in the colours the preview shows the picture in
(video_layers.picture_colors); the track is turned back into the video's
YUV by the same matrix and range before it is laid over, and the video is
tagged with them (video_tag), so a patch that copies the picture leaves it
as it was, and the frames no layer changes keep their pixels.

A layer that is not made, or out of date, is left out, as the preview
leaves it out; `left_out()` counts them for the export dialog to say so.
"""

import os

from subtitld.modules import cue_kinds, video_layer_store, video_layers


def ready_layers(segments, video_path, rate=None):
    """[{'key', 'store', 'first', 'end', 'width', 'height'}] of the video
    layers of `segments` whose render is made for `video_path`, lowest
    layer first."""
    fingerprint = video_layers.media_fingerprint(video_path)
    store = video_layer_store.for_media(fingerprint)
    if store is None:
        return []
    rate = rate or video_layers.fps()
    out = []
    for cue in cue_kinds.video_layers(segments):
        if not cue.get('effect'):
            continue
        key = video_layers.render_key(cue, segments, fingerprint, rate)
        render = store.render(key)
        if render is None or render['state'] != video_layer_store.READY:
            continue
        out.append({'key': key, 'store': store, 'first': render['first'], 'end': render['end'],
                    'width': render['width'], 'height': render['height']})
    return out


def left_out(segments, video_path, rate=None):
    """How many video layers with an effect are not in `ready_layers()`."""
    with_effect = [cue for cue in cue_kinds.video_layers(segments) if cue.get('effect')]
    if not with_effect:
        return 0
    return len(with_effect) - len(ready_layers(segments, video_path, rate))


def has_layers(segments):
    """Whether `segments` has video layers with an effect at all."""
    return any(cue.get('effect') for cue in cue_kinds.video_layers(segments or []))


def layer_track(layers, size, fps, duration, folder, offset=0.0):
    """Write in `folder` the clear picture track of `layers` (ready_layers())
    on frames `size` (width, height) of a video `duration` seconds long that
    starts `offset` seconds into the media, and its concat list: its path,
    or None when no layer changes any of its frames."""
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QImage, QPainter
    width, height = int(size[0]), int(size[1])
    rate = float(fps)
    half = 0.5 / rate
    duration, offset = float(duration), float(offset)
    first_frame = max(0, int(round(offset * rate)) - 1)
    last_frame = int(round((offset + duration) * rate)) + 1
    frames = sorted({frame for layer in layers
                     for frame in layer['store'].frames(layer['key']) if first_frame <= frame <= last_frame})
    if not frames:
        return None
    blank = QImage(width, height, QImage.Format_ARGB32)
    blank.fill(Qt.transparent)
    blank_path = os.path.join(folder, 'layers_blank.png')
    blank.save(blank_path, 'PNG')
    entries = []          # (path, start, end) in the clip's time
    for frame in frames:
        begin = max(0.0, frame / rate - offset - half)
        end = min(duration, frame / rate - offset + half)
        if end <= begin:
            continue
        image = QImage(width, height, QImage.Format_ARGB32)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        drawn = False
        for layer in layers:
            found = layer['store'].patch(layer['key'], frame)
            if found is None or layer['width'] <= 0 or layer['height'] <= 0:
                continue
            x, y, w, h, codec, data = found
            picture = QImage.fromData(data, codec.upper())
            if picture.isNull():
                continue
            sx, sy = width / layer['width'], height / layer['height']
            painter.drawImage(QRectF(x * sx, y * sy, w * sx, h * sy), picture)
            drawn = True
        painter.end()
        if not drawn:
            continue
        path = os.path.join(folder, f'layers{frame:07d}.png')
        image.save(path, 'PNG', 80)
        entries.append((path, begin, end))
    if not entries:
        return None
    lines = ['ffconcat version 1.0']
    at = 0.0
    last = blank_path
    for path, begin, end in entries:
        if begin > at + 1e-6:
            lines += [f"file '{_quoted(blank_path)}'", f'duration {begin - at:.6f}']
        lines += [f"file '{_quoted(path)}'", f'duration {end - max(at, begin):.6f}']
        at = end
        last = path
    if duration > at + 1e-6:
        lines += [f"file '{_quoted(blank_path)}'", f'duration {duration - at:.6f}']
        last = blank_path
    # The concat demuxer takes the last file's duration only when it is
    # named again after it.
    lines.append(f"file '{_quoted(last)}'")
    listed = os.path.join(folder, 'layers.ffconcat')
    with open(listed, 'w', encoding='utf-8') as handle:
        handle.write('\n'.join(lines) + '\n')
    return listed


_COLORSPACES = {'bt709': 'bt709', 'bt601': 'smpte170m', 'bt2020': 'bt2020nc', 'smpte240m': 'smpte240m',
                'fcc': 'fcc'}


def video_tag(colors):
    """The filter that tags the video with the matrix and range it is read
    with. FFmpeg 8 brings an overlay to the colour space of the picture it
    is laid on: untagged, that is BT.601, and an HD video's layers came out
    in the wrong colours (seen 2026-12-12). Tagged, nothing is converted,
    and the file written says how to read it, as the preview read it."""
    return f"setparams=colorspace={_COLORSPACES.get(colors['matrix'], 'bt709')}:range={colors['range']}"


def to_video_colors(colors):
    """The filter that turns the layer track (RGBA) into the video's YUV by
    the matrix and range the preview read it with, its clear parts kept."""
    return (f"format=rgba,scale=out_color_matrix={colors['matrix']}:out_range={colors['range']},"
            f"format=yuva444p")


def _quoted(path):
    return path.replace("'", "'\\''")
