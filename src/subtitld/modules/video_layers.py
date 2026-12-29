"""What a video layer's render is (VIDEO_LAYERS_PLAN.md): the frames it
covers and the key it is stored and shared by. Qt-free.

A render is addressed by its **render key**, worked out the same way on
every computer from what decides its pixels: the media (by its content's
fingerprint, not its path), the frame rate, the pile of effects and their
settings (modules.video_layer_chain), its size (`full`: the video's own,
for an export; else the preview's, at most PREVIEW_HEIGHT lines), the region, the frames, and the render keys of the layers below it that it
is applied over (cue_kinds.below), with their masks when they have one
(modules.video_layer_masks). The layer's label, id and number are
not in it: moved to another layer over the same ones, it is the same render.
So two co-editors with the same project and media look for the same key,
and a change to a lower layer changes the keys of those above it: they are
out of date.

Frames are counted from the start of the media at its frame rate, frame n
being the one shown from n / fps: `frame_of()` is what the preview and the
add-ons both go by.
"""

import contextlib
import hashlib
import json
import os
import threading

from subtitld.modules import cue_kinds, session

KEY_VERSION = 2
DEFAULT_FPS = 25.0
# The preview's renders are made this many lines high at most (fewer pixels
# to make and keep); an export makes them at the video's own size.
PREVIEW_HEIGHT = 360

_fingerprints = {}
_fingerprints_lock = threading.Lock()


def fps():
    """The open media's frame rate (the canvas's for a file with no picture)."""
    video = session.VIDEO if isinstance(session.VIDEO, dict) else {}
    try:
        rate = float(video.get('framerate') or 0)
    except (TypeError, ValueError):
        rate = 0
    if rate <= 0:
        canvas = getattr(session.SUBTITLE, 'canvas', None) if session.SUBTITLE is not None else None
        try:
            rate = float((canvas or {}).get('framerate') or 0)
        except (TypeError, ValueError, AttributeError):
            rate = 0
    return rate if rate > 0 else DEFAULT_FPS


def frame_of(seconds, rate=None):
    """The frame shown at `seconds`."""
    rate = rate or fps()
    return max(0, int(round(float(seconds) * rate)))


def frame_range(cue, rate=None):
    """(first, end) frames of a video layer: from the one its start shows to
    the one its end shows, that one not included."""
    rate = rate or fps()
    first = frame_of(cue['start'], rate)
    return first, max(first + 1, frame_of(cue['end'], rate))


def media_fingerprint(path):
    """The content fingerprint of a media file (subtitld.cc's lookup hash:
    its size and first and last megabyte), the same on every computer; ''
    when it cannot be read. Worked out once a file and kept while it is
    unchanged."""
    if not path:
        return ''
    try:
        stat = os.stat(path)
    except OSError:
        return ''
    marker = (str(path), stat.st_size, stat.st_mtime_ns)
    with _fingerprints_lock:
        if marker in _fingerprints:
            return _fingerprints[marker]
    try:
        from subtitld.modules.subtitldcc.videohash import hash_file
        value = str(hash_file(path).get('subtitld') or '')[:64]
    except (OSError, ImportError):
        value = ''
    with _fingerprints_lock:
        _fingerprints[marker] = value
    return value


def current_fingerprint():
    """The fingerprint of the media open now."""
    video = session.VIDEO if isinstance(session.VIDEO, dict) else {}
    return media_fingerprint(video.get('filepath'))


def render_size(width, height, full=False):
    """(width, height) a render of a `width` x `height` video is made at:
    its own for `full`, else at most PREVIEW_HEIGHT lines, in even numbers."""
    width, height = int(width), int(height)
    if full or height <= PREVIEW_HEIGHT or width <= 0 or height <= 0:
        return width, height
    scaled = max(2, int(round(width * PREVIEW_HEIGHT / height / 2)) * 2)
    return scaled, PREVIEW_HEIGHT


_pass = threading.local()


