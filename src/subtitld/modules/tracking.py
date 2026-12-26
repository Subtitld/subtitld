"""Motion tracking: a cue that follows something in the picture
(MOTION_TRACKING_PLAN.md).

A tracker (an add-on with the `video.track` task) follows a box the user
drew on one frame of the cue, the reference frame, through the cue's span.
What it found is kept with the cue as its 'tracking', and links turn it into
ordinary keys (modules.keyframes) on the properties the user picked:

    {'tracking': {
        'tracker': 'point-tracker/surface',
        'reference': 1.24,                 # seconds from the cue's start
        'box': [0.42, 0.31, 0.10, 0.22],   # on the reference frame: x, y, w, h
        'rate': 29.97,                     # frames a second it was tracked at
        'samples': [[0.0, 0.47, 0.42, 0.10, 0.22, 0.93], ...],
        'links': [{'channel': 'x', 'property': 'position.h'},
                  {'channel': 'y', 'property': 'position.v', 'factor': 0.5}],
        'anchor': {'h': '10%', 'v': '8%'}, # the margins on the reference frame
        'smoothing': 0.2, 'tolerance': 0.002}}

A sample is [t, x, y, w, h, confidence]: t in seconds from the cue's start,
like a key, so moving the cue moves its track; x and y the centre of the
tracked box and w and h its size, all fractions of the picture's width and
height; confidence 0 to 1, 0 when the tracker lost it there.

The channels are 'x' and 'y', the box's centre, 'w' and 'h', its size,
and 's', how many times bigger it is (the square root of its area's ratio)
less 1, so linked to a scale it grows as the box does. A link is relative: on the reference frame the cue stands where the
user placed it (its 'anchor'; a video layer's region linked across or down
is centred there on the tracked box instead, its size kept), and only how much the channel changed since
that frame is added, times the link's 'factor' (1 when it says none; -1
the other way, 0.5 half as far). A channel may drive several properties
and a property be driven by several channels (their changes add up); one
link per channel and property.

A link drives a margin (position.h or position.v), through
position.dragged, which knows from which edge an alignment counts and in
which direction; a channel linked across (x to the vertical margin) moves
it by the same fraction of the picture. Or a drawn mask's region (below).
Or any other registered property (modules.keyframes) that holds one
number, an angle or a length and that the cue's kind may animate: its
value on the reference frame plus the change times the factor, a whole
picture's width or height of change being 1 of a number, 360 degrees of an
angle and 100% of a length (UNITS); a subtitle's offset (modules.appearance)
is a number in percent of the picture, so 100 of it (PERCENT_NUMBERS).

A linked value can be corrected by hand where the track is off: its
'adjust' holds, for each property, keys of how much to add to what the
track gives, [[t, amount], ...] in seconds from the cue's start and in the
property's own units (a margin's percent of the picture, a region's
fraction of it, a number's own), a straight line between two and held
before the first and after the last. They are kept with the track, so
making the keys again (new links, smoothing, the guide tracked again)
keeps them; modules.recording puts them there from a drag on the preview.

    'adjust': {'region.x': [[0.8, 0.0], [1.6, 0.04]]}

The track is kept so the links, the smoothing and the tolerance can change
without tracking again, and so the keys it made can be told from keys made
by hand: they are the linked properties' keys inside the track's span
(`span`), and nothing outside it is touched.

A cue that was never tracked has no 'tracking', so it is as it always was.

A track is made on a guide (modules.guides), a video layer that is never
drawn: the guide holds it with no links, and a cue that follows the guide
holds a copy of the part of it its span covers, with the guide's id
('guide'), its own links and its anchor. A cue may follow several guides,
each property linked to one at most: its 'tracking' is then a list of
such copies, one a guide (a cue that follows one, or holds a track of its
own, has the dict alone, as before). A video layer follows through where
it is laid (modules.video_layer_place): the channels drive 'region.x',
'region.y', 'region.w' and 'region.h', each keyed on its own; a size
grows or shrinks about the region's centre (so a linked width keys x
too), and a size not linked stays. Its turn is a one-number property like
any other.

Pure Python, standard library only, with nothing from Qt, like
modules.keyframes.
"""

import copy
import math

from subtitld.modules import appearance, cue_kinds, keyframes, markup, position, video_layer_place
from subtitld.modules.segment import text_of

CHANNELS = ('x', 'y', 'w', 'h', 's')
# The properties a channel may drive besides any registered one-number
# property: a subtitle's two margins, and a video layer's region's x, y,
# w and h (worked out together, a size about the centre).
MARGIN_TARGETS = tuple(position.MARGIN_PATHS.values())
REGION_TARGETS = ('region.x', 'region.y', 'region.w', 'region.h')
TARGETS = MARGIN_TARGETS + REGION_TARGETS
# What a whole picture's width or height of change is, in a property's own
# units, with a factor of 1.
UNITS = {keyframes.NUMBER: 1.0, keyframes.ANGLE: 360.0, keyframes.LENGTH: 100.0}
# Numbers counted in percent of the picture, not in its fractions.
PERCENT_NUMBERS = (appearance.X, appearance.Y)
FACTOR_LIMIT = 100.0
MIN_SIDE = 0.001                   # the smallest a region's size is made
DEFAULT_LINKS = ({'channel': 'x', 'property': position.MARGIN_PATHS['h']},
                 {'channel': 'y', 'property': position.MARGIN_PATHS['v']})
