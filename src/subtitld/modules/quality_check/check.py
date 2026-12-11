"""Checking the open project against its presets.

`issues_for(cue)` is what the timeline, the vertical timeline and the
subtitles list ask while they paint: it looks at that subtitle alone, with
its neighbours found in an index of the subtitles in time order that is
built again only when it no longer holds. `report()` checks every
subtitle, for the list of problems and for fixing them all.

Marks and titles are not checked (modules.cue_kinds). The translations are
checked by their language's preset when they are shown; the subtitles'
timing is checked once, by the subtitles' preset.
"""

import bisect
import math

from subtitld.modules import cue_kinds, session
from subtitld.modules.quality_check import presets, rules as rules_module, textfit
from subtitld.modules.quality_check.rules import ERROR

DEFAULT_FPS = 25.0


def enabled():
    return bool((session.CONFIG.get('quality_check') or {}).get('enabled', False)) if session.CONFIG else False


def frame_rate():
    try:
        fps = float((session.VIDEO or {}).get('framerate') or 0)
    except (TypeError, ValueError):
        fps = 0
    return fps if 1 <= fps <= 300 else DEFAULT_FPS


def tracks():
    """The tracks checked: the subtitles (None), and the translation shown."""
    translation = (session.CONFIG.get('translation') or {}).get('engine_options') or {} if session.CONFIG else {}
    if translation.get('show_translations') and translation.get('target_language'):
        return [None, str(translation['target_language'])]
    return [None]


class Context:
    """What the rules need besides the subtitle: its neighbours, the shot
    changes, the frame rate and the rules of each track."""

    def __init__(self, segments=None, cuts=None, fps=None):
        self.segments = session.SUBTITLE.segments if segments is None else segments
        self.fps = fps or frame_rate()
        self.cuts = sorted(float(c) for c in ((session.VIDEO or {}).get('shot_changes') or [])) if cuts is None \
            else sorted(cuts)
        self._rules = {}
        self._width = {}
        self.build()

    # -- the subtitles in time order -------------------------------------- #
    def build(self):
        self.subtitles = sorted((cue for cue in self.segments if cue_kinds.kind_of(cue) == cue_kinds.SUBTITLE),
                                key=lambda cue: (cue['start'], cue['end']))
        self.position = {id(cue): index for index, cue in enumerate(self.subtitles)}
        self.stamp = (id(self.segments), len(self.segments))

    def _index(self, cue):
        index = self.position.get(id(cue))
        if index is not None:
            before = self.subtitles[index - 1] if index else None
            after = self.subtitles[index + 1] if index + 1 < len(self.subtitles) else None
            if (before is None or before['start'] <= cue['start']) and (after is None or cue['start'] <= after['start']):
                return index
        self.build()
        return self.position.get(id(cue))

    def previous(self, cue):
        index = self._index(cue)
        return self.subtitles[index - 1] if index else None

    def next(self, cue):
        index = self._index(cue)
        return self.subtitles[index + 1] if index is not None and index + 1 < len(self.subtitles) else None

    # -- time -------------------------------------------------------------- #
    def frames(self, seconds):
        return int(math.floor(seconds * self.fps + 0.5 + 1e-6)) if seconds >= 0 else -int(math.floor(-seconds * self.fps + 0.5 + 1e-6))

    def seconds(self, value):
        if not value:
            return 0.0
        if isinstance(value, (int, float)):
            return float(value)
        if 'frames' in value:
            return float(value['frames']) / self.fps
        return float(value.get('seconds') or 0)

    def gap_minimum(self):
        return self.seconds((self.rules(None).get('gap') or {}).get('minimum'))

    def duration_maximum(self):
        return self.seconds((self.rules(None).get('duration') or {}).get('maximum'))

    # -- shot changes ------------------------------------------------------ #
    def cut_before(self, time, inclusive=False):
        index = (bisect.bisect_right if inclusive else bisect.bisect_left)(self.cuts, time + (1e-6 if inclusive else -1e-6))
        return self.cuts[index - 1] if index else None

    def cut_after(self, time, inclusive=False):
        index = bisect.bisect_left(self.cuts, time - (1e-6 if inclusive else -1e-6))
        return self.cuts[index] if index < len(self.cuts) else None

    def cuts_between(self, start, end):
        return self.cuts[bisect.bisect_right(self.cuts, start + 1e-6):bisect.bisect_left(self.cuts, end - 1e-6)]

    # -- rules and languages ----------------------------------------------- #
    def rules(self, track):
        key = track or presets.ORIGINAL
        if key not in self._rules:
            self._rules[key] = presets.resolved(key)
        return self._rules[key]

    def language(self, track):
        return presets.track_language(track or presets.ORIGINAL)

    def width_percent(self, line):
        """How much of the picture's width `line` takes, in percent, drawn as
        the project's subtitle style draws it (an estimate: its font, at its
        size, measured by Qt)."""
        if line not in self._width:
            self._width[line] = _width_percent(line)
        return self._width[line]


