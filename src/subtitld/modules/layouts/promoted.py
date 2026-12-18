"""Batch A: the layouts Subtitld read only by their shape (modules.
generic_text) until each was given its own reader and writer here, so a
file of one is known by its own marks and saved again as it came:

- the tables: Subtitle Edit's CSV dialects (milliseconds, clocks with
  frames, two text columns, DaVinci Resolve's, Excel's, Nuendo's) and
  its two TSV ones;
- the lists of a time (or two) and the text on its line, or over the
  lines under it, in their many notations: whole seconds, minutes and
  seconds, frames after a colon or a dot, hundredths, milliseconds;
- the named ones: FAB Subtitler, PE2, Ulead, TitleExchange Pro,
  Pinnacle Impression, an nVivo transcript, whisper.cpp's console
  output, YouTube's transcripts and chapters, Avid's locators and
  Karaoke CDG Creator's syllables.

Subtitle Edit reads (and, but for Karaoke CDG Creator's, writes) each of
these; its classes are in each layout's `se_class`. Frames are counted at
the rate the file is opened or saved at (25 when nobody says), as Subtitle
Edit counts them; a frame past the second's last is read as the second's
end. Where a layout says only when a subtitle begins, each ends as Subtitle
Edit ends it: when the next begins, or after the time it takes to read.
"""
import csv
import io
import json
import math
import re

from subtitld.modules import markup
from subtitld.modules.layouts import Layout, common, register

FAMILY = 'promoted'

# Subtitle Edit's defaults where a layout leaves the end out: the gap kept
# before the next subtitle, the shortest and longest a subtitle shows for,
# and how long the last one shows when nothing says.
_GAP = 0.024
_SHORTEST = 1.0
_LONGEST = 8.0
_EMPTY_DEFAULT = 2.0


# ------------------------------------------------------------------ times

def _half_up(value):
    """`value` rounded to the nearest whole, halves away from zero (C#'s
    MidpointRounding.AwayFromZero, which Subtitle Edit counts frames with)."""
    return int(math.floor(value + 0.5)) if value >= 0 else -int(math.floor(-value + 0.5))


def _frames_time(hours, minutes, seconds, frames, fps):
    """Seconds of a clock whose last field is frames at `fps`; a frame
    past the second's last is the second's end, as Subtitle Edit has it."""
    millis = min(_half_up(int(frames) * 1000.0 / fps), 999)
    return common.rounded(int(hours) * 3600 + int(minutes) * 60 + int(seconds) + millis / 1000.0)


def _tc(text, fps):
    """Seconds of "HH:MM:SS:FF" (or with ".", ";" or "F" between)."""
    fields = [field for field in re.split(r'[:;.,F]', text.strip()) if field]
    if len(fields) != 4:
        raise ValueError(f'not a time: {text!r}')
    return _frames_time(*fields, fps)


def _frame_of(millis, fps):
    """The frame `millis` into a second falls on, never past the second's
    last (Subtitle Edit's MillisecondsToFramesMaxFrameRate)."""
    frames = _half_up(millis / (1000.0 / fps))
    return int(fps - 0.01) if frames >= fps else frames


def _hmsf(seconds, fps, separator=':', frame_separator=None, hour_digits=2):
    """`seconds` as "HH:MM:SS:FF", the frame never carried into the next
    second (how most of these writers count it)."""
    hours, minutes, secs, millis = common.split(seconds)
    frame_separator = separator if frame_separator is None else frame_separator
    return (f'{hours:0{hour_digits}d}{separator}{minutes:02d}{separator}{secs:02d}'
            f'{frame_separator}{_frame_of(millis, fps):02d}')


def _hmsf_carried(seconds, fps):
    """`seconds` as "HH:MM:SS:FF", a frame that rounds up to the next
    second carried into it (Subtitle Edit's ToHHMMSSFF)."""
    hours, minutes, secs, millis = common.split(seconds)
    frame = _half_up(millis / (1000.0 / fps))
    if frame >= int(round(fps)):
        hours, minutes, secs, _millis = common.split(int(seconds) + 1)
        frame = 0
    return f'{hours:02d}:{minutes:02d}:{secs:02d}:{frame:02d}'


def _duration_ssff(segment, fps):
    """A subtitle's length as "SS:FF" (the seconds within the minute), from
    its start and end each put on their frame first, as Subtitle Edit
    works it out."""
    def on_frame(seconds):
        hours, minutes, secs, millis = common.split(seconds)
        frame = _frame_of(millis, fps)
        return hours * 3600 + minutes * 60 + secs + min(_half_up(frame * 1000.0 / fps), 999) / 1000.0
    length = max(0.0, on_frame(segment['end']) - on_frame(segment['start']))
    _hours, _minutes, secs, millis = common.split(length)
    return f'{secs:02d}:{_frame_of(millis, fps):02d}'


def _hms_ms(seconds, fraction_separator='.'):
    """`seconds` as "HH:MM:SS.mmm"."""
    return common.clock(seconds, fraction='ms', fraction_separator=fraction_separator)


def _whole(seconds):
    """`seconds` to the whole second, halves up."""
    return int(math.floor(float(seconds) + 0.5))


def _split_seconds(total):
    hours, rest = divmod(int(total), 3600)
    minutes, secs = divmod(rest, 60)
    return hours, minutes, secs


def _ms_value(text):
    """Seconds of a count of milliseconds."""
    return common.rounded(int(text.strip().strip('"')) / 1000.0)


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
        while line and not line[0][0].strip():
            line.pop(0)
        while line and not line[-1][0].strip():
            line.pop()
        if line:
            line[0] = (line[0][0].lstrip(),) + line[0][1:]
            line[-1] = (line[-1][0].rstrip(),) + line[-1][1:]
            out.append(line)
    return out


def _tagged_lines(segment):
    """A subtitle's lines with its italics, bold and underline as <i>, <b>
    and <u>, as Subtitle Edit keeps them in a subtitle's text: the layouts
    that write a subtitle's text as it is write these tags."""
    out = []
    for line in _styled_lines(segment):
        text = ''
        for run, italic, bold, underline in line:
            names = [name for name, on in (('i', italic), ('b', bold), ('u', underline)) if on]
            text += ''.join(f'<{name}>' for name in names) + run + ''.join(f'</{name}>' for name in reversed(names))
        for name in 'ibu':
            text = text.replace(f'</{name}><{name}>', '')
        out.append(text)
    return out


def _tagged(segment, separator='\n'):
    return separator.join(_tagged_lines(segment))


def _plain(segment, separator='\n'):
    return common.joined(segment, separator)


def _read_text(lines):
    """Subtitld's text for a layout's text lines, the <i>, <b> and <u>
    tags Subtitle Edit leaves in them kept as styling."""
    if isinstance(lines, str):
        lines = lines.split('\n')
    return common.html_text('\n'.join(line.strip() for line in lines))


def _speaker(segment):
    """A subtitle's speaker, unless it is the one every subtitle has."""
    speaker = str(segment.get('speaker') or '').strip()
    return '' if speaker in ('', 'A') else speaker


# ------------------------------------------------------------------- ends

def _count(text):
    """The characters Subtitle Edit counts to time a text: its letters and
    spaces, no tags, no line breaks."""
    return len(markup.plain(text or '').replace('\r', '').replace('\n', ''))


def _optimal(text, per_second=15.0):
    """How long Subtitle Edit shows `text` when the file does not say:
    reading at 15 characters a second, a little longer for short texts,
    between one and eight seconds."""
    duration = _count(text) / per_second
    if duration < 1.4:
        duration *= 1.2
    elif duration < 1.68:
        duration = 1.68
    elif duration > 2.9:
        duration = max(2.9, duration * 0.96)
    return min(max(duration, _SHORTEST), _LONGEST)


def _until_next(segments, before=0.001, last=None, longest=None):
    """End each subtitle without one `before` the next begins; the last
    after `last(segment)` seconds (two by default). One longer than
    `longest` shows for its reading time instead."""
    for index, segment in enumerate(segments):
        if segment.get('end') is not None:
            continue
        if index + 1 < len(segments):
            end = segments[index + 1]['start'] - before
        else:
            end = segment['start'] + (last(segment) if last else _EMPTY_DEFAULT)
        if longest and end - segment['start'] > longest:
            end = segment['start'] + _optimal(segment['text'])
        segment['end'] = common.rounded(max(segment['start'], end))
    return segments


def _reading_time(segments, extra=0.0, before=_GAP):
    """End each subtitle without one after its reading time (plus
    `extra`), never past the next one's start less `before`."""
    for index, segment in enumerate(segments):
        if segment.get('end') is not None:
            continue
        end = segment['start'] + _optimal(segment['text']) + extra
        if index + 1 < len(segments) and end >= segments[index + 1]['start']:
            end = segments[index + 1]['start'] - before
        segment['end'] = common.rounded(max(segment['start'], end))
    return segments


def _done(segments):
    if not segments:
        raise ValueError('no subtitles')
    return segments


# ------------------------------------------------------------- the shapes

# A line that starts like a time: the layouts below refuse a file with
# such a line where their own layout has none.
_TIMEISH = re.compile(r'^\s*[\[({#]?\s*\d{1,4}\s*[:.;]\s*\d\d')


def _nonempty(text):
    return [line for line in text.split('\n') if line.strip()]


def _blocks(text, header):
    """The file's lines under each line `header` matches: [(match, [the
    lines under it])], and the lines before the first (none in a file of
    the layout)."""
    blocks, before = [], []
    for line in text.split('\n'):
        match = header.match(line.rstrip('\r'))
        if match:
            blocks.append((match, []))
        elif blocks:
            blocks[-1][1].append(line)
        elif line.strip():
            before.append(line)
    return blocks, before


def _sniff_blocks(text, header, lines=(0, None), timeish=False, before=False):
    """True when the file is blocks under `header` lines, each with between
    `lines[0]` and `lines[1]` lines of text (blank lines not counted), no
    line of text looking like a time unless `timeish`, nothing before the
    first unless `before`."""
    blocks, ahead = _blocks(text, header)
    if not blocks or (ahead and not before):
        return False
    least, most = lines
    for _match, under in blocks:
        filled = [line for line in under if line.strip()]
        if len(filled) < least or (most is not None and len(filled) > most):
            return False
        if not timeish and any(_TIMEISH.match(line) for line in filled):
            return False
    return True


def _lines_under(under):
    return [line.strip() for line in under if line.strip()]


def _rising(starts):
    """True when each start is later than the one before: a log stamps
    lines by the second, two in the same second, where subtitles do not."""
    return all(later > earlier for earlier, later in zip(starts, starts[1:]))


def _starts_rise(lines, pattern):
    """True when the lines `pattern` matches start later each time (its
    first three groups hours, minutes, seconds)."""
    found = [pattern.match(line.strip()) for line in lines]
    return _rising([int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) for m in found if m])


def _register(**fields):
    fields.setdefault('family', FAMILY)
    fields.setdefault('stage', 'last')
    fields.setdefault('extensions', ('txt',))
    return register(Layout(**fields))


# ================================================================ tables

def _csv_rows(text, delimiter=','):
    return [row for row in csv.reader(io.StringIO(text), delimiter=delimiter) if any(field.strip() for field in row)]


def _csv_quote(value):
    return '"' + str(value).replace('"', '""') + '"'


def _is_int(value):
    return bool(re.fullmatch(r'\s*"?\d+"?\s*', value or ''))


_FRAMES_TC = re.compile(r'^\d\d:\d\d:\d\d:\d\d$')

# -------- Csv: "Number;Start time in milliseconds;End time in milliseconds;"Text""

_CSV_HEADER = 'Number;Start time in milliseconds;End time in milliseconds;"Text"'


def _sniff_csv(text, _extension):
    rows = _csv_rows(text, ';')
    if rows and [field.strip() for field in rows[0]][:3] == ['Number', 'Start time in milliseconds',
                                                              'End time in milliseconds']:
        rows = rows[1:]
    return bool(rows) and all(len(row) >= 4 and all(_is_int(field) for field in row[:3]) for row in rows)