REGION_LINKS = ({'channel': 'x', 'property': 'region.x'},
                {'channel': 'y', 'property': 'region.y'})
DEFAULT_SMOOTHING = 0.2
DEFAULT_TOLERANCE = 0.002          # fractions of the picture: about 2 px across 1080p
# A lost stretch shorter than this is bridged by a straight line; a longer
# one holds the last place found.
BRIDGE_SECONDS = 0.5
# The widest smoothing (1) is a gaussian of this many seconds each side.
SMOOTHING_SECONDS = 0.5

_PLACES = 6


# -- The dict ----------------------------------------------------------------

def _number(value, low=None, high=None):
    if isinstance(value, bool):
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    if low is not None:
        value = max(low, value)
    if high is not None:
        value = min(high, value)
    return value


def _clean_sample(sample):
    if not isinstance(sample, (list, tuple)) or len(sample) < 6:
        return None
    t, x, y, w, h, confidence = (_number(value) for value in sample[:6])
    if None in (t, x, y, w, h, confidence) or t < 0:
        return None
    return [round(t, 4), round(x, 5), round(y, 5), round(max(w, 0.0), 5), round(max(h, 0.0), 5),
            round(min(max(confidence, 0.0), 1.0), 3)]


def _clean_box(box):
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        return None
    found = [_number(value) for value in box]
    if None in found or found[2] <= 0 or found[3] <= 0:
        return None
    return [round(value, 5) for value in found]


def scalar_target(target):
    """The registered Property `target` names when a link may drive it as
    one number (not a margin or the region's), else None."""
    if target in TARGETS:
        return None
    found = keyframes.registered(target)
    return found if found is not None and found.type in UNITS else None


def drivable(target):
    return target in TARGETS or scalar_target(target) is not None


def factor_of(link):
    return link.get('factor', 1.0)


def clean_links(links):
    """The links as a track holds them: one per channel and property, each
    to a property a channel may drive, its factor said only when not 1."""
    held, seen = [], set()
    for link in links if isinstance(links, list) else []:
        if not isinstance(link, dict):
            continue
        channel, target = link.get('channel'), link.get('property')
        if channel not in CHANNELS or not isinstance(target, str) or not drivable(target) \
                or (channel, target) in seen:
            continue
        seen.add((channel, target))
        made = {'channel': channel, 'property': target}
        factor = _number(link.get('factor'), -FACTOR_LIMIT, FACTOR_LIMIT) if 'factor' in link else None
        if factor is not None and abs(factor - 1.0) > 1e-9:
            made['factor'] = round(factor, 4)
        held.append(made)
    return held


def targets_for(cue):
    """The properties a channel of `cue` may drive: a subtitle's margins or
    a video layer's region, then the registered one-number properties its
    kind may animate."""
    kind = cue_kinds.kind_of(cue)
    own = REGION_TARGETS if kind == cue_kinds.VIDEO else MARGIN_TARGETS if kind == cue_kinds.SUBTITLE else ()
    return own + tuple(found.path for found in keyframes.properties(kind)
                       if found.path not in own and scalar_target(found.path) is not None)


def default_links(cue):
    """The links a new track of `cue` starts with: across to across, down to down."""
    return REGION_LINKS if cue_kinds.kind_of(cue) == cue_kinds.VIDEO else DEFAULT_LINKS


def properties_of(target):
    """The animated properties a link's target keys: a region's width or
    height its x or y too (it grows about its centre)."""
    if target == 'region.w':
        return ('region.w', 'region.x')
    if target == 'region.h':
        return ('region.h', 'region.y')
    return (target,)


def property_of(target):
    """The animated property a link's target keys first (its own)."""
    return properties_of(target)[0]


def _clean_anchor(anchor):
    if not isinstance(anchor, dict):
        return None
    held = {axis: str(anchor[axis]) for axis in ('h', 'v') if position.length(anchor.get(axis))}
    region = video_layer_place.clean_rect(anchor.get('region'))
    if region:
        held['region'] = region
    found = anchor.get('values')
    if isinstance(found, dict):
        found = {path: round(value, 6) for path, value in ((path, _number(value)) for path, value in found.items())
                 if isinstance(path, str) and value is not None}
        if found:
            held['values'] = found
    return held or None


def _clean_adjust(adjust):
    """{path: [[t, amount], ...]} in time order, one key a time; None for none."""
    if not isinstance(adjust, dict):
        return None
    held = {}
    for path, keys in adjust.items():
        if not isinstance(path, str) or not path or not isinstance(keys, (list, tuple)):
            continue
        found = {}
        for key in keys:
            if not isinstance(key, (list, tuple)) or len(key) != 2:
                continue
            t, amount = _number(key[0], low=0.0), _number(key[1])
            if t is not None and amount is not None:
                found[round(t, 4)] = round(amount, 6)
        if found:
            held[path] = [[t, found[t]] for t in sorted(found)]
    return held or None


