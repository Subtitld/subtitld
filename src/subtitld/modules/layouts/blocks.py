"""Batch B: layouts of numbered blocks under a header, a timecode line (in
one of many notations: feet and frames, frames after a dot, spaced digits)
and the text under it; and the named text exports of the caption and
titling tools (DigiBeta, ELR, Titra, TMPGEnc, UTX, Belle Nuit...).

Subtitle Edit reads (and mostly writes) each of these; its class is in
each layout's `se_class`. The times come in a handful of notations, read
and written by the helpers below:

- a clock with frames, "HH:MM:SS:FF" (the separators vary: ".", " ");
- 35 mm film's feet and frames, sixteen frames a foot ("12.04", "12,06"
  when the frames are counted in 24ths of a foot);
- a count of frames, of hundredths or of milliseconds;
- seconds and frames ("3723+01", "3723.01").

Frames are at the rate the file is opened or saved at (25 when nobody
says), as Subtitle Edit counts them; a frame field past the second's last
frame is read as the second's end, as Subtitle Edit does.

Where a layout says only when a subtitle begins, each ends when the next
begins (less a gap the tools leave), the last after a time to read it.
"""
import html
import re

from subtitld.modules import markup
from subtitld.modules.layouts import Layout, common, register

# Subtitle Edit's defaults for the layouts with no end times: the gap left
# before the next subtitle, the longest and shortest a subtitle shows for.
_GAP = 0.024
_LONGEST = 8.0
_SHORTEST = 1.0


# ------------------------------------------------------------------ times

def _frames_clock(hours, minutes, seconds, frames, fps):
    """Seconds of a clock whose last field is frames."""
    return common.rounded(int(hours) * 3600 + int(minutes) * 60 + int(seconds) + min(int(frames) / fps, 0.999))


def _hmsf(seconds, fps, separator=':', frame_separator=':', hour_digits=2):
    """`seconds` as "HH:MM:SS:FF" (or with other separators)."""
    return common.clock(seconds, separator=separator, fraction='ff', fps=fps, hour_digits=hour_digits,
                        fraction_separator=frame_separator)


def _parse_hmsf(text, fps):
    """Seconds of "HH:MM:SS:FF", "HH:MM:SS.FF", "HH MM SS FF"."""
    fields = [field for field in re.split(r'[:;.,\s]+', text.strip()) if field]
    if len(fields) != 4:
        raise ValueError(f'not a time: {text!r}')
    return _frames_clock(*fields, fps)


def _seconds_frames(seconds, fps):
    """(whole seconds, frames) of `seconds`, the frames carried into the
    seconds at the second's end."""
    return divmod(common.to_frames(seconds, fps), int(round(fps)))


def _duration_ssff(segment, fps):
    """A subtitle's length as "SS:FF", the seconds within the minute."""
    _hours, _minutes, secs, frames = common.split(max(0.0, float(segment['end']) - float(segment['start'])), fps)
    return f'{secs:02d}:{frames:02d}'


def _feet(seconds, fps, per_foot=16):
    """(feet, frames into the foot) of `seconds` on 35 mm film."""
    return divmod(common.to_frames(seconds, fps), per_foot)


def _optimal(text):
    """How long a subtitle of `text` shows when the file does not say:
    Subtitle Edit's reading time, 15 characters a second, a little longer
    for short ones, from one to eight seconds."""
    duration = len(markup.plain(text or '').replace('\n', '')) / 15.0
    if duration < 1.4:
        duration *= 1.2
    elif duration < 1.68:
        duration = 1.68
    elif duration > 2.9:
        duration = max(2.9, duration * 0.96)
    return min(max(duration, _SHORTEST), _LONGEST)


def _ends_from_starts(segments, gap=_GAP, longest=_LONGEST):
    """End each subtitle that has none when the next begins, less `gap`
    (the last after its reading time); never longer than `longest`."""
    for index, segment in enumerate(segments):
        if segment.get('end') is not None:
            continue
        end = segment['start'] + _optimal(segment['text'])
        if index + 1 < len(segments):
            end = segments[index + 1]['start'] - gap
        segment['end'] = common.rounded(max(segment['start'], min(end, segment['start'] + longest)))
    return segments


# ------------------------------------------------------------------- text

def _styled_lines(segment):
    """A subtitle's lines, each a list of (text, italic, bold, underline),
    the empty lines gone."""
    _lead, rest = markup.split_lead(str(segment.get('text') or ''))
    lines = [[]]
    for run, style in markup.without_readings(markup.spans(rest)):
        for index, part in enumerate(run.replace('\r\n', '\n').replace('\r', '\n').split('\n')):
            if index:
                lines.append([])
            if part:
                lines[-1].append((part, bool(style.italic), bool(style.bold), bool(style.underline)))
    out = []
    for line in lines:
        # The spaces at a line's ends go, as the plain lines lose theirs.
        while line and not line[0][0].strip():
            line.pop(0)
        while line and not line[-1][0].strip():
            line.pop()
        if line:
            line[0] = (line[0][0].lstrip(),) + line[0][1:]
            line[-1] = (line[-1][0].rstrip(),) + line[-1][1:]
            out.append(line)
    return out


def _tagged_lines(segment, tags='ibu'):
    """A subtitle's lines with its italics, bold and underline as <i>, <b>
    and <u> tags (the ones in `tags`), opened and closed on each line."""
    out = []
    for line in _styled_lines(segment):
        text = ''
        for run, italic, bold, underline in line:
            names = [name for name, on in (('i', italic), ('b', bold), ('u', underline)) if on and name in tags]
            text += ''.join(f'<{name}>' for name in names) + run + ''.join(f'</{name}>' for name in reversed(names))
        for name in 'ibu':
            text = text.replace(f'</{name}><{name}>', '')
        out.append(text)
    return out


def _tagged(segment, separator='\n', tags='ibu'):
    return separator.join(_tagged_lines(segment, tags))


def _plain(segment, separator='\n'):
    return separator.join(common.lines(segment))


def _keypad(segment):
    return markup.alignment(str(segment.get('text') or ''))


def _from_html(lines):
    """Subtitld's text of lines that carry <i>, <b>, <u> as tags."""
    return common.html_text('\n'.join(line.strip() for line in lines))


def _at(keypad, text):
    """`text` placed at `keypad` (8 top, 5 middle; 2, the bottom, says
    nothing)."""
    return f'{{\\an{keypad}}}{text}' if text and keypad and keypad != 2 else text


def _toggled(line, mark, tag='i'):
    """`line` with each `mark` turning `tag` on and off; one left open is
    closed at the line's end."""
    out, on = '', False
    for index, part in enumerate(line.split(mark)):
        if index:
            out += f'</{tag}>' if on else f'<{tag}>'
            on = not on
        out += part
    return out + (f'</{tag}>' if on else '')


def _needs(segments):
    if not segments:
        raise ValueError('no subtitles')
    return segments


def _count(pattern, lines):
    return sum(1 for line in lines if pattern.match(line))


def _all_lines(pattern, text, strip=True):
    """True when every line that is not blank matches `pattern`."""
    found = [line.strip() if strip else line for line in text.split('\n') if line.strip()]
    return bool(found) and all(pattern.match(line) for line in found)


def _first_line(text):
    return next((line.strip() for line in text.split('\n') if line.strip()), '')


def _encode_table(pairs):
    """(one-letter codes, two-letter codes) of a Yugoslav 7-bit table: the
    letters it has no room for written as ASCII it gives up."""
    one = {value: code for code, value in pairs if len(value) == 1}
    two = {value: code for code, value in pairs if len(value) == 2}
    return one, two


def _encode(text, table):
    one, two = table
    out, index = [], 0
    while index < len(text):
        pair = text[index:index + 2]
        if pair in two:
            out.append(two[pair])
            index += 2
            continue
        out.append(one.get(text[index], text[index]))
        index += 1
    return ''.join(out)


def _decode(text, pairs):
    table = dict(pairs)
    return ''.join(table.get(character, character) for character in text)


# ---------------------------------------------------------------- DigiBeta
# "00 00 01 00<tab>00 00 03 13<tab>Hello world.<tab>Second line": the
# clocks in spaced digits, the lines tab-parted, a subtitle a line.

_DIGIBETA = re.compile(r'^(\d\d) (\d\d) (\d\d) (\d\d)\t(\d\d) (\d\d) (\d\d) (\d\d)\t(.*)$')


def _sniff_digibeta(text, _extension):
    return _all_lines(_DIGIBETA, text, strip=False)


def _read_digibeta(text, fps):
    segments = []
    for line in text.split('\n'):
        match = _DIGIBETA.match(line)
        if match:
            segments.append({'start': _frames_clock(*match.groups()[0:4], fps),
                             'end': _frames_clock(*match.groups()[4:8], fps),
                             'text': _from_html(match.group(9).strip().split('\t'))})
    return _needs(segments)


def _write_digibeta(segments, fps):
    def time(seconds):
        return _hmsf(seconds, fps, ' ', ' ')
    return '\n'.join(f'{time(segment["start"])}\t{time(segment["end"])}\t{_tagged(segment, chr(9))}'
                     for segment in segments)


register(Layout(
    id='DIGIBETA', name='DigiBeta (spaced-digit times, tab-parted lines)', extensions=('txt',),
    sniff=_sniff_digibeta, read=_read_digibeta, write=_write_digibeta,
    se_class=('DigiBeta',), family='blocks', stage='first', frames=True))


# ---------------------------------------------------------------- ELR print
# ELR Studio's printout: "1 - 0 00:00:01:00 00:00:03:13 02:13" (number,
# a zero, start, end and the length in seconds and frames), the text under.

_ELR = re.compile(r'^\d+ - \d (\d\d:\d\d:\d\d:\d\d) (\d\d:\d\d:\d\d:\d\d) \d\d:\d\d$')


def _sniff_elr(text, _extension):
    return bool(_ELR.match(_first_line(text))) and '#PE2' not in text


def _read_elr(text, fps):
    blocks = []
    for line in text.split('\n'):
        match = _ELR.match(line.strip())
        if match:
            blocks.append((_parse_hmsf(match.group(1), fps), _parse_hmsf(match.group(2), fps), []))
        elif blocks:
            blocks[-1][2].append(line)
    return _needs([{'start': start, 'end': end, 'text': _from_html(lines)} for start, end, lines in blocks])


def _write_elr(segments, fps):
    return '\n'.join(f'{number} - 0 {_hmsf(segment["start"], fps)} {_hmsf(segment["end"], fps)} '
                     f'{_duration_ssff(segment, fps)}\n{_tagged(segment)}'
                     for number, segment in enumerate(segments, 1))


register(Layout(
    id='ELRPRINT', name='ELR Studio print', extensions=('txt',),
    sniff=_sniff_elr, read=_read_elr, write=_write_elr,
    se_class=('ElrPrint',), family='blocks', stage='first', frames=True))


# ------------------------------------------------------- feet and frames
# Two layouts of a number with a dot, the start and the end on their own
# lines, then the text:
# - Footage: "   01,14", feet and the frames into the foot counted in 24ths
#   of a foot; a "#" before an italic line;
# - Subtitle Edit's Unknown 31: "1.09", feet and frames, sixteen a foot.

_NUMBER_DOT = re.compile(r'^\d+\.$')
_FOOTAGE_TIME = re.compile(r'^\s*(\d+),(\d\d)$')
_FEET_TIME = re.compile(r'^(\d+)\.(\d\d)$')


def _footage_seconds(feet, twenty_fourths, fps):
    return common.rounded((16 * int(feet) + int(twenty_fourths) * 16.0 / 24.0) / fps)


def _footage_text(seconds, fps):
    feet, frames = _feet(seconds, fps)
    return f'{feet:02d},{int(round(frames / 16.0 * 24.0)):02d}'.rjust(8)


def _feet_seconds(feet, frames, fps):
    return common.from_frames(16 * int(feet) + int(frames), fps)


def _feet_text(seconds, fps):
    feet, frames = _feet(seconds, fps)
    return f'{feet}.{frames:02d}'


def _numbered_blocks(text, time_pattern, to_seconds, fps, hash_italic=False):
    """The subtitles of "N." blocks: the number, two time lines, the text."""
    blocks, current, expecting = [], None, None
    for line in text.split('\n'):
        if _NUMBER_DOT.match(line):
            current = {'start': None, 'end': None, 'lines': []}
            blocks.append(current)
            expecting = 'start'
            continue
        match = time_pattern.match(line)
        if current is not None and expecting in ('start', 'end') and match:
            current[expecting] = to_seconds(*match.groups(), fps)
            expecting = 'end' if expecting == 'start' else 'text'
        elif current is not None and expecting == 'text' and line.strip():
            line = line.strip()
            if hash_italic and line.startswith('#'):
                line = f'<i>{line[1:]}</i>'
            current['lines'].append(line)
    return _needs([{'start': block['start'], 'end': block['end'], 'text': _from_html(block['lines'])}
                   for block in blocks if block['end'] is not None and block['lines']])


def _sniff_numbered_blocks(text, time_pattern):
    lines = text.split('\n')
    numbers = blocks = 0
    for index, line in enumerate(lines):
        if _NUMBER_DOT.match(line):
            numbers += 1
            if index + 2 < len(lines) and time_pattern.match(lines[index + 1]) and time_pattern.match(lines[index + 2]):
                blocks += 1
    return blocks > 0 and blocks >= numbers - 1


def _sniff_footage(text, _extension):
    return _sniff_numbered_blocks(text, _FOOTAGE_TIME)


def _read_footage(text, fps):
    return _numbered_blocks(text, _FOOTAGE_TIME, _footage_seconds, fps, hash_italic=True)


def _write_footage(segments, fps):
    blocks = []
    for number, segment in enumerate(segments, 1):
        lines = common.lines(segment)
        if common.italic(segment):
            # A "#" makes its line italic.
            lines = ['#' + line for line in lines]
        blocks.append(f'{number}.\n{_footage_text(segment["start"], fps)}\n{_footage_text(segment["end"], fps)}\n'
                      + '\n'.join(lines))
    return '\n\n'.join(blocks)


register(Layout(
    id='FOOTAGE', name='Footage (film feet and 24ths of a foot)', extensions=('txt',),
    sniff=_sniff_footage, read=_read_footage, write=_write_footage,
    se_class=('Footage',), family='blocks', stage='last', frames=True))


def _sniff_feet(text, _extension):
    return _sniff_numbered_blocks(text, _FEET_TIME)


def _read_feet(text, fps):
    return _numbered_blocks(text, _FEET_TIME, _feet_seconds, fps)


def _write_feet(segments, fps):
    return '\n\n'.join(f'{number}.\n{_feet_text(segment["start"], fps)}\n{_feet_text(segment["end"], fps)}\n'
                       f'{_tagged(segment)}' for number, segment in enumerate(segments, 1))


