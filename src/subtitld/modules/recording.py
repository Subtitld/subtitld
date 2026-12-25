"""Record: what moving something on the preview does to a value that moves.

A subtitle's margins or offset and a video layer's region are set by dragging them
on the preview. A value that does not move takes the new value as its own,
as it always did. One that moves, by keys of its own or because it is
linked to a guide (modules.tracking), changes as Record says:

- Recording (the default): the change is kept at the playhead. A value
  with keys gets a key there (or the one there changed). A linked value
  gets a key of its correction by hand there (tracking's 'adjust'), on top
  of what the guide gives, so making the keys again from the guide keeps it.
- Not recording: the value moves all along, no key made. A value with keys
  has every key moved by as much; a linked value has its whole correction
  moved, so the cue follows the guide from a little further along.

Record is the app's, a switch in the animation dialog
(interface.animation_dialog), kept in CONFIG['keyframes']['record'].

Pure Python, as modules.keyframes is.
"""

from subtitld.modules import keyframes, session, tracking


def recording():
    """Whether a drag on the preview keys what moves (on unless switched off)."""
    config = session.CONFIG if isinstance(session.CONFIG, dict) else {}
    return bool((config.get('keyframes') or {}).get('record', True))


def set_recording(on):
    if isinstance(session.CONFIG, dict):
        session.CONFIG.setdefault('keyframes', {})['record'] = bool(on)


def moves(cue, path):
    """Whether `path` of `cue` moves: it has keys, or a guide drives it."""
    return keyframes.animates(cue, path) or tracking.driving(cue, path) is not None


def set_value(cue, path, at, value, record=None, safe=(0.1, 0.1)):
    """`path` of `cue` set to `value` with the playhead `at` seconds into
    it, as Record says (`record`, else the app's): True when the value
    moves and was changed so; False when it does not move, for the caller
    to set its own value as before."""
    if not moves(cue, path):
        return False
    record = recording() if record is None else record
    found = keyframes.registered(path)
    kind = found.type if found is not None else keyframes.NUMBER
    if tracking.driving(cue, path) is not None:
        new = keyframes.scalar(kind, value)
        now = keyframes.scalar(kind, keyframes.value_at(cue, path, at))
        if new is None:
            return True
        amount = new - (now if now is not None else new)
        if abs(amount) > 1e-9:
            if record:
                tracking.add_adjustment(cue, path, at, amount, safe)
            else:
                tracking.shift_adjustment(cue, path, amount, safe)
        return True
    if record:
        keyframes.edit_value(cue, path, at, value)
        return True
    new = keyframes.scalar(kind, value)
    now = keyframes.scalar(kind, keyframes.value_at(cue, path, at))
    if new is None or now is None:
        keyframes.edit_value(cue, path, at, value)
        return True
    amount = new - now
    animation = keyframes.of(cue) or {}
    track = []
    for key in animation.get(path, []):
        held = keyframes.scalar(kind, key.get('value'))
        moved = dict(key)
        if held is not None:
            moved['value'] = keyframes.from_scalar(kind, held + amount, [key.get('value')])
        track.append(moved)
    keyframes.store(cue, keyframes.set_track(animation, path, track))
    return True


def set_margins(segment, place, into, safe=(0.1, 0.1)):
    """A subtitle's margins dragged to `place`'s with the playhead `into`
    seconds from its start: each that moves as Record says (set_value),
    the others its own as before; the rest of `place` (relative_to, the
    turn) as modules.position.set_margins keeps it."""
    from subtitld.modules import position
    now = position.at(segment, into)
    base = position.of(segment)
    for axis, path in position.MARGIN_PATHS.items():
        value = getattr(place, axis)
        if moves(segment, path):
            if value and value != getattr(now, axis):
                set_value(segment, path, into, value, safe=safe)
        else:
            base = base._replace(**{axis: value})
    position.store(segment, base._replace(relative_to=place.relative_to,
                                          rotate=base.rotate if position.turns(segment) else place.rotate))


def set_offset(segment, x, y, into, safe=(0.1, 0.1)):
    """A subtitle moved off its place (modules.appearance) dragged to
    (`x`, `y`) with the playhead `into` seconds from its start: an axis
    that moves as Record says (only one that changed), its own value for
    one that does not."""
    from subtitld.modules import appearance
    for path, value in ((appearance.X, x), (appearance.Y, y)):
        if not moves(segment, path):
            appearance.store(segment, path, value)
        elif abs(float(value) - float(keyframes.value_at(segment, path, into) or 0.0)) > 1e-6:
            set_value(segment, path, into, float(value), safe=safe)