def adjust_at(keys, at):
    """The amount `keys` (an 'adjust' track) add `at` seconds in: a
    straight line between two keys, held outside them; 0 with none."""
    if not keys:
        return 0.0
    return _at([key[0] for key in keys], [key[1] for key in keys], at)


def clean(tracking):
    """A 'tracking' dict as a cue holds it, or None when it is not one (no
    samples, no reference)."""
    if not isinstance(tracking, dict):
        return None
    samples = sorted((found for found in map(_clean_sample, tracking.get('samples') or []) if found),
                     key=lambda sample: sample[0])
    unique = []
    for sample in samples:
        if unique and abs(unique[-1][0] - sample[0]) < 1e-4:
            unique[-1] = sample
        else:
            unique.append(sample)
    reference = _number(tracking.get('reference'), low=0.0)
    if not unique or reference is None:
        return None
    held = {'tracker': str(tracking.get('tracker') or ''), 'reference': round(reference, 4), 'samples': unique,
            'links': clean_links(tracking.get('links'))}
    if isinstance(tracking.get('guide'), str) and tracking['guide']:
        held['guide'] = tracking['guide']
    box = _clean_box(tracking.get('box'))
    if box:
        held['box'] = box
    rate = _number(tracking.get('rate'))
    if rate and rate > 0:
        held['rate'] = round(rate, 4)
    anchor = _clean_anchor(tracking.get('anchor'))
    if anchor:
        held['anchor'] = anchor
    adjust = _clean_adjust(tracking.get('adjust'))
    if adjust:
        held['adjust'] = adjust
    held['smoothing'] = round(_number(tracking.get('smoothing'), 0.0, 1.0) if 'smoothing' in tracking
                              and _number(tracking.get('smoothing')) is not None else DEFAULT_SMOOTHING, 3)
    tolerance = _number(tracking.get('tolerance'), 0.0001, 0.05)
    held['tolerance'] = round(tolerance if tolerance is not None else DEFAULT_TOLERANCE, 7)
    return held


def key_of(tracking):
    """What tells a cue's tracks apart: the guide's id, '' for its own."""
    return str((tracking or {}).get('guide') or '')


def _clean_all(value):
    """The clean tracks of a 'tracking' (a dict or a list of them), one a
    guide (the last said wins)."""
    raw = value if isinstance(value, list) else [value]
    held = {}
    for found in map(clean, raw):
        if found:
            held[key_of(found)] = found
    return list(held.values())


def entries(cue):
    """Every clean track a cue holds: one for each guide it follows (and
    its own, if it has one)."""
    return _clean_all(cue.get('tracking')) if isinstance(cue, dict) else []


def of(cue, guide=None):
    """The clean track a cue holds from `guide` (an id; '' its own), or
    with no guide said its first; None when it holds none."""
    found = entries(cue)
    if guide is None:
        return found[0] if found else None
    return next((entry for entry in found if key_of(entry) == guide), None)


def store(cue, tracking):
    """Put `tracking` (a track, or a list of them) on a cue, or take it
    away when it is none: the dict alone when it is one."""
    found = _clean_all(tracking)
    if len(found) == 1:
        cue['tracking'] = found[0]
    elif found:
        cue['tracking'] = found
    else:
        cue.pop('tracking', None)
    return cue


def stored(cue):
    """The cue's tracking as a file keeps it: a dict, a list, or None."""
    found = entries(cue)
    return None if not found else found[0] if len(found) == 1 else found


def _put(cue, tracking):
    """`tracking` in place of the cue's track from the same guide."""
    others = [entry for entry in entries(cue) if key_of(entry) != key_of(tracking)]
    return store(cue, others + [tracking])


def tracked(cue):
    return bool(entries(cue))


def linked(cue, target):
    """(track, link) of the link that drives `target` on `cue`, or (None, None)."""
    for entry in entries(cue):
        for link in entry['links']:
            if link['property'] == target:
                return entry, link
    return None, None


def driving(cue, target):
    """The track whose links drive `target` on `cue` (a link to a region's
    size drives its x or y too), or None."""
    for entry in entries(cue):
        for link in entry['links']:
            if target in properties_of(link['property']):
                return entry
    return None


def add_adjustment(cue, target, at, amount, safe=(0.1, 0.1)):
    """`amount` more of the correction by hand of `target` `at` seconds
    into `cue` (a key there of the correction, or the one there changed),
    and the cue's keys made again from its track. False when no track
    drives `target`."""
    entry = driving(cue, target)
    if entry is None:
        return False
    adjust = copy.deepcopy(entry.get('adjust') or {})
    keys = adjust.get(target, [])
    now = adjust_at(keys, at) + amount
    keys = [key for key in keys if abs(key[0] - at) > 1e-4] + [[round(at, 4), now]]
    adjust[target] = sorted(keys)
    apply(cue, dict(entry, adjust=adjust), safe)
    return True


def shift_adjustment(cue, target, amount, safe=(0.1, 0.1)):
    """`target` moved by `amount` all along the track that drives it on
    `cue`: every key of its correction by hand moved by as much (one made,
    holding it, when it has none), and the keys made again. False when no
    track drives `target`."""
    entry = driving(cue, target)
    if entry is None:
        return False
    adjust = copy.deepcopy(entry.get('adjust') or {})
    keys = adjust.get(target) or [[span(entry)[0], 0.0]]
    adjust[target] = [[key[0], key[1] + amount] for key in keys]
    apply(cue, dict(entry, adjust=adjust), safe)
    return True