def _read_csv(text, _fps):
    segments = []
    for row in _csv_rows(text, ';'):
        if len(row) >= 4 and all(_is_int(field) for field in row[:3]):
            segments.append({'start': _ms_value(row[1]), 'end': _ms_value(row[2]),
                             'text': _read_text(';'.join(row[3:]))})
    return _done(segments)


def _write_csv(segments, _fps):
    out = [_CSV_HEADER]
    for number, segment in enumerate(segments, 1):
        out.append(f'{number};{_half_up(segment["start"] * 1000)};{_half_up(segment["end"] * 1000)};'
                   f'{_csv_quote(_tagged(segment))}')
    return '\n'.join(out) + '\n'


_register(id='CSVMS', name='CSV of milliseconds, ";" between (number, start, end, text)', extensions=('csv',),
          sniff=_sniff_csv, read=_read_csv, write=_write_csv, se_class=('Csv',), stage='first')

# -------- Csv2: "Number,Start time (hh:mm:ss:ff),End time (hh:mm:ss:ff),"Text""

_CSV2_LINE = re.compile(r'^(\d+),(\d\d:\d\d:\d\d:\d\d),(\d\d:\d\d:\d\d:\d\d),(.*)$')
_CSV2_HEADER = 'Number,Start time (hh:mm:ss:ff),End time (hh:mm:ss:ff),"Text"'


def _csv2_records(text):
    """[(match, [text lines])]: a record's text runs on over the lines
    under it while its quote is open."""
    records, open_quote, stray = [], False, 0
    for line in text.split('\n'):
        match = _CSV2_LINE.match(line)
        if match:
            rest = match.group(4)
            records.append((match, [rest]))
            open_quote = rest.startswith('"') and not (len(rest) > 1 and rest.endswith('"'))
        elif line.strip():
            if open_quote and records:
                records[-1][1].append(line)
                open_quote = not line.rstrip().endswith('"')
            elif line.strip().replace(' ', '') != _CSV2_HEADER.replace(' ', ''):
                stray += 1
    return records, stray


def _sniff_csv2(text, _extension):
    records, stray = _csv2_records(text)
    return bool(records) and not stray


def _read_csv2(text, fps):
    records, _stray = _csv2_records(text)
    segments = [{'start': _tc(match.group(2), fps), 'end': _tc(match.group(3), fps),
                 'text': _read_text('\n'.join(lines).strip().strip('"'))} for match, lines in records]
    return _done(segments)


def _write_csv2(segments, fps):
    # Subtitle Edit writes the text between quotes as it is: a quote in it
    # is not doubled.
    out = [_CSV2_HEADER]
    for number, segment in enumerate(segments, 1):
        out.append(f'{number},{_hmsf(segment["start"], fps)},{_hmsf(segment["end"], fps)},"{_tagged(segment)}"')
    return '\n'.join(out) + '\n'


_register(id='CSVFRAMES', name='CSV of clocks with frames (number, start, end, text)', extensions=('csv',),
          sniff=_sniff_csv2, read=_read_csv2, write=_write_csv2, se_class=('Csv2',), stage='first', frames=True)

# -------- Csv3: "Start time (hh:mm:ss:ff),End time (hh:mm:ss:ff),"Line 1","Line 2""

_CSV3_HEADER = ['Start time (hh:mm:ss:ff)', 'End time (hh:mm:ss:ff)', 'Line 1', 'Line 2']


def _csv3_rows(text):
    rows = _csv_rows(text)
    if rows and [field.strip() for field in rows[0]] == _CSV3_HEADER:
        rows = rows[1:]
    return rows


def _sniff_csv3(text, _extension):
    rows = _csv3_rows(text)
    return bool(rows) and all(len(row) == 4 and _FRAMES_TC.match(row[0].strip()) and _FRAMES_TC.match(row[1].strip())
                              for row in rows)


def _read_csv3(text, fps):
    segments = [{'start': _tc(row[0], fps), 'end': _tc(row[1], fps), 'text': _read_text(row[2:4])}
                for row in _csv3_rows(text)]
    return _done(segments)


def _write_csv3(segments, fps):
    out = [','.join(f'"{name}"' if index > 1 else name for index, name in enumerate(_CSV3_HEADER))]
    for segment in segments:
        lines = _tagged_lines(segment) or ['']
        first, second = lines[0], ' '.join(lines[1:])
        out.append(f'{_hmsf(segment["start"], fps)},{_hmsf(segment["end"], fps)},{_csv_quote(first)},{_csv_quote(second)}')
    return '\n'.join(out) + '\n'


_register(id='CSVTWOLINES', name='CSV of clocks with frames and two text columns (start, end, line 1, line 2)',
          extensions=('csv',), sniff=_sniff_csv3, read=_read_csv3, write=_write_csv3, se_class=('Csv3',),
          stage='first', frames=True)

# -------- Csv4 and Csv5: "00:00:01:00,00:00:03:13,text", "///" between lines


def _sniff_short_csv(pattern):
    def sniff(text, _extension):
        rows = _csv_rows(text)
        return bool(rows) and all(len(row) in (2, 3) and pattern.match(row[0].strip()) and pattern.match(row[1].strip())
                                  for row in rows)
    return sniff


def _read_short_csv(text, fps):
    segments = []
    for line in _nonempty(text):
        start, _comma, rest = line.partition(',')
        end, _comma, words = rest.partition(',')
        words = words.replace('///', '\n').replace('"', '').strip()
        segments.append({'start': _tc(start.replace(' ', '').replace('-', ''), fps),
                         'end': _tc(end.replace(' ', '').replace('-', ''), fps), 'text': _read_text(words)})
    return _done(segments)


def _write_short_csv(frame_separator):
    def write(segments, fps):
        out = []
        for segment in segments:
            words = _tagged(segment, '///').replace('"', '')
            if ',' in words:
                words = f'"{words}"'
            out.append(f'{_hmsf(segment["start"], fps, frame_separator=frame_separator)},'
                       f'{_hmsf(segment["end"], fps, frame_separator=frame_separator)},{words}')
        return '\n'.join(out) + '\n'
    return write


_register(id='CSVSHORT', name='CSV of clocks with frames, no header ("///" between lines)', extensions=('csv',),
          sniff=_sniff_short_csv(_FRAMES_TC), read=_read_short_csv, write=_write_short_csv(':'),
          se_class=('Csv4',), stage='first', frames=True)
_register(id='CSVDOTFRAMES', name='CSV of clocks with frames after a dot, no header ("///" between lines)',
          extensions=('csv',), sniff=_sniff_short_csv(re.compile(r'^\d\d:\d\d:\d\d\.\d\d$')), read=_read_short_csv,
          write=_write_short_csv('.'), se_class=('Csv5',), stage='first', frames=True)

# -------- CsvDaVinci: "1","00:00:01:00","00:00:03:13","actor","text","False"


def _sniff_davinci(text, _extension):
    rows = _csv_rows(text)
    return bool(rows) and all(len(row) == 6 and _is_int(row[0]) and _FRAMES_TC.match(row[1].replace(';', ':'))
                              and _FRAMES_TC.match(row[2].replace(';', ':')) and row[5].strip().lower() in ('true', 'false')
                              for row in rows)


def _read_davinci(text, fps):
    segments = []
    for row in _csv_rows(text):
        segment = {'start': _tc(row[1], fps), 'end': _tc(row[2], fps), 'text': _read_text(row[4])}
        if row[3].strip():
            segment['speaker'] = row[3].strip()
        segments.append(segment)
    return _done(segments)


def _write_davinci(segments, fps):
    out = []
    for number, segment in enumerate(segments, 1):
        speaker = _speaker(segment).replace(',', ' ').replace('"', '')
        out.append(','.join(_csv_quote(field) for field in (
            number, _hmsf_carried(segment['start'], fps), _hmsf_carried(segment['end'], fps), speaker,
            _tagged(segment), 'False')))
    return '\n'.join(out) + '\n'


_register(id='CSVDAVINCI', name="DaVinci Resolve's subtitle CSV", extensions=('csv',), sniff=_sniff_davinci,
          read=_read_davinci, write=_write_davinci, se_class=('CsvDaVinci',), stage='first', frames=True)

# -------- CsvExcel: "Number","Start time","End time","Text","Actor","Forced"

_EXCEL_HEADER = ['number', 'start time', 'end time', 'text', 'actor', 'forced']


def _excel_time(text, fps):
    """"00:00:01.000" (a fraction of a second) or "00:00:01:00" (frames)."""
    text = text.strip()
    match = re.fullmatch(r'(\d+)[:;.,](\d+)[:;.,](\d+)([:;.,])(\d+)', text)
    if not match:
        raise ValueError(f'not a time: {text!r}')
    hours, minutes, seconds, mark, last = match.groups()
    if mark in ':;':
        return _frames_time(hours, minutes, seconds, last, fps)
    return common.rounded(int(hours) * 3600 + int(minutes) * 60 + int(seconds) + int(last[:3].ljust(3, '0')) / 1000.0)


def _sniff_excel(text, _extension):
    rows = _csv_rows(text)
    return bool(rows) and [field.strip().lower() for field in rows[0][:6]] == _EXCEL_HEADER


def _read_excel(text, fps):
    segments = []
    for row in _csv_rows(text)[1:]:
        if len(row) < 3:
            continue
        segment = {'start': _excel_time(row[1], fps), 'end': _excel_time(row[2], fps),
                   'text': _read_text(row[3] if len(row) > 3 else '')}
        if len(row) > 4 and row[4].strip():
            segment['speaker'] = row[4].strip()
        segments.append(segment)
    return _done(segments)


def _write_excel(segments, _fps):
    out = [','.join(_csv_quote(name) for name in ('Number', 'Start time', 'End time', 'Text', 'Actor', 'Forced'))]
    for number, segment in enumerate(segments, 1):
        out.append(','.join(_csv_quote(field) for field in (
            number, _hms_ms(segment['start']), _hms_ms(segment['end']), _tagged(segment), _speaker(segment), 'False')))
    return '\n'.join(out) + '\n'


_register(id='CSVEXCEL', name="CSV for Excel (number, start, end, text, actor, forced)", extensions=('csv',),
          sniff=_sniff_excel, read=_read_excel, write=_write_excel, se_class=('CsvExcel',), stage='first')

# -------- CsvNuendo: "Character","Timecode In","Timecode Out","Dialogue"

_NUENDO_HEADER = ['character', 'timecode in', 'timecode out', 'dialogue']


def _sniff_nuendo(text, _extension):
    rows = _csv_rows(text)
    return (len(rows) > 1 and [field.strip().lower() for field in rows[0][:4]] == _NUENDO_HEADER
            and all(len(row) >= 3 and re.fullmatch(r'\d+:\d+:\d+:\d+', row[1].strip()) for row in rows[1:]))


def _read_nuendo(text, fps):
    segments = []
    for row in _csv_rows(text)[1:]:
        segment = {'start': _tc(row[1], fps), 'end': _tc(row[2], fps), 'text': _read_text(row[3] if len(row) > 3 else '')}
        if row[0].strip():
            segment['speaker'] = row[0].strip()
        segments.append(segment)
    return _done(segments)


def _write_nuendo(segments, fps):
    out = ['"Character","Timecode In","Timecode Out","Dialogue"']
    for segment in segments:
        words = _tagged(segment)
        speaker = _speaker(segment).replace(',', ' ').replace('"', '')
        out.append(f'{_csv_quote(speaker) if speaker else ""},{_hmsf_carried(segment["start"], fps)},'
                   f'{_hmsf_carried(segment["end"], fps)},{_csv_quote(words) if words else ""}')
    return '\n'.join(out) + '\n'


_register(id='CSVNUENDO', name="Nuendo's dialogue CSV (character, timecode in, timecode out, dialogue)",
          extensions=('csv',), sniff=_sniff_nuendo, read=_read_nuendo, write=_write_nuendo, se_class=('CsvNuendo',),
          stage='first', frames=True)

# -------- Tsv1 and Tsv2: milliseconds, a tab between


