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
that copy as from any track. A subtitle follows through its margins, a
drawn mask through its region. When the guide is tracked again, or either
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
    """Whether `cue` can follow a guide: a subtitle, or a drawn mask (one
    an effect makes is drawn by it, not by its region)."""
    from subtitld.modules import video_layer_masks
    if not isinstance(cue, dict):
        return False
    if cue_kinds.kind_of(cue) == cue_kinds.SUBTITLE:
        return True
    return cue_kinds.is_mask(cue) and not video_layer_masks.generated(cue)


def guide_id(cue):
    """The id of the guide `cue` follows, or ''."""
    found = tracking.of(cue) if isinstance(cue, dict) else None
    return (found or {}).get('guide', '')


def guide_of(cue, segments):
    """The guide `cue` follows, there in `segments`, or None."""
    wanted = guide_id(cue)
    if not wanted:
        return None
    return next((other for other in guides(segments) if str(other.get('id') or '') == wanted), None)


def followers(guide, segments):
    """The cues of `segments` that follow `guide`."""
    wanted = str(guide.get('id') or '') if isinstance(guide, dict) else ''
    if not wanted:
        return []
    return [cue for cue in segments or [] if cue is not guide and guide_id(cue) == wanted]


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
    tolerance those given, else those it has, else the defaults), with no
    anchor yet (tracking.apply finds it); None when the guide's track does
    not meet the cue's span."""
    found = track_of(guide)
    samples = samples_for(guide, cue)
    if not found or not samples:
        return None
    previous = tracking.of(cue) or {}
    reference = float(guide['start']) + found['reference'] - float(cue['start'])
    reference = min(max(reference, samples[0][0]), samples[-1][0])
    if links is None:
        links = previous.get('links') if previous else tracking.default_links(cue)
    made = tracking.make(found['tracker'], reference, found.get('box') or [0, 0, 1, 1], found.get('rate') or 0,
                         samples, links=list(links),
                         smoothing=previous.get('smoothing', tracking.DEFAULT_SMOOTHING) if smoothing is None
                         else smoothing,
                         tolerance=previous.get('tolerance', tracking.DEFAULT_TOLERANCE) if tolerance is None
                         else tolerance)
    if made is None:
        return None
    made['guide'] = str(guide.get('id') or '')
    return tracking.clean(made)


def refresh(guide, segments, safe=(0.1, 0.1)):
    """Make every follower of `guide` again from its track, keeping each
    one's links, smoothing and tolerance; one it no longer meets (or every
    one, when it has no track) stops following, its keys taken away. The
    followers changed."""
    changed = []
    for cue in followers(guide, segments):
        made = follow(cue, guide)
        if made is None:
            tracking.remove(cue)
        else:
            tracking.apply(cue, made, safe)
        changed.append(cue)
    return changed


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
        guide = guide_of(cue, segments)
        if guide is not None and id(cue) not in done:
            done.add(id(cue))
            made = follow(cue, guide)
            if made is None:
                tracking.remove(cue)
            else:
                tracking.apply(cue, made, safe)
            changed.append(cue)
    return changed


def stop_following(cue):
    """`cue` no longer follows anything: its tracking and the keys it made go."""
    tracking.remove(cue)
    return cue


def label(guide, translate=lambda text: text):
    """What a guide is called: its label, else 'Guide (layer n)'."""
    text = str(guide.get('text') or '').strip()
    return text or translate('guide.unnamed').format(layer=cue_kinds.layer_of(guide))