register(Layout(
    id='FEETFRAMES', name='Numbered blocks in film feet and frames ("12.04", 16 frames a foot)',
    extensions=('txt',), sniff=_sniff_feet, read=_read_feet, write=_write_feet,
    se_class=('UnknownSubtitle31',), family='blocks', stage='last', frames=True))


# --------------------------------------------------------- feet at 24 fps
# Subtitle Edit's Unknown 41: the start in feet and frames ("1.12"), the
# text, the end with a slash after it ("5.6/"); always film, 24 frames a
# second.

_FEET24_START = re.compile(r'^(\d+)\.(\d\d?)$')
_FEET24_END = re.compile(r'^(\d+)\.(\d\d?)/$')
_FILM_FPS = 24.0


def _sniff_feet24(text, _extension):
    lines = [line.rstrip() for line in text.split('\n')]
    ends = _count(_FEET24_END, lines)
    return ends > 0 and _count(_FEET24_START, lines) >= ends and bool(_FEET24_START.match(_first_line(text)))


def _read_feet24(text, _fps):
    segments, current = [], None
    for line in text.split('\n'):
        line = line.rstrip()
        if current is None:
            match = _FEET24_START.match(line)
            if match:
                current = {'start': _feet_seconds(*match.groups(), _FILM_FPS), 'lines': []}
            continue
        match = _FEET24_END.match(line)
        if match and current['lines']:
            segments.append({'start': current['start'], 'end': _feet_seconds(*match.groups(), _FILM_FPS),
                             'text': _from_html(current['lines'])})
            current = None
        else:
            current['lines'].append(line)
    return _needs(segments)


def _write_feet24(segments, _fps):
    def time(seconds):
        feet, frames = _feet(seconds, _FILM_FPS)
        return f'{feet}.{frames}'
    return '\n\n'.join(f'{time(segment["start"])}\n{_tagged(segment)}\n{time(segment["end"])}/'
                       for segment in segments)


register(Layout(
    id='FEETFILM', name='Film feet and frames at 24 fps, the end after the text ("5.6/")',
    extensions=('txt',), sniff=_sniff_feet24, read=_read_feet24, write=_write_feet24,
    se_class=('UnknownSubtitle41',), family='blocks', stage='last'))


# --------------------------------------------------------------------- UTX
# The text, then "#0:00:01.00,0:00:03.13" (frames after the dot) or
# "#25,88" (frame counts) under it, a blank line between subtitles.

_UTX = re.compile(r'^#(\d\d?):(\d\d):(\d\d)\.(\d\d),(\d+):(\d\d):(\d\d)\.(\d\d)$')
_UTX_FRAMES = re.compile(r'^#(\d+),(\d+)$')


def _text_then_time(text, pattern, times):
    segments, lines = [], []
    for line in text.split('\n'):
        line = line.strip()
        match = pattern.match(line)
        if match:
            start, end = times(match.groups())
            segments.append({'start': start, 'end': end, 'text': _from_html(lines)})
            lines = []
        elif line:
            lines.append(line)
        else:
            lines = []
    return _needs(segments)


def _sniff_hash_times(text, pattern):
    lines = [line.strip() for line in text.split('\n')]
    found = _count(pattern, lines)
    return found > 0 and found == sum(1 for line in lines if line.startswith('#'))


def _sniff_utx(text, _extension):
    return _sniff_hash_times(text, _UTX)


def _read_utx(text, fps):
    return _text_then_time(text, _UTX, lambda g: (_frames_clock(*g[0:4], fps), _frames_clock(*g[4:8], fps)))


def _write_utx(segments, fps):
    def time(seconds):
        return _hmsf(seconds, fps, ':', '.', hour_digits=1)
    return '\n\n'.join(f'{_tagged(segment)}\n#{time(segment["start"])},{time(segment["end"])}'
                       for segment in segments)


register(Layout(
    id='UTX', name='UTX', extensions=('utx',),
    sniff=_sniff_utx, read=_read_utx, write=_write_utx,
    se_class=('Utx',), family='blocks', stage='first', frames=True))


def _sniff_utx_frames(text, _extension):
    return _sniff_hash_times(text, _UTX_FRAMES)


def _read_utx_frames(text, fps):
    return _text_then_time(text, _UTX_FRAMES, lambda g: (common.from_frames(g[0], fps), common.from_frames(g[1], fps)))


def _write_utx_frames(segments, fps):
    return '\n\n'.join(f'{_tagged(segment)}\n#{common.to_frames(segment["start"], fps)},'
                       f'{common.to_frames(segment["end"], fps)}' for segment in segments)


register(Layout(
    id='UTXFRAMES', name='UTX (frames)', extensions=('utx',),
    sniff=_sniff_utx_frames, read=_read_utx_frames, write=_write_utx_frames,
    se_class=('UtxFrames',), family='blocks', stage='first', frames=True))


# --------------------------------------------------------- labelled fields
# Subtitle Edit's Unknown 2: "Subtitle number: 1", "Start time (or
# frames): 00:00:01,000:0000000000", "End time (or frames): ...",
# "Subtitle text: Hello|second line".

_LABELLED_TIME = re.compile(r'^(\d+):(\d+):(\d+)[,:](\d+)')


def _sniff_labelled(text, _extension):
    return _first_line(text).startswith('Subtitle number: ') and 'Start time (or frames): ' in text \
        and 'Subtitle text: ' in text


def _labelled_time(value):
    match = _LABELLED_TIME.match(value.strip())
    if not match:
        raise ValueError(f'not a time: {value!r}')
    hours, minutes, seconds, millis = (int(field) for field in match.groups())
    return common.rounded(hours * 3600 + minutes * 60 + seconds + millis / 1000)


def _read_labelled(text, _fps):
    segments, current = [], {}
    for line in text.split('\n'):
        if line.startswith('Subtitle number: '):
            current = {}
        elif line.startswith('Start time (or frames): '):
            current['start'] = _labelled_time(line[len('Start time (or frames): '):])
        elif line.startswith('End time (or frames): '):
            current['end'] = _labelled_time(line[len('End time (or frames): '):])
        elif line.startswith('Subtitle text: ') and 'start' in current and 'end' in current:
            segments.append({'start': current['start'], 'end': current['end'],
                             'text': _from_html(line[len('Subtitle text: '):].strip().split('|'))})
            current = {}
    return _needs(segments)


def _write_labelled(segments, _fps):
    def time(seconds):
        return common.clock(seconds, fraction='ms') + ':0000000000'
    return '\n'.join(f'Subtitle number: {number}\r\nStart time (or frames): {time(segment["start"])}\r\n'
                     f'End time (or frames): {time(segment["end"])}\r\nSubtitle text: {_tagged(segment, "|")}\r\n'
                     for number, segment in enumerate(segments, 1)).strip()


register(Layout(
    id='LABELLEDFIELDS', name='Labelled fields ("Subtitle number:", "Start time (or frames):")',
    extensions=('txt',), sniff=_sniff_labelled, read=_read_labelled, write=_write_labelled,
    se_class=('UnknownSubtitle2',), family='blocks', stage='first'))


# ----------------------------------------------------------- hundredths
# Subtitle Edit's Unknown 6 (.titl, a Serbian titler's): a header, then
# each subtitle as " 100          352 " (hundredths of a second), a line
# "1    0    0    0    0    0" and two text lines.

_TITL_TIMES = re.compile(r'^(\d+)\s+(\d+)$')
_TITL_MARK = re.compile(r'^\d\s+\d\s+\d\s+\d\s+\d\s+\d$')


def _sniff_titl(text, _extension):
    lines = [line.strip() for line in text.split('\n')]
    return any(_TITL_TIMES.match(line) and index + 1 < len(lines) and _TITL_MARK.match(lines[index + 1])
               for index, line in enumerate(lines))


def _read_titl(text, _fps):
    blocks, expecting = [], None
    for line in text.split('\n'):
        line = line.strip()
        times = _TITL_TIMES.match(line) if len(line) > 2 else None
        if times:
            blocks.append((int(times.group(1)) / 100, int(times.group(2)) / 100, []))
            expecting = 'mark'
        elif len(line) > 2 and _TITL_MARK.match(line):
            expecting = 'text'
        elif expecting == 'text' and line and blocks:
            blocks[-1][2].append(line)
    return _needs([{'start': start, 'end': end, 'text': _from_html(lines)} for start, end, lines in blocks if lines])


def _two_lines(lines):
    """The first line and the rest as one: the layouts with room for two."""
    return (lines[0] if lines else '', ' '.join(lines[1:]))


def _write_titl(segments, _fps):
    out = [f' {len(segments)}           4             1234 ', 'NORMAL', '00:00:00.00', '', 'SRPSKI', '',
           '00:00:00.00', '26.11.2008  18:54:15']
    for segment in segments:
        first, second = _two_lines(_tagged_lines(segment))
        out += [f' {int(round(segment["start"] * 100))}          {int(round(segment["end"] * 100))} ',
                '1    0    0    0    0    0', first, second]
    return '\n'.join(out).strip()


register(Layout(
    id='TITL', name='Titler list in hundredths of a second (.titl)', extensions=('titl',),
    sniff=_sniff_titl, read=_read_titl, write=_write_titl,
    se_class=('UnknownSubtitle6',), family='blocks', stage='first'))


# ------------------------------------------------------------ the .C list
# Subtitle Edit's Unknown 20: columns, two rows a subtitle: "     <start>
# 0001            <first line>", "     <end>     001-01          <second
# line>" (a counter of reels of seven), a blank row between.

_C_START = re.compile(r'^     (\d\d:\d\d:\d\d:\d\d)     \d\d\d\d(?:            (.*))?$')
_C_END = re.compile(r'^     (\d\d:\d\d:\d\d:\d\d)     \d\d\d-\d\d          (.*)$')


def _sniff_c(text, _extension):
    lines = [line.rstrip() for line in text.split('\n')]
    return _count(_C_START, lines) > 0 and _count(_C_END, lines) > 0


def _read_c(text, fps):
    segments, current = [], None
    for line in text.split('\n'):
        line = line.rstrip()
        start, end = _C_START.match(line), _C_END.match(line)
        if start:
            current = {'start': _parse_hmsf(start.group(1), fps), 'end': None,
                       'lines': [start.group(2).strip()] if (start.group(2) or '').strip() else []}
            segments.append(current)
        elif end and current is not None:
            current['end'] = _parse_hmsf(end.group(1), fps)
            if end.group(2).strip():
                current['lines'].append(end.group(2).strip())
            current = None
    return _needs([{'start': s['start'], 'end': s['end'] if s['end'] is not None else s['start'],
                    'text': _from_html(s['lines'])} for s in segments])


def _write_c(segments, fps):
    out = []
    for index, segment in enumerate(segments):
        lines = _tagged_lines(segment)
        first, second = ('', lines[0] if lines else '') if len(lines) < 2 else _two_lines(lines)
        out.append(f'     {_hmsf(segment["start"], fps)}     {index + 1:04d}            {first}\n'
                   f'     {_hmsf(segment["end"], fps)}     {index // 7 + 1:03d}-{index % 7 + 1:02d}          {second}\n')
    return '\n'.join(out) + ('\n' if out else '')


register(Layout(
    id='CLIST', name='Two-row column list (.C)', extensions=('c',),
    sniff=_sniff_c, read=_read_c, write=_write_c,
    se_class=('UnknownSubtitle20',), family='blocks', stage='first', frames=True))


# ------------------------------------------------- number, colon, two times
# Three layouts of "1:  00:00:01.00  00:00:03.13" (frames after the dot):
# - Subtitle Edit's Unknown 26: a title and a block of dates and times
#   ("**:**:**.**") over it, the text under each time line;
# - Unknown 62: the length of the text after the times, "[12]";
# - Unknown 32 and 81: a subtitler's script, its header ("STTRIO",
#   "#: Italics Text", "@+: reposition top"), the time lines indented
#   (Unknown 81 adds the length and the character count), the text
#   indented, "#" around italics, "@+" moving a subtitle to the top and
#   "@|" to the middle.

_DOTFF = r'(\d\d:\d\d:\d\d\.\d\d)'
_COLON_TIMES = re.compile(rf'^\d+:  {_DOTFF}  {_DOTFF}\**$')
_COUNTED_TIMES = re.compile(rf'^\d+:\s+{_DOTFF}\s+{_DOTFF}\s+\[\d+\]$')
_SCRIPT_TIMES = re.compile(rf'^\d+:\s+{_DOTFF}  {_DOTFF}$')
_SCRIPT81_TIMES = re.compile(rf'^\d+a?:\s+\**{_DOTFF}\s+{_DOTFF}\**\s+\d\d\.\d\d\s+\d+$')
_TITLE_HEADER = ['1ab', '10/01/2012', '10/01/2012', '01:00:22.09', '01:00:30.09', '**:**:**.**', '**:**:**.**',
                 '01:00:51.09', '01:00:55.22', '01:01:10.09', '**:**:**.**', '**:**:**.**', '01:13:23.09']


def _time_line_blocks(text, match_of, fps, keep_blank=False):
    """[(start, end, lines)] of a layout of a time line over the text."""
    blocks = []
    for line in text.split('\n'):
        match = match_of(line)
        if match:
            blocks.append((_parse_hmsf(match.group(1), fps), _parse_hmsf(match.group(2), fps), []))
        elif blocks and (line.strip() or keep_blank):
            blocks[-1][2].append(line)
    return blocks


def _sniff_colon_times(text, _extension):
    lines = [line.rstrip() for line in text.split('\n')]
    return _count(_COLON_TIMES, lines) > 0


def _read_colon_times(text, fps):
    blocks = _time_line_blocks(text, lambda line: _COLON_TIMES.match(line.rstrip()), fps)
    return _needs([{'start': start, 'end': end, 'text': _from_html(lines)} for start, end, lines in blocks if lines])


def _write_colon_times(segments, fps):
    def time(seconds):
        return _hmsf(seconds, fps, ':', '.')
    # The title Subtitle Edit puts first, and the dates and reel times it
    # copies under it.
    out = ['Untitled\n' + '\n'.join(_TITLE_HEADER) + '\n\n']
    for number, segment in enumerate(segments, 1):
        out.append(f'{number}:  {time(segment["start"])}  {time(segment["end"])}\r\n{_plain(segment)}\r\n\n')
    return ''.join(out)


register(Layout(
    id='COLONTIMES', name='Numbered time lines under a reel header ("1:  00:00:01.00  00:00:03.13")',
    extensions=('txt',), sniff=_sniff_colon_times, read=_read_colon_times, write=_write_colon_times,
    se_class=('UnknownSubtitle26',), family='blocks', stage='last', frames=True))