def span(tracking):
    """(first, last) seconds from the cue's start the track covers."""
    samples = tracking['samples']
    return samples[0][0], samples[-1][0]


def from_frames(frame_samples, cue_start, rate):
    """Samples as the add-on reports them ([frame, x, y, w, h, confidence],
    frames of the video at `rate`) as a track holds them, in seconds from
    the start of a cue that starts `cue_start` seconds into the video."""
    out = []
    for sample in frame_samples or []:
        if not isinstance(sample, (list, tuple)) or len(sample) < 6:
            continue
        frame = _number(sample[0])
        if frame is None:
            continue
        found = _clean_sample([max(0.0, frame / float(rate) - float(cue_start))] + list(sample[1:6]))
        if found:
            out.append(found)
    return sorted(out, key=lambda sample: sample[0])


def make(tracker, reference, box, rate, samples, cue=None, links=DEFAULT_LINKS,
         smoothing=DEFAULT_SMOOTHING, tolerance=DEFAULT_TOLERANCE, safe=(0.1, 0.1)):
    """A new tracking dict. With `cue`, its anchor is the margins the cue
    stands at on the reference frame, as numbers (a margin it does not say
    is where the title-safe area `safe` puts it)."""
    tracking = {'tracker': tracker, 'reference': max(0.0, reference), 'box': list(box), 'rate': rate,
                'samples': samples, 'links': copy.deepcopy(list(links)), 'smoothing': smoothing,
                'tolerance': tolerance}
    if cue is not None:
        tracking['anchor'] = anchor_of(cue, reference, safe)
    return clean(tracking)


def anchor_of(cue, into, safe=(0.1, 0.1)):
    """{'h', 'v'} the margins `cue` stands at `into` seconds from its start,
    each a number; for a video layer {'region'}, its region there."""
    if cue_kinds.kind_of(cue) == cue_kinds.VIDEO:
        return {'region': video_layer_place.region_at(cue, into)}
    keypad = keypad_of(cue)
    across, down = position.margins(position.at(cue, into), keypad, safe)
    return {'h': position.percent(across), 'v': position.percent(down)}


def keypad_of(cue):
    return markup.alignment(text_of(cue))


# -- Cutting and joining -----------------------------------------------------

def split(cue, at):
    """(the first half's tracking, the second's) of a cue cut `at` seconds
    into it: each track cut (a list when it follows several guides); None
    for a half with no samples. The second half's samples count from its
    own start; its reference moves to its first sample when the reference
    fell in the first half, and its anchor is where the cue stood there."""
    halves = [_split_one(cue, found, at) for found in entries(cue)]
    if len(halves) <= 1:
        return halves[0] if halves else (None, None)
    first = [half for half, _ in halves if half]
    second = [half for _, half in halves if half]
    return first or None, second or None


def _split_adjust(adjust, at):
    """(the first half's 'adjust', the second's) of one cut `at` seconds in:
    each half holds what it held at the cut, the second counting from it."""
    first, second = {}, {}
    for path, keys in (adjust or {}).items():
        there = adjust_at(keys, at)
        before = [key for key in keys if key[0] < at]
        after = [[round(key[0] - at, 4), key[1]] for key in keys if key[0] > at]
        first[path] = before + ([[at, there]] if len(before) < len(keys) else [])
        second[path] = [[0.0, there]] + after
    return first or None, second or None


def _split_one(cue, found, at):
    first_adjust, second_adjust = _split_adjust(found.get('adjust'), at)
    first = dict(found, samples=[sample for sample in found['samples'] if sample[0] < at], adjust=first_adjust)
    second = dict(found, samples=[[round(sample[0] - at, 4)] + sample[1:] for sample in found['samples']
                                  if sample[0] >= at], adjust=second_adjust)
    if first['samples'] and found['reference'] >= at:
        first['reference'] = first['samples'][-1][0]
        if 'anchor' in found:
            first['anchor'] = anchor_of(cue, first['reference'])
    if second['samples']:
        if found['reference'] >= at:
            second['reference'] = round(found['reference'] - at, 4)
        else:
            second['reference'] = second['samples'][0][0]
            if 'anchor' in found:
                second['anchor'] = anchor_of(cue, at)
    return clean(first) if first['samples'] else None, clean(second) if second['samples'] else None


def join(first_cue, second_cue):
    """The tracking of the cue joining `first_cue` and the later
    `second_cue` makes, track by track (by guide): both one after the other
    when both were tracked with the same tracker and links, else the
    first's (or the second's, moved, when only it was tracked)."""
    try:
        offset = float(second_cue.get('start', 0)) - float(first_cue.get('start', 0))
    except (TypeError, ValueError):
        offset = 0.0
    firsts, seconds = entries(first_cue), entries(second_cue)
    keys = [key_of(entry) for entry in firsts] + [key_of(entry) for entry in seconds
                                                  if key_of(entry) not in {key_of(other) for other in firsts}]
    made = [_join_one(of(first_cue, key), of(second_cue, key), offset) for key in keys]
    made = [entry for entry in made if entry]
    return None if not made else made[0] if len(made) == 1 else made


