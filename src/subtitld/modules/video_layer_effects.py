"""The effects a video layer can have (VIDEO_LAYERS_PLAN.md).

An effect is named '<add-on id>/<effect>': the add-ons that do the
`video.patch` task declare theirs in their manifests (`effects`), with their
settings as fields the way a `config_schema` has them. Subtitld builds none
of its own for now. An effect with `"makes": "mask"` makes a mask
(modules.video_layer_masks): only its patches' alpha is used, where the
mask is.
"""

from dataclasses import dataclass, field

from subtitld.modules.addons import schema as _schema


@dataclass(frozen=True)
class Effect:
    id: str                 # '<add-on id>/<effect>'
    name: str               # as the add-on names it
    settings: tuple = field(default_factory=tuple)  # its fields, as a config_schema has them
    needs_region: bool = True
    needs_audio: bool = False
    makes_mask: bool = False    # it makes a mask ("makes": "mask"): offered to masks, not picture layers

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
    by add-on, then as each add-on lists them."""
    out = []
    for provider in sorted(_providers(), key=lambda p: p.id):
        for effect in getattr(provider, 'effects', []) or []:
            out.append(Effect(id=f'{provider.id}/{effect["id"]}', name=effect.get('name') or effect['id'],
                              settings=tuple(effect.get('settings') or ()),
                              needs_region=bool(effect.get('needs_region', True)),
                              needs_audio=bool(effect.get('needs_audio', False)),
                              makes_mask=effect.get('makes') == 'mask'))
    return out


def get(effect_id):
    """The effect `effect_id` names, or None when none here does."""
    if not effect_id:
        return None
    return next((effect for effect in available() if effect.id == effect_id), None)


def provider_of(effect_id):
    """The add-on provider that makes `effect_id`, or None."""
    addon = str(effect_id or '').split('/', 1)[0]
    return next((provider for provider in _providers() if provider.id == addon), None)


def options(effect, settings):
    """What the add-on is asked with: each of the effect's settings, the
    layer's value or else the field's default, numbers clamped to their
    range. Keys the effect does not declare are left out."""
    settings = settings if isinstance(settings, dict) else {}
    out = {}
    for fld in effect.settings if effect else ():
        key = fld['key']
        value = settings.get(key, fld.get('default'))
        if _schema.is_numeric(fld) and value is not None:
            value = _schema.coerce_number(fld, value)
        out[key] = value
    return out