def _sniff_counted(text, _extension):
    lines = [line.strip().replace('*', '') for line in text.split('\n')]
    return _count(_COUNTED_TIMES, lines) > 0


def _read_counted(text, fps):
    blocks = []
    for line in text.split('\n'):
        match = _COUNTED_TIMES.match(line.strip().replace('*', ''))
        if match:
            blocks.append([_parse_hmsf(match.group(1), fps), _parse_hmsf(match.group(2), fps), []])
        elif not line.strip():
            if blocks:
                blocks[-1].append('closed')
        elif blocks and len(blocks[-1]) == 3:
            blocks[-1][2].append(line)
    return _needs([{'start': block[0], 'end': block[1], 'text': _from_html(block[2])} for block in blocks if block[2]])


def _write_counted(segments, fps):
    def time(seconds):
        return _hmsf(seconds, fps, ':', '.')
    out = []
    for number, segment in enumerate(segments, 1):
        text = _tagged(segment)
        out.append(f'{number}:  {time(segment["start"])}  {time(segment["end"])}   [{len(text)}]\n{text}')
    return '\n\n'.join(out)


register(Layout(
    id='COUNTEDTIMES', name='Numbered time lines with the text\'s length ("[12]")', extensions=('txt',),
    sniff=_sniff_counted, read=_read_counted, write=_write_counted,
    se_class=('UnknownSubtitle62',), family='blocks', stage='last', frames=True))


_SCRIPT_HEADER = ['STTRIO', 'Theatrical', 'PAL', 'SDI Media', 'ENGLISH', 'Sony,Sony DVD/UMD,1:85,16x9'] + \
    ['0000.00'] * 7 + ['#: Italics Text', '@/: Force title', '@+: reposition top', '@|: reposition middle']


def _script_match(line):
    line = line.strip()
    return _SCRIPT_TIMES.match(line.replace('*', '')) or (_SCRIPT81_TIMES.match(line) if 38 <= len(line) <= 47 else None)


def _sniff_script(text, _extension):
    return any(_script_match(line) for line in text.split('\n') if line.startswith(' '))


def _read_script(text, fps):
    segments = []
    for start, end, lines in _time_line_blocks(text, _script_match, fps):
        body = '\n'.join(_toggled(line.strip(), '#') for line in lines).replace('@/', '')
        keypad = 8 if '@+' in body else 5 if '@|' in body else 2
        body = body.replace('@+', '').replace('@|', '')
        if body.strip():
            segments.append({'start': start, 'end': end, 'text': _at(keypad, _from_html(body.split('\n')))})
    return _needs(segments)


def _write_script(segments, fps):
    def time(seconds):
        return _hmsf(seconds, fps, ':', '.')
    out = ['\n'.join(_SCRIPT_HEADER) + '\n']
    for number, segment in enumerate(segments, 1):
        lines = [line.replace('#', '').replace('<i>', '#').replace('</i>', '#') for line in _tagged_lines(segment, 'i')]
        keypad = _keypad(segment)
        if lines and keypad in (7, 8, 9):
            lines[-1] += '@+'
        elif lines and keypad in (4, 5, 6):
            lines[-1] += '@|'
        out.append(f'     {number}:  {time(segment["start"])}  {time(segment["end"])}\n'
                   + '\n'.join(' ' * 8 + line for line in lines) + '\n')
    return '\n'.join(out).strip()


register(Layout(
    id='SUBTITLERSCRIPT', name='Subtitler\'s script ("#: Italics Text", "@+: reposition top")',
    extensions=('txt',), sniff=_sniff_script, read=_read_script, write=_write_script,
    se_class=('UnknownSubtitle32', 'UnknownSubtitle81'), family='blocks', stage='last', frames=True))


# ------------------------------------------------- seconds, start only
# Subtitle Edit's Unknown 33: "00:00:01  1    Hello world." (whole seconds,
# then a line counter), each further line of the subtitle under it with
# its own count, a page number every 26 lines; no end times.

_LINE_COUNT_START = re.compile(r'^(\d\d):(\d\d):(\d\d)\s+\d+    (.*)$')
_LINE_COUNT_MORE = re.compile(r'^\d+    (\S.*)$')


def _sniff_line_count(text, _extension):
    lines = [line.strip() for line in text.split('\n') if line.strip()]
    starts = _count(_LINE_COUNT_START, lines)
    return starts > 0 and bool(_LINE_COUNT_START.match(lines[0])) and \
        all(_LINE_COUNT_START.match(line) or _LINE_COUNT_MORE.match(line) or line.isdigit() for line in lines)


def _read_line_count(text, _fps):
    segments = []
    for line in text.split('\n'):
        line = line.strip()
        start = _LINE_COUNT_START.match(line)
        more = _LINE_COUNT_MORE.match(line)
        if start:
            hours, minutes, seconds = (int(value) for value in start.groups()[:3])
            segments.append({'start': float(hours * 3600 + minutes * 60 + seconds), 'end': None,
                             'lines': [start.group(4).strip()]})
        elif more and segments:
            segments[-1]['lines'].append(more.group(1).strip())
    segments = [{'start': s['start'], 'end': None, 'text': _from_html(s['lines'])} for s in segments]
    return _needs(_ends_from_starts(segments, gap=0.001))


def _write_line_count(segments, _fps):
    out, count, page = [], 1, 1

    def counted():
        nonlocal count, page
        count += 1
        if count > 26:
            out.append(' ' * 38 + str(page))
            out.append('')
            count, page = 1, page + 1

    for segment in segments:
        hours, minutes, seconds, _millis = common.split(round(float(segment['start'])))
        lines = common.lines(segment) or ['']
        out.append(f'{hours:02d}:{minutes:02d}:{seconds:02d} {str(count).rjust(2)}    {lines[0]}')
        for line in lines[1:]:
            counted()
            out.append(f' {str(count).rjust(10)}    {line}')
        counted()
    return '\n'.join(out).strip()


register(Layout(
    id='LINECOUNT', name='Whole-second starts with a line counter, no ends', extensions=('txt',),
    sniff=_sniff_line_count, read=_read_line_count, write=_write_line_count,
    se_class=('UnknownSubtitle33',), family='blocks', stage='last'))


# ------------------------------------------------- seconds and frames
# Two layouts of a count of seconds and the frames into the next one:
# - Subtitle Edit's Unknown 35: "0001.00-0003.13", the text under it;
# - Unknown 75: a title, "REEL 1", then "0001:   01+00    03+13" over
#   the text.

_SECONDS_DOT = re.compile(r'^(\d{4})\.(\d\d)-(\d{4})\.(\d\d)$')
_SECONDS_PLUS = re.compile(r'^\d{4}:\s+(\d+)\+(\d+)\s+(\d+)\+(\d+)$')


def _seconds_and_frames(seconds, frames, fps):
    return common.rounded(int(seconds) + min(int(frames) / fps, 0.999))


def _sniff_seconds_dot(text, _extension):
    return bool(_SECONDS_DOT.match(_first_line(text)))


def _read_seconds_dot(text, fps):
    blocks = []
    for line in text.split('\n'):
        match = _SECONDS_DOT.match(line.strip())
        if match:
            blocks.append((_seconds_and_frames(*match.groups()[0:2], fps), _seconds_and_frames(*match.groups()[2:4], fps), []))
        elif blocks and line.strip():
            blocks[-1][2].append(line)
    return _needs([{'start': start, 'end': end, 'text': _from_html(lines)} for start, end, lines in blocks if lines])


def _write_seconds_dot(segments, fps):
    def time(seconds):
        whole, frames = _seconds_frames(seconds, fps)
        return f'{whole:04d}.{frames:02d}'
    return ''.join(f'{time(segment["start"])}-{time(segment["end"])}\r\n{_plain(segment)}\r\n\n' for segment in segments)


register(Layout(
    id='SECONDSFRAMES', name='Seconds and frames ("0001.00-0003.13")', extensions=('txt',),
    sniff=_sniff_seconds_dot, read=_read_seconds_dot, write=_write_seconds_dot,
    se_class=('UnknownSubtitle35',), family='blocks', stage='last', frames=True))


def _sniff_seconds_plus(text, _extension):
    lines = [line.rstrip() for line in text.split('\n')]
    return _count(_SECONDS_PLUS, lines) > 0 and any(line.startswith('REEL ') for line in lines[:5]) \
        or sum(1 for line in lines if _SECONDS_PLUS.match(line)) > 1


def _read_seconds_plus(text, fps):
    blocks = []
    for line in text.split('\n'):
        match = _SECONDS_PLUS.match(line.rstrip())
        if match:
            blocks.append((_seconds_and_frames(*match.groups()[0:2], fps), _seconds_and_frames(*match.groups()[2:4], fps), []))
        elif blocks and line.strip():
            blocks[-1][2].append(line)
    segments = [{'start': start, 'end': end, 'text': _from_html(lines)} for start, end, lines in blocks if lines]
    if segments and markup.plain(segments[-1]['text']) == 'END OF THE FILM':
        segments.pop()
    return _needs(segments)


def _write_seconds_plus(segments, fps):
    def time(seconds):
        whole, frames = _seconds_frames(seconds, fps)
        return f'{whole:02d}+{frames:02d}'
    out = ['Untitled', 'REEL 1' + ' ' * 32]
    for number, segment in enumerate(segments, 1):
        out.append(f'{number:04d}:   {time(segment["start"])}    {time(segment["end"])}\r\n{_tagged(segment)}')
    return '\n'.join(out).strip()


register(Layout(
    id='REELSECONDS', name='Reel list in seconds and frames ("0001:   01+00    03+13")', extensions=('txt',),
    sniff=_sniff_seconds_plus, read=_read_seconds_plus, write=_write_seconds_plus,
    se_class=('UnknownSubtitle75',), family='blocks', stage='last', frames=True))


# ------------------------------------------------------------- SUB[...]
# Two layouts of "SUB[0 N 00:00:01:00>00:00:03:13]" over the text: the
# digit places the subtitle (9 top, 5 middle, 0 bottom), the letter says
# Normal, Italic or (with the space, Unknown 79) Bold.

_SUB_TIGHT = re.compile(r'^SUB\[(\d) ([NI]) (\d\d:\d\d:\d\d:\d\d)>(\d\d:\d\d:\d\d:\d\d)\]')
_SUB_SPACED = re.compile(r'^SUB \[(\d) ([NIB]) (\d\d:\d\d:\d\d:\d\d)>(\d\d:\d\d:\d\d:\d\d)\]$')
_SUB_PLACES = {'7': 8, '8': 8, '9': 8, '3': 5, '4': 5, '5': 5, '6': 5}


def _sniff_sub(pattern):
    def sniff(text, _extension):
        return bool(pattern.match(_first_line(text)))
    return sniff


def _read_sub(pattern):
    def read(text, fps):
        blocks = []
        for line in text.split('\n'):
            match = pattern.match(line.strip())
            if match:
                blocks.append((match.groups(), []))
            elif blocks and line.strip() and not line.strip().startswith('@'):
                blocks[-1][1].append(line.strip())
        segments = []
        for (place, style, start, end), lines in blocks:
            body = _from_html(lines)
            if body and style in 'IB' and style != 'N':
                tag = 'i' if style == 'I' else 'b'
                body = f'<{tag}>{body}</{tag}>'
            segments.append({'start': _parse_hmsf(start, fps), 'end': _parse_hmsf(end, fps),
                             'text': _at(_SUB_PLACES.get(place, 2), body)})
        return _needs(segments)
    return read


def _sub_style(segment, bold):
    runs = [run for line in _styled_lines(segment) for run in line]
    if runs and all(run[1] for run in runs):
        return 'I'
    if bold and runs and all(run[2] for run in runs):
        return 'B'
    return 'N'


def _write_sub_tight(segments, fps):
    return '\n\n'.join(f'SUB[0 {_sub_style(segment, False)} {_hmsf(segment["start"], fps)}>{_hmsf(segment["end"], fps)}]\n'
                       f'{_plain(segment)}' for segment in segments)


def _write_sub_spaced(segments, fps):
    out = []
    for segment in segments:
        keypad = _keypad(segment)
        place = '9' if keypad in (7, 8, 9) else '5' if keypad in (4, 5, 6) else '0'
        out.append(f'SUB [{place} {_sub_style(segment, True)} {_hmsf(segment["start"], fps)}>'
                   f'{_hmsf(segment["end"], fps)}]\n{_plain(segment)}\n\n')
    return ''.join(out)


register(Layout(
    id='SUBBRACKET', name='"SUB[0 N start>end]" blocks', extensions=('txt',),
    sniff=_sniff_sub(_SUB_TIGHT), read=_read_sub(_SUB_TIGHT), write=_write_sub_tight,
    se_class=('UnknownSubtitle42',), family='blocks', stage='first', frames=True))

register(Layout(
    id='SUBBRACKETSPACED', name='"SUB [0 N start>end]" blocks, placed and styled', extensions=('txt',),
    sniff=_sniff_sub(_SUB_SPACED), read=_read_sub(_SUB_SPACED), write=_write_sub_spaced,
    se_class=('UnknownSubtitle79',), family='blocks', stage='first', frames=True))


# ------------------------------------------------ text, then the time
# Layouts of a subtitle a line, its text then its start at the line's end:
# - Subtitle Edit's Unknown 44: the text padded to 35 columns, the start
#   "HH:MM:SS:FF" (a page number after it every 50 lines), the end on a
#   line of its own under it when a gap follows;
# - Unknown 46 (.pst): "H:MM:SS:FFAM", start only.

_PADDED_START = re.compile(r'^(.*\S)\s+(\d\d:\d\d:\d\d:\d\d)(?:\s{9,}\d+)?$')
_PADDED_END = re.compile(r'^\s{20,}(\d\d:\d\d:\d\d:\d\d)$')
_AM_START = re.compile(r'^(.*?)\s*(\d):(\d\d):(\d\d):(\d\d)[AP]M$')


def _sniff_padded(text, _extension):
    lines = [line.rstrip() for line in text.split('\n') if line.strip()]
    starts = [line for line in lines if _PADDED_START.match(line) and len(_PADDED_START.match(line).group(1)) <= 36
              and line.find(_PADDED_START.match(line).group(2)) >= 34]
    return bool(starts) and bool(lines) and lines[0] in starts and \
        all(line in starts or _PADDED_END.match(line) for line in lines)


def _read_padded(text, fps):
    segments = []
    for line in text.split('\n'):
        line = line.rstrip()
        end = _PADDED_END.match(line)
        start = _PADDED_START.match(line) if not end else None
        if start and line.find(start.group(2)) > 13:
            segments.append({'start': _parse_hmsf(start.group(2), fps), 'end': None, 'text': start.group(1).strip()})
        elif end and segments and segments[-1]['end'] is None:
            segments[-1]['end'] = _parse_hmsf(end.group(1), fps)
    return _needs(_ends_from_starts([dict(s, text=_from_html([s['text']])) for s in segments]))


