"""Guides: video layers that are never drawn, holding what other cues
follow (VIDEO_LAYERS_PLAN.md, Guides).

A guide is a video layer whose 'role' is 'guide' (cue_kinds.is_guide). It
sits on a video lane like the others, so it can be seen, trimmed, moved
and reused, but it changes nothing in the picture and has no render. For
now what it holds is a motion track (modules.tracking), the guide's own
'tracking' with no links:

    {'kind': 'video', 'role': 'guide', 'layer': 2, 'start': 12.0, 'end': 18.0,
     'text': 'The sign', 'tracking': {'tracker': 'point-tracker/surface',
     'reference': 1.2, 'box': [...], 'rate': 25.0, 'samples': [...], 'links': []}}

A cue follows a guide by holding a copy of the part of the guide's track
its span covers, re-based to its own start, with the guide's id ('guide')
and its own links, smoothing, tolerance and anchor; its keys are made from
that copy as from any track. Each of a subtitle's values is linked on its
own, from its key button, to a guide under the playhead, so a subtitle may
follow several guides, one copy each; a drawn mask follows one through
its region. When the guide is tracked again, or either
is moved in time, the followers are made again from the guide
(`refresh`); one whose span the track no longer covers stops following.

The track's samples count from the guide's start, so moving a guide moves
its track; a follower is made from where both are in the video.

Pure Python, with nothing from Qt.
"""

from subtitld.modules import cue_kinds, tracking

EPSILON = 1e-4


def is_guide(cue):
    return cue_kinds.is_guide(cue)


def guides(segments):
    """The guides of `segments`, lowest layer first, then by start."""
    return [cue for cue in cue_kinds.video_layers(segments or []) if is_guide(cue)]


def track_of(guide):
    """The guide's track, or None (not a guide, or not tracked yet)."""
    return tracking.of(guide) if is_guide(guide) else None


def new_guide(start, end, layer=1, text=''):
    """A guide from `start` to `end` on `layer`, with nothing in it yet."""
    guide = cue_kinds.new_video_layer(start, end, layer=layer, text=text)
    guide['role'] = cue_kinds.GUIDE_ROLE
    return guide


def free_layer(segments, start, end):
    """The lowest layer with no video layer between `start` and `end`."""
    busy = {cue_kinds.layer_of(cue) for cue in cue_kinds.video_layers(segments or [])
            if float(cue['start']) < end and float(cue['end']) > start}
    number = 1
    while number in busy and number < cue_kinds.MAX_LAYER:
        number += 1
    return number


def can_follow(cue):
    """Whether `cue` can follow a guide: a subtitle, or a picture layer or a
    mask, through where it is laid (modules.video_layer_place)."""
    from subtitld.modules import video_layer_place
    if not isinstance(cue, dict):
        return False
    if cue_kinds.kind_of(cue) == cue_kinds.SUBTITLE:
        return True
    return video_layer_place.placeable(cue)


def guide_id(cue):
    """The id of the (first) guide `cue` follows, or ''."""
    return next(iter(guide_ids(cue)), '')


def guide_ids(cue):
    """The ids of every guide `cue` follows."""
    return [tracking.key_of(entry) for entry in tracking.entries(cue) if tracking.key_of(entry)]


def by_id(wanted, segments):
    """The guide of `segments` whose id is `wanted`, or None."""
    return next((other for other in guides(segments) if wanted and str(other.get('id') or '') == wanted), None)


def at(segments, moment):
    """The tracked guides `moment` (seconds) falls inside."""
    return [guide for guide in guides(segments)
            if track_of(guide) and float(guide['start']) - EPSILON <= moment <= float(guide['end']) + EPSILON]


def guide_of(cue, segments):
    """The guide `cue` follows, there in `segments`, or None."""
    return by_id(guide_id(cue), segments)


def followers(guide, segments):
    """The cues of `segments` that follow `guide`."""
    wanted = str(guide.get('id') or '') if isinstance(guide, dict) else ''
    if not wanted:
        return []
    return [cue for cue in segments or [] if cue is not guide and wanted in guide_ids(cue)]


