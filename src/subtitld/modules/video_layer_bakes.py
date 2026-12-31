"""Stretches of the preview with their video layers in them already, made in
the background and played in the place of the video and its layers.

Laying a video file, a render or a blur over every frame as it plays asks
a lot of the computer, all at the moment the frame is due. A bake is that
work done before: a short video of the frames as the preview shows them,
the layers on them (not the subtitles, titles or marks). The engine's
compositor plays it where there is one that is up to date, and goes on
laying the layers itself everywhere else.

- What is baked (`chunks`): the frames of the layers that cost something to
  show (a Video, a pile drawn from its render, a blur), not a pile of Fill,
  Shapes and Image alone. In pieces of PIECE seconds at most, on a grid, so
  that a change to a layer only has the pieces it is in made again.
- A bake is named by everything its frames are made of (`_what`): change a
  layer and its pieces have other names, none of them made yet, and the
  preview lays the layers itself at once. Undo it, and the ones made before
  are found again.
- Playing only: paused, stepped or scrubbed, a frame is the video's own with
  its layers laid on it, exactly.
- By a process of its own (`main`, WORKER_FLAG), at a low priority, and
  resting while the video plays (one at work beside it cost it one frame in
  ten), with the very code the engine lays the layers with, from the layers as they stood
  (`Baker`). Never a frame with a layer missing: a piece one of whose layers
  does not come is not kept.
- Beside the scrub copies, under LIMIT_BYTES, the least recently used going
  first; switched off with them (CONFIG['scrub_copies']) or by
  SUBTITLD_BAKES=0.
"""

import hashlib
import logging
import os
import pickle
import shutil
import subprocess
import sys
import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal

from subtitld.modules import cue_kinds, scrub_copy, session

log = logging.getLogger(__name__)

WORKER_FLAG = '--video-layer-bake-worker'
VERSION = 1                 # of how a bake is made: another, and all are made again
PIECE = 5.0                 # seconds
LARGEST = (1920, 1080)
CRF = 16
SUFFIX = '_baked.mkv'
LIMIT_BYTES = 4 * 1024 ** 3
FREE_BYTES = 2 * 1024 ** 3  # none is made with less than this free on the disk
BYTES_A_SECOND = 1024 ** 2  # what a piece not made yet is reckoned to take
REST_MS = 2000              # the layers have to stand as they are for this long
BATCH = 6                   # pieces a helper is given at a time
LAYER_WAIT = 30.0           # seconds a layer's picture is waited for
PULSE_MS = 100              # how often a helper at work is told whether the video plays


def enabled():
    return scrub_copy.enabled() and os.environ.get('SUBTITLD_BAKES', '').strip().lower() not in ('0', 'no', 'off', 'false')


class Piece:
    """Frames `first` to `end` (not included) with their layers on them, at `path` once made."""
    __slots__ = ('first', 'end', 'rate', 'path')

    def __init__(self, first, end, rate, path):
        self.first, self.end, self.rate, self.path = first, end, rate, path

    def ready(self):
        return self.path in _made

    def seconds(self, number):
        """Where frame `number` is in the bake: the middle of its time."""
        return (number - self.first + 0.5) / self.rate


_made = set()               # the paths of those made, as last seen
_failed = set()             # not tried again in this run


def broken(piece):
    """A bake that cannot be read: the layers are laid as they play."""
    _made.discard(piece.path)
    _failed.add(piece.path)


def _heavy(cue):
    from subtitld.modules import video_layer_builtin, video_layer_chain
    return video_layer_chain.has_effects(cue) and not video_layer_builtin.live(cue)


def _files(cue):
    """The files of a layer's Videos, as they are now."""
    from subtitld.modules import video_layer_builtin, video_layer_chain, video_layer_media
    out = []
    for item in video_layer_chain.active(cue):
        path = video_layer_media.resolve(item.get('settings') or {}) if item['id'] == video_layer_builtin.VIDEO else None
        if path:
            stat = os.stat(path)
            out.append((str(path), stat.st_size, stat.st_mtime_ns))
    return out


