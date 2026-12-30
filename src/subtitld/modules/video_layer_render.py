"""Making a video layer's render (VIDEO_LAYERS_PLAN.md, M4 and Effect piles).

The preview's renders are made by themselves (`Automatic`), one layer at a
time, lowest first, at most video_layers.PREVIEW_HEIGHT lines high; an
export has them made at the video's own size first (`make_full()`).

Making one, a `Job`:

1. Subtitld writes the stretch of picture the pile is to read as a lossless
   RGB video (FFV1): the layer's frames, in the colours the preview shows
   (video_layers.rgb_filter), at the render's size, cropped to the layer's
   region and a margin around it, with the renders of the layers below
   already laid over it (chained stacking). An effect never decodes the
   video itself. A pile whose effects do not read the picture (Fill) has
   none written.
2. For an effect that needs sound, the media's audio for the same frames, as
   a WAV.
3. Each effect of the pile in turn, first to last: one of Subtitld's own
   (modules.video_layer_builtin) here, an add-on's by asking it
   (`video.patch`) for patches and a patches.json. The picture an effect
   left is laid over the frames for the next one that reads them.
4. Each frame's patches, the effects' in order, are one patch; they go into
   the store under the layer's render key.

Frames show as they are finished: while the pile's last effect works, the
frames it has done go into the store at once (`Job._publish`), in order,
and the preview draws them (`frame_made`) though the render is not whole.
Subtitld's own effects hand them over by their `part` callback, an add-on's
in `partial` messages; one that sends none shows when it is whole. Masks
and full-size renders are used whole only. `Job.through` is the frame they
have come to: what the lane shows as made.

The frame on screen first: when the playhead is inside a layer that needs
a render, the preview's first job is a glimpse (`Job(glimpse=frame)`): that
frame alone, made the same way and kept as a render of its own
(`glimpse_key`), so the preview shows it in seconds; the whole layer's
render follows, and its glimpses go once it is made. The playhead moved to
a frame the render has not come to yet: a glimpse of that one is made
beside it (`Automatic._look_ahead`), one at a time. A job whose layer
changed while it was being made (its selection moved, a setting changed)
is stopped at once: `Automatic` cancels it and starts on the layer as it
is now.

A layer below that has not been made stops it: the picture it would read is
not there yet. A job can be stopped (`Job.cancel`), and nothing of a
stopped or failed render is kept; a failed one is not tried again until
the layer changes.

`state()` says where a layer is: no effect, not made, being made, made, out
of date (made, but changed since, or a layer below it was), failed.
"""

import copy
import itertools
import json
import logging
import os
import queue
import shutil
import subprocess
import tempfile
import threading

from PySide6.QtCore import QObject, QRect, QTimer, Signal
from PySide6.QtGui import QImage, QPainter

from subtitld.modules import (cue_kinds, session, video_layer_builtin, video_layer_chain, video_layer_effects,
                              video_layer_masks, video_layer_place, video_layer_store, video_layers)

log = logging.getLogger(__name__)

MARGIN = 32          # pixels of picture around the region the effect also reads
NO_EFFECT, NOT_MADE, MAKING, READY, OUT_OF_DATE, RECEIVING, FAILED = (
    'no_effect', 'not_made', 'making', 'ready', 'out_of_date', 'receiving', 'failed')
MAX_PATCH_BYTES = 64 * 2**20


class Cancelled(Exception):
    pass


# --------------------------------------------------------------------------- #
# Geometry                                                                    #
# --------------------------------------------------------------------------- #
def region_pixels(region, width, height):
    """[x, y, w, h] in pixels of a region (0..1), None for the whole picture."""
    region = cue_kinds.clean_region(region)
    if region is None:
        return None
    x = min(width - 1, max(0, int(round(region['x'] * width))))
    y = min(height - 1, max(0, int(round(region['y'] * height))))
    w = max(1, min(width - x, int(round(region['w'] * width))))
    h = max(1, min(height - y, int(round(region['h'] * height))))
    return [x, y, w, h]


def around(pixels, width, height, margin=MARGIN):
    """[x, y, w, h] of `pixels` ([x, y, w, h]) and `margin` around it,
    inside the picture, in even numbers."""
    x, y, w, h = pixels
    left, top = max(0, x - margin) // 2 * 2, max(0, y - margin) // 2 * 2
    right, bottom = min(width, x + w + margin), min(height, y + h + margin)
    w, h = right - left, bottom - top
    w, h = max(2, w - w % 2), max(2, h - h % 2)
    return [left, top, min(w, width - left), min(h, height - top)]


def frames_rect(region, width, height, margin=MARGIN):
    """[x, y, w, h] of the picture an effect reads: its region and `margin`
    around it, inside the picture, in even numbers; the whole picture for
    none."""
    pixels = region_pixels(region, width, height)
    if pixels is None:
        return [0, 0, width, height]
    return around(pixels, width, height, margin)


