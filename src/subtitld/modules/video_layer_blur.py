"""Blur ('subtitld/blur'), one of Subtitld's own video layer effects
(modules.video_layer_builtin): the picture under the layer, the video with
every video layer below it, blurred or made into large squares (pixelate)
over the layer's whole area: its region, or its mask, on each frame, so it
follows a region that moves with keys or a guide (a face, a number
plate). Its settings:

    {'kind': 'blur' | 'pixelate',
     'strength': 12.0,        # the blur's reach, or a square's side, in pixels of a 1080-line picture
     'feather': 4.0}          # how soft its edge is, in the same pixels

Made fast: FFmpeg does all of it in one pass, in C, over the frames the
render wrote (modules.video_layer_render), the part of the picture the
selection covers on any frame and a margin around it: blurred (`gblur`,
whose cost does not grow with its strength) or pixelated, the selection
softened and laid on it as its transparency, each frame written out: a
blur as a WebP (lossy, see-through; 30 times smaller than a PNG, so
quicker to keep and to read back while playing) where FFmpeg has its
encoder, else as a quickly packed PNG; a pixelate always as a PNG, as its
squares stay sharp and pack small. Strength and feather are in pixels of a 1080-line picture, so the
preview's smaller render and an export's look the same.
"""

import os
import subprocess
import time

from subtitld.modules import session

BLUR = 'subtitld/blur'
BLUR_KIND, PIXELATE = 'blur', 'pixelate'
KINDS = (BLUR_KIND, PIXELATE)
REFERENCE_HEIGHT = 1080.0
MAX_STRENGTH = 200.0
MAX_FEATHER = 100.0
DEFAULTS = {'kind': BLUR_KIND, 'strength': 12.0, 'feather': 4.0}


def fields():
    """Its settings, as an add-on's effect declares them (the panel's form)."""
    from subtitld.interface.translation import _
    return ({'key': 'kind', 'label': _('video_layer.blur.kind'), 'type': 'select', 'default': BLUR_KIND,
             'options': [{'value': BLUR_KIND, 'label': _('video_layer.blur.blur')},
                         {'value': PIXELATE, 'label': _('video_layer.blur.pixelate')}]},
            {'key': 'strength', 'label': _('video_layer.blur.strength'), 'type': 'int', 'default': 12,
             'min': 1, 'max': int(MAX_STRENGTH), 'step': 1, 'unit': 'px'},
            {'key': 'feather', 'label': _('video_layer.blur.feather'), 'type': 'int', 'default': 4,
             'min': 0, 'max': int(MAX_FEATHER), 'step': 1, 'unit': 'px'})


def _number(value, default, low, high):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return default
    if value != value:
        return default
    return min(high, max(low, value))


def blur_settings(settings):
    settings = settings if isinstance(settings, dict) else {}
    kind = settings.get('kind') if settings.get('kind') in KINDS else BLUR_KIND
    return {'kind': kind,
            'strength': _number(settings.get('strength'), DEFAULTS['strength'], 1.0, MAX_STRENGTH),
            'feather': _number(settings.get('feather'), DEFAULTS['feather'], 0.0, MAX_FEATHER)}


def filter_graph(settings, width, height, picture_height):
    """The FFmpeg filter graph: input 0 the frames (`width` x `height`, cut
    from a `picture_height`-line picture), input 1 their selection (grey);
    out [out], RGBA."""
    settings = blur_settings(settings)
    scale = float(picture_height) / REFERENCE_HEIGHT
    strength = max(0.5, settings['strength'] * scale)
    if settings['kind'] == PIXELATE:
        side = max(2, int(round(strength)))
        small_w, small_h = max(1, int(round(width / side))), max(1, int(round(height / side)))
        picture = f'scale={small_w}:{small_h}:flags=area,scale={width}:{height}:flags=neighbor'
    else:
        picture = f'gblur=sigma={min(1024.0, strength):.3f}:steps=2'
    feather = settings['feather'] * scale
    edge = f',gblur=sigma={min(1024.0, feather):.3f}:steps=2' if feather >= 0.3 else ''
    return (f'[0:v]format=gbrp,{picture},format=rgba[picture];'
            f'[1:v]format=gray{edge}[edge];'
            f'[picture][edge]alphamerge[out]')


_webp = None


def webp_encoder():
    """Whether this FFmpeg can write WebP (libwebp); asked once."""
    global _webp
    if _webp is None:
        try:
            found = subprocess.run([str(session.FFMPEG_EXECUTABLE), '-v', 'error', '-hide_banner', '-encoders'],
                                   capture_output=True, timeout=20, startupinfo=session.STARTUPINFO)
            _webp = ' libwebp ' in found.stdout.decode(errors='replace')
        except (OSError, subprocess.SubprocessError):
            _webp = False
    return _webp


def encoding(kind=BLUR_KIND):
    """(FFmpeg's arguments, file extension, store codec) a patch of `kind` is written with."""
    if kind == BLUR_KIND and webp_encoder():
        return ['-c:v', 'libwebp', '-quality', '85', '-compression_level', '2'], 'webp', 'webp'
    return ['-c:v', 'png', '-compression_level', '3', '-pred', 'mixed'], 'png', 'png'


def patches(settings, frames_path, mask_path, rect, picture_height, first, count, cancelled=lambda: False,
            progress=lambda value: None, part=None):
    """[(frame, (x, y, w, h), bytes, codec)] of the `count` frames from
    `first`: `frames_path`, the picture written for them, and `mask_path`,
    their selection, both cut to `rect` (x, y, w, h) of a
    `picture_height`-line picture; `part`, as video_layer_builtin.patches() has it."""
    import tempfile
    x, y, w, h = (int(value) for value in rect)
    arguments, extension, codec = encoding(blur_settings(settings)['kind'])
    folder = tempfile.mkdtemp(prefix='blur-', dir=os.path.dirname(str(frames_path)) or None)
    command = [str(session.FFMPEG_EXECUTABLE), '-v', 'error', '-nostdin', '-y', '-threads', '0',
               '-i', str(frames_path), '-i', str(mask_path),
               '-filter_complex', filter_graph(settings, w, h, picture_height), '-map', '[out]',
               '-frames:v', str(int(count)), *arguments,
               '-f', 'image2', '-start_number', '0', os.path.join(folder, f'%07d.{extension}')]
    process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                               startupinfo=session.STARTUPINFO)
    out, told, told_at = [], 0, time.monotonic()

    def read(index):
        path = os.path.join(folder, f'{index:07d}.{extension}')
        if os.path.exists(path):
            with open(path, 'rb') as found:
                out.append((first + index, (x, y, w, h), found.read(), codec))

    try:
        while process.poll() is None:
            if cancelled():
                process.kill()
                process.wait()
                return []
            written = len(os.listdir(folder))
            progress(0.95 * min(1.0, written / max(1, count)))
            # Written in order: all but the last are whole.
            if part is not None and written - 1 > told and time.monotonic() - told_at > 0.25:
                for index in range(told, written - 1):
                    read(index)
                part(out[told:], first + written - 1)
                told, told_at = written - 1, time.monotonic()
            time.sleep(0.05)
        if process.returncode != 0:
            raise RuntimeError('FFmpeg could not blur the picture: '
                               + process.stderr.read().decode(errors='replace')[-400:])
        for index in range(told, int(count)):
            read(index)
        progress(1.0)
        return out
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        for name in os.listdir(folder):
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                pass
        try:
            os.rmdir(folder)
        except OSError:
            pass