def pieces(structure):
    """The Pieces of the layers of `structure` (interface.
    video_layer_patches), in order. Those with a layer whose render is not
    made as it stands are left out: the preview shows such a layer as it can
    meanwhile."""
    from subtitld.modules import (video_layer_builtin, video_layer_chain, video_layer_masks, video_layer_render,
                                  video_layers)
    segments, rate = structure.segments, structure.rate
    if not structure.fingerprint or not segments or structure.moving is not None or structure.previews:
        return []
    layers = [(cue, *video_layers.frame_range(cue, rate)) for cue in cue_kinds.picture_layers(segments)
              if video_layer_chain.has_effects(cue)]
    runs = []
    for first, end in sorted((first, end) for cue, first, end in layers if _heavy(cue)):
        if runs and first <= runs[-1][1]:
            runs[-1][1] = max(runs[-1][1], end)
        else:
            runs.append([first, end])
    grid = max(1, int(round(PIECE * rate)))
    folder = str(session.PATH_SUBTITLD_DATA_PROXY)
    said = {}                       # id(cue) -> what of it a bake is made of, None while it is not made

    def what(cue):
        if id(cue) not in said:
            out = [structure.parts[id(cue)], structure.keys.get(id(cue)), _files(cue)]
            drawn = video_layer_builtin.live(cue) or video_layer_builtin.timed(cue) or video_layer_builtin.on_frame(cue)
            if not drawn and video_layer_render.state(cue, segments, structure.fingerprint, rate,
                                                      key=structure.keys.get(id(cue))) != video_layer_render.READY:
                out = None
            mask = video_layer_masks.mask_of(cue, segments) if out is not None else None
            if mask is not None:
                through = what(mask)
                out = None if through is None else out + [through]
            said[id(cue)] = out
        return said[id(cue)]

    out = []
    for start, stop in runs:
        first = start
        while first < stop:
            end = min(stop, (first // grid + 1) * grid)
            try:
                over = [what(cue) for cue, begins, ends in layers if begins < end and first < ends]
            except OSError:
                over = [None]
            if None not in over:
                name = hashlib.sha256(repr((VERSION, structure.fingerprint, round(rate, 4), first, end, LARGEST, CRF,
                                            over)).encode()).hexdigest()[:32]
                piece = Piece(first, end, rate, os.path.join(folder, name + SUFFIX))
                out.append(piece)
                if piece.path not in _made and piece.path not in _failed and os.path.isfile(piece.path):
                    _made.add(piece.path)
            first = end
    return out


def find(found, number):
    """The Piece among `found` (pieces()) that has frame `number` and is made, or None."""
    low, high = 0, len(found)
    while low < high:
        middle = (low + high) // 2
        if found[middle].end <= number:
            low = middle + 1
        else:
            high = middle
    if low < len(found) and found[low].first <= number and found[low].ready():
        return found[low]
    return None


# --------------------------------------------------------------------------- #
# Making them                                                                  #
# --------------------------------------------------------------------------- #
class Baker(QObject):
    """Has the bakes of the open project made, those playback comes to
    first. `scene()` is asked for the layers as they stand, `playing()`
    whether the video is; `touch()` says they may have changed. On the
    window's thread; what takes time is on one of its own."""
    _over = Signal()
    # What is baked, being baked or waiting is not what it was (`waiting`): from any thread.
    changed = Signal()

    def __init__(self, scene, playing=lambda: False, parent=None):
        super().__init__(parent)
        self.scene, self.playing = scene, playing
        self.closed = False
        self.process = None
        self.job = ()                   # the paths the helper is making, in order
        self.without = frozenset()      # the paths of those there is no room for
        self.lock = threading.Lock()
        self.looking = False
        self.again = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(REST_MS)
        self.timer.timeout.connect(self._look)
        self._over.connect(self._ended)
        self.rest = False               # the video plays: the helper at work rests
        self.pulse = QTimer(self)
        self.pulse.setInterval(PULSE_MS)
        self.pulse.timeout.connect(self._feel)

    def touch(self):
        if not self.closed and enabled():
            self.timer.start()

    def _feel(self):
        rest = bool(self.playing())
        if rest != self.rest:
            self.rest = rest
            self.changed.emit()

    def waiting(self, found):
        """[(a Piece, whether it is being made this moment)] of those of
        `found` (pieces()) still to be made, for the timeline to show. Not
        those that will not be: that failed, or there is no room for."""
        if self.closed or not enabled():
            return []
        making = None
        if self.process is not None and not self.rest:
            making = next((path for path in self.job if path not in _made and path not in _failed), None)
        return [(piece, piece.path == making) for piece in found
                if not piece.ready() and piece.path not in _failed and piece.path not in self.without]

    def _say(self):
        try:
            self.changed.emit()
        except RuntimeError:                # the window is gone
            pass

    def close(self):
        self.closed = True
        self.timer.stop()
        self.pulse.stop()
        self._stop()

    def busy(self):
        return self.timer.isActive() or self.looking or self.process is not None

    def _stop(self):
        with self.lock:
            process = self.process
            if process is not None and process.poll() is None:
                try:
                    process.kill()
                except OSError:
                    pass

    def _look(self):
        if self.closed or not enabled():
            return
        if self.looking:
            self.again = True
            return
        from subtitld.modules import video_layer_copies
        if video_layer_copies.making() or self.playing():
            self.timer.start()
            return
        scene = self.scene()
        if scene is None or not scene.structure.segments:
            self._stop()
            return
        video = dict(session.VIDEO) if isinstance(session.VIDEO, dict) else {}
        position = float(getattr(session.SUBTITLE, 'position', 0) or 0)
        self.looking, self.rest = True, False
        self.pulse.start()
        threading.Thread(target=self._work, args=(scene, video, position), name='video-layer-bakes', daemon=True).start()

    def _ended(self):
        self.looking = False
        self.pulse.stop()
        self.changed.emit()
        if self.again:
            self.again = False
            self.touch()

    def _work(self, scene, video, position):
        """What there is to make found out, and made, a batch at a time."""
        more = False
        try:
            more = self._make(scene, video, position)
        except Exception:
            log.exception('video layers: baking')
        finally:
            self.again = self.again or more
            try:
                self._over.emit()
            except RuntimeError:            # the window is gone
                pass

    def _make(self, scene, video, position):
        """One batch made. Whether there may be more to make."""
        found = scene.pieces()
        wanted, total = [], 0
        here = int(position * scene.structure.rate)
        # From the playhead on, then what is before it; as many as there is room for.
        ordered, without = sorted(found, key=lambda piece: (piece.end <= here, piece.first)), frozenset()
        for number, piece in enumerate(ordered):
            if piece.ready():
                try:
                    os.utime(piece.path)    # those of this project are kept longest
                    total += os.path.getsize(piece.path)
                    continue
                except OSError:
                    _made.discard(piece.path)
            total += (piece.end - piece.first) / piece.rate * BYTES_A_SECOND
            if total > LIMIT_BYTES:
                without = frozenset(one.path for one in ordered[number:])
                break
            if piece.path not in _failed:
                wanted.append(piece)
        self.without = without
        if not wanted or self.closed:
            return False
        folder = str(session.PATH_SUBTITLD_DATA_PROXY)
        os.makedirs(folder, exist_ok=True)
        if shutil.disk_usage(folder).free < FREE_BYTES:
            log.info('video layers: not baked, the disk is nearly full')
            self.without = frozenset(piece.path for piece in found)
            return False
        batch = wanted[:BATCH]
        structure = scene.structure
        job = {'video': {key: video.get(key) for key in ('filepath', 'framerate', 'duration', 'width', 'height')},
               'rate': structure.rate, 'fingerprint': structure.fingerprint, 'segments': structure.segments,
               'ffmpeg': str(session.FFMPEG_EXECUTABLE), 'encoder': scrub_copy.encoder(),
               'pieces': [(piece.first, piece.end, piece.path) for piece in batch]}
        self.job = tuple(piece.path for piece in batch)
        answered = self._run(pickle.dumps(job, pickle.HIGHEST_PROTOCOL), scene)
        if answered is None:
            return True                     # stopped: the layers changed
        for piece in batch:
            if piece.path not in _made:
                _failed.add(piece.path)     # said to be impossible, or the helper went away
        scrub_copy.prune(keep=batch[0].path, limit=LIMIT_BYTES, suffix=SUFFIX)
        return len(wanted) > len(batch)

    def _run(self, job, scene):
        """The helper given `job`: True once it is through, None when it was
        stopped, the layers being others by then."""
        if getattr(sys, 'frozen', False):
            command = [sys.executable, WORKER_FLAG]
        else:
            command = [sys.executable, '-m', 'subtitld', WORKER_FLAG]
        environment = dict(os.environ, QT_QPA_PLATFORM='offscreen')
        if not getattr(sys, 'frozen', False):
            known = environment.get('PYTHONPATH')
            environment['PYTHONPATH'] = str(session.PATH_SUBTITLD.parent) + (os.pathsep + known if known else '')
        options = {}
        if os.name != 'posix':
            options['startupinfo'] = session.STARTUPINFO
            options['creationflags'] = getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0)
        with self.lock:
            if self.closed:
                return None
            process = self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                                      stderr=subprocess.DEVNULL, env=environment, **options)
        watching = threading.Thread(target=self._watch, args=(process, scene), daemon=True)
        watching.start()
        self._say()
        try:
            # (Its end of the pipe is held open: closed, this program is gone, and it stops.)
            process.stdin.write(len(job).to_bytes(8, 'big') + job)
            process.stdin.flush()
            for line in process.stdout:
                word, _space, path = line.decode('utf-8', 'replace').rstrip('\r\n').partition(' ')
                if word == 'made':
                    _made.add(path)
                elif word == 'failed':
                    _failed.add(path)
                    log.info('video layers: not baked: %s', path)
                self._say()
        except OSError:
            pass
        finally:
            for pipe in (process.stdin, process.stdout):
                try:
                    pipe.close()
                except OSError:
                    pass
            process.wait()
            with self.lock:
                self.process = None
            self._sweep(f'.{process.pid}.part')
        return True if process.returncode == 0 else (None if self.closed or getattr(process, 'stopped', False) else True)

    @staticmethod
    def _sweep(ending):
        """What a helper that was stopped had begun is removed; what one
        left some other time too."""
        folder = str(session.PATH_SUBTITLD_DATA_PROXY)
        try:
            names = os.listdir(folder)
        except OSError:
            return
        for name in names:
            path = os.path.join(folder, name)
            try:
                if f'{SUFFIX}.' in name and name.endswith('.part') and (
                        name.endswith(ending) or time.time() - os.path.getmtime(path) > 3600):
                    os.remove(path)
            except OSError:             # its FFmpeg has not let it go yet: another time
                pass

    def _watch(self, process, scene):
        """The helper is told to rest while the video plays, and stopped once
        the layers are not those it was given."""
        resting = False
        while process.poll() is None:
            time.sleep(PULSE_MS / 1000)
            if self.rest != resting:
                resting = self.rest
                try:
                    process.stdin.write(b'r' if resting else b'g')
                    process.stdin.flush()
                except (OSError, ValueError):       # it is through
                    return
            if self.closed or scene.past():
                process.stopped = True
                try:
                    process.kill()
                except OSError:
                    pass
                return