def _write_padded(segments, fps):
    out, page = [], 0
    for index, segment in enumerate(segments, 1):
        line = _plain(segment, ' ').ljust(34) + ' ' + _hmsf(segment['start'], fps)
        if index % 50 == 1:
            page += 1
            line += ' ' * 25 + str(page)
        out.append(line)
        following = segments[index] if index < len(segments) else None
        if following is not None and float(following['start']) - float(segment['end']) > 0.15:
            out.append(' ' * 34 + _hmsf(segment['end'], fps))
    return '\n'.join(out) + '\n'


register(Layout(
    id='PADDEDSTARTS', name='Text padded to a column, the start (and an end under it) at the line\'s end',
    extensions=('txt',), sniff=_sniff_padded, read=_read_padded, write=_write_padded,
    se_class=('UnknownSubtitle44',), family='blocks', stage='last', frames=True))


def _sniff_am(text, _extension):
    lines = [line.rstrip() for line in text.split('\n') if line.strip()]
    return bool(lines) and all(_AM_START.match(line) and _AM_START.match(line).group(1) for line in lines)


def _read_am(text, fps):
    segments = []
    for line in text.split('\n'):
        match = _AM_START.match(line.strip())
        if match and match.group(1).strip():
            segments.append({'start': _frames_clock(*match.groups()[1:5], fps), 'end': None,
                             'text': _from_html([match.group(1)])})
    return _needs(_ends_from_starts(segments, gap=0.001))


def _write_am(segments, fps):
    return '\n'.join(_tagged(segment, ' ').ljust(35) + _hmsf(segment['start'], fps, hour_digits=1) + 'AM'
                     for segment in segments)


register(Layout(
    id='AMSTARTS', name='Text then its start as a clock time ("0:00:01:00AM", .pst)', extensions=('pst',),
    sniff=_sniff_am, read=_read_am, write=_write_am,
    se_class=('UnknownSubtitle46',), family='blocks', stage='first', frames=True))


# ------------------------------------------------------- spaced digits
# Subtitle Edit's Unknown 49: the start and the end as "00 00 01 00 " on
# lines of their own, then the text (a blank line before a one-line one).

_SPACED_TIME = re.compile(r'^(\d\d) (\d\d) (\d\d) (\d\d) ?$')


def _sniff_spaced(text, _extension):
    lines = text.split('\n')
    pairs = sum(1 for index, line in enumerate(lines[:-1]) if _SPACED_TIME.match(line) and _SPACED_TIME.match(lines[index + 1]))
    return pairs > 0 and bool(_SPACED_TIME.match(_first_line(text) + ' '))


def _read_spaced(text, fps):
    blocks, times = [], []
    for line in text.split('\n'):
        match = _SPACED_TIME.match(line)
        if match:
            if len(times) == 2:
                times = []
            times.append(_frames_clock(*match.groups(), fps))
            if len(times) == 2:
                blocks.append((times[0], times[1], []))
        elif blocks and line.strip() and len(times) == 2:
            blocks[-1][2].append(line)
    return _needs([{'start': start, 'end': end, 'text': _from_html(lines)} for start, end, lines in blocks if lines])


def _write_spaced(segments, fps):
    def time(seconds):
        return _hmsf(seconds, fps, ' ', ' ') + ' '
    out = []
    for segment in segments:
        lines = _tagged_lines(segment)
        if len(lines) < 2:
            lines = [''] + lines
        out.append(f'{time(segment["start"])}\n{time(segment["end"])}\n' + '\n'.join(lines))
    return '\n'.join(out).strip()


register(Layout(
    id='SPACEDDIGITS', name='Start and end in spaced digits on their own lines ("00 00 01 00")',
    extensions=('txt',), sniff=_sniff_spaced, read=_read_spaced, write=_write_spaced,
    se_class=('UnknownSubtitle49',), family='blocks', stage='last', frames=True))


# ------------------------------------------------------ "#F CC00000D0"
# Two layouts of a time line ending in "#F CC00000D0 #C" (a font and a
# colour), the text under it:
# - Subtitle Edit's Unknown 52: a FILE_INFO_BEGIN ... FILE_INFO_END header,
#   "#00001<tab>start<tab>end<tab>length<tab>#F<tab>CC00000D0<tab>#C ";
# - Unknown 95: "001 start end length<tab>#F CC00000D0<tab>#C".

_FILE_INFO_TIMES = re.compile(rf'^#\d{{5}}\t{_DOTFF}\t{_DOTFF}\t\d\d:\d\d:\d\d\.\d\d\t.*$')
_FONT_TIMES = re.compile(rf'^\d+\s+{_DOTFF}\s+{_DOTFF}\s+\d\d:\d\d:\d\d\.\d\d\s+#[0-9A-F]\s+[0-9A-F]+\s+#[0-9A-F]$')
_FILE_INFO = ['FILE_INFO_BEGIN', 'VIDEOFILE:', 'ORIG_TITLE: [TITLE]', 'PGM_TITLE:', 'EP_TITLE: 03', 'PROD:',
              'TRANSL: SDI Media', 'CLIENT: FIC-HD', 'COMMENT:', 'TAPE#: TN10179565', 'CRE_DATE:', 'REP_DATE:',
              'TR_DATE:', 'PROG_LEN:', 'SOM: 09:59:35:00', 'TRA_FONT:', 'LANG_CO: English',
              'LIST_FONT: Arial Unicode MS 450', 'TV_SYS: 625/50', 'TV_FPS: EBU 625/50', 'LINE_LEN: 43.2',
              'SW_VER: 2.25', 'FILE_INFO_END']


def _sniff_file_info(text, _extension):
    return _count(_FILE_INFO_TIMES, text.split('\n')) > 0 and not text.lstrip().startswith('{\\rtf1')


def _read_file_info(text, fps):
    blocks = _time_line_blocks(text, _FILE_INFO_TIMES.match, fps)
    return _needs([{'start': start, 'end': end, 'text': _from_html(lines)} for start, end, lines in blocks if lines])


def _length(segment, fps):
    return _hmsf(max(0.0, float(segment['end']) - float(segment['start'])), fps, ':', '.')


def _write_file_info(segments, fps):
    def time(seconds):
        return _hmsf(seconds, fps, ':', '.')
    out = ['\n'.join(_FILE_INFO)]
    for number, segment in enumerate(segments, 1):
        out.append(f'#{number:05d}\t{time(segment["start"])}\t{time(segment["end"])}\t{_length(segment, fps)}'
                   f'\t#F\tCC00000D0\t#C \n{_plain(segment)}')
    return '\n'.join(out).strip()


register(Layout(
    id='FILEINFO', name='FILE_INFO header and "#00001" time lines', extensions=('txt',),
    sniff=_sniff_file_info, read=_read_file_info, write=_write_file_info,
    se_class=('UnknownSubtitle52',), family='blocks', stage='first', frames=True))


def _sniff_font_times(text, _extension):
    return bool(_FONT_TIMES.match(_first_line(text)))


def _read_font_times(text, fps):
    blocks = _time_line_blocks(text, lambda line: _FONT_TIMES.match(line.strip()), fps)
    return _needs([{'start': start, 'end': end, 'text': _from_html(lines)} for start, end, lines in blocks if lines])


def _write_font_times(segments, fps):
    def time(seconds):
        return _hmsf(seconds, fps, ':', '.')
    return '\n'.join(f'{number:03d} {time(segment["start"])} {time(segment["end"])} {_length(segment, fps)}'
                     f'\t#F CC00000D0\t#C\n{_tagged(segment)}' for number, segment in enumerate(segments, 1))


register(Layout(
    id='FONTTIMES', name='Numbered time lines with a font and colour code ("#F CC00000D0 #C")',
    extensions=('txt',), sniff=_sniff_font_times, read=_read_font_times, write=_write_font_times,
    se_class=('UnknownSubtitle95',), family='blocks', stage='first', frames=True))


# ------------------------------------------------------------- the actor
# Subtitle Edit's Unknown 60: the start, the actor in capitals ("UNKNOWN
# ACTOR" when none), the text, a blank line; no end times.

_ACTOR_START = re.compile(r'^(\d\d):(\d\d):(\d\d):(\d\d)$')


def _sniff_actor(text, _extension):
    lines = [line.strip() for line in text.split('\n')]
    starts = [index for index, line in enumerate(lines) if _ACTOR_START.match(line)]
    return bool(starts) and starts[0] == next(index for index, line in enumerate(lines) if line) and \
        all(index + 2 < len(lines) and lines[index + 1] and lines[index + 1] == lines[index + 1].upper()
            and lines[index + 2] and not _ACTOR_START.match(lines[index + 2]) for index in starts)


def _read_actor(text, fps):
    segments, expecting = [], None
    for line in text.split('\n'):
        stripped = line.strip()
        match = _ACTOR_START.match(stripped)
        if match:
            segments.append({'start': _frames_clock(*match.groups(), fps), 'end': None, 'lines': []})
            expecting = 'actor'
        elif stripped and segments:
            if expecting == 'actor' and stripped == stripped.upper():
                # The actor's name: Subtitld keeps the words said.
                expecting = 'text'
                continue
            expecting = 'text'
            segments[-1]['lines'].append(line)
    segments = [{'start': s['start'], 'end': None, 'text': _from_html(s['lines'])} for s in segments if s['lines']]
    for index, segment in enumerate(segments):
        end = segment['start'] + _optimal(segment['text'])
        if index + 1 < len(segments):
            end = min(end, segments[index + 1]['start'] - _GAP)
        segment['end'] = common.rounded(max(segment['start'], end))
    return _needs(segments)


def _write_actor(segments, fps):
    return ''.join(f'{_hmsf(segment["start"], fps)}\nUNKNOWN ACTOR\n{_plain(segment)}\n\n' for segment in segments)


register(Layout(
    id='ACTORSTARTS', name='Starts, each with the actor in capitals over the text', extensions=('txt',),
    sniff=_sniff_actor, read=_read_actor, write=_write_actor,
    se_class=('UnknownSubtitle60',), family='blocks', stage='last', frames=True))


# ------------------------------------------------------- French export
# Subtitle Edit's Unknown 69: "1) 00:00:01:00 00:00:03:13 Durée : 02:13
# Lisibilité : 011 Intervalle : 06:14 Nbc : 012", the text under it.

_DUREE = re.compile(r'^\d+\) (\d\d:\d\d:\d\d:\d\d) (\d\d:\d\d:\d\d:\d\d) Durée : \d\d:\d\d')


def _sniff_duree(text, _extension):
    return bool(_DUREE.match(_first_line(text)))


def _read_duree(text, fps):
    blocks = _time_line_blocks(text, lambda line: _DUREE.match(line.strip()), fps)
    return _needs([{'start': start, 'end': end, 'text': _from_html(lines)} for start, end, lines in blocks if lines])


def _write_duree(segments, fps):
    out = []
    for number, segment in enumerate(segments, 1):
        text = _plain(segment)
        out.append(f'{number}) {_hmsf(segment["start"], fps)} {_hmsf(segment["end"], fps)} '
                   f'Durée : {_duration_ssff(segment, fps)} Lisibilité : 011 Intervalle : 06:14 '
                   f'Nbc : {len(text):03d}\n{text}')
    return '\n\n'.join(out)


register(Layout(
    id='DUREELIST', name='French list with "Durée", "Lisibilité" and "Nbc"', extensions=('txt',),
    sniff=_sniff_duree, read=_read_duree, write=_write_duree,
    se_class=('UnknownSubtitle69',), family='blocks', stage='first', frames=True))


# ------------------------------------------------------- letter spaced
# Subtitle Edit's Unknown 71: everything with a space after each letter
# (as a UTF-16 file read as bytes looks): " 0 0 : 0 0 : 0 1 : 0 0 ",
# "1 . " numbers, blank lines between.

_SPACED_CLOCK = re.compile(r'^ ?\d \d : \d \d : \d \d : \d \d ?$')


def _unspaced(text):
    text = text.strip()
    if any(index % 2 == 1 and character != ' ' for index, character in enumerate(text)):
        return text
    return text[::2]


def _spaced(text):
    return ' ' + ''.join(character + ' ' for character in text)


def _sniff_letter_spaced(text, _extension):
    lines = text.split('\n')
    return _count(_SPACED_CLOCK, lines) >= 2 and _unspaced(_first_line(text)).rstrip('.').strip().isdigit()


def _read_letter_spaced(text, fps):
    blocks, expecting = [], None
    for line in text.split('\n'):
        if expecting is None or expecting == 'text':
            number = _unspaced(line.strip().rstrip('.').strip()) if line.rstrip().endswith('.') else ''
            if number.isdigit():
                blocks.append({'times': [], 'lines': []})
                expecting = 'start'
                continue
        if blocks and expecting in ('start', 'end') and _SPACED_CLOCK.match(line):
            blocks[-1]['times'].append(_parse_hmsf(_unspaced(line), fps))
            expecting = 'end' if expecting == 'start' else 'text'
        elif blocks and expecting == 'text' and line.strip() and line.strip() != '*END*':
            blocks[-1]['lines'].append(_unspaced(line))
    return _needs([{'start': block['times'][0], 'end': block['times'][1], 'text': _from_html(block['lines'])}
                   for block in blocks if len(block['times']) == 2 and block['lines']])


def _write_letter_spaced(segments, fps):
    return '\n'.join(f'{number} . \n\n{_spaced(_hmsf(segment["start"], fps))}\n\n{_spaced(_hmsf(segment["end"], fps))}'
                     f'\n\n{_spaced(_tagged(segment))}\n\n' for number, segment in enumerate(segments, 1)).strip()


register(Layout(
    id='LETTERSPACED', name='Letter-spaced numbered blocks (" 0 0 : 0 0 : 0 1 : 0 0 ")', extensions=('txt',),
    sniff=_sniff_letter_spaced, read=_read_letter_spaced, write=_write_letter_spaced,
    se_class=('UnknownSubtitle71',), family='blocks', stage='first', frames=True))


# ---------------------------------------------- number, colon, the clock
# Subtitle Edit's Unknown 73: "1:00:00:01:00 00:00:03:13 02:13" (number,
# start, end, length), the text under it, a blank line between its lines.

_NUMBER_CLOCK = re.compile(r'^\d+:(\d\d:\d\d:\d\d:\d\d) (\d\d:\d\d:\d\d:\d\d) \d\d:\d\d$')


def _sniff_number_clock(text, _extension):
    return bool(_NUMBER_CLOCK.match(_first_line(text)))