# --------------------------------------------------------------------------- #
# A selection that may move                                                   #
# --------------------------------------------------------------------------- #
def selection_image(cue, matte, frame, rate, width, height):
    """The selection of layer `cue` at `frame` on a `width` x `height`
    picture (QImage, Grayscale8, white where it is): its mask's matte when
    it has one (`matte`), else its region laid there and turned
    (video_layer_effects: an effect working on a selection)."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QColor, QPolygonF
    width, height = int(width), int(height)
    if matte is not None:
        found = matte.image(frame, width, height)
        if found is None:
            image = QImage(width, height, QImage.Format_Grayscale8)
            image.fill(0)
            return image
        # An Alpha8 matte's bytes are how much of it there is: the grey levels.
        alpha = found.convertToFormat(QImage.Format_Alpha8)
        return QImage(alpha.constBits(), width, height, alpha.bytesPerLine(), QImage.Format_Grayscale8).copy()
    image = QImage(width, height, QImage.Format_Grayscale8)
    image.fill(0)
    into = int(frame) / float(rate) - float(cue.get('start') or 0.0)
    corners = video_layer_place.selection_at(cue, into, width, height)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(255, 255, 255))
    painter.drawPolygon(QPolygonF([QPointF(x, y) for x, y in corners]))
    painter.end()
    return image


def write_selection(cue, matte, rate, first, count, width, height, out_path, cancelled=lambda: False,
                    processes=None):
    """The selection of layer `cue` on each of `count` frames from `first`,
    on the whole `width` x `height` picture, as a grey FFV1 video at
    `out_path` (white where it is). Returns [x, y, w, h], the pixels it
    covers on any of them, or None where it covers none."""
    import numpy
    encoder = [str(session.FFMPEG_EXECUTABLE), '-v', 'error', '-nostdin', '-y', '-f', 'rawvideo', '-pix_fmt', 'gray',
               '-s', f'{width}x{height}', '-r', f'{rate:.6f}', '-i', '-', '-c:v', 'ffv1', '-pix_fmt', 'gray',
               str(out_path)]
    processes = processes if processes is not None else []
    encode = subprocess.Popen(encoder, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                              startupinfo=session.STARTUPINFO)
    processes.append(encode)
    left = top = None
    right = bottom = 0
    try:
        for index in range(count):
            if cancelled():
                raise Cancelled()
            image = selection_image(cue, matte, first + index, rate, width, height)
            line = image.bytesPerLine()
            values = numpy.frombuffer(image.constBits(), numpy.uint8, line * height).reshape(height, line)[:, :width]
            rows, columns = numpy.nonzero(values.any(axis=1))[0], numpy.nonzero(values.any(axis=0))[0]
            if len(rows):
                top = rows[0] if top is None else min(top, rows[0])
                left = columns[0] if left is None else min(left, columns[0])
                bottom, right = max(bottom, rows[-1] + 1), max(right, columns[-1] + 1)
            encode.stdin.write(numpy.ascontiguousarray(values).tobytes())
        encode.stdin.close()
        if encode.wait(timeout=600) != 0:
            raise RuntimeError(f'FFmpeg could not write the selection: '
                               f'{encode.stderr.read().decode(errors="replace")[-400:]}')
    except BrokenPipeError:
        raise RuntimeError(f'FFmpeg could not write the selection: {encode.stderr.read().decode(errors="replace")[-400:]}')
    finally:
        _kill(encode)
    if top is None:
        return None
    return [int(left), int(top), int(right - left), int(bottom - top)]


def crop_video(in_path, out_path, rect, pixel_format, processes=None):
    """`rect` ([x, y, w, h]) of the FFV1 video at `in_path`, as one at `out_path`."""
    x, y, w, h = rect
    command = [str(session.FFMPEG_EXECUTABLE), '-v', 'error', '-nostdin', '-y', '-i', str(in_path), '-vf',
               f'crop={w}:{h}:{x}:{y}', '-c:v', 'ffv1', '-pix_fmt', pixel_format, str(out_path)]
    process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                               startupinfo=session.STARTUPINFO)
    if processes is not None:
        processes.append(process)
    _out, error = process.communicate()
    if process.returncode != 0:
        raise RuntimeError(f'FFmpeg could not crop the selection: {error.decode(errors="replace")[-400:]}')


# --------------------------------------------------------------------------- #
# The frames an effect reads                                                  #
# --------------------------------------------------------------------------- #
def _kill(process):
    if process is not None and process.poll() is None:
        try:
            process.kill()
        except OSError:
            pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def write_frames(video_path, out_path, first, end, rate, colors, rect, below=(), store=None,
                 cancelled=lambda: False, progress=lambda value: None, processes=None, size=None, scale=None,
                 scaled=None):
    """Frames `first` up to `end` of `video_path`, scaled to `scale` (width,
    height) when given, of the area `rect` of that picture, as an FFV1 video
    at `out_path`, with the patches of the renders `below` (keys in `store`,
    lowest first) laid over them. An entry of `below` may be (key, matte)
    or (key, matte, placement): that layer is laid where its placement
    says (video_layer_place.Placement) and through its mask
    (video_layer_masks.Matte), either None, on a picture of `size` (width,
    height). With `scaled` (width, height), the
    frames are made that size after cropping (with nothing laid over them:
    `below` must be empty). The number of frames written (fewer than asked
    where the video ends)."""
    x, y, w, h = rect
    after = ''
    if scaled:
        if below:
            raise ValueError('frames with layers laid over them are not scaled')
        after = f',scale={int(scaled[0])}:{int(scaled[1])}:flags=area'
        w, h = int(scaled[0]), int(scaled[1])
    count = max(1, end - first)
    seek = max(0.0, (first - 0.5) / rate)
    decoder = [str(session.FFMPEG_EXECUTABLE), '-v', 'error', '-nostdin', '-ss', f'{seek:.6f}', '-i', str(video_path),
               '-map', '0:v:0', '-fps_mode', 'passthrough', '-frames:v', str(count), '-vf',
               f'{video_layers.rgb_filter(colors, scale)},crop={rect[2]}:{rect[3]}:{x}:{y}{after}',
               '-f', 'rawvideo', '-pix_fmt', 'rgba', '-']
    encoder = [str(session.FFMPEG_EXECUTABLE), '-v', 'error', '-nostdin', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgba',
               '-s', f'{w}x{h}', '-r', f'{rate:.6f}', '-i', '-', '-c:v', 'ffv1', '-pix_fmt', 'bgr0', str(out_path)]
    processes = processes if processes is not None else []
    size_bytes = w * h * 4
    layers = [(tuple(entry) + (None, None))[:3] if isinstance(entry, tuple) else (entry, None, None)
              for entry in below]
    written = 0
    decode = encode = None
    try:
        decode = subprocess.Popen(decoder, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  startupinfo=session.STARTUPINFO)
        processes.append(decode)
        encode = subprocess.Popen(encoder, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                  startupinfo=session.STARTUPINFO)
        processes.append(encode)
        while written < count:
            if cancelled():
                raise Cancelled()
            data = decode.stdout.read(size_bytes)
            if len(data) < size_bytes:
                break
            frame = first + written
            patches = [(found, matte, placement)
                       for found, matte, placement in ((store.patch(key, frame), matte, placement)
                                                       for key, matte, placement in layers)
                       if found] if store else []
            if patches:
                image = QImage(data, w, h, w * 4, QImage.Format_RGBA8888).copy()
                painter = QPainter(image)
                whole = size or (x + w, y + h)
                for (px, py, pw, ph, codec, patch), matte, placement in patches:
                    picture = QImage.fromData(patch, codec.upper())
                    if not picture.isNull() and placement is not None:
                        picture, px, py = placement.lay(picture, px, py, frame, *whole)
                        if picture is not None:
                            pw, ph = picture.width(), picture.height()
                    if picture is not None and not picture.isNull() and matte is not None:
                        picture = matte.apply(picture, px, py, frame, *whole)
                    if picture is not None and not picture.isNull():
                        painter.drawImage(QRect(px - x, py - y, pw, ph), picture)
                painter.end()
                data = bytes(image.constBits())[:size_bytes]
            encode.stdin.write(data)
            written += 1
            progress(written / count)
        encode.stdin.close()
        if encode.wait(timeout=600) != 0:
            raise RuntimeError(f'FFmpeg could not write the frames: {encode.stderr.read().decode(errors="replace")[-400:]}')
        decode.stdout.close()
        decode.wait(timeout=30)
    except BrokenPipeError:
        raise RuntimeError(f'FFmpeg could not write the frames: {encode.stderr.read().decode(errors="replace")[-400:]}')
    finally:
        _kill(decode)
        _kill(encode)
    if written == 0:
        raise RuntimeError('The video has no picture there')
    return written


def write_audio(video_path, out_path, first, end, rate, processes=None):
    """The media's sound for frames `first` up to `end`, as a WAV; None for
    media with no sound."""
    command = [str(session.FFMPEG_EXECUTABLE), '-v', 'error', '-nostdin', '-y', '-ss', f'{first / rate:.6f}',
               '-t', f'{(end - first) / rate:.6f}', '-i', str(video_path), '-map', '0:a:0?', '-vn',
               '-c:a', 'pcm_s16le', str(out_path)]
    process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                               startupinfo=session.STARTUPINFO)
    if processes is not None:
        processes.append(process)
    try:
        process.wait(timeout=600)
    finally:
        _kill(process)
    return str(out_path) if os.path.isfile(out_path) and os.path.getsize(out_path) > 44 else None


# --------------------------------------------------------------------------- #
# What the add-on wrote                                                       #
# --------------------------------------------------------------------------- #
def _codec(data):
    if data[:8] == b'\x89PNG\r\n\x1a\n':
        return 'png'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'webp'
    return None


def read_patches(manifest_path, output_dir, first, end, width, height):
    """[(frame, (x, y, w, h), bytes, codec)] from an add-on's patches.json.

    Only what it may give is taken: frames of the layer, rectangles inside
    the picture, PNG or WebP files inside `output_dir`. Anything else is
    an error, so a broken effect is not stored as if it worked."""
    root = os.path.realpath(output_dir)
    path = os.path.realpath(manifest_path)
    if os.path.commonpath([root, path]) != root:
        raise ValueError('its patches.json is not where it was asked to write')
    with open(path, encoding='utf-8') as handle:
        manifest = json.load(handle)
    entries = manifest.get('patches') if isinstance(manifest, dict) else None
    if not isinstance(entries, list):
        raise ValueError('patches.json has no list of patches')
    return read_entries(entries, root, first, end, width, height)


def read_entries(entries, output_dir, first, end, width, height):
    """The patches of `entries` ([{frame, x, y, w, h, file}]), checked and
    read as read_patches() says, in the order of their frames."""
    root = os.path.realpath(output_dir)
    out = {}
    for number, entry in enumerate(entries):
        try:
            frame = int(entry['frame'])
            x, y, w, h = (int(entry[key]) for key in ('x', 'y', 'w', 'h'))
            name = str(entry['file'])
        except (KeyError, TypeError, ValueError):
            raise ValueError(f'patch {number + 1} is not whole')
        if not first <= frame < end:
            raise ValueError(f'patch {number + 1} is for frame {frame}, not one of the layer\'s')
        if w <= 0 or h <= 0 or x < 0 or y < 0 or x + w > width or y + h > height:
            raise ValueError(f'patch {number + 1} is not inside the picture')
        file_path = os.path.realpath(os.path.join(root, name))
        if os.path.commonpath([root, file_path]) != root or not os.path.isfile(file_path):
            raise ValueError(f'patch {number + 1}: {name} is not among what it wrote')
        if os.path.getsize(file_path) > MAX_PATCH_BYTES:
            raise ValueError(f'patch {number + 1} is too big')
        with open(file_path, 'rb') as handle:
            data = handle.read()
        codec = _codec(data)
        if codec is None:
            raise ValueError(f'patch {number + 1} is not a PNG or WebP picture')
        out[frame] = (frame, (x, y, w, h), data, codec)
    return [out[frame] for frame in sorted(out)]


# --------------------------------------------------------------------------- #
# Jobs                                                                        #
# --------------------------------------------------------------------------- #
class _Hub(QObject):
    # A layer's state changed (its cue id): started, moved on, made, stopped.
    changed = Signal(str)
    # A render was made (its key): what the preview kept of it is read again.
    made = Signal(str)
    # More frames of a render being made can be drawn (its key).
    partly = Signal(str)
    # A render some of whose frames were drawn was stopped or failed (its key).
    dropped = Signal(str)


hub = _Hub()
_jobs = {}       # (cue id, full) -> Job
_drafts = {}     # cue id -> Job: a glimpse of a selection being dragged (draft())
_ahead = {}      # cue id -> Job: a glimpse of the playhead's frame, made beside the layer's render
_request_numbers = itertools.count(1)   # a glimpse and its render ask the same add-on at once
_partly = {}     # render key -> (first, through): the frames of a render being made that can be drawn
# Every job from its start until it has ended on the GUI thread (Job._finish).
# A draft the next one replaces is in neither list above: held by its own
# thread alone, it would be destroyed on that thread as it returns, with the
# end it has just signalled still on its way to the GUI thread, which would
# then call into an object that is gone (a crash, some dozens of drags in).
_alive = set()
_failed = {}     # render key -> why it was not made: not tried again until the layer changes


def glimpse_key(key, frame):
    """The key a glimpse of render `key` at `frame` is kept under."""
    return f'{key}~{int(frame)}'


def frame_made(key, frame):
    """Whether `frame` of render `key`, being made, is finished: it can be drawn."""
    first, through = _partly.get(key, (0, 0))
    return first <= frame < through


def job_for(cue, full=False):
    return _jobs.get((str(cue.get('id') or ''), bool(full))) if isinstance(cue, dict) else None


def jobs_folder():
    return os.path.join(str(session.PATH_SUBTITLD_USER_CACHE), 'video_layer_jobs')


def lay_over(in_path, out_path, rect, rate, first, count, patches, cancelled=lambda: False,
             progress=lambda value: None, processes=None):
    """The FFV1 frames at `in_path` (the area `rect` of the picture, from
    frame `first`) with `patches` ({frame: (x, y, w, h, codec, data)} in
    the picture's pixels) laid over them, as FFV1 at `out_path`: what the
    next effect of a pile reads."""
    x, y, w, h = rect
    decoder = [str(session.FFMPEG_EXECUTABLE), '-v', 'error', '-nostdin', '-i', str(in_path),
               '-f', 'rawvideo', '-pix_fmt', 'rgba', '-']
    encoder = [str(session.FFMPEG_EXECUTABLE), '-v', 'error', '-nostdin', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgba',
               '-s', f'{w}x{h}', '-r', f'{rate:.6f}', '-i', '-', '-c:v', 'ffv1', '-pix_fmt', 'bgr0', str(out_path)]
    processes = processes if processes is not None else []
    size_bytes = w * h * 4
    decode = encode = None
    written = 0
    try:
        decode = subprocess.Popen(decoder, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  startupinfo=session.STARTUPINFO)
        processes.append(decode)
        encode = subprocess.Popen(encoder, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                  startupinfo=session.STARTUPINFO)
        processes.append(encode)
        while written < count:
            if cancelled():
                raise Cancelled()
            data = decode.stdout.read(size_bytes)
            if len(data) < size_bytes:
                break
            found = patches.get(first + written)
            if found:
                px, py, pw, ph, codec, patch = found
                picture = QImage.fromData(patch, codec.upper())
                if not picture.isNull():
                    image = QImage(data, w, h, w * 4, QImage.Format_RGBA8888).copy()
                    painter = QPainter(image)
                    painter.drawImage(QRect(px - x, py - y, pw, ph), picture)
                    painter.end()
                    data = bytes(image.constBits())[:size_bytes]
            encode.stdin.write(data)
            written += 1
            progress(written / max(1, count))
        encode.stdin.close()
        if encode.wait(timeout=600) != 0:
            raise RuntimeError(f'FFmpeg could not write the frames: {encode.stderr.read().decode(errors="replace")[-400:]}')
        decode.stdout.close()
        decode.wait(timeout=30)
    except BrokenPipeError:
        raise RuntimeError(f'FFmpeg could not write the frames: {encode.stderr.read().decode(errors="replace")[-400:]}')
    finally:
        _kill(decode)
        _kill(encode)
    return written


def merge(results):
    """One patch a frame from the patches of each effect of a pile ([[(frame,
    rect, data, codec)], ...], first effect first): [(frame, rect, data,
    codec)], each frame's laid one over the other in their order."""
    if len(results) == 1:
        return list(results[0])
    by_frame = {}
    for patches in results:
        for frame, rect, data, codec in patches:
            by_frame.setdefault(frame, []).append((tuple(rect), data, codec))
    out = []
    made = {}
    for frame in sorted(by_frame):
        laid = by_frame[frame]
        if len(laid) == 1:
            rect, data, codec = laid[0]
            out.append((frame, rect, data, codec))
            continue
        # The same patches on another frame (Fill's, a still effect's) make the same picture.
        marker = tuple((rect, id(data)) for rect, data, _codec in laid)
        if marker not in made:
            left = min(rect[0] for rect, _data, _codec in laid)
            top = min(rect[1] for rect, _data, _codec in laid)
            right = max(rect[0] + rect[2] for rect, _data, _codec in laid)
            bottom = max(rect[1] + rect[3] for rect, _data, _codec in laid)
            image = QImage(right - left, bottom - top, QImage.Format_ARGB32_Premultiplied)
            image.fill(0)
            painter = QPainter(image)
            for (x, y, w, h), data, codec in laid:
                picture = QImage.fromData(data, codec.upper())
                if not picture.isNull():
                    painter.drawImage(QRect(x - left, y - top, w, h), picture)
            painter.end()
            from subtitld.modules import video_layer_builtin
            made[marker] = ((left, top, right - left, bottom - top), video_layer_builtin.png(image))
        rect, data = made[marker]
        out.append((frame, rect, data, 'png'))
    return out


class Job(QObject):
    """Making one layer's render: its pile, at the preview's size or (`full`)
    the video's. `progress(value 0..1, step)`, then `finished(made,
    message)`; started by `make()`."""

    progress = Signal(float, str)
    finished = Signal(bool, str)
    _asked = Signal(int, dict)
    _ended = Signal(bool, str)

    PREPARING, EFFECT, STORING = 'preparing', 'effect', 'storing'

    @video_layers.one_pass()
    def __init__(self, cue, segments, video_path, fingerprint, rate, steps, full=False, glimpse=None):
        super().__init__()
        self.cue_id = str(cue.get('id') or '')
        self.cue = copy.deepcopy(dict(cue))
        self.video_path = str(video_path)
        self.fingerprint = fingerprint
        self.rate = rate
        self.steps = list(steps)      # [(Effect, provider or None, options)]
        # The pile's entries, as the steps are made of them (steps_of): a
        # Shapes' keys are found by its entry's uid.
        self.entries = [dict(item) for item in video_layer_chain.active(cue)]
        self.full = bool(full)
        # The render this job makes, or a glimpse of (`glimpse`, a frame: it alone).
        self.base_key = video_layers.render_key(cue, segments, fingerprint, rate, full=full)
        self.glimpse = None if glimpse is None or full else int(glimpse)
        self.key = self.base_key if self.glimpse is None else glimpse_key(self.base_key, self.glimpse)
        self.store = video_layer_store.for_media(fingerprint)
        # The layers below, each where it is laid and through its mask when it
        # has one (as the preview shows them).
        self.below = [(video_layers.render_key(other, segments, fingerprint, rate, full=full),
                       video_layer_masks.matte_for(other, segments, rate, self.store, fingerprint, full=full),
                       video_layer_place.placement_for(other, rate))
                      for other in cue_kinds.below(cue, segments) if video_layer_chain.has_effects(other)]
        # What an effect working on a selection works on, when the layer has a mask: its matte.
        self.selection_matte = video_layer_masks.matte_for(cue, segments, rate, self.store, fingerprint, full=full) \
            if any(effect.selection for effect, _provider, _options in self.steps) else None
        # Kept while the project still uses them; the preview render this one replaces goes.
        self.keys_in_use = set(video_layers.keys(segments, fingerprint, rate).values()) if not full else set()
        self.first, self.end = video_layers.frame_range(cue, rate)
        if self.glimpse is not None:
            self.glimpse = min(max(self.glimpse, self.first), max(self.first, self.end - 1))
            self.first, self.end = self.glimpse, self.glimpse + 1
            self.key = glimpse_key(self.base_key, self.glimpse)
        self.value, self.step = 0.0, self.PREPARING
        # Its frames before this one are finished, in the store, and drawn.
        self.through = self.first
        self.shows_parts = not self.full and self.glimpse is None and not cue_kinds.is_mask(cue)
        self.begun = False
        self.given = {}               # frame -> the last effect's patch, as it gave it in parts
        self.parts = queue.SimpleQueue()    # what an add-on's `partial`s said, for the working thread
        self.request_id = None
        self.provider = None
        self.answer = None
        self.answered = threading.Event()
        self.folder = None
        self.processes = []
        self.stopped = False
        self.done = False
        self._asked.connect(self._ask)
        self._ended.connect(self._finish)

    # ---------------------------------------------------------------- steps
    def start(self):
        _alive.add(self)
        threading.Thread(target=self._work, name='video-layer-render', daemon=True).start()

    def _moment_of(self, number, effect, options):
        """For step `number`, a Shapes whose shapes' keys move: the
        settings a frame is drawn with (video_layer_builtin.shapes_at);
        None for a step that is the same every frame."""
        from subtitld.modules import video_layer_builtin
        if effect.id != video_layer_builtin.SHAPES or number >= len(self.entries):
            return None
        uid = self.entries[number].get('uid')
        if not video_layer_builtin.shapes_keyed(self.cue, uid):
            return None
        start = float(self.cue.get('start') or 0.0)
        return lambda frame: video_layer_builtin.shapes_at(self.cue, uid, options, frame / self.rate - start)

    def _report(self, value, step):
        self.value, self.step = value, step
        self.progress.emit(value, step)
        hub.changed.emit(self.cue_id)

    def _check(self):
        if self.stopped:
            raise Cancelled()

    def _work(self):
        try:
            self._make()
            self._ended.emit(True, '')
        except Cancelled:
            self._discard()
            self._ended.emit(False, '')
        except Exception as error:  # FFmpeg missing or failing, a full disk, an effect failing
            if self.stopped:    # its FFmpeg killed as it was stopped
                self._discard()
                self._ended.emit(False, '')
                return
            log.warning('video layers: render %s not made: %s', self.key, error)
            self._discard()
            self._ended.emit(False, str(error) or error.__class__.__name__)

    def _begin(self):
        """Its render in the store, being made."""
        if not self.begun:
            effects = '+'.join(effect.id for effect, _provider, _options in self.steps)
            self.store.begin(self.key, effects, self.rate, self.width, self.height, self.first, self.end)
            self.begun = True

    def _publish(self, before, patches, through):
        """The last effect is done with every frame up to `through` (not
        included), `patches` those it changed since the last time: they are
        laid over those of the effects `before` it, stored, and drawn."""
        self._check()
        for patch in patches:
            self.given[patch[0]] = patch
        start, through = self.through, min(int(through), self.end)
        if through <= start:
            return
        self._begin()
        found = [[patch for patch in result if start <= patch[0] < through] for result in before]
        found.append([self.given[frame] for frame in range(start, through) if frame in self.given])
        for frame, rect, data, codec in merge(found):
            self.store.add(self.key, frame, rect, data, codec)
        self.through = through
        _partly[self.key] = (self.first, through)
        hub.partly.emit(self.key)
        hub.changed.emit(self.cue_id)

    def _take_parts(self, before, output_dir):
        """Publish what the add-on has said it finished since the last time."""
        entries, through = [], None
        while True:
            try:
                part = self.parts.get_nowait()
            except queue.Empty:
                break
            entries.extend(part['patches'])
            through = part['through']
        if through is None:
            return True
        try:
            patches = read_entries(entries, output_dir, self.first, self.end, self.width, self.height)
            through = int(through)
        except (OSError, TypeError, ValueError) as error:
            # Its patches.json says whether the render is good; until then, no more is drawn.
            log.warning('video layers: part of render %s not shown: %s', self.key, error)
            return False
        self._publish(before, patches, through)
        return True

    def _discard(self):
        try:
            self.store.discard(self.key)
        except Exception:
            pass

    def _make(self):
        own = video_layers.picture_size(self.video_path)
        if own[0] <= 0 or own[1] <= 0:
            raise RuntimeError('The video has no picture')
        width, height = video_layers.render_size(*own, full=self.full)
        self.width, self.height = width, height
        os.makedirs(jobs_folder(), exist_ok=True)
        self.folder = tempfile.mkdtemp(prefix=self.key[:12] + '-', dir=jobs_folder())
        colors = video_layers.picture_colors(self.video_path)
        rect = frames_rect(self.cue.get('region'), width, height)
        region = region_pixels(self.cue.get('region'), width, height)
        reads = [effect.reads_picture for effect, _provider, _options in self.steps]
        count = self.end - self.first
        mask_path, selected = None, True
        if any(effect.selection for effect, _provider, _options in self.steps):
            # Where the selection is on each frame: the effect reads that area and the selection over it.
            whole = os.path.join(self.folder, 'selection-whole.mkv')
            covered = write_selection(self.cue, self.selection_matte, self.rate, self.first, count, width, height,
                                      whole, cancelled=lambda: self.stopped, processes=self.processes)
            self._check()
            if covered is None:
                selected = False
            else:
                rect, region = around(covered, width, height), covered
                mask_path = os.path.join(self.folder, 'selection.mkv')
                crop_video(whole, mask_path, rect, 'gray', self.processes)
        frames_path = None
        share = 1.0 / (len(self.steps) + (1 if any(reads) else 0) + 0.2)
        if any(reads):
            frames_path = os.path.join(self.folder, 'frames.mkv')
            count = write_frames(self.video_path, frames_path, self.first, self.end, self.rate, colors, rect,
                                 self.below, self.store, cancelled=lambda: self.stopped,
                                 progress=lambda value: self._report(share * value, self.PREPARING),
                                 processes=self.processes, size=(width, height),
                                 scale=None if (width, height) == tuple(own) else (width, height))
        audio_path = None
        if any(effect.needs_audio for effect, _provider, _options in self.steps):
            audio_path = write_audio(self.video_path, os.path.join(self.folder, 'audio.wav'), self.first,
                                     self.first + count, self.rate, self.processes)
        self._check()
        done = share if any(reads) else 0.0
        results = []
        for number, (effect, provider, options) in enumerate(self.steps):
            self._check()
            self._report(done, self.EFFECT)
            shows = self.shows_parts and number == len(self.steps) - 1
            if effect.selection and not selected:
                patches = []    # its selection covers nothing: nothing to work on
            elif effect.builtin:
                step_done = done
                patches = video_layer_builtin.patches(
                    effect.id, options, width, height, self.first, self.first + count,
                    region=self.cue.get('region'), rate=self.rate, cancelled=lambda: self.stopped,
                    progress=lambda value, at=step_done: self._report(at + share * value, self.EFFECT),
                    at=self._moment_of(number, effect, options),
                    frames=(frames_path, mask_path, rect) if effect.reads_picture else None,
                    part=(lambda found, through: self._publish(results, found, through)) if shows else None)
            else:
                output_dir = os.path.join(self.folder, f'patches{number}')
                os.makedirs(output_dir)
                params = {'effect': effect.effect, 'frames_path': frames_path, 'frames_rect': rect,
                          'start_frame': self.first, 'end_frame': self.first + count, 'fps': self.rate,
                          'width': width, 'height': height, 'colors': colors,
                          'region': region, 'mask_path': mask_path if effect.selection else None,
                          'audio_path': audio_path if effect.needs_audio else None, 'video_path': self.video_path,
                          'output_dir': output_dir, 'options': options}
                manifest_path = self._ask_and_wait(number, provider, params, done, share,
                                                   before=results if shows else None)
                patches = read_patches(manifest_path, output_dir, self.first, self.first + count, width, height)
            results.append(patches)
            done += share
            # The picture this effect left, for the next one that reads it.
            if frames_path is not None and any(reads[number + 1:]) and patches:
                laid_path = os.path.join(self.folder, f'frames{number + 1}.mkv')
                lay_over(frames_path, laid_path, rect, self.rate, self.first, count,
                         {frame: (*found_rect, codec, data) for frame, found_rect, data, codec in patches},
                         cancelled=lambda: self.stopped, processes=self.processes)
                frames_path = laid_path
        self._check()
        self._report(min(0.99, done), self.STORING)
        # The frames stored as they came, when what the effect gave in the end is the same, stay.
        last = {patch[0]: patch for patch in results[-1]}
        stay = {frame for frame in range(self.first, self.through) if self.given.get(frame) == last.get(frame)}
        merged = merge([[patch for patch in result if patch[0] not in stay] for result in results] if stay else results)
        own = not self.full and self.glimpse is None
        previous = self.store.latest(self.cue_id) if own else None
        self._begin()
        for frame in range(self.first, self.through):
            if frame not in stay:
                self.store.remove(self.key, frame)
        for frame, found_rect, data, codec in merged:
            self._check()
            self.store.add(self.key, frame, found_rect, data, codec)
        self.store.finish(self.key, self.cue_id if own else None)
        if previous and previous != self.key and previous not in self.keys_in_use:
            self.store.discard(previous)
        if own:
            # Its glimpses, and those of renders no longer in use, go.
            for kept in self.store.keys():
                base, glimpsed, _frame = kept.partition('~')
                if glimpsed and (base == self.key or base not in self.keys_in_use):
                    self.store.discard(kept)

    def _ask_and_wait(self, number, provider, params, done, share, before=None):
        """Ask the add-on (on the GUI thread, where its provider lives) and
        wait for its patches.json. With `before`, the patches of the effects
        before it, the frames it finishes meanwhile are drawn."""
        self.answered.clear()
        self.answer = None
        self.parts = queue.SimpleQueue()
        self._asked.emit(number, {'provider': provider, 'params': params, 'done': done, 'share': share})
        while not self.answered.wait(0.2):
            self._check()
            if before is not None and not self._take_parts(before, params['output_dir']):
                before = None
        self._check()
        kind, value = self.answer
        if kind != 'done':
            raise RuntimeError(value or 'The effect did not make its picture')
        return value

    def _ask(self, number, asked):
        if self.stopped:
            self.answered.set()
            return
        self._disconnect()
        self.provider = asked['provider']
        self.request_id = f'video-layer-{self.key[:12]}-{number}-{next(_request_numbers)}'
        self.base, self.share = asked['done'], asked['share']
        self.provider.progress.connect(self._effect_progress)
        self.provider.patches_part.connect(self._effect_part)
        self.provider.patches_ready.connect(self._effect_done)
        self.provider.error.connect(self._effect_failed)
        self.provider.patch(self.request_id, asked['params'])

    def _disconnect(self):
        if self.provider is None:
            return
        for signal, slot in ((self.provider.progress, self._effect_progress),
                             (self.provider.patches_part, self._effect_part),
                             (self.provider.patches_ready, self._effect_done),
                             (self.provider.error, self._effect_failed)):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass

    def _effect_progress(self, request_id, value, message):
        if request_id == self.request_id and not self.stopped:
            self._report(self.base + self.share * min(1.0, max(0.0, float(value))), self.EFFECT)

    def _effect_part(self, request_id, patches, through):
        if request_id == self.request_id and not self.stopped:
            self.parts.put({'patches': patches, 'through': through})

    def _effect_failed(self, request_id, message):
        if request_id == self.request_id:
            self.answer = ('error', message)
            self.answered.set()

    def _effect_done(self, request_id, manifest_path):
        if request_id == self.request_id:
            self.answer = ('done', manifest_path)
            self.answered.set()

    def _finish(self, made, message):
        if self.done:
            return
        self.done = True
        self._disconnect()
        for process in self.processes:
            _kill(process)
        if self.folder:
            shutil.rmtree(self.folder, ignore_errors=True)
        if _jobs.get((self.cue_id, self.full)) is self:
            del _jobs[(self.cue_id, self.full)]
        if _drafts.get(self.cue_id) is self:
            del _drafts[self.cue_id]
        if _ahead.get(self.cue_id) is self:
            del _ahead[self.cue_id]
        elif not self.full and self.cue_id in _ahead:
            _ahead[self.cue_id].cancel()    # its render ended: made, or no longer wanted
        _states.clear()
        drawn = _partly.pop(self.key, None) is not None
        if drawn and not made:
            hub.dropped.emit(self.key)
        if made:
            self.value = 1.0
            _failed.pop(self.key, None)
            hub.made.emit(self.key)
        elif message and not self.stopped:
            _failed[self.key] = message
        self.finished.emit(made, message)
        hub.changed.emit(self.cue_id)
        # The next render the preview needs starts now, not at the next tick.
        automatic.poke()
        # Let go of here, on the GUI thread, once this call is back in Qt's hands.
        QTimer.singleShot(0, lambda job=self: _alive.discard(job))

    def cancel(self):
        """Stop it; nothing of it is kept."""
        if self.done:
            return
        self.stopped = True
        for process in list(self.processes):
            _kill(process)
        if self.provider is not None and self.request_id:
            self.provider.cancel(self.request_id)
        self.answered.set()


def steps_of(cue):
    """[(Effect, provider or None, options)] of the effects of `cue`'s pile
    switched on; a str saying why it cannot be made ('no_effect': none, or
    one this computer does not have)."""
    steps = []
    for item in video_layer_chain.active(cue):
        effect = video_layer_effects.get(item['id'])
        provider = None if effect is None or effect.builtin else video_layer_effects.provider_of(item['id'])
        if effect is None or (not effect.builtin and provider is None):
            return 'no_effect'
        steps.append((effect, provider, video_layer_effects.options(effect, item.get('settings'))))
    return steps or 'no_effect'


def make(cue, segments=None, full=False, glimpse=None):
    """Start making `cue`'s render (`full`: at the video's own size;
    `glimpse`: that frame alone, see above); the Job, or a message saying
    why not."""
    segments = segments if segments is not None else session.SUBTITLE.segments
    if job_for(cue, full) is not None:
        return job_for(cue, full)
    steps = steps_of(cue)
    if isinstance(steps, str):
        return steps
    video = session.VIDEO if isinstance(session.VIDEO, dict) else {}
    path = video.get('filepath')
    fingerprint = video_layers.media_fingerprint(path)
    if not path or not fingerprint:
        return 'no_video'
    rate = video_layers.fps()
    for other in cue_kinds.below(cue, segments):
        if video_layer_chain.has_effects(other) and state(other, segments, fingerprint, rate, full) != READY:
            return 'below_not_made'
        # A layer below is read through its mask: it must be made too.
        mask = video_layer_masks.mask_of(other, segments)
        if mask is not None and video_layer_masks.generated(mask) \
                and state(mask, segments, fingerprint, rate, full) != READY:
            return 'below_not_made'
    job = Job(cue, segments, path, fingerprint, rate, steps, full=full, glimpse=glimpse)
    _jobs[(job.cue_id, job.full)] = job
    _states.clear()
    job.start()
    hub.changed.emit(job.cue_id)
    return job


def cancel(cue):
    for full in (False, True):
        job = job_for(cue, full)
        if job is not None:
            job.cancel()


def cancel_all():
    """Stop every render being made (the app is closing)."""
    automatic.stop()
    for job in list(_jobs.values()) + list(_drafts.values()) + list(_ahead.values()):
        job.cancel()


def draft_cue(cue, region, now):
    """A copy of layer `cue` with its selection set to `region` with the
    playhead at `now`, as letting the drag go there would set it."""
    from subtitld.interface import video_layer_region
    copied = copy.deepcopy(dict(cue))
    video_layer_region.set_region(copied, region, now)
    return copied


@video_layers.one_pass()
def draft(cue, region, now, segments=None):
    """While a layer's selection is dragged: a glimpse of the frame at
    `now` with the selection at `region`, made under the key the layer will
    have once it is let go there, so the preview shows it as it is dragged
    and at once when let go. One at a time a layer: a draft for another
    place is stopped. The glimpse's key, or None."""
    segments = segments if segments is not None else session.SUBTITLE.segments
    video = session.VIDEO if isinstance(session.VIDEO, dict) else {}
    path = video.get('filepath')
    fingerprint = video_layers.known_fingerprint(path)
    if not path or not fingerprint or not video_layer_chain.has_effects(cue):
        return None
    rate = video_layers.fps()
    moved = draft_cue(cue, region, now)
    frame = video_layers.frame_of(now, rate)
    first, end = video_layers.frame_range(moved, rate)
    if not first <= frame < end:
        return None
    key = glimpse_key(video_layers.render_key(moved, segments, fingerprint, rate), frame)
    cue_id = str(cue.get('id') or '')
    running = _drafts.get(cue_id)
    if running is not None:
        if running.key == key:
            return key
        running.cancel()
    store = video_layer_store.for_media(fingerprint)
    if key in _failed or (store is not None and store.ready(key)):
        return key
    job = _jobs.get((cue_id, False))
    if job is not None and job.key == key:
        return key
    steps = steps_of(moved)
    if isinstance(steps, str):
        return None
    for other in cue_kinds.below(cue, segments):
        if video_layer_chain.has_effects(other) and state(other, segments, fingerprint, rate) != READY:
            return None
    job = Job(moved, segments, path, fingerprint, rate, steps, glimpse=frame)
    if job.key != key:
        return None
    _drafts[cue_id] = job
    job.start()
    return key


def draft_key(cue, region, now, segments=None):
    """The key draft() makes for these, or None."""
    segments = segments if segments is not None else session.SUBTITLE.segments
    video = session.VIDEO if isinstance(session.VIDEO, dict) else {}
    fingerprint = video_layers.known_fingerprint(video.get('filepath'))
    if not fingerprint:
        return None
    rate = video_layers.fps()
    moved = draft_cue(cue, region, now)
    return glimpse_key(video_layers.render_key(moved, segments, fingerprint, rate), video_layers.frame_of(now, rate))


def stop_draft(cue):
    job = _drafts.get(str(cue.get('id') or '')) if isinstance(cue, dict) else None
    if job is not None:
        job.cancel()


# --------------------------------------------------------------------------- #
# Made by themselves                                                          #
# --------------------------------------------------------------------------- #
class Automatic(QObject):
    """Makes the preview's renders by itself: every so often, when none is
    being made, the lowest layer that needs one (masks first, as layers are
    laid through them). One that failed waits until the layer changes."""

    INTERVAL = 300

    def __init__(self):
        super().__init__()
        self.timer = None
        self.looked_at = None       # the playhead's frame at the last tick

    def start(self):
        from PySide6.QtCore import QTimer
        if self.timer is None:
            self.timer = QTimer(self)
            self.timer.setInterval(self.INTERVAL)
            self.timer.timeout.connect(self.tick)
        self.timer.start()

    def stop(self):
        if self.timer is not None:
            self.timer.stop()

    def poke(self):
        """Look again now (a layer changed, a render ended), not at the next tick."""
        if self.timer is not None and self.timer.isActive():
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, self.tick)

    @video_layers.one_pass()
    def tick(self):
        """Stop a render whose layer changed since it started; start the next
        render the preview needs, if none is being made: a glimpse of the
        frame on screen first. The Job, or None."""
        subtitle = session.SUBTITLE
        video = session.VIDEO if isinstance(session.VIDEO, dict) else {}
        if subtitle is None or not video.get('filepath'):
            return None
        # Worked out off the GUI thread (interface.video_layer_patches); until then, nothing.
        fingerprint = video_layers.known_fingerprint(video.get('filepath'))
        if not fingerprint:
            return None
        segments = subtitle.segments
        rate = video_layers.fps()
        if self._stop_changed(segments, fingerprint, rate):
            return None
        playhead = video_layers.frame_of(subtitle.position or 0.0, rate)
        still, self.looked_at = playhead == self.looked_at, playhead
        if any(not full for _cue_id, full in _jobs):
            if still:
                self._look_ahead(segments, fingerprint, rate, playhead)
            return None
        layers = sorted(cue_kinds.video_layers(segments),
                        key=lambda cue: (not cue_kinds.is_mask(cue), cue_kinds.layer_of(cue), cue['start']))
        for cue in layers:
            # A layer the preview works out on the frame itself needs no
            # render, unless a layer over it is made from it.
            if video_layer_builtin.on_frame(cue) and not laid_over(cue, segments):
                continue
            if state(cue, segments, fingerprint, rate) in (NOT_MADE, OUT_OF_DATE):
                glimpse = self._glimpse_wanted(cue, segments, fingerprint, rate, playhead)
                drafting = _drafts.get(str(cue.get('id') or ''))
                if drafting is not None:
                    if glimpse is not None and drafting.key == glimpse_key(
                            video_layers.render_key(cue, segments, fingerprint, rate), glimpse):
                        return None     # the glimpse wanted is being made already: it pokes when made
                    drafting.cancel()
                job = make(cue, segments, glimpse=glimpse)
                if isinstance(job, Job):
                    return job
        return None

    def _look_ahead(self, segments, fingerprint, rate, playhead):
        """While a layer's render is made and the playhead rests on a frame
        of it that is not finished: a glimpse of that frame, beside it. One
        at a time, and left to end (an add-on may not take one of two
        requests being stopped): the next rest is seen to after it."""
        if _ahead:
            return None
        video = session.VIDEO if isinstance(session.VIDEO, dict) else {}
        for cue in cue_kinds.video_layers(segments):
            job = job_for(cue)
            if job is None or job.glimpse is not None or frame_made(job.key, playhead) \
                    or video_layer_builtin.live(cue) or video_layer_builtin.timed(cue) \
                    or video_layer_builtin.on_frame(cue):
                continue
            frame = self._glimpse_wanted(cue, segments, fingerprint, rate, playhead)
            steps = steps_of(cue) if frame is not None else 'no_effect'
            if isinstance(steps, str):
                continue
            beside = Job(cue, segments, video.get('filepath'), fingerprint, rate, steps, glimpse=frame)
            _ahead[beside.cue_id] = beside
            beside.start()
            return beside
        return None

    @staticmethod
    def _stop_changed(segments, fingerprint, rate):
        """Cancel each preview render whose layer is no longer as it was made
        from (or is gone). Whether one is still stopping."""
        stopping = False
        by_id = {str(cue.get('id') or ''): cue for cue in cue_kinds.video_layers(segments)}
        for (cue_id, full), job in list(_jobs.items()):
            if full:
                continue
            cue = by_id.get(cue_id)
            if cue is None or video_layers.render_key(cue, segments, fingerprint, rate) != job.base_key:
                job.cancel()
                stopping = True
        return stopping

    @staticmethod
    def _glimpse_wanted(cue, segments, fingerprint, rate, frame):
        """The frame to make a glimpse of first: the playhead's, when it is
        inside `cue` and its glimpse is neither made nor failed; else None."""
        first, end = video_layers.frame_range(cue, rate)
        if not first <= frame < end or end - first <= 1:
            return None
        key = glimpse_key(video_layers.render_key(cue, segments, fingerprint, rate), frame)
        store = video_layer_store.for_media(fingerprint)
        if key in _failed or (store is not None and store.ready(key)):
            return None
        return frame


