"""Fixing what the quality check finds.

One issue is fixed by `apply_fix(issue)`: one undo step. All of them are
worked out first on a copy of the subtitles (`plan_all()`), rule after
rule in rules.FIX_ORDER and twice over, as each fix changes what the next
one finds; what that changed of each subtitle is a Change, shown before
anything is done, and `apply_changes()` makes the ones kept, in one undo
step.
"""

import copy
from dataclasses import dataclass, field

from subtitld.modules import history, session
from subtitld.modules.quality_check import check, rules as rules_module
from subtitld.modules.segment import set_text, text_of


def fix_for(issue, ctx=None):
    """The changes fixing `issue` would make to its subtitle, or None."""
    rule = rules_module.RULES.get(issue.rule)
    if rule is None or rule.fix is None:
        return None
    try:
        return rule.fix(issue, ctx or check.context())
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return None


def _set(cue, changes, track):
    if 'start' in changes:
        cue['start'] = changes['start']
    if 'end' in changes:
        cue['end'] = changes['end']
    if 'text' in changes:
        if track:
            cue['translations'] = dict(cue.get('translations') or {})
            cue['translations'][track] = changes['text']
        else:
            set_text(cue, changes['text'])


def apply_fix(issue):
    """Fix `issue` in the project, as one undo step. Whether it was."""
    changes = fix_for(issue)
    if not changes:
        return False
    history.history_append(session.SUBTITLE.segments)
    _set(issue.cue, changes, issue.track)
    session.set_unsaved()
    return True


@dataclass
class Change:
    cue: dict                       # the project's subtitle
    before: dict
    after: dict
    reasons: list = field(default_factory=list)   # the issues it fixes


def _fields(cue, tracks):
    values = {'start': cue['start'], 'end': cue['end'], 'text': text_of(cue)}
    for track in tracks:
        if track:
            values[f'translation:{track}'] = str((cue.get('translations') or {}).get(track) or '')
    return values


def plan_all(ctx=None, checked=None):
    """What fixing every issue that has a fix would change: [Change], in
    time order. Nothing in the project changes. `checked`: the tracks, as
    check.issues_for() takes them."""
    live = check.Context() if ctx is None else ctx
    copies, originals = [], {}
    for cue in live.subtitles:
        twin = {key: copy.deepcopy(value) for key, value in cue.items() if not str(key).startswith('_')}
        originals[id(twin)] = cue
        copies.append(twin)
    work = check.Context(segments=copies, cuts=live.cuts, fps=live.fps)
    work._rules = live._rules
    tracks = check.tracks() if checked is None else checked
    reasons = {}
    for _round in range(2):
        changed = False
        for rule_id in rules_module.FIX_ORDER:
            for cue in list(work.subtitles):
                for track in tracks:
                    for issue in check._check(cue, work, track):
                        if issue.rule != rule_id:
                            continue
                        changes = fix_for(issue, work)
                        if not changes:
                            continue
                        _set(cue, changes, track)
                        reasons.setdefault(id(cue), []).append(issue)
                        changed = True
                        if 'start' in changes:
                            work.build()
                        break
        if not changed:
            break
    plan = []
    for twin in copies:
        cue = originals[id(twin)]
        before, after = _fields(cue, tracks), _fields(twin, tracks)
        if before != after:
            plan.append(Change(cue, before, {key: value for key, value in after.items() if before.get(key) != value},
                               reasons.get(id(twin), [])))
    plan.sort(key=lambda change: change.before['start'])
    return plan


def apply_changes(plan, undo=True):
    """Make the changes of `plan` (from plan_all) to the project, as one
    undo step (not `undo`: the command line's, which has no undo). How many
    subtitles changed."""
    plan = [change for change in plan if change.after]
    if not plan:
        return 0
    if undo:
        history.history_append(session.SUBTITLE.segments)
    for change in plan:
        cue = change.cue
        if 'start' in change.after:
            cue['start'] = change.after['start']
        if 'end' in change.after:
            cue['end'] = change.after['end']
        for key, value in change.after.items():
            if key == 'text':
                set_text(cue, value)
            elif key.startswith('translation:'):
                cue['translations'] = dict(cue.get('translations') or {})
                cue['translations'][key.split(':', 1)[1]] = value
    if undo:
        session.set_unsaved()
    return len(plan)
