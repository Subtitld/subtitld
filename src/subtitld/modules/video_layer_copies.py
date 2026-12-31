"""Preview copies of the video files laid over the video (the Video effect,
modules.video_layer_media) that are much larger than they are shown.

A layer's file is decoded as it plays, beside the video under it. One of
3416 lines wide with its transparency kept exactly decodes hardly faster
than it plays on a good machine, though the picture it is laid on is 1280
wide: the preview stood still waiting for it (2026-12-30). A copy the size
of the project's picture, every frame a keyframe, decodes many times
faster. The preview reads it in the file's place once it is made; renders
and exports always read the file itself.

- Which: a file with HEAVIER times the pixels of its copy, or more
  (`wanted`). Animations read by Qt are held in memory already.
- What: one that is see-through is FFV1, its pixels kept exactly; another
  is H.264. An FFmpeg with no x264 makes none of those.
- Where: beside the scrub copies (modules.scrub_copy), by the file's path,
  size and time, and the copy's size. Those kept are held under
  LIMIT_BYTES, the least recently used going first; one that would take
  over COPY_BYTES is given up on.

They are made one after another, in the background and at a low priority.
Turned off with the scrub copies (CONFIG['scrub_copies']). Qt-free but for
the readers it tells (video_layer_media.copied).
"""

import logging
import os
import subprocess
import threading
import time

from subtitld.modules import scrub_copy, session, utils

log = logging.getLogger(__name__)

HEAVIER = 1.5
SMALLEST, LARGEST = (1280, 720), (1920, 1080)
CRF = 18
SUFFIX = '_layer.mkv'
LIMIT_BYTES = 3 * 1024 ** 3
COPY_BYTES = 1024 ** 3
LOOK_EVERY = 2.0            # whether a file has its copy is looked at again this often, in seconds

_lock = threading.Lock()
_queue = []                 # (source, settings, output) to make, in order
_failed = set()             # outputs not tried again in this run
_found = {}                 # (source, size) -> (when looked, the copy's path or None)
_worker = None
_process = None
_closing = False


def _box():
    """What a copy fits in: the project's picture, within reason."""
    video = session.VIDEO if isinstance(session.VIDEO, dict) else {}
    try:
        width, height = int(video.get('width') or 0), int(video.get('height') or 0)
    except (TypeError, ValueError):
        width = height = 0
    if height > width:                          # an upright video: the limits on their side
        (small_h, small_w), (large_h, large_w) = SMALLEST, LARGEST
    else:
        (small_w, small_h), (large_w, large_h) = SMALLEST, LARGEST
    return min(max(width, small_w), large_w), min(max(height, small_h), large_h)


def size_for(settings):
    """The copy's (width, height) for a Video's settings, None when its
    file is light enough as it is."""
    try:
        width, height = int(settings.get('width') or 0), int(settings.get('height') or 0)
    except (TypeError, ValueError):
        return None
    if width <= 0 or height <= 0 or settings.get('reader') == 'qt':
        return None
    box = _box()
    scale = min(1.0, box[0] / width, box[1] / height)
    size = max(2, int(round(width * scale / 2)) * 2), max(2, int(round(height * scale / 2)) * 2)
    return size if width * height >= HEAVIER * size[0] * size[1] else None


def path_for(source, size):
    key = utils.get_cache_key(source)
    return os.path.join(str(session.PATH_SUBTITLD_DATA_PROXY), f'{key}_{size[0]}x{size[1]}{SUFFIX}') if key else None


def find(source, settings):
    """(the file the preview reads for the one at `source`, its settings):
    its copy where that is made, else themselves. Asked for every frame, so
    the disk is looked at only now and then."""
    size = size_for(settings)
    if size is None:
        return source, settings
    now = time.monotonic()
    key = (str(source), size)
    held = _found.get(key)
    if held is None or now - held[0] >= LOOK_EVERY:
        path = path_for(source, size)
        there = False
        try:
            there = path is not None and os.path.getsize(path) > 0
            if there:
                os.utime(path)                  # the ones used last are kept longest
        except OSError:
            pass
        held = _found[key] = (now, path if there else None)
    if held[1] is None:
        return source, settings
    return held[1], dict(settings, width=size[0], height=size[1], reader='ffmpeg', vp9_alpha=False)