def _tsv_records(text, columns):
    """[(fields)] of a TSV of `columns` columns, the first all counts of
    milliseconds but the last (the text); a header line first is left out."""
    records = []
    for index, line in enumerate(_nonempty(text)):
        fields = line.split('\t', columns - 1)
        if len(fields) == columns and all(_is_int(field) for field in fields[:-1]):
            records.append(fields)
        elif index or not line.lower().replace('"', '').startswith(('number\t', 'start time')):
            return None
    return records


def _sniff_tsv(columns):
    def sniff(text, _extension):
        return bool(_tsv_records(text, columns))
    return sniff


def _read_tsv(columns):
    def read(text, _fps):
        segments = [{'start': _ms_value(fields[-3]), 'end': _ms_value(fields[-2]),
                     'text': _read_text(fields[-1].strip().strip('"'))} for fields in _tsv_records(text, columns) or []]
        return _done(segments)
    return read


def _write_tsv(columns):
    def write(segments, _fps):
        head = ['Start time in milliseconds', 'End time in milliseconds', 'Text']
        out = ['\t'.join((['Number'] if columns == 4 else []) + head)]
        for number, segment in enumerate(segments, 1):
            fields = [str(_half_up(segment['start'] * 1000)), str(_half_up(segment['end'] * 1000)),
                      _tagged(segment, ' ').replace('\t', ' ')]
            out.append('\t'.join(([str(number)] if columns == 4 else []) + fields))
        return '\n'.join(out) + '\n'
    return write


_register(id='TSVNUMBERED', name='TSV of milliseconds (number, start, end, text)', extensions=('tsv',),
          sniff=_sniff_tsv(4), read=_read_tsv(4), write=_write_tsv(4), se_class=('Tsv1',), stage='first')
_register(id='TSVMS', name='TSV of milliseconds (start, end, text)', extensions=('tsv',),
          sniff=_sniff_tsv(3), read=_read_tsv(3), write=_write_tsv(3), se_class=('Tsv2',), stage='first')


# ================================================== named tools' text exports

# -------- Avid's locators: "\t01:00:00:00\tA1\tblack\tthe text"

_AVID_LOCATOR = re.compile(r'^\t(\d\d:\d\d:\d\d:\d\d)\t([A-Z]\d)\t([a-z]{3,8})\t(.*)$')
_AVID_START = re.compile(r'^\t\d\d:\d\d:\d\d:\d\d\tstart\s*$')


def _sniff_avid_locators(text, _extension):
    lines = _nonempty(text)
    return (any(_AVID_LOCATOR.match(line.rstrip()) for line in lines)
            and all(_AVID_LOCATOR.match(line.rstrip()) or _AVID_START.match(line) for line in lines))


def _read_avid_locators(text, fps):
    segments = []
    for line in _nonempty(text):
        match = _AVID_LOCATOR.match(line.rstrip())
        if match and match.group(4).strip() and not re.fullmatch(r'[\d.:,\s]+', match.group(4)):
            segments.append({'start': _tc(match.group(1), fps), 'text': _read_text(match.group(4))})
    # Each shows for as long as it takes to read at 25 characters a second
    # (a second at least), never into the next (FixShortDisplayTimes).
    for index, segment in enumerate(_done(segments)):
        end = segment['start'] + max(_SHORTEST, _count(segment['text']) / 25.0)
        if index + 1 < len(segments):
            end = min(end, segments[index + 1]['start'] - _GAP)
        segment['end'] = common.rounded(max(segment['start'], end))
    return segments


def _write_avid_locators(segments, fps):
    out = []
    for index, segment in enumerate(segments):
        time = _hmsf_carried(segment['start'], fps)
        if not index:
            out.append(f'\t{time}\tstart')
        out.append(f'\t{time}\tA1\tblack\t{_plain(segment, " ")}')
    return '\n'.join(out) + '\n'


_register(id='AVIDLOCATORS', name="Avid's locators (a time, a track, a colour and a comment a line)",
          sniff=_sniff_avid_locators, read=_read_avid_locators, write=_write_avid_locators,
          se_class=('AvidLocationMarkers',), stage='first', frames=True, kind='markers')

# -------- FAB Subtitler: "00:00:01:00  00:00:03:13", the text under it

_FAB = re.compile(r'^(\d\d:\d\d:\d\d:\d\d)  (\d\d:\d\d:\d\d:\d\d)\s*$')


def _read_timed_blocks(header, start_group=1, end_group=2):
    """A reader of blocks under a line of start and end, in frames."""
    def read(text, fps):
        blocks, _before = _blocks(text, header)
        return _done([{'start': _tc(match.group(start_group), fps), 'end': _tc(match.group(end_group), fps),
                       'text': _read_text(_lines_under(under))} for match, under in blocks])
    return read


def _write_fab(segments, fps):
    return ''.join(f'{_hmsf(segment["start"], fps)}  {_hmsf(segment["end"], fps)}\n{_plain(segment)}\n\n'
                   for segment in segments)


_register(id='FABSUBTITLER', name='FAB Subtitler text', sniff=lambda text, _ext: _sniff_blocks(text, _FAB, (1, None)),
          read=_read_timed_blocks(_FAB), write=_write_fab, se_class=('FabSubtitler',), frames=True)

# -------- nVivo: "00:01<tab>SPEAKER:<tab>the text"

_NVIVO = re.compile(r'^(?:(\d{1,2}):)?(\d\d):(\d\d)\t([^\t]+:)\t(.*)$')


def _sniff_nvivo(text, _extension):
    lines = _nonempty(text)
    return bool(lines) and all(_NVIVO.match(line.strip()) for line in lines)


def _read_nvivo(text, _fps):
    segments = []
    for line in _nonempty(text):
        hours, minutes, seconds, speaker, words = _NVIVO.match(line.strip()).groups()
        segment = {'start': float(int(hours or 0) * 3600 + int(minutes) * 60 + int(seconds)), 'text': _read_text(words)}
        speaker = speaker.rstrip(':').strip()
        # Subtitle Edit writes "UNKNOWN1" for a subtitle no one is said to speak.
        if speaker and not re.fullmatch(r'UNKNOWN\d*', speaker):
            segment['speaker'] = speaker
        segments.append(segment)
    return _until_next(_done(segments), last=lambda _segment: _EMPTY_DEFAULT, longest=_LONGEST)


def _write_nvivo(segments, _fps):
    out = []
    for segment in segments:
        hours, minutes, seconds = _split_seconds(segment['start'])
        time = f'{hours}:{minutes:02d}:{seconds:02d}' if hours else f'{minutes:02d}:{seconds:02d}'
        speaker = _speaker(segment).replace('\t', ' ')
        speaker = f'{speaker}:' if speaker and not speaker.endswith(':') else (speaker or 'UNKNOWN1:')
        out.append(f'{time}\t{speaker}\t{_tagged(segment, " ")}')
    return '\n'.join(out) + '\n'


_register(id='NVIVO', name='nVivo transcript', sniff=_sniff_nvivo, read=_read_nvivo, write=_write_nvivo,
          se_class=('NVivoTranscript',), kind='transcript')

# -------- PE2: "#PE2 Format file", start and text on a line, the end under

_PE2_START = re.compile(r'^(\d\d:\d\d:\d\d:\d\d) (.*)$')
_PE2_END = re.compile(r'^(\d\d:\d\d:\d\d:\d\d)\s*$')


def _sniff_pe2(text, _extension):
    lines = _nonempty(text)
    return bool(lines) and lines[0].startswith('#PE2') and any(_PE2_START.match(line) for line in lines)


def _read_pe2(text, fps):
    segments, current = [], None
    for line in text.split('\n'):
        line = line.rstrip()
        start, end = _PE2_START.match(line), _PE2_END.match(line)
        if start:
            if current is not None:
                segments.append(current)
            current = {'start': _tc(start.group(1), fps), 'end': None, 'lines': [start.group(2).replace('//', '\n')]}
        elif end and current is not None:
            current['end'] = _tc(end.group(1), fps)
            segments.append(current)
            current = None
        elif current is not None and line.strip():
            current['lines'].append(line.replace('//', '\n'))
    if current is not None:
        segments.append(current)
    for segment in segments:
        segment['text'] = _read_text('\n'.join(segment.pop('lines')))
    return _until_next(_done(segments), before=_GAP, last=lambda _segment: 3.0)


def _write_pe2(segments, fps):
    out = ['#PE2 Format file']
    for segment in segments:
        out.append(f'{_hmsf_carried(segment["start"], fps)} {_tagged(segment, "//")}')
        out.append(_hmsf_carried(segment['end'], fps))
    return '\n'.join(out) + '\n'


_register(id='PE2', name='PE2', sniff=_sniff_pe2, read=_read_pe2, write=_write_pe2, se_class=('Pe2',),
          stage='first', frames=True)

# -------- Pinnacle Impression: "#INPOINT OUTPOINT PATH", frames at 30

_PINNACLE_RULE = '-' * 49
_PINNACLE = re.compile(r'^(\d\d:\d\d:\d\d:\d\d) (\d\d:\d\d:\d\d:\d\d) (.*)$')


def _sniff_pinnacle(text, _extension):
    return '#INPOINT OUTPOINT PATH' in text and any(_PINNACLE.match(line) for line in text.split('\n'))


def _read_pinnacle(text, _fps):
    segments = []
    for line in text.split('\n'):
        line = line.rstrip()
        match = _PINNACLE.match(line)
        if match:
            segments.append({'start': _tc(match.group(1), 30.0), 'end': _tc(match.group(2), 30.0),
                             'lines': [match.group(3)]})
        elif line.strip('-').strip() and not line.startswith('#') and segments:
            segments[-1]['lines'].append(line)
    for segment in segments:
        segment['text'] = _read_text(segment.pop('lines'))
    return _done(segments)


def _pinnacle_time(seconds):
    # Thirtieths of a second, cut (not rounded) to the frame.
    hours, minutes, secs, millis = common.split(seconds)
    return f'{hours:02d}:{minutes:02d}:{secs:02d}:{min(int(millis / (1000.0 / 30.0)), 29):02d}'


def _write_pinnacle(segments, _fps):
    out = [_PINNACLE_RULE, '#INPOINT OUTPOINT PATH', _PINNACLE_RULE]
    out += [f'{_pinnacle_time(segment["start"])} {_pinnacle_time(segment["end"])} {_plain(segment)}' for segment in segments]
    out.append(_PINNACLE_RULE)
    return '\n'.join(out) + '\n'


_register(id='PINNACLE', name='Pinnacle Impression', sniff=_sniff_pinnacle, read=_read_pinnacle, write=_write_pinnacle,
          se_class=('PinnacleImpression',), stage='first')

# -------- TitleExchange Pro: "00:00:01:00,<tab>00:00:03:13,<tab>text", "@Italic@" around italics

_TITLE_EXCHANGE = re.compile(r'^(\d\d:\d\d:\d\d:\d\d),\t ?(\d\d:\d\d:\d\d:\d\d),\t ?(.*)$')


def _sniff_title_exchange(text, _extension):
    lines = _nonempty(text)
    return bool(lines) and all(_TITLE_EXCHANGE.match(line.replace('       ', '\t')) for line in lines)


def _read_title_exchange(text, fps):
    segments = []
    for line in _nonempty(text):
        match = _TITLE_EXCHANGE.match(line.replace('       ', '\t'))
        words = match.group(3).strip().replace('//', '\n')
        # "@Italic@" opens italics and closes them, by turns.
        parts = words.split('@Italic@')
        words = ''.join(part + (('<i>' if index % 2 == 0 else '</i>') if index + 1 < len(parts) else '')
                        for index, part in enumerate(parts))
        if words.count('<i>') > words.count('</i>'):
            words += '</i>'
        segments.append({'start': _tc(match.group(1), fps), 'end': _tc(match.group(2), fps), 'text': _read_text(words)})
    return _done(segments)


