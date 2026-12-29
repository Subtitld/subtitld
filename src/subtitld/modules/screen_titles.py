"""Titles told apart from subtitles, among the text read off a video's
picture (modules.screen_text), and what of it belongs together.

`sort_out()` takes a scan and what its lines were read as, and gives a list
of `Found`: each a piece of the text on screen, what it is taken for
(SUBTITLE, TITLE, or LEAVE for text in the scene and scraps), whether that
is sure, and the cue it makes. Nothing is added to the project: the review
(interface.screen_text_review) shows them, to be put right, first.

No single sign says what a text is. A subtitle comes back in the same place
and size, one after the other, in the middle, low or high. A title differs
from that run: elsewhere, another size, two sizes together. Text in the
scene leans, or never stands still. What is not clear is said to be unsure.

Lines make one title when they come and go together and are aligned,
whatever their sizes: looser than for a subtitle (screen_text.group), where
a big name over a small role would be two. A line the scan lost for a moment
(the shot changing under it) and found again is one line here.

The rules and their numbers are from a trial (SCREEN_TEXT_TITLES_PLAN.md):
no subtitle of 55 was taken for a title, and 58 titles of 60 were found
whole, 20 of them in a part no rule was made on.
"""

import difflib
import re
from dataclasses import dataclass, field

import numpy as np

from subtitld.modules import cue_kinds, markup, position, screen_text, title_themes

SUBTITLE, TITLE, LEAVE = 'subtitle', 'title', 'leave'

LEANS = 2.5                     # degrees: more, and it is written on something in the scene
SURE_READING = 0.6              # less, and the words may be anything
HELD_SECONDS = 0.5              # a title stands still this long at least
SHORT_TITLE = 1.0               # seconds: less is a flash, not a title to make again
SAME_LINE = 0.75                # how alike two readings of one line are
RUN = 3                         # as many alike, one after the other, are subtitles
MARKS = 3                       # as many times back in one place, and it is a channel's mark, not a title
MARK_APART = 5.0                # seconds a title is gone at least before it is taken as back
MARK_LIKENESS = 0.4             # a small mark over a moving picture is read another way each time
LABELS = 10                     # as many at once are the labels of a map or a table


@dataclass
class Line:
    """A line of text as one, though the scan may have lost it and found it again."""
    text: str
    confidence: float
    box: list                   # x0, y0, x1, y1 where it stood still, in pixels of the scan
    start: int                  # frames
    end: int
    parts: list                 # the screen_text.Line of it, the best read first
    lean: float = 0.0
    holds: bool = True

    @property
    def tall(self):
        return self.box[3] - self.box[1]


@dataclass
class Found:
    kind: str
    sure: bool
    cue: dict                   # the subtitle it makes; as_title() of it is the title
    lines: list = field(default_factory=list)       # [Line] of a title, the biggest first
    layer: dict = None          # the video layer that takes it out of the picture
    start: int = 0              # frames
    end: int = 0
    bounds: list = None         # x0, y0, x1, y1 around its text, in pixels of the scan
    there: bool = False         # the project has this title already
    look: dict = None           # a title's look, measured (modules.title_from_look), when it is copied

    @property
    def text(self):
        return markup.split_lead(self.cue.get('text') or '')[1]


def alike(a, b):
    a, b = ''.join(a.lower().split()), ''.join(b.lower().split())
    return difflib.SequenceMatcher(None, a, b).ratio()


def same_words(a, b):
    """Whether two readings are of the same words. Numbers have to be the
    same: "Chapter 1" and "Chapter 2" are two titles."""
    return re.findall(r'\d+', a) == re.findall(r'\d+', b) and alike(a, b) > SAME_LINE


