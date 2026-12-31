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

An export lays the renders made at the video's own size (`full`; made for
it first by video_layer_render.make_full()), the dialog's preview those
the preview shows. A layer that is not made, or out of date, is left out,
as the preview leaves it out; `left_out()` counts them for the export
dialog to say so.
A layer with a mask is laid through it (modules.video_layer_masks), in the
track and in its clip; masks themselves are not layers here.

For a video editor's project (M7, modules.project_export), each layer
made is a clip of its own instead (`write_clip`): the layer's frames, clear
where it changes nothing, as long as its render, for the editor to lay over
the video on a track of its own. ProRes 4444 for the programs of the
Apple world (Final Cut Pro, DaVinci Resolve), QuickTime Animation for the
ones that read with FFmpeg (Kdenlive, Shotcut, OpenShot); both keep the
clear parts clear.
"""

import os
import subprocess
import tempfile
import shutil

from subtitld.modules import (cue_kinds, video_layer_chain, video_layer_masks, video_layer_place, video_layer_store,
                              video_layers)


@video_layers.one_pass()
def ready_layers(segments, video_path, rate=None, full=False):
    """[{'key', 'store', 'first', 'end', 'width', 'height', 'matte', 'place'}]
    of the picture layers of `segments` whose render is made for
    `video_path`, lowest layer first; 'matte' is the video_layer_masks.Matte
    a masked one is laid through, None for one with no mask; 'place' the
    video_layer_place.Placement of one that moves, else None. `full`: the renders at
    the video's own size, else the preview's (or the video's own size's,
    when only that one is made)."""
    fingerprint = video_layers.media_fingerprint(video_path)
    store = video_layer_store.for_media(fingerprint)
    if store is None:
        return []
    rate = rate or video_layers.fps()
    out = []
    for cue in cue_kinds.picture_layers(segments):
        if not video_layer_chain.has_effects(cue):
            continue
        # The preview's size, or the video's own when only that one is made.
        for size in ((True,) if full else (False, True)):
            key = video_layers.render_key(cue, segments, fingerprint, rate, full=size)
            render = store.render(key)
            if render is not None and render['state'] == video_layer_store.READY:
                break
        else:
            continue
        out.append({'key': key, 'store': store, 'first': render['first'], 'end': render['end'],
                    'width': render['width'], 'height': render['height'],
                    'matte': video_layer_masks.matte_for(cue, segments, rate, store, fingerprint, full=size),
                    'place': video_layer_place.placement_for(cue, rate)})
    return out


@video_layers.one_pass()
def left_out(segments, video_path, rate=None):
    """How many video layers with an effect cannot go into an export: not
    made at the video's own size, and their pile cannot be made here (an
    effect of it is not on this computer). The others are made for it."""
    from subtitld.modules import video_layer_render
    fingerprint = video_layers.media_fingerprint(video_path)
    store = video_layer_store.for_media(fingerprint)
    rate = rate or video_layers.fps()

    def made(cue):
        return store is not None and store.ready(video_layers.render_key(cue, segments, fingerprint, rate, full=True))

    return sum(1 for cue in cue_kinds.picture_layers(segments)
               if video_layer_chain.has_effects(cue) and not made(cue)
               and isinstance(video_layer_render.steps_of(cue), str))


def has_layers(segments):
    """Whether `segments` has video layers with an effect at all."""
    return any(video_layer_chain.has_effects(cue) for cue in cue_kinds.picture_layers(segments or []))


def picture_area(size, video_size):
    """Where a video `video_size` lies on a frame `size` of another shape:
    (x, y, width, height), whole and in the middle. None when it fills the
    frame, or its size is not known."""
    if not size or not video_size or not all(video_size):
        return None
    width, height = size
    scale = min(width / video_size[0], height / video_size[1])
    across, down = video_size[0] * scale, video_size[1] * scale
    if width - across < 2 and height - down < 2:          # a size rounded to whole pixels
        return None
    return ((width - across) / 2, (height - down) / 2, across, down)


def layer_track(layers, size, fps, duration, folder, offset=0.0, area=None, early=None,
                progress=lambda value: None):
    """Write in `folder` the clear picture track of `layers` (ready_layers())
    on frames `size` (width, height) of a video `duration` seconds long that
    starts `offset` seconds into the media, and its concat list: its path,
    or None when no layer changes any of its frames. `fps` is the rate the
    layers were made at; `area` (x, y, width, height) where the video's
    picture lies on a frame of another shape (picture_area()). Each frame
    is held from `early` seconds before its time (half a frame, else), so
    that a time a rounding away from it still finds it. `progress` is told
    how far it is, 0 to 1."""
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QImage, QPainter
    width, height = int(size[0]), int(size[1])
    left, top, across, down = area or (0, 0, width, height)
    rate = float(fps)
    early = 0.5 / rate if early is None else early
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
    for number, frame in enumerate(frames):
        progress(number / len(frames))
        begin = max(0.0, frame / rate - offset - early)
        end = min(duration, (frame + 1) / rate - offset - early)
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
            if layer.get('place') is not None:
                # Where it is laid at this frame (modules.video_layer_place).
                picture, x, y = layer['place'].lay(picture, x, y, frame, layer['width'], layer['height'])
                if picture is None:
                    continue
                w, h = picture.width(), picture.height()
            if layer.get('matte') is not None:
                # Laid through its mask (modules.video_layer_masks), as the preview shows it.
                picture = layer['matte'].apply(picture, x, y, frame, layer['width'], layer['height'])
                if picture is None:
                    continue
            sx, sy = across / layer['width'], down / layer['height']
            painter.drawImage(QRectF(left + x * sx, top + y * sy, w * sx, h * sy), picture)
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


# The primaries and transfer that go with a matrix, for the clips tagged with all three.
_PRIMARIES = {'bt709': 'bt709', 'bt601': 'smpte170m'}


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


def clear_to_colors(colors, pix_fmt):
    """The filter that turns a clear picture (RGBA) into `pix_fmt`, a YUV
    one, by the video's matrix and tagged with it, so that laid over the
    video it is read as the video is."""
    space = _COLORSPACES.get(colors['matrix'], 'bt709')
    tags = f'colorspace={space}:range=tv'
    if colors['matrix'] in _PRIMARIES:
        tags += f":color_primaries={_PRIMARIES[colors['matrix']]}:color_trc={_PRIMARIES[colors['matrix']]}"
    return (f"format=rgba,scale=out_color_matrix={colors['matrix']}:out_range=tv,"
            f"format={pix_fmt},setparams={tags}")


# How each kind of clip is written: its encoder and what it is made of.
CLIP_CODECS = {
    'prores': ['-c:v', 'prores_ks', '-profile:v', '4', '-vendor', 'apl0', '-pix_fmt', 'yuva444p10le'],
    'qtrle': ['-c:v', 'qtrle', '-pix_fmt', 'argb'],
}


def write_clip(layer, size, rate, path, codec='qtrle', colors=None):
    """Write the video layer `layer` (one of ready_layers()) at `path` as a
    clip of its own (a .mov): `size` (width, height) frames at `rate`, from
    its render's first frame to its last, clear where it changes nothing.
    `colors` ({'matrix', 'range'}, video_layers.picture_colors) are the
    video's, which a ProRes clip is turned into and tagged with, so it is
    read back as the picture the patches were made from. Returns `path`, or
    None when the layer changes none of its frames."""
    from subtitld.modules import session
    rate = float(rate)
    count = max(1, int(layer['end']) - int(layer['first']))
    folder = tempfile.mkdtemp(prefix='subtitld_layer_clip_')
    try:
        listed = layer_track([layer], size, rate, count / rate, folder, offset=int(layer['first']) / rate)
        if listed is None:
            return None
        command = [str(session.FFMPEG_EXECUTABLE), '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', listed]
        if codec == 'prores':
            colors = colors or {'matrix': 'bt709', 'range': 'tv'}
            # Tagged in the picture: ProRes keeps the tags its frames carry, not those asked of the output.
            command += ['-vf', clear_to_colors(colors, 'yuva444p10le')]
        else:
            command += ['-vf', 'format=rgba']
        command += ['-r', _rate_text(rate), '-fps_mode', 'cfr', '-frames:v', str(count)] + CLIP_CODECS[codec]
        command += ['-an', '-f', 'mov', f'{path}.part']
        run = subprocess.run(command, capture_output=True, text=True, startupinfo=session.STARTUPINFO, check=False)
        if run.returncode != 0:
            raise RuntimeError(run.stderr.strip()[-400:] or 'FFmpeg could not write the clip')
        os.replace(f'{path}.part', path)
        return path
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _rate_text(rate):
    """`rate` as FFmpeg takes it: 30000/1001 for 29.97."""
    from subtitld.modules import project_export
    fraction = project_export.rate_of(rate)
    return f'{fraction.numerator}/{fraction.denominator}'


def _quoted(path):
    return path.replace("'", "'\\''")
