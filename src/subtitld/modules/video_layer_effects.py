"""The effects a video layer can have (VIDEO_LAYERS_PLAN.md).

An effect is named '<add-on id>/<effect>', or 'subtitld/<effect>' for one of
Subtitld's own, and declares its settings the way subtitle themes declare
theirs. None are offered yet: the add-on task that makes them
(`video.patch`) comes with the foundation's fourth milestone, and Subtitld
builds none of its own for now.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Effect:
    id: str                 # '<add-on id>/<effect>'
    name: str               # as the add-on names it
    settings: tuple = field(default_factory=tuple)  # its fields, as a theme's manifest has them
    needs_region: bool = True
    needs_audio: bool = False


def available():
    """The effects this computer can make, in the order they are offered."""
    return []


def get(effect_id):
    """The effect `effect_id` names, or None when none here does."""
    return next((effect for effect in available() if effect.id == effect_id), None)
