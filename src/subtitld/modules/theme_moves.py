"""What moves in a theme between its intro and its outro.

The page says it with each picture (subtitle_styles/host.js, `moving`), from
the animations it has; nothing is written in the theme for it:

    {"until": 1700, "from": 900, "loops": [1000], "always": false}

`until` is when the last animation that ends does, `loops` how long each that
never ends takes to be back where it was, `from` when the last of those has
begun, in ms of the cue; `always` that the theme goes by `--cue-time` itself.

A frame that shows what one before it showed is then that one's picture
(`fold`): a middle where nothing moves is one picture, one that loops a
picture for each frame of one round.
"""

import math
from functools import lru_cache

NEAR = 0.25                 # of a frame: as near as two moments of a loop have to be to be one


def moment(number, fps):
    """The ms of a cue's frame `number`, as a picture is asked for."""
    return int(round(number / fps * 1000))


def _still(moves, intro, fps):
    """The first frame from which nothing moves but what loops."""
    last = max(intro, moves.get('until') or 0, (moves.get('from') or 0) if moves.get('loops') else 0)
    return math.ceil(last / 1000 * fps - 1e-6)


def goes_on(moves):
    """Whether it moves all through its middle."""
    return bool(moves) and bool(moves.get('loops') or moves.get('always'))


def settled(moves, intro, fps):
    """The seconds into a cue from which it holds still, None when it never
    does. `intro` in ms."""
    return None if goes_on(moves) else _still(moves, intro, fps) / fps


def fold(offset, moves, intro, leaves, fps):
    """The ms of the first frame that shows what the one at `offset` does.
    `intro`, and `leaves`, when the outro starts, in ms."""
    if not moves or moves.get('always') or offset >= leaves:
        return offset
    first, number = _still(moves, intro, fps), int(round(offset * fps / 1000))
    if number <= first:
        return offset
    return moment(_first_like(number, first, tuple(moves.get('loops') or ()), fps), fps)


@lru_cache(maxsize=65536)
def _first_like(number, first, loops, fps):
    if not loops:
        return first
    rounds = [loop * fps / 1000 for loop in loops]          # in frames
    # By whole rounds of the longest back from it, the furthest first.
    longest = max(rounds)
    for back in range(int((number - first + NEAR) // longest), 0, -1):
        one = number - int(round(back * longest))
        if one >= first and all(abs((number - one) - round((number - one) / r) * r) <= NEAR for r in rounds):
            return one
    return number


def pictures(moves, intro, outro, length, fps):
    """How many pictures an export draws of a cue `length` ms long, whose
    intro and outro are those ms."""
    leaves = max(intro, length - outro)
    return len({fold(moment(n, fps), moves, intro, leaves, fps) for n in range(max(1, math.ceil(length / 1000 * fps - 1e-6)))})
