"""Play each video given for a few seconds, as the preview does, and fail
unless its picture comes through: a package's check of itself.

    subtitld --video-check VIDEO...

Twice, as the preview has two players for now (VIDEO_ENGINE_PLAN.md): with
Qt's, and with Subtitld's own video engine, whose library every package
has to have built for the FFmpeg it carries and put where the engine
finds it (packaging/video-engine/build.sh). `--video-check qt` or
`--video-check engine` before the videos asks for the one alone. It says
first which of the two the preview has here when nothing is asked
(modules.video_engine).

PySide6's own FFmpeg decodes AV1, the format of most YouTube downloads, only
with a GPU's help; the AppImage and the snap replace it with one built with
dav1d, and this is the proof that it took (smoke-appimage.sh). A frozen
Subtitld has no Python to run a script with, hence a command of its own.
"""

import sys

FRAMES = 10                     # a video passes with at least this many frames…
SECONDS = 3                     # …in its first seconds


def _wait(milliseconds):
    from PySide6.QtCore import QEventLoop, QTimer
    loop = QEventLoop()
    QTimer.singleShot(milliseconds, loop.quit)
    loop.exec()


def _qt(path):
    """Whether Qt's player shows the video's picture."""
    from PySide6.QtCore import QUrl
    from PySide6.QtMultimedia import QMediaPlayer, QVideoSink

    player, sink = QMediaPlayer(), QVideoSink()
    player.setVideoOutput(sink)
    frames = []
    sink.videoFrameChanged.connect(lambda frame, frames=frames: frames.append(frame.isValid()))
    player.setSource(QUrl.fromLocalFile(path))
    player.play()
    _wait(SECONDS * 1000)
    shown = sum(frames)
    print(f'{path}: Qt showed {shown} frames, at {player.position()} of {player.duration()} ms', flush=True)
    player.stop()
    return shown >= FRAMES


def _library():
    """The engine's library, or None with the reason said: not in the
    package, not loading here, or running on another FFmpeg than the one
    it was built with."""
    from subtitld.modules.video_engine import library

    if library.load() is None:
        print(f'::error::the video engine has no library here: {library.error()}', flush=True)
        return None
    built = library.version()
    major, minor, micro = library.linked()
    print(f'video engine: {library.where()}, built with {built}, running on libavcodec {major}.{minor}.{micro}',
          flush=True)
    if f'Lavc{major}.' not in built:
        print('::error::the video engine runs on another FFmpeg than the one it was built with', flush=True)
        return None
    return library


def _plain(image):
    """Whether a picture is one colour all over."""
    small = image.scaled(16, 16)
    first = small.pixel(0, 0)
    return all(small.pixel(x, y) == first for x in range(16) for y in range(16))


def _engine(path):
    """Whether the video engine shows the video's picture: frames enough,
    each of its own time, and something on them."""
    from PySide6.QtCore import QUrl
    from PySide6.QtMultimedia import QMediaPlayer
    from subtitld.modules.video_engine.player import Player

    player = Player()
    times, pictures, failed = [], [], []

    def frame_came(frame):
        times.append(frame.startTime())
        # One in ten is looked at, the first among them.
        if len(times) % 10 == 1:
            pictures.append(frame.toImage())

    def status_changed(status):
        if status == QMediaPlayer.LoadedMedia:
            player.play()

    player.frameChanged.connect(frame_came)
    player.pictureFailed.connect(lambda: failed.append(True))
    player.mediaStatusChanged.connect(status_changed)
    player.setSource(QUrl.fromLocalFile(path))
    _wait(SECONDS * 1000)
    shown = len(set(times))
    blank = bool(pictures) and all(_plain(picture) for picture in pictures) \
        and all(picture == pictures[0] for picture in pictures)
    size = f'{pictures[0].width()}x{pictures[0].height()}' if pictures else 'no picture'
    print(f'{path}: the video engine showed {shown} frames ({size}), at {player.position()} of '
          f'{player.duration()} ms' + (', all of them one colour' if blank else '')
          + (', and said the picture cannot be decoded' if failed else ''), flush=True)
    player.close()
    return shown >= FRAMES and not blank and not failed and times == sorted(times)


def main(arguments):
    from PySide6.QtGui import QGuiApplication

    players = ('qt', 'engine')
    if arguments[:1] and arguments[0] in players:
        players, arguments = (arguments[0],), arguments[1:]
    app = QGuiApplication(sys.argv[:1])
    failed = []
    # Which of the two the preview has here when nothing is asked: a
    # package's test says which it expects (video-check.sh).
    from subtitld.modules import video_engine
    print(f"the preview's player here: {video_engine.said()}", flush=True)
    library = _library() if 'engine' in players else None
    for path in arguments:
        if 'qt' in players and not _qt(path):
            failed.append((path, "Qt's player"))
        if library is not None and not _engine(path):
            failed.append((path, 'the video engine'))
    for path, player in failed:
        print(f'::error::the picture of {path} does not come through {player}', flush=True)
    del app
    return 1 if failed or not arguments or ('engine' in players and library is None) else 0
