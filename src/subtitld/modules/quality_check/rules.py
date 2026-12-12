"""The rules of the quality check: what each looks at, the values it takes
and how it fixes what it finds.

A rule checks one subtitle (`check(cue, context, values, track)`), with
its neighbours and the shot changes at hand in `context`
(modules.quality_check.check.Context); it says what it found as Issues.
Text rules look at a track's text, the subtitles' or a translation's;
timing rules only at the subtitles, which the translations share.

An issue's fix (`fix(issue, context)`) gives the changes it would make to
its subtitle ({'start', 'end', 'text'}, only those that change), or None
when there is no safe one: a subtitle too long, a word misspelled.
Fixes change only the subtitle the issue is on; one that would need its
neighbour moved too is not offered.
"""

import math
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from subtitld.modules.quality_check import textfit

ERROR = 'error'
WARNING = 'warning'


@dataclass
class Param:
    key: str
    type: str                   # 'int', 'number', 'time', 'bool'
    default: Any
    minimum: float = 0
    maximum: float = 999


@dataclass
class Rule:
    id: str
    kind: str                   # 'text' or 'timing'
    params: list
    check: Callable = None
    fix: Callable = None

    def defaults(self):
        return {param.key: (dict(param.default) if isinstance(param.default, dict) else param.default)
                for param in self.params}


@dataclass
class Issue:
    rule: str
    code: str
    cue: Any
    track: Optional[str] = None             # None for the subtitles, a language for a translation
    severity: str = ERROR
    values: dict = field(default_factory=dict)
    # Which of the subtitles list's statistics it is about, if any.
    stat: Optional[str] = None

    def key(self):
        return (self.rule, self.code, self.track, self.cue.get('id') if isinstance(self.cue, dict) else id(self.cue))


# --------------------------------------------------------------------------- #
# Helpers                                                                      #
# --------------------------------------------------------------------------- #
def text_of_track(cue, track):
    from subtitld.modules.segment import text_of
    if track:
        return str((cue.get('translations') or {}).get(track) or '')
    return text_of(cue)


def _rounded(seconds):
    return round(seconds, 3)


def _fix_text(issue, context):
    """A fix that breaks the text into lines again, as the preset wants."""
    values = context.rules(issue.track)
    text = text_of_track(issue.cue, issue.track)
    length_rule = values.get('line_length') or {}
    characters = int(length_rule.get('characters') or 0)
    width = float(length_rule.get('width_percent') or 0)
    half = bool(length_rule.get('half_width'))
    max_lines = int((values.get('lines') or {}).get('maximum') or 2)

    def fits(line):
        if characters and textfit.length(line, half) > characters:
            return False
        return not width or context.width_percent(line) <= width

    new = textfit.rebreak(text, characters, max_lines, context.language(issue.track), half,
                          prefer_one_line='join_lines' in values, fits=fits)
    if new is None or new == text:
        return None
    return {'text': new}


def _extend_to(cue, context, duration):
    """The times that give `cue` `duration` seconds, its end moved later
    into the free time after it and then its start earlier into the free
    time before it; None when there is not enough."""
    gap = context.gap_minimum()
    start, end = cue['start'], cue['end']
    duration = math.ceil(duration * context.fps - 0.01) / context.fps
    maximum = context.duration_maximum()
    if maximum and duration > maximum + 1e-9:
        return None
    following = context.next(cue)
    latest = following['start'] - gap if following else start + duration
    preceding = context.previous(cue)
    earliest = preceding['end'] + gap if preceding else 0.0
    shots = context.rules(None).get('shot_changes')
    if shots is not None and context.cuts:
        # Made longer within its shot: not across a cut it did not cross.
        cut = context.cut_after(end, inclusive=True)
        if cut is not None:
            latest = min(latest, cut - context.seconds(shots.get('end_gap')))
        cut = context.cut_before(start, inclusive=True)
        if cut is not None:
            earliest = max(earliest, cut)
    new_end = min(start + duration, max(end, latest))
    new_start = start
    if new_end - start < duration - 1e-9:
        new_start = max(earliest, new_end - duration)
        if new_start > start:
            new_start = start
    if new_end - new_start < duration - 1e-9:
        return None
    changes = {}
    if abs(new_end - end) > 1e-6:
        changes['end'] = _rounded(new_end)
    if abs(new_start - start) > 1e-6:
        changes['start'] = _rounded(new_start)
    return changes or None