def command(source, settings, size, output):
    decoder = ['-c:v', 'libvpx-vp9'] if settings.get('vp9_alpha') else []
    threads = str(max(2, min(8, (os.cpu_count() or 4) // 2)))
    scale = f'scale={size[0]}:{size[1]}:flags=bicubic'
    if settings.get('alpha'):
        encode = ['-vf', f'{scale},format=bgra', '-c:v', 'ffv1', '-level', '3', '-slices', '12', '-slicecrc', '0',
                  '-g', '1']
    else:
        encode = ['-vf', f'{scale}:out_color_matrix=bt709:out_range=tv,format=yuv420p', '-colorspace', 'bt709',
                  '-color_range', 'tv', '-c:v', 'libx264', '-preset', 'veryfast', '-tune', 'fastdecode',
                  '-crf', str(CRF), '-g', '1']
    return [str(session.FFMPEG_EXECUTABLE), '-hide_banner', '-loglevel', 'error', '-nostdin', '-y',
            '-threads', threads, *decoder, '-i', str(source), '-map', '0:v:0', '-an', '-sn', '-dn',
            *encode, '-threads', threads, '-fs', str(COPY_BYTES), str(output)]


def ensure(source, settings):
    """Have the copy of `source` made, unless it is made, waiting, or not
    wanted. Whether it is to be made."""
    global _worker
    if _closing or not source or not scrub_copy.enabled():
        return False
    size = size_for(settings)
    if size is None or find(source, settings)[0] != source:
        return False
    output = path_for(source, size)
    if output is None:
        return False
    with _lock:
        if output in _failed or any(item[2] == output for item in _queue):
            return False
        _queue.append((str(source), dict(settings), output, size))
        if _worker is None:
            _worker = threading.Thread(target=_work, name='video-layer-copies', daemon=True)
            _worker.start()
    return True


def making():
    with _lock:
        return bool(_queue)


def _work():
    global _worker
    while True:
        with _lock:
            if _closing or not _queue:
                _queue.clear()
                _worker = None
                return
            source, settings, output, size = _queue[0]
        made = False
        try:
            made = _make(source, settings, output, size)
        except Exception:
            log.exception('video layer: a preview copy of %s', source)
        with _lock:
            _queue.pop(0)
            if not made:
                _failed.add(output)
            _found.pop((source, size), None)
        if made:
            from subtitld.modules import video_layer_media
            video_layer_media.copied(source)


def _make(source, settings, output, size):
    global _process
    if not settings.get('alpha') and scrub_copy.encoder() != 'libx264':
        return False                            # (asking runs FFmpeg: here, not where it is wanted)
    partial = f'{output}.{os.getpid()}.part.mkv'
    os.makedirs(os.path.dirname(output), exist_ok=True)
    options = {'stdout': subprocess.DEVNULL, 'stderr': subprocess.PIPE}
    if os.name == 'posix':
        options['preexec_fn'] = scrub_copy._low_priority
    else:
        options['startupinfo'] = session.STARTUPINFO
        options['creationflags'] = getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0)
    try:
        with _lock:
            if _closing:
                return False
            process = _process = subprocess.Popen(command(source, settings, size, partial), **options)
        _out, error = process.communicate()
        length = os.path.getsize(partial) if os.path.exists(partial) else 0
        # (Cut short at COPY_BYTES, it is not the whole file.)
        if process.returncode != 0 or _closing or not 0 < length < COPY_BYTES * 0.98:
            if not _closing:
                log.info('video layer: no preview copy of %s: %s', source,
                         (error or b'').decode(errors='replace').strip()[:300] or f'{length} bytes')
            return False
        os.replace(partial, output)
        scrub_copy.prune(keep=output, limit=LIMIT_BYTES, suffix=SUFFIX)
        return True
    finally:
        _process = None
        try:
            os.remove(partial)
        except OSError:
            pass


def cancel_all():
    """The end of the app: the one being made is stopped, none follows."""
    global _closing
    with _lock:
        _closing = True
        process = _process
    try:
        if process is not None and process.poll() is None:
            process.terminate()
    except OSError:
        pass
