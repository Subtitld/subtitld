"""The picture an audio file is shown with: the canvas.

Subtitld edits subtitles over a picture. A song, a podcast or any other file
with sound and no picture opens too, and the preview shows a canvas in its
place: the file's own cover, a picture chosen for it, or a colour, at a size
and frame rate of its own (a video's, for everything that goes by one: the
subtitles' place, frame snapping, the export). A video is made of it only
when one is exported (modules.burned_video).

A project keeps its canvas (Subtitle.canvas, a USF's <subtitldcc:canvas>),
the picture in it, so it opens the same where the song file has no cover or
the picture is not.

A canvas is a dict:
    width, height  its size, in pixels
    framerate      the frames a second the project goes by
    background     'cover' (the audio file's own picture), 'picture' (one
                   chosen for it, in `picture`) or 'color' (a gradient with
                   a sound mark in its middle, interface/canvas_picture)
    color          the colour of the gradient, around the picture or alone
    picture        the chosen picture's bytes (PNG or JPEG), or None
"""

import base64
import subprocess

# Sizes offered: widescreen, upright (phones' short videos) and square.
SIZES = ((1920, 1080), (1080, 1920), (1080, 1080))
DEFAULT_SIZE = SIZES[0]
DEFAULT_FRAMERATE = 25.0
# The middle of the gradient (interface/canvas_picture): a blue of the app's own.
DEFAULT_COLOR = '#2a3d4d'
BACKGROUNDS = ('cover', 'picture', 'color')
# A picture kept in a project is not larger than this a side.
PICTURE_MAX_SIDE = 3840


def is_audio(video=None):
    """Whether the media open (or `video`, a session.VIDEO) is sound only."""
    from subtitld.modules import session
    video = session.VIDEO if video is None else video
    return bool(video) and video.get('kind') == 'audio'


def default(cover=None):
    """The canvas of an audio file opened for the first time: its cover, if
    it has one, else the colour."""
    return {'width': DEFAULT_SIZE[0], 'height': DEFAULT_SIZE[1], 'framerate': DEFAULT_FRAMERATE,
            'background': 'cover' if cover else 'color', 'color': DEFAULT_COLOR, 'picture': None}


def normalized(value, cover=None):
    """`value` (a canvas as a file or a person gave it) with every key, each
    a value the app can use; the default for anything missing or wrong."""
    canvas = default(cover)
    if not isinstance(value, dict):
        return canvas
    for key in ('width', 'height'):
        try:
            number = int(float(value.get(key)))
        except (TypeError, ValueError):
            continue
        if 16 <= number <= 8192:
            canvas[key] = number - number % 2          # even, as video encoders want
    try:
        rate = float(value.get('framerate'))
        if 1.0 <= rate <= 240.0:
            canvas['framerate'] = rate
    except (TypeError, ValueError):
        pass
    color = str(value.get('color') or '')
    if len(color) == 7 and color.startswith('#') and all(c in '0123456789abcdefABCDEF' for c in color[1:]):
        canvas['color'] = color.lower()
    picture = value.get('picture')
    if isinstance(picture, (bytes, bytearray)) and picture:
        canvas['picture'] = bytes(picture)
    background = value.get('background')
    if background in BACKGROUNDS:
        canvas['background'] = background
    # A background with nothing to show is the colour.
    if canvas['background'] == 'picture' and not canvas['picture']:
        canvas['background'] = 'cover' if cover else 'color'
    if canvas['background'] == 'cover' and not cover:
        canvas['background'] = 'picture' if canvas['picture'] else 'color'
    return canvas


def apply(video, canvas):
    """Give `video` (an audio file's session.VIDEO) the canvas's size and
    rate, which the rest of the app reads as the video's."""
    video['width'] = int(canvas['width'])
    video['height'] = int(canvas['height'])
    video['framerate'] = float(canvas['framerate'])


def shown_picture(canvas, video=None):
    """The bytes of the picture the canvas shows, or None (the colour)."""
    from subtitld.modules import session
    video = session.VIDEO if video is None else video
    if canvas.get('background') == 'picture':
        return canvas.get('picture')
    if canvas.get('background') == 'cover':
        return (video or {}).get('cover')
    return None


def read_cover(path):
    """The picture an audio file carries (an MP3's album art, a FLAC's or an
    M4A's cover), as PNG bytes, or None."""
    from subtitld.modules import session
    try:
        run = subprocess.run([str(session.FFMPEG_EXECUTABLE), '-hide_banner', '-loglevel', 'error', '-nostdin',
                              '-i', str(path), '-map', '0:v:0', '-frames:v', '1', '-c:v', 'png',
                              '-f', 'image2pipe', '-'],
                             capture_output=True, startupinfo=session.STARTUPINFO, check=False, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    data = run.stdout or b''
    return data if run.returncode == 0 and data.startswith(b'\x89PNG') else None


def to_attributes(canvas):
    """The canvas as a <subtitldcc:canvas>'s attributes and text (the
    picture, in base64)."""
    attributes = {'width': str(int(canvas['width'])), 'height': str(int(canvas['height'])),
                  'framerate': f"{float(canvas['framerate']):g}", 'background': canvas['background'],
                  'color': canvas['color']}
    text = base64.b64encode(canvas['picture']).decode('ascii') if canvas.get('picture') else ''
    return attributes, text


def from_attributes(attributes, text):
    """A canvas from a <subtitldcc:canvas>'s attributes and text (not yet
    normalized: the cover is not known until the audio file is opened)."""
    value = {key: attributes.get(key) for key in ('width', 'height', 'framerate', 'background', 'color')}
    text = ''.join(str(text or '').split())
    if text:
        try:
            value['picture'] = base64.b64decode(text, validate=True)
        except ValueError:
            pass
    return value
