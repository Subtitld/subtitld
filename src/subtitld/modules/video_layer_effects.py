"""The effects a video layer can have (VIDEO_LAYERS_PLAN.md).

An effect is named '<add-on id>/<effect>': the add-ons that do the
`video.patch` task declare theirs in their manifests (`effects`), with their
settings as fields the way a `config_schema` has them. Subtitld's own are
'subtitld/<effect>' (modules.video_layer_builtin), offered first. An effect
with `"makes": "mask"` is offered to masks only (modules.video_layer_masks):
a mask is the alpha of its pile's picture.

An effect with `"selection": true` works on a selection that may move
(text or a thing taken out of the picture): it is made, frame by frame,
where the layer's region is laid on that frame, turned, or where its mask
is when it has one, and handed that selection as a mask video
(`mask_path`). Its patches are laid where they were made: the layer's
placement chose what it worked on rather than moving what it made
(`selects`, modules.video_layer_place).
"""

import time
from dataclasses import dataclass, field

from subtitld.modules.addons import schema as _schema

BUILTIN_PREFIX = 'subtitld/'


@dataclass(frozen=True)
class Effect:
    id: str                 # '<add-on id>/<effect>'
    name: str               # as the add-on names it
    settings: tuple = field(default_factory=tuple)  # its fields, as a config_schema has them
    needs_region: bool = True
    needs_audio: bool = False
    makes_mask: bool = False    # it makes a mask ("makes": "mask"): offered to masks, not picture layers
    builtin: bool = False       # one of Subtitld's own (modules.video_layer_builtin)
    reads_picture: bool = True  # it reads the picture under it (Fill does not)
    selection: bool = False     # made where the layer's region (or mask) is on each frame ("selection": true)

    @property
    def addon(self):
        return self.id.split('/', 1)[0]

    @property
    def effect(self):
        """Its id in its add-on."""
        return self.id.split('/', 1)[1] if '/' in self.id else self.id


def _providers():
    from subtitld.modules.addons.manager import get_manager
    from subtitld.modules.addons.provider import TASK_VIDEO_PATCH
    return get_manager().providers_for_task(TASK_VIDEO_PATCH)


def available():
    """The effects this computer can make, in the order they are offered:
    Subtitld's own, then by add-on, as each add-on lists them."""
    from subtitld.modules import video_layer_builtin
    out = list(video_layer_builtin.effects())
    for provider in sorted(_providers(), key=lambda p: p.id):
        for effect in getattr(provider, 'effects', []) or []:
            out.append(Effect(id=f'{provider.id}/{effect["id"]}', name=effect.get('name') or effect['id'],
                              settings=tuple(effect.get('settings') or ()),
                              needs_region=bool(effect.get('needs_region', True)),
                              needs_audio=bool(effect.get('needs_audio', False)),
                              makes_mask=effect.get('makes') == 'mask',
                              selection=bool(effect.get('selection', False))))
    return out


SELECTION_KEPT_SECONDS = 2.0
_selection_ids = (0.0, frozenset())


def selection_ids():
    """The ids of the effects here that work on a selection, looked up again
    every few seconds (the preview asks on every frame)."""
    global _selection_ids
    found_at, found = _selection_ids
    now = time.monotonic()
    if now - found_at > SELECTION_KEPT_SECONDS:
        try:
            found = frozenset(effect.id for effect in available() if effect.selection)
        except Exception:  # no add-on manager yet (a test, the command line)
            found = frozenset()
        _selection_ids = (now, found)
    return found


def selects(cue):
    """Whether video layer `cue` is made where its selection is on each
    frame: an effect of its pile switched on works on a selection."""
    from subtitld.modules import video_layer_chain
    ids = selection_ids()
    return bool(ids) and any(item.get('id') in ids for item in video_layer_chain.active(cue))


def get(effect_id):
    """The effect `effect_id` names, or None when none here does."""
    if not effect_id:
        return None
    return next((effect for effect in available() if effect.id == effect_id), None)


def is_builtin(effect_id):
    return str(effect_id or '').startswith(BUILTIN_PREFIX)


def provider_of(effect_id):
    """The add-on provider that makes `effect_id`, or None (one of
    Subtitld's own has none)."""
    if is_builtin(effect_id):
        return None
    addon = str(effect_id or '').split('/', 1)[0]
    return next((provider for provider in _providers() if provider.id == addon), None)


def options(effect, settings):
    """What the add-on is asked with: each of the effect's settings, the
    layer's value or else the field's default, numbers clamped to their
    range. Keys the effect does not declare are left out."""
    settings = settings if isinstance(settings, dict) else {}
    if effect is not None and effect.builtin:
        from subtitld.modules import video_layer_builtin
        if effect.id == video_layer_builtin.FILL:
            return video_layer_builtin.fill_settings(settings)
        if effect.id == video_layer_builtin.SHAPES:
            return video_layer_builtin.shapes_settings(settings)
        if effect.id == video_layer_builtin.IMAGE:
            return video_layer_builtin.image_settings(settings)
        if effect.id == video_layer_builtin.BLUR:
            from subtitld.modules import video_layer_blur
            return video_layer_blur.blur_settings(settings)
        if effect.id == video_layer_builtin.VIDEO:
            from subtitld.modules import video_layer_media
            return video_layer_media.video_settings(settings)
        if effect.id == video_layer_builtin.KEY:
            from subtitld.modules import video_layer_key
            return video_layer_key.clean(settings)
        return dict(settings)
    out = {}
    for fld in effect.settings if effect else ():
        key = fld['key']
        value = settings.get(key, fld.get('default'))
        if _schema.is_numeric(fld) and value is not None:
            value = _schema.coerce_number(fld, value)
        out[key] = value
    return out
