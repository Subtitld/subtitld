"""Module to check subtitles quality

"""

from subtitld.modules import cue_kinds
from subtitld.modules import markup
from subtitld.modules import session
from subtitld.modules import spelling
from subtitld.modules.segment import text_of


def check_subtitle(subtitle=[]):
    """Function to check individual subtitle"""
    approved = True
    reasons = []
    issues = []

    settings =  session.CONFIG.get('quality_check', {})

    # Marks and titles are not read as subtitles are (modules.cue_kinds).
    if subtitle and cue_kinds.kind_of(subtitle) != cue_kinds.SUBTITLE:
        return approved, reasons, issues

    if subtitle and (subtitle['end'] - subtitle['start']):
        # Counted as the text reads: formatting tags are not characters.
        text = markup.plain(text_of(subtitle))
        if len(text.replace('\n', '')) / (subtitle['end'] - subtitle['start']) > settings.get('reading_speed_cps', 21):
            approved = False
            reasons.append('Reading speed: {ars} characters per second. It should be {rs} per second.'.format(rs=settings.get('reading_speed_cps', 21), ars=round(len(text.replace('\n', '')) / (subtitle['end'] - subtitle['start']), 2)))
            issues.append('cps')
        if len(text.replace('\n', '').split(' ')) / ((subtitle['end'] - subtitle['start']) / 60) > settings.get('reading_speed_wpm', 140):
            approved = False
            reasons.append('Reading speed: {ars} words per minute. It should be {rs} per minute.'.format(rs=settings.get('reading_speed_wpm', 140), ars=round(len(text.replace('\n', '').split(' ')) / ((subtitle['end'] - subtitle['start']) / 60))))
            issues.append('wpm')
        if (subtitle['end'] - subtitle['start']) < settings.get('minimum_duration', .7):
            approved = False
            reasons.append('The duration of this subtitle, {ad}, is less than the minimum of {d}.'.format(d=settings.get('minimum_duration', .7), ad=round((subtitle['end'] - subtitle['start']), 2)))
            issues.append('duration')
        if (subtitle['end'] - subtitle['start']) > settings.get('maximum_duration', 7):
            approved = False
            reasons.append('The duration of this subtitle, {ad}, is more than the maximum of {d}.'.format(d=settings.get('maximum_duration', 7), ad=round((subtitle['end'] - subtitle['start']), 2)))
            issues.append('duration')
        if len(text.split('\n')) > settings.get('maximum_lines', 2):
            approved = False
            reasons.append('There are {al} lines, more than the maximum of {l}.'.format(l=settings.get('maximum_lines', 2), al=round(len(text.split('\n')), 2)))
            issues.append('number_of_lines')
        for line in text.split('\n'):
            if len(line) > settings.get('maximum_characters_per_line', 42):
                approved = False
                reasons.append('There are more than {c} characters per line ({ac}).'.format(c=settings.get('maximum_characters_per_line', 42), ac=len(line)))
                issues.append('cpl')
                break
        if len(text.split('\n')) > 1:
            if settings.get('prefer_compact', False):
                if len(text.replace('\n', '')) < settings.get('maximum_characters_per_line', 42):
                    approved = False
                    reasons.append('The lines should be joined as there are less than {c} characters in total.'.format(c=settings.get('maximum_characters_per_line', 42)))
            if settings.get('balance_ratio_enabled', False):
                if len(min(text.split('\n'), key=len)) < len(max(text.split('\n'), key=len))*(settings.get('balance_ratio', 50)/100):
                    approved = False
                    reasons.append('The shortest line length is less than {p}% the largest.'.format(p=settings.get('balance_ratio', 50)))
        # Only what is known already: this runs while the timeline is
        # painted. The rest is looked up meanwhile (modules.spelling).
        if settings.get('spelling', True):
            unknown = list(dict.fromkeys(found[2] for found in spelling.misspelled(spelling.subtitle_language(), text, urgent=False)))
            if unknown:
                approved = False
                reasons.append('Spelling: {w} not in the dictionary.'.format(w=', '.join(unknown)))
                issues.append('spelling')

    return approved, reasons, issues