def _join_one(first, second, offset):
    if second and not first:
        moved = dict(second, reference=second['reference'] + offset,
                     samples=[[round(sample[0] + offset, 4)] + sample[1:] for sample in second['samples']],
                     adjust=_moved_adjust(second.get('adjust'), offset))
        return clean(moved)
    if first and second and first['tracker'] == second['tracker'] and first['links'] == second['links']:
        samples = first['samples'] + [[round(sample[0] + offset, 4)] + sample[1:] for sample in second['samples']]
        adjust = {path: list(keys) for path, keys in (first.get('adjust') or {}).items()}
        for path, keys in (_moved_adjust(second.get('adjust'), offset) or {}).items():
            adjust[path] = adjust.get(path, []) + keys
        return clean(dict(first, samples=samples, adjust=adjust))
    return first


def _moved_adjust(adjust, offset):
    return {path: [[round(key[0] + offset, 4), key[1]] for key in keys]
            for path, keys in (adjust or {}).items()} or None


# -- From a track to values --------------------------------------------------

def gaps(tracking):
    """[(first, last, bridged)] seconds of each lost stretch (confidence 0),
    and whether it is short enough to be bridged."""
    out, start = [], None
    samples = tracking['samples']
    for index, sample in enumerate(samples):
        lost = sample[5] <= 0
        if lost and start is None:
            start = index
        if start is not None and (not lost or index == len(samples) - 1):
            end = index - 1 if not lost else index
            inside = start > 0 and not lost
            first_t, last_t = samples[start][0], samples[end][0]
            before = samples[start - 1][0] if start > 0 else first_t
            after = sample[0] if not lost else last_t
            out.append((first_t, last_t, inside and after - before <= BRIDGE_SECONDS + 1e-6))
            start = None
    return out


def path(tracking):
    """[(t, x, y, w, h)] of the box with its lost stretches filled in: a
    short one bridged by a straight line, a long one holding the last box
    found (the first found, before any was)."""
    samples = tracking['samples']
    good = [index for index, sample in enumerate(samples) if sample[5] > 0]
    if not good:
        return [tuple(sample[:5]) for sample in samples]
    out = []
    for index, sample in enumerate(samples):
        if sample[5] > 0:
            out.append(tuple(sample[:5]))
            continue
        before = next((other for other in reversed(good) if other < index), None)
        after = next((other for other in good if other > index), None)
        if before is None:
            out.append((sample[0],) + tuple(samples[after][1:5]))
        elif after is None or samples[after][0] - samples[before][0] > BRIDGE_SECONDS + 1e-6:
            out.append((sample[0],) + tuple(samples[before][1:5]))
        else:
            a, b = samples[before], samples[after]
            share = (sample[0] - a[0]) / max(b[0] - a[0], 1e-9)
            out.append((sample[0],) + tuple(a[i] + (b[i] - a[i]) * share for i in range(1, 5)))
    return out


def smooth(values, times, smoothing):
    """`values` (at `times`, seconds) smoothed with a gaussian, the same
    forward and back, so the path does not lag behind what it follows;
    `smoothing` 0 leaves them as they are, 1 is SMOOTHING_SECONDS each side.
    At either end the window is cut short, not padded."""
    sigma = max(0.0, float(smoothing)) * SMOOTHING_SECONDS / 2.0
    if sigma <= 0 or len(values) < 3:
        return list(values)
    out = []
    reach = 3 * sigma
    count = len(values)
    low = 0
    for index, at in enumerate(times):
        while times[low] < at - reach:
            low += 1
        # The window is kept even about `at`, so an end is not pulled
        # toward the middle (a straight path stays straight to its ends).
        before = at - times[low]
        high = index
        while high + 1 < count and times[high + 1] <= at + reach:
            high += 1
        after = times[high] - at
        half = min(before, after) + 1e-9
        total = weight_sum = 0.0
        for other in range(low, high + 1):
            offset = times[other] - at
            if abs(offset) > half:
                continue
            weight = math.exp(-0.5 * (offset / sigma) ** 2)
            total += weight * values[other]
            weight_sum += weight
        out.append(total / weight_sum if weight_sum else values[index])
    return out


def _at(times, values, at):
    """`values` at `at`, a straight line between the two times around it."""
    if at <= times[0]:
        return values[0]
    if at >= times[-1]:
        return values[-1]
    low, high = 0, len(times) - 1
    while high - low > 1:
        middle = (low + high) // 2
        if times[middle] <= at:
            low = middle
        else:
            high = middle
    share = (at - times[low]) / max(times[high] - times[low], 1e-9)
    return values[low] + (values[high] - values[low]) * share