def _write_title_exchange(segments, fps):
    out = []
    for segment in segments:
        words = '//'.join(line.replace('<i>', '@Italic@').replace('</i>', '@Italic@') for line in _tagged_lines(segment))
        words = re.sub(r'</?[bu]>', '', words)
        out.append(f'{_hmsf(segment["start"], fps)},\t{_hmsf(segment["end"], fps)},\t{words}')
    return '\n'.join(out) + '\n'


_register(id='TITLEEXCHANGE', name='TitleExchange Pro', sniff=_sniff_title_exchange, read=_read_title_exchange,
          write=_write_title_exchange, se_class=('TitleExchangePro',), stage='first', frames=True)

# -------- Ulead: "#Ulead subtitle format", "#0 00;00;01;00 00;00;03;13", frames at 25

_ULEAD = re.compile(r'^#\d+ (\d\d;\d\d;\d\d;\d\d) (\d\d;\d\d;\d\d;\d\d)')


def _sniff_ulead(text, _extension):
    lines = _nonempty(text)
    return (bool(lines) and (lines[0].strip() == '#Ulead subtitle format' or '#Subtitle text begin' in text)
            and any(_ULEAD.match(line) for line in lines))


def _read_ulead(text, _fps):
    segments = []
    for line in text.split('\n'):
        line = line.rstrip().rstrip('\u0d00')
        match = _ULEAD.match(line)
        if match:
            segments.append({'start': _tc(match.group(1), 25.0), 'end': _tc(match.group(2), 25.0), 'lines': []})
        elif line.strip() and not line.startswith('#') and segments:
            segments[-1]['lines'].append(line)
    for segment in segments:
        segment['text'] = _read_text(segment.pop('lines'))
    return _done(segments)


def _ulead_time(seconds):
    # Twenty-fifths of a second, cut to the frame.
    hours, minutes, secs, millis = common.split(seconds)
    return f'{hours:02d};{minutes:02d};{secs:02d};{millis // 40:02d}'


def _write_ulead(segments, _fps):
    out = ['#Ulead subtitle format', '', '#Subtitle stream attribute begin', '#FR:25.00', '#Subtitle stream attribute end',
           '', '#Subtitle text begin']
    for index, segment in enumerate(segments):
        out.append(f'#{index} {_ulead_time(segment["start"])} {_ulead_time(segment["end"])}')
        out.append(_plain(segment))
    out += ['#Subtitle text end', '#Subtitle text attribute begin', f'#/R:1,{len(segments)} /FP:8  /FS:24',
            '#Subtitle text attribute end']
    return '\n'.join(out) + '\n'


_register(id='ULEAD', name='Ulead subtitle format', sniff=_sniff_ulead, read=_read_ulead, write=_write_ulead,
          se_class=('UleadSubtitleFormat',), stage='first')

# -------- whisper.cpp's console: "[00:00:01,000 --> 00:00:03,520]   text"

_WHISPER = re.compile(r'^\[((?:\d\d:)?\d\d:\d\d[.,]\d{3}) --> ((?:\d\d:)?\d\d:\d\d[.,]\d{3})\]\s*(.*)$')


def _sniff_whisper(text, _extension):
    lines = _nonempty(text)
    return bool(lines) and all(_WHISPER.match(line.strip()) for line in lines)


def _whisper_time(text):
    return common.parse_clock(text.replace('.', ','), frames=False)


def _read_whisper(text, _fps):
    segments = []
    for line in _nonempty(text):
        start, end, words = _WHISPER.match(line.strip()).groups()
        if words.strip():
            segments.append({'start': _whisper_time(start), 'end': _whisper_time(end), 'text': _read_text(words)})
    return _done(segments)


def _write_whisper(segments, _fps):
    return ''.join(f'[{common.clock(segment["start"])} --> {common.clock(segment["end"])}]   {_plain(segment, " ")}\n\n'
                   for segment in segments)


_register(id='WHISPERRAW', name="whisper.cpp's console output", sniff=_sniff_whisper, read=_read_whisper,
          write=_write_whisper, se_class=('WhisperRaw',), stage='first', kind='transcript')

# -------- YouTube's transcripts and chapters


def _youtube_time(seconds):
    """"m:ss", "h:mm:ss" past an hour: how YouTube shows a time."""
    hours, minutes, secs = _split_seconds(seconds)
    return f'{hours}:{minutes:02d}:{secs:02d}' if hours else f'{minutes}:{secs:02d}'


# The times YouTube writes: minutes and seconds, the hours first (not
# padded, never 0) past an hour.
_YT_TIME = r'(?:([1-9]\d?):(\d\d)|(\d{1,3})):(\d\d)'


def _yt_seconds(match, first=1):
    hours, hour_minutes, minutes, seconds = match.group(first, first + 1, first + 2, first + 3)
    return float(int(hours or 0) * 3600 + int(hour_minutes or minutes) * 60 + int(seconds))


_YT_LINE = re.compile(rf'^(?:\*\*)?{_YT_TIME}(?:\*\*)?\s*$')


def _sniff_youtube_transcript(text, _extension):
    return _sniff_blocks(text, _YT_LINE, (1, None))


def _read_youtube_transcript(text, _fps):
    blocks, _before = _blocks(text, _YT_LINE)
    segments = [{'start': _yt_seconds(match), 'text': _read_text(' '.join(_lines_under(under)))}
                for match, under in blocks if _lines_under(under)]
    return _reading_time(_done(segments))


def _write_youtube_transcript(segments, _fps):
    return ''.join(f'{_youtube_time(segment["start"])}\n{_plain(segment, " ")}\n' for segment in segments)


_register(id='YOUTUBETRANSCRIPT', name="YouTube's transcript (the time over the text)",
          sniff=_sniff_youtube_transcript, read=_read_youtube_transcript, write=_write_youtube_transcript,
          se_class=('YouTubeTranscript',), kind='transcript')

_YT_ONE_LINE = re.compile(rf'^{_YT_TIME} (.*\S.*)$')
# YouTube's chapters: "0:00 Intro", the first at 0:00 (as YouTube asks),
# a dash or colon after the time allowed.
_YT_CHAPTER = re.compile(rf'^{_YT_TIME}\s*[-–—:]?\s*(.*)$')


def _chapters(text):
    found = []
    for line in _nonempty(text):
        match = _YT_CHAPTER.match(line.strip())
        if not match:
            return None
        found.append((_yt_seconds(match), match.group(5).strip()))
    return found


def _sniff_youtube_chapters(text, _extension):
    found = _chapters(text)
    return (bool(found) and len(found) >= 3 and found[0][0] == 0.0
            and all(later[0] > earlier[0] for earlier, later in zip(found, found[1:])))


def _read_youtube_chapters(text, _fps):
    found = _chapters(text) or []
    # A chapter lasts until the next; the last, four seconds.
    return _done([{'start': start, 'end': found[index + 1][0] if index + 1 < len(found) else start + 4.0,
                   'text': _read_text(title)} for index, (start, title) in enumerate(found)])


_register(id='YOUTUBECHAPTERSTEXT', name="YouTube's chapters (read; written as YouTube chapters)",
          sniff=_sniff_youtube_chapters, read=_read_youtube_chapters, se_class=('YouTubeChapters',), kind='chapters')


def _sniff_youtube_one_line(text, _extension):
    lines = _nonempty(text)
    matches = [_YT_ONE_LINE.match(line.rstrip()) for line in lines]
    return bool(lines) and all(matches) and _rising([_yt_seconds(match) for match in matches])


def _read_youtube_one_line(text, _fps):
    segments = []
    for line in _nonempty(text):
        match = _YT_ONE_LINE.match(line.rstrip())
        segments.append({'start': _yt_seconds(match), 'text': _read_text(match.group(5))})
    return _reading_time(_done(segments))


def _write_youtube_one_line(segments, _fps):
    return ''.join(f'{_youtube_time(segment["start"])} {_plain(segment, " ")}\n' for segment in segments)


_register(id='YOUTUBETRANSCRIPTLINE', name="YouTube's transcript, a line each", sniff=_sniff_youtube_one_line,
          read=_read_youtube_one_line, write=_write_youtube_one_line, se_class=('YouTubeTranscriptOneLine',),
          kind='transcript')

# -------- Karaoke CDG Creator: "59.874 : 1:00.113 : syllable"

_KARAOKE = re.compile(r'^(\d+(?::\d+)?\.\d+) : (\d+(?::\d+)?\.\d+) : (.+)$')


def _karaoke_time(text):
    minutes, _colon, seconds = text.rpartition(':')
    return common.rounded(int(minutes or 0) * 60 + float(seconds))


def _sniff_karaoke(text, _extension):
    lines = _nonempty(text)
    return bool(lines) and all(_KARAOKE.match(line.rstrip()) for line in lines)


def _read_karaoke(text, _fps):
    # Each line a syllable, as its times say ("*" marks a syllable sung
    # long, "\n" a line's end in the song).
    segments = []
    for line in _nonempty(text):
        start, end, words = _KARAOKE.match(line.rstrip()).groups()
        words = words.replace('\\n', '\n').replace('* ', '').replace('*', '').strip()
        segments.append({'start': _karaoke_time(start), 'end': _karaoke_time(end), 'text': words})
    return _done(segments)


_register(id='KARAOKECDG', name="Karaoke CDG Creator's syllables", sniff=_sniff_karaoke, read=_read_karaoke,
          se_class=('KaraokeCdgCreatorText',))


# =========================================== nameless layouts ("Unknown N")

# -------- Unknown 1: "0:01 – 0:04 text", minutes and seconds, the text runs on

_DASHED_LINE = re.compile(r'^(\d+):(\d\d) – (\d+):(\d\d) (.*)$')
_DASHED_ALONE = re.compile(r'^(\d+):(\d\d) – (\d+):(\d\d)\s*$')


def _minutes_seconds(minutes, seconds):
    return float(int(minutes) * 60 + int(seconds))


def _minutes_time(seconds, rounded=True):
    """`seconds` as "m:ss", the minutes counted on past the hour."""
    total = _whole(seconds) if rounded else int(seconds)
    return f'{total // 60}:{total % 60:02d}'


def _sniff_dashed_line(text, _extension):
    return _sniff_blocks(text, _DASHED_LINE, (0, None)) and not _DASHED_ALONE.search(text)


def _read_dashed_line(text, _fps):
    blocks, _before = _blocks(text, _DASHED_LINE)
    return _done([{'start': _minutes_seconds(*match.group(1, 2)), 'end': _minutes_seconds(*match.group(3, 4)),
                   'text': _read_text([match.group(5)] + _lines_under(under))} for match, under in blocks])


def _write_dashed_line(segments, _fps):
    return '\n'.join(f'{_minutes_time(segment["start"])} – {_minutes_time(segment["end"])} {_tagged(segment)}'
                     for segment in segments) + '\n'


_register(id='DASHEDMINUTES', name='Minutes and seconds with a dash between, the text after ("0:01 – 0:04 text")',
          sniff=_sniff_dashed_line, read=_read_dashed_line, write=_write_dashed_line, se_class=('UnknownSubtitle1',))

# -------- Unknown 40: "0:01 – 0:03", the text under it

_DASHED = re.compile(r'^(\d+):(\d\d) – (\d+):(\d\d)$')


def _read_dashed(text, _fps):
    blocks, _before = _blocks(text, _DASHED)
    return _done([{'start': _minutes_seconds(*match.group(1, 2)), 'end': _minutes_seconds(*match.group(3, 4)),
                   'text': _read_text(_lines_under(under))} for match, under in blocks])


def _write_dashed(segments, _fps):
    return ''.join(f'{_minutes_time(segment["start"], False)} – {_minutes_time(segment["end"], False)}\n{_plain(segment)}\n'
                   for segment in segments)


_register(id='DASHEDMINUTESBLOCK', name='Minutes and seconds with a dash between, the text under them',
          sniff=lambda text, _ext: _sniff_blocks(text, _DASHED, (1, None)), read=_read_dashed, write=_write_dashed,
          se_class=('UnknownSubtitle40',))

# -------- Unknown 7: "00:00:01:00 text", the end alone on a line with a tab after

