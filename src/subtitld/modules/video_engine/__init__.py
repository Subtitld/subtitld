"""Subtitld's own video engine (VIDEO_ENGINE_PLAN.md): the picture decoded
by a small library of ours over FFmpeg, shown on the sound engine's clock.
With it, the preview's player is `player.Player`: a frame is shown with all
of its video layers, or not at all.

It is the preview's player wherever its library is: in every package, and
run from the source, where it is built the first time (source_build.py).
QMediaPlayer, which paints a frame with whichever layers have come, is left
for where there is none (a pip install, or a source folder with nothing to
build it with), and the preview says so (`fallback`).
SUBTITLD_VIDEO_ENGINE=0 asks for it, for one run: the tests of that path,
and to compare the two.
"""

import os


def choice():
    """What was asked for: True for the engine, False for QMediaPlayer,
    None when nothing was."""
    said = os.environ.get('SUBTITLD_VIDEO_ENGINE')
    if said is None:
        return None
    return said.strip().lower() not in ('', '0', 'no', 'false', 'off')


def enabled():
    """Whether the preview plays with the engine: its library is here, and
    QMediaPlayer was not asked for."""
    from subtitld.modules.video_engine import library
    return choice() is not False and library.load() is not None


def fallback():
    """Why the preview is QMediaPlayer's though nobody asked for it, a line
    for whoever can put it right; None when it is not."""
    from subtitld.modules.video_engine import library
    if choice() is False or library.load() is not None:
        return None
    return library.error()


def said():
    """Which player the preview has here and why, in a line, for a
    package's check of itself and for the log."""
    from subtitld.modules.video_engine import library
    if choice() is False:
        return "Qt's, as asked"
    if library.load() is None:
        return f"Qt's: the video engine has no library here ({library.error()})"
    return 'the video engine'