automatic = Automatic()


@video_layers.one_pass()
def needs_full(segments, video_path, rate=None):
    """The video layers whose render at the video's own size an export of
    `video_path` needs and is not made: masks first, then lowest first."""
    fingerprint = video_layers.media_fingerprint(video_path)
    if not fingerprint:
        return []
    rate = rate or video_layers.fps()
    store = video_layer_store.for_media(fingerprint)
    used = {id(cue) for cue in cue_kinds.picture_layers(segments) if video_layer_chain.has_effects(cue)}
    for cue in cue_kinds.picture_layers(segments):
        mask = video_layer_masks.mask_of(cue, segments) if id(cue) in used else None
        if mask is not None and video_layer_masks.generated(mask):
            used.add(id(mask))
    layers = sorted((cue for cue in cue_kinds.video_layers(segments) if id(cue) in used),
                    key=lambda cue: (not cue_kinds.is_mask(cue), cue_kinds.layer_of(cue), cue['start']))
    return [cue for cue in layers
            if not store.ready(video_layers.render_key(cue, segments, fingerprint, rate, full=True))]


class _FullMaker(QObject):
    """Starts (and stops) a full-size job on the GUI thread for make_full().
    It lives there, whichever thread makes it: a job is a QObject of the
    thread it is made on, and an export's thread runs no events, so the
    add-on would never be asked nor the job's end heard."""
    start = Signal(object)
    stop = Signal(object)

    def __init__(self):
        super().__init__()
        from PySide6.QtCore import QCoreApplication
        app = QCoreApplication.instance()
        if app is not None:
            self.moveToThread(app.thread())
        self.start.connect(self._start)
        self.stop.connect(self._stop)

    def _stop(self, job):
        job.cancel()

    def _start(self, asked):
        cue, segments, answer, finished = asked
        result = make(cue, segments, full=True)
        answer.append(result)
        if isinstance(result, Job):
            result.finished.connect(lambda made, message: (answer.append((made, message)), finished.set()))
        else:
            finished.set()