def changes(tracking, wanted=CHANNELS):
    """(times, {channel: [change]}): how much each channel in `wanted`
    changed since the reference frame, in fractions of the picture's width
    and height (right, down, wider, taller), after the lost stretches are
    filled in and the smoothing."""
    filled = path(tracking)
    times = [sample[0] for sample in filled]
    out = {}
    for channel in wanted:
        if channel == 's':
            found = smooth([math.sqrt(max(sample[3] * sample[4], 0.0)) for sample in filled], times,
                           tracking['smoothing'])
            at_reference = _at(times, found, tracking['reference'])
            out[channel] = [value / at_reference - 1.0 if at_reference > 1e-9 else 0.0 for value in found]
            continue
        index = CHANNELS.index(channel) + 1
        found = smooth([sample[index] for sample in filled], times, tracking['smoothing'])
        at_reference = _at(times, found, tracking['reference'])
        out[channel] = [value - at_reference for value in found]
    return times, out


def movement(tracking):
    """(times, dx, dy): how far the centre moved since the reference frame."""
    times, found = changes(tracking, ('x', 'y'))
    return times, found['x'], found['y']


def _summed(links, found, index, target):
    """What the links to `target` add up to at sample `index`."""
    return sum(found[link['channel']][index] * factor_of(link) for link in links if link['property'] == target)


def values(tracking, cue, safe=(0.1, 0.1)):
    """{path: (times, [value])} of each property the links drive: a margin
    in percent of the picture, the cue's anchor moved as position.dragged
    moves it for the cue's alignment; a region's x, y, w and h in
    fractions of the picture; any other the number its keys hold."""
    links = tracking['links']
    if not links:
        return {}
    times, found = changes(tracking, tuple(sorted({link['channel'] for link in links}, key=CHANNELS.index)))
    anchor = tracking.get('anchor') or anchor_of(cue, tracking['reference'], safe)
    out = {}
    margins = [link for link in links if link['property'] in MARGIN_TARGETS]
    if margins and cue_kinds.kind_of(cue) != cue_kinds.VIDEO:
        keypad = keypad_of(cue)
        base = position.of(cue)._replace(h=anchor.get('h', ''), v=anchor.get('v', ''))
        lists = {link['property']: [] for link in margins}
        for index in range(len(times)):
            place = position.dragged(base, keypad, _summed(margins, found, index, position.MARGIN_PATHS['h']),
                                     _summed(margins, found, index, position.MARGIN_PATHS['v']), safe)
            for target in lists:
                axis = 'h' if target == position.MARGIN_PATHS['h'] else 'v'
                lists[target].append(position.as_percent(getattr(place, axis)))
        out.update({target: (times, made) for target, made in lists.items()})
    region = [link for link in links if link['property'] in REGION_TARGETS]
    if region and anchor.get('region'):
        rects = [_region_at(anchor['region'], region, found, index) for index in range(len(times))]
        for target in sorted({path for link in region for path in properties_of(link['property'])}):
            axis = target.split('.')[1]
            out[target] = (times, [rect[axis] for rect in rects])
    for target in {link['property'] for link in links} - set(TARGETS):
        found_property = scalar_target(target)
        start = (anchor.get('values') or {}).get(target)
        if found_property is None or start is None:
            continue
        unit = unit_of(target)
        made = [start + _summed(links, found, index, target) * unit for index in range(len(times))]
        if found_property.clamp:
            low, high = found_property.clamp
            made = [min(max(value, low), high) for value in made]
        out[target] = (times, made)
    # The corrections by hand, on top of what the track gives.
    for target, keys in (tracking.get('adjust') or {}).items():
        if target in out:
            times_, made = out[target]
            made = [value + adjust_at(keys, at) for at, value in zip(times_, made)]
            found_property = scalar_target(target)
            if found_property is not None and found_property.clamp:
                low, high = found_property.clamp
                made = [min(max(value, low), high) for value in made]
            out[target] = (times_, made)
    return out


def _region_at(anchor, links, found, index):
    """The region on the reference frame (`anchor`) moved and sized by its
    links at sample `index`: a size about the region's centre."""
    rect = dict(anchor)
    for axis, size in (('x', 'w'), ('y', 'h')):
        grown = max(MIN_SIDE, anchor[size] + _summed(links, found, index, f'region.{size}'))
        rect[axis] = round(anchor[axis] + _summed(links, found, index, f'region.{axis}')
                           - (grown - anchor[size]) / 2.0, 5)
        rect[size] = round(grown, 5)
    return rect


# -- From values to keys -----------------------------------------------------

def reduce(times, values, tolerance):
    """The indices of the fewest points (Ramer-Douglas-Peucker) whose
    straight lines stay within `tolerance` of every value; the first and
    last always."""
    count = len(times)
    if count <= 2:
        return list(range(count))
    keep = {0, count - 1}
    stack = [(0, count - 1)]
    while stack:
        first, last = stack.pop()
        if last - first < 2:
            continue
        t0, v0, t1, v1 = times[first], values[first], times[last], values[last]
        span_t = max(t1 - t0, 1e-9)
        worst, worst_error = None, tolerance
        for index in range(first + 1, last):
            line = v0 + (v1 - v0) * (times[index] - t0) / span_t
            error = abs(values[index] - line)
            if error > worst_error:
                worst, worst_error = index, error
        if worst is not None:
            keep.add(worst)
            stack.append((first, worst))
            stack.append((worst, last))
    return sorted(keep)


