"""Subtitles drawn as pictures, for a file that carries pictures (IMSC's
Image Profile) and for a video they are burned into (modules.burned_video).

The preview's renderer (subtitle_renderer) draws each subtitle as the
preview shows it, in the chosen style, on a picture of the size asked for,
and gives back the subtitle cut out of that picture and where it was on it:
which is what a picture subtitle is. It runs in whatever thread asks, with
an event loop of its own while it waits for the helper.

Its layers are not kept: they are written out as they come, a few at a
time, so a long film does not hold all its pictures at once.

A cue whose theme is animated (modules.themes: an intro and an outro) is
drawn once settled, after its intro: a picture for a file. For a video
(`fps` given), its intro and outro a picture a frame, the time between
them one picture, from when nothing moves any more. Where something does go
on (a loop, a slow zoom: the page says so, modules.theme_moves), a picture a
frame there too, those of a loop drawn once and shown again each round.
Unless the cue is timed word by word: then a picture from each word's
start, and a picture a frame while a word moves as it is sung (the
theme's timing "sung"). So too, in a video, a timed subtitle in a style
that is not animated: a picture from each word's start, and a frame each
while a word wipes or pops in, as the preview draws it.

A cue with keyframes (modules.keyframes) is, for a video, a picture a frame
while a value of it moves, and a picture held from each moment a value
jumps to the next, drawn at the moment itself; with an animated theme, so
too between its intro and its outro. A picture for a file cannot move: it
shows the cue's base values, as a format with no animation writes them.
"""

import itertools
import os
import re
import time

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QImage

from subtitld.interface import subtitle_renderer
from subtitld.modules import cue_kinds, keyframes, markup, stacking, subtitle_styles, theme_moves, themes
from subtitld.modules.segment import text_of, timed_pieces

BATCH = 8                    # subtitles sent to the helper at once
VIDEO_QUALITY = 80           # a video's pictures, gone once it is written: Qt's lighter PNG compression, a few times faster
WAIT = 60.0                  # seconds one batch may take before it is given up on


def moments(segment, fps=None, style_id=None, moves=None):
    """[(the moment drawn, from, until)] in seconds: the pictures a cue is,
    each drawn at its moment and shown from `from` to `until`. One, over
    the whole cue, unless its theme is animated: then the one settled
    after the intro, or (`fps`) a frame each through the intro and the
    outro and one for the time between. For a video (`fps`), a subtitle
    timed word by word is a picture from each word's start too, and a frame
    each while a word wipes or pops in (still()). `style_id`: the style every
    subtitle is drawn in, as draw() takes it. `moves`: what goes on after
    the intro (modules.theme_moves), nothing when None."""
    start, end = float(segment['start']), float(segment['end'])
    timing = themes.animation(segment, style_id)
    if not timing and not (fps and ((timed_pieces(segment) and cue_kinds.kind_of(segment) == cue_kinds.SUBTITLE)
                                    or keyframes.moves(segment))):
        return [(start, start, end)]
    settled = min(end, start + timing[0]) if timing else start
    if not fps:
        return [(settled, start, end)]
    out = []

    def frames(first, last):
        number = 0
        while True:
            at = first + number / fps
            if at >= last - 1e-6:
                return
            out.append((at, at, min(last, first + (number + 1) / fps)))
            number += 1
    if not timing:
        still(segment, style_id, out, frames)
        return out
    leaving = max(settled, end - timing[1])
    if moves and not _timed(segment):
        if theme_moves.goes_on(moves):
            frames(start, end)
            return out
        settled = min(leaving, max(settled, start + theme_moves.settled(moves, timing[0] * 1000, fps)))
    frames(start, settled)
    middle(settled, leaving, segment, style_id, out, frames)
    frames(leaving, end)
    return out


def _timed(segment):
    return cue_kinds.kind_of(segment) == cue_kinds.SUBTITLE and bool(timed_pieces(segment))


def middle(first, last, segment, style_id, out, frames):
    """The pictures of an animated cue between its intro and its outro, into
    `out`: one, unless it is timed word by word: then one from each word's
    start, and `frames` while a word moves as it is sung."""
    if last <= first + 1e-6:
        return
    start = float(segment['start'])
    starts = sorted({start + piece['start'] for piece in timed_pieces(segment) or []
                     if piece['end'] > piece['start']})
    sung = themes.sung(segment, style_id) if starts else None
    moving = [(at, at + sung) for at in starts] if sung else []
    jumps, spans = _keyframe_motion(segment)
    _through(first, last, sorted(set(starts) | set(jumps)), moving + spans, out, frames)


def _keyframe_motion(segment):
    """(jumps, spans) of `segment`'s keyframes (keyframes.motion) in seconds
    of the video."""
    start = float(segment['start'])
    jumps, spans = keyframes.motion(segment)
    return [start + at for at in jumps], [(start + a, start + b) for a, b in spans]


