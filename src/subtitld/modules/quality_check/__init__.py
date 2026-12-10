"""The quality check: subtitles checked against a style guide's rules, and
fixed.

What a project is checked by is a preset per track (modules.quality_check
.presets): Netflix's guide for each language, Amazon's, the BBC's, DCMP's,
the user's own, or one installed from the library on subtitld.cc. The
rules (modules.quality_check.rules) look at a subtitle's text, its
neighbours and the shot changes (modules.shot_changes); what they find is
an Issue, an error or a warning, often with a fix
(modules.quality_check.fixes).

    issues_for(cue)   what is wrong with one subtitle (cheap: for painting)
    approved(cue)     no errors (or the check is off)
    report()          every issue of the project
    apply_fix(issue)  fix one, as an undo step
    plan_all()        what fixing them all would change, for a preview
"""

from subtitld.modules.quality_check.check import (Context, approved, context, enabled, frame_rate, invalidate,
                                                  issues_for, report, stats_failed, tracks)
from subtitld.modules.quality_check.fixes import Change, apply_changes, apply_fix, fix_for, plan_all
from subtitld.modules.quality_check.rules import ERROR, RULES, WARNING, Issue
from subtitld.modules.quality_check import presets

__all__ = ['Change', 'Context', 'ERROR', 'Issue', 'RULES', 'WARNING', 'apply_changes', 'apply_fix', 'approved',
           'context', 'enabled', 'fix_for', 'frame_rate', 'invalidate', 'issues_for', 'message', 'plan_all', 'presets',
           'report', 'stats_failed', 'tracks']


def _number(value):
    if isinstance(value, float):
        return f'{value:g}'
    return str(value)


def message(issue):
    """What `issue` is, in the interface's language."""
    from subtitld.interface.translation import _
    values = {key: _number(value) for key, value in issue.values.items()}
    text = _(f'quality_check.issue.{issue.code}')
    try:
        text = text.format(**values)
    except (KeyError, IndexError, ValueError):
        pass
    if issue.track:
        text = _('quality_check.in_translation').format(language=issue.track, issue=text)
    return text