@contextlib.contextmanager
def one_pass():
    """While it is open, a layer's render key is worked out once on this
    thread, however many layers above it ask for it. A key holds the keys of
    all the layers below, each of which holds those below it: worked out anew
    each time, they double with every layer that overlaps (24 deep, as text
    taken out of the picture makes them, the window froze for good). For work
    that asks for many keys and changes no layer meanwhile; one inside
    another shares its keys."""
    if getattr(_pass, 'keys', None) is not None:
        yield
        return
    _pass.keys = {}
    try:
        yield
    finally:
        _pass.keys = None


def render_key(cue, segments, fingerprint, rate=None, full=False):
    """The render key of video layer `cue` among `segments` (see above);
    `full` for the video's own size."""
    rate = rate or fps()
    with one_pass():
        asked = (id(cue), id(segments), fingerprint, rate, bool(full))
        held = _pass.keys.get(asked)
        if held is None:
            # Held with its key, so that no other object takes its id meanwhile.
            held = _pass.keys[asked] = (_work_out_key(cue, segments, fingerprint, rate, full), cue, segments)
        return held[0]


def _work_out_key(cue, segments, fingerprint, rate, full):
    from subtitld.modules import video_layer_chain
    # Those below are on lower layers, and a mask has none: never a loop.
    below = [_below_entry(other, segments, fingerprint, rate, full) for other in cue_kinds.below(cue, segments)]
    first, end = frame_range(cue, rate)
    what = {'v': KEY_VERSION, 'media': fingerprint or '', 'fps': round(float(rate), 3),
            'effects': video_layer_chain.key_part(cue), 'size': 'full' if full else PREVIEW_HEIGHT,
            'region': cue_kinds.clean_region(cue.get('region')), 'frames': [first, end], 'below': below}
    from subtitld.modules import video_layer_effects
    if video_layer_effects.selects(cue):
        # Made where its selection is on each frame: its keys, turn and mask decide what it is made of.
        from subtitld.modules import video_layer_masks, video_layer_place
        animation = keyframes_of(cue)
        what['selection'] = {'rotation': video_layer_place.rotation(cue),
                             'keys': {path: animation[path] for path in video_layer_place.REGION_PATHS
                                      + (video_layer_place.ROTATION,) if path in animation},
                             'mask': video_layer_masks.signature(cue, segments, fingerprint, rate, full=full)}
    # A shape's colour or softness that moves (video_layer_builtin) makes
    # other frames; one that does not adds nothing, so a key stays as it was.
    from subtitld.modules import video_layer_builtin
    moving = video_layer_builtin.shape_key_part(cue)
    if moving:
        what['shape_keys'] = moving
    text = json.dumps(what, sort_keys=True, separators=(',', ':'), ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode('utf-8')).hexdigest()[:40]


def keyframes_of(cue):
    from subtitld.modules import keyframes
    return keyframes.kept(cue) or {}      # read, never changed


def _below_entry(other, segments, fingerprint, rate, full=False):
    """A layer below as a render key takes it in: its own key, what decides
    its mask when it has one (modules.video_layer_masks: it is laid through
    it), and where it is laid when it moves (modules.video_layer_place)."""
    from subtitld.modules import video_layer_masks, video_layer_place
    key = render_key(other, segments, fingerprint, rate, full=full)
    masked = video_layer_masks.signature(other, segments, fingerprint, rate, full=full)
    placed = video_layer_place.signature(other)
    if masked is None and placed is None:
        return key
    entry = {'key': key}
    if masked is not None:
        entry['mask'] = masked
    if placed is not None:
        entry['place'] = placed
    return entry


def keys(segments, fingerprint, rate=None, full=False):
    """{id(cue): render key} of every video layer of `segments`."""
    rate = rate or fps()
    with one_pass():
        return {id(cue): render_key(cue, segments, fingerprint, rate, full=full)
                for cue in cue_kinds.of_kind(segments, cue_kinds.VIDEO)}


