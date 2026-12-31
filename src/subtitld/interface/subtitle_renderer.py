"""The preview's subtitles, rendered as HTML and drawn with the video.

Each subtitle style is an HTML template (modules.subtitle_styles). A helper
process (subtitle_render_worker) loads the current style's template, with
subtitle_styles/host.js in it, and renders one subtitle at a time: the stage
the size the preview shows the video at, the subtitle on it, and, for an
animated style, its animations held at one moment. It sends back the capture
cropped to the subtitle, kept here as a layer. The preview draws the layer in
the video item's paint(), with the very frame it belongs with, so the two
never drift apart.

A title (modules.cue_kinds) is drawn by its title theme (modules.title_themes)
with its own settings: its jobs name the theme's template, which the
helper renders in views of its own.

A subtitle may be drawn with a style of its own (segment['theme']): its
job names that style's template, as a title's does. A speaker's own values
of a style's per-speaker fields make their subtitles' layers their own.

A style or title theme that is a theme file (modules.themes) is loaded from
the copy themes.served() keeps, its Content Security Policy in it; its jobs
say what host.js needs for it: what goes in its slots, whether it places
itself, how far its text is cut, and where its outro starts.

A layer is kept by a key of everything that changes its pixels: the style,
its template, its settings, the text, the size, the title-safe area and, for
an animated style, the subtitle's duration and the moment. Change any of them
and it is another layer; change one back and the old one is still there.

A subtitle timed word by word (modules.segment) lights up piece by piece:
each piece a span whose effect is a CSS animation (subtitle_styles/host.js),
from the piece's start, held at the moment like an animated style's. Its
layer is keyed by how many pieces have started, and a frame at a time only
while a piece wipes or pops in, so a song is a handful of layers a line.

Layers are kept on disk too (subtitle_disk_cache), so a project opened
again, or a setting set back days later, reads them instead of rendering.

Asked for a layer it does not have yet, the renderer queues it and answers
with another it has of that subtitle: the one of the moment nearest before
(a frame of its animation a little older; the first after when there is none
before), else the last it drew for it (stretched to the new size, or the
text before an edit). So a subtitle shows as soon as any layer of it is
there, and does not blink while a new one renders. `layer_ready` says when
to paint again. A subtitle on screen with no layer is urgent: it goes to the
helper at once, before what is rendered ahead, and the helper keeps a view
for urgent jobs alone. Rendering ahead (the subtitles after the playhead, so
each is ready when it comes) starts again from wherever the playhead goes.

The helper may be slower than the video plays: a computer busy with
something else, a heavy style, a big preview. A subtitle drawn a frame at a
time then takes more layers a second than the helper makes, and what is
asked for has to be chosen, or the helper spends itself on frames the
playhead has left and the subtitle never shows:

- Rendering ahead while playing takes each subtitle's first frame first,
  then the frames the helper can have ready by the time they show, going by
  how long its last layers took (`pace`): every frame when it keeps up,
  every few when it does not. The frames between are stood in for by the one
  before, so the animation is coarser, and on time.
- While the playhead moves (playing, or dragged), the frame on screen is
  asked for at once only when nothing close stands in for it, one such frame
  of a subtitle at a time, the latest: the one asked for before, not sent
  yet, is given up. It is the frame the playhead will be at when the layer
  comes, going by how long the last ones took.

A cue with keyframes (modules.keyframes) is drawn as it stands at the
moment: its job is made from the cue with every animated property at its
value then, so the key tells its frames apart by what they show, and two
frames that show the same (a value held) are one layer. The preview takes
the moment on a grid of frames from the cue's start, as it does for an
animated style, so what was rendered ahead is what is asked for; an export
of a video takes it as it comes (KEYFRAMES_EXACT), and one of pictures,
which cannot move, the cue's base values (KEYFRAMES_BASE). A cue whose
keyframes move is rendered ahead a frame at a time, as an animated style's.

Not all of it is the page's to draw, though. A cue's offset (its x and y)
and how opaque it is (modules.appearance) only move and fade the picture
its place and style draw, so the preview has that one picture rendered and
puts the two on it as it draws it (`_carry`): a subtitle that slides, fades
or follows a track is one layer for all its frames, in its place at every
frame however far the playhead jumps, with nothing to wait for and nothing
standing in at another frame's place. An export still has the page draw
them; so does the preview for a cue its place puts across the picture's
edge, whose picture is cut there and has not what the offset would bring
in.

A project just opened is rendered whole (render_all), to disk only, while
the helper has nothing else to do: every cue whose layers the disk does not
have yet, one job at a time, so playing it later reads them from disk
instead of racing the helper. Not an animated style's frames, which are a
layer each: those stay rendered ahead. A new size or style starts the pass
over, for that size or style.

The helper starts a second after Subtitld does (warm_up), or with the first
subtitle asked for if that is sooner, and again if it stops (a few times).
"""

import logging
import hashlib
import importlib.util
import json
import math
import os
import sys
import statistics
import time
from collections import OrderedDict, deque

import numpy
from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QRect, QRectF, QTimer, Signal, qVersion
from PySide6.QtGui import QImage, QPainter

from subtitld.interface.subtitle_render_worker import SCALING_VARIABLES
from subtitld.modules import appearance, cue_kinds, keyframes, look as subtitld_look, markup, position, session, stacking, subtitle_styles, theme_moves, themes, title_themes
from subtitld.modules.segment import EFFECTS, text_of, timed_pieces

log = logging.getLogger(__name__)

HOST_SCRIPT = session.PATH_SUBTITLD / 'subtitle_styles' / 'host.js'
DISK_CACHE = session.PATH_SUBTITLD_USER_CACHE / 'subtitle_layers.sqlite'
DISK_LIMIT_MB = 512
DISK_LOADS = 32              # layers read from disk at once, at most
WORKER_FLAG = '--subtitle-render-worker'
PAD = 0.03                   # around the cue, of the stage's height: shadows and glows
RAM_LIMIT = 192 * 2**20      # bytes of layers kept
AHEAD = 30.0                 # seconds of subtitles rendered ahead of the playhead
AHEAD_ANIMATED = 2.0         # an animated subtitle: a layer a frame, this far ahead
SIZE_SETTLE_MS = 200         # a size has to hold this long before layers are rendered at it
RESTARTS = 3                 # times the helper is started again after it stops
PACE = 0.03                  # seconds between two layers of the helper's, until it has made some
PACES = 8                    # layers the pace is taken over
IN_TIME = 1.5                # a frame is rendered ahead when it is due this many paces on, or more
SLOW = 0.05                  # a pace from which the helper is given one job a view, not two
SOON = 1.5                   # seconds (or SOON_PACES paces): a layer that stays, due this soon, goes before any frame
SOON_PACES = 6
CLOSE = 2.5                  # frames: a layer this little older (or two paces) stands in, and the frame is not asked for
TRIMMED_FROM = 0.5           # of the stage: a layer that covers this much has its empty border cut off
CARRIES = 32                 # pictures cut or faded for a cue moved or faded as it is drawn, kept
# What a cue's picture is carried by as it is drawn: all a cue may animate
# and still be one picture.
CARRIED = (appearance.X, appearance.Y, appearance.OPACITY)
SERIES = 2048                # moments of one subtitle remembered, before those gone from memory are let go
MOVES = 4096                 # animated subtitles and titles whose moves are remembered
SERIES_SEGMENTS = 128        # subtitles whose moments are remembered: those asked for latest
POP = 0.15                   # seconds a piece popping in takes to appear
NO_SANDBOX_EXIT = 75         # subtitle_render_worker: Chromium's sandbox cannot start here
# How a cue's keyframes are drawn (SubtitleRenderer.keyframes): at the frame
# of the cue's own grid the moment falls in (the preview), at the moment
# itself (an export of a video), or not at all, the cue's base values (an
# export of pictures).
KEYFRAMES_FRAMES = 'frames'
KEYFRAMES_EXACT = 'exact'
KEYFRAMES_BASE = 'base'