# --------------------------------------------------------------------------- #
# Text rules                                                                   #
# --------------------------------------------------------------------------- #
def check_reading_speed(cue, context, values, track):
    duration = cue['end'] - cue['start']
    if duration <= 0:
        return []
    text = text_of_track(cue, track)
    issues = []
    cps_limit = float(values.get('cps') or 0)
    if cps_limit:
        cps = textfit.length(textfit.markup.plain(text)) / duration
        if cps > cps_limit + 1e-9:
            issues.append(Issue('reading_speed', 'cps', cue, track, ERROR,
                                {'value': round(cps, 1), 'limit': cps_limit}, 'cps'))
    wpm_limit = float(values.get('wpm') or 0)
    if wpm_limit:
        wpm = len(textfit.words_of(text)) / (duration / 60)
        if wpm > wpm_limit + 1e-9:
            issues.append(Issue('reading_speed', 'wpm', cue, track, ERROR,
                                {'value': round(wpm), 'limit': int(wpm_limit)}, 'wpm'))
    return issues


def fix_reading_speed(issue, context):
    values = context.rules(issue.track).get('reading_speed') or {}
    text = text_of_track(issue.cue, issue.track)
    needed = 0.0
    if values.get('cps'):
        needed = max(needed, textfit.length(textfit.markup.plain(text)) / float(values['cps']))
    if values.get('wpm'):
        needed = max(needed, len(textfit.words_of(text)) * 60 / float(values['wpm']))
    return _extend_to(issue.cue, context, needed) if needed else None


def check_line_length(cue, context, values, track):
    lines = textfit.plain_lines(text_of_track(cue, track))
    characters = int(values.get('characters') or 0)
    half = bool(values.get('half_width'))
    if characters:
        longest = max(textfit.length(line, half) for line in lines)
        if longest > characters:
            value = int(longest) if float(longest).is_integer() else longest
            return [Issue('line_length', 'cpl', cue, track, ERROR, {'value': value, 'limit': characters}, 'cpl')]
    width = float(values.get('width_percent') or 0)
    if width:
        widest = max(context.width_percent(line) for line in lines)
        if widest > width + 1e-9:
            return [Issue('line_length', 'width', cue, track, ERROR, {'value': round(widest), 'limit': int(width)}, 'cpl')]
    return []


def check_lines(cue, context, values, track):
    count = len(textfit.plain_lines(text_of_track(cue, track)))
    maximum = int(values.get('maximum') or 0)
    if maximum and count > maximum:
        return [Issue('lines', 'lines', cue, track, ERROR, {'value': count, 'limit': maximum}, 'number_of_lines')]
    return []


def check_line_balance(cue, context, values, track):
    lines = [line for line in textfit.plain_lines(text_of_track(cue, track))]
    if len(lines) < 2:
        return []
    sizes = [textfit.length(line) for line in lines]
    ratio = float(values.get('ratio') or 0)
    if ratio and min(sizes) < max(sizes) * ratio / 100:
        return [Issue('line_balance', 'unbalanced', cue, track, WARNING, {'limit': int(ratio)})]
    return []


def check_join_lines(cue, context, values, track):
    lines = textfit.plain_lines(text_of_track(cue, track))
    if len(lines) < 2:
        return []
    joined = ' '.join(line.strip() for line in lines)
    length_rule = context.rules(track).get('line_length') or {}
    characters = int(length_rule.get('characters') or 0)
    width = float(length_rule.get('width_percent') or 0)
    if characters and textfit.length(joined, bool(length_rule.get('half_width'))) > characters:
        return []
    if width and context.width_percent(joined) > width:
        return []
    if not characters and not width:
        return []
    return [Issue('join_lines', 'one_line', cue, track, WARNING, {})]


def check_line_breaks(cue, context, values, track):
    lines = textfit.plain_lines(text_of_track(cue, track))
    language = context.language(track)
    for line in lines[:-1]:
        if textfit.ends_on_leading_word(line, language):
            word = line.strip().split()[-1]
            return [Issue('line_breaks', 'leading_word', cue, track, WARNING, {'word': word})]
    return []


def check_spelling(cue, context, values, track):
    from subtitld.modules import spelling
    text = textfit.markup.plain(text_of_track(cue, track))
    # Only what is known already: this runs while the timeline is painted.
    # The rest is looked up meanwhile (modules.spelling).
    language = spelling.normal_language(context.language(track))
    unknown = list(dict.fromkeys(found[2] for found in spelling.misspelled(language, text, urgent=False)))
    if unknown:
        return [Issue('spelling', 'spelling', cue, track, ERROR, {'words': ', '.join(unknown)})]
    return []