_START_TEXT = re.compile(r'^(\d\d:\d\d:\d\d:\d\d) (.*)$')
_END_TAB = re.compile(r'^(\d\d:\d\d:\d\d:\d\d)\t\s*$')
_END_ALONE = re.compile(r'^(\d\d:\d\d:\d\d:\d\d)\s*$')


def _sniff_start_end_tab(text, _extension):
    lines = _nonempty(text)
    if not lines or not _START_TEXT.match(lines[0]) or not any(_END_TAB.match(line) for line in lines):
        return False
    expecting_end = False
    for line in lines:
        if _START_TEXT.match(line) and not expecting_end:
            expecting_end = True
        elif _END_TAB.match(line) or (_END_ALONE.match(line) and line is lines[-1]):
            if not expecting_end:
                return False
            expecting_end = False
        elif _TIMEISH.match(line) or not expecting_end:
            return False
    return True


def _read_start_end_tab(text, fps):
    segments, current = [], None
    for line in _nonempty(text):
        start, end = _START_TEXT.match(line), _END_TAB.match(line) or _END_ALONE.match(line)
        if start and current is None:
            current = {'start': _tc(start.group(1), fps), 'lines': [start.group(2)]}
        elif end and current is not None:
            current['end'] = _tc(end.group(1), fps)
            current['text'] = _read_text('\n'.join(current.pop('lines')))
            segments.append(current)
            current = None
        elif current is not None:
            current['lines'].append(line.replace('|', '\n'))
    return _done(segments)


def _write_start_end_tab(segments, fps):
    return ''.join(f'{_hmsf_carried(segment["start"], fps)} {_tagged(segment)}\n{_hmsf_carried(segment["end"], fps)}\t\n'
                   for segment in segments)


_register(id='STARTTEXTENDTAB', name='Frames, the start before the text, the end on a line of its own',
          sniff=_sniff_start_end_tab, read=_read_start_end_tab, write=_write_start_end_tab,
          se_class=('UnknownSubtitle7',), frames=True)

# -------- Unknown 53: "00:00:01:00 text", starts only, the text runs on

def _sniff_start_text(text, _extension):
    lines = _nonempty(text)
    if not lines or not _START_TEXT.match(lines[0]) or any(_END_TAB.match(line) for line in lines):
        return False
    # Not a pair of times with "->" or another time after the start.
    if any(re.match(r'[\s,;|=-]*(?:>|\d\d:\d\d)', match.group(2))
           for match in map(_START_TEXT.match, lines) if match):
        return False
    return all(_START_TEXT.match(line) or _END_ALONE.match(line) or not _TIMEISH.match(line) for line in lines)


def _read_start_text(text, fps):
    segments = []
    for line in _nonempty(text):
        line = line.strip()
        start, end = _START_TEXT.match(line), _END_ALONE.match(line)
        if start:
            segments.append({'start': _tc(start.group(1), fps), 'end': None, 'lines': [start.group(2)]})
        elif end and segments:
            segments[-1]['end'] = _tc(end.group(1), fps)
        elif segments:
            segments[-1]['lines'].append(line)
    for segment in segments:
        segment['text'] = _read_text('\n'.join(segment.pop('lines')).replace('\\M', '♪'))
    # The last shows for its reading time; the others until the next.
    segments = _done(segments)
    if segments[-1]['end'] is None:
        segments[-1]['end'] = common.rounded(segments[-1]['start'] + _optimal(segments[-1]['text']))
    return _until_next(segments)


def _write_start_text(segments, fps):
    return '\n'.join(f'{_hmsf(segment["start"], fps)} {_plain(segment).replace("♪", chr(92) + "M")}'
                     for segment in segments) + '\n'


_register(id='STARTTEXT', name='Frames, the start before the text (starts only)', sniff=_sniff_start_text,
          read=_read_start_text, write=_write_start_text, se_class=('UnknownSubtitle53',), frames=True)

# -------- Unknown 8 and 72: "00:00:01.000" over the text, starts only

_MS_ALONE = re.compile(r'^(\d\d):(\d\d):(\d\d)\.(\d{3})\s*$')


def _ms_alone_seconds(match):
    hours, minutes, seconds, millis = match.groups()
    return common.rounded(int(hours) * 3600 + int(minutes) * 60 + int(seconds) + int(millis) / 1000.0)


def _sniff_ms_alone(spaced):
    def sniff(text, _extension):
        if not _sniff_blocks(text, _MS_ALONE, (1, None)):
            return False
        blocks, _before = _blocks(text, _MS_ALONE)
        # Unknown 72 leaves a blank line after each subtitle, Unknown 8 none.
        gaps = [bool(under) and not under[-1].strip() for _match, under in blocks[:-1]]
        return all(gaps) if spaced else not any(gaps)
    return sniff


def _read_ms_alone(spaced):
    def read(text, _fps):
        blocks, _before = _blocks(text, _MS_ALONE)
        segments = _done([{'start': _ms_alone_seconds(match), 'text': _read_text(_lines_under(under))}
                          for match, under in blocks if _lines_under(under)])
        if spaced:
            # Its reading time and a tenth, never into the next.
            return _reading_time(segments, extra=0.1, before=0.001)
        return _until_next(segments, last=lambda _segment: 2.5)
    return read


def _write_ms_alone(spaced):
    def write(segments, _fps):
        out = '\n'.join(f'{_hms_ms(segment["start"])}\n{_tagged(segment)}' + ('\n' if spaced else '')
                        for segment in segments)
        return out.strip() + '\n'
    return write


_register(id='MSOVERTEXT', name='Milliseconds over the text (starts only)', sniff=_sniff_ms_alone(False),
          read=_read_ms_alone(False), write=_write_ms_alone(False), se_class=('UnknownSubtitle8',))
_register(id='MSOVERTEXTSPACED', name='Milliseconds over the text, a blank line after each (starts only)',
          sniff=_sniff_ms_alone(True), read=_read_ms_alone(True), write=_write_ms_alone(True),
          se_class=('UnknownSubtitle72',))

# -------- Unknown 10: {"language_code":"en","subtitles":[{"content":...,"start_time":ms,"end_time":ms}]}


def _subtitles_json(text):
    stripped = text.strip()
    if not stripped.startswith('{') or '"subtitles"' not in stripped or '"content"' not in stripped:
        return None
    try:
        data = json.loads(stripped)
    except ValueError:
        return None
    items = data.get('subtitles') if isinstance(data, dict) else None
    if not isinstance(items, list) or not items or not all(
            isinstance(item, dict) and {'content', 'start_time', 'end_time'} <= set(item) for item in items):
        return None
    return data


def _read_subtitles_json(text, _fps):
    data = _subtitles_json(text)
    if data is None:
        raise ValueError('not a list of subtitles in JSON')
    segments = []
    for item in data['subtitles']:
        words = re.sub(r'\s*<br\s*/?>\s*', '\n', str(item['content']), flags=re.I)
        segments.append({'start': common.rounded(float(item['start_time']) / 1000.0),
                         'end': common.rounded(float(item['end_time']) / 1000.0), 'text': _read_text(words)})
    return _done(segments)


def _write_subtitles_json(segments, _fps):
    items = []
    for segment in segments:
        content = json.dumps(_tagged(segment, ' <br> '), ensure_ascii=False)
        items.append(f'{{"content":{content},"start_time":{_half_up(segment["start"] * 1000)},'
                     f'"end_time":{_half_up(segment["end"] * 1000)}}}')
    return '{"language_code":"en","subtitles":[' + ','.join(items) + ']}'


_register(id='JSONCONTENT', name='JSON of "content", "start_time" and "end_time" in milliseconds',
          sniff=lambda text, _ext: _subtitles_json(text) is not None, read=_read_subtitles_json,
          write=_write_subtitles_json, se_class=('UnknownSubtitle10',), stage='first')

# -------- Unknown 12: "1.00<tab><tab>3.52<tab><tab>", the text under it

_SECONDS_TABS = re.compile(r'^\s*(\d+\.\d\d)\t\t(\d+\.\d\d)\t*\s*$')


def _read_seconds_tabs(text, _fps):
    blocks, _before = _blocks(text, _SECONDS_TABS)
    return _done([{'start': common.rounded(float(match.group(1))), 'end': common.rounded(float(match.group(2))),
                   'text': _read_text(_lines_under(under))} for match, under in blocks])


def _write_seconds_tabs(segments, _fps):
    out = ''.join(f'{segment["start"]:.2f}\t\t{segment["end"]:.2f}\t\t\n{_tagged(segment)}\n\n' for segment in segments)
    return out.strip() + '\n'


_register(id='SECONDSTABS', name='Seconds and hundredths, two tabs between, the text under them',
          sniff=lambda text, _ext: _sniff_blocks(text, _SECONDS_TABS, (1, None)), read=_read_seconds_tabs,
          write=_write_seconds_tabs, se_class=('UnknownSubtitle12',))

# -------- Unknown 17: [HEADER] ... [BODY], "[1]", start, end, text with [I]italics[/I]

_SOFTITLER_HEADER = ('[HEADER]\nSUBTITLING_COMPANY=Softitler Net, Inc.\nTIME_FORMAT=NTSC\nCLIENT=UNIVERSAL\n'
                     'LANGUAGE=Finnish\nDATE=5/28/2007\nJOB_ID=89972\nJOB_TYPE=Feature\nTITLE=Notting Hill\n'
                     'SUBNAME=BD TRTL\nYEAR=1999\nDIGITAL_CINEMA=YES\n[/HEADER]\n[BODY]')
_BRACKET_NUMBER = re.compile(r'^\[(\d+)\]\s*$')
_TC_ALONE = re.compile(r'^(\d\d:\d\d:\d\d:\d\d)')


def _sniff_softitler(text, _extension):
    return '[HEADER]' in text and '[BODY]' in text and any(_BRACKET_NUMBER.match(line) for line in text.split('\n'))


def _read_softitler(text, fps):
    segments, current, expecting = [], None, None
    for line in text.split('\n'):
        line = line.replace('[L]', '').replace('[N]', '').rstrip()
        if _BRACKET_NUMBER.match(line):
            current = {'lines': []}
            segments.append(current)
            expecting = 'start'
        elif current is not None and expecting in ('start', 'end') and _TC_ALONE.match(line):
            current[expecting] = _tc(_TC_ALONE.match(line).group(1), fps)
            expecting = 'end' if expecting == 'start' else 'text'
        elif current is not None and expecting == 'text' and line.strip() and line.strip() != '[/BODY]':
            words = re.sub(r'\[(/?)i\]', r'<\1i>', line.replace('[/BODY]', ''), flags=re.I)
            current['lines'].append(words.replace('[P]', '').replace('[/P]', '').replace('\0', ''))
    segments = [segment for segment in segments if 'start' in segment and 'end' in segment]
    for segment in segments:
        segment['text'] = _read_text(segment.pop('lines'))
    return _done(segments)


def _write_softitler(segments, fps):
    out = [_SOFTITLER_HEADER]
    for number, segment in enumerate(segments, 1):
        words = _tagged(segment).replace('<i>', '[I]').replace('</i>', '[/I]')
        out.append(f'[{number}]\n{_hmsf(segment["start"], fps)}\n{_hmsf(segment["end"], fps)}\n{words}')
    out.append('[/BODY]')
    return '\n'.join(out) + '\n'


_register(id='SOFTITLER', name="Softitler's caption list ([HEADER], [BODY], numbered frames)",
          sniff=_sniff_softitler, read=_read_softitler, write=_write_softitler, se_class=('UnknownSubtitle17',),
          stage='first', frames=True)

# -------- Unknown 22: "#<tab>Appearance<tab>Caption", number, start, length, end

_APPEARANCE = re.compile(r'^\d+\t(\d\d:\d\d:\d\d:\d\d)\t\d\d:\d\d\t(\d\d:\d\d:\d\d:\d\d)\s*$')


def _sniff_appearance(text, _extension):
    lines = _nonempty(text)
    return bool(lines) and lines[0].split('\t')[:3] == ['#', 'Appearance', 'Caption'] and \
        _sniff_blocks(text, _APPEARANCE, (1, None), before=True)