def samples_for(guide, cue):
    """The guide's samples inside `cue`'s span, counted from the cue's start."""
    found = track_of(guide)
    if not found:
        return []
    offset = float(guide['start']) - float(cue['start'])
    length = float(cue['end']) - float(cue['start'])
    out = []
    for sample in found['samples']:
        at = sample[0] + offset
        if -EPSILON <= at <= length + EPSILON:
            out.append([round(max(0.0, at), 4)] + list(sample[1:]))
    return out


def offered(cue, segments):
    """The tracked guides `cue` could follow: those whose track meets its span."""
    return [guide for guide in guides(segments) if guide is not cue and samples_for(guide, cue)]


def follow(cue, guide, links=None, smoothing=None, tolerance=None):
    """The tracking `cue` holds to follow `guide` (its links, smoothing and
    tolerance those given, else those it has from it, else none and the
    defaults), with no anchor yet (tracking.apply finds it); None when the
    guide's track does not meet the cue's span."""
    found = track_of(guide)
    samples = samples_for(guide, cue)
    if not found or not samples:
        return None
    previous = tracking.of(cue, str(guide.get('id') or '')) or {}
    reference = float(guide['start']) + found['reference'] - float(cue['start'])
    reference = min(max(reference, samples[0][0]), samples[-1][0])
    if links is None:
        links = previous.get('links') or []
    made = tracking.make(found['tracker'], reference, found.get('box') or [0, 0, 1, 1], found.get('rate') or 0,
                         samples, links=list(links),
                         smoothing=previous.get('smoothing', tracking.DEFAULT_SMOOTHING) if smoothing is None
                         else smoothing,
                         tolerance=previous.get('tolerance', tracking.DEFAULT_TOLERANCE) if tolerance is None
                         else tolerance)
    if made is None:
        return None
    made['guide'] = str(guide.get('id') or '')
    # Its corrections by hand stay (modules.tracking, 'adjust').
    if previous.get('adjust'):
        made['adjust'] = previous['adjust']
    return tracking.clean(made)


def refresh(guide, segments, safe=(0.1, 0.1)):
    """Make every follower of `guide` again from its track, keeping each
    one's links, smoothing and tolerance; one it no longer meets (or every
    one, when it has no track) stops following, its keys taken away. The
    followers changed."""
    changed = []
    for cue in followers(guide, segments):
        _again(cue, guide, safe)
        changed.append(cue)
    return changed


def _again(cue, guide, safe):
    """`cue`'s copy of `guide`'s track made again, or taken away (and its
    keys) when the track no longer meets it."""
    made = follow(cue, guide)
    if made is None:
        tracking.remove(cue, str(guide.get('id') or ''))
    else:
        tracking.apply(cue, made, safe)


def refresh_moved(cues, segments, safe=(0.1, 0.1)):
    """After `cues` moved or changed length: the followers of each guide
    among them, and each of them that follows a guide, made again. The
    cues changed."""
    changed, done = [], set()
    for cue in cues or []:
        if is_guide(cue):
            for follower in refresh(cue, segments, safe):
                if id(follower) not in done:
                    done.add(id(follower))
                    changed.append(follower)
        followed = [guide for guide in map(lambda wanted: by_id(wanted, segments), guide_ids(cue)) if guide]
        if followed and id(cue) not in done:
            done.add(id(cue))
            for guide in followed:
                _again(cue, guide, safe)
            changed.append(cue)
    return changed


def stop_following(cue, guide=None):
    """`cue` no longer follows `guide` (an id; anything, when not said):
    that tracking and the keys it made go."""
    tracking.remove(cue, guide)
    return cue


def label(guide, translate=lambda text: text):
    """What a guide is called: its label, else 'Guide (layer n)'."""
    text = str(guide.get('text') or '').strip()
    return text or translate('guide.unnamed').format(layer=cue_kinds.layer_of(guide))