_full_maker = None


def make_full(segments, video_path, rate=None, progress=lambda value: None, cancelled=lambda: False):
    """Make the renders at the video's own size an export needs, one after
    the other (from an export's thread: each is started on the GUI thread
    and waited for). The layers left out (failed, or their effect is not
    here), as [(cue, why)]."""
    global _full_maker
    missing = needs_full(segments, video_path, rate)
    left_out = []
    if not missing:
        return left_out
    if _full_maker is None:
        _full_maker = _FullMaker()
    from PySide6.QtCore import QCoreApplication, QThread
    # On the GUI thread itself (no export thread), its events are run while waiting.
    on_gui = QCoreApplication.instance() is not None and \
        QThread.currentThread() is QCoreApplication.instance().thread()
    for number, cue in enumerate(missing):
        if cancelled():
            break
        answer, finished = [], threading.Event()
        _full_maker.start.emit((cue, segments, answer, finished))
        stopping = False
        while not finished.wait(0.02 if on_gui else 0.2):
            if on_gui:
                QCoreApplication.processEvents()
            job = answer[0] if answer and isinstance(answer[0], Job) else None
            if cancelled() and job is not None and not stopping:
                stopping = True
                _full_maker.stop.emit(job)
            progress((number + (job.value if job is not None else 0.0)) / len(missing))
        result = answer[0] if answer else 'no_effect'
        if not isinstance(result, Job):
            left_out.append((cue, result))
        elif not answer[1][0]:
            left_out.append((cue, answer[1][1] or 'stopped'))
        progress((number + 1) / len(missing))
    return left_out


