"""Subtitles that overlap in time, laid out on their row of the timeline.

They cascade: each box a step lower than the one it overlaps, all of them
as tall as the row leaves, the later in front. What shows of the ones behind
(their top, and their start) is what can be clicked; the selected one comes
in front of the rest. A subtitle that overlaps none has the whole row.

Nothing of this is kept in the subtitles: it is worked out from their times.
"""

from subtitld.modules import cue_kinds, session

STEP = 0.28         # of the row's height, from one box down to the next
MOST_STEPS = 0.6    # of the row's height, all the steps together
TOUCHING = 0.002    # seconds: overlapping by less is only touching


class Place:
    """Where one of the subtitles that overlap goes: its `level` (0 the
    highest box, at the back) of the `depth` levels its `group` takes."""
    __slots__ = ('level', 'depth', 'group')

    def __init__(self, level, group):
        self.level, self.depth, self.group = level, 1, group


def places(lane=None, only=None):
    """{id(subtitle): Place} of the subtitles that overlap another on their
    row (`lane`: subtitles.speaker_lane()'s); one that overlaps none is not
    in it. A hidden speaker's are not drawn, and take no room; nor do those
    `only`, a function of a subtitle, leaves out."""
    rows = {}
    hidden = {name for name, speaker in (session.SPEAKERS or {}).items() if (speaker or {}).get('hidden')}
    for cue in cue_kinds.subtitles(session.SUBTITLE.segments):
        if hidden and cue.get('speaker', 'A') in hidden or only is not None and not only(cue):
            continue
        rows.setdefault(lane(cue) if lane is not None else 0, []).append(cue)
    found = {}
    for cues in rows.values():
        cues.sort(key=lambda cue: cue['start'])
        group, until = [], None
        for cue in cues:
            if until is not None and cue['start'] < until - TOUCHING:
                group.append(cue)
                until = max(until, cue['end'])
                continue
            _place(group, found)
            group, until = [cue], cue['end']
        _place(group, found)
    return found


def _place(group, found):
    """Give each of `group`, in order of start, the highest level free."""
    if len(group) < 2:
        return
    ends = []           # when each level is free again
    for cue in group:
        level = next((number for number, end in enumerate(ends) if end - TOUCHING <= cue['start']), len(ends))
        ends[level:level + 1] = [cue['end']]
        found[id(cue)] = Place(level, group)
    for cue in group:
        found[id(cue)].depth = len(ends)


def band(place, top, height):
    """(top, height) of a box in the row at `top`, `height` tall."""
    if place is None:
        return top, height
    step = min(STEP * height, MOST_STEPS * height / (place.depth - 1))
    return top + step * place.level, height - step * (place.depth - 1)


def rank(cue, found):
    """What is in front has the higher rank: the selected one, then the lower box."""
    place = found.get(id(cue))
    return cue is session.SUBTITLE.selected, place.level if place is not None else 0


def in_front(cue, found):
    """The subtitles drawn over `cue`, where they overlap it."""
    place = found.get(id(cue))
    if place is None:
        return []
    own = rank(cue, found)
    return [other for other in place.group if other is not cue and rank(other, found) > own
            and other['start'] < cue['end'] and cue['start'] < other['end']]


def overlapping(cue, cues):
    """The ids of those of `cues` that overlap `cue` in time."""
    return {id(other) for other in cues if other is not cue
            and other['start'] < cue['end'] - TOUCHING and cue['start'] < other['end'] - TOUCHING}
