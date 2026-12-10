"""Where a project's video was downloaded from: the web page or file link the start screen's "Open a link" got it
from (interface/open_url.py), which a project keeps (Subtitle.video_url) to get the video again where it is not.

USF and USFX keep it in their metadata (and a USFX in its manifest's <source url>), ASS and SSA as a "Video Link"
in [Script Info], WebVTT in a NOTE block ("Video: <link>"); co-editors on subtitld.cc have it with the project's
video in its media list (modules/collab_media.py).
"""


def web_link(value):
    """`value` when it is an http(s) link, else '': a file names no other kind of link to open."""
    value = str(value or '').strip()
    if not value or len(value) > 4096 or any(character.isspace() or ord(character) < 32 for character in value):
        return ''
    return value if value.lower().startswith(('https://', 'http://')) else ''
