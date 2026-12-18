"""SubViewer as YouTube writes it (.sbv): read what YouTube Studio exports
and people edit, write what it takes.

A subtitle is a timing line, "0:00:00.599,0:00:04.160", its text, and a
blank line. There is no number, no styling, and no place on the screen.

Reading forgives:

- the bytes are decoded as SRT's are;
- subtitles are found by their timing lines, so a missing or extra blank
  line reads right; hours of any number of digits, a comma or none for
  the milliseconds' dot, fewer or more than three decimals, spaces
  around the comma between the times;
- SubViewer 2's "[br]" breaks a line, and a line of its style codes
  alone ("[SIZE]20") is left out;
- a subtitle that begins ">> NAME: ", as YouTube asks speakers to be
  written, has NAME as its speaker and the rest as its text, and so do
  the ones after it until the next ">>" (one with no name ends it, and
  stays in the text);
- formatting tags written into the text stay as Subtitld's;
- the subtitles come sorted by start.

Writing gives YouTube's own layout: times as "H:MM:SS.mmm", the plain
text (SBV has no formatting), no empty subtitles and no blank line inside
one, and, when asked, ">> NAME: " where a new speaker begins, as YouTube
recommends.

SubViewer 2 itself (.sub) is written as Subtitle Edit's SubViewer20 and
FFmpeg's subviewer reader have it: the [INFORMATION] header (the one the
file opened had, else an empty one), [SUBTITLE], then each subtitle's
times as "HH:MM:SS.cc,HH:MM:SS.cc" in hundredths and its plain text, its
lines joined by "[br]", a blank line after it.
"""

import re

from subtitld.modules import markup
from subtitld.modules.srt import decode

_STAMP = r'(\d+):(\d{1,2}):(\d{1,2})(?:[.,](\d+))?'
_TIMING = re.compile(r'^\s*' + _STAMP + r'\s*,\s*' + _STAMP + r'\s*$')
_STYLE_LINE = re.compile(r'^\s*(?:\[(?:COLF|SIZE|FONT|STYLE)\][^\[\]]*?,?\s*)+$', re.I)
_SPEAKER = re.compile(r'^>>\s*([^:<>]{1,40}?)\s*:\s+(\S.*)$', re.S)


def _seconds(hours, minutes, seconds, fraction):
    value = int(hours) * 3600 + int(minutes) * 60 + int(seconds)
    if fraction:
        value += int(fraction) / 10 ** len(fraction)
    return round(value, 3)


# Subtitle Edit's "Unknown 4" (.sub): SubViewer 2's blocks with a space
# after the comma between the times and no header, "|" between lines and
# SSA's {\i1} {\i0} for italics.
_SPACED_TIMING = re.compile(r'^\d\d:\d\d:\d\d\.\d+, \d\d:\d\d:\d\d\.\d+\s*$', re.M)
_SSA_CODE = re.compile(r'\{\\([ibu])([01]?)\}')


def bars_for_lines(text):
    """Whether `text` is SubViewer 2 written Subtitle Edit's "Unknown 4"
    way, whose "|" breaks a line: spaced times and no [INFORMATION]."""
    return '[INFORMATION]' not in text[:4096].upper() and bool(_SPACED_TIMING.search(text[:4096]))


def _ssa_codes(body):
    return _SSA_CODE.sub(lambda code: f'<{"/" if code.group(2) != "1" else ""}{code.group(1)}>', body)


def parse(text, bars=False):
    """The subtitles in SBV text: [{'start', 'end', 'text'[, 'speaker']}],
    by start. With `bars`, a "|" breaks a line and {\\i1} codes are tags
    (bars_for_lines)."""
    lines = text.split('\n')
    timings = [(index, match) for index, line in enumerate(lines) if (match := _TIMING.match(line))]
    segments = []
    for position, (index, match) in enumerate(timings):
        stop = timings[position + 1][0] if position + 1 < len(timings) else len(lines)
        # SubViewer 2's style codes ("[COLF]&HFFFFFF,[SIZE]12") on a line
        # of their own are its look, not its text.
        body = '\n'.join(line.strip() for line in lines[index + 1:stop]
                         if not _STYLE_LINE.match(line)).replace('[br]', '\n')
        if bars:
            body = _ssa_codes(body.replace('|', '\n'))
        body = '\n'.join(line.strip() for line in body.split('\n') if line.strip())
        if not markup.plain(body).strip():
            continue
        start = _seconds(*match.groups()[0:4])
        segment = {'start': start, 'end': max(start, _seconds(*match.groups()[4:8])), 'text': body}
        said = _SPEAKER.match(body)
        if said and len(said.group(1).split()) <= 4:
            segment['speaker'], segment['text'] = said.group(1).strip(), said.group(2).strip()
        elif body.startswith('>>'):
            segment['speaker'] = None           # a new speaker, not named
        segments.append(segment)
    segments.sort(key=lambda segment: segment['start'])
    # ">>" marks a change of speaker: until the next one, the same speaks.
    speaker = None
    for segment in segments:
        if 'speaker' in segment:
            speaker = segment.pop('speaker')
        if speaker:
            segment['speaker'] = speaker
    return segments