def _write_appearance(segments, fps):
    out = '#\tAppearance\tCaption\t\n\n'
    for number, segment in enumerate(segments, 1):
        out += (f'{number}\t{_hmsf(segment["start"], fps)}\t{_duration_ssff(segment, fps)}\t{_hmsf(segment["end"], fps)}\n'
                f'{_plain(segment)}\n\n')
    return out


_register(id='APPEARANCE', name='Caption list of number, appearance, length and end ("#  Appearance  Caption")',
          sniff=_sniff_appearance, read=_read_timed_blocks(_APPEARANCE), write=_write_appearance,
          se_class=('UnknownSubtitle22',), stage='first', frames=True)

# -------- Unknown 29: "00:00:01:00<tab>00:00:03:13", the text under it

_TAB_TIMES = re.compile(r'^(\d\d:\d\d:\d\d:\d\d)\t(\d\d:\d\d:\d\d:\d\d)\s*$')


def _write_tab_times(segments, fps):
    return ''.join(f'{_hmsf(segment["start"], fps)}\t{_hmsf(segment["end"], fps)}\n{_plain(segment)}\n\n'
                   for segment in segments)


_register(id='TABTIMES', name='Frames, a tab between start and end, the text under them',
          sniff=lambda text, _ext: _sniff_blocks(text, _TAB_TIMES, (1, None)), read=_read_timed_blocks(_TAB_TIMES),
          write=_write_tab_times, se_class=('UnknownSubtitle29',), frames=True)

# -------- Unknown 30 (.asc): "@ headers", "1.", start, end, the text

_DOT_NUMBER = re.compile(r'^(\d+)\.\s*$')
_FRAMES_ALONE = re.compile(r'^(\d\d:\d\d:\d\d:\d\d)\s*$')


def _numbered_records(text, number, clock):
    """[{'times': [start, end], 'lines': [...]}] of blocks of a number
    line, a start and an end line (`clock`) and the text; None when a line
    is out of place."""
    records, expecting = [], None
    for line in text.split('\n'):
        line = line.rstrip()
        if number.match(line) and expecting in (None, 'text'):
            records.append({'times': [], 'lines': []})
            expecting = 'start'
        elif expecting in ('start', 'end') and clock.match(line):
            records[-1]['times'].append(clock.match(line).group(1))
            expecting = 'end' if expecting == 'start' else 'text'
        elif expecting == 'text':
            if line.strip():
                if _TIMEISH.match(line):
                    return None
                records[-1]['lines'].append(line)
        elif line.strip() and line.strip() != '@ headers':
            return None
    return records if records and expecting == 'text' else None


def _sniff_dot_numbered(text, _extension):
    records = _numbered_records(text, _DOT_NUMBER, _FRAMES_ALONE)
    return bool(records) and all(record['lines'] for record in records)


def _read_numbered(number, clock):
    def read(text, fps):
        records = _numbered_records(text, number, clock) or []
        return _done([{'start': _tc(record['times'][0], fps), 'end': _tc(record['times'][1], fps),
                       'text': _read_text(record['lines'])} for record in records if record['lines']])
    return read


def _write_dot_numbered(segments, fps):
    out = '@ headers\n\n' + ''.join(f'{number}.\n{_hmsf(segment["start"], fps)}\n{_hmsf(segment["end"], fps)}\n'
                                    f'{_tagged(segment)}\n\n' for number, segment in enumerate(segments, 1))
    return out.strip() + '\n'


_register(id='DOTNUMBEREDASC', name='Numbered captions ("1." over start and end in frames), .asc', extensions=('asc',),
          sniff=_sniff_dot_numbered, read=_read_numbered(_DOT_NUMBER, _FRAMES_ALONE), write=_write_dot_numbered,
          se_class=('UnknownSubtitle30',), stage='first', frames=True)

# -------- Unknown 64: "1", "0:00:01:00", "0:00:03:13", the text

_BARE_NUMBER = re.compile(r'^(\d{1,5})\s*$')
_HOUR_FRAMES_ALONE = re.compile(r'^(\d+:\d\d:\d\d:\d\d)\s*$')


def _sniff_bare_numbered(text, _extension):
    records = _numbered_records(text, _BARE_NUMBER, _HOUR_FRAMES_ALONE)
    # The hour is not padded: "0:00:01:00".
    return (bool(records) and all(record['lines'] for record in records)
            and any(len(time.split(':')[0]) == 1 for record in records for time in record['times']))


def _write_bare_numbered(segments, fps):
    out = ''.join(f'{number}\n{_hmsf(segment["start"], fps, hour_digits=1)}\n{_hmsf(segment["end"], fps, hour_digits=1)}\n'
                  f'{_tagged(segment)}\n\n' for number, segment in enumerate(segments, 1))
    return out.strip() + '\n'


_register(id='NUMBEREDHOURFRAMES', name='Numbered captions, start and end in frames on lines of their own ("0:00:01:00")',
          sniff=_sniff_bare_numbered, read=_read_numbered(_BARE_NUMBER, _HOUR_FRAMES_ALONE), write=_write_bare_numbered,
          se_class=('UnknownSubtitle64',), frames=True)

# -------- Unknown 54: start and end on lines of their own, the text, a blank line


def _start_end_records(text):
    records, current = [], None
    for line in text.split('\n'):
        line = line.strip()
        if _FRAMES_ALONE.match(line) and (current is None or not current['lines'] and len(current['times']) < 2):
            if current is None:
                current = {'times': [], 'lines': []}
                records.append(current)
            current['times'].append(line)
        elif not line:
            current = None
        elif current is not None and len(current['times']) == 2 and not _TIMEISH.match(line):
            current['lines'].append(line)
        else:
            return None
    return records or None


def _sniff_start_end_lines(text, _extension):
    records = _start_end_records(text)
    return bool(records) and all(len(record['times']) == 2 and record['lines'] for record in records)


def _read_start_end_lines(text, fps):
    return _done([{'start': _tc(record['times'][0], fps), 'end': _tc(record['times'][1], fps),
                   'text': _read_text(record['lines'])} for record in _start_end_records(text) or []
                  if len(record['times']) == 2])


def _write_start_end_lines(segments, fps):
    return ''.join(f'{_hmsf(segment["start"], fps)}\n{_hmsf(segment["end"], fps)}\n{_plain(segment)}\n\n'
                   for segment in segments)


_register(id='STARTENDLINES', name='Frames, start and end on lines of their own over the text',
          sniff=_sniff_start_end_lines, read=_read_start_end_lines, write=_write_start_end_lines,
          se_class=('UnknownSubtitle54',), frames=True)

# -------- Unknown 34: "00:00:01<tab>text", whole seconds, more lines after a tab

_SECONDS_TAB_TEXT = re.compile(r'^(\d\d):(\d\d):(\d\d)\t(\S.*)$')
_SECONDS_TAB_END = re.compile(r'^(\d\d):(\d\d):(\d\d)\t(.+)\t(\d\d):(\d\d):(\d\d)\s*$')


def _hms_seconds(hours, minutes, seconds):
    return float(int(hours) * 3600 + int(minutes) * 60 + int(seconds))


def _banker_time(seconds):
    """"HH:MM:SS", `seconds` rounded to the whole second (halves to even,
    as C#'s Math.Round)."""
    hours, minutes, secs = _split_seconds(round(float(seconds)))
    return f'{hours:02d}:{minutes:02d}:{secs:02d}'


def _sniff_tab_continued(start, refuse=None):
    def sniff(text, _extension):
        lines = _nonempty(text)
        if not lines or not start.match(lines[0]):
            return False
        for line in lines:
            if refuse and refuse.match(line.rstrip()):
                return False
            if not start.match(line.rstrip()) and not (line.startswith('\t') and not _TIMEISH.match(line)):
                return False
        return _starts_rise(lines, start)
    return sniff


def _read_seconds_tab(text, _fps):
    segments = []
    for line in _nonempty(text):
        match = _SECONDS_TAB_TEXT.match(line.rstrip())
        if match:
            segments.append({'start': _hms_seconds(*match.group(1, 2, 3)), 'lines': [match.group(4)]})
        elif segments:
            segments[-1]['lines'].append(line.strip())
    for segment in segments:
        segment['text'] = _read_text(segment.pop('lines'))
    segments = _done(segments)
    segments[-1]['end'] = common.rounded(segments[-1]['start'] + _optimal(segments[-1]['text']))
    return _until_next(segments)


def _write_seconds_tab(segments, _fps):
    out = []
    for segment in segments:
        lines = common.lines(segment) or ['']
        out.append(f'{_banker_time(segment["start"])}\t{lines[0]}')
        out += [f'\t{line}' for line in lines[1:]]
    return '\n'.join(out) + '\n'


_register(id='SECONDSTAB', name='Whole seconds, a tab, the text (starts only; more lines after a tab)',
          sniff=_sniff_tab_continued(_SECONDS_TAB_TEXT, _SECONDS_TAB_END), read=_read_seconds_tab,
          write=_write_seconds_tab, se_class=('UnknownSubtitle34',))

# -------- Unknown 59: "00:00:01<tab>text<tab>00:00:04", more lines after a tab


def _read_seconds_tab_end(text, _fps):
    segments = []
    for line in _nonempty(text):
        match = _SECONDS_TAB_END.match(line.rstrip())
        if match:
            segments.append({'start': _hms_seconds(*match.group(1, 2, 3)), 'end': _hms_seconds(*match.group(5, 6, 7)),
                             'lines': [match.group(4)]})
        elif segments:
            segments[-1]['lines'].append(line.strip())
    for segment in segments:
        segment['text'] = _read_text(segment.pop('lines'))
        if segment['end'] - segment['start'] > _LONGEST:
            segment['end'] = segment['start'] + _LONGEST
    return _done(segments)


def _write_seconds_tab_end(segments, _fps):
    out = []
    for segment in segments:
        lines = common.lines(segment) or ['']
        out.append(f'{_banker_time(segment["start"])}\t{lines[0]}\t{_banker_time(segment["end"])}')
        out += [f'\t{line}' for line in lines[1:]]
    return '\n'.join(out) + '\n'


_register(id='SECONDSTABEND', name='Whole seconds, the start, the text and the end with tabs between',
          sniff=_sniff_tab_continued(_SECONDS_TAB_END), read=_read_seconds_tab_end, write=_write_seconds_tab_end,
          se_class=('UnknownSubtitle59',))

# -------- Unknown 97: "00:00:01 text", more lines after two tabs, a blank line between

_SECONDS_SPACE_TEXT = re.compile(r'^(\d\d):(\d\d):(\d\d)[ \t]+(\S.*)$')


def _sniff_seconds_space(text, _extension):
    lines = _nonempty(text)
    if not lines or not re.match(r'^\d\d:\d\d:\d\d \S', lines[0]):
        return False
    return all(_SECONDS_SPACE_TEXT.match(line.rstrip()) or (line.startswith('\t') and not _TIMEISH.match(line))
               for line in lines) and _starts_rise(lines, _SECONDS_SPACE_TEXT)


def _read_seconds_space(text, _fps):
    segments = []
    for line in _nonempty(text):
        match = _SECONDS_SPACE_TEXT.match(line.rstrip())
        if match:
            segments.append({'start': _hms_seconds(*match.group(1, 2, 3)), 'lines': [match.group(4)]})
        elif segments:
            segments[-1]['lines'].append(line.strip())
    for segment in segments:
        segment['text'] = _read_text(segment.pop('lines'))
    # Each its reading time, cut where the next begins.
    return _reading_time(_done(segments), before=0.0)


def _write_seconds_space(segments, _fps):
    out = []
    for segment in segments:
        hours, minutes, seconds = _split_seconds(segment['start'])
        out.append(f'{hours:02d}:{minutes:02d}:{seconds:02d} ' + '\n\t\t'.join(_tagged_lines(segment)))
    return '\n\n'.join(out) + '\n'


