"""Subtitld's own video engine (VIDEO_ENGINE_PLAN.md): the picture decoded
by a small library of ours over FFmpeg, shown on the sound engine's clock.
With it, the preview's player is `player.Player` instead of QMediaPlayer.

It is the preview's player by default wherever it plays all QMediaPlayer
does (`default`). QMediaPlayer stays behind a switch for one release:
`CONFIG['video_engine']`, 'off' for QMediaPlayer and 'on' for the engine
where it is not the default, or SUBTITLD_VIDEO_ENGINE=0 or 1 for one run.
Without the library (packaging/video-engine/build.sh; a pip install has
none) the preview is QMediaPlayer's whatever is asked.
"""

import os


def choice():
    """What was asked for: True for the engine, False for QMediaPlayer,
    None when nothing was, and the default decides."""
    said = os.environ.get('SUBTITLD_VIDEO_ENGINE')
    if said is not None:
        return said.strip().lower() not in ('', '0', 'no', 'false', 'off')
    from subtitld.modules import session
    # (Only the two words: a true or false kept from before the engine was
    # the default says nothing of what is wanted now.)
    said = (session.CONFIG or {}).get('video_engine')
    return {'on': True, 'off': False}.get(said) if isinstance(said, str) else None


def default():
    """Whether the engine is the player when nothing is asked: where its
    library decodes AV1, the format of most downloaded videos, with no
    GPU's help, as it decodes everything. Its FFmpeg does in the Linux
    packages and on Haiku; PySide6's own FFmpeg (Windows, macOS) decodes
    AV1 only with a GPU, so the library has dav1d inside there. Built
    without it over such an FFmpeg, the engine would never show such a
    video, where QMediaPlayer does on a machine with the GPU for it."""
    from subtitld.modules.video_engine import library
    return library.decodes('av1') is True


def wanted():
    """Whether the engine is the player wanted: asked for, or by default."""
    asked = choice()
    return default() if asked is None else asked


def enabled():
    """Whether the preview plays with the engine: wanted, and the library
    here."""
    from subtitld.modules.video_engine import library
    return library.load() is not None and wanted()


def said():
    """Which player the preview has here and why, in a line, for a
    package's check of itself and for the log."""
    from subtitld.modules.video_engine import library
    if library.load() is None:
        return f"Qt's: the video engine has no library here ({library.error()})"
    asked = choice()
    if asked is not None:
        return 'the video engine, as asked' if asked else "Qt's, as asked"
    if default():
        return 'the video engine'
    return "Qt's: the video engine's FFmpeg decodes no AV1 by itself"