def _width_percent(line):
    width = float((session.VIDEO or {}).get('width') or 1920)
    height = float((session.VIDEO or {}).get('height') or 1080)
    try:
        from subtitld.modules import subtitle_styles
        values = subtitle_styles.values()
        family = values.get('font_family') or values.get('font') or ''
        size = float(values.get('font_size') or 40)
    except Exception:
        family, size = '', 40.0
    try:
        from PySide6.QtGui import QFont, QFontMetricsF, QGuiApplication
        if QGuiApplication.instance() is None:
            raise RuntimeError
        font = QFont(family) if family else QFont()
        # The styles' sizes are pixels of a 1080-line picture.
        font.setPixelSize(max(1, int(round(size * height / 1080))))
        advance = QFontMetricsF(font).horizontalAdvance(line)
    except Exception:
        advance = textfit.length(line) * size * 0.5 * height / 1080
    return 100.0 * advance / width if width else 0.0


# One Context while nothing changes it, for painting.
_context = None
_context_key = None


def context():
    global _context, _context_key
    key = (id(session.SUBTITLE.segments), len(session.SUBTITLE.segments), presets.revision(), frame_rate(),
           id((session.VIDEO or {}).get('shot_changes')), len((session.VIDEO or {}).get('shot_changes') or ()),
           tuple(tracks()))
    if _context is None or _context_key != key:
        _context, _context_key = Context(), key
    return _context


def invalidate():
    """Something changed that the check depends on: the next look builds
    its context again."""
    global _context
    _context = None


def _check(cue, ctx, track):
    found = []
    values = ctx.rules(track)
    for rule_id, rule in rules_module.RULES.items():
        if rule_id not in values or (track and rule.kind == 'timing'):
            continue
        found.extend(rule.check(cue, ctx, values[rule_id], track))
    return found


def issues_for(cue, ctx=None, checked=None):
    """What is wrong with subtitle `cue`, in every track checked (`checked`:
    those tracks, None for the subtitles; the ones shown when not given)."""
    if not isinstance(cue, dict) or cue_kinds.kind_of(cue) != cue_kinds.SUBTITLE:
        return []
    ctx = ctx or context()
    found = []
    for track in (tracks() if checked is None else checked):
        found.extend(_check(cue, ctx, track))
    return found


def approved(cue):
    """Whether subtitle `cue` has nothing wrong (warnings aside). Always
    true while the check is off."""
    if not enabled():
        return True
    return not any(issue.severity == ERROR for issue in issues_for(cue))


def stats_failed(cue):
    """The subtitles list's statistics that `cue` fails: 'cps', 'wpm',
    'duration', 'number_of_lines', 'cpl'."""
    return {issue.stat for issue in issues_for(cue) if issue.stat and not issue.track}


def report(ctx=None, checked=None):
    """Every issue of the project, in time order (`checked`: as issues_for())."""
    ctx = ctx or Context()
    found = []
    for cue in list(ctx.subtitles):
        found.extend(issues_for(cue, ctx, checked))
    return found


session._document_loaded_callbacks.append(lambda: (presets.forget_project(), invalidate()))
session._document_closed_callbacks.append(lambda: (presets.forget_project(), invalidate()))
session._document_change_callbacks.append(invalidate)