def settled(line, text, confidence, rate):
    """`line` (screen_text.Line) where it stood still longest, without what
    was followed after it had gone."""
    looks = np.array([[float(value) for value in look[:7]] for look in line.looks])
    middles, tall = looks[:, 1:3], float(np.median(looks[:, 4]))
    play = max(4.0, 0.1 * tall)
    beside = [int((np.abs(middles - one).max(1) <= play).sum()) for one in middles]
    still = np.abs(middles - middles[int(np.argmax(beside))]).max(1) <= play
    x, y, w, h = np.median(looks[still][:, 1:5], 0)
    first, last = float(looks[still][0, 0]), float(looks[still][-1, 0])
    holds = (last - first >= HELD_SECONDS * rate and still.mean() >= 0.3) or last - first >= rate
    return Line(text=text, confidence=confidence, box=[float(x - w / 2), float(y - h / 2), float(x + w / 2), float(y + h / 2)],
                # One that never stood still has no such time: all of it.
                start=line.start if not holds or first - line.start < 0.8 * rate else int(first),
                end=line.end if not holds or line.end - last < 0.8 * rate else int(last) + 1,
                parts=[line], lean=float(np.median(np.abs(looks[still][:, 5]))), holds=bool(holds))


def in_scene(line):
    return line.lean > LEANS or not line.holds


def scrolls(line, rate):
    """Whether a line goes up or down the picture at an even pace, as credits do."""
    looks = np.array([[float(value) for value in look[:3]] for look in line.parts[0].looks])
    if len(looks) < 4 or looks[-1, 0] - looks[0, 0] < rate or line.lean > LEANS:
        return False
    across, down = np.ptp(looks[:, 1]), np.ptp(looks[:, 2])
    if down < 3 * line.tall or across > 0.1 * down:
        return False
    slope, offset = np.polyfit(looks[:, 0], looks[:, 2], 1)
    return float(np.abs(looks[:, 2] - (slope * looks[:, 0] + offset)).max()) < 0.05 * down


def clear(line):
    letters = sum(character.isalnum() for character in line.text)
    return line.confidence >= SURE_READING and letters >= 3 and letters >= 0.6 * len(line.text.replace(' ', ''))


def joined(lines, rate):
    """The same words in the same place, a moment apart, as one line."""
    found = []
    for line in sorted(lines, key=lambda line: line.start):
        before = next((other for other in reversed(found)
                       if -0.3 * rate <= line.start - other.end <= 0.8 * rate and same_words(other.text, line.text)
                       and abs(other.box[0] - line.box[0]) < 0.8 * line.tall
                       and abs(other.box[3] - line.box[3]) < 0.4 * line.tall), None)
        if before is None:
            found.append(line)
            continue
        better = line.confidence > before.confidence or \
            (line.confidence == before.confidence and line.end - line.start > before.end - before.start)
        before.end = max(before.end, line.end)
        before.holds = before.holds or line.holds
        before.lean = min(before.lean, line.lean)
        if better:
            before.text, before.confidence, before.box = line.text, line.confidence, line.box
            before.parts = line.parts + before.parts
        else:
            before.parts = before.parts + line.parts
    return found


def of_one_title(a, b, rate):
    """Whether two lines are parts of one title: there together, and beside
    or under one another, whatever their sizes."""
    both = min(a.end, b.end) - max(a.start, b.start)
    if both < 0.7 * max(a.end - a.start, b.end - b.start) \
            or min(abs(a.start - b.start), abs(a.end - b.end)) > 0.5 * rate:
        return False
    tall, least = max(a.tall, b.tall), min(a.tall, b.tall)
    gap = max(a.box[1], b.box[1]) - min(a.box[3], b.box[3])
    if gap < -0.5 * least:                      # side by side: words of one line
        return max(a.box[0], b.box[0]) - min(a.box[2], b.box[2]) < 1.6 * tall and \
            abs((a.box[1] + a.box[3]) - (b.box[1] + b.box[3])) < 0.8 * tall
    if gap > 1.3 * tall:
        return False
    return abs(a.box[0] - b.box[0]) < 0.7 * tall or abs(a.box[2] - b.box[2]) < 0.7 * tall \
        or abs((a.box[0] + a.box[2]) - (b.box[0] + b.box[2])) < 1.2 * tall


def _together(lines, rate):
    groups = []
    for line in sorted(lines, key=lambda line: (line.start, line.box[1])):
        near = [group for group in groups if any(of_one_title(line, other, rate) for other in group)]
        for group in near:
            groups.remove(group)
        groups.append(sum(near, []) + [line])
    return groups