def read(path):
    """The subtitles in the SBV file at `path`."""
    with open(path, 'rb') as sbv_file:
        return parse(decode(sbv_file.read()))


def format_time(seconds):
    """SBV time for `seconds`: "H:MM:SS.mmm", to the nearest millisecond."""
    total = max(0, int(round(float(seconds) * 1000)))
    hours, rest = divmod(total, 3600000)
    minutes, rest = divmod(rest, 60000)
    secs, millis = divmod(rest, 1000)
    return f'{hours}:{minutes:02d}:{secs:02d}.{millis:03d}'


def write(segments, speakers=False):
    """SBV text for `segments`; with `speakers`, ">> NAME: " where a new
    speaker begins."""
    blocks = []
    previous = ''
    for segment in sorted(segments, key=lambda s: (float(s.get('start', 0)), float(s.get('end', 0)))):
        text = markup.plain(str(segment.get('text') or '').replace('\r\n', '\n').replace('\r', '\n'))
        lines = [line.strip() for line in text.split('\n') if line.strip()]
        if not lines:
            continue
        speaker = str(segment.get('speaker') or '').strip()
        if speakers and speaker and speaker != previous:
            lines[0] = f'>> {speaker}: {lines[0]}'
        previous = speaker
        start = float(segment.get('start', 0))
        end = max(start, float(segment.get('end', start)))
        blocks.append(f'{format_time(start)},{format_time(end)}\n' + '\n'.join(lines))
    return '\n\n'.join(blocks) + '\n' if blocks else ''


_SUBVIEWER2_HEADER = ('[INFORMATION]\n[TITLE]\n[AUTHOR]\n[SOURCE]\n[PRG]\n[FILEPATH]\n[DELAY]0\n[CD TRACK]0\n'
                      '[COMMENT]\n[END INFORMATION]\n[SUBTITLE]\n')


def subviewer2_header(text):
    """The header a SubViewer 2 file has before its first subtitle (the
    [INFORMATION] block, [SUBTITLE] and its style line), or ''."""
    lines = text.split('\n')
    first = next((index for index, line in enumerate(lines) if _TIMING.match(line)), len(lines))
    head = '\n'.join(line.rstrip() for line in lines[:first]).strip('\n\ufeff ')
    return head + '\n' if '[INFORMATION]' in head.upper() else ''


def subviewer2_time(seconds):
    """SubViewer 2's time for `seconds`: "HH:MM:SS.cc", to the hundredth."""
    total = max(0, int(round(float(seconds) * 100)))
    hours, rest = divmod(total, 360000)
    minutes, rest = divmod(rest, 6000)
    secs, cents = divmod(rest, 100)
    return f'{hours:02d}:{minutes:02d}:{secs:02d}.{cents:02d}'


def write_subviewer2(segments, header=''):
    """SubViewer 2 text for `segments`, under `header` (a file's own, from
    `subviewer2_header`) or an empty one."""
    blocks = []
    for segment in sorted(segments, key=lambda s: (float(s.get('start', 0)), float(s.get('end', 0)))):
        text = markup.plain(str(segment.get('text') or '').replace('\r\n', '\n').replace('\r', '\n'))
        lines = [line.strip() for line in text.split('\n') if line.strip()]
        if not lines:
            continue
        start = float(segment.get('start', 0))
        end = max(start, float(segment.get('end', start)))
        blocks.append(f'{subviewer2_time(start)},{subviewer2_time(end)}\n' + '[br]'.join(lines) + '\n')
    return (header or _SUBVIEWER2_HEADER) + '\n'.join(blocks)


def save_subviewer2(path, segments, header='', encoding='utf-8', line_end='\n'):
    """Write `segments` to `path` as SubViewer 2."""
    with open(path, 'w', encoding=encoding, errors='replace', newline='') as sub_file:
        sub_file.write(write_subviewer2(segments, header).replace('\n', line_end))


def save(path, segments, speakers=False):
    """Write `segments` to `path` as SBV, in UTF-8."""
    with open(path, 'w', encoding='utf-8', newline='\n') as sbv_file:
        sbv_file.write(write(segments, speakers))