def _fit_handles(times, values, first, last):
    """(out, in) value offsets of the free bezier from point `first` to
    `last` (handles a third of the way in time) that best follows the
    values between them, by least squares; (0, 0) when there are none."""
    t0, t3 = times[first], times[last]
    a, b = values[first], values[last]
    span_t = t3 - t0
    if last - first < 2 or span_t <= 0:
        return 0.0, 0.0
    s11 = s12 = s22 = r1 = r2 = 0.0
    for index in range(first + 1, last):
        u = (times[index] - t0) / span_t
        b0, b1, b2, b3 = (1 - u) ** 3, 3 * u * (1 - u) ** 2, 3 * u * u * (1 - u), u ** 3
        # value = (b0 + b1) a + (b2 + b3) b + b1 out + b2 in
        rest = values[index] - (b0 + b1) * a - (b2 + b3) * b
        s11 += b1 * b1
        s12 += b1 * b2
        s22 += b2 * b2
        r1 += b1 * rest
        r2 += b2 * rest
    determinant = s11 * s22 - s12 * s12
    if abs(determinant) < 1e-12:
        return 0.0, 0.0
    return (r1 * s22 - r2 * s12) / determinant, (s11 * r2 - s12 * r1) / determinant


def unit_of(target):
    """What a whole picture's width or height of change is in `target`'s
    own units (UNITS, PERCENT_NUMBERS)."""
    if target in PERCENT_NUMBERS:
        return 100.0
    found = keyframes.registered(target)
    return UNITS.get(found.type if found is not None else keyframes.LENGTH, 1.0)


def keys_for(times, values, tolerance, free=True, kind=keyframes.LENGTH, unit=None):
    """Keys of a `kind` (a length's values in percent of the picture) that
    follow `values` within `tolerance` (a fraction of the picture, in the
    kind's UNITS): the points `reduce` keeps, with free handles fitted
    between them so the curve follows the values between keys and not
    only a straight line."""
    if not times:
        return []
    kept = reduce(times, values, tolerance * (UNITS.get(kind, 1.0) if unit is None else unit))
    keys = [{'t': round(times[index], 4), 'value': keyframes.from_scalar(kind, values[index])}
            for index in kept]
    if not free:
        return keys
    for number, (first, last) in enumerate(zip(kept, kept[1:])):
        out, into = _fit_handles(times, values, first, last)
        if abs(out) < 1e-4 and abs(into) < 1e-4:
            continue
        third = (times[last] - times[first]) / 3.0
        keys[number]['ease'] = keyframes.FREE
        keys[number]['hout'] = {'t': round(third, 4), 'v': round(out, 4)}
        keys[number + 1]['hin'] = {'t': round(-third, 4), 'v': round(into, 4)}
    return keys


def _outside(track, first, last, duration):
    """The keys of `track` that fall outside [first, last] seconds."""
    return [key for key in track
            if not (first - keyframes.EPSILON <= keyframes.key_time(key, duration) <= last + keyframes.EPSILON)]


def _duration(cue):
    try:
        return max(0.0, float(cue.get('end', 0)) - float(cue.get('start', 0)))
    except (TypeError, ValueError):
        return 0.0


def apply(cue, tracking=None, safe=(0.1, 0.1), free=True):
    """The cue's linked margins keyed from its track (`tracking`, else the
    one it holds, which it then holds): their keys inside the track's span
    replaced, those outside kept. Returns the cue."""
    tracking = clean(tracking) if tracking is not None else of(cue)
    if not tracking:
        return cue
    previous = of(cue, key_of(tracking))
    if previous:
        remove_keys(cue, previous)
    if key_of(tracking) and not tracking['links']:
        # A guide nothing is linked to any more: not followed.
        return remove(cue, key_of(tracking))
    if 'anchor' not in tracking:
        tracking['anchor'] = anchor_of(cue, tracking['reference'], safe)
        _centre_on_box(tracking, cue)
        _keep_place(tracking, previous)
    _anchor_values(cue, tracking)
    _put(cue, tracking)
    first, last = span(tracking)
    duration = _duration(cue)
    animation = keyframes.of(cue) or {}
    for target, (times, found) in values(tracking, cue, safe).items():
        kept = _outside(animation.get(target, []), first, last, duration)
        found_property = keyframes.registered(target)
        made = keys_for(times, found, tracking['tolerance'], free,
                        found_property.type if found_property else keyframes.LENGTH, unit_of(target))
        animation = keyframes.set_track(animation, target, kept + made) or {}
    keyframes.store(cue, animation)
    return cue


def _shown_middle(cue):
    """(across, down), in 0..1 of the picture, the middle of what a video
    layer shows where it is made: its shapes' (the Shapes effect draws
    them on the whole picture, wherever its region is), else None, for its
    region's own."""
    if cue is None:
        return None
    from subtitld.modules import video_layer_builtin, video_layer_chain
    boxes = []
    for entry in video_layer_chain.active(cue):
        if entry.get('id') != video_layer_builtin.SHAPES:
            continue
        for shape in video_layer_builtin.shapes_of(entry.get('settings') or {}):
            try:
                boxes.append((float(shape['x']), float(shape['y']), float(shape['w']), float(shape['h'])))
            except (KeyError, TypeError, ValueError):
                continue        # a thing its document has that is not a shape Subtitld places
    if not boxes:
        return None
    left, top = min(box[0] for box in boxes), min(box[1] for box in boxes)
    right, bottom = max(box[0] + box[2] for box in boxes), max(box[1] + box[3] for box in boxes)
    return (left + right) / 2.0, (top + bottom) / 2.0