def _bounds(lines):
    return [min(line.box[0] for line in lines), min(line.box[1] for line in lines),
            max(line.box[2] for line in lines), max(line.box[3] for line in lines)]


def sort_out(scan, texts, confidences, options=None):
    """[Found] of a scan (screen_text.Scan) whose lines read as `texts` with
    `confidences` (by line number), in the order they show."""
    options = dict(screen_text.DEFAULT_OPTIONS, **(options or {}))
    rate, (width, height) = scan.rate, scan.size
    read = [settled(line, texts[line.number], float(confidences.get(line.number, 0.0)), rate) for line in scan.lines
            if texts.get(line.number, '').strip() and confidences.get(line.number, 0.0) >= options['min_confidence']]
    lines = joined([line for line in read if line.end - line.start >= 5], rate)
    groups = _together([line for line in lines if clear(line) and not in_scene(line)], rate)
    box = {id(group): _bounds(group) for group in groups}
    tall = {id(group): float(np.median([line.tall for line in group])) for group in groups}

    def in_a_subtitles_place(group):
        x0, y0, x1, y1 = box[id(group)]
        return abs((x0 + x1) / 2 - width / 2) < 0.03 * width and (y0 > 0.72 * height or y1 < 0.16 * height)

    def comes_back(group):
        """Whether it is small and back in its place time and again: a channel's mark."""
        mine, words = box[id(group)], ' '.join(line.text for line in group)
        if tall[id(group)] > 0.08 * height:
            return False
        enough = MARK_LIKENESS if tall[id(group)] < 0.05 * height else SAME_LINE
        times = [(group[0].start, group[0].end)]
        for other in groups:
            its = box[id(other)]
            if other is not group and abs(its[3] - mine[3]) < 0.6 * tall[id(group)] \
                    and min(mine[2], its[2]) - max(mine[0], its[0]) > 0.4 * min(mine[2] - mine[0], its[2] - its[0]) \
                    and alike(words, ' '.join(line.text for line in other)) > enough:
                times.append((other[0].start, other[0].end))
        times.sort()
        return 1 + sum(b[0] - a[1] > MARK_APART * rate or b[0] - times[0][0] > 4 * MARK_APART * rate
                       for a, b in zip(times, times[1:])) >= MARKS

    def a_label(group):
        """Whether it came with many others: a map's, a diagram's."""
        start = min(line.start for line in group)
        return sum(abs(min(line.start for line in other) - start) < 0.5 * rate for other in groups) >= LABELS

    by_number = {part.number: line for line in lines for part in line.parts}
    found, titled = [], set()
    for group in groups:
        mine, size = box[id(group)], tall[id(group)]
        run = [other for other in groups if in_a_subtitles_place(other) and abs(tall[id(other)] / size - 1) < 0.25
               and abs(box[id(other)][3] - mine[3]) < 0.6 * size]
        if in_a_subtitles_place(group) and (len(run) >= RUN or mine[3] > 0.85 * height):
            continue                            # subtitles: made below, as ever
        titled.update(part.number for line in group for part in line.parts)
        start, end = min(line.start for line in group), max(line.end for line in group)
        short = end - start < SHORT_TITLE * rate
        doubted = comes_back(group) or a_label(group)
        cue = _title_cue(group, start, end, texts, scan, options)
        layer = None
        if options.get('remove'):
            layer = screen_text.removal_of([part for line in group for part in line.parts], cue, scan.size, rate,
                                           options['remove'])
        found.append(Found(LEAVE if short or doubted else TITLE, not in_a_subtitles_place(group) and not short
                           and not doubted, cue,
                           sorted(group, key=lambda line: -line.tall), layer, start, end, _bounds(group)))
    # The rest, as without titles: cues of their own, those of the scene and the scraps to be left out.
    scene = {part.number for line in lines if in_scene(line) or not clear(line) for part in line.parts
             if not (clear(line) and scrolls(line, rate))}
    rest = [line for line in scan.lines if line.number not in titled]
    runs = [group for group in groups if not any(part.number in titled for line in group for part in line.parts)]
    said = {part.number for group in runs for line in group for part in line.parts} \
        | {part.number for line in lines if clear(line) and scrolls(line, rate) for part in line.parts}
    # What stood too short a time to tell is left out too, and said to be unsure.
    for which, kind, known in (([line for line in rest if line.number in said], SUBTITLE, len(runs) >= RUN),
                               ([line for line in rest if line.number in scene - said], LEAVE, True),
                               ([line for line in rest if line.number not in scene | said], LEAVE, False)):
        part = screen_text.Scan(which, scan.size, rate, scan.detector, scan.looked_at, scan.frames_read)
        made = screen_text.cues(part, texts, confidences, options)
        layers = iter([cue for cue in made if cue_kinds.kind_of(cue) == cue_kinds.VIDEO])
        for cue in (cue for cue in made if cue_kinds.kind_of(cue) != cue_kinds.VIDEO):
            start, end = int(round(cue['start'] * rate)), int(round(cue['end'] * rate))
            own = _lines_of(cue, start, end, which, by_number)
            found.append(Found(kind, known, cue, own, next(layers, None), start, end,
                               _bounds(own) if own else [0, 0, width, height]))
    found.sort(key=lambda one: (one.start, one.end))
    return found


