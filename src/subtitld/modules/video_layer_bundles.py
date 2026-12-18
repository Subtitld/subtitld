"""Video layer renders as files of their own (VIDEO_LAYERS_PLAN.md, M6): a render made on one computer, used
on another without making it again.

A **render bundle** (`<render key>.svlr`) is a zip, stored not compressed (its pictures are PNG or WebP
already): `render.json`, what the render is (its key, the media's fingerprint, the effect, the frame rate,
the picture's size, its frames) and each frame's rectangle and picture, and `images/<hash>.<png|webp>`, each
picture once. Written the same way every time (names in order, one date), the same render makes the same
bytes on every computer, so co-editors who made it each have the same file.

Reading one checks everything it says before any of it is kept (the format, the frames inside the render's,
the rectangles inside the picture, each picture's hash and kind, sizes): a file from someone else is data,
nothing more. A render read goes into the store of the media it was made for, whatever is open; a layer whose
key it is shows it at once, and one that matches no layer is kept until the renders are cleared.
"""

import hashlib
import json
import os
import re
import zipfile

from subtitld.modules import video_layer_store

EXTENSION = 'svlr'
FORMAT = 'subtitld-video-layer-render'
VERSION = 1
MAX_IMAGE_BYTES = 64 * 2**20
MAX_BUNDLE_BYTES = 8 * 2**30
MAX_FRAMES = 10 * 60 * 60 * 120       # ten hours at 120 fps
_DATE = (2020, 1, 1, 0, 0, 0)
_KEY = re.compile(r'^[0-9a-f]{16,64}$')
_IMAGE = re.compile(r'^images/([0-9a-f]{40})\.(png|webp)$')


class BundleError(ValueError):
    """The file is not a render bundle, or not one this Subtitld reads."""


def _codec(data):
    if data[:8] == b'\x89PNG\r\n\x1a\n':
        return 'png'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'webp'
    return None


def file_name(key):
    return f'{key}.{EXTENSION}'


def write(store, key, path, fingerprint):
    """Write the render `key` of `store` (made for the media `fingerprint`) as a bundle at `path`: written
    beside it first, then put in its place."""
    render = store.render(key)
    if render is None or render['state'] != video_layer_store.READY:
        raise BundleError('That render is not made')
    frames, images = [], {}
    for frame in store.frames(key):
        x, y, w, h, codec, data = store.patch(key, frame)
        digest = hashlib.sha256(data).hexdigest()[:40]
        images.setdefault(digest, (codec, data))
        frames.append([frame, x, y, w, h, digest])
    about = {'format': FORMAT, 'version': VERSION, 'key': key, 'media': fingerprint or '',
             'effect': render['effect'], 'fps': render['fps'], 'width': render['width'], 'height': render['height'],
             'first': render['first'], 'end': render['end'], 'frames': frames}
    part = f'{path}.part'
    with zipfile.ZipFile(part, 'w', compression=zipfile.ZIP_STORED) as bundle:
        def add(name, data):
            info = zipfile.ZipInfo(name, date_time=_DATE)
            info.external_attr = 0o644 << 16
            bundle.writestr(info, data)
        add('render.json', json.dumps(about, sort_keys=True, separators=(',', ':')).encode('utf-8'))
        for digest in sorted(images):
            codec, data = images[digest]
            add(f'images/{digest}.{codec}', data)
    os.replace(part, path)
    return path