def _centre_on_box(tracking, cue=None):
    """A video layer's region on the reference frame placed so that what
    it shows is centred on the tracked box there, across when its x is
    linked and down when its y is, its size kept: so it follows the thing
    where the tracker shows it, whatever frame it was placed on. What it
    shows is its region (a selection), or its shapes for one that draws
    them (`cue`'s, `_shown_middle`): the whole picture it draws them on is
    moved until they are on the box. Its corrections by hand ('adjust')
    still move it from there."""
    anchor = tracking.get('anchor') or {}
    region = anchor.get('region')
    linked_paths = {link['property'] for link in tracking['links']}
    if not region or not linked_paths & {'region.x', 'region.y'}:
        return
    samples = [sample for sample in tracking['samples'] if sample[5] > 0] or tracking['samples']
    times = [sample[0] for sample in samples]
    reference = tracking['reference']
    centre_x, centre_y = _at(times, [s[1] for s in samples], reference), _at(times, [s[2] for s in samples], reference)
    region = dict(region)
    # How far into the region, as it is laid, the middle of what it shows is.
    across, down = region['w'] / 2.0, region['h'] / 2.0
    middle = _shown_middle(cue)
    if middle is not None:
        made = video_layer_place.base_region(cue)
        across = (middle[0] - made['x']) * region['w'] / made['w']
        down = (middle[1] - made['y']) * region['h'] / made['h']
    if 'region.x' in linked_paths:
        region['x'] = round(centre_x - across, 5)
    if 'region.y' in linked_paths:
        region['y'] = round(centre_y - down, 5)
    anchor['region'] = region


def _from_box(tracking):
    """{'region.x', 'region.y'}: how far a video layer's region on the
    reference frame stands from the middle of the tracked box there, for
    each of the two its links place; {} with no region."""
    region = (tracking.get('anchor') or {}).get('region')
    linked_paths = {link['property'] for link in tracking['links']} & {'region.x', 'region.y'}
    if not region or not linked_paths:
        return {}
    samples = [sample for sample in tracking['samples'] if sample[5] > 0] or tracking['samples']
    times = [sample[0] for sample in samples]
    reference = tracking['reference']
    return {target: region[target[-1]] - _at(times, [sample[1 if target == 'region.x' else 2] for sample in samples],
                                             reference)
            for target in linked_paths}


def _keep_place(tracking, previous):
    """A track anchored again (the cue made again from its guide, after it
    or the guide was moved, cut or tracked again) when the cue held one
    from the same guide: its corrections by hand ('adjust') were made from
    the anchor before. The region is centred on the box at the size it has
    now, so an anchor made after its size changed stands elsewhere: the
    corrections are moved by as much the other way, all along, and the
    region stays as far from the tracked box as it was put."""
    if not previous or not (previous.get('anchor') or {}).get('region'):
        return
    before, now = _from_box(previous), _from_box(tracking)
    adjust = copy.deepcopy(tracking.get('adjust') or {})
    changed = False
    for target in sorted(set(before) & set(now)):
        amount = before[target] - now[target]
        # Anchors are kept to five places: less than that is their rounding.
        if abs(amount) < 5e-5:
            continue
        keys = adjust.get(target) or [[span(tracking)[0], 0.0]]
        adjust[target] = [[key[0], round(key[1] + amount, 6)] for key in keys]
        changed = True
    if changed:
        tracking['adjust'] = adjust


def _anchor_values(cue, tracking):
    """The values on the reference frame of the one-number properties the
    links drive that the anchor does not hold yet, read from the cue (whose
    keys from an earlier track are already taken away)."""
    anchor = tracking.setdefault('anchor', {})
    held = dict(anchor.get('values') or {})
    for link in tracking['links']:
        found_property = scalar_target(link['property'])
        if found_property is None or link['property'] in held:
            continue
        value = keyframes.scalar(found_property.type, keyframes.value_at(cue, link['property'], tracking['reference']))
        if value is not None:
            held[link['property']] = value
    if held:
        anchor['values'] = held


def remove_keys(cue, tracking=None):
    """The keys a track made taken away: the keys inside its span of the
    properties its links drive. Keys outside the span, and those of a
    property no link drives, stay."""
    tracking = tracking or of(cue)
    animation = keyframes.of(cue)
    if not tracking or not animation:
        return cue
    first, last = span(tracking)
    duration = _duration(cue)
    for target in {path for link in tracking['links'] for path in properties_of(link['property'])}:
        if target in animation:
            animation = keyframes.set_track(animation, target,
                                            _outside(animation[target], first, last, duration)) or {}
    keyframes.store(cue, animation)
    return cue


def remove(cue, guide=None):
    """The tracking taken away (only the track from `guide`, an id, when
    said), and the keys it made; the base place stays."""
    for entry in entries(cue):
        if guide is None or key_of(entry) == guide:
            remove_keys(cue, entry)
    if guide is None:
        cue.pop('tracking', None)
    else:
        store(cue, [entry for entry in entries(cue) if key_of(entry) != guide])
    return cue