def _read_number_clock(text, fps):
    blocks = _time_line_blocks(text, _NUMBER_CLOCK.match, fps)
    return _needs([{'start': start, 'end': end, 'text': _from_html(lines)} for start, end, lines in blocks if lines])


def _write_number_clock(segments, fps):
    return ''.join(f'{number}:{_hmsf(segment["start"], fps)} {_hmsf(segment["end"], fps)} '
                   f'{_duration_ssff(segment, fps)}\n{_plain(segment, chr(10) * 2)}\n\n'
                   for number, segment in enumerate(segments, 1))


register(Layout(
    id='NUMBERCLOCK', name='"1:00:00:01:00 00:00:03:13 02:13" blocks', extensions=('txt',),
    sniff=_sniff_number_clock, read=_read_number_clock, write=_write_number_clock,
    se_class=('UnknownSubtitle73',), family='blocks', stage='last', frames=True))


# ----------------------------------------------------- times in brackets
# Two layouts of the text and then its times in angle brackets:
# - Subtitle Edit's Unknown 84: "<00:00:01:00><00:00:03:13>" on a line of
#   its own under the text;
# - Midway Inscriber CG-X: " <00:00:01:00> <00:00:03:13>" after the last
#   line of the text.

_BRACKETS_LINE = re.compile(r'^<(\d\d:\d\d:\d\d:\d\d)><(\d\d:\d\d:\d\d:\d\d)>$')
_BRACKETS_END = re.compile(r'<(\d\d:\d\d:\d\d:\d\d)> <(\d\d:\d\d:\d\d:\d\d)>$')


def _sniff_brackets_line(text, _extension):
    lines = [line.strip() for line in text.split('\n')]
    return _count(_BRACKETS_LINE, lines) > 0 and not _BRACKETS_LINE.match(_first_line(text))


def _read_brackets_line(text, fps):
    segments, lines = [], []
    for line in text.split('\n'):
        match = _BRACKETS_LINE.match(line.strip())
        if match:
            segments.append({'start': _parse_hmsf(match.group(1), fps), 'end': _parse_hmsf(match.group(2), fps),
                             'text': _from_html(lines)})
            lines = []
        elif line.strip():
            lines.append(line)
    return _needs(segments)


def _write_brackets_line(segments, fps):
    return ''.join(f'{_plain(segment)}\n<{_hmsf(segment["start"], fps)}><{_hmsf(segment["end"], fps)}>\n\n'
                   for segment in segments)


register(Layout(
    id='BRACKETTIMES', name='The text, then "<start><end>" under it', extensions=('txt',),
    sniff=_sniff_brackets_line, read=_read_brackets_line, write=_write_brackets_line,
    se_class=('UnknownSubtitle84',), family='blocks', stage='first', frames=True))


def _sniff_midway(text, _extension):
    lines = [line.rstrip() for line in text.split('\n') if line.strip()]
    return '> <' in text and any(_BRACKETS_END.search(line) and _BRACKETS_END.search(line).start() > 0 for line in lines) \
        and bool(_BRACKETS_END.search(lines[-1]))


def _read_midway(text, fps):
    segments, lines = [], []
    for line in text.split('\n'):
        if not line.strip():
            continue
        match = _BRACKETS_END.search(line.rstrip())
        if match:
            lines.append(line[:match.start()])
            segments.append({'start': _parse_hmsf(match.group(1), fps), 'end': _parse_hmsf(match.group(2), fps),
                             'text': _from_html(lines)})
            lines = []
        else:
            lines.append(line)
    return _needs(segments)


def _write_midway(segments, fps):
    return ''.join(f'{_plain(segment)} <{_hmsf(segment["start"], fps)}> <{_hmsf(segment["end"], fps)}>\n\n'
                   for segment in segments)


register(Layout(
    id='MIDWAYCGX', name='Midway Inscriber CG-X', extensions=('txt',),
    sniff=_sniff_midway, read=_read_midway, write=_write_midway,
    se_class=('MidwayInscriberCGX',), family='blocks', stage='first', frames=True))


# --------------------------------------------- four-digit milliseconds
# Subtitle Edit's Unknown 87: "1.", then "00:00:01:0000 – 00:00:03:5200"
# (milliseconds and a zero after them, an en dash between), the text.

_DASH_TIMES = re.compile(r'^(-?)(\d+):(\d+):(\d+):(\d{4})\s[–-]\s(-?)(\d+):(\d+):(\d+):(\d{4})')
_NUMBER_LINE = re.compile(r'^\d+\.?$')


def _sniff_dash_times(text, _extension):
    lines = [line.strip() for line in text.split('\n')]
    return _count(_DASH_TIMES, lines) > 0 and _NUMBER_LINE.match(_first_line(text)) is not None


def _dash_time(negative, hours, minutes, seconds, tenths_of_millis):
    value = int(hours) * 3600 + int(minutes) * 60 + int(seconds) + int(tenths_of_millis) / 10000
    return -value if negative else value


def _read_dash_times(text, _fps):
    lines = [line.rstrip().strip('\x7f') for line in text.split('\n')]
    segments = []
    for index, line in enumerate(lines):
        match = _DASH_TIMES.match(line)
        if match:
            rest = line[match.end():].strip()
            rest = rest[2:] if rest.startswith('0 ') else rest
            segments.append({'start': common.rounded(_dash_time(*match.groups()[0:5])),
                             'end': common.rounded(_dash_time(*match.groups()[5:10])),
                             'lines': [rest] if rest not in ('', '0', ':') else []})
        elif segments and line.strip():
            # A number with a time line after it starts the next subtitle.
            if _NUMBER_LINE.match(line.strip()) and index + 1 < len(lines) and _DASH_TIMES.match(lines[index + 1]):
                continue
            segments[-1]['lines'].append(line.replace('\0', ' '))
    return _needs([{'start': s['start'], 'end': s['end'], 'text': _from_html(s['lines'])} for s in segments])


def _write_dash_times(segments, _fps):
    def time(seconds):
        return common.clock(seconds, fraction='ms', fraction_separator=':') + '0'
    return ''.join(f'{number}.\r\n{time(segment["start"])} – {time(segment["end"])}\r\n{_tagged(segment)}\r\n\r\n'
                   for number, segment in enumerate(segments, 1)).strip() + '\n'


register(Layout(
    id='DASHTIMES', name='Numbered blocks, "start – end" in milliseconds and a zero', extensions=('txt',),
    sniff=_sniff_dash_times, read=_read_dash_times, write=_write_dash_times,
    se_class=('UnknownSubtitle87',), family='blocks', stage='last'))


# ----------------------------------------------------------------- .vid
# Two caption files called .vid, the text lines "DG @015 A Hello":
# - Subtitle Edit's Unknown 100: "#" then the start and the length in
#   milliseconds, eight digits and six;
# - Vid Icelandic: "#S" or "#T" then the start ("HMMSSFF", the hour one
#   digit) and the length ("SSFF"), in a DOS code page for Icelandic
#   (861); its text lines can start with "B" and ten columns of codes.

_VID_MS = re.compile(r'^#(\d{8})(\d{6})$')
_VID_ICELANDIC = re.compile(r'^#[ST](\d{14})$')


def _sniff_vid_ms(text, _extension):
    lines = [line.strip() for line in text.split('\n')]
    return _count(_VID_MS, lines) > 0 and any(line.startswith('DG @015 A') for line in lines)


def _read_vid_ms(text, _fps):
    segments = []
    for line in text.split('\n'):
        line = line.strip()
        match = _VID_MS.match(line)
        if match:
            start = int(match.group(1)) / 1000
            segments.append({'start': start, 'end': start + int(match.group(2)) / 1000, 'lines': []})
        elif segments and line.startswith('DG @015 A'):
            segments[-1]['lines'].append(line[9:].strip())
    return _needs([{'start': s['start'], 'end': s['end'], 'text': _from_html(s['lines'])} for s in segments])


def _write_vid_ms(segments, _fps):
    out = []
    for segment in segments:
        start = int(round(float(segment['start']) * 1000))
        length = int(round((float(segment['end']) - float(segment['start'])) * 1000))
        out.append(f'#{start:08d}{max(0, length):06d}')
        out += [f'DG @015 A {line}' for line in _tagged_lines(segment)]
    # Two end-of-file marks close it, as DOS text files had.
    return '\n'.join(out) + '\n\x1a\x1a'


register(Layout(
    id='VIDMILLISECONDS', name='Caption list in milliseconds (.vid)', extensions=('vid',),
    sniff=_sniff_vid_ms, read=_read_vid_ms, write=_write_vid_ms,
    se_class=('UnknownSubtitle100',), family='blocks', stage='first'))


def _sniff_vid_icelandic(data, _extension):
    lines = [line.strip() for line in data.decode('cp861', 'replace').replace('\r', '\n').split('\n')]
    return _count(_VID_ICELANDIC, lines) > 0


def _read_vid_icelandic(data, fps):
    segments = []
    for line in data.decode('cp861', 'replace').replace('\r\n', '\n').replace('\r', '\n').split('\n'):
        match = _VID_ICELANDIC.match(line)
        if match:
            digits = match.group(1)
            start = _frames_clock(digits[0], digits[1:3], digits[3:5], digits[5:7], fps)
            length = int(digits[8:10]) + min(int(digits[10:12]) / fps, 0.999)
            segments.append({'start': start, 'end': common.rounded(start + length), 'lines': []})
        elif segments and len(line) > 11 and line.startswith('B'):
            segments[-1]['lines'].append(line[11:].strip())
        elif segments and len(line) > 9 and line.startswith('DG @015 A'):
            segments[-1]['lines'].append(line[9:].strip())
    return _needs([{'start': s['start'], 'end': s['end'], 'text': _from_html(s['lines'])} for s in segments if s['lines']])


register(Layout(
    id='VIDICELANDIC', name='Vid Icelandic', extensions=('vid',),
    sniff=_sniff_vid_icelandic, read=_read_vid_icelandic,
    se_class=('VidIcelandic',), family='blocks', stage='first', binary=True, frames=True))


# --------------------------------------------- the start at a line's end
# Two printouts of a subtitle a line, the start in whole seconds at the
# line's end (column 73), five blank lines over them; no end times:
# - Subtitle Edit's Unknown 102: a counter (1 to 25 a page) before the
#   text, a blank line after each, a page number every 25;
# - Unknown 103: the text indented sixteen columns.

_PRINTED_COUNTED = re.compile(r'^\s{9,10}\d+\s+(.+?)\s+(\d\d):(\d\d):(\d\d)\s*$')
_PRINTED_INDENTED = re.compile(r'^ {15}(.+?)\s+(\d\d):(\d\d):(\d\d)\s*$')


def _sniff_printed(pattern):
    def sniff(text, _extension):
        lines = [line for line in text.split('\n') if line.strip()]
        found = [line for line in lines if len(line) >= 70 and pattern.match(line)]
        return bool(found) and len(found) >= len(lines) - len(lines) // 26 - 1
    return sniff


def _read_printed(pattern):
    def read(text, _fps):
        segments = []
        for line in text.split('\n'):
            match = pattern.match(line) if len(line) >= 70 else None
            if match:
                hours, minutes, seconds = (int(value) for value in match.groups()[1:4])
                segments.append({'start': float(hours * 3600 + minutes * 60 + seconds), 'end': None,
                                 'text': _from_html([match.group(1)])})
        return _needs(_ends_from_starts(segments))
    return read


def _printed_line(segment, prefix):
    hours, minutes, seconds, _millis = common.split(float(segment['start']))
    return f'{prefix}{_plain(segment, " ").ljust(56)} {hours:02d}:{minutes:02d}:{seconds:02d}'


def _write_printed_counted(segments, _fps):
    out, page = [''] * 5, 1
    for index, segment in enumerate(segments):
        count = str(index % 25 + 1).rjust(2)
        out += [_printed_line(segment, f'         {count}    '), '']
        if count == '25':
            out += ['', str(page).rjust(67), '', '', '', '']
            page += 1
    return '\n'.join(out) + '\n\n'


def _write_printed_indented(segments, _fps):
    return '\n'.join([''] * 5 + [_printed_line(segment, ' ' * 16) for segment in segments]) + '\n\n'


register(Layout(
    id='PRINTEDCOUNTED', name='Printout: a counter, the text, the start at the line\'s end', extensions=('txt',),
    sniff=_sniff_printed(_PRINTED_COUNTED), read=_read_printed(_PRINTED_COUNTED), write=_write_printed_counted,
    se_class=('UnknownSubtitle102',), family='blocks', stage='last'))

register(Layout(
    id='PRINTEDINDENTED', name='Printout: the text indented, the start at the line\'s end', extensions=('txt',),
    sniff=_sniff_printed(_PRINTED_INDENTED), read=_read_printed(_PRINTED_INDENTED), write=_write_printed_indented,
    se_class=('UnknownSubtitle103',), family='blocks', stage='last'))


# ------------------------------------------------------- tab columns
# Subtitle Edit's Unknown 108: "1<tab>00:00:01:00<tab>first line", then
# "<tab>00:00:03:13<tab>second line" and "<tab><tab>" (a table copied out
# of a word processor: number, in and out, the two lines).

_TAB_START = re.compile(r'^(\d+) *\t[\t ]*(\d\d:\d\d:\d\d[:.]\d\d)(.*)$')
_TAB_END = re.compile(r'^[\t ]+(\d\d:\d\d:\d\d[:.]\d\d)(.*)$')
_TAB_START_REST = re.compile(r'^[\t ]*(?:W(?=[\t ])[\t ]*)?(?:\d{1,2}:\d\d(?=\t|$))?(.*)$')


def _sniff_tab_columns(text, _extension):
    lines = text.split('\n')
    pairs = sum(1 for index, line in enumerate(lines[:-1]) if _TAB_START.match(line) and _TAB_END.match(lines[index + 1]))
    return pairs > 0 and pairs >= _count(_TAB_START, lines) - 1


def _read_tab_columns(text, fps):
    segments, current = [], None
    for line in text.split('\n'):
        if not line.strip():
            continue
        start = _TAB_START.match(line)
        if start:
            rest = _TAB_START_REST.match(start.group(3))
            current = {'start': _parse_hmsf(start.group(2), fps),
                       'lines': [(rest.group(1) if rest else start.group(3)).strip()]}
            continue
        end = _TAB_END.match(line)
        if end and current is not None:
            current['lines'].append(end.group(2).strip())
            segments.append({'start': current['start'], 'end': _parse_hmsf(end.group(1), fps),
                             'text': _from_html([part for part in current['lines'] if part])})
            current = None
    return _needs(segments)