def available():
    """Whether this build has QtWebEngine."""
    try:
        return importlib.util.find_spec('PySide6.QtWebEngineWidgets') is not None
    except (ImportError, ValueError):
        return False


def _effects(pieces, default):
    """How each piece lights up: its own effect, else the style's."""
    default = default if default in EFFECTS else 'fill'
    return [piece.get('effect') if piece.get('effect') in EFFECTS else default for piece in pieces]


def _lengths(pieces, effects):
    """How long each piece's effect runs, in seconds: a pop is quick."""
    return [min(POP, piece['end'] - piece['start']) if effect == 'pop' else piece['end'] - piece['start']
            for piece, effect in zip(pieces, effects)]


def karaoke_html(pieces, default_effect='fill'):
    """A timed subtitle as the cue's HTML: each piece a span lit up from
    its start by its effect's animation (subtitle_styles/host.js), its
    formatting closed at its end and opened again in the next. Words before
    the first piece that takes time are there from the start, unlit."""
    effects = _effects(pieces, default_effect)
    texts = [piece['text'] for piece in pieces]
    texts[0] = markup.split_lead(texts[0])[1]
    for number in range(len(texts) - 1):
        texts[number], texts[number + 1] = markup.rebalance(texts[number], texts[number + 1])
    out = []
    for piece, text, effect, length in zip(pieces, texts, effects, _lengths(pieces, effects)):
        html = markup.to_html(text)
        if piece['end'] > piece['start']:
            html = (f'<span class="subtitld-k subtitld-k-{effect}" style="--k-start:{round(piece["start"] * 1000)}ms;'
                    f'--k-length:{max(1, round(length * 1000))}ms">{html}</span>')
        out.append(html)
    return ''.join(out)


def karaoke_moment(pieces, at, fps, default_effect='fill'):
    """(what sets this moment's picture apart, the moment in milliseconds)
    for a timed subtitle `at` seconds from its start: the pieces started,
    the moment the last of them did; while one wipes or pops in, the frame."""
    effects = _effects(pieces, default_effect)
    lengths = _lengths(pieces, effects)
    timed = [(piece, length) for piece, length in zip(pieces, lengths) if piece['end'] > piece['start']]
    started = [(piece, length) for piece, length in timed if piece['start'] <= at]
    for piece, effect, length in zip(pieces, effects, lengths):
        if effect in ('wipe', 'pop') and piece['start'] <= at < piece['start'] + length:
            frame = int(math.floor(at * fps + 1e-6))
            return ('frame', frame), int(round(frame / fps * 1000))
    if not started:
        # A moment before the first piece, which may start at 0.
        return ('started', 0), -1
    # Held where every piece started has finished lighting up, and before
    # the next starts; at least a millisecond after the last start
    # (Chromium holds an animation set exactly at its delay as not started).
    last = max(round(piece['start'] * 1000) for piece, _length in started)
    moment = max(round((piece['start'] + length) * 1000) for piece, length in started)
    following = [round(piece['start'] * 1000) for piece, _length in timed if piece['start'] > at]
    if following:
        moment = min(moment, min(following) - 1)
    return ('started', len(started)), max(moment, last + 1)


def theme_page(theme, segment=None):
    """What a job's page says for a theme file `theme` (modules.themes; None
    for a style that is not one): the slots besides "main" (a title's own,
    `segment`'s), their types, whether it places itself, how far its text is
    cut, how long its outro is."""
    if theme is None:
        return {'slots': None, 'slot_types': None, 'free': False, 'slice': 'none', 'outro': 0}
    slots, types = {}, {}
    is_title = isinstance(segment, dict) and theme.kind == 'title'
    settings = title_themes.values(segment) if is_title else {}
    for slot in theme.slots:
        key = slot['key']
        types[key] = slot['type']
        if key == 'main':
            continue
        # What the title has in it (modules.title_themes: fitted to the
        # slot, its default otherwise); nothing where a setting hides it.
        value = title_themes.slot_value(segment, key) if is_title else slot.get('default')
        if slot.get('visible_if') and not settings.get(slot['visible_if']):
            value = None
        if slot['type'] == 'image':
            value = value if isinstance(value, str) and value.startswith('data:image/') else None
        elif slot['type'] == 'list':
            value = [markup.to_html(item) for item in value if isinstance(item, str)] if isinstance(value, list) else None
        else:
            value = markup.to_html(value) if isinstance(value, str) and value.strip() else None
        slots[key] = value
    return {'slots': slots, 'slot_types': types, 'free': theme.ignores_position, 'slice': theme.slice,
            'outro': (theme.timing or {}).get('outro', 0)}


