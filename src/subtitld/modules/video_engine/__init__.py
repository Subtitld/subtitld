"""Subtitld's own video engine (VIDEO_ENGINE_PLAN.md): the picture decoded
by a small library of ours over FFmpeg, shown on the sound engine's clock.

Behind a switch while it is built: `CONFIG['video_engine']`, off unless
set, or SUBTITLD_VIDEO_ENGINE=1 (0 turns it off) for one run. On, the
preview's player is `player.Player` instead of QMediaPlayer; without the
library (packaging/video-engine/build.sh) the preview stays on QMediaPlayer.
"""

import os


def wanted():
    """Whether the switch is on."""
    choice = os.environ.get('SUBTITLD_VIDEO_ENGINE')
    if choice is not None:
        return choice.strip().lower() not in ('', '0', 'no', 'false', 'off')
    from subtitld.modules import session
    return bool((session.CONFIG or {}).get('video_engine'))


def enabled():
    """Whether the preview plays with the engine: the switch on and the
    library here."""
    if not wanted():
        return False
    from subtitld.modules.video_engine import library
    return library.load() is not None