def read(path):
    """What the bundle at `path` holds, checked: {'key', 'media', 'effect', 'fps', 'width', 'height',
    'first', 'end', 'frames': [(frame, (x, y, w, h), digest)], 'images': {digest: (codec, data)}}. Raises
    BundleError for anything else."""
    try:
        if os.path.getsize(path) > MAX_BUNDLE_BYTES:
            raise BundleError('The file is too big for a render')
        bundle = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as error:
        raise BundleError(f'Not a render: {error}')
    with bundle:
        names = bundle.namelist()
        if 'render.json' not in names or len(names) != len(set(names)):
            raise BundleError('Not a render')
        total = sum(info.file_size for info in bundle.infolist())
        if total > MAX_BUNDLE_BYTES:
            raise BundleError('The file is too big for a render')
        try:
            about = json.loads(bundle.read('render.json').decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            raise BundleError('Not a render')
        if not isinstance(about, dict) or about.get('format') != FORMAT:
            raise BundleError('Not a render')
        if about.get('version') != VERSION:
            raise BundleError('A render from a newer Subtitld')
        try:
            key, media = str(about['key']), str(about.get('media') or '')
            fps = float(about['fps'])
            width, height, first, end = (int(about[name]) for name in ('width', 'height', 'first', 'end'))
            effect = str(about.get('effect') or '')
            rows = about['frames']
        except (KeyError, TypeError, ValueError):
            raise BundleError('The render is not whole')
        if not _KEY.match(key) or (media and not re.match(r'^[0-9a-zA-Z]{8,64}$', media)):
            raise BundleError('The render is not whole')
        if not (0 < fps <= 1000 and 0 < width <= 16384 and 0 < height <= 16384 and 0 <= first < end
                and end - first <= MAX_FRAMES) or not isinstance(rows, list) or len(rows) > end - first:
            raise BundleError('The render is not whole')
        images = {}
        for name in names:
            if name == 'render.json':
                continue
            found = _IMAGE.match(name)
            if not found:
                raise BundleError(f'Not a render: {name}')
            info = bundle.getinfo(name)
            if info.file_size > MAX_IMAGE_BYTES:
                raise BundleError('A picture in it is too big')
            data = bundle.read(name)
            if hashlib.sha256(data).hexdigest()[:40] != found.group(1) or _codec(data) != found.group(2):
                raise BundleError('A picture in it is not what it says')
            images[found.group(1)] = (found.group(2), data)
        frames, seen = [], set()
        for row in rows:
            try:
                frame, x, y, w, h = (int(value) for value in row[:5])
                digest = str(row[5])
            except (TypeError, ValueError, IndexError):
                raise BundleError('The render is not whole')
            if not first <= frame < end or frame in seen or digest not in images:
                raise BundleError('The render is not whole')
            if w <= 0 or h <= 0 or x < 0 or y < 0 or x + w > width or y + h > height:
                raise BundleError('A patch in it is not inside the picture')
            seen.add(frame)
            frames.append((frame, (x, y, w, h), digest))
    return {'key': key, 'media': media, 'effect': effect, 'fps': fps, 'width': width, 'height': height,
            'first': first, 'end': end, 'frames': sorted(frames), 'images': images}


def bring_in(path, fingerprint=None):
    """Read the bundle at `path` into the store of the media it was made for (`fingerprint` when it says
    none): its key. A render already made here is left as it is."""
    found = read(path)
    media = found['media'] or fingerprint
    store = video_layer_store.for_media(media)
    if store is None:
        raise BundleError('The render does not say which video it is for')
    if store.ready(found['key']):
        return found['key']
    store.begin(found['key'], found['effect'], found['fps'], found['width'], found['height'], found['first'],
                found['end'])
    try:
        for frame, rect, digest in found['frames']:
            codec, data = found['images'][digest]
            store.add(found['key'], frame, rect, data, codec)
        store.finish(found['key'])
    except Exception:
        store.discard(found['key'])
        raise
    return found['key']


def peek(path):
    """(key, media) a bundle says it is, without reading its pictures; None when it is not one."""
    try:
        with zipfile.ZipFile(path) as bundle:
            about = json.loads(bundle.read('render.json').decode('utf-8'))
        return str(about['key']), str(about.get('media') or '')
    except (OSError, KeyError, ValueError, TypeError, zipfile.BadZipFile, UnicodeDecodeError):
        return None

