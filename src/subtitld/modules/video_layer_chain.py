"""A video layer's pile of effects (VIDEO_LAYERS_PLAN.md, Effect piles). Qt-free.

A video layer has its effects in a pile, its 'effects': a list, run from
the first to the last, each reading the picture the one before it left
(the first reads the video, with the layers below already laid over it).
An effect in the pile is a dict:

    {'uid': 'a1b2c3d4', 'id': 'subtitld/fill', 'settings': {...}}

'uid' tells two of the same effect apart (it is kept in the project, so a
co-editor's change finds the same one); 'id' is '<add-on id>/<effect>', or
'subtitld/<effect>' for one of Subtitld's own (modules.video_layer_builtin);
'settings' are those the effect declares. One switched off has
'enabled': False and is left out of the render, kept in the pile.

A layer written before piles had one 'effect' and its 'effect_settings':
`effects_of()` reads such a layer as a pile of that one effect, and
`set_effects()` writes the pile and drops the old fields.
"""

import copy
import secrets

from subtitld.modules import video_layer_key

EFFECTS = 'effects'


def new_uid():
    return secrets.token_hex(4)


def clean_entry(entry):
    """An effect of a pile, cleaned; None for one that is not."""
    if not isinstance(entry, dict):
        return None
    effect_id = str(entry.get('id') or '').strip()
    if not effect_id:
        return None
    settings = entry.get('settings')
    out = {'uid': str(entry.get('uid') or '').strip() or new_uid(), 'id': effect_id,
           'settings': copy.deepcopy(settings) if isinstance(settings, dict) else {}}
    if entry.get('enabled') is False:
        out['enabled'] = False
    return out


def clean(entries):
    """A pile, cleaned: its effects in order, each uid once."""
    out, seen = [], set()
    for entry in entries if isinstance(entries, (list, tuple)) else ():
        cleaned = clean_entry(entry)
        if cleaned is None:
            continue
        while cleaned['uid'] in seen:
            cleaned['uid'] = new_uid()
        seen.add(cleaned['uid'])
        out.append(cleaned)
    return out


def effects_of(cue):
    """The pile of video layer `cue` (a layer from before piles: its one
    effect). The cue's own list: change it through set_effects()."""
    if not isinstance(cue, dict):
        return []
    # An empty pile beside an older field (a co-editor's older app set it): the older field.
    if isinstance(cue.get(EFFECTS), list) and (cue[EFFECTS] or not cue.get('effect')):
        return cue[EFFECTS]
    if cue.get('effect'):
        return [{'uid': 'e0', 'id': str(cue['effect']),
                 'settings': dict(cue.get('effect_settings') or {}) if isinstance(cue.get('effect_settings'), dict)
                 else {}}]
    return []


def active(cue, tried=None):
    """The effects of the pile that are switched on, in order, as they are
    made and drawn: Remove green screen is not among them but in the Video
    it works on (modules.video_layer_key.joined). `tried`: {uid: settings}
    in the place of an effect's own. None for a guide, which is never drawn
    (its pile, if it had one, waits)."""
    if isinstance(cue, dict) and cue.get('role') == 'guide':
        return []
    return [entry for entry in video_layer_key.joined(effects_of(cue), tried)
            if entry.get('id') and entry.get('enabled', True) is not False]


def has_effects(cue):
    """Whether the layer has an effect switched on: it then has a render."""
    return bool(active(cue))


def set_effects(cue, entries):
    """Give `cue` the pile `entries` (cleaned); the fields from before piles go."""
    cue[EFFECTS] = clean(entries)
    cue.pop('effect', None)
    cue.pop('effect_settings', None)
    return cue[EFFECTS]


def adopt(cue):
    """A layer from before piles as a pile, in place (reading a project)."""
    if isinstance(cue, dict) and not isinstance(cue.get(EFFECTS), list):
        set_effects(cue, effects_of(cue))
    return cue


def new_entry(effect_id, settings=None):
    return {'uid': new_uid(), 'id': str(effect_id), 'settings': dict(settings or {})}


def entry(cue, uid):
    """The effect `uid` of the pile, or None."""
    return next((item for item in effects_of(cue) if item.get('uid') == uid), None)


def key_part(cue, options=None):
    """What the pile adds to the render key: each effect switched on, with
    the settings it is made with (`options(entry)` when given), in their
    light form (an Image's picture by its digest: modules.video_layer_builtin)."""
    from subtitld.modules.video_layer_builtin import light
    return [[item['id'], light(item['id'], options(item) if options else (item.get('settings') or {}), key=True)]
            for item in active(cue)]


def light_entries(entries):
    """A pile as it is compared (each effect's settings in their light form)."""
    from subtitld.modules.video_layer_builtin import light
    return [dict(item, settings=light(item.get('id'), item.get('settings'))) if isinstance(item, dict) else item
            for item in entries or ()]


def copied(cue):
    """A deep copy of the pile, for a cue cut from `cue`."""
    return copy.deepcopy(effects_of(cue))