# --------------------------------------------------------------------------- #
# The helper                                                                   #
# --------------------------------------------------------------------------- #
def command(ffmpeg, encoder, size, rate, output):
    """The FFmpeg that writes a bake of frames `size` (BGRX, as the engine makes them) given to it."""
    from subtitld.modules import video_layer_export
    # (Told how to turn them into YUV and tagged so: the engine reads them back by it.)
    turn = 'scale=out_color_matrix=bt709:out_range=tv:flags=accurate_rnd+full_chroma_int,format=yuv420p'
    if encoder == 'libx264':
        encode = ['-c:v', 'libx264', '-preset', 'veryfast', '-tune', 'fastdecode', '-crf', str(CRF)]
    else:
        encode = ['-c:v', 'mpeg4', '-q:v', '2']
    threads = str(max(1, (os.cpu_count() or 4) // 4))
    return [ffmpeg, '-hide_banner', '-loglevel', 'error', '-y', '-f', 'rawvideo', '-pixel_format', 'bgr0',
            '-video_size', f'{size[0]}x{size[1]}', '-framerate', video_layer_export._rate_text(rate), '-i', '-',
            '-vf', turn, *encode, '-g', str(max(1, int(round(rate / 2)))), '-bf', '0', '-threads', threads,
            '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709', '-color_range', 'tv',
            '-f', 'matroska', output]


def size_of(shown):
    """The size a video shown at `shown` (width, height) is baked at: its own, within LARGEST, in even numbers."""
    width, height = shown
    box = LARGEST if width >= height else LARGEST[::-1]
    scale = min(1.0, box[0] / width, box[1] / height)
    return max(2, int(round(width * scale / 2)) * 2), max(2, int(round(height * scale / 2)) * 2)


def bake(painter, decoder, size, first, end, rate, path, ffmpeg, encoder, go):
    """The frames `first` to `end` with `painter`'s layers on them written to
    `path`; none while `go` (an Event) is not set."""
    from PySide6.QtGui import QImage
    from subtitld.modules.video_engine import compositor, library
    partial = f'{path}.{os.getpid()}.part'
    process = subprocess.Popen(command(ffmpeg, encoder, size, rate, partial), stdin=subprocess.PIPE,
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, startupinfo=session.STARTUPINFO)
    try:
        scene = painter.scene()
        image = QImage(size[0], size[1], QImage.Format_RGB32)
        pixels, stride = library.pixels(image), image.bytesPerLine()
        for number in range(first, end):
            go.wait()
            limit = time.monotonic() + LAYER_WAIT
            while True:
                plan = scene.plan(number, number + 1 < end, size)
                if not plan.pending:
                    break
                if time.monotonic() > limit:
                    raise RuntimeError(f'a layer of frame {number} did not come')
                time.sleep(0.002)
            # (A little into its time: a container's times are rounded.)
            while decoder.frame_at((number + 0.25) / rate, pixels, stride, 200) is None:
                if time.monotonic() > limit:
                    raise RuntimeError(f'frame {number} was not decoded')
            for item in plan.items:
                if not compositor.as_layer(item).lay(pixels, size[0], size[1], stride):
                    raise RuntimeError(f'a layer of frame {number} could not be laid')
            process.stdin.write(memoryview(pixels).cast('B')[:stride * size[1]])
        process.stdin.close()
        process.stdin = None
        said = process.stderr.read()
        if process.wait() != 0:
            raise RuntimeError(said.decode(errors='replace').strip()[:300])
        os.replace(partial, path)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        try:
            os.remove(partial)
        except OSError:
            pass


def main():
    """The helper: a job on its input (its length, then a pickle of
    Subtitld's own), a line for each piece on its output."""
    source, out = sys.stdin.buffer, sys.stdout.buffer
    if os.name == 'posix':
        scrub_copy._low_priority()
    job = pickle.loads(source.read(int.from_bytes(source.read(8), 'big')))

    go = threading.Event()
    go.set()

    def told():
        while word := source.read(1):
            (go.clear if word == b'r' else go.set)()
        os._exit(3)                 # Subtitld closed it, or is no more

    threading.Thread(target=told, daemon=True).start()
    from PySide6.QtGui import QGuiApplication
    application = QGuiApplication(sys.argv[:1])
    session.VIDEO = dict(job['video'], framerate=job['rate'])
    session.FFMPEG_EXECUTABLE = job['ffmpeg']
    from subtitld.modules import video_layer_chain, video_layer_copies, video_layer_effects
    from subtitld.modules.segment import Subtitle
    session.SUBTITLE = Subtitle(segments=job['segments'])
    # Copies made already are read; none is made here.
    video_layer_copies.cancel_all()
    if any(not video_layer_effects.is_builtin(item['id']) for cue in job['segments']
           for item in video_layer_chain.active(cue)):
        # What an add-on's effect works on (a selection) says where its render is laid.
        from subtitld.modules.addons.manager import get_manager
        get_manager().discover()
    from subtitld.interface import video_layer_patches
    from subtitld.modules.video_engine import library
    decoder = library.Decoder(job['video']['filepath'], colors=library.COLORS_PREVIEW)
    size = size_of(decoder.shown_size())
    decoder.set_output(size)
    painter = video_layer_patches.PatchPainter()
    painter.for_engine()
    painter.know(job['video']['filepath'], job['fingerprint'], (decoder.width, decoder.height))
    failed = 0
    for first, end, path in job['pieces']:
        try:
            bake(painter, decoder, size, first, end, job['rate'], path, job['ffmpeg'], job['encoder'], go)
            word = 'made'
        except Exception as error:
            log.warning('video layers: a piece not baked: %s', error)
            word, failed = 'failed', failed + 1
        out.write(f'{word} {path}\n'.encode())
        out.flush()
    del application
    out.flush()
    os._exit(0)                     # (its threads wait for nothing)