def _write_tab_columns(segments, fps):
    out = []
    for number, segment in enumerate(segments, 1):
        lines = common.lines(segment)
        first, second = ('', lines[0] if lines else '') if len(lines) < 2 else _two_lines(lines)
        out.append(f'{number}\t{_hmsf(segment["start"], fps)}\t{first}\n\t{_hmsf(segment["end"], fps)}\t{second}\n\t\t\n')
    return ''.join(out)


register(Layout(
    id='TABCOLUMNS', name='Table columns: number, in and out, two lines (tab-parted)', extensions=('txt',),
    sniff=_sniff_tab_columns, read=_read_tab_columns, write=_write_tab_columns,
    se_class=('UnknownSubtitle108',), family='blocks', stage='last', frames=True))


# ------------------------------------------------------------ DVDSubtitle
# DVDSubtitle's .sub: a {HEAD ...} block, then "{T 00:00:01:00" blocks,
# each with its text and "}"; a subtitle shows until the next block (an
# empty one clears it). The last field is hundredths of a second (three
# digits: milliseconds).

_DVDSUB_TIME = re.compile(r'^\{T (\d+):(\d+):(\d+):(\d+)$')
_DVDSUB_HEAD = ['{HEAD', 'DISCID=', 'DVDTITLE=', 'CODEPAGE=1250', 'FORMAT=ASCII', 'LANG=', 'TITLE=1',
                'ORIGINAL=ORIGINAL', 'AUTHOR=', 'WEB=', 'INFO=', 'LICENSE=', '}']


def _sniff_dvdsub(text, _extension):
    first = _first_line(text)
    return (first == '{HEAD' or bool(_DVDSUB_TIME.match(first))) and \
        any(_DVDSUB_TIME.match(line.strip()) for line in text.split('\n'))


def _read_dvdsub(text, _fps):
    blocks, current = [], None
    for line in text.split('\n'):
        if current is not None:
            if line.strip() == '}':
                blocks.append(current)
                current = None
            else:
                current[1].append(line)
            continue
        match = _DVDSUB_TIME.match(line.strip())
        if match:
            hours, minutes, seconds, part = match.groups()
            fraction = int(part) / (100 if len(part) <= 2 else 1000)
            current = (int(hours) * 3600 + int(minutes) * 60 + int(seconds) + fraction, [])
    segments = []
    for index, (start, lines) in enumerate(blocks):
        text_ = _from_html(lines)
        if not text_:
            continue
        end = blocks[index + 1][0] if index + 1 < len(blocks) else start + _optimal(text_)
        segments.append({'start': common.rounded(start), 'end': common.rounded(end), 'text': text_})
    return _needs(segments)


def _write_dvdsub(segments, _fps):
    def time(seconds):
        hours, minutes, secs, millis = common.split(seconds)
        return f'{hours:02d}:{minutes:02d}:{secs:02d}:{millis // 10:02d}'
    out = ['\n'.join(_DVDSUB_HEAD)]
    for segment in segments:
        out.append(f'{{T {time(segment["start"])}\r\n{_tagged(segment)}\r\n}}')
        out.append(f'{{T {time(segment["end"])}\r\n\r\n}}')
    return '\n'.join(out)


register(Layout(
    id='DVDSUBTITLE', name='DVDSubtitle (.sub)', extensions=('sub',),
    sniff=_sniff_dvdsub, read=_read_dvdsub, write=_write_dvdsub,
    se_class=('DvdSubtitle',), family='blocks', stage='first'))


# ----------------------------------------------- Yugoslav 7-bit tables
# Three titlers from the former Yugoslavia wrote 7-bit text, the letters
# č ć đ š ž (and the digraphs lj nj dž as one letter) in the places of
# [ ] { } \ | @ ` ^ ~ and of Q W Y q w y, which the Serbo-Croatian
# alphabet does not use (a "w" read back is "nj", as the titlers show it).

_DV_PAIRS = [('\\', 'Đ'), ('|', 'đ'), ('@', 'Ž'), ('`', 'ž'), ('Q', 'Lj'), ('q', 'lj'), ('W', 'Nj'), ('w', 'nj'),
             (']', 'Ć'), ('}', 'ć'), ('^', 'Č'), ('~', 'č'), ('Y', 'Dž'), ('y', 'dž'), ('[', 'Š'), ('{', 'š')]
_SMART_PAIRS = [('Q', 'Lj'), ('q', 'lj'), ('W', 'Nj'), ('w', 'nj'), ('@', 'Ž'), ('`', 'ž'), ('\\', 'Đ'), ('|', 'đ'),
                ('[', 'Š'), ('{', 'š'), (']', 'Ć'), ('}', 'ć'), ('^', 'Č'), ('~', 'č'), ('Y', 'Dž'), ('y', 'dž')]
_MVT_PAIRS = [('Q', 'Lj'), ('q', 'lj'), ('W', 'Nj'), ('w', 'nj'), ('|', 'Ž'), ('\\', 'ž'), ('}', 'Đ'), (']', 'đ'),
              ('{', 'Š'), ('[', 'š'), ('"', 'Ć'), ("'", 'ć'), (':', 'Č'), (';', 'č'), ('Y', 'Dž'), ('y', 'dž'),
              ('@', '"'), ('>', ':'), ('`', "'")]
_SMART_TABLE = _encode_table(_SMART_PAIRS)
_MVT_TABLE = _encode_table(_MVT_PAIRS)
# The capital digraphs (LJ, NJ, DŽ) go to the same letter as the
# title-case ones.
_DV_ENCODE = [('Đ', '\\'), ('đ', '|'), ('Dž', 'Y'), ('DŽ', 'Y'), ('dž', 'y'), ('dŽ', 'y'), ('Ž', '@'), ('ž', '`'),
              ('Lj', 'Q'), ('LJ', 'Q'), ('lj', 'q'), ('Nj', 'W'), ('NJ', 'W'), ('nj', 'w'), ('Ć', ']'), ('ć', '}'),
              ('Č', '^'), ('č', '~'), ('Š', '['), ('š', '{')]


def _upper_digraphs(text):
    """A digraph read back among capitals in capitals ("NJEGOŠ", not
    "NjEGOŠ"), as the titlers' readers do."""
    def fix(match):
        before, letters, after = match.group(1), match.group(2), match.group(3)
        if (after and after.isupper()) or (len(before) == 2 and before.isupper()):
            letters = letters.upper()
        return before + letters + after
    text = re.sub(r'(\w{0,2}?)(ž)(\w?)', lambda m: m.group(1) + ('Ž' if (m.group(3) and m.group(3).isupper()) or
                                                                  (len(m.group(1)) == 2 and m.group(1).isupper())
                                                                  else 'ž') + m.group(3), text)
    return re.sub(r'(\w{0,2}?)(Lj|Nj)(\w?)', fix, text)


# ------------------------------------------------------------ DV Subtitle
# "c 1 00000025 00000088 'Hello world.' '' 0": the start and end in
# frames, each line in single quotes, in the 7-bit table above.

_DV_LINE = re.compile(r'^c 1 (\d{8}) (\d{8}) (.+)$')


def _sniff_dv(text, _extension):
    lines = [line for line in text.split('\n') if line.strip()]
    found = _count(_DV_LINE, lines)
    return found > 0 and found > len(lines) - found


def _dv_text(field):
    text = _decode(field, _DV_PAIRS)
    text = _upper_digraphs(text)
    parts = text.rstrip('0').replace("' '", '\n').split('\n')
    lines = []
    for index, line in enumerate(parts):
        line = line.strip()
        if index == 0 and line.startswith("'"):
            line = line[1:]
        elif index == len(parts) - 1 and line.endswith("'"):
            line = line[:-1]
        lines.append(line)
    return _from_html(lines)


def _read_dv(text, fps):
    segments = []
    for line in text.split('\n'):
        match = _DV_LINE.match(line)
        if match:
            segments.append({'start': common.from_frames(match.group(1), fps), 'end': common.from_frames(match.group(2), fps),
                             'text': _dv_text(line[22:])})
    return _needs(segments)


def _write_dv(segments, fps):
    out = []
    for segment in segments:
        lines = []
        for line in _tagged_lines(segment):
            for letter, code in _DV_ENCODE:
                line = line.replace(letter, code)
            lines.append(f"'{line}'")
        if len(lines) < 2:
            lines.append("''")
        out.append(f'c 1 {common.to_frames(segment["start"], fps):08d} {common.to_frames(segment["end"], fps):08d} '
                   f'{" ".join(lines)} 0')
    return '\n'.join(out)


register(Layout(
    id='DVSUBTITLE', name='DV Subtitle (.dv)', extensions=('dv',),
    sniff=_sniff_dv, read=_read_dv, write=_write_dv,
    se_class=('DvSubtitle',), family='blocks', stage='first', frames=True))


# ------------------------------------------------------ Magic Video Titler
# "`TITLIN=00000100" and "`TITLOUT=00000352" (hundredths), "`TITLA=" to
# "`TITLE=" the lines, in the titler's 7-bit table (":" is "Č", ">" is
# ":"; tags are not the titler's, and come back as they are written).

def _sniff_mvt(text, _extension):
    return '`TITLIN=' in text and '`TITLOUT=' in text


def _read_mvt(text, _fps):
    segments, current = [], None
    for line in text.split('\n'):
        line = line.strip()
        if line.startswith('`TITLIN='):
            current = {'start': None, 'end': None, 'lines': []}
            segments.append(current)
            if line[8:].strip().isdigit():
                current['start'] = int(line[8:].strip()) / 100
        elif current is not None and line.startswith('`TITLOUT='):
            if line[9:].strip().isdigit():
                current['end'] = int(line[9:].strip()) / 100
        elif current is not None and len(line) > 7 and line[6] == '=' and line.startswith('`TITL'):
            current['lines'].append(_decode(line[7:], _MVT_PAIRS))
    return _needs([{'start': s['start'], 'end': s['end'], 'text': '\n'.join(s['lines'])} for s in segments
                   if s['start'] is not None and s['end'] and s['lines']])


def _write_mvt(segments, _fps):
    out = ['`ABOUT=Subtitld export to Magic Video Titler III Professional', '']
    for segment in segments:
        out.append(f'`TITLIN={int(round(float(segment["start"]) * 100)):08d}')
        out.append(f'`TITLOUT={int(round(float(segment["end"]) * 100)):08d}')
        out += [f'`TITL{letter}={_encode(line, _MVT_TABLE)}' for letter, line in zip('ABCDE', _tagged_lines(segment))]
        out.append('')
    return '\n'.join(out) + '\n'


register(Layout(
    id='MAGICVIDEOTITLER', name='Magic Video Titler (.mvt)', extensions=('mvt',),
    sniff=_sniff_mvt, read=_read_mvt, write=_write_mvt,
    se_class=('MagicVideoTitler',), family='blocks', stage='first'))


# ------------------------------------------------------------ Smart Titler
# Smart Titler's .tek: a header of "ý" lines, then "25 88 1 1 0" (start
# and end in frames) over the lines, in its 7-bit table.

_SMART_TIMES = re.compile(r'^(\d+) (\d+) \d \d \d$')
_SMART_HEADER = ['ý Smart Titl Editor / Smart Titler  (A)(C)1992-2001. Dragutin Nikolic', 'ý Serial No: XXXXXXXXXXXXXX',
                 'ý Korisnik: Prava i Prevodi - prevodioci', 'ý', 'ý KONFIGURACIONI PODACI',
                 'ý Dozvoljeno slova u redu: 30', 'ý Vremenska korekcija:  1.0000000000E+00',
                 'ý Radjeno vremenskih korekcija: TRUE', 'ý Slovni raspored ASCIR', 'ý',
                 'ý                                       Kraj info blocka.']


def _sniff_smart(text, _extension):
    lines = [line.strip() for line in text.split('\n') if line.strip() and not line.startswith('ý')]
    found = _count(_SMART_TIMES, lines)
    return found > 0 and bool(_SMART_TIMES.match(lines[0]))


def _read_smart(text, fps):
    segments = []
    for line in text.split('\n'):
        stripped = line.strip()
        match = _SMART_TIMES.match(stripped)
        if match:
            segments.append({'start': common.from_frames(match.group(1), fps), 'end': common.from_frames(match.group(2), fps),
                             'lines': []})
        elif segments and stripped:
            segments[-1]['lines'].append(_decode(stripped, _SMART_PAIRS))
    return _needs([{'start': s['start'], 'end': s['end'], 'text': _from_html(s['lines'])} for s in segments])


def _write_smart(segments, fps):
    out = ['\n'.join(_SMART_HEADER), '']
    for segment in segments:
        out.append(f'{common.to_frames(segment["start"], fps)} {common.to_frames(segment["end"], fps)} 1 1 0\r\n'
                   + _encode(_tagged(segment), _SMART_TABLE))
    return '\n'.join(out).strip()


register(Layout(
    id='SMARTTITLER', name='Smart Titler (.tek)', extensions=('tek',),
    sniff=_sniff_smart, read=_read_smart, write=_write_smart,
    se_class=('SmartTitler',), family='blocks', stage='first', frames=True))


# ------------------------------------------------------------------- SPC
# DVD Junior's .spc: "00:00:01:00&00:00:03:13#Hello world.|second line",
# "^I", "^B", "^U" turning italics, bold and underline on and off.

_SPC = re.compile(r'^(\d\d:\d\d:\d\d:\d\d)&(\d\d:\d\d:\d\d:\d\d)#(.*)$')


def _sniff_spc(text, _extension):
    return _all_lines(_SPC, text, strip=False)


def _spc_text(text):
    for mark, tag in (('^B', 'b'), ('^I', 'i'), ('^U', 'u')):
        if mark in text:
            text = '\n'.join(_toggled(line, mark, tag) for line in text.split('\n'))
    return text


def _read_spc(text, fps):
    segments = []
    for line in text.split('\n'):
        match = _SPC.match(line)
        if match:
            segments.append({'start': _parse_hmsf(match.group(1), fps), 'end': _parse_hmsf(match.group(2), fps),
                             'text': _from_html(_spc_text(match.group(3)).split('|'))})
    return _needs(segments)


def _write_spc(segments, fps):
    return ''.join(f'{_hmsf(segment["start"], fps)}&{_hmsf(segment["end"], fps)}#{_plain(segment, "|")}\n'
                   for segment in segments)


register(Layout(
    id='SPC', name='DVD Junior SPC', extensions=('spc',),
    sniff=_sniff_spc, read=_read_spc, write=_write_spc,
    se_class=('Spc',), family='blocks', stage='first', frames=True))


# ------------------------------------------------------ Structured titles
# "Structured titles", then "0001 : 00:00:01:00,00:00:03:13,11" (the last
# number the row the subtitle starts on: 1 or 2 at the top), "80 80 80",
# and the lines, each after a five-letter position code ("C1Y00 "); a
# line in angle brackets is italic.