_register(id='SECONDSSPACE', name='Whole seconds, a space, the text (starts only; more lines after two tabs)',
          sniff=_sniff_seconds_space, read=_read_seconds_space, write=_write_seconds_space,
          se_class=('UnknownSubtitle97',))

# -------- Unknown 106: "0:00:01<tab>text" and Unknown 47: "0:00:01:00<tab>text"

_HOUR_SECONDS_TAB = re.compile(r'^(\d):(\d\d):(\d\d)\t(.*)$')
_HOUR_FRAMES_TAB = re.compile(r'^(\d):(\d\d):(\d\d):(\d\d)\t(.*)$')


def _sniff_every_line(pattern):
    def sniff(text, _extension):
        lines = _nonempty(text)
        return bool(lines) and all(pattern.match(line.strip() + ('\t' if '\t' not in line.strip() else ''))
                                   for line in lines) and _starts_rise(lines, pattern)
    return sniff


def _read_hour_tab(frames):
    pattern = _HOUR_FRAMES_TAB if frames else _HOUR_SECONDS_TAB

    def read(text, fps):
        segments = []
        for line in _nonempty(text):
            match = pattern.match(line.strip() + ('\t' if '\t' not in line.strip() else ''))
            if not match:
                continue
            start = _frames_time(*match.group(1, 2, 3, 4), fps) if frames else _hms_seconds(*match.group(1, 2, 3))
            segments.append({'start': start, 'text': _read_text(match.groups()[-1])})
        return _until_next(_done(segments), longest=_LONGEST)
    return read


def _write_hour_tab(frames):
    def write(segments, fps):
        out = []
        for segment in segments:
            if frames:
                time = _hmsf(segment['start'], fps, hour_digits=1)
            else:
                hours, minutes, seconds = _split_seconds(segment['start'])
                time = f'{hours}:{minutes:02d}:{seconds:02d}'
            out.append(f'{time}\t{_tagged(segment, " ")}')
        return '\n'.join(out) + '\n'
    return write


_register(id='HOURSECONDSTAB', name='"0:00:01", a tab, the text (starts only)', sniff=_sniff_every_line(_HOUR_SECONDS_TAB),
          read=_read_hour_tab(False), write=_write_hour_tab(False), se_class=('UnknownSubtitle106',))
_register(id='HOURFRAMESTAB', name='"0:00:01:00" in frames, a tab, the text (starts only)',
          sniff=_sniff_every_line(_HOUR_FRAMES_TAB), read=_read_hour_tab(True), write=_write_hour_tab(True),
          se_class=('UnknownSubtitle47',), frames=True)

# -------- Unknown 48: "00:00:01.000 00:00:03.520 text"

_MS_PAIR_LINE = re.compile(r'^(\d\d:\d\d:\d\d\.\d{3}) (\d\d:\d\d:\d\d\.\d{3}) (.*)$')


def _read_ms_pair_line(text, _fps):
    segments = []
    for line in _nonempty(text):
        match = _MS_PAIR_LINE.match(line.rstrip())
        if match:
            segments.append({'start': common.parse_clock(match.group(1), frames=False),
                             'end': common.parse_clock(match.group(2), frames=False), 'text': _read_text(match.group(3))})
    return _done(segments)


def _write_ms_pair_line(segments, _fps):
    # No line end after the last: Subtitle Edit counts an empty line
    # against the file, ten times over, and would refuse a short one.
    return '\n'.join(f'{_hms_ms(segment["start"])} {_hms_ms(segment["end"])} {_plain(segment, " ")}'
                      for segment in segments)


_register(id='MSPAIRLINE', name='Start and end in milliseconds and the text, a subtitle a line',
          sniff=lambda text, _ext: bool(_nonempty(text)) and all(_MS_PAIR_LINE.match(line.rstrip()) for line in _nonempty(text)),
          read=_read_ms_pair_line, write=_write_ms_pair_line, se_class=('UnknownSubtitle48',))

# -------- Unknown 50: "00.00.01.00-00.00.03.13", two lines of text under it, "||" around italics

_DOTTED_PAIR = re.compile(r'^(\d\d\.\d\d\.\d\d\.\d\d)-(\d\d\.\d\d\.\d\d\.\d\d)$')


def _sniff_dotted_pair(text, _extension):
    blocks, before = _blocks(text, _DOTTED_PAIR)
    return bool(blocks) and not before and all(
        len([line for line in under if line.strip()]) <= 2 and not any(_TIMEISH.match(line) for line in under)
        for _match, under in blocks)


def _read_dotted_pair(text, fps):
    blocks, _before = _blocks(text, _DOTTED_PAIR)
    segments = []
    for match, under in blocks:
        # The two lines under the times are the text (the first may be
        # blank when there is one line); a line between "||" is italic.
        lines = [line.strip() for line in under[:2]]
        lines = [f'<i>{line.replace("||", "")}</i>' if line.startswith('||') else line for line in lines]
        segments.append({'start': _tc(match.group(1), fps), 'end': _tc(match.group(2), fps), 'text': _read_text(lines)})
    return _done(segments)