# --------------------------------------------------------------------------- #
# States                                                                      #
# --------------------------------------------------------------------------- #
_states = {}


def state(cue, segments=None, fingerprint=None, rate=None, full=False, key=None):
    """NO_EFFECT, NOT_MADE, MAKING, READY, OUT_OF_DATE, FAILED or RECEIVING
    (a co-editor is sending it; see above) of the preview's render (`full`:
    the video's size). Asked for while painting: known states are kept
    until a render changes. `key`: the layer's render key, from one who
    has it already (the preview, for every frame it paints), not worked out
    again."""
    if not video_layer_chain.has_effects(cue):
        return NO_EFFECT
    if job_for(cue, full) is not None:
        return MAKING
    if fingerprint is None:
        video = session.VIDEO if isinstance(session.VIDEO, dict) else {}
        fingerprint = video_layers.known_fingerprint(video.get('filepath'))
    if not fingerprint:
        return NOT_MADE
    if key is None:
        segments = segments if segments is not None else session.SUBTITLE.segments
        key = video_layers.render_key(cue, segments, fingerprint, rate, full=full)
    found = _states.get((cue.get('id'), key))
    if found is None:
        store = video_layer_store.for_media(fingerprint)
        if store.ready(key):
            found = READY
        elif store.latest(cue.get('id')):
            found = OUT_OF_DATE
        else:
            found = NOT_MADE
        _states[(cue.get('id'), key)] = found
    if found != READY and key in _receiving:
        return RECEIVING
    if found != READY and key in _failed:
        return FAILED
    return found