_STRUCTURED_TIMES = re.compile(r'^\d\d\d\d[ a-z]: (\d\d:\d\d:\d\d:\d\d),(\d\d:\d\d:\d\d:\d\d),(\d{1,2})')
_STRUCTURED_LINE = re.compile(r'^[A-Z]\d[A-Z]\d\d ')
_STRUCTURED_CODES = re.compile(r'^\d\d \d\d \d\d')


def _sniff_structured(text, _extension):
    lines = text.split('\n')
    return any(line.find(':') == 5 and _STRUCTURED_TIMES.match(line) for line in lines) and \
        (_first_line(text) == 'Structured titles' or bool(_STRUCTURED_TIMES.match(_first_line(text))))


def _read_structured(text, fps):
    blocks = []
    for line in text.split('\n'):
        match = _STRUCTURED_TIMES.match(line) if line.find(':') == 5 else None
        if match:
            blocks.append({'start': _parse_hmsf(match.group(1), fps), 'end': _parse_hmsf(match.group(2), fps),
                           'top': match.group(3) in ('1', '2'), 'lines': []})
        elif not blocks or not line.strip() or (len(line) < 10 and _STRUCTURED_CODES.match(line)):
            continue
        elif _STRUCTURED_LINE.match(line):
            blocks[-1]['lines'].append(line[5:].strip())
        elif len(blocks[-1]['lines']) <= 3 and not line.rstrip().endswith(': --:--:--:--,--:--:--:--,-1'):
            blocks[-1]['lines'].append(line.strip())
    segments = []
    for block in blocks:
        lines = [f'<i>{line[1:-1]}</i>' if line.startswith('<') and line.endswith('>') else line for line in block['lines']]
        body = _from_html(lines)
        if body:
            segments.append({'start': block['start'], 'end': block['end'], 'text': _at(8 if block['top'] else 2, body)})
    return _needs(segments)


def _write_structured(segments, fps):
    out = ['Structured titles']
    for number, segment in enumerate(segments, 1):
        lines = common.lines(segment)
        row = 1 if _keypad(segment) in (7, 8, 9) else 12 - len(lines)
        out.append(f'{number:04d} : {_hmsf(segment["start"], fps)},{_hmsf(segment["end"], fps)},{row}')
        out.append('80 80 80')
        italic = common.italic(segment)
        out += [f'C1Y00 <{line}>' if italic else f'C1Y00 {line}' for line in lines]
        out.append('')
    return '\n'.join(out) + '\n'


register(Layout(
    id='STRUCTUREDTITLES', name='Structured titles', extensions=('txt',),
    sniff=_sniff_structured, read=_read_structured, write=_write_structured,
    se_class=('StructuredTitles',), family='blocks', stage='first', frames=True))


# ------------------------------------------------------------------ Titra
# Titra Film's list: a header ("TVS - TITRA FILM", the titles, dates,
# languages, a reel), then "* 1 :<tab>00:00:01:00<tab>00:00:03:13<tab>40c"
# (the most characters the subtitle has time for) over the text.

_TITRA = re.compile(r'^\* \d+ :\t(\d\d:\d\d:\d\d:\d\d)\t(\d\d:\d\d:\d\d:\d\d)\t\d+c')
_TITRA_HEADER = ("TVS - TITRA FILM\n\nTitre VO :   L'heure d'été\nTitre VST :\nCréation :   23/10/2009 - 16:31\n"
                 "Révision :   26/10/2009 - 17:48\nLangue VO :  Français\nLangue VST : Espagnol\nBobine :     e01\n\n"
                 "BEWARE : No more than 40 characters ON A LINE\nATTENTION : Pas plus de 40 caractères PAR LIGNE\n\n")


def _sniff_titra(text, _extension):
    return _count(_TITRA, text.split('\n')) > 0


def _read_titra(text, fps):
    blocks = _time_line_blocks(text, _TITRA.match, fps)
    return _needs([{'start': start, 'end': end, 'text': _from_html(lines)} for start, end, lines in blocks if lines])


def _write_titra(segments, fps):
    out = [_TITRA_HEADER]
    for number, segment in enumerate(segments, 1):
        lines = common.lines(segment)
        room = int(round(15.7 * max(0.0, float(segment['end']) - float(segment['start']))))
        out.append(f'* {number} :\t{_hmsf(segment["start"], fps)}\t{_hmsf(segment["end"], fps)}\t{room}c\n'
                   + '\n'.join(lines) + '\n\n' + ('\n' if len(lines) < 2 else ''))
    return ''.join(out)


register(Layout(
    id='TITRA', name='Titra', extensions=('txt',),
    sniff=_sniff_titra, read=_read_titra, write=_write_titra,
    se_class=('Titra',), family='blocks', stage='first', frames=True))


# ------------------------------------------------------- TMPGEnc's text
# TMPGEnc's .subtitle: [LayoutData] and [LayoutDataEx] sections, then
# [ItemData] rows: 1,1,"00:00:01,000","00:00:03,520",0,"Hello\nworld".

_TMPEG_ROW = re.compile(r'^(\d+),(\d+),"(\d+:\d+:\d+[,.]\d+)","(\d+:\d+:\d+[,.]\d+)",[^,]*,"(.*)"?$')
_TMPEG_HEADER = ('[LayoutData]\n'
                 '"Picture bottom layout",4,Tahoma,0.069,17588159451135,0,0,0,0,1,2,0,1,0.00345,0\n'
                 '"Picture top layout",4,Tahoma,0.1,17588159451135,0,0,0,0,1,0,0,1,0.005,0\n'
                 '"Picture left layout",4,Tahoma,0.1,17588159451135,0,0,0,0,0,1,1,1,0.005,0\n'
                 '"Picture right layout",4,Tahoma,0.1,17588159451135,0,0,0,0,2,1,1,1,0.005,0\n\n'
                 '[LayoutDataEx]\n1,0\n1,0\n1,0\n1,1\n\n[ItemData]\n')


def _sniff_tmpeg(text, _extension):
    return '[ItemData]' in text


def _read_tmpeg(text, _fps):
    segments = []
    for line in text.split('\n'):
        match = _TMPEG_ROW.match(line.strip())
        if match:
            segments.append({'start': common.parse_clock(match.group(3), frames=False),
                             'end': common.parse_clock(match.group(4), frames=False),
                             'text': _from_html(match.group(5).rstrip('"').split('\\n'))})
    return _needs(segments)


def _write_tmpeg(segments, _fps):
    rows = [f'{number},1,"{common.clock(segment["start"])}","{common.clock(segment["end"])}",0,'
            f'"{_tagged(segment, chr(92) + "n").replace(chr(34), "")}"' for number, segment in enumerate(segments, 1)]
    return _TMPEG_HEADER + '\n'.join(rows) + '\n'


register(Layout(
    id='TMPEGENCTEXT', name='TMPGEnc subtitle text', extensions=('subtitle',),
    sniff=_sniff_tmpeg, read=_read_tmpeg, write=_write_tmpeg,
    se_class=('TmpegEncText',), family='blocks', stage='first'))


# ------------------------------------------------------- QubeMaster Pro
# QubeMaster Pro's import: the text, then its start and its end on lines
# of their own ("00:00:01:00"), a blank line between subtitles.

_QUBE_TIME = re.compile(r'^(\d\d):(\d\d):(\d\d):(\d\d)$')


def _sniff_qube(text, _extension):
    blocks = [block.split('\n') for block in re.split(r'\n\s*\n', text.strip()) if block.strip()]
    good = [block for block in blocks if len(block) >= 3 and _QUBE_TIME.match(block[-1].strip())
            and _QUBE_TIME.match(block[-2].strip()) and not _QUBE_TIME.match(block[0].strip())]
    return bool(good) and len(good) == len(blocks)


def _read_qube(text, fps):
    segments = []
    for block in re.split(r'\n\s*\n', text.strip()):
        lines = [line for line in block.split('\n') if line.strip()]
        times = [_frames_clock(*_QUBE_TIME.match(line.strip()).groups(), fps) for line in lines if _QUBE_TIME.match(line.strip())]
        words = [line for line in lines if not _QUBE_TIME.match(line.strip())]
        if len(times) >= 2 and words:
            segments.append({'start': times[0], 'end': times[1], 'text': _from_html(words)})
    return _needs(segments)


def _write_qube(segments, fps):
    return '\n'.join(f'{_plain(segment)}\n{_hmsf(segment["start"], fps)}\n{_hmsf(segment["end"], fps)}\n'
                     for segment in segments)


register(Layout(
    id='QUBEMASTER', name='QubeMaster Pro import', extensions=('txt',),
    sniff=_sniff_qube, read=_read_qube, write=_write_qube,
    se_class=('QubeMasterImport',), family='blocks', stage='last', frames=True))


# ------------------------------------------------------ Caption Assistant
# Caption Assistant's .cac: XML, a <CaptionDetail> a subtitle, its times
# ("PositionIn", "PositionOut", frames last), text and alignment in
# attributes.

def _xml_root(text):
    from lxml import etree
    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False)
    body = re.sub(r'^\s*<\?xml[^>]*\?>', '', text.lstrip('\ufeff'))
    try:
        return etree.fromstring(body.encode('utf-8'), parser)
    except etree.XMLSyntaxError as error:
        raise ValueError(f'not XML: {error}') from error


def _sniff_caption_assistant(text, _extension):
    return '<CaptionAssistant>' in text and '<CaptionData>' in text


def _read_caption_assistant(text, fps):
    segments = []
    for node in _xml_root(text).iterfind('CaptionData/CaptionDetail'):
        align = (node.get('Align') or '').strip().lower()
        body = common.html_text(html.escape(node.get('CaptionText') or '', quote=False)).strip()
        body = html.unescape(body)
        segments.append({'start': _parse_hmsf(node.get('PositionIn') or '', fps),
                         'end': _parse_hmsf(node.get('PositionOut') or '', fps),
                         'text': _at({'left': 1, 'right': 3}.get(align, 2), body)})
    return _needs(segments)


def _attribute(value):
    return html.escape(value, quote=True).replace('&#x27;', "'").replace('\n', '&#xA;')


def _write_caption_assistant(segments, fps):
    out = ['<?xml version="1.0" encoding="utf-8"?>', '<CaptionAssistant>', '  <CaptionData>']
    for segment in segments:
        keypad = _keypad(segment)
        align = 'Left' if keypad in (1, 4, 7) else 'Right' if keypad in (3, 6, 9) else 'Center'
        out.append(f'    <CaptionDetail PositionIn="{_hmsf(segment["start"], fps)}" '
                   f'PositionOut="{_hmsf(segment["end"], fps)}" CaptionText="{_attribute(_plain(segment))}" '
                   f'Align="{align}" CaptionType="608CC1" />')
    out += ['  </CaptionData>', '</CaptionAssistant>']
    return '\n'.join(out)


register(Layout(
    id='CAPTIONASSISTANT', name='Caption Assistant (.cac)', extensions=('cac',),
    sniff=_sniff_caption_assistant, read=_read_caption_assistant, write=_write_caption_assistant,
    se_class=('CaptionAssistant',), family='blocks', stage='first', frames=True))


# --------------------------------------------------------------- Grid 608
# A CEA-608 caption screen as SRT-like blocks: each subtitle's 15 rows of
# 32 cells, the characters, then a colour code a cell (0 to 9, "9" empty;
# "E" for none) and a font code a cell ("R" roman, "I" italic, "U"
# underlined, "B" both).

_GRID_TIMES = re.compile(r'^(\d\d:\d\d:\d\d,\d\d\d) --> (\d\d:\d\d:\d\d,\d\d\d)$')
_GRID_ROW = re.compile(r'^.{32}[0-9E]{32}[RIUBE]{32}\s*$')
_GRID_ROWS, _GRID_COLUMNS = 15, 32


def _sniff_grid(text, _extension):
    return any(len(line) >= 96 and _GRID_ROW.match(line) for line in text.split('\n'))


def _read_grid(text, _fps):
    segments, current = [], None
    for line in text.split('\n'):
        times = _GRID_TIMES.match(line)
        if times:
            current = {'start': common.parse_clock(times.group(1), frames=False),
                       'end': common.parse_clock(times.group(2), frames=False), 'lines': []}
            segments.append(current)
        elif current is not None and len(line) >= 96 and _GRID_ROW.match(line):
            cells = ''.join(' ' if ord(character) < 32 else character for character in line[:_GRID_COLUMNS])
            row = cells.strip()
            if not row:
                continue
            fonts = line[2 * _GRID_COLUMNS:3 * _GRID_COLUMNS]
            first = len(cells) - len(cells.lstrip())
            italic = all(cells[first + column] == ' ' or fonts[first + column] in 'IB' for column in range(len(row)))
            current['lines'].append(f'<i>{row}</i>' if italic else row)
    return _needs([{'start': s['start'], 'end': s['end'], 'text': _from_html(s['lines'])} for s in segments if s['lines']])


def _write_grid(segments, _fps):
    out = []
    for number, segment in enumerate(segments, 1):
        lines = [line[:_GRID_COLUMNS] for line in common.lines(segment)][-_GRID_ROWS:]
        first_row = _GRID_ROWS - len(lines)
        rows = []
        for row in range(_GRID_ROWS):
            text = lines[row - first_row] if row >= first_row else ''
            colours = ''.join('0' if column < len(text) and text[column] != ' ' else '9' for column in range(_GRID_COLUMNS))
            rows.append(text.ljust(_GRID_COLUMNS) + colours + 'R' * _GRID_COLUMNS)
        out.append(f'{number}\n{common.clock(segment["start"])} --> {common.clock(segment["end"])}\n' + '\n'.join(rows))
    return '\n\n'.join(out)


register(Layout(
    id='GRID608', name='Grid 608 (.g608)', extensions=('g608',),
    sniff=_sniff_grid, read=_read_grid, write=_write_grid,
    se_class=('Grid608',), family='blocks', stage='first'))


# ----------------------------------------------- NCI timed roll-up captions
# NCI's .flc: a time a line ("00:00:01:00"), then the caption's line with
# its CEA-608 codes as characters: \x14\x25 roll-up, \x14\x2d carriage
# return, \x11P a new row, \x14\x2c erase (the end of what showed). A
# caption shows until the next, at most twelve seconds.

_NCI_TIME = re.compile(r'^(\d\d):(\d\d):(\d\d):(\d\d)$')
_NCI_ERASE = '\x14\x2c'
_NCI_LONGEST = 12.0


def _sniff_nci(text, _extension):
    lines = [line.strip() for line in text.split('\n')]
    return _count(_NCI_TIME, lines) > 0 and any(line.startswith('\x14') for line in lines)


