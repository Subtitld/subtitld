"""Subtitles on screen at once: which show, and where each goes so that none
covers another. The preview and the exports that draw the subtitles
(interface.subtitle_pictures) both ask here, so they agree.

The one that starts first keeps its place. A later one that would cover it
is moved clear of it: up for one at the bottom of the picture, down for the
others (sideways for one written down the picture, in columns); past the
edge, the other way. One the user or its file placed, that follows
something or whose place or size moves by keys, is never moved
(`movable()`). Where a subtitle goes is worked out from those that began
before it, so it does not jump while it shows. None of it is kept in the
subtitles.

Overlapping by less than BRIEF is one subtitle following another a little
early, not two at once: the later waits until the first is gone, or each
line of a file timed that way would sit a line higher.
"""

from subtitld.modules import appearance, guides, markup, position
from subtitld.modules.segment import text_of

BRIEF = 0.1         # seconds
CLOSE = 1e-4        # of the picture: nearer than this is touching, not covering


def movable(cue):
    """Whether `cue` may be moved clear of another: not placed, turned,
    sized or animated by hand, nor following a guide or a track."""
    place = position.of(cue)
    return not (place.h or place.v or place.turned() or appearance.moved(cue) or position.moves(cue)
                or position.turns(cue) or guides.guide_ids(cue))


def _follows(cue, earlier):
    """Whether `cue` only starts a little before `earlier` ends."""
    return earlier['end'] - cue['start'] < BRIEF and cue['end'] > earlier['end']


def showing(cues, at):
    """Those of `cues` on screen at `at` seconds, the first to start first."""
    found = sorted((cue for cue in cues if cue['start'] <= at < cue['end']), key=lambda cue: cue['start'])
    return [cue for number, cue in enumerate(found) if not any(_follows(cue, other) for other in found[:number])]


def waits(cues):
    """{id(cue): when it shows} for those that wait for one before them."""
    found, active = {}, []
    for cue in sorted(cues, key=lambda cue: cue['start']):
        active = [other for other in active if other['end'] > cue['start']]
        until = [other['end'] for other in active if _follows(cue, other)]
        if until:
            found[id(cue)] = max(until)
        active.append(cue)
    return found


def shifts(wanted, cues, measure):
    """{id(cue): (x, y)} for each of `wanted` (some of `cues`): how far it is
    moved, in fractions of the picture, right and down; None while that is
    not known. `measure(cue)` is the (left, top, right, bottom) of what is
    drawn of a cue where it is placed, None when nothing is, False when
    it is not known yet."""
    order = sorted(cues, key=lambda cue: cue['start'])
    number_of = {id(cue): number for number, cue in enumerate(order)}
    first, until, begins = 0, None, []      # begins: where the run of overlapping cues each is in starts
    for number, cue in enumerate(order):
        if until is None or cue['start'] >= until:
            first, until = number, cue['end']
        until = max(until, cue['end'])
        begins.append(first)

    # Each that matters, with those before it that it must keep clear of.
    before, asked = {}, [number_of[id(cue)] for cue in wanted]
    while asked:
        number = asked.pop()
        if number in before:
            continue
        cue = order[number]
        found = [other for other in range(begins[number], number)
                 if order[other]['end'] > cue['start'] and not _follows(cue, order[other])]
        before[number] = found if found and movable(cue) else []
        asked.extend(before[number])

    moved, areas = {}, {}
    # What stands in nobody's way is not measured.
    in_the_way = {other for found in before.values() for other in found}
    for number in sorted(before):
        cue = order[number]
        area = measure(cue) if before[number] or number in in_the_way else None
        shift = (0.0, 0.0)
        if before[number]:
            others = [areas[other] for other in before[number]]
            if area is False or False in others:
                area, shift = False, None
            elif area is not None:
                shift = _clear(area, [other for other in others if other is not None], cue)
        moved[number] = shift
        areas[number] = _shifted(area, shift) if area else area
    return {id(cue): moved[number_of[id(cue)]] for cue in wanted}


def _shifted(area, shift):
    return area[0] + shift[0], area[1] + shift[1], area[2] + shift[0], area[3] + shift[1]


def _covers(area, other):
    return (area[0] < other[2] - CLOSE and other[0] < area[2] - CLOSE
            and area[1] < other[3] - CLOSE and other[1] < area[3] - CLOSE)


def _clear(area, others, cue):
    """The (x, y) that takes `area` clear of `others`; (0, 0) when it is."""
    if not any(_covers(area, other) for other in others):
        return 0.0, 0.0
    align = markup.alignment(text_of(cue))
    if position.writing(cue):
        axis, back = 0, align % 3 != 1      # columns: away from the left edge for one there, else to the left
    else:
        axis, back = 1, align <= 3          # lines: up for one at the bottom, else down
    for backwards in (back, not back):
        shift = _along(area, others, axis, backwards)
        moved = _shifted(area, shift)
        if moved[axis] >= -CLOSE and moved[axis + 2] <= 1 + CLOSE:
            return shift
    # No room either way: as far as the picture goes.
    limit = -area[axis] if back else 1 - area[axis + 2]
    limit = min(0.0, limit) if back else max(0.0, limit)
    return (limit, 0.0) if axis == 0 else (0.0, limit)


def _along(area, others, axis, backwards):
    """How far `area` goes along `axis` until it covers none of `others`."""
    amount = 0.0
    while True:
        shift = (amount, 0.0) if axis == 0 else (0.0, amount)
        hit = [other for other in others if _covers(_shifted(area, shift), other)]
        if not hit:
            return shift
        amount = min(other[axis] for other in hit) - area[axis + 2] if backwards \
            else max(other[axis + 2] for other in hit) - area[axis]