def check_glossary(cue, context, values, track):
    """A translation that doesn't use a glossary term's translation, or
    uses one the glossary forbids (modules.glossary). Only translations
    are checked: the glossary is how the original is translated."""
    if not track:
        return []
    from subtitld.modules import glossary
    from subtitld.modules.segment import text_of
    entries = glossary.entries_for(context.language(None), context.language(track))
    if not entries:
        return []
    found = []
    for finding in glossary.check(textfit.markup.plain(text_of(cue)),
                                  textfit.markup.plain(text_of_track(cue, track)), entries):
        if finding['kind'] == glossary.MISSING:
            found.append(Issue('glossary', 'glossary_missing', cue, track, WARNING,
                               {'term': finding['source'], 'translation': ' / '.join(finding['term']['targets'])}))
        else:
            found.append(Issue('glossary', 'glossary_forbidden', cue, track, WARNING, {'word': finding['word']}))
    return found


# --------------------------------------------------------------------------- #
# Timing rules                                                                 #
# --------------------------------------------------------------------------- #
def check_duration(cue, context, values, track):
    frames = context.frames(cue['end'] - cue['start'])
    minimum = context.seconds(values.get('minimum'))
    maximum = context.seconds(values.get('maximum'))
    if minimum and frames < context.frames(minimum):
        return [Issue('duration', 'too_short', cue, track, ERROR,
                      {'value': round(cue['end'] - cue['start'], 2), 'limit': round(minimum, 2)}, 'duration')]
    if maximum and frames > context.frames(maximum):
        return [Issue('duration', 'too_long', cue, track, ERROR,
                      {'value': round(cue['end'] - cue['start'], 2), 'limit': round(maximum, 2)}, 'duration')]
    return []


def fix_duration(issue, context):
    if issue.code != 'too_short':
        return None
    minimum = context.seconds((context.rules(issue.track).get('duration') or {}).get('minimum'))
    return _extend_to(issue.cue, context, minimum) if minimum else None


def check_gap(cue, context, values, track):
    following = context.next(cue)
    if following is None:
        return []
    gap = following['start'] - cue['end']
    if gap < -1e-6:
        return []   # the overlap rule's
    frames = context.frames(gap)
    minimum = context.frames(context.seconds(values.get('minimum')))
    close_under = context.frames(context.seconds(values.get('close_under')))
    if frames < minimum:
        return [Issue('gap', 'too_small', cue, track, ERROR, {'value': frames, 'limit': minimum})]
    # A gap with a cut in it is the shot-change rules' to set.
    if close_under and minimum < frames < close_under and not context.cuts_between(cue['end'], following['start'] + 1e-3):
        return [Issue('gap', 'closable', cue, track, WARNING, {'value': frames, 'limit': minimum, 'under': close_under})]
    return []


def _end_before_next(issue, context):
    following = context.next(issue.cue)
    if following is None:
        return None
    end = following['start'] - context.gap_minimum()
    half = 0.5 / context.fps
    shots = context.rules(None).get('shot_changes')
    if end > issue.cue['end'] and shots is not None and context.cuts:
        # A gap is closed up to a shot change, not across it.
        cut = context.cut_after(issue.cue['end'] + half)
        if cut is not None and cut < end + half:
            end = min(end, cut - context.seconds(shots.get('end_gap')))
    if end <= issue.cue['start'] + 1 / context.fps or abs(end - issue.cue['end']) < half:
        return None
    return {'end': _rounded(end)}


def check_overlap(cue, context, values, track):
    following = context.next(cue)
    if following is not None and following['start'] < cue['end'] - 1e-6:
        return [Issue('overlap', 'overlap', cue, track, ERROR, {'value': round(cue['end'] - following['start'], 3)})]
    return []


def check_shot_changes(cue, context, values, track):
    cuts = context.cuts
    if not cuts:
        return []
    issues = []
    frames, seconds = context.frames, context.seconds
    start, end = cue['start'], cue['end']
    start_after = frames(seconds(values.get('start_after')))
    start_before = frames(seconds(values.get('start_before')))
    end_before = frames(seconds(values.get('end_before')))
    end_after = frames(seconds(values.get('end_after')))
    end_gap = frames(seconds(values.get('end_gap')))

    cut = context.cut_before(start, inclusive=True)
    if start_after and cut is not None and 0 < frames(start - cut) <= start_after:
        issues.append(Issue('shot_changes', 'start_after_cut', cue, track, ERROR,
                            {'value': frames(start - cut), 'cut': cut}))
    cut = context.cut_after(start)
    if start_before and cut is not None and cut < end and 0 < frames(cut - start) <= start_before:
        issues.append(Issue('shot_changes', 'start_before_cut', cue, track, ERROR,
                            {'value': frames(cut - start), 'cut': cut}))
    cut = context.cut_after(end, inclusive=True)
    if cut is not None:
        distance = frames(cut - end)
        if (end_before and distance <= end_before and distance != end_gap) or distance < end_gap:
            issues.append(Issue('shot_changes', 'end_before_cut', cue, track, ERROR,
                                {'value': distance, 'cut': cut, 'gap': end_gap}))
    cut = context.cut_before(end)
    if end_after and cut is not None and cut > start and 0 < frames(end - cut) <= end_after:
        issues.append(Issue('shot_changes', 'end_after_cut', cue, track, ERROR, {'value': frames(end - cut), 'cut': cut}))
    if values.get('crossing') and not issues:
        inside = [c for c in context.cuts_between(start, end)
                  if frames(c - start) > start_before and frames(end - c) > end_after]
        if inside:
            issues.append(Issue('shot_changes', 'crosses_cut', cue, track, WARNING, {'cut': inside[0]}))
    return issues