def _nci_text(text):
    text = text.replace('\x11P', '\n').replace('\x117', '♪').replace('\x12\x29', '')
    text = re.sub('\x14[\x20-\x2f]', '', text)
    return _from_html(text.split('\n'))


def _read_nci(text, fps):
    segments, time = [], None
    for line in text.split('\n'):
        match = _NCI_TIME.match(line.strip())
        if match:
            time = _frames_clock(*match.groups(), fps)
            continue
        line = line.strip()
        if not line or time is None:
            continue
        if line == _NCI_ERASE:
            if segments and segments[-1]['end'] is None:
                segments[-1]['end'] = time
        else:
            segments.append({'start': time, 'end': None, 'text': _nci_text(line)})
        time = None
    segments = [segment for segment in segments if segment['text']]
    for index, segment in enumerate(segments):
        if segment['end'] is not None:
            continue
        following = segments[index + 1]['start'] if index + 1 < len(segments) else None
        if following is not None and following - segment['start'] <= _NCI_LONGEST:
            segment['end'] = common.rounded(following - _GAP)
        else:
            segment['end'] = common.rounded(segment['start'] + _optimal(segment['text']))
    return _needs(segments)


def _write_nci(segments, fps):
    out = []
    for index, segment in enumerate(segments):
        text = _plain(segment, '\x11P').replace('♪', '\x117').replace("'", "'\x12\x29")
        out.append(f'{_hmsf(segment["start"], fps)}\r\n' + ('\x14\x25\x14\x2d' + text if text else _NCI_ERASE))
        following = segments[index + 1] if index + 1 < len(segments) else None
        if following is None or float(following['start']) > float(segment['start']) + _NCI_LONGEST:
            out.append(f'{_hmsf(segment["end"], fps)}\r\n{_NCI_ERASE}')
    return '\n'.join(out)


register(Layout(
    id='NCIROLLUP', name='NCI timed roll-up captions (.flc)', extensions=('flc',),
    sniff=_sniff_nci, read=_read_nci, write=_write_nci,
    se_class=('NciTimedRollUpCaptions',), family='blocks', stage='first', frames=True))


# ------------------------------------------------ Projection subtitle list
# A cinema projection list (.psl): the start and end frames in columns of
# thirteen, then the text as an RTF group, "{\uc0\pard\qc Hello\par }",
# "{\i ... }" around italics, "\uNNN " for what is not ASCII.

_PSL_LINE = re.compile(r'^(\d+)\s+(\d+)\s*(\{\\.*)$')


def _sniff_psl(text, _extension):
    lines = [line for line in text.split('\n') if line.strip()]
    return bool(lines) and all(_PSL_LINE.match(line) for line in lines)


def _rtf_group_text(rtf):
    """The text of a projection list's RTF group, <i> where it is italic,
    "\\n" at each \\par."""
    out, italic, depth_italic, depth = [], False, None, 0
    for match in re.finditer(r'\\u(\d{3,5}) ?|\\([a-z*]+)(-?\d+)? ?|\\([\\{}])|([{}])|([^\\{}]+)', rtf):
        unicode_, word, _argument, escaped, brace, plain = match.groups()
        if unicode_:
            out.append(chr(int(unicode_)))
        elif word == 'i':
            out.append('<i>')
            italic, depth_italic = True, depth
        elif word == 'par':
            if italic:
                out.append('</i>')
                italic = False
            out.append('\n')
        elif escaped:
            out.append(escaped)
        elif brace == '{':
            depth += 1
        elif brace == '}':
            depth -= 1
            if italic and depth_italic is not None and depth < depth_italic:
                out.append('</i>')
                italic = False
        elif plain:
            out.append(plain.replace('\r', ''))
    if italic:
        out.append('</i>')
    text = ''.join(out).replace(' </i>', '</i> ')
    return _from_html(text.split('\n'))


def _read_psl(text, fps):
    segments = []
    for line in text.split('\n'):
        match = _PSL_LINE.match(line)
        if match:
            segments.append({'start': common.from_frames(match.group(1), fps), 'end': common.from_frames(match.group(2), fps),
                             'text': _rtf_group_text(match.group(3))})
    return _needs(segments)


def _rtf_escaped(line):
    out = []
    for character in line:
        if character in '\\{}':
            out.append('\\' + character)
        elif ord(character) > 127:
            out.append(f'\\u{ord(character) if ord(character) < 0x10000 else 0xFFFD:03d} ')
        else:
            out.append(character)
    return ''.join(out)


def _write_psl(segments, fps):
    out = []
    for segment in segments:
        body = ''
        for line in _styled_lines(segment):
            for run, italic, _bold, _underline in line:
                body += '{\\i ' + _rtf_escaped(run) + ' }' if italic else _rtf_escaped(run)
            body += '\\par '
        out.append(f'{str(common.to_frames(segment["start"], fps)).ljust(13)} '
                   f'{str(common.to_frames(segment["end"], fps)).ljust(13)}{{\\uc0\\pard\\qc {body}}}\n')
    return ''.join(out)


register(Layout(
    id='PROJECTIONLIST', name='Projection subtitle list (.psl)', extensions=('psl',),
    sniff=_sniff_psl, read=_read_psl, write=_write_psl,
    se_class=('ProjectionSubtitleList',), family='blocks', stage='first', frames=True))


# ---------------------------------------------------- Belle Nuit Subtitler
# Belle Nuit Subtitler's .stp: an XML dictionary of its settings, the
# subtitles in its "titlelist" string: "/tc 00:00:01:00 00:00:03:13", the
# text, a blank line; "/STYLE TOP", "/STYLE VERTICAL(-25)", "/STYLE LEFT",
# "/STYLE RIGHT" over a text place it.

_BELLE_TIMES = re.compile(r'^/tc (\d\d:\d\d:\d\d:\d\d) (\d\d:\d\d:\d\d:\d\d)')
_BELLE_FILE = re.compile(r'^/file\s+\d+$')
_BELLE_STYLES = [(re.compile(r'^/STYLE RIGHT$'), 3), (re.compile(r'^/STYLE LEFT$'), 1), (re.compile(r'^/STYLE TOP$'), 8),
                 (re.compile(r'^/STYLE VERTICAL\(-(19|2[0-5])\)$'), 8), (re.compile(r'^/STYLE VERTICAL\(-1\d\)$'), 5)]
_BELLE_SETTINGS = '''<?xml version="1.0" encoding="utf-8"?>
<xmldict>
  <key>document</key>
  <dict>
    <key>creator</key>
    <string>SICT</string>
    <key>type</key>
    <string>STLI</string>
    <key>version</key>
    <real>1.4</real>
    <key>applicationversion</key>
    <string>Belle Nuit Subtitler 1.7.8</string>
    <key>creationdate</key>
    <date>2012-03-13 16:30:32</date>
    <key>modificationdate</key>
    <date>2012-03-13 16:30:32</date>
  </dict>
  <key>mainleft</key>
  <integer>40</integer>
  <key>maintop</key>
  <integer>48</integer>
  <key>mainwidth</key>
  <integer>825</integer>
  <key>mainheight</key>
  <integer>886</integer>
  <key>styledt</key>
  <false />
  <key>exportdt</key>
  <true />
  <key>previewdt</key>
  <true />
  <key>moviedt</key>
  <true />
  <key>exportformat</key>
  <string>TIFF</string>
  <key>style</key>
  <dict>
    <key>font</key>
    <string>Geneva</string>
    <key>size</key>
    <integer>26</integer>
    <key>spacing</key>
    <real>1</real>
    <key>leading</key>
    <real>7</real>
    <key>bold</key>
    <false />
    <key>italic</key>
    <false />
    <key>underline</key>
    <false />
    <key>vertical</key>
    <integer>486</integer>
    <key>halin</key>
    <integer>1</integer>
    <key>valign</key>
    <integer>2</integer>
    <key>standard</key>
    <string>PAL</string>
    <key>height</key>
    <integer>576</integer>
    <key>width</key>
    <integer>720</integer>
    <key>widthreal</key>
    <integer>768</integer>
    <key>antialiasing</key>
    <integer>4</integer>
    <key>left</key>
    <integer>40</integer>
    <key>right</key>
    <integer>680</integer>
    <key>wrapmethod</key>
    <integer>2</integer>
    <key>interlaced</key>
    <true />
    <key>textcolor</key>
    <color>#FBFFF2</color>
    <key>textalpha</key>
    <real>1</real>
    <key>textsoft</key>
    <integer>0</integer>
    <key>bordercolor</key>
    <color>#F0F10</color>
    <key>borderalpha</key>
    <real>1</real>
    <key>bordersoft</key>
    <integer>0</integer>
    <key>borderwidth</key>
    <integer>6</integer>
    <key>rectcolor</key>
    <color>#0</color>
    <key>rectalpha</key>
    <real>0</real>
    <key>rectsoft</key>
    <integer>0</integer>
    <key>rectform</key>
    <integer>1</integer>
    <key>shadowcolor</key>
    <color>#7F7F7F</color>
    <key>shadowalpha</key>
    <real>0</real>
    <key>shadowsoft</key>
    <integer>0</integer>
    <key>shadowx</key>
    <integer>2</integer>
    <key>shadowy</key>
    <integer>2</integer>
    <key>framerate</key>
    <string>{fps}</string>
  </dict>
  <key>folderpath</key>
  <string></string>
  <key>prefix</key>
  <string></string>
  <key>moviepath</key>
  <string></string>
  <key>movieoffset</key>
  <string>00:00:00:00</string>
  <key>moviesyncoption</key>
  <true />
  <key>pagesetup</key>
  <null />
  <key>titlelist</key>
'''


def _sniff_belle(text, _extension):
    return '<xmldict' in text and '<key>titlelist</key>' in text


def _read_belle(text, fps):
    root = _xml_root(text)
    if root.tag != 'xmldict':
        raise ValueError('not a Belle Nuit document')
    titles, key = None, None
    for node in root:
        if node.tag == 'key':
            key = node.text or ''
        elif node.tag == 'string' and key == 'titlelist':
            titles = node.text or ''
            break
    if titles is None:
        raise ValueError('no title list')
    segments = []
    for line in titles.replace('\r\n', '\n').replace('\r', '\n').split('\n'):
        match = _BELLE_TIMES.match(line)
        if match:
            segments.append({'start': _parse_hmsf(match.group(1), fps), 'end': _parse_hmsf(match.group(2), fps), 'lines': []})
        elif segments and not _BELLE_FILE.match(line) and line.strip():
            segments[-1]['lines'].append(line)
    out = []
    for segment in segments:
        lines, keypad = segment['lines'], 2
        if lines:
            for pattern, place in _BELLE_STYLES:
                if pattern.match(lines[0].strip()):
                    lines, keypad = lines[1:], place
                    break
        body = _from_html(lines)
        if body:
            out.append({'start': segment['start'], 'end': segment['end'], 'text': _at(keypad, body)})
    return _needs(out)


def _write_belle(segments, fps):
    blocks = []
    for segment in segments:
        keypad = _keypad(segment)
        style = {3: '/STYLE RIGHT\n', 6: '/STYLE RIGHT\n', 1: '/STYLE LEFT\n', 4: '/STYLE LEFT\n'}.get(keypad, '')
        if keypad in (7, 8, 9):
            style = '/STYLE VERTICAL(-25)\n'
        blocks.append(f'/tc {_hmsf(segment["start"], fps)} {_hmsf(segment["end"], fps)}\n{style}{_tagged(segment, tags="i")}\n')
    titles = '\n'.join(blocks).strip() + '\n\n'
    rate = f'{fps:g}'
    return (_BELLE_SETTINGS.replace('{fps}', rate) + '  <string>' + html.escape(titles, quote=False)
            + '</string>\n</xmldict>')


register(Layout(
    id='BELLENUIT', name='Belle Nuit Subtitler (.stp)', extensions=('stp',),
    sniff=_sniff_belle, read=_read_belle, write=_write_belle,
    se_class=('BelleNuitSubtitler',), family='blocks', stage='first', frames=True))


# --------------------------------------------------------- Timeline ASCII
# Timeline's ASCII exports (.asc), read only: "1." numbers, the start and
# end on lines of their own, then the text lines, each led by a byte that
# names its code page (179 Cyrillic, 177 Baltic, else Western); "#" before
# an italic line. The times are "HH:MM:SS.FF" (Timeline ascii) or film
# feet and 24ths of a foot, "   12,06" (Timeline footage ascii).

_TIMELINE_TIME = re.compile(r'^(\d\d):(\d\d):(\d\d)\.(\d\d)$')


def _timeline_lines(data):
    return re.split(rb'\r\n|\r|\n', data)


def _sniff_timeline(pattern):
    def sniff(data, _extension):
        lines = [line.decode('latin-1') for line in _timeline_lines(data)]
        return any(_NUMBER_DOT.match(line) and index + 2 < len(lines) and pattern.match(lines[index + 1])
                   and pattern.match(lines[index + 2]) for index, line in enumerate(lines[:40]))
    return sniff


def _read_timeline(pattern, to_seconds):
    def read(data, fps):
        blocks, expecting = [], None
        for raw in _timeline_lines(data):
            line = raw.decode('latin-1')
            if _NUMBER_DOT.match(line):
                blocks.append({'times': [], 'lines': []})
                expecting = 'times'
                continue
            match = pattern.match(line)
            if blocks and expecting == 'times' and match:
                blocks[-1]['times'].append(to_seconds(*match.groups(), fps))
                if len(blocks[-1]['times']) == 2:
                    expecting = 'text'
            elif blocks and expecting == 'text' and len(raw) > 1:
                codec = {179: 'cp1251', 177: 'cp1257'}.get(raw[0], 'cp1252')
                text = raw[1:].decode(codec, 'replace').strip()
                if text.startswith('#'):
                    text = f'<i>{text[1:]}</i>'
                blocks[-1]['lines'].append(text)
        return _needs([{'start': block['times'][0], 'end': block['times'][1], 'text': _from_html(block['lines'])}
                       for block in blocks if len(block['times']) == 2 and block['lines']])
    return read


register(Layout(
    id='TIMELINEASCII', name='Timeline ASCII (.asc)', extensions=('asc',),
    sniff=_sniff_timeline(_TIMELINE_TIME), read=_read_timeline(_TIMELINE_TIME, _frames_clock),
    se_class=('TimeLineAscii',), family='blocks', stage='first', binary=True, frames=True))

register(Layout(
    id='TIMELINEFOOTAGE', name='Timeline footage ASCII (.asc, film feet)', extensions=('asc',),
    sniff=_sniff_timeline(_FOOTAGE_TIME), read=_read_timeline(_FOOTAGE_TIME, _footage_seconds),
    se_class=('TimeLineFootageAscii',), family='blocks', stage='first', binary=True, frames=True))