def showing(segments, seconds):
    """The picture layers (not masks) showing at `seconds`, lowest layer first."""
    return [cue for cue in cue_kinds.picture_layers(segments) if cue['start'] <= seconds < cue['end']]


# --------------------------------------------------------------------------- #
# Colours: a patch made in the colours the preview shows the picture in       #
# --------------------------------------------------------------------------- #
# The preview (Qt's FFmpeg backend) turns a frame's YUV into RGB by the
# matrix and range its stream is tagged with; untagged, by BT.709 above 576
# lines and BT.601 up to them, in limited range. Seen on the real window
# (2026-12-12): a patch cut out of the video by FFmpeg's own default
# (BT.601) showed as a brighter box on untagged HD; cut by this rule it did
# not show at all, on HD and on SD. So the frames Subtitld hands an effect,
# and the picture it lays patches over when it exports, go by this rule.
_MATRICES = {'bt709': 'bt709', 'smpte170m': 'bt601', 'bt470bg': 'bt601', 'bt601': 'bt601',
             'bt2020nc': 'bt2020', 'bt2020c': 'bt2020', 'smpte240m': 'smpte240m', 'fcc': 'fcc'}
_colors = {}


def colors_from(stream):
    """{'matrix', 'range'} the preview turns a stream's frames into RGB by,
    from its ffprobe fields (color_space, color_range, height)."""
    matrix = _MATRICES.get(str(stream.get('color_space') or '').lower())
    if matrix is None:
        try:
            height = int(stream.get('height') or 0)
        except (TypeError, ValueError):
            height = 0
        matrix = 'bt709' if height > 576 else 'bt601'
    color_range = 'pc' if str(stream.get('color_range') or '').lower() in ('pc', 'jpeg', 'full') else 'tv'
    return {'matrix': matrix, 'range': color_range}


def _probe(path):
    """The first picture stream's ffprobe fields (probed once a file), {}
    when it cannot be probed."""
    import subprocess
    try:
        stat = os.stat(path)
        marker = (str(path), stat.st_size, stat.st_mtime_ns)
    except (OSError, TypeError):
        return {}
    if marker not in _colors:
        stream = {}
        try:
            output = subprocess.run([str(session.FFPROBE_EXECUTABLE), '-v', 'error', '-select_streams', 'v:0',
                                     '-show_entries', 'stream=color_space,color_range,width,height', '-of', 'json',
                                     str(path)], capture_output=True, timeout=30, check=False,
                                    startupinfo=session.STARTUPINFO).stdout
            streams = json.loads(output or b'{}').get('streams') or []
            stream = streams[0] if streams else {}
        except (OSError, ValueError, subprocess.SubprocessError):
            stream = {}
        _colors[marker] = stream
    return dict(_colors[marker])


def picture_colors(path):
    """colors_from() of a video file's first picture stream; the untagged
    rule for one that cannot be probed."""
    return colors_from(_probe(path))


def picture_size(path):
    """(width, height) of a video file's picture, (0, 0) when it has none."""
    stream = _probe(path)
    try:
        return max(0, int(stream.get('width') or 0)), max(0, int(stream.get('height') or 0))
    except (TypeError, ValueError):
        return 0, 0


def rgb_filter(colors, size=None):
    """The FFmpeg filter that turns frames into RGBA as the preview shows
    them (colors: picture_colors()), at `size` (width, height) when given."""
    scale = f'w={int(size[0])}:h={int(size[1])}:' if size else ''
    return (f"scale={scale}in_color_matrix={colors['matrix']}:in_range={colors['range']}:out_range=pc,"
            f"format=rgba")


def known_fingerprint(path):
    """media_fingerprint() of `path` if it has been worked out already (as
    the preview does off the GUI thread), else None: never reads the file."""
    try:
        stat = os.stat(path)
    except (OSError, TypeError):
        return None
    with _fingerprints_lock:
        return _fingerprints.get((str(path), stat.st_size, stat.st_mtime_ns))