def _lines_of(cue, start, end, lines, by_number):
    """The Lines a cue of screen_text.cues was made of, the biggest first:
    those of its time whose words it has."""
    words, own = ' '.join(markup.split_lead(cue['text'])[1].split()), []
    for line in lines:
        one = by_number.get(line.number)
        if one is not None and one not in own and min(end, one.end) - max(start, one.start) > 0.5 * (one.end - one.start) \
                and any(' '.join(part.split()) in words for part in one.text.splitlines()):
            own.append(one)
    return sorted(own, key=lambda one: -one.tall)


def leave_what_is_there(found, segments):
    """Leave out the titles a scan before has already put in the project:
    the same words at the same time."""
    titles = [(float(cue['start']), ' '.join(markup.plain(markup.split_lead(title_themes.export_text(cue))[1]).split()))
              for cue in cue_kinds.of_kind(segments, cue_kinds.TITLE)]
    for one in found:
        if one.kind == TITLE and any(abs(start - one.cue['start']) < 0.2 and
                                     sorted(words.split()) == sorted(one.text.split()) for start, words in titles):
            one.kind, one.there = LEAVE, True


def look_alike(a, b):
    """Whether two pieces of text (Found) look like the same thing on
    screen: as tall, and on the same height of the picture or at the same edge."""
    if not a.lines or not b.lines:
        return False
    one, two = a.lines[0], b.lines[0]
    if abs(one.tall / two.tall - 1) > 0.2 or abs(a.bounds[3] - b.bounds[3]) > 0.6 * one.tall:
        return False
    middle = abs((a.bounds[0] + a.bounds[2]) - (b.bounds[0] + b.bounds[2])) / 2
    return min(middle, abs(a.bounds[0] - b.bounds[0]), abs(a.bounds[2] - b.bounds[2])) < 1.5 * one.tall


def _title_cue(group, start, end, texts, scan, options):
    """The cue of a title's lines: their words, a line each from the top, where they stood."""
    rows = []
    for line in sorted(group, key=lambda line: line.box[1] + line.box[3]):
        row = next((row for row in rows if abs((row[0].box[1] + row[0].box[3]) - (line.box[1] + line.box[3])) < line.tall), None)
        rows.append([line]) if row is None else row.append(line)
    text = '\n'.join(' '.join(line.text for line in sorted(row, key=lambda line: line.box[0])) for row in rows)
    bounds = _bounds(group)
    keypad = screen_text.keypad_of(bounds, scan.size)
    cue = {'start': round(start / scan.rate, 3), 'end': round(end / scan.rate, 3),
           'text': markup.with_alignment('', keypad) + text}
    if not options.get('places_only'):
        h, v = screen_text.margins_of(bounds, scan.size, keypad)
        position.store(cue, position.Place(h=h, v=v))
    return cue