def still(segment, style_id, out, frames):
    """The pictures of a subtitle timed word by word in a style that is not
    animated, into `out`: one from its start and from each word's, and
    `frames` while a word wipes or pops in (its effect, else the style's:
    subtitle_renderer), as the preview draws it."""
    start, end = float(segment['start']), float(segment['end'])
    pieces = timed_pieces(segment) if cue_kinds.kind_of(segment) == cue_kinds.SUBTITLE else None
    starts, moving = [], []
    if pieces:
        style = subtitle_styles.get(style_id) if style_id else subtitle_styles.of(segment)
        speaker = segment.get('speaker') if any(f.get('per_speaker') for f in style.fields) else None
        attributes = subtitle_styles.html_attributes(style.id, subtitle_styles.values(style.id, speaker))
        effects = subtitle_renderer._effects(pieces, attributes.get('data-karaoke-effect'))
        lengths = subtitle_renderer._lengths(pieces, effects)
        timed = [(piece, effect, length) for piece, effect, length in zip(pieces, effects, lengths)
                 if piece['end'] > piece['start']]
        starts = [start + piece['start'] for piece, _effect, _length in timed]
        moving = [(start + piece['start'], start + piece['start'] + length) for piece, effect, length in timed
                  if effect in ('wipe', 'pop')]
    # And, timed or not, while its keyframes move and from each jump.
    jumps, spans = _keyframe_motion(segment)
    _through(start, end, sorted(set(starts) | set(jumps)), moving + spans, out, frames)


def _through(first, last, starts, moving, out, frames):
    """Into `out`, from `first` to `last`: `frames` through each span in
    `moving` (those that meet run together), and between them a picture
    held from each moment in `starts` to the next."""
    spans = []
    for a, b in sorted(moving):
        a, b = max(first, a), min(last, b)
        if b <= a + 1e-6:
            continue
        if spans and a <= spans[-1][1] + 1e-6:
            spans[-1] = (spans[-1][0], max(spans[-1][1], b))
        else:
            spans.append((a, b))

    def hold(a, b):
        cuts = [a] + [at for at in starts if a + 1e-6 < at < b - 1e-6] + [b]
        for begin, until in zip(cuts, cuts[1:]):
            out.append((begin, begin, until))
    cursor = first
    for a, b in spans:
        if a > cursor + 1e-6:
            hold(cursor, a)
        frames(a, b)
        cursor = b
    if last > cursor + 1e-6:
        hold(cursor, last)