def _write_dotted_pair(segments, fps):
    out = '\n\n\n'
    for segment in segments:
        lines = common.lines(segment)
        if len(lines) > 2:
            lines = [' '.join(lines[:len(lines) - len(lines) // 2]), ' '.join(lines[len(lines) - len(lines) // 2:])]
        if common.italic(segment):
            lines = [f'||{line}||' for line in lines]
        if len(lines) < 2:
            lines = [''] + lines
        out += (f'{_hmsf(segment["start"], fps, separator=".")}-{_hmsf(segment["end"], fps, separator=".")}\n'
                + '\n'.join(lines) + '\n')
    return out + '\n'


_register(id='DOTTEDPAIR', name='Dotted frames, start-end, two lines of text under them ("||" around italics)',
          sniff=_sniff_dotted_pair, read=_read_dotted_pair, write=_write_dotted_pair, se_class=('UnknownSubtitle50',),
          frames=True)

# -------- Unknown 56: "0001<tab>start<tab>end", the text under it

_FOUR_DIGIT_TAB = re.compile(r'^\d{4}\t(\d\d:\d\d:\d\d[:.]\d\d)\t(\d\d:\d\d:\d\d[:.]\d\d)\s*$')


def _read_four_digit_tab(text, fps):
    segments = _read_timed_blocks(_FOUR_DIGIT_TAB)(text, fps)
    # "<" and ">" around italics, as Subtitle Edit reads this layout.
    for segment in segments:
        if '<' in segment['text'] and not re.search(r'</?[ibu]>', segment['text']):
            segment['text'] = segment['text'].replace('<', '<i>').replace('>', '</i>')
    return segments


def _write_four_digit_tab(segments, fps):
    return ''.join(f'{number:04d}\t{_hmsf(segment["start"], fps)}\t{_hmsf(segment["end"], fps)}\n{_plain(segment)}\n\n'
                   for number, segment in enumerate(segments, 1))


_register(id='FOURDIGITTAB', name='Four-digit number, start and end in frames with tabs between, the text under them',
          sniff=lambda text, _ext: _sniff_blocks(text, _FOUR_DIGIT_TAB, (1, None)), read=_read_four_digit_tab,
          write=_write_four_digit_tab, se_class=('UnknownSubtitle56',), frames=True)

# -------- Unknown 61: "00:00:01.00" (hundredths) over the text, starts only

_CS_ALONE = re.compile(r'^(\d\d):(\d\d):(\d\d)\.(\d\d)\s*$')


def _read_cs_alone(text, _fps):
    blocks, _before = _blocks(text, _CS_ALONE)
    segments = [{'start': common.rounded(_hms_seconds(*match.group(1, 2, 3)) + int(match.group(4)) / 100.0),
                 'text': _read_text(_lines_under(under))} for match, under in blocks]
    return _reading_time(_done(segments))


def _write_cs_alone(segments, _fps):
    out = ''
    for segment in segments:
        hours, minutes, secs, millis = common.split(segment['start'])
        out += f'{hours:02d}:{minutes:02d}:{secs:02d}.{millis // 10:02d}\n{_plain(segment)}\n\n'
    return out


_register(id='CSOVERTEXT', name='Hundredths over the text, a blank line after each (starts only)',
          sniff=lambda text, _ext: _sniff_blocks(text, _CS_ALONE, (1, None)), read=_read_cs_alone, write=_write_cs_alone,
          se_class=('UnknownSubtitle61',))

# -------- Unknown 63: "1:       00:00:01:00 00:00:03:13 02:13", the text under it

_COLON_NUMBERED = re.compile(r'^\d+:\s+(\d\d:\d\d:\d\d:\d\d) (\d\d:\d\d:\d\d:\d\d) \d\d:\d\d\s*$')


def _write_colon_numbered(segments, fps):
    out = '\n\n'.join(f'{number}:       {_hmsf(segment["start"], fps)} {_hmsf(segment["end"], fps)} '
                      f'{_duration_ssff(segment, fps)}\n{_tagged(segment)}' for number, segment in enumerate(segments, 1))
    return out + '\n'


_register(id='COLONNUMBERED', name='"1:" then start, end and length in frames, the text under them',
          sniff=lambda text, _ext: _sniff_blocks(text, _COLON_NUMBERED, (1, None)),
          read=_read_timed_blocks(_COLON_NUMBERED), write=_write_colon_numbered, se_class=('UnknownSubtitle63',),
          frames=True)

# -------- Unknown 66: "    1       00:00:01:00   00:00:03:13       02:13", the text under it

_SPACED_NUMBERED = re.compile(r'^\s*\d+\s+(\d\d:\d\d:\d\d:\d\d)\s+(\d\d:\d\d:\d\d:\d\d)\s+\d\d:\d\d\s*$')


def _write_spaced_numbered(segments, fps):
    out = ''.join(f'{str(number).rjust(5)}       {_hmsf(segment["start"], fps)}   {_hmsf(segment["end"], fps)}       '
                  f'{_duration_ssff(segment, fps)}\n{_tagged(segment)}\n\n' for number, segment in enumerate(segments, 1))
    return out.rstrip() + '\n'


_register(id='SPACEDNUMBERED', name='Number, start, end and length in frames spaced apart, the text under them',
          sniff=lambda text, _ext: _sniff_blocks(text, _SPACED_NUMBERED, (1, None)),
          read=_read_timed_blocks(_SPACED_NUMBERED), write=_write_spaced_numbered, se_class=('UnknownSubtitle66',),
          frames=True)

# -------- Unknown 68: a caption tool's ";»" header, the text over "00:00:01F00   00:00:03F13"

_CAPTION_LOG_HEADER = (
    ';» Video file: C:\\Documents and Settings\\video.mpg\n;» Last edited: 24 sept. 09 11:26\n'
    ';» Timing model: NTSC (30 fps)\n;» Drop frame timing: ON\n;» Number of captions: 1348\n'
    ';» Caption time codes: 10:00:02F00 - 11:32:07F00\n;» Video start time: 09:59:15F12 (Forced)\n'
    ';» Insertion disk created: NO\n;» Reading speed: 300\n;» Minimum display time: 30\n'
    ';» Maximum display time (sec.): 5\n;» Minimum erase time: 0\n;» Tab stop value: 4\n;» Sticky mode: OFF\n'
    ';» Right justification ragged left: OFF\n;» Parallelogram filter: OFF\n;» Coding standard: EIA-608\n'
    ';» "Bottom" row: 15\n;» Lines per caption: 15\n;» Characters per line: 32\n'
    ';» Default horizontal position: Center\n;» Default vertical position: Bottom\n;» Default mode: PopOn\n'
    ';» Captioning channel: 1\n\n;» DO NOT MODIFY THE FOLLOWING 3 LINES\n'
    ';»»10<210>10000001000000040?000?000100030000100?:?8;;:400685701001000100210<1509274\n'
    ';»»2000000000200500005>??????091000000014279616<6000000000000000000000000000000000000000000000000000000005000105=4641;?\n'
    ';»»0020??000000900<0<0<008000000000000<0<0<0080000000??00<0??000=200>1000;5=83<:;\n;»\n'
    ';» ************************************************************************')
_F_TIMES = re.compile(r'^(\d\d:\d\d:\d\dF\d\d)(?:\s+(\d\d:\d\d:\d\dF\d\d))?\s*$')


def _sniff_caption_log(text, _extension):
    lines = _nonempty(text)
    return bool(lines) and lines[0].startswith(';»') and any(_F_TIMES.match(line.strip()) for line in lines)


def _read_caption_log(text, fps):
    segments, words = [], []
    for line in text.split('\n'):
        line = line.strip()
        if (not segments and line.startswith(';')) or not line:
            if not line:
                words = []
            continue
        match = _F_TIMES.match(line)
        if match:
            start = _tc(match.group(1), fps)
            if segments and segments[-1]['end'] is None:
                segments[-1]['end'] = common.rounded(start - _GAP)
            body = '\n'.join(words)
            # ",b" over a caption sets it in italics, ",1" or ",12" at the top.
            if body.startswith(',b\n'):
                body = f'<i>{body[3:].strip()}</i>'
            elif body.startswith(',12\n') or body.startswith(',1\n'):
                body = '{\\an8}' + body.split('\n', 1)[1].strip()
            segments.append({'start': start, 'end': _tc(match.group(2), fps) if match.group(2) else None,
                             'text': _read_text(body) if not body.startswith('{') else body})
            words = []
        else:
            words.append(line.replace('|', '♪'))
    return _until_next(_done(segments))


def _write_caption_log(segments, fps):
    def time(seconds):
        return _hmsf(seconds, fps, frame_separator='F')
    out = [_CAPTION_LOG_HEADER, '']
    for segment in segments:
        words = _plain(segment).replace('♪', '|')
        if common.italic(segment):
            words = ',b\n' + words
        elif markup.alignment(str(segment.get('text') or '')) in (7, 8, 9):
            words = ',12\n' + words
        out.append(f'{words}\n  {time(segment["start"])}   {time(segment["end"])}\n')
    return '\n'.join(out).strip() + '\n'


_register(id='CAPTIONLOG', name='Caption log with a ";»" header, the text over "00:00:01F00" times',
          sniff=_sniff_caption_log, read=_read_caption_log, write=_write_caption_log, se_class=('UnknownSubtitle68',),
          stage='first', frames=True)

# -------- Unknown 74: "00:00:01" over the text, starts only

_HMS_ALONE = re.compile(r'^(\d\d):(\d\d):(\d\d)\s*$')


def _read_hms_alone(text, _fps):
    blocks, _before = _blocks(text, _HMS_ALONE)
    segments = [{'start': _hms_seconds(*match.groups()), 'text': _read_text(_lines_under(under))}
                for match, under in blocks if _lines_under(under)]
    return _until_next(_done(segments), last=lambda _segment: 2.5)


def _write_hms_alone(segments, _fps):
    out = ''
    for segment in segments:
        hours, minutes, secs = _split_seconds(_whole(segment['start']))
        out += f'{hours:02d}:{minutes:02d}:{secs:02d}\n{_tagged(segment)}\n'
    return out.strip() + '\n'


_register(id='HMSOVERTEXT', name='Whole seconds over the text ("00:00:01"; starts only)',
          sniff=lambda text, _ext: _sniff_blocks(text, _HMS_ALONE, (1, None)), read=_read_hms_alone,
          write=_write_hms_alone, se_class=('UnknownSubtitle74',))

# -------- Unknown 77: "00:00:01:00 -> 00:00:03:13", the text under it

_ARROW_FRAMES = re.compile(r'^(\d\d:\d\d:\d\d:\d\d)\s+->\s+(\d\d:\d\d:\d\d:\d\d)\s*$')


def _write_arrow_frames(segments, fps):
    return ''.join(f'{_hmsf_carried(segment["start"], fps)} -> {_hmsf_carried(segment["end"], fps)}\n{_plain(segment)}\n\n'
                   for segment in segments)


_register(id='ARROWFRAMES', name='Frames with "->" between, the text under them',
          sniff=lambda text, _ext: _sniff_blocks(text, _ARROW_FRAMES, (1, None)), read=_read_timed_blocks(_ARROW_FRAMES),
          write=_write_arrow_frames, se_class=('UnknownSubtitle77',), frames=True)

# -------- Unknown 85: "ISUBTITLES MASTER", numbers, "00:00:01 text", "\N" between lines

_MASTER_LINE = re.compile(r'^(\d\d):(\d\d):(\d\d) (.*)$')


def _sniff_master(text, _extension):
    lines = _nonempty(text)
    return bool(lines) and lines[0].strip() == 'ISUBTITLES MASTER' and any(_MASTER_LINE.match(line) for line in lines)


def _read_master(text, _fps):
    segments = []
    for line in _nonempty(text):
        match = _MASTER_LINE.match(line.rstrip())
        if match and not re.match(r'^\d\d:\d\d:\d\d \d\d:\d\d:\d\d', line):
            segments.append({'start': _hms_seconds(*match.group(1, 2, 3)),
                             'text': _read_text(match.group(4).strip().replace('\\N', '\n'))})
    segments = _done(segments)
    # Each its reading time; one that ends past the next's start ends
    # before it, one followed closely, when the next begins.
    for index, segment in enumerate(segments):
        end = segment['start'] + _optimal(segment['text'])
        if index + 1 < len(segments):
            following = segments[index + 1]['start']
            if following < end:
                end = following - _GAP
            elif following - segment['start'] < _LONGEST:
                end = following
        segment['end'] = common.rounded(max(segment['start'], end))
    return segments


def _write_master(segments, _fps):
    out = 'ISUBTITLES MASTER\n\n'
    for number, segment in enumerate(segments, 1):
        hours, minutes, secs = _split_seconds(_whole(segment['start']))
        out += f'{number}\n{hours:02d}:{minutes:02d}:{secs:02d} {_plain(segment, chr(92) + "N")}\n\n'
    return out + '[END]\n'


_register(id='ISUBTITLESMASTER', name='iSubtitles master ("ISUBTITLES MASTER", starts only)', sniff=_sniff_master,
          read=_read_master, write=_write_master, se_class=('UnknownSubtitle85',), stage='first')

# -------- Unknown 86: "[00.00.01] text", "|" between lines

_BRACKET_DOTTED = re.compile(r'^\[(\d\d)\.(\d\d)\.(\d\d)\] (.*)$')


def _read_bracket_dotted(text, _fps):
    segments = []
    for line in _nonempty(text):
        match = _BRACKET_DOTTED.match(line.strip())
        if match:
            segments.append({'start': _hms_seconds(*match.group(1, 2, 3)),
                             'text': _read_text(match.group(4).strip().replace('|', '\n'))})
    segments = _done(segments)
    for index, segment in enumerate(segments):
        end = segment['start'] + _optimal(segment['text'])
        if index + 1 < len(segments) and segments[index + 1]['start'] <= end:
            end = segments[index + 1]['start'] - _GAP
        segment['end'] = common.rounded(max(segment['start'], min(end, segment['start'] + _LONGEST)))
    return segments


def _write_bracket_dotted(segments, _fps):
    out = []
    for segment in segments:
        hours, minutes, secs = _split_seconds(segment['start'])
        out.append(f'[{hours:02d}.{minutes:02d}.{secs:02d}] {_plain(segment, " ")}')
    return '\n'.join(out) + '\n'


_register(id='BRACKETDOTTED', name='"[00.00.01] text", whole seconds in brackets (starts only)',
          sniff=lambda text, _ext: bool(_nonempty(text)) and all(_BRACKET_DOTTED.match(line.strip()) for line in _nonempty(text))
          and _starts_rise(_nonempty(text), _BRACKET_DOTTED),
          read=_read_bracket_dotted, write=_write_bracket_dotted, se_class=('UnknownSubtitle86',))

# -------- Unknown 88: "SPEAKER:", the time, the text

_SPEAKER_LINE = re.compile(r'^([^\W\d_][^:]*):\s*$')
_MINUTES_ALONE = re.compile(r'^(?:(\d{1,3}):)?(\d{1,3}):(\d\d)\s*$')


def _speaker_records(text):
    records, speaker = [], None
    for line in text.split('\n'):
        line = line.rstrip()
        if _SPEAKER_LINE.match(line) and (not records or records[-1]['lines'] or speaker is None):
            speaker = _SPEAKER_LINE.match(line).group(1)
        elif _MINUTES_ALONE.match(line) and speaker is not None:
            records.append({'speaker': speaker, 'time': _MINUTES_ALONE.match(line), 'lines': []})
            speaker = None
        elif line.strip():
            if not records or speaker is not None or _TIMEISH.match(line):
                return None
            records[-1]['lines'].append(line.strip())
    return records or None


def _sniff_speakers(text, _extension):
    records = _speaker_records(text)
    return bool(records) and all(record['lines'] for record in records)


def _read_speakers(text, _fps):
    segments = []
    for record in _speaker_records(text) or []:
        hours, minutes, seconds = record['time'].groups()
        segment = {'start': float(int(hours or 0) * 3600 + int(minutes) * 60 + int(seconds)),
                   'text': _read_text(record['lines'])}
        if record['speaker'].strip().upper() != 'UNKNOWN':
            segment['speaker'] = record['speaker'].strip()
        segments.append(segment)
    return _reading_time(_done(segments))


def _write_speakers(segments, _fps):
    return ''.join(f'{(_speaker(segment) or "UNKNOWN").upper()}:\n{_minutes_time(segment["start"], False)}\n'
                   f'{_plain(segment)}\n\n' for segment in segments)


_register(id='SPEAKERMINUTES', name='The speaker, minutes and seconds, the text (starts only)', sniff=_sniff_speakers,
          read=_read_speakers, write=_write_speakers, se_class=('UnknownSubtitle88',), kind='transcript')

# -------- Unknown 93: "[1.000 3.520] text", seconds, the text runs on

_BRACKET_SECONDS = re.compile(r'^\[(\d+\.\d+) +(\d+\.\d+)\]\s?(.*)$')


def _read_bracket_seconds(text, _fps):
    blocks, _before = _blocks(text, _BRACKET_SECONDS)
    return _done([{'start': common.rounded(float(match.group(1))), 'end': common.rounded(float(match.group(2))),
                   'text': _read_text([match.group(3)] + _lines_under(under))} for match, under in blocks])


def _write_bracket_seconds(segments, _fps):
    return ''.join(f'[{segment["start"]:.3f} {segment["end"]:.3f}] {_plain(segment)}\n' for segment in segments)


_register(id='BRACKETSECONDS', name='"[1.000 3.520] text": seconds in brackets, the text after',
          sniff=lambda text, _ext: _sniff_blocks(text, _BRACKET_SECONDS, (0, None)), read=_read_bracket_seconds,
          write=_write_bracket_seconds, se_class=('UnknownSubtitle93',))

# -------- Unknown 94: "0:01<tab>0:03<tab>text"

_MINUTES_TABS = re.compile(r'^(\d+):(\d\d)\t+(\d+):(\d\d)\t(.*)$')


def _read_minutes_tabs(text, _fps):
    segments = []
    for line in _nonempty(text):
        match = _MINUTES_TABS.match(line.strip())
        if match:
            segments.append({'start': _minutes_seconds(*match.group(1, 2)), 'end': _minutes_seconds(*match.group(3, 4)),
                             'text': _read_text(match.group(5))})
    return _done(segments)


def _write_minutes_tabs(segments, _fps):
    return ''.join(f'{_minutes_time(segment["start"], False)}\t{_minutes_time(segment["end"], False)}\t'
                   f'{_plain(segment, " ")}\n' for segment in segments)


_register(id='MINUTESTABS', name='Minutes and seconds, tabs between, a subtitle a line',
          sniff=lambda text, _ext: bool(_nonempty(text)) and all(_MINUTES_TABS.match(line.strip()) for line in _nonempty(text)),
          read=_read_minutes_tabs, write=_write_minutes_tabs, se_class=('UnknownSubtitle94',))