def trimmed(layer):
    """`layer` without the empty border of one that covers most of the stage. A theme
    laid over the whole picture (a title made in the original's look, one
    from the title editor) is captured whole, a line of text in it or not:
    megabytes a frame, and a picture that reaches the edge is taken for one
    cut there, which cannot be moved or faded as it is drawn (`_whole`)."""
    rect, image = layer
    if image is None or rect is None or image.isNull() or rect.width() * rect.height() < TRIMMED_FROM:
        return layer
    if image.format() != QImage.Format_ARGB32_Premultiplied:
        image = image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
    width, height = image.width(), image.height()
    drawn = numpy.frombuffer(image.constBits(), numpy.uint32).reshape(height, image.bytesPerLine() // 4)[:, :width] != 0
    rows, columns = numpy.flatnonzero(drawn.any(axis=1)), numpy.flatnonzero(drawn.any(axis=0))
    if not len(rows):
        return layer                    # nothing on it at this moment: a picture all the same
    top, bottom, left, right = int(rows[0]), int(rows[-1]) + 1, int(columns[0]), int(columns[-1]) + 1
    if (right - left) * (bottom - top) == width * height:
        return layer
    across, down = rect.width() / width, rect.height() / height
    return (QRectF(rect.x() + left * across, rect.y() + top * down, (right - left) * across, (bottom - top) * down),
            image.copy(left, top, right - left, bottom - top))


def template_of(style):
    """The file the helper loads for a style or title theme: a theme
    file's served copy, else the template in its folder."""
    if getattr(style, 'file', None) is not None:
        return themes.served(style.file)
    return style.path / style.template


def _digest(*parts):
    return hashlib.sha1(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:24]


def worker_command():
    """How to start the helper: this executable, with the worker's flag."""
    if getattr(sys, 'frozen', False):
        return sys.executable, [WORKER_FLAG]
    return sys.executable, ['-m', 'subtitld', WORKER_FLAG]


def worker_environment():
    """The helper's environment: Subtitld's, at scale 1, with this copy of
    Subtitld on the path when it runs from source."""
    environment = QProcessEnvironment.systemEnvironment()
    for name in SCALING_VARIABLES:
        environment.remove(name)
    if not getattr(sys, 'frozen', False):
        # The helper imports this very copy of Subtitld.
        path = str(session.PATH_SUBTITLD.parent)
        known = environment.value('PYTHONPATH')
        environment.insert('PYTHONPATH', path + (os.pathsep + known if known else ''))
    return environment


class SubtitleRenderer(QObject):
    """Layers of the preview's subtitles. Ask with `layers`; paint again on
    `layer_ready`."""

    layer_ready = Signal()
    inspected = Signal(object, object)      # what inspect() was asked with, and the answer (None: none)

    def __init__(self, parent=None, disk_cache=DISK_CACHE):
        """`disk_cache`: the file layers are kept in, or None for none."""
        super().__init__(parent)
        # What every page gets besides its template: host.js and Subtitld's fonts.
        fonts = sorted(path.name for path in session.PATH_SUBTITLD_GRAPHICS.glob('*.ttf'))
        self._host_digest = hashlib.sha1(HOST_SCRIPT.read_bytes() + json.dumps(fonts).encode()).hexdigest()
        self.disk = None
        if disk_cache is not None:
            from subtitld.interface.subtitle_disk_cache import SubtitleDiskCache
            try:
                disk_cache.parent.mkdir(parents=True, exist_ok=True)
                self.disk = SubtitleDiskCache(disk_cache, DISK_LIMIT_MB)
                self.disk.loaded.connect(self._loaded)
            except Exception as error:      # no disk cache is slower, not broken
                log.warning('no subtitle layers on disk: %s', error)
                self.disk = None
        self.loading = set()            # keys being read from disk
        self.disk_timer = QTimer(self)
        self.disk_timer.setInterval(10_000)
        self.disk_timer.timeout.connect(lambda: self.disk and self.disk.maintain())
        if self.disk is not None:
            self.disk_timer.start()
        self.cache = OrderedDict()      # key -> (QRectF of the stage, 0..1, or None; QImage or None)
        self.bytes = 0
        self.last = {}                  # id(segment) -> key of the layer last drawn for it
        self.moves = OrderedDict()      # an animated cue's key without its moment -> what moves in it (theme_moves)
        self.carried = {}               # id(segment) -> (x, y) of the stage that layer was moved by as it was drawn
        self.carries = OrderedDict()    # the pictures cut or faded for that, lately (`_carry`)
        # id(segment) -> (what it looked like, {moment in ms: key}): its
        # layers at the moments asked for, which stand in for one another
        # while it looks the same (`_nearest`). The segments asked for
        # lately: the latest last.
        self.series = OrderedDict()
        self.passing = {}               # id(segment) -> the key asked for it at once while the playhead moves
        self.moving = {}                # such a key -> id(segment): one of a segment's is with the helper at a time
        # Seconds from one layer rendered ahead to the next, lately, the
        # helper having more to do (its views work side by side: less than
        # a layer takes), and how long a layer asked for at once takes.
        self.pace = PACE
        self.paces = deque(maxlen=PACES)
        self._paced_from = None         # when the helper took, or gave back, a layer rendered ahead
        self.wait = PACE * 2
        self.waits = deque(maxlen=PACES)
        # key -> the cue's own middle, (x, y) fractions of the stage, for
        # the layers rendered while running (a layer read from disk has none).
        self.middles = {}
        self.places = {}                # key -> where a layer measured is (measure()), kept when its picture is not
        self.measured = {}              # id(segment) -> the key it was last measured by
        self.queue = OrderedDict()      # key -> job, waiting
        self.jobs = {}                  # key -> job, of the keys asked for lately (a read from disk may fail)
        self.sent = {}                  # job id -> job, with the helper
        self.next_id = 1
        self.size = None                # (width, height) in device pixels layers are rendered at
        self.style_id = None            # the style drawn with: the current one when None (an export may ask another)
        self.fps = None                 # frames a second animations are drawn at: the video's when None
        self.one_style = False          # style_id for every subtitle, its own theme or not (an export's choice)
        self.patch = None               # the title editor's: [[element, property, value]] tried over the theme's own
        self.tried_id = -1              # the latest of the jobs with a patch that came back
        self.keyframes = KEYFRAMES_FRAMES  # how a cue's keyframes are drawn (KEYFRAMES_*)
        self.pending_size = None
        self.size_timer = QTimer(self)
        self.size_timer.setSingleShot(True)
        self.size_timer.timeout.connect(self._settle_size)
        self.stats = {'rendered': 0, 'from_disk': 0, 'hits': 0, 'stand_ins': 0, 'misses': 0, 'restarts': 0,
                      'given_up': 0, 'left_out': 0}
        self.urgent = set()             # keys of queued or sent jobs a subtitle on screen waits for
        self.backlog = []               # the project's cues, rendered to disk while nothing else waits
        self.backlog_at = 0             # the next of them
        self.backlog_mark = None        # (style key, size) the pass renders for; another starts it over
        self.backlog_jobs = []          # (key, job) of the cue being gone through
        self.waiting = {}               # key -> when a subtitle on screen first lacked it
        self.gaps = []                  # ms subtitles on screen waited for their layer
        self._style_key = None
        self._template = None
        self._templates = {}            # a title theme's template -> (mtime, digest)
        self.process = None
        self.no_sandbox = False         # Chromium's sandbox could not start here
        self.helper_ready = False       # the helper ever had a page ready
        self.slots = 0                  # jobs the helper takes at once
        self.buffer = b''
        self.header = None

    # --- the helper --------------------------------------------------------
    def _start(self):
        if self.process is not None or self.stats['restarts'] > RESTARTS:
            return
        self.process = QProcess(self)
        program, arguments = worker_command()
        if self.no_sandbox:
            arguments = [*arguments, '--no-sandbox']
        self.process.setProcessEnvironment(worker_environment())
        self.process.setProcessChannelMode(QProcess.ForwardedErrorChannel)
        self.process.readyReadStandardOutput.connect(self._read)
        self.process.finished.connect(self._finished)
        self.process.start(program, arguments)
        self.slots = 0
        self.buffer, self.header = b'', None
        if self._template is not None:
            self._send({'cmd': 'template', 'path': str(self._template)})

    def _send(self, message):
        if self.process is not None:
            self.process.write(json.dumps(message).encode() + b'\n')

    def _finished(self, code, status):
        process, self.process = self.process, None
        if process is not None:
            process.deleteLater()
        self.slots = 0
        # What the helper had is asked for again.
        for job in reversed(list(self.sent.values())):
            self.queue[job['key']] = job
            self.queue.move_to_end(job['key'], last=False)
        self.sent.clear()
        if (code == NO_SANDBOX_EXIT or not self.helper_ready) and not self.no_sandbox:
            # The sandbox could not start (the helper said so, or it never
            # got as far as a page): once more, without it.
            # Its pages still reach nothing but local files (subtitle_render_worker).
            log.info("Chromium's sandbox cannot start here: rendering subtitles without it")
            self.no_sandbox = True
            self._start_and_schedule()
            return
        self.stats['restarts'] += 1
        log.warning('the subtitle renderer stopped (exit %s)', code)
        if self.queue:
            QTimer.singleShot(500, self._start_and_schedule)

    def _start_and_schedule(self):
        self._start()
        self.schedule()

    def _read(self):
        self.buffer += bytes(self.process.readAllStandardOutput())
        while True:
            if self.header is None:
                end = self.buffer.find(b'\n')
                if end < 0:
                    return
                try:
                    self.header = json.loads(self.buffer[:end])
                except ValueError:
                    self.header = {}
                self.buffer = self.buffer[end + 1:]
            size = self.header.get('bytes', 0)
            if len(self.buffer) < size:
                return
            header, data = self.header, self.buffer[:size]
            self.buffer, self.header = self.buffer[size:], None
            self._answer(header, data)

    def _answer(self, header, data):
        if header.get('ready'):
            self.helper_ready = True
            return
        if 'hello' in header:
            # Rendering ahead: two jobs a view, but for the one kept for urgent jobs.
            self.slots = max(1, int(header['hello'].get('views', 1)) - 1) * 2
            self.schedule()
            return
        job = self.sent.pop(header.get('id'), None)
        if job is not None and 'inspect' in job:
            self.inspected.emit(job['inspect'], header.get('inspect'))
            self.schedule()
            return
        if job is not None and not job['urgent'] and not job.get('background'):
            self._paced(time.perf_counter())
        elif job is not None and job['urgent']:
            self.waits.append(min(5.0, max(0.001, time.perf_counter() - job['since'])))
            self.wait = statistics.median(self.waits)
        if header.get('dropped'):
            if job is not None:
                self.moving.pop(job['key'], None)
                self.layer_ready.emit()         # asked for again, if it still shows
            self.schedule()
            return
        if job is not None and job.get('tried') is not None:
            self.moving.pop(job['key'], None)
            self.waiting.pop(job['key'], None)
        if job is not None and job['style'] == self._style_key and job['size'] == self.size:
            rect = header.get('rect')
            again = self._learn(job, header.get('moves'))
            if rect is None:
                layer = (None, None)
            else:
                width, height = job['size']
                x, y, w, h = rect
                image = QImage(data, header['w'], header['h'], header['w'] * 4,
                               QImage.Format_ARGB32_Premultiplied).copy()
                layer = trimmed((QRectF(x / width, y / height, w / width, h / height), image))
                middle = header.get('middle')
                if isinstance(middle, (list, tuple)) and len(middle) == 2:
                    self.middles[job['key']] = (float(middle[0]) / width, float(middle[1]) / height)
            self.stats['rendered'] += 1
            if self.disk is not None:
                self.disk.put(job['key'], *layer)
            if again is not None:
                self._store(again, layer)
            # One of the whole project's goes to disk alone, unless it was
            # asked for meanwhile: in memory it would push out what is needed now.
            if not job.get('background') or job['key'] in self.jobs:
                self._store(job['key'], layer)
                if job.get('tried') is not None and header['id'] > self.tried_id:
                    # Tried while the mouse moves, which has gone on since: the latest there is.
                    self.tried_id = header['id']
                    self.last[job['tried']] = job['key']
        self.schedule()

    def _learn(self, job, moves):
        """What moves in an animated cue, as its first picture says. The key
        this picture has from now on, when that is another."""
        if job.get('base') is None or not isinstance(moves, dict) or job['base'] in self.moves:
            return None
        self.moves[job['base']] = moves
        while len(self.moves) > MOVES:
            self.moves.popitem(last=False)
        offset = job['page']['offset']
        again = self._folded(job['base'], offset, *job['timing'])
        return _digest(job['base'], again) if again != offset else None

    def _folded(self, base, offset, intro, duration, outro):
        """The moment (ms) of the first frame that shows what the one at
        `offset` does, as far as is known."""
        moves = self.moves.get(base)
        if moves is None:
            return offset
        return theme_moves.fold(offset, moves, intro, max(intro, duration - outro), self.frame_rate())

    def moves_of(self, segment, at):
        """What moves in `segment` (modules.theme_moves); None while no
        picture of it as it stands at `at` seconds is rendered."""
        return self.moves.get(self._job(segment, at, *self._style())[1].get('base'))

    def _paced(self, now):
        """A layer rendered ahead came back: how long the helper takes for
        one, while it has more to do, is the time since the one before (or
        since it was given this one, having had none)."""
        if self._paced_from is not None:
            # The mean (two views done at once are a long time and none),
            # the longest left out: a template being loaded, the computer
            # looking away for a moment.
            self.paces.append(min(5.0, max(0.0, now - self._paced_from)))
            taken = sorted(self.paces)[:-1] if len(self.paces) >= 4 else self.paces
            self.pace = max(0.001, sum(taken) / len(taken))
        ahead = any(not job['urgent'] and not job.get('background') for job in self.sent.values())
        self._paced_from = now if ahead else None

    def _loaded(self, key, layer):
        """A layer read from disk, or None when it was not there after all."""
        self.loading.discard(key)
        if layer is None:
            if key in self.urgent or key in self.waiting:
                self.urgent.add(key)
                self._enqueue_render(key, first=True)
        else:
            self.stats['from_disk'] += 1
            self._store(key, trimmed(layer))      # (one kept before they were)
        self.schedule()

    def _store(self, key, layer):
        if key in self.cache:
            return
        if layer[1] is not None:
            self.bytes += layer[1].sizeInBytes()
        self.cache[key] = layer
        if key in self.places:
            self.places[key] = self._place_of(layer)
        self.jobs.pop(key, None)
        self.urgent.discard(key)
        self.moving.pop(key, None)
        asked = self.waiting.pop(key, None)
        if asked is not None:
            self.gaps.append((time.perf_counter() - asked) * 1000)
            if os.environ.get('SUBTITLD_DEBUG_RENDER'):
                log.debug('waited %.0f ms for a subtitle layer', self.gaps[-1])
        while self.bytes > RAM_LIMIT and len(self.cache) > 1:
            _key, (_rect, old) = self.cache.popitem(last=False)
            self.middles.pop(_key, None)
            if old is not None:
                self.bytes -= old.sizeInBytes()
        self.layer_ready.emit()

    def middle(self, segment):
        """The middle of the cue last drawn for `segment`, (x, y) fractions
        of the stage, or None when it is not known."""
        found = self.middles.get(self.last.get(id(segment)))
        moved = self.carried.get(id(segment))
        if found is None or moved is None:
            return found
        return (found[0] + moved[0], found[1] + moved[1])

    def warm_up(self):
        """Start the helper and load the style now, before the first
        subtitle (Chromium takes most of a second to start)."""
        self._style()
        self._start()

    def close(self):
        if os.environ.get('SUBTITLD_DEBUG_RENDER'):
            log.debug('subtitle renderer: %s', self.stats)
        self.disk_timer.stop()
        if self.disk is not None:
            self.disk.close()
        if self.process is not None:
            process, self.process = self.process, None
            process.finished.disconnect(self._finished)
            # What it still says while it quits is for no one: waiting for
            # it delivers that output, and _read has no process to read it.
            process.readyReadStandardOutput.disconnect(self._read)
            process.write(b'{"cmd": "quit"}\n')
            process.closeWriteChannel()
            if not process.waitForFinished(2000):
                process.kill()
                process.waitForFinished(1000)

    # --- the style ---------------------------------------------------------
    def _style(self):
        """The current style and the part of every key it gives; the helper
        is told when the template is another."""
        style = subtitle_styles.get(self.style_id)
        template = template_of(style)
        settings = subtitle_styles.values(style.id)
        variables = subtitle_styles.css_variables(style.id, settings)
        attributes = subtitle_styles.html_attributes(style.id, settings)
        try:
            source = template.read_bytes()
        except OSError:
            source = b''
        key = _digest(style.id, hashlib.sha1(source).hexdigest(), self._host_digest, qVersion(),
                      variables, attributes, session.CONFIG.get('videoplayer', {}).get('safe_margin_title_x', 10),
                      session.CONFIG.get('videoplayer', {}).get('safe_margin_title_y', 10))
        if key != self._style_key:
            self._style_key = key
            self.queue.clear()
            self.urgent.clear()
            self.waiting.clear()
            self.jobs.clear()
            self.moving.clear()
            self.passing.clear()
            if template != self._template:
                self._template = template
                self.sent.clear()
                self._send({'cmd': 'template', 'path': str(template)})
        return style, variables, attributes

    def frame_rate(self):
        """Frames a second an animation is drawn at: the one asked for (an
        export's), else the video's, else 25."""
        return float(self.fps or 0) or float(session.VIDEO.get('framerate') or 0) or 25.0

    # --- size --------------------------------------------------------------
    def set_size(self, width, height):
        """The size the preview shows the video at, in device pixels. Layers
        follow it once it holds still (a window being resized, a panel
        sliding in)."""
        size = (max(16, int(round(width))), max(16, int(round(height))))
        if self.size is None:
            self.size = size
        elif size != self.size and size != self.pending_size:
            self.pending_size = size
            self.size_timer.start(SIZE_SETTLE_MS)
        elif size == self.size:
            self.pending_size = None
            self.size_timer.stop()

    def _settle_size(self):
        if self.pending_size is not None:
            self.size, self.pending_size = self.pending_size, None
            self.queue.clear()
            self.urgent.clear()
            self.waiting.clear()
            self.jobs.clear()
            self.moving.clear()
            self.passing.clear()
            self.layer_ready.emit()

    # --- titles, and subtitles with a style of their own ---------------------
    def _template_digest(self, path):
        """A template a job names, by its content, read once a change."""
        try:
            stamp = path.stat().st_mtime_ns
        except OSError:
            stamp = None
        cached = self._templates.get(path)
        if cached is None or cached[0] != stamp:
            try:
                digest = hashlib.sha1(path.read_bytes()).hexdigest()
            except OSError:
                digest = ''
            cached = self._templates[path] = (stamp, digest)
        return cached[1]

    def _title_job(self, segment, at, carried=True):
        """What renders a title at `at` seconds, keyed: its theme's
        template, with its settings."""
        theme = title_themes.of(segment)
        settings = title_themes.values(segment)
        variables = title_themes.css_variables(theme, settings)
        attributes = title_themes.html_attributes(theme, settings)
        template = template_of(theme)
        extra = theme_page(theme.file, segment)
        if self.patch:
            extra['patch'] = self.patch
        text = text_of(segment)
        start, end = float(segment['start']), float(segment['end'])
        fps = self.frame_rate()
        offset = moment = 0
        if theme.animated:
            offset = moment = int(round(math.floor((at - start) * fps + 1e-6) / fps * 1000))
        safe = (session.CONFIG.get('videoplayer', {}).get('safe_margin_title_x', 10) / 100,
                session.CONFIG.get('videoplayer', {}).get('safe_margin_title_y', 10) / 100)
        width, height = self.size
        duration = int(round((end - start) * 1000))
        placed = position.of(segment)
        place = {'h': position.as_percent(placed.h), 'v': position.as_percent(placed.v),
                 'rotate': list(placed.rotate)} if placed.any() else None
        # A title's text is its theme's "main" part; its own place on the
        # keypad, its theme's placement where it has none.
        lead, body = markup.split_lead(text)
        align = markup.alignment(text) if lead else title_themes.alignment(theme, settings)
        html = markup.to_html(body) if body.strip() else None
        # Its own move, turn and size, on top of what its theme draws.
        transform = title_themes.drawn_transform(segment)
        # How opaque it is and how far it is moved (modules.appearance), put on
        # its picture as it is drawn in the preview, as a subtitle's are.
        drawn = appearance.drawn(segment)
        carry = None
        if drawn:
            drawn = dict(drawn, scale=1.0)              # a title's size is its transform's
            if carried and self.keyframes == KEYFRAMES_FRAMES:
                carry, drawn = (drawn['x'], drawn['y'], drawn['opacity']), None
        base = _digest('title', theme.id, self._template_digest(template), self._host_digest, qVersion(), variables,
                       attributes, safe, body, self.size, duration if theme.animated else None, place, align,
                       extra, transform, *((drawn,) if drawn else ()))
        times, timing = getattr(theme.file, 'timing', None), None
        if theme.animated and times and not self.patch:
            timing = times.get('intro', 0), duration, times.get('outro', 0)
            offset = moment = self._folded(base, offset, *timing)
        key = _digest(base, moment)
        page = {'html': html, 'align': align, 'vars': variables, 'attrs': attributes, 'aspect': width / height,
                'safe': safe, 'offset': offset, 'duration': duration, 'pad': PAD, 'place': place, 'direction': None,
                'bidi': None, 'look': None, 'writing': None, 'transform': transform, 'appearance': drawn, **extra}
        job = {'key': key, 'size': self.size, 'page': page, 'style': self._style_key, 'template': str(template)}
        if timing:
            job.update(base=base, timing=timing)
        if carry is not None:
            job['carry'] = carry
        return key, job

    # --- layers ------------------------------------------------------------
    def _own_style(self, segment, style):
        """The style `segment` is drawn with and what tells its job apart:
        its own (segment['theme']) where it names one there is, else
        `style`; with its speaker's own values of the per-speaker fields.
        (style, variables, attributes, template or None, key part); all but
        the style None when it is `style` as it is."""
        own_id = None if self.one_style else segment.get('theme')
        own = subtitle_styles.get(own_id) if own_id and own_id != style.id and own_id in subtitle_styles.available() \
            else style
        speaker = segment.get('speaker') if any(f.get('per_speaker') for f in own.fields) else None
        if own is style and not (speaker and subtitle_styles.speaker_values(own.id, speaker)):
            return own, None, None, None, None
        settings = subtitle_styles.values(own.id, speaker)
        variables = subtitle_styles.css_variables(own.id, settings)
        attributes = subtitle_styles.html_attributes(own.id, settings)
        template = template_of(own) if own is not style else None
        part = (own.id, self._template_digest(template) if template else None, variables, attributes)
        return own, variables, attributes, template, part

    def _at_moment(self, segment, at):
        """`segment` as it stands at `at` seconds, its keyframes worked out
        (modules.keyframes) as `keyframes` says; itself when it has none."""
        if not keyframes.animates(segment):
            return segment
        if self.keyframes == KEYFRAMES_BASE:
            return keyframes.base(segment)
        into = at - float(segment['start'])
        if self.keyframes != KEYFRAMES_EXACT:
            fps = self.frame_rate()
            into = math.floor(into * fps + 1e-6) / fps
        return keyframes.resolved(segment, max(0.0, into))

    def _job(self, segment, at, style, variables, attributes, carried=True):
        """What renders `segment` at `at` seconds, keyed. In the preview a
        cue moved by its offset or less than opaque is rendered without
        either, and the job says what to put on its picture as it is drawn:
        job['carry'], (x, y, opacity). `carried` False has the page draw
        them, as an export always does."""
        segment = self._at_moment(segment, at)
        if cue_kinds.kind_of(segment) == cue_kinds.TITLE:
            return self._title_job(segment, at, carried)
        style, own_variables, own_attributes, template, own_part = self._own_style(segment, style)
        if own_variables is not None:
            variables, attributes = own_variables, own_attributes
        text = text_of(segment)
        start, end = float(segment['start']), float(segment['end'])
        fps = self.frame_rate()
        offset, moment = 0, None
        pieces = timed_pieces(segment)
        # The style's way for a piece that has none of its own.
        default_effect = attributes.get('data-karaoke-effect')
        if style.animated:
            offset = int(round(math.floor((at - start) * fps + 1e-6) / fps * 1000))
            moment = offset
        elif pieces:
            moment, offset = karaoke_moment(pieces, at - start, fps, default_effect)
        safe = (session.CONFIG.get('videoplayer', {}).get('safe_margin_title_x', 10) / 100,
                session.CONFIG.get('videoplayer', {}).get('safe_margin_title_y', 10) / 100)
        width, height = self.size
        duration = int(round((end - start) * 1000))
        # Where it sits beyond the nine places: margins in from the edge it
        # is aligned to, and the degrees it is turned by (modules.position).
        placed = position.of(segment)
        place = {'h': position.as_percent(placed.h), 'v': position.as_percent(placed.v),
                 'rotate': list(placed.rotate)} if placed.any() else None
        # Which way the writing runs: a subtitle read from a file that says
        # so (TTML's tts:direction), else the page's own.
        direction = segment.get('direction') if segment.get('direction') in ('ltr', 'rtl') else None
        # And how a run of the other direction sits inside the line, where
        # the file forces it (TTML's tts:unicodeBidi).
        bidi = segment.get('bidi') if segment.get('bidi') in ('embed', 'override', 'isolate') else None
        # Written down the picture, in columns, as Japanese and Chinese may be
        # (TTML's tts:writingMode, WebVTT's vertical setting).
        writing = position.writing(segment) or None
        # What the file it came from says it should look like, as CSS over
        # the style's own rules (modules.look). What the file is silent
        # about the style still draws.
        styling = subtitld_look.css(subtitld_look.of(segment)) or None
        # How opaque and how big it is drawn (modules.appearance).
        drawn = appearance.drawn(segment)
        carry = None
        if drawn and carried and self.keyframes == KEYFRAMES_FRAMES:
            carry = (drawn['x'], drawn['y'], drawn['opacity'])
            if carry == (0.0, 0.0, 1.0):
                carry = None
            else:
                drawn = dict(drawn, x=0.0, y=0.0, opacity=1.0) if drawn['scale'] != 1.0 else None
        html = (karaoke_html(pieces, default_effect) if pieces else markup.to_html(text)) if text.strip() else None
        # The text, and for a timed one its pieces as drawn (their times and effects).
        base = _digest(self._style_key, text, html if pieces else None, self.size,
                       duration if moment is not None else None,
                       place, direction, bidi, styling, writing, own_part, *((drawn,) if drawn else ()),
                       *((self.patch,) if self.patch else ()))
        # One timed word by word moves as its words are sung, too.
        times, timing = getattr(style.file, 'timing', None), None
        if style.animated and times and not pieces and not self.patch:
            timing = times.get('intro', 0), duration, times.get('outro', 0)
            offset = moment = self._folded(base, offset, *timing)
        key = _digest(base, moment)
        page = {'html': html, 'align': markup.alignment(text),
                'vars': variables, 'attrs': attributes, 'aspect': width / height, 'safe': safe,
                'offset': offset, 'duration': duration, 'pad': PAD, 'place': place, 'direction': direction,
                'bidi': bidi, 'look': styling, 'writing': writing, 'appearance': drawn, **theme_page(style.file)}
        if self.patch:
            page['patch'] = self.patch
        job = {'key': key, 'size': self.size, 'page': page, 'style': self._style_key}
        if timing:
            job.update(base=base, timing=timing)
        if template is not None:
            job['template'] = str(template)
        if carry is not None:
            job['carry'] = carry
        return key, job

    # --- subtitles on screen at once ----------------------------------------
    def _place_of(self, layer):
        """(left, top, right, bottom), fractions of the stage, of the cue
        in a layer, without most of the room left around it for shadows
        (what stays keeps two stacked apart); None for an empty one."""
        rect = layer[0]
        if rect is None:
            return None
        y = PAD * 0.75
        x = y * self.size[1] / self.size[0]
        return rect.left() + x, rect.top() + y, rect.right() - x, rect.bottom() - y

    def _measure_job(self, segment, style):
        """The layer a cue is measured by: as it stands once its intro is
        over and its words are sung, without its keyframes. Its offset is
        drawn by the page here, not put on its picture as it is drawn
        (`_carry`): where it stands is then what an export measures, and
        the two stack alike."""
        start, end = float(segment['start']), float(segment['end'])
        timing = themes.animation(segment, self.style_id if self.one_style else None) or (0, 0)
        at = max(min(end, start + timing[0]), end - timing[1] - 0.001)
        return self._job(keyframes.base(segment) if keyframes.animates(segment) else segment, at, *style, carried=False)

    def measure(self, segment, style=None):
        """Where `segment` is drawn, for stacking.shifts(): its place, None
        when nothing of it is drawn, False while that is not rendered (it
        is asked for). One being edited is where it was until it is."""
        if not markup.plain(text_of(segment)).strip():
            return None
        key, job = self._measure_job(segment, style or self._style())
        place = self.places.get(key, False)
        if place is False and key in self.cache:
            place = self.places[key] = self._place_of(self.cache[key])
        if place is False:
            self.places[key] = False
            self._enqueue(key, job, first=True)
            self.schedule()
            return self.places.get(self.measured.get(id(segment)), False)
        self.measured[id(segment)] = key
        return place

    def shifts(self, showing, cues):
        """How far each subtitle of `showing` is moved clear of those of
        `cues` that began before it (modules.stacking)."""
        if self.size is None:
            return {id(cue): None for cue in showing}
        style = []                      # worked out once, and only when one overlaps another

        def measure(cue):
            if not style:
                style.append(self._style())
            return self.measure(cue, style[0])
        return stacking.shifts(showing, cues, measure)

    def _picture_job(self, segment, at, style, variables, attributes):
        """`_job` for what the preview draws: the cue's one picture when its
        offset and opacity can be put on it afterwards, the page's own
        drawing of them when that picture is cut by the picture's edge."""
        key, job = self._job(segment, at, style, variables, attributes)
        if job.get('carry') is not None:
            layer = self.cache.get(key)
            if layer is not None and not self._whole(layer):
                return self._job(segment, at, style, variables, attributes, carried=False)
        return key, job

    def _whole(self, layer):
        """Whether a layer is all of its cue: not cut by the stage's edge
        (the page cuts at it, and a layer that reaches it may be)."""
        rect, image = layer
        if image is None or rect is None:
            return True
        return rect.left() > 0 and rect.top() > 0 and rect.right() < 1 and rect.bottom() < 1

    def _carried_only(self, segment, style, variables, attributes):
        """Whether all that moves in `segment` is put on its picture as it
        is drawn (`_job`), so one picture does for every frame of it."""
        theme = title_themes.of(segment) if cue_kinds.kind_of(segment) == cue_kinds.TITLE \
            else self._own_style(segment, style)[0]
        if self.keyframes != KEYFRAMES_FRAMES or theme.animated:
            return False
        moving = [path for path in keyframes.kept(segment) or {} if keyframes.registered(path)]
        if not moving or any(path not in CARRIED for path in moving):
            return False
        key = self._job(segment, float(segment['start']), style, variables, attributes)[0]
        layer = self.cache.get(key)
        return layer is None or self._whole(layer)

    def _carry(self, layer, carry):
        """(`layer` as the cue is drawn moved by its offset and as opaque as
        it is, (x, y) of the stage it was moved by). `carry`: (x, y in
        percent of the picture, opacity), a job's. Moved by whole pixels of
        the picture as rendered, so it is as sharp as the page draws it, and
        cut at the picture's edge, as the page cuts it."""
        rect, image = layer
        if image is None or rect is None or self.size is None:
            return layer, (0.0, 0.0)
        x, y, opacity = carry
        width, height = self.size
        dx, dy = int(round(x / 100 * width)), int(round(y / 100 * height))
        moved = (dx / width, dy / height)
        memo = (id(image), dx, dy, int(round(opacity * 255)), width, height)
        found = self.carries.get(memo)
        if found is not None and found[0] is image:
            self.carries.move_to_end(memo)
            return found[1], moved
        w, h = int(round(rect.width() * width)), int(round(rect.height() * height))
        left, top = int(round(rect.x() * width)) + dx, int(round(rect.y() * height)) + dy
        seen = QRect(left, top, w, h).intersected(QRect(0, 0, width, height))
        if seen.isEmpty() or opacity <= 0 or w <= 0 or h <= 0:
            out = (None, None)
        else:
            picture = image
            if (seen.width(), seen.height()) != (w, h):
                across, down = image.width() / w, image.height() / h
                picture = image.copy(int(round((seen.x() - left) * across)), int(round((seen.y() - top) * down)),
                                     max(1, int(round(seen.width() * across))), max(1, int(round(seen.height() * down))))
            if opacity < 1:
                faded = QImage(picture.size(), QImage.Format_ARGB32_Premultiplied)
                faded.fill(0)
                painter = QPainter(faded)
                painter.setOpacity(opacity)
                painter.drawImage(0, 0, picture)
                painter.end()
                picture = faded
            out = (QRectF(seen.x() / width, seen.y() / height, seen.width() / width, seen.height() / height), picture)
        self.carries[memo] = (image, out)
        while len(self.carries) > CARRIES:
            self.carries.popitem(last=False)
        return out, moved

    def layers(self, segments, at, moving=False, rate=0.0):
        """[(QRectF of the stage, 0..1; QImage)] to draw for `segments`
        (those showing) at `at` seconds. Layers not rendered yet are queued,
        and stood in for by another of that segment: the one of the moment
        nearest before, else the last drawn for it.

        `moving`: the playhead is moving (the video plays, or the playhead
        is dragged), and `at` may not be asked for again. The frame is then
        asked for only when nothing close stands in for it, and the frame
        asked for before it, not sent to the helper yet, is given up: one
        such frame is with the helper at a time, the latest. Without it
        every layer asked for is rendered, as whoever asks for many at once
        and waits for them all needs.

        `rate`: how fast it plays (0 when it does not). The frame asked for
        at once is then the one the playhead will be at when it comes, going
        by how long the last ones took."""
        if self.size is None or not segments:
            return []
        style, variables, attributes = self._style()
        out = []
        for segment in segments:
            key, job = self._picture_job(segment, at, style, variables, attributes)
            self._note(segment, at, key)
            layer = self.cache.get(key)
            if layer is not None:
                self.cache.move_to_end(key)
                self.last[id(segment)] = key
                self.stats['hits'] += 1
                if moving:
                    self._give_up(segment)
            else:
                near = self._nearest(segment, at) if not self.patch else None
                # What was tried before this and is not with the helper yet will not be looked at.
                for one in [k for k, j in self.queue.items() if j.get('tried') == id(segment) and k != key]:
                    del self.queue[one]
                    self.urgent.discard(one)
                    self.jobs.pop(one, None)
                    self.waiting.pop(one, None)
                    self.moving.pop(one, None)
                if self.patch:
                    job['tried'] = id(segment)
                    self.moving[key] = ('tried', id(segment))       # one at a time with the helper
                if not moving:
                    self._enqueue(key, job, first=True)
                    self.waiting.setdefault(key, time.perf_counter())
                elif near is not None and 0 <= at - near[0] / 1000 <= max(CLOSE / self.frame_rate(), 2 * self.pace):
                    # A frame or two old, or no older than the helper's pace
                    # leaves them: by the time this one came, it would be
                    # older. And the view kept for what is asked at once
                    # stays free for a subtitle that has nothing yet.
                    self._give_up(segment)
                else:
                    self._ask_passing(segment, at, rate, style, variables, attributes)
                stand_in = self.cache.get(near[1]) if near is not None else self.cache.get(self.last.get(id(segment)))
                self.stats['stand_ins' if stand_in else 'misses'] += 1
                layer = stand_in
            # Where its offset has it at this moment, and as opaque: the
            # one standing in too, which is then in its place all the same.
            moved = None
            if layer is not None and job.get('carry') is not None:
                layer, moved = self._carry(layer, job['carry'])
            if moved is None:
                self.carried.pop(id(segment), None)
            else:
                self.carried[id(segment)] = moved
            if layer is not None and layer[1] is not None:
                out.append(layer)
        self.schedule()
        return out

    def inspect(self, segment, at, token):
        """Ask where the elements of `segment`'s theme are at `at` seconds,
        those numbered for it (modules.theme_design.marked): `inspected`
        says, with `token`. The one asked for before, not sent yet, is given up."""
        if self.size is None:
            return
        style, variables, attributes = self._style()
        _key, job = self._job(segment, at, style, variables, attributes)
        self.queue.pop('inspect', None)
        self.queue['inspect'] = dict(job, key='inspect', inspect=token, page=dict(job['page'], inspect=True))
        self.urgent.add('inspect')
        self.schedule()

    def _look(self, segment):
        """What the layers of `segment` at one moment and another have in
        common, as far as is cheap to tell: the style with its settings, the
        size and the text. Another look's layers are not this one's frames."""
        return (self._style_key, self.size, text_of(segment))

    def _note(self, segment, at, key):
        """`key` is `segment`'s layer at `at` seconds."""
        look = self._look(segment)
        known = self.series.get(id(segment))
        if known is None or known[0] != look:
            known = self.series[id(segment)] = (look, {})
            while len(self.series) > SERIES_SEGMENTS:
                self.series.popitem(last=False)
        self.series.move_to_end(id(segment))
        series = known[1]
        series[int(round(at * 1000))] = key
        if len(series) > SERIES:
            self.series[id(segment)] = (look, {moment: one for moment, one in series.items() if one in self.cache})

    def _nearest(self, segment, at):
        """(moment in ms, key) of the layer in memory of `segment`, as it
        looks now, nearest `at` seconds: the latest not after it, else the
        first after. None when none is in memory."""
        known = self.series.get(id(segment))
        if known is None or known[0] != self._look(segment):
            return None
        series = known[1]
        wanted = int(round(at * 1000))
        before = after = None
        for moment, key in series.items():
            if key not in self.cache:
                continue
            if moment <= wanted:
                if before is None or moment > before[0]:
                    before = (moment, key)
            elif after is None or moment < after[0]:
                after = (moment, key)
        return before or after

    def _ask_passing(self, segment, at, rate, style, variables, attributes):
        """Ask at once for a frame of `segment`, which the playhead is
        passing at `at` seconds with nothing close to stand in: the one it
        will be at when the layer comes, and not while one asked for so is
        with the helper (it is asked again when that one is back)."""
        asked = self.passing.get(id(segment))
        if asked is not None and any(job['key'] == asked for job in self.sent.values()):
            return
        fps = self.frame_rate()
        start, end = float(segment['start']), float(segment['end'])
        # No further than its last frame.
        ahead = min(at + self.wait * rate, max(at, end - 1 / fps)) if rate > 0 else at
        if self._animated(segment, style):
            ahead = start + math.floor((ahead - start) * fps + 1e-6) / fps      # the frame's own moment
        key, job = self._picture_job(segment, ahead, style, variables, attributes)
        self._note(segment, ahead, key)
        if key in self.cache:
            return                      # there already: the playhead comes to it
        self._give_up(segment, but=key)
        self.passing[id(segment)] = key
        self.moving[key] = id(segment)
        self._enqueue(key, job, first=True)
        self.waiting.setdefault(key, time.perf_counter())

    def _give_up(self, segment, but=None):
        """Give up the frame asked for `segment` at once while the playhead
        moved (unless it is `but`), if it is not with the helper yet: the
        playhead has left it."""
        key = self.passing.pop(id(segment), None)
        if key is None or key == but:
            if key is not None:
                self.passing[id(segment)] = key
            return
        self.moving.pop(key, None)
        if key in self.queue:
            del self.queue[key]
            self.jobs.pop(key, None)
            self.urgent.discard(key)
            self.waiting.pop(key, None)
            self.stats['given_up'] += 1

    def prefetch(self, segments, at, rate=0.0):
        """Render ahead: the subtitles from `at` on (sorted by start), so each
        is ready when it shows.

        `rate`: how fast the playhead moves (1 played as it is, 0 standing).
        Standing, everything ahead is rendered, in order. Moving, the layers
        that stay a while come first (a subtitle's one layer, the first
        frame of one drawn a frame at a time), and a frame is rendered only
        if the helper can have it ready by the time it shows, going by its
        `pace`: what it cannot is left out, and the frame before stands in
        for it."""
        if self.size is None or not segments:
            return
        style, variables, attributes = self._style()
        # From the playhead on: what was queued for elsewhere goes behind.
        for key in [k for k in self.queue if k not in self.urgent]:
            del self.queue[key]
            self.jobs.pop(key, None)
        # (moment, order, segment, held): the layers that stay a while (a
        # subtitle's one layer, a timed one's as each piece starts, the
        # first frame of one that moves), which are always rendered, and
        # the frames, which are when they can come in time.
        held, frames = [], []
        measured = 0                    # layers asked for to measure by, before all the others
        before = None                   # the subtitle before that ends last: one that overlaps it is measured
        for order, segment in enumerate(segments):
            start, end = float(segment['start']), float(segment['end'])
            if end <= at:
                continue
            if start > at + AHEAD:
                break
            is_title = cue_kinds.kind_of(segment) == cue_kinds.TITLE
            if not is_title:
                if before is not None and start < float(before['end']):
                    for cue in (before, segment):
                        key, job = self._measure_job(cue, (style, variables, attributes))
                        self.places.setdefault(key, False)
                        measured += bool(self._enqueue(key, job))
                if before is None or end > float(before['end']):
                    before = segment
            if self._animated(segment, style) and not self._carried_only(segment, style, variables, attributes):
                fps = self.frame_rate()
                # On the cue's own grid of frames, as it is asked for.
                number = max(0, math.floor((at - start) * fps + 1e-6))
                if number == 0:
                    # The frame it comes in with, from as far ahead as a
                    # subtitle that does not move: whatever the helper's
                    # pace, the subtitle is there when its time comes.
                    held.append((start, order, segment))
                    number = 1
                elif rate <= 0:
                    held.append((start + number / fps, order, segment))     # under a playhead standing
                    number += 1
                while start + number / fps < min(end, at + AHEAD_ANIMATED):
                    frames.append((start + number / fps, order, segment))
                    number += 1
            elif timed_pieces(segment) and not is_title:
                # A timed subtitle: a layer as each piece starts, and frames
                # through a wipe or a pop close to the playhead.
                fps = self.frame_rate()
                pieces = timed_pieces(segment)
                own_attributes = self._own_style(segment, style)[2] or attributes
                effects = _effects(pieces, own_attributes.get('data-karaoke-effect'))
                stills = {moment for moment in self._still_moments(segment) if moment < end}
                moments = set()
                for piece, effect, length in zip(pieces, effects, _lengths(pieces, effects)):
                    moment = max(start + piece['start'], at)
                    while effect in ('wipe', 'pop') and moment < min(start + piece['start'] + length, at + AHEAD_ANIMATED):
                        moments.add(moment)
                        moment += 1 / fps
                # Playing, not the pieces the playhead has left: the one
                # it is in, and those to come.
                showing = max((moment for moment in stills if moment <= at), default=None)
                held += [(moment, order, segment) for moment in stills if rate <= 0 or moment > at or moment == showing]
                frames += [(moment, order, segment) for moment in moments - stills if moment < end]
            else:
                held.append((start, order, segment))
        # By the moment each shows. The helper is busy with what it has, a
        # layer every `pace` seconds: a frame is queued when it can be ready
        # by its moment, and the held layer after it still by its own.
        wanted = sorted([(*one, True) for one in held] + [(*one, False) for one in frames], key=lambda one: one[:2])
        made = []                           # (key, job, held) of those not in memory, and their moments
        for moment, _order, segment, is_held in wanted:
            key, job = self._picture_job(segment, moment, style, variables, attributes)
            self._note(segment, moment, key)
            if key not in self.cache and key not in self.loading:
                made.append((moment, key, job, is_held))
        ready = (sum(1 for job in self.sent.values() if not job['urgent']) + measured) * self.pace
        if rate > 0:
            # A layer that stays, due soon, before any frame: the plan is
            # made again only as the playhead goes on, and what the helper
            # has taken meanwhile cannot be taken back.
            soon = at + max(SOON, self.pace * SOON_PACES) * rate
            made.sort(key=lambda one: (not (one[3] and one[0] <= soon), one[0]))
        coming = [moment for moment, _key, _job, is_held in made if is_held]     # the held layers' moments, in order
        for moment, key, job, is_held in made:
            if is_held:
                coming.pop(0)
            elif rate > 0 and not (self.disk is not None and key in self.disk.index):
                late = ready + self.pace * IN_TIME > (moment - at) / rate
                crowds = bool(coming) and ready + self.pace * (1 + IN_TIME) > (coming[0] - at) / rate
                if late or crowds:
                    self.stats['left_out'] += 1
                    continue
            if self._enqueue(key, job):
                ready += self.pace
        self.schedule()

    def _animated(self, segment, style):
        """Whether `segment` is drawn a frame at a time: its theme moves, or
        its keyframes do."""
        if self.keyframes != KEYFRAMES_BASE and keyframes.moves(segment):
            return True
        is_title = cue_kinds.kind_of(segment) == cue_kinds.TITLE
        return title_themes.of(segment).animated if is_title else self._own_style(segment, style)[0].animated

    def _still_moments(self, segment):
        """The moments a cue not animated changes at: its start and, timed,
        each piece's start (a wipe's or a pop's frames aside)."""
        start = float(segment['start'])
        pieces = timed_pieces(segment) if cue_kinds.kind_of(segment) != cue_kinds.TITLE else None
        return [start] + [start + piece['start'] for piece in pieces or ()]

    def render_all(self, segments):
        """Render the project's cues to disk while nothing else waits.
        `segments` is the live list: a cue added before the pass reaches it
        is rendered too."""
        if self.disk is None:
            return                      # nowhere to keep them
        self.backlog = segments
        self.backlog_at = 0
        self.backlog_mark = None
        self.backlog_jobs = []
        self._start()                   # it says hello, and the pass begins
        self.schedule()

    def _next_background(self):
        """(key, job) of the next layer of the project the disk lacks, or None."""
        if self.size is None or (self.backlog_mark == (self._style_key, self.size)
                                 and self.backlog_at >= len(self.backlog) and not self.backlog_jobs):
            return None                 # gone through already
        style, variables, attributes = self._style()
        mark = (self._style_key, self.size)
        if mark != self.backlog_mark:
            self.backlog_mark, self.backlog_at, self.backlog_jobs = mark, 0, []
        sent = {job['key'] for job in self.sent.values()}
        while True:
            while self.backlog_jobs:
                key, job = self.backlog_jobs.pop(0)
                if not (key in self.cache or key in self.disk.index or key in self.queue or key in self.loading
                        or key in sent):
                    return key, job
            if self.backlog_at >= len(self.backlog):
                return None
            segment = self.backlog[self.backlog_at]
            self.backlog_at += 1
            if not cue_kinds.draws_text(segment) or (self._animated(segment, style) and not self._carried_only(
                    segment, style, variables, attributes)):
                continue
            end = float(segment['end'])
            self.backlog_jobs = [self._picture_job(segment, moment, style, variables, attributes)
                                 for moment in sorted(set(self._still_moments(segment))) if moment < end]

    def _enqueue(self, key, job, first=False):
        """Have `key` made: read from disk when it is there, else rendered.
        True when it is queued for the helper by this."""
        if first:
            self.urgent.add(key)
        if key in self.cache or key in self.loading:
            return False
        self.jobs[key] = job
        if self.disk is not None and key in self.disk.index and (first or len(self.loading) < DISK_LOADS):
            # On disk: read, not rendered (a millisecond, not tens).
            self.loading.add(key)
            self.disk.get(key)
            return False
        return self._enqueue_render(key, first)

    def _enqueue_render(self, key, first=False):
        job = self.jobs.get(key)
        sent = next((s for s in self.sent.values() if s['key'] == key), None)
        if job is None or key in self.cache or (sent is not None and (sent['urgent'] or not first)):
            return False
        new = key not in self.queue
        self.queue[key] = job
        if first:
            self.queue.move_to_end(key, last=False)
        return new

    def schedule(self):
        if self.queue and self.process is None:
            self._start()
        if not self.slots:
            return                      # the helper has not said hello yet
        # Urgent jobs at once; the rest while the helper has room for them.
        # Of the frames asked for as the playhead passes a subtitle, one at
        # a time: the next is the latest asked for when this one is back.
        passing = {job['moving'] for job in self.sent.values() if job.get('moving')}
        for key in [k for k in self.queue if k in self.urgent]:
            owner = self.moving.get(key)
            if owner is not None:
                if owner in passing:
                    continue
                passing.add(owner)
            self._dispatch(key, urgent=True)
        # A slow helper is given one job a view: what it is given cannot be
        # taken back, and what is wanted next changes with the playhead.
        room = self.slots if self.pace < SLOW else max(1, self.slots // 2)
        ahead = sum(1 for job in self.sent.values() if not job['urgent'])
        for key in [k for k in self.queue if k not in self.urgent]:
            if ahead >= room:
                break
            self._dispatch(key, urgent=False)
            ahead += 1
        # Then the whole project, a job at a time: the helper shares the
        # computer with the video playing.
        if not self.queue and ahead == 0 and self.backlog:
            found = self._next_background()
            if found is not None:
                key, job = found
                self.queue[key] = dict(job, background=True)
                self._dispatch(key, urgent=False)

    def _dispatch(self, key, urgent):
        job = dict(self.queue.pop(key), id=self.next_id, urgent=urgent, moving=self.moving.get(key) if urgent else None,
                   since=time.perf_counter())
        self.next_id += 1
        if not urgent and not job.get('background') and self._paced_from is None:
            self._paced_from = time.perf_counter()      # the helper had none: this one's time starts here
        self.sent[job['id']] = job
        message = {'cmd': 'render', 'id': job['id'], 'size': job['size'], 'page': job['page'], 'urgent': urgent}
        if job.get('template'):
            message['template'] = job['template']
        self._send(message)

    def forget(self, segments):
        """Stand-ins only for these segments (the subtitles now loaded)."""
        alive = {id(segment) for segment in segments}
        self.last = {k: v for k, v in self.last.items() if k in alive}
        self.carried = {k: v for k, v in self.carried.items() if k in alive}
        self.series = OrderedDict((k, v) for k, v in self.series.items() if k in alive)
        self.passing = {k: v for k, v in self.passing.items() if k in alive}
        self.measured = {k: v for k, v in self.measured.items() if k in alive}