def draw(segments, size, folder, stem='', wait=WAIT, style_id=None, fps=None, span=None):
    """Draw `segments` on a picture `size` (width, height) pixels, in the
    style `style_id` for all of them (each its own, else the project's,
    when None), and write
    each as a PNG in `folder`: [{'start', 'end', 'path', 'x', 'y', 'width',
    'height', 'alt'[, 'forced']}], in the order of the subtitles, leaving
    out those with nothing to draw. An animated cue is a picture a frame of
    its intro and outro at `fps` (moments()); with `span` (from, until),
    only the pictures shown within it are drawn. Subtitles on screen at once
    are kept clear of each other as the preview keeps them (modules.stacking):
    `segments` holds all of them, so that those before the `span` count. `stem` begins each file's name; the
    files a drawing before left there by the same names are removed.

    Raises RuntimeError when this build cannot draw (no QtWebEngine) or the
    helper does not answer."""
    if not subtitle_renderer.available():
        raise RuntimeError('This build of Subtitld has no renderer to draw subtitles with')
    os.makedirs(folder, exist_ok=True)
    # The pictures of an export before, which a shorter one would leave
    # behind: its own names only, nothing else in the folder.
    for name in os.listdir(folder):
        if re.fullmatch(re.escape(stem) + r'\d{5}\.png', name):
            os.remove(os.path.join(folder, name))
    renderer = subtitle_renderer.SubtitleRenderer(disk_cache=None)
    renderer.size = (int(size[0]), int(size[1]))
    renderer.style_id = style_id
    # A style asked for is every subtitle's, whatever theme it has of its own.
    renderer.one_style = style_id is not None
    renderer.fps = fps
    # A video draws keyframes at each picture's own moment; a picture for a
    # file cannot move, and shows the cue's base values.
    renderer.keyframes = subtitle_renderer.KEYFRAMES_EXACT if fps else subtitle_renderer.KEYFRAMES_BASE
    pictures = []
    try:
        style = renderer._style()
        told = [segment for segment in segments if markup.plain(text_of(segment)).strip()]

        def within(segment, moves=None):
            return [moment for moment in moments(segment, fps, style_id, moves)
                    if span is None or (moment[2] > span[0] and moment[1] < span[1])]

        def drawable():
            for first in range(0, len(told), BATCH):
                group = told[first:first + BATCH]
                found = _moves(renderer, group, within, style_id, wait) if fps else {}
                for segment in group:
                    for moment in within(segment, found.get(id(segment))):
                        yield segment, moment
        shots, number = drawable(), 0
        made = {}                   # key -> (its place, path, width, height) of those written, for a video
        cues = [segment for segment in segments if cue_kinds.kind_of(segment) == cue_kinds.SUBTITLE
                and markup.plain(text_of(segment)).strip()]
        # A video shows one that follows another a little early once that one is gone.
        waits = stacking.waits(cues) if fps else {}
        places, shifts = {}, {}

        def measure(segment):
            if places.get(id(segment), False) is False:
                places[id(segment)] = renderer.measure(segment, style)
            return places[id(segment)]
        while True:
            batch = list(itertools.islice(shots, BATCH))
            if not batch:
                break
            unplaced = {id(segment): segment for segment, _moment in batch
                        if cue_kinds.kind_of(segment) == cue_kinds.SUBTITLE and id(segment) not in shifts}
            keys = [renderer._job(segment, at, *style)[0] for segment, (at, _from, _until) in batch]
            deadline = time.monotonic() + wait
            while True:
                if unplaced:
                    found = stacking.shifts(list(unplaced.values()), cues, measure)
                    shifts.update({cue: shift for cue, shift in found.items() if shift is not None})
                    unplaced = {cue: segment for cue, segment in unplaced.items() if cue not in shifts}
                if not unplaced and all(key in renderer.cache or key in made for key in keys):
                    break
                if time.monotonic() > deadline:
                    raise RuntimeError('The renderer did not draw the subtitles in time')
                for (segment, (at, _from, _until)), key in zip(batch, keys):
                    if key not in made:
                        renderer.layers([segment], at)
                _wait_a_little()
            # Two subtitles that show the same text the same way share a
            # key, and a layer: taken out of the cache once both are written.
            for (segment, (_at, begin, until)), key in zip(batch, keys):
                number += 1
                if key in made:
                    rect, image, path, width, height = made[key]
                else:
                    rect, image = renderer.cache[key]
                    path = None
                if rect is None:
                    continue
                begin = max(begin, waits.get(id(segment), begin))
                if until <= begin:
                    continue
                shift = shifts.get(id(segment), (0.0, 0.0))
                if path is None:
                    path, width, height = os.path.join(folder, f'{stem}{number:05d}.png'), image.width(), image.height()
                    if not image.save(path, 'PNG', VIDEO_QUALITY if fps else -1):
                        raise OSError(f'Could not write {path}')
                    if fps:
                        made[key] = (rect, None, path, width, height)
                picture = {'start': begin, 'end': until, 'path': path,
                           'x': int(round((rect.x() + shift[0]) * renderer.size[0])),
                           'y': int(round((rect.y() + shift[1]) * renderer.size[1])),
                           'width': width, 'height': height,
                           # The words it shows, which a player may speak or
                           # show in place of the picture.
                           'alt': markup.plain(markup.split_lead(text_of(segment))[1]).strip()}
                if fps:
                    # One of its cue's many: which cue is over which goes by when they start.
                    picture['cue_start'] = float(segment['start'])
                if segment.get('forced'):
                    picture['forced'] = True
                if segment.get('kind') == 'title':
                    # Drawn under a subtitle that shows with it (burned_video).
                    picture['title'] = True
                    if cue_kinds.layer_of(segment) > 1:
                        picture['layer'] = cue_kinds.layer_of(segment)
                pictures.append(picture)
            for key in set(keys):
                image = renderer.cache.pop(key, (None, None))[1]
                if image is not None:
                    renderer.bytes -= image.sizeInBytes()
    finally:
        renderer.close()
    return pictures


def _wait_a_little():
    """What came from the helper taken in, and a moment for more to come.

    No event loop with a timer that ends it: exports and their stills are
    drawn on threads of their own, and a QObject something is connected to
    must not be destroyed there. Qt holds a lock of its signals over it and
    PySide then waits for the GIL, while the main thread, connecting
    something, may hold the GIL and wait for that lock: Subtitld stood
    still for good (2026-12-31)."""
    QCoreApplication.processEvents()
    time.sleep(0.01)


def _moves(renderer, segments, within, style_id, wait):
    """{id(segment): what moves in it after its intro}, for the animated
    ones: told with the first picture of each, which is drawn anyway."""
    asked = {}
    for segment in segments:
        if themes.animation(segment, style_id) and not _timed(segment):
            first = next(iter(within(segment)), None)
            if first is not None:
                asked[id(segment)] = (segment, first[0])
    found, deadline = {}, time.monotonic() + wait
    while True:
        for one, (segment, at) in asked.items():
            moves = renderer.moves_of(segment, at)
            if moves is not None:
                found[one] = moves
        if len(found) == len(asked):
            return found
        if time.monotonic() > deadline:
            raise RuntimeError('The renderer did not draw the subtitles in time')
        for one, (segment, at) in asked.items():
            if one not in found:
                renderer.layers([segment], at)
        _wait_a_little()


def rgba(path):
    """The pixels of a PNG `draw` wrote, for the encoders of a disc's
    pictures (vobsub, pgs): four bytes a pixel, row after row, alpha not
    premultiplied."""
    image = QImage(path)
    if image.isNull():
        raise OSError(f'Could not read {path}')
    image = image.convertToFormat(QImage.Format_RGBA8888)
    width, height, line = image.width(), image.height(), image.bytesPerLine()
    data = bytes(image.constBits())[:line * height]
    if line == width * 4:
        return data
    return b''.join(data[row * line:row * line + width * 4] for row in range(height))