def fix_shot_changes(issue, context):
    values = context.rules(None).get('shot_changes') or {}
    cue, cut = issue.cue, issue.values.get('cut')
    gap = context.gap_minimum()
    preceding, following = context.previous(cue), context.next(cue)
    frame = 1 / context.fps
    # Times are kept to the millisecond: compared to half a frame.
    half = frame / 2
    if issue.code == 'start_after_cut':
        if preceding is not None and cut < preceding['end'] + gap - half:
            return None
        return {'start': _rounded(cut)}
    if issue.code == 'start_before_cut':
        # Speech starting just before a cut: the subtitle comes in earlier,
        # as far before the cut as the window, or else on it.
        new = cut - context.seconds(values.get('start_before'))
        if preceding is not None and new < preceding['end'] + gap - half:
            new = cut
        if new >= cue['end'] - frame:
            return None
        return {'start': _rounded(new)}
    end_gap = context.seconds(values.get('end_gap'))
    if issue.code in ('end_before_cut', 'end_after_cut'):
        new = cut - end_gap
        if following is not None and new > following['start'] - gap + half:
            return None
        minimum = context.seconds((context.rules(None).get('duration') or {}).get('minimum'))
        if new - cue['start'] < max(minimum, frame) - half:
            return None
        if abs(new - cue['end']) < half:
            return None
        return {'end': _rounded(new)}
    return None


TIME_LIMIT = 60
RULES = {rule.id: rule for rule in (
    Rule('reading_speed', 'text', [Param('cps', 'number', 17, 0, 100), Param('wpm', 'int', 0, 0, 600)],
         check_reading_speed, fix_reading_speed),
    Rule('line_length', 'text', [Param('characters', 'int', 42, 0, 200), Param('width_percent', 'int', 0, 0, 100),
                                 Param('half_width', 'bool', False)],
         check_line_length, _fix_text),
    Rule('lines', 'text', [Param('maximum', 'int', 2, 1, 10)], check_lines, _fix_text),
    Rule('duration', 'timing', [Param('minimum', 'time', {'seconds': 0.8334}, 0, TIME_LIMIT),
                                Param('maximum', 'time', {'seconds': 7}, 0, TIME_LIMIT)],
         check_duration, fix_duration),
    Rule('gap', 'timing', [Param('minimum', 'time', {'frames': 2}, 0, TIME_LIMIT),
                           Param('close_under', 'time', {'frames': 0}, 0, TIME_LIMIT)],
         check_gap, _end_before_next),
    Rule('overlap', 'timing', [], check_overlap, _end_before_next),
    Rule('shot_changes', 'timing', [Param('start_after', 'time', {'frames': 12}, 0, TIME_LIMIT),
                                    Param('start_before', 'time', {'frames': 12}, 0, TIME_LIMIT),
                                    Param('end_before', 'time', {'frames': 12}, 0, TIME_LIMIT),
                                    Param('end_after', 'time', {'frames': 12}, 0, TIME_LIMIT),
                                    Param('end_gap', 'time', {'frames': 2}, 0, TIME_LIMIT),
                                    Param('crossing', 'bool', False)],
         check_shot_changes, fix_shot_changes),
    Rule('line_balance', 'text', [Param('ratio', 'int', 50, 0, 100)], check_line_balance, _fix_text),
    Rule('join_lines', 'text', [], check_join_lines, _fix_text),
    Rule('line_breaks', 'text', [], check_line_breaks, _fix_text),
    Rule('spelling', 'text', [], check_spelling, None),
    Rule('glossary', 'text', [], check_glossary, None),
)}

# The order fixes are made in when all are: the text first (it changes the
# reading speed), then the shot changes, then what is made longer, then the
# gaps that are left.
FIX_ORDER = ('lines', 'line_length', 'join_lines', 'line_balance', 'line_breaks', 'shot_changes', 'reading_speed',
             'duration', 'overlap', 'gap')
