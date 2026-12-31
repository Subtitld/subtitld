"""Remove green screen, one of Subtitld's own effects in a video layer's
pile ('subtitld/key', modules.video_layer_builtin): the colour of the screen
something was filmed before, green or blue, made see-through. Qt-free but
for `apply`.

It works on a Video of the same pile, on its file's picture, not on the
video under the layer: the nearest one before it that has no other, else
the first after it (`joined`). It draws nothing itself: whatever makes or
draws a pile (modules.video_layer_chain.active) gets that Video with the
effect's settings as its 'key', and the effect gone:

    {'color': '#3caf46',     # the screen's, as the file shows it
     'strength': 50.0,       # how little of it a pixel may hold and still be all gone, 0..100
     'softness': 80.0,       # how gradually it goes from kept to gone, 0..100
     'spill': 100.0}         # how much of its light on what is kept is taken away, 0..100

and, only while it is looked at, never kept, 'matte': True (what is kept
in white, what is not in black, in the picture's place).

The video engine's library does it (packaging/video-engine/subtitld_video.c,
"the key"): inside its decoder, on each frame as the file has it, before it
is made the size it is shown at. The preview and the renders ask the same
decoder for the same frames (modules.video_layer_media), so what is seen is
what is exported. A picture that comes another way (an animated GIF, a file
the decoder does not read) goes through `apply`. The
file itself is never changed. Without the library there is no key
(`available`).
"""

import re

EFFECT, VIDEO = 'subtitld/key', 'subtitld/video'
DEFAULTS = {'color': '#00b140', 'strength': 50.0, 'softness': 80.0, 'spill': 100.0}
MADE = 1                    # of how it is done: another, and renders are made again
_COLOR = re.compile(r'^#[0-9a-fA-F]{6}$')


def _number(value, default):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return default
    return min(100.0, max(0.0, value)) if value == value else default


def clean(key):
    """The effect's settings, cleaned; None for none."""
    if not isinstance(key, dict):
        return None
    color = str(key.get('color') or '')
    out = {'color': color.lower() if _COLOR.match(color) else DEFAULTS['color']}
    for name in ('strength', 'softness', 'spill'):
        out[name] = _number(key.get(name), DEFAULTS[name])
    if key.get('matte'):
        out['matte'] = True
    return out


def active(settings):
    """The key a Video with `settings` is shown with, cleaned; None when it
    has none."""
    return clean((settings or {}).get('key'))


def targets(entries):
    """{the uid of each of these effects in a pile: the Video's entry it
    works on, or None}."""
    videos = [(number, entry) for number, entry in enumerate(entries) if entry.get('id') == VIDEO]
    out, taken = {}, set()
    for number, entry in enumerate(entries):
        if entry.get('id') != EFFECT:
            continue
        free = [(place, video) for place, video in videos if place not in taken]
        before = [found for found in free if found[0] < number]
        found = before[-1] if before else free[0] if free else None
        if found is not None:
            taken.add(found[0])
        out[str(entry.get('uid'))] = found[1] if found is not None else None
    return out


def joined(entries, tried=None):
    """A pile as it is made and drawn: each Video with the settings of the
    effect that works on it as its 'key' (none where that is switched off),
    and those effects gone. `tried`: {uid: settings} shown in the place of
    an entry's own. The entries given are not changed."""
    tried = tried or {}
    works_on = targets(entries)
    keys = {id(works_on[str(entry.get('uid'))]): entry for entry in entries
            if entry.get('id') == EFFECT and works_on[str(entry.get('uid'))] is not None}
    out = []
    for entry in entries:
        if entry.get('id') == EFFECT:
            continue
        settings = tried.get(str(entry.get('uid')), entry.get('settings'))
        if entry.get('id') == VIDEO:
            settings = {name: value for name, value in (settings or {}).items() if name != 'key'}
            by = keys.get(id(entry))
            if by is not None and by.get('enabled', True) is not False:
                settings['key'] = clean(tried.get(str(by.get('uid')), by.get('settings')) or {})
        out.append(entry if settings is entry.get('settings') else dict(entry, settings=settings))
    return out


def light(settings):
    """A Video's settings as its render key takes them: its key says how it
    is made."""
    if 'key' not in settings:
        return settings
    out = {name: value for name, value in settings.items() if name != 'key'}
    key = active(settings)
    if key is not None:
        out['key'] = dict({name: value for name, value in key.items() if name != 'matte'}, made=MADE)
    return out


def available():
    from subtitld.modules.video_engine import library
    return library.keys()


def native(key):
    """`key` (cleaned) as the library takes it."""
    from subtitld.modules.video_engine import library
    color = key['color']
    # At 50, a pixel four fifths screen is all gone: a webcam's noise does
    # not show, and hairs do.
    high = 1.0 - 0.4 * key['strength'] / 100
    low = high * (1 - key['softness'] / 100)
    return library.Key(int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16), low, high,
                       key['spill'] / 100, 1 if key.get('matte') else 0)


def apply(image, key):
    """`image` (a QImage) keyed by `key`: a picture of its own, ARGB32
    premultiplied; `image` itself with no key, or no library."""
    if key is None or image is None or image.isNull() or not available():
        return image
    from PySide6.QtGui import QImage
    from subtitld.modules.video_engine import library
    # (Of its own once written to: `pixels` has QImage part it from `image`.)
    out = image.convertToFormat(QImage.Format_ARGB32)
    if not library.key_picture(library.pixels(out), out.width(), out.height(), out.bytesPerLine(), native(key)):
        return image
    out.reinterpretAsFormat(QImage.Format_ARGB32_Premultiplied)
    return out


def guess(image):
    """The colour of the screen in `image` (a QImage), '#rrggbb'; None when
    there is no green or blue one in it: the most of a colour of that kind
    there is, what is near the edges of the picture counting for more."""
    import numpy as np
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    if image is None or image.isNull():
        return None
    small = image.scaled(160, 160, Qt.KeepAspectRatio, Qt.SmoothTransformation).convertToFormat(QImage.Format_RGB888)
    width, height = small.width(), small.height()
    pixels = np.frombuffer(small.constBits(), np.uint8, small.bytesPerLine() * height)
    pixels = pixels.reshape(height, -1)[:, :width * 3].reshape(height, width, 3).astype(np.float32)
    bright = pixels @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    u, v = (pixels[..., 2] - bright) / 1.8556, (pixels[..., 0] - bright) / 1.5748
    strong = np.hypot(u, v)
    turn = np.degrees(np.arctan2(v, u)) % 360
    # Green is about 230 degrees round, blue about 355.
    kind = ((np.abs(turn - 225) < 40) | (np.abs((turn - 350 + 180) % 360 - 180) < 25)) & (strong > 22)
    down, across = np.mgrid[0:height, 0:width]
    edge = np.minimum(np.minimum(across, width - 1 - across) / width, np.minimum(down, height - 1 - down) / height)
    weight = np.where(edge < 0.15, 3.0, 1.0) * kind
    if weight.sum() < 0.05 * np.where(edge < 0.15, 3.0, 1.0).sum():
        return None
    counts = np.bincount((turn[kind] / 5).astype(int) % 72, weights=weight[kind], minlength=72)
    about = counts + np.roll(counts, 1) + np.roll(counts, -1)
    middle = int(about.argmax()) * 5 + 2.5
    screen = kind & (np.abs((turn - middle + 180) % 360 - 180) < 12)
    screen &= strong > 0.7 * np.percentile(strong[screen], 80)
    red, green, blue = (int(round(float(value))) for value in np.median(pixels[screen], axis=0))
    return f'#{red:02x}{green:02x}{blue:02x}'