def failure(cue, segments=None, fingerprint=None, rate=None):
    """Why the layer's preview render was not made, '' when it was not tried or was."""
    if fingerprint is None:
        video = session.VIDEO if isinstance(session.VIDEO, dict) else {}
        fingerprint = video_layers.known_fingerprint(video.get('filepath'))
    if not fingerprint:
        return ''
    segments = segments if segments is not None else session.SUBTITLE.segments
    return _failed.get(video_layers.render_key(cue, segments, fingerprint, rate), '')


def making():
    """The ids of the layers whose preview render is being made now."""
    return frozenset(cue_id for cue_id, full in list(_jobs) if not full)


def shown_state(cue):
    """`state(cue)` as a layer's lane and panel show it: READY for a layer
    the preview works out on the frame itself (video_layer_builtin.
    on_frame), which shows as it is whether or not a render of it is
    made."""
    if video_layer_builtin.on_frame(cue):
        return READY
    return state(cue)


def laid_over(cue, segments):
    """Whether a layer with effects is laid over `cue`: one whose render
    is made from this one's."""
    return any(video_layer_chain.has_effects(other) and any(under is cue for under in cue_kinds.below(other, segments))
               for other in cue_kinds.picture_layers(segments) if other is not cue)


def forget_states():
    _states.clear()


_receiving = set()


def set_receiving(keys):
    """The render keys a co-editor is sending this computer now (modules.collab_service)."""
    global _receiving
    keys = set(keys)
    if keys != _receiving:
        _receiving = keys
        hub.changed.emit('')


def came(key):
    """A render made elsewhere is here now (a bundle read, or one a co-editor sent): its layers show it."""
    _states.clear()
    hub.made.emit(key)
    hub.changed.emit('')
