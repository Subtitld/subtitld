"""Batch C: layouts of one subtitle a line, its times inline (and the
transcripts and chapter lists laid out so), and the layouts wrapped in RTF.

The first one here is the worked example for the others.

Most of these were worked out by Subtitle Edit from files people sent it,
and are known by its names for them ("Unknown 3"...). They are written as
it writes them, so a file saved here opens there; where it writes a time
as frames, the frames are its frames: rounded half up, and never the
second's last frame plus one (a time a hair before the next second keeps
its second).

The RTF ones are a text layout in a word processor's document: rtf.py
takes the text out (and puts it back in, as Subtitle Edit does), and the
text is read like any other here.
"""
from functools import lru_cache
import math
import re

from subtitld.modules import markup, microdvd
from subtitld.modules.layouts import Layout, common, register, rtf

# ------------------------------------------------------------------ shared


def _millis(seconds):
    return max(0, int(round(float(seconds) * 1000)))


def _frame(millis, fps):
    """Frames in `millis` (under a second) as Subtitle Edit counts them:
    rounded half up, at most the second's last frame."""
    return min(int(math.floor(millis * fps / 1000.0 + 0.5)), int(fps - 0.01))


def _parts(seconds):
    whole, millis = divmod(_millis(seconds), 1000)
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    return hours, minutes, secs, millis


def _hmsf(seconds, fps, separator=':', carry=False):
    """"HH:MM:SS<separator>FF". With `carry`, frames that round up to a
    whole second make it the next second (Subtitle Edit's ToHHMMSSFF);
    without, they stay the last frame (its MillisecondsToFramesMaxFrameRate)."""
    hours, minutes, secs, millis = _parts(seconds)
    if carry and round(millis * fps / 1000.0) >= fps - 0.001:
        hours, minutes, secs, _millis_ = _parts(int(seconds) + 1)
        frames = 0
    else:
        frames = _frame(millis, fps)
    return f'{hours:02d}:{minutes:02d}:{secs:02d}{separator}{frames:02d}'


def _clock_ms(seconds, separator='.'):
    hours, minutes, secs, millis = _parts(seconds)
    return f'{hours:02d}:{minutes:02d}:{secs:02d}{separator}{millis:03d}'


def _seconds(hours, minutes, secs, frames=0, fps=None, millis=0):
    """Seconds of a clock; `frames` counted at `fps` as Subtitle Edit does
    (never a whole second's worth)."""
    value = int(hours) * 3600 + int(minutes) * 60 + int(secs)
    if fps:
        value += min(int(math.floor(int(frames) * 1000.0 / fps + 0.5)), 999) / 1000.0
    return common.rounded(value + int(millis) / 1000.0)


_CLOCK_FRAMES = re.compile(r'^(\d+)[:;.,](\d+)[:;.,](\d+)[:;.,](\d+)$')


def _frames_clock(text, fps):
    match = _CLOCK_FRAMES.match(text.strip())
    if not match:
        raise ValueError(f'not a time: {text!r}')
    return _seconds(*match.groups(), fps=fps)


def _number(value):
    """A number as .NET writes a double: no ".0" on a whole one."""
    text = repr(round(float(value), 3))
    return text[:-2] if text.endswith('.0') else text


def _tagged(segment):
    """A subtitle's text as Subtitle Edit keeps it: "\\n" between its lines,
    <i>, <b> and <u> round what is so (the rest of Subtitld's styling has no
    place in these layouts)."""
    _lead, rest = markup.split_lead(str(segment.get('text') or ''))
    runs = []
    for run, style in markup.without_readings(markup.spans(rest)):
        flags = (style.italic, style.bold, style.underline)
        if runs and runs[-1][1] == flags:
            runs[-1][0] += run
        else:
            runs.append([run, flags])
    out = []
    for run, (italic, bold, underline) in runs:
        for flag, tag in ((italic, 'i'), (bold, 'b'), (underline, 'u')):
            if flag and run.strip():
                run = f'<{tag}>{run}</{tag}>'
        out.append(run)
    text = ''.join(out).replace('\r\n', '\n').replace('\r', '\n')
    return '\n'.join(line.strip() for line in text.split('\n') if line.strip())


def _plain(segment, separator='\n'):
    return common.joined(segment, separator)


def _text(lines_):
    """Subtitld's text of a layout's lines, which may hold <i>, <b>, <u>."""
    return common.html_text('\n'.join(line.strip() for line in lines_ if line.strip()))


def _written(segments):
    return [segment for segment in segments if common.lines(segment)]


def _ends(segments, longest=10.0, tail=2.0):
    """Ends for the layouts that only say when each subtitle starts: the
    next one's start (at most `longest` seconds on), the last one `tail`
    seconds."""
    segments.sort(key=lambda segment: segment['start'])
    for index, segment in enumerate(segments):
        if segment.get('end') is None:
            if index + 1 < len(segments):
                following = segments[index + 1]['start']
                segment['end'] = common.rounded(min(following, segment['start'] + longest))
            else:
                segment['end'] = common.rounded(segment['start'] + tail)
    return segments


def _kept(segments):
    segments = [segment for segment in segments if markup.plain(segment.get('text') or '').strip()]
    if not segments:
        raise ValueError('no subtitles')
    return segments


def _share(lines_, pattern, least=1):
    """True when at least `least` of `lines_` match `pattern` and every
    other line is not one (a line that half matches is another layout)."""
    return sum(1 for line in lines_ if pattern.match(line)) >= least


@lru_cache(maxsize=8)
def _unwrapped(text):
    return rtf.to_text(text)


def _rtf_layout(id_, name, sniff, read, write, se_class, extensions=('rtf',), frames=True):
    """A text layout wrapped in RTF, as Subtitle Edit saves it: `sniff`,
    `read` and `write` are the text layout's."""
    def sniff_rtf(text, _extension):
        return rtf.is_rtf(text) and sniff(_unwrapped(text).split('\n'))

    def read_rtf(text, fps):
        if not rtf.is_rtf(text):
            raise ValueError('not RTF')
        return read(_unwrapped(text).split('\n'), fps)

    def write_rtf(segments, fps):
        return rtf.wrap(write(segments, fps))
    register(Layout(id=id_, name=name, extensions=extensions, sniff=sniff_rtf, read=read_rtf,
                    write=write_rtf if write else None, se_class=se_class, family='lines', stage='first',
                    frames=frames))


# --------------------------------------------------------------- dot frames
# "00:00:01.00 00:00:03.13 Hello world.//Second line": start and end with
# frames after the dot (Subtitle Edit's Unknown 57), "//" between lines.

_DOT_FRAMES = re.compile(r'^(\d\d):(\d\d):(\d\d)\.(\d\d) (\d\d):(\d\d):(\d\d)\.(\d\d) (.*)$')


def _dot_frames_time(groups, fps):
    return _seconds(*groups, fps=fps)


def _sniff_dot_frames(text, _extension):
    found = [line for line in common.nonempty_lines(text)]
    matched = [line for line in found if _DOT_FRAMES.match(line.strip())]
    # Frames after the dot never pass the frame rate: hundredths would.
    return (len(matched) >= max(1, len(found) - 1)
            and all(int(_DOT_FRAMES.match(line.strip()).group(group)) < 30 for line in matched for group in (4, 8)))


def _read_dot_frames(text, fps):
    segments = []
    for line in text.split('\n'):
        match = _DOT_FRAMES.match(line.strip())
        if match:
            segments.append({'start': _dot_frames_time(match.groups()[0:4], fps),
                             'end': _dot_frames_time(match.groups()[4:8], fps),
                             'text': common.text_of(match.group(9).split('//'))})
    if not segments:
        raise ValueError('no subtitles')
    return segments


def _write_dot_frames(segments, fps):
    # Frames of the second, as Subtitle Edit counts them: the clock is the
    # time's, so it keeps to it at 29.97 as at 25.
    def time(seconds):
        return _hmsf(seconds, fps, '.')
    return ''.join(f'{time(segment["start"])} {time(segment["end"])} {common.joined(segment, "//")}\n'
                   for segment in segments if common.lines(segment))


register(Layout(
    id='DOTFRAMESLINE', name='Times with frames after a dot, a subtitle a line ("//" between lines)',
    extensions=('txt',), sniff=_sniff_dot_frames, read=_read_dot_frames, write=_write_dot_frames,
    se_class=('UnknownSubtitle57',), family='lines', stage='first', frames=True))


# ------------------------------------------------------------ MicroDVD kin
# Drtic (.dtc) is MicroDVD under a "[JRT2: <count> 0 ]" line; Subtitle
# Edit's Unknown 70 is MicroDVD with its frames in square brackets,
# "[25][88]{Y:i}Text|Line two". Both are read and written by
# modules.microdvd, less its "{1}{1}25" rate line, which neither has.

def _microdvd_lines(segments, fps):
    return microdvd.write(segments, fps).split('\n')[1:]


def _sniff_drtic(text, _extension):
    found = common.nonempty_lines(text)
    return bool(found) and found[0].lstrip('\ufeff').startswith('[JRT2:') and \
        sum(1 for line in found[1:] if microdvd._LINE.match(line)) > len(found) // 2


def _read_drtic(text, fps):
    segments, _declared = microdvd.parse('\n'.join(line for line in text.split('\n') if not line.startswith('[JRT2:')), fps)
    return _kept(segments)


def _write_drtic(segments, fps):
    body = [line for line in _microdvd_lines(segments, fps) if line]
    return f'[JRT2: {len(body)} 0 ]\n' + '\n'.join(body) + '\n'


register(Layout(
    id='DRTIC', name='Drtic (MicroDVD with a [JRT2:] header)', extensions=('dtc',), sniff=_sniff_drtic,
    read=_read_drtic, write=_write_drtic, se_class=('Drtic',), family='lines', stage='first', frames=True))

_BRACKET_FRAMES = re.compile(r'^\s*\[(\d+)\]\[(\d*)\]')
_MICRODVD_CODE = re.compile(r'\{[YyCc]:[^{}]*\}')


def _sniff_bracket_microdvd(text, _extension):
    # "[25][88]" alone is MPL2's line (in tenths of a second): only
    # MicroDVD's style codes in it make it Unknown 70's.
    found = common.nonempty_lines(text)
    matched = [line for line in found if _BRACKET_FRAMES.match(line)]
    return len(matched) > len(found) // 2 and any(_MICRODVD_CODE.search(line) for line in matched)


def _read_bracket_microdvd(text, fps):
    body = '\n'.join(_BRACKET_FRAMES.sub(lambda match: f'{{{match.group(1)}}}{{{match.group(2)}}}', line)
                     for line in text.split('\n'))
    segments, _declared = microdvd.parse(body, fps)
    return _kept(segments)


def _write_bracket_microdvd(segments, fps):
    lines_ = [re.sub(r'^\{(\d+)\}\{(\d+)\}', r'[\1][\2]', line) for line in _microdvd_lines(segments, fps) if line]
    return '\n'.join(lines_)


register(Layout(
    id='MICRODVDBRACKETS', name='MicroDVD with its frames in square brackets', extensions=('txt',),
    sniff=_sniff_bracket_microdvd, read=_read_bracket_microdvd, write=_write_bracket_microdvd,
    se_class=('UnknownSubtitle70',), family='lines', stage='first', frames=True))


# ------------------------------------------------------- milliseconds, "||"
# "1000||3520||Hello world.||": start and end in milliseconds, "\~"
# between lines (Subtitle Edit's Unknown 3).

_MS_PIPES = re.compile(r'^\s*(\d+)\|\|(\d+)\|\|([^|]*)\|\|\s*$')


def _sniff_ms_pipes(text, _extension):
    found = common.nonempty_lines(text)
    return _share(found, _MS_PIPES, max(1, len(found) - 1))


def _read_ms_pipes(text, _fps):
    segments = []
    for line in text.split('\n'):
        match = _MS_PIPES.match(line)
        if match:
            segments.append({'start': int(match.group(1)) / 1000, 'end': int(match.group(2)) / 1000,
                             'text': _text(match.group(3).split('\\~'))})
    return _kept(segments)


def _write_ms_pipes(segments, _fps):
    # Named outside the f-string: Python before 3.12 (the snap's is 3.10)
    # takes no backslash inside one.
    line_break = '\\~'
    return '\n'.join(f'{_millis(segment["start"])}||{_millis(segment["end"])}||'
                     f'{_tagged(segment).replace("|", "¦").replace(chr(10), line_break)}||'
                     for segment in _written(segments))


register(Layout(
    id='MSPIPES', name='Milliseconds between double bars ("1000||3520||Text||")', extensions=('txt',),
    sniff=_sniff_ms_pipes, read=_read_ms_pipes, write=_write_ms_pipes,
    se_class=('UnknownSubtitle3',), family='lines', stage='first'))


# --------------------------------------------------------- whole seconds
# "00:00:01,00:00:04" on a line, the subtitle on the next, a blank line
# after (Subtitle Edit's Unknown 65): whole seconds only.

_SECONDS_PAIR = re.compile(r'^(\d\d):(\d\d):(\d\d),(\d\d):(\d\d):(\d\d)$')


def _sniff_seconds_pair(text, _extension):
    lines_ = [line.strip() for line in text.split('\n')]
    found = [index for index, line in enumerate(lines_) if _SECONDS_PAIR.match(line)]
    if not found:
        return False
    # Every time line has its text under it, and every text line is the
    # one under a time line.
    texts = {index + 1 for index in found}
    return all(index + 1 < len(lines_) and lines_[index + 1] and not _SECONDS_PAIR.match(lines_[index + 1])
               for index in found) and \
        all(not line or index in texts or index in found for index, line in enumerate(lines_))


def _read_seconds_pair(text, _fps):
    segments, current = [], None
    for line in text.split('\n'):
        line = line.strip()
        match = _SECONDS_PAIR.match(line)
        if match:
            values = match.groups()
            current = {'start': _seconds(*values[0:3]), 'end': _seconds(*values[3:6])}
        elif line and current is not None:
            current['text'] = _text([line])
            segments.append(current)
            current = None
    return _kept(segments)


def _whole_seconds(seconds):
    whole = int(round(float(seconds)))
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    return f'{hours:02d}:{minutes:02d}:{secs:02d}'


def _write_seconds_pair(segments, _fps):
    return '\n\n'.join(f'{_whole_seconds(segment["start"])},{_whole_seconds(segment["end"])}\n'
                       f'{_tagged(segment).replace(chr(10), " ")}' for segment in _written(segments))


register(Layout(
    id='SECONDSPAIR', name='Start and end in whole seconds on a line, the text under it', extensions=('txt',),
    sniff=_sniff_seconds_pair, read=_read_seconds_pair, write=_write_seconds_pair,
    se_class=('UnknownSubtitle65',), family='lines', stage='first'))


# ----------------------------------------------------- bracketed, both ends
# "[00:00:01.00]Hello world.//Line two[00:00:03.13]": frames after the dot,
# the start before the text and the end after it (Subtitle Edit's Unknown 80).

_BRACKETED_ENDS = re.compile(r'^\[(\d\d):(\d\d):(\d\d)\.(\d\d)\](.*)\[(\d\d):(\d\d):(\d\d)\.(\d\d)\]$')


def _sniff_bracketed_ends(text, _extension):
    found = [line.strip() for line in common.nonempty_lines(text)]
    return _share(found, _BRACKETED_ENDS, max(1, len(found) - 1))


def _read_bracketed_ends(text, fps):
    segments = []
    for line in text.split('\n'):
        match = _BRACKETED_ENDS.match(line.strip())
        if match:
            values = match.groups()
            segments.append({'start': _seconds(*values[0:4], fps=fps), 'end': _seconds(*values[5:9], fps=fps),
                             'text': _text(values[4].split('//'))})
    return _kept(segments)


def _write_bracketed_ends(segments, fps):
    def time(seconds):
        return '[' + _hmsf(seconds, fps, '.', carry=True) + ']'
    return ''.join(f'{time(segment["start"])}{_plain(segment, "//")}{time(segment["end"])}\n'
                   for segment in _written(segments))


register(Layout(
    id='BRACKETEDENDS', name='Bracketed start, the text, bracketed end, a subtitle a line', extensions=('txt',),
    sniff=_sniff_bracketed_ends, read=_read_bracketed_ends, write=_write_bracketed_ends,
    se_class=('UnknownSubtitle80',), family='lines', stage='first', frames=True))


# ------------------------------------------------------ speaker transcripts
# A time and a speaker on a line, what was said under it, a blank line
# after: Otter.ai's export ("Speaker  0:04", signed "Transcribed by
# https://otter.ai") and Subtitle Edit's Unknown 89 ("0:04 Speaker"). The
# times are whole seconds, "M:SS" or "H:MM:SS"; a subtitle lasts until the
# next one starts.

_OTTER_SIGNATURE = 'Transcribed by https://otter.ai'
_OTTER_TIME = re.compile(r'^(.*?)\s*\b(\d{1,2}(?::\d\d){1,2})$')
_SPEAKER_FIRST_TIME = re.compile(r'^((?:0|[1-9]\d?)(?::\d\d){1,2}) (\S.*)?$')


def _clock_seconds(text):
    values = [int(value) for value in text.split(':')]
    return common.rounded(values[0] * 3600 + values[1] * 60 + values[2]) if len(values) == 3 \
        else common.rounded(values[0] * 60 + values[1])


def _speaker_blocks(text, time_line):
    segments, current = [], None
    for line in text.split('\n'):
        line = line.strip()
        start = time_line(line)
        if start is not None:
            if current and current['lines']:
                segments.append(current)
            current = {'start': start, 'end': None, 'lines': []}
        elif current is not None and line and line != _OTTER_SIGNATURE:
            current['lines'].append(line)
    if current and current['lines']:
        segments.append(current)
    return _ends(_kept([{'start': segment['start'], 'end': None, 'text': _text(segment['lines'])}
                        for segment in segments]))


def _otter_time(line):
    match = _OTTER_TIME.match(line)
    return _clock_seconds(match.group(2)) if match and line != _OTTER_SIGNATURE and ' ' in line else None


def _speaker_time(line):
    match = _SPEAKER_FIRST_TIME.match(line)
    # A speaker's name, not a sentence: Subtitle Edit counts more than
    # three words after the time an error. A second time there ("0:01 –
    # 0:03") is a layout of starts and ends.
    if not match or len((match.group(2) or '').split()) > 3 or re.search(r'^[-–]|\d:\d\d', match.group(2) or ''):
        return None
    return _clock_seconds(match.group(1))


def _talk_time(seconds):
    whole = int(float(seconds))
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    return f'{hours}:{minutes:02d}:{secs:02d}' if hours else f'{minutes}:{secs:02d}'


def _sniff_otter(text, _extension):
    return _OTTER_SIGNATURE in text and any(_otter_time(line.strip()) is not None for line in text.split('\n'))


def _read_otter(text, _fps):
    return _speaker_blocks(text, _otter_time)


def _write_otter(segments, _fps):
    return ''.join(f'Speaker  {_talk_time(segment["start"])}\n{_tagged(segment)}\n\n'
                   for segment in _written(segments)) + _OTTER_SIGNATURE + '\n'


register(Layout(
    id='OTTERAI', name='Otter.ai transcript', extensions=('txt',), sniff=_sniff_otter, read=_read_otter,
    write=_write_otter, se_class=('OtterAi',), family='lines', stage='first', kind='transcript'))


def _sniff_speaker_first(text, _extension):
    lines_ = [line.strip() for line in text.split('\n')]
    found = [index for index, line in enumerate(lines_) if _speaker_time(line) is not None]
    # What was said is under the time, never beside it: a time with the
    # words on its line is another layout.
    return bool(found) and all(index + 1 < len(lines_) and lines_[index + 1] and _speaker_time(lines_[index + 1]) is None
                               for index in found) and \
        lines_[next(index for index, line in enumerate(lines_) if line)] == lines_[found[0]]


def _read_speaker_first(text, _fps):
    return _speaker_blocks(text, _speaker_time)


def _write_speaker_first(segments, _fps):
    return ''.join(f'{_talk_time(segment["start"])} Speaker\n{_tagged(segment)}\n\n' for segment in _written(segments))


register(Layout(
    id='TIMESPEAKER', name='Time and speaker on a line, what was said under it', extensions=('txt',),
    sniff=_sniff_speaker_first, read=_read_speaker_first, write=_write_speaker_first,
    se_class=('UnknownSubtitle89',), family='lines', stage='last', kind='transcript'))


# ---------------------------------------------------------- CTM sentences
# "data_000001 1 1.00 2.52 Hello world.": an utterance, a channel, start and
# duration in seconds, then a whole subtitle, "<br>" between its lines
# (Subtitle Edit's Unknown 90). A CTM file proper has a word a line
# (modules.ctm reads those).

_CTM_SENTENCE = re.compile(r'^data_\d+ \d (\d+\.\d+) (\d+\.\d+) (.*)$')


def _sniff_ctm_sentences(text, _extension):
    found = [line.strip() for line in common.nonempty_lines(text)]
    matched = [_CTM_SENTENCE.match(line) for line in found]
    return bool(found) and all(matched) and any(' ' in match.group(3).strip() or '<br>' in match.group(3)
                                                for match in matched)


def _read_ctm_sentences(text, _fps):
    segments = []
    for line in text.split('\n'):
        match = _CTM_SENTENCE.match(line.strip())
        if match:
            start = float(match.group(1))
            body = re.sub(r'</?br>', '\n', match.group(3).strip())
            segments.append({'start': start, 'end': start + float(match.group(2)), 'text': _text(body.split('\n'))})
    return _kept(segments)


def _write_ctm_sentences(segments, _fps):
    return ''.join(f'data_000001 1 {float(segment["start"]):.2f} '
                   f'{max(0.0, float(segment["end"]) - float(segment["start"])):.2f} {_plain(segment, "<br>")}\n'
                   for segment in _written(segments))


register(Layout(
    id='CTMSENTENCES', name='CTM with a subtitle a record', extensions=('ctm',), sniff=_sniff_ctm_sentences,
    read=_read_ctm_sentences, write=_write_ctm_sentences, se_class=('UnknownSubtitle90',), family='lines',
    stage='first'))


# ------------------------------------------------------- seconds and frames
# "0004:00 - 0006:06 Two lines here,": whole seconds counted from zero,
# frames after the colon, the text after them and on the lines below
# (Subtitle Edit's Unknown 96).

_SECONDS_FRAMES = re.compile(r'^(\d{4}):(\d\d)\s*[-–]\s*(\d{4}):(\d\d)\s+')


def _sniff_seconds_frames(text, _extension):
    found = [line.strip() for line in common.nonempty_lines(text)]
    return bool(found) and bool(_SECONDS_FRAMES.match(found[0])) and \
        all(int(match.group(2)) < 30 and int(match.group(4)) < 30
            for match in (_SECONDS_FRAMES.match(line) for line in found) if match)


def _read_seconds_frames(text, fps):
    segments = []
    for line in text.split('\n'):
        line = line.strip()
        match = _SECONDS_FRAMES.match(line)
        if match:
            segments.append({'start': _seconds(0, 0, match.group(1), match.group(2), fps),
                             'end': _seconds(0, 0, match.group(3), match.group(4), fps),
                             'lines': [line[match.end():]]})
        elif line and segments:
            segments[-1]['lines'].append(line)
    return _kept([{'start': segment['start'], 'end': segment['end'], 'text': _text(segment['lines'])}
                  for segment in segments])


def _write_seconds_frames(segments, fps):
    def time(seconds):
        whole, millis = divmod(_millis(seconds), 1000)
        return f'{whole:04d}:{_frame(millis, fps):02d}'
    return '\n'.join(f'{time(segment["start"])} - {time(segment["end"])} {_tagged(segment)}'
                     for segment in _written(segments))


register(Layout(
    id='SECONDSFRAMESSPAN', name='Seconds and frames, "0004:00 - 0006:06 Text"', extensions=('txt',),
    sniff=_sniff_seconds_frames, read=_read_seconds_frames, write=_write_seconds_frames,
    se_class=('UnknownSubtitle96',), family='lines', stage='first', frames=True))


# --------------------------------------------------------- running starts
# "[00:00:01] Hello world. [00:00:04] Two lines here,": each subtitle's
# start in square brackets before it, one after the other in running text
# (Subtitle Edit's Unknown 104). DKS has the same times, but each at the
# start of its own line.

_RUNNING_START = re.compile(r'\[(\d\d):(\d\d):(\d\d)\]')


def _sniff_running_starts(text, _extension):
    found = list(_RUNNING_START.finditer(text))
    if len(found) < 2 or text.strip()[:1] != '[' or not text.strip().startswith(found[0].group(0)):
        return False
    # A start after words on the same line, which DKS never has (two times
    # side by side, "[00:00:01] [00:00:03] Hello", are a start and an end).
    return any(_RUNNING_START.sub('', text[text.rfind('\n', 0, match.start()) + 1:match.start()]).strip()
               for match in found[1:])


def _read_running_starts(text, _fps):
    found = list(_RUNNING_START.finditer(text))
    segments = []
    for index, match in enumerate(found):
        body = text[match.end():found[index + 1].start() if index + 1 < len(found) else len(text)].strip()
        if body:
            segments.append({'start': _seconds(*match.groups()), 'end': None, 'text': _text(body.split('\n'))})
    return _ends(_kept(segments))


def _write_running_starts(segments, fps):
    def time(seconds):
        hours, minutes, secs, millis = _parts(seconds)
        if round(millis * fps / 1000.0) >= fps - 0.001:
            hours, minutes, secs, _rest = _parts(int(seconds) + 1)
        return f'[{hours:02d}:{minutes:02d}:{secs:02d}]'
    return ''.join(f'{time(segment["start"])} {_tagged(segment)} ' for segment in _written(segments)) + '\n'


register(Layout(
    id='RUNNINGSTARTS', name='Bracketed starts in running text', extensions=('txt',),
    sniff=_sniff_running_starts, read=_read_running_starts, write=_write_running_starts,
    se_class=('UnknownSubtitle104',), family='lines', stage='first', kind='transcript'))


# --------------------------------------------------------------------- F4
# f4transkript's text: what was said, then the time it was said by,
# "Hello world. #00:00:03-5# Two lines here," (tenths after the dash). Its
# RTF export is the same text in a document.

_F4_TIME = re.compile(r'^(\d\d):(\d\d):(\d\d)-(\d)$')
_F4_MARK = re.compile(r'#\d\d:\d\d:\d\d-\d#')


def _f4_seconds(match):
    hours, minutes, secs, tenths = match.groups()
    return _seconds(hours, minutes, secs, millis=min(int(tenths) * 100, 999))


def _read_f4(text):
    """As f4 is read by Subtitle Edit: a time ends the words before it, the
    next words start where those ended; a time before any words is a start."""
    segments, current, words = [], None, []
    for piece in [piece for piece in text.strip().split('#') if piece]:
        match = _F4_TIME.match(piece)
        if not match:
            if piece.strip():
                if current is None and segments:
                    current = {'start': segments[-1]['end']}
                words.append(piece.strip())
            continue
        time = _f4_seconds(match)
        if current is None and words:
            segments.append({'start': 0.0, 'end': time, 'text': _text(words)})
            words = []
            continue
        if current is None:
            current = {'start': 0.0}
        if current['start'] == 0 or not words:
            current['start'] = time
        else:
            segments.append({'start': current['start'], 'end': time, 'text': _text(words)})
            current, words = None, []
    if words and segments:
        start = (current or {}).get('start', segments[-1]['end'])
        segments.append({'start': start, 'end': start + 3.0, 'text': _text(words)})
    return _kept(segments)


def _write_f4(segments, _fps):
    def time(seconds):
        hours, minutes, secs, millis = _parts(seconds)
        return f' #{hours:02d}:{minutes:02d}:{secs:02d}-{min(9, round(millis / 100))}# '
    return ''.join(f'{_plain(segment)}{time(segment["end"])}' for segment in _written(segments)).strip()


def _sniff_f4(text, _extension):
    return not rtf.is_rtf(text) and '<transcript>' not in text and bool(_F4_MARK.search(text))


register(Layout(
    id='F4TEXT', name='f4 transcript (text)', extensions=('txt',), sniff=_sniff_f4,
    read=lambda text, _fps: _read_f4(text), write=_write_f4, se_class=('F4Text',), family='lines',
    stage='first', kind='transcript'))


# ------------------------------------------------------------ OGM chapters
# "CHAPTER01=00:00:01.000" and "CHAPTER01NAME=Hello world.", as OGM and
# Matroska tools list chapters; a chapter lasts until the next one.

_OGM_TIME = re.compile(r'^CHAPTER(\d+)=(\d\d):(\d\d):(\d\d)[.,](\d{3})$')
_OGM_NAME = re.compile(r'^CHAPTER(\d+)NAME=(.*)$')


def _sniff_ogm(text, _extension):
    found = [line.strip() for line in common.nonempty_lines(text)]
    return bool(found) and any(_OGM_TIME.match(line) for line in found) and \
        all(_OGM_TIME.match(line) or _OGM_NAME.match(line) for line in found)


def _read_ogm(text, _fps):
    segments = []
    for line in text.split('\n'):
        line = line.strip()
        match = _OGM_TIME.match(line)
        if match:
            segments.append({'start': _seconds(*match.groups()[1:4], millis=match.group(5)), 'end': None, 'text': ''})
            continue
        match = _OGM_NAME.match(line)
        if match and segments:
            segments[-1]['text'] = match.group(2).strip()
    return _ends(_kept(segments), longest=float('inf'), tail=4.0)


def _write_ogm(segments, _fps):
    return ''.join(f'CHAPTER{index:02d}={_clock_ms(segment["start"])}\nCHAPTER{index:02d}NAME={_plain(segment, " ")}\n'
                   for index, segment in enumerate(_written(segments), 1))


register(Layout(
    id='OGMCHAPTERS', name='OGM chapters', extensions=('txt',), sniff=_sniff_ogm, read=_read_ogm,
    write=_write_ogm, se_class=('OgmChapters',), family='lines', stage='first', kind='chapters'))


# -------------------------------------------------------------- RX markers
# iZotope RX's marker list: "Region 1<tab>00:00:01:00.00<tab>00:00:03:52.00
# <tab>Hello world.", its times with hundredths (and their hundredths, kept
# as 00) after the seconds, "|" between lines.

_RX_HEADER = 'Marker file version:'
_RX_REGION = re.compile(r'^Region \d+\t(\d\d):(\d\d):(\d\d):(\d\d)\.(\d\d)\t(\d\d):(\d\d):(\d\d):(\d\d)\.(\d\d)\t(.+)$')


def _sniff_rx(text, _extension):
    found = common.nonempty_lines(text)
    return bool(found) and found[0].lstrip('\ufeff').startswith(_RX_HEADER) and \
        any(_RX_REGION.match(line.rstrip()) for line in found)


def _rx_time(hours, minutes, secs, hundredths, part):
    return _seconds(hours, minutes, secs, millis=int(hundredths) * 10 + int(part) // 10)


def _read_rx(text, _fps):
    segments = []
    for line in text.split('\n'):
        line = line.rstrip()
        match = _RX_REGION.match(line)
        if match:
            values = match.groups()
            segments.append({'start': _rx_time(*values[0:5]), 'end': _rx_time(*values[5:10]), 'lines': [values[10]]})
        elif line.strip() and segments and not line.startswith(('Marker file version:', 'Time format:', 'Frame rate:')):
            segments[-1]['lines'].append(line)
    return _kept([{'start': segment['start'], 'end': segment['end'],
                   'text': _text('\n'.join(segment['lines']).replace('|', '\n').split('\n'))} for segment in segments])


def _write_rx(segments, _fps):
    def time(seconds):
        hours, minutes, secs, millis = _parts(seconds)
        hundredths = int(math.floor(millis / 10.0 + 0.5))
        if hundredths >= 100:
            hours, minutes, secs, _rest = _parts(int(seconds) + 1)
            hundredths = 0
        return f'{hours:02d}:{minutes:02d}:{secs:02d}:{hundredths:02d}.00'
    out = ['Marker file version: 1', 'Time format: Timecode', 'Frame rate: 25,000']
    out += [f'Region {index}\t{time(segment["start"])}\t{time(segment["end"])}\t{_plain(segment, "|")}'
            for index, segment in enumerate(_written(segments), 1)]
    return '\n'.join(out) + '\n'


register(Layout(
    id='RXMARKERS', name='iZotope RX markers', extensions=('txt',), sniff=_sniff_rx, read=_read_rx,
    write=_write_rx, se_class=('RxMarker',), family='lines', stage='first', kind='markers'))


# ------------------------------------------------------ Speechmatics text
# Speechmatics' timed text: "<time=1>Hello world.<time=3.52> ", each
# subtitle between its start and end in seconds.

_SPEECHMATICS_TIME = re.compile(r'<time=\s*([\d.]+)\s*>')


def _sniff_speechmatics(text, _extension):
    return text.lstrip('\ufeff \t\n').startswith('<time=') and len(_SPEECHMATICS_TIME.findall(text)) >= 2


def _read_speechmatics(text, _fps):
    found = list(_SPEECHMATICS_TIME.finditer(text))
    segments = []
    for start, end in zip(found[0::2], found[1::2]):
        segments.append({'start': float(start.group(1)), 'end': float(end.group(1)),
                         'text': _text(text[start.end():end.start()].split('\n'))})
    return _kept(segments)


def _write_speechmatics(segments, _fps):
    return ''.join(f'<time={_number(segment["start"])}>{_tagged(segment)}<time={_number(segment["end"])}> '
                   for segment in _written(segments))


register(Layout(
    id='SPEECHMATICSTEXT', name='Speechmatics timed text', extensions=('txt',), sniff=_sniff_speechmatics,
    read=_read_speechmatics, write=_write_speechmatics, se_class=('Speechmatics',), family='lines',
    stage='first', kind='transcript'))


# ------------------------------------------------------------ Whisper raw
# whisper's console output saved: "[1.00s -> 3.52s]   Hello world."

_WHISPER_SECONDS = re.compile(r'^\[(\d+\.\d+)s -> (\d+\.\d+)s\]\s*(.*)$')


def _sniff_whisper_seconds(text, _extension):
    found = [line.strip() for line in common.nonempty_lines(text)]
    return bool(found) and all(_WHISPER_SECONDS.match(line) for line in found)


def _read_whisper_seconds(text, _fps):
    segments = []
    for line in text.split('\n'):
        match = _WHISPER_SECONDS.match(line.strip())
        if match and match.group(3).strip():
            segments.append({'start': float(match.group(1)), 'end': float(match.group(2)),
                             'text': _text([match.group(3)])})
    return _kept(segments)


def _write_whisper_seconds(segments, _fps):
    return ''.join(f'[{float(segment["start"]):.2f}s -> {float(segment["end"]):.2f}s]   {_plain(segment, " ")}\n\n'
                   for segment in _written(segments))


register(Layout(
    id='WHISPERSECONDS', name='Whisper console output, "[1.00s -> 3.52s] Text"', extensions=('txt',),
    sniff=_sniff_whisper_seconds, read=_read_whisper_seconds, write=_write_whisper_seconds,
    se_class=('WhisperRaw2',), family='lines', stage='first', kind='transcript'))


# --------------------------------------------- CCExtractor timed transcript
# CCExtractor's -out=ttxt: "00:00:01,000|00:00:03,520|POP|Hello world.", a
# line of a caption a row, a caption's lines sharing its times.

_CCX_ROW = re.compile(r'^(\d\d):(\d\d):(\d\d)[,.](\d{3})\|(\d\d):(\d\d):(\d\d)[,.](\d{3})\|[^|]*\|(.*)$')


def _sniff_ccx(text, _extension):
    found = [line for line in common.nonempty_lines(text)]
    return bool(found) and all(_CCX_ROW.match(line) for line in found)


def _read_ccx(text, _fps):
    segments = []
    for line in text.split('\n'):
        match = _CCX_ROW.match(line)
        if not match:
            continue
        values = match.groups()
        start, end = _seconds(*values[0:3], millis=values[3]), _seconds(*values[4:7], millis=values[7])
        if segments and segments[-1]['start'] == start and segments[-1]['end'] == end:
            segments[-1]['lines'].append(values[8].strip())
        else:
            segments.append({'start': start, 'end': end, 'lines': [values[8].strip()]})
    return _kept([{'start': segment['start'], 'end': segment['end'], 'text': _text(segment['lines'])}
                  for segment in segments])


def _write_ccx(segments, _fps):
    return '\n'.join(f'{_clock_ms(segment["start"], ",")}|{_clock_ms(segment["end"], ",")}|POP|{line}'
                     for segment in _written(segments) for line in _tagged(segment).split('\n'))


register(Layout(
    id='CCXTRANSCRIPT', name='CCExtractor timed transcript', extensions=('ttxt',), sniff=_sniff_ccx,
    read=_read_ccx, write=_write_ccx, se_class=('CcExtractorTimedTranscript',), family='lines',
    stage='first', kind='transcript'))


# --------------------------------------------------------------- InqScribe
# InqScribe 1.1's document: settings a line, the transcript on its text=
# line, "\r" for its line ends, "[00:00:01.00]" times (frames at its
# timecode.fps) before what was said; a time with nothing after it ends
# the subtitle before.

_INQSCRIBE_TIME = re.compile(r'\[(\d\d):(\d\d):(\d\d)\.(\d\d)\]')
_INQSCRIBE_TEMPLATE = '''app=InqScribe
cache.mediastart=[START]
cache.mediaend=[END]
file.data=
font.name=Arial
font.size=12
print.bottom=1.
print.left=1.
print.right=1.
print.top=1.
print.units=1
state.aspectratio=0.
state.leftcolwidth=890
state.mediaheight=720
state.mediawidth=1280
state.windowpos=327,155,1241,800
tc.format=[x]
tc.includesourcename=0
tc.omitframes=0
tc.unbracketed=0
text=[TEXT]
timecode.fps=30
type=file
version=1.1
'''


def _sniff_inqscribe(text, _extension):
    return 'app=InqScribe' in [line.strip().lstrip('\ufeff') for line in text.split('\n')[:11]]


def _read_inqscribe(text, fps):
    body = ''
    for line in text.split('\n'):
        line = line.strip()
        if line.startswith('text='):
            body = line[5:]
        elif line.startswith('timecode.fps='):
            try:
                declared = float(line[13:])
            except ValueError:
                continue
            if 20 < declared < 200:
                fps = declared
    found = list(_INQSCRIBE_TIME.finditer(body))
    marks = []
    for index, match in enumerate(found):
        said = body[match.end():found[index + 1].start() if index + 1 < len(found) else len(body)]
        marks.append({'start': _seconds(*match.groups(), fps=fps), 'end': None,
                      'text': _text(said.replace('\\r', '\n').split('\n'))})
    # A time with no words after it is where the words before it end.
    for index, mark in enumerate(marks[:-1]):
        if not marks[index + 1]['text']:
            mark['end'] = marks[index + 1]['start']
    return _ends(_kept(marks))


def _write_inqscribe(segments, _fps):
    segments = _written(segments)
    if not segments:
        return _INQSCRIBE_TEMPLATE + '\n'

    def time(seconds):
        # InqScribe's files here are at 30 frames a second, as they say.
        return _hmsf(seconds, 30.0, '.', carry=True)
    body = []
    line_break = '\\r'   # outside the f-string, for Python before 3.12
    for index, segment in enumerate(segments):
        body.append(f'[{time(segment["start"])}]\\r{_tagged(segment).replace(chr(10), line_break)}\\r')
        if index + 1 == len(segments):
            body.append(f'[{time(segment["end"])}]\\r')
        elif float(segments[index + 1]['start']) > float(segment['end']) + 0.2:
            body.append(f'[{time(segment["end"])}]\\r\\r')
    return _INQSCRIBE_TEMPLATE.replace('[START]', time(segments[0]['start'])) \
        .replace('[END]', time(segments[-1]['end'])).replace('[TEXT]', ''.join(body)) + '\n'


register(Layout(
    id='INQSCRIBE', name='InqScribe 1.1', extensions=('inqscr',), sniff=_sniff_inqscribe, read=_read_inqscribe,
    write=_write_inqscribe, se_class=('InqScribe',), family='lines', stage='first', kind='transcript'))


# ------------------------------------------------------ FFmpeg's chapters
# The ;FFMETADATA1 file FFmpeg reads and writes chapters in: [CHAPTER]
# sections with TIMEBASE, START, END and title. Subtitld writes these as
# its marks (modules.chapters); here they are read, a chapter a subtitle.

def _sniff_ffmetadata(text, _extension):
    found = common.nonempty_lines(text)
    return bool(found) and found[0].lstrip('\ufeff').strip().upper().startswith(';FFMETADATA') and \
        any(line.strip().upper() == '[CHAPTER]' for line in found)


def _ffmeta_unescaped(value):
    return re.sub(r'\\(.)', r'\1', value)


def _read_ffmetadata(text, _fps):
    chapters, current = [], None
    for line in text.split('\n'):
        line = line.strip()
        if line.startswith('['):
            current = {'base': 1.0, 'start': None, 'end': None, 'text': ''} if line.upper() == '[CHAPTER]' else None
            if current is not None:
                chapters.append(current)
            continue
        if current is None or not line or line.startswith((';', '#')) or '=' not in line[1:]:
            continue
        key, _sign, value = line.partition('=')
        key, value = key.strip().upper(), value.strip()
        try:
            if key == 'TIMEBASE':
                numerator, _slash, denominator = value.partition('/')
                current['base'] = float(numerator) / float(denominator or 1)
            elif key in ('START', 'END'):
                current[key.lower()] = float(value)
            elif key == 'TITLE':
                current['text'] = _ffmeta_unescaped(value)
        except (ValueError, ZeroDivisionError):
            continue
    segments = [{'start': common.rounded(chapter['start'] * chapter['base']),
                 'end': None if chapter['end'] is None else common.rounded(chapter['end'] * chapter['base']),
                 'text': chapter['text'] or f'Chapter {index}'}
                for index, chapter in enumerate((chapter for chapter in chapters if chapter['start'] is not None), 1)]
    return _ends(_kept(segments), longest=float('inf'), tail=4.0)


register(Layout(
    id='FFMETADATACHAPTERS', name='FFmpeg metadata chapters', extensions=('ffmeta', 'txt'),
    sniff=_sniff_ffmetadata, read=_read_ffmetadata, se_class=('FfmpegMetadataChapters',), family='lines',
    stage='first', kind='chapters'))


# =================================================================== RTF
# The layouts Subtitle Edit saves as RTF documents. Each is a text layout
# (its lines below), read from the document's text and written into one.

def _blocks(lines_, time_line, text_line=lambda line: bool(line.strip())):
    """[(time line's match, [its text lines])]: the lines under each time
    line, up to the next one."""
    out = []
    for line in lines_:
        match = time_line(line)
        if match:
            out.append((match, []))
        elif out and text_line(line):
            out[-1][1].append(line.strip())
    return out


# --- Unknown 98: "00:00:01:00<tab>Hello world.", starts only

_START_TAB = re.compile(r'^(\d\d):(\d\d):(\d\d):(\d\d)\t(.*)$')


def _sniff_start_tab(lines_):
    found = [line.strip() for line in lines_ if line.strip()]
    return bool(found) and all(_START_TAB.match(line) for line in found)


def _read_start_tab(lines_, fps):
    segments = []
    for line in lines_:
        match = _START_TAB.match(line.strip())
        if match:
            segments.append({'start': _seconds(*match.groups()[0:4], fps=fps), 'end': None,
                             'text': _text([match.group(5)])})
    return _ends(_kept(segments))


def _write_start_tab(segments, fps):
    return '\n'.join(f'{_hmsf(segment["start"], fps)}\t{_tagged(segment).replace(chr(10), " ")}'
                     for segment in _written(segments))


_rtf_layout('RTFSTARTTAB', 'RTF: start, a tab, the text', _sniff_start_tab, _read_start_tab, _write_start_tab,
            ('UnknownSubtitle98',))


# --- Unknown 99: the start alone on a line, the text under it

_START_ALONE = re.compile(r'^(\d\d):(\d\d):(\d\d):(\d\d)$')


def _sniff_start_alone(lines_):
    found = [line.strip() for line in lines_ if line.strip()]
    return bool(found) and bool(_START_ALONE.match(found[0])) and \
        all(not _START_ALONE.match(line) or (index + 1 < len(found) and not _START_ALONE.match(found[index + 1]))
            for index, line in enumerate(found))


def _read_start_alone(lines_, fps):
    return _ends(_kept([{'start': _seconds(*match.groups(), fps=fps), 'end': None, 'text': _text(said)}
                        for match, said in _blocks(lines_, lambda line: _START_ALONE.match(line.strip()))]))


def _write_start_alone(segments, fps):
    return '\n\n'.join(f'{_hmsf(segment["start"], fps)}\n{_tagged(segment)}' for segment in _written(segments))


_rtf_layout('RTFSTARTALONE', 'RTF: the start on a line, the text under it', _sniff_start_alone, _read_start_alone,
            _write_start_alone, ('UnknownSubtitle99',))


# --- Unknown 58: "[00:00:01:00]", the text, "[00:00:03:13]"

_BRACKET_TIME = re.compile(r'^\[(\d\d):(\d\d):(\d\d):(\d\d)\]$')


def _sniff_bracket_times(lines_):
    found = [line.strip() for line in lines_ if line.strip()]
    times = [line for line in found if _BRACKET_TIME.match(line[:13])]
    return len(times) >= 2 and bool(_BRACKET_TIME.match(found[0][:13]))


def _read_bracket_times(lines_, fps):
    segments, start, said = [], None, []
    for line in lines_:
        stripped = line.strip()
        # A time can have a note after it: "[00:00:01:00]<...>".
        match = _BRACKET_TIME.match(stripped[:13] if stripped.endswith('>') else stripped)
        if match:
            time = _seconds(*match.groups(), fps=fps)
            if said:
                segments.append({'start': start if start is not None else time, 'end': time, 'text': _text(said)})
                start, said = None, []
            else:
                start = time
        elif stripped:
            said.append(stripped)
    if said and start is not None:
        segments.append({'start': start, 'end': None, 'text': _text(said)})
    return _ends(_kept(segments))


def _write_bracket_times(segments, fps):
    return ''.join(f'[{_hmsf(segment["start"], fps)}]\n\n{_tagged(segment)}\n\n[{_hmsf(segment["end"], fps)}]\n\n'
                   for segment in _written(segments))


_rtf_layout('RTFBRACKETTIMES', 'RTF: bracketed start, the text, bracketed end', _sniff_bracket_times,
            _read_bracket_times, _write_bracket_times, ('UnknownSubtitle58',))


# --- Unknown 83: "1) 00:00:01:00 00:00:03:13 Durée 02:13 Lis : 32 Nbc : 12"

_DUREE = re.compile(r'^\d+\)\s+(\d+:\d+:\d+:\d+)\s+(\d+:\d+:\d+:\d+)\s+Dur[ée]e\s+\d+:\d+\s+Lis\s+:\s+\d+\s+Nbc\s+:\s+\d+$')


def _read_duree(lines_, fps):
    return _kept([{'start': _frames_clock(match.group(1), fps), 'end': _frames_clock(match.group(2), fps),
                   'text': _text(said)} for match, said in _blocks(lines_, lambda line: _DUREE.match(line.strip()))])


def _write_duree(segments, fps):
    out = []
    for index, segment in enumerate(_written(segments), 1):
        text = _tagged(segment)
        duration = max(0.0, float(segment['end']) - float(segment['start']))
        whole, millis = divmod(_millis(duration), 1000)
        if round(millis * fps / 1000.0) >= fps - 0.001:
            length = f'{whole + 1:02d}:00'
        else:
            length = f'{whole % 60:02d}:{_frame(millis, fps):02d}'
        frames = int(math.floor(_millis(duration) * fps / 1000.0 + 0.5))
        out.append(f'{index}) {_hmsf(segment["start"], fps, carry=True)} {_hmsf(segment["end"], fps, carry=True)} '
                   f'Durée {length} Lis : {round(frames / 2.0)} Nbc : {len(text)}\n{text}\n\n')
    return ''.join(out)


_rtf_layout('RTFDUREE', 'RTF: numbered times with Durée, Lis and Nbc', lambda lines_: any(_DUREE.match(line.strip()) for line in lines_),
            _read_duree, _write_duree, ('UnknownSubtitle83',))


# --- Unknown 101: "00:00:01.000 ===> 00:00:03.520                    0001"

_ARROW = re.compile(r'^(\d\d):(\d\d):(\d\d)\.(\d{3}) ===> (\d\d):(\d\d):(\d\d)\.(\d{3})\s{19,21}.+$')


def _read_arrow(lines_, _fps):
    return _kept([{'start': _seconds(*match.groups()[0:3], millis=match.group(4)),
                   'end': _seconds(*match.groups()[4:7], millis=match.group(8)), 'text': _text(said)}
                  for match, said in _blocks(lines_, lambda line: _ARROW.match(line))])


_CREDIT = ('author:', 'www.', '.com', '.org', 'text by', 'subtitles by', 'created by ', 'translated by ')


def _write_arrow(segments, _fps):
    segments = _written(segments)
    out = []
    for index, segment in enumerate(segments, 1):
        text = _plain(segment)
        count = f'{index:04d}'
        # The last subtitle saying who made them is the credit, as the
        # program that reads these marks it.
        if index == len(segments) and any(mark in text.lower() for mark in _CREDIT):
            count = 'CREDIT'
        out.append(f'{_clock_ms(segment["start"])} ===> {_clock_ms(segment["end"])}                    {count}\n{text}\n\n')
    return ''.join(out)


_rtf_layout('RTFARROW', 'RTF: start ===> end and a number, the text under it',
            lambda lines_: any(_ARROW.match(line) for line in lines_), _read_arrow, _write_arrow,
            ('UnknownSubtitle101',), frames=False)


# --- Unknown 55: "1:  00:00:01.00  00:00:03.13   [12]", the text, a blank line

_COUNTED = re.compile(r'^\d+:\s+(\d\d:\d\d:\d\d\.\d\d)\s+(\d\d:\d\d:\d\d\.\d\d)\s+\[\d+\]$')


def _read_counted(lines_, fps):
    return _kept([{'start': _frames_clock(match.group(1), fps), 'end': _frames_clock(match.group(2), fps),
                   'text': _text(said)}
                  for match, said in _blocks(lines_, lambda line: _COUNTED.match(line.strip().replace('*', '')))])


def _write_counted(segments, fps):
    return ''.join(f'{index}:  {_hmsf(segment["start"], fps, ".")}  {_hmsf(segment["end"], fps, ".")}   '
                   f'[{len(_tagged(segment))}]\n{_tagged(segment)}\n\n'
                   for index, segment in enumerate(_written(segments), 1))


_rtf_layout('RTFCOUNTED', 'RTF: numbered times and the text\'s length, the text under them',
            lambda lines_: any(_COUNTED.match(line.strip().replace('*', '')) for line in lines_),
            _read_counted, _write_counted, ('UnknownSubtitle55',))


# --- Unknown 45: "*         00001.00-00003.13 00.00 00.0 1 0001 00 16-090-090", seconds and frames

_CRULIC = re.compile(r'^\*\s+(\d{5})\.(\d\d)-(\d{5})\.(\d\d) \d\d.\d\d \d\d.\d \d \d{4} \d\d \d\d-\d{3}-\d{3}$')
_CRULIC_HEADER = '0 2 1.0 1.0 3.0 048 0400 0040 0500 100 100 0 100 0 6600 6600 01\nCRULIC R1\nST 0 EB 3.10\n@\n'


def _read_crulic(lines_, fps):
    return _kept([{'start': _seconds(0, 0, match.group(1), match.group(2), fps),
                   'end': _seconds(0, 0, match.group(3), match.group(4), fps), 'text': _text(said)}
                  for match, said in _blocks(lines_, lambda line: _CRULIC.match(line.strip()),
                                             lambda line: line.strip() not in ('', '@'))])


def _write_crulic(segments, fps):
    def time(seconds):
        whole, millis = divmod(_millis(seconds), 1000)
        return f'{whole:05d}.{_frame(millis, fps):02d}'
    return _CRULIC_HEADER + ''.join(
        f'*         {time(segment["start"])}-{time(segment["end"])} 00.00 00.0 1 {index:04d} 00 16-090-090\n{_plain(segment)}\n@\n'
        for index, segment in enumerate(_written(segments), 1))


_rtf_layout('RTFCRULIC', 'RTF: CRULIC cue list', lambda lines_: any(_CRULIC.match(line.strip()) for line in lines_),
            _read_crulic, _write_crulic, ('UnknownSubtitle45',))


# --- Unknown 23: a header of dates and times, then "        1:  00:00:01.00  00:00:03.13", the text

_PADDED = re.compile(r'^\s*\d+:\s+(\d\d:\d\d:\d\d.\d\d)\s+(\d\d:\d\d:\d\d.\d\d)\s*$')
_PADDED_HEADER = '''1ab

23/03/2012
03/05/2012
**:**:**.**
01:00:00.00
**:**:**.**
**:**:**.**
01:01:01.12
01:02:30.00
01:02:54.01
**:**:**.**
**:**:**.**
01:19:33.08
'''


def _read_padded(lines_, fps):
    return _kept([{'start': _frames_clock(match.group(1), fps), 'end': _frames_clock(match.group(2), fps),
                   'text': _text(said)} for match, said in _blocks(lines_, lambda line: _PADDED.match(line.rstrip()))])


def _write_padded(segments, fps):
    # Its first line is the programme's title; Subtitld has none to give.
    # The "\r" before a line end is Subtitle Edit's, kept so the file is
    # the one it writes (RTF ignores it).
    entries = ''.join(f'{index:>9}:  {_hmsf(segment["start"], fps, ".", carry=True)}  '
                      f'{_hmsf(segment["end"], fps, ".", carry=True)}\r\n{_tagged(segment)}\n'
                      for index, segment in enumerate(_written(segments), 1))
    return ('Subtitles\n' + _PADDED_HEADER + '\n' + entries).strip()


_rtf_layout('RTFPADDED', 'RTF: a dated header, then numbered times with the text under them',
            lambda lines_: any(_PADDED.match(line.rstrip()) for line in lines_), _read_padded, _write_padded,
            ('UnknownSubtitle23',))


# --- Unknown 37: Unknown 36's "00:00:01:00           ,           00:00:03:13           ,Text | Line two"

_COMMAS = re.compile(r'^(\d+:\d+:\d+:\d+)           ,           (\d+:\d+:\d+:\d+)           ,')


def _read_commas(lines_, fps):
    segments = []
    for line in lines_:
        match = _COMMAS.match(line)
        if match and len(line) > 57:
            segments.append({'start': _frames_clock(match.group(1), fps), 'end': _frames_clock(match.group(2), fps),
                             'text': _text(line[match.end():].replace(' | ', '\n').replace('|', '\n').split('\n'))})
    return _kept(segments)


def _write_commas(segments, fps):
    return ''.join(f'{_hmsf(segment["start"], fps)}           ,           {_hmsf(segment["end"], fps)}           ,'
                   f'{_plain(segment, " | ")}\n' for segment in _written(segments)).strip()


_rtf_layout('RTFCOMMAS', 'RTF: times and text between wide commas',
            lambda lines_: any(_COMMAS.match(line) and len(line) > 57 for line in lines_), _read_commas, _write_commas,
            ('UnknownSubtitle37',))


# --- Unknown 16 (.cip): Unknown 52's FILE_INFO header and "#00001<tab>start<tab>end<tab>duration..." rows

_CIP_ROW = re.compile(r'^#\d{5}\t(\d\d:\d\d:\d\d\.\d\d)\t(\d\d:\d\d:\d\d\.\d\d)\t\d\d:\d\d:\d\d\.\d\d\t.*$')
_CIP_HEADER = '''FILE_INFO_BEGIN
VIDEOFILE:
ORIG_TITLE: [TITLE]
PGM_TITLE:
EP_TITLE: 03
PROD:
TRANSL: SDI Media
CLIENT: FIC-HD
COMMENT:
TAPE#: TN10179565
CRE_DATE:
REP_DATE:
TR_DATE:
PROG_LEN:
SOM: 09:59:35:00
TRA_FONT:
LANG_CO: English
LIST_FONT: Arial Unicode MS 450
TV_SYS: 625/50
TV_FPS: EBU 625/50
LINE_LEN: 43.2
SW_VER: 2.25
FILE_INFO_END'''


def _read_cip(lines_, fps):
    return _kept([{'start': _frames_clock(match.group(1), fps), 'end': _frames_clock(match.group(2), fps),
                   'text': _text(said)} for match, said in _blocks(lines_, _CIP_ROW.match)])


def _write_cip(segments, fps):
    rows = []
    for index, segment in enumerate(_written(segments), 1):
        start, end = _hmsf(segment['start'], fps, '.'), _hmsf(segment['end'], fps, '.')
        # The duration is of the times as written, in frames.
        duration = max(0.0, _frames_clock(end, fps) - _frames_clock(start, fps))
        rows.append(f'#{index:05d}\t{start}\t{end}\t{_hmsf(duration, fps, ".")}\t#F\tCC00000D0\t#C \n{_plain(segment)}')
    return (_CIP_HEADER + '\n' + '\n'.join(rows)).strip()


_rtf_layout('RTFCIP', 'Cavena-style .cip script in RTF', lambda lines_: any(_CIP_ROW.match(line) for line in lines_),
            _read_cip, _write_cip, ('UnknownSubtitle16',), extensions=('cip', 'rtf'))


# --- Image Logic Autocaption (and Subtitle Edit's Unknown 21, the same):
# "    1<tab>00:00:01;00<tab>Hello world.<tab>"; a row with no text is when
# the subtitle before it goes; a line that starts with two tabs goes on.

_AUTOCAPTION_ROW = re.compile(r'^\s*\d+\t(\d\d:\d\d:\d\d;\d\d)(?:\t(.*))?$')


def _sniff_autocaption(lines_):
    found = [line for line in lines_ if line.strip()]
    return bool(found) and (found[0].startswith('#\tAppearance\tCaption')
                            or sum(1 for line in found if _AUTOCAPTION_ROW.match(line.rstrip())) >= 2)


def _read_autocaption(lines_, fps):
    marks = []
    for line in lines_:
        line = line.rstrip()
        match = _AUTOCAPTION_ROW.match(line)
        if match:
            marks.append({'start': _frames_clock(match.group(1), fps), 'end': None, 'lines': [(match.group(2) or '').strip()]})
        elif line.startswith('\t\t') and marks:
            marks[-1]['lines'].append(line.strip())
    segments = [{'start': mark['start'], 'end': None, 'text': _text(mark['lines'])} for mark in marks]
    for index, segment in enumerate(segments[:-1]):
        segment['end'] = segments[index + 1]['start']
    return _ends(_kept(segments))


def _write_autocaption(segments, fps):
    segments = _written(segments)
    out = ['#\tAppearance\tCaption\t', '']
    count = 1
    for index, segment in enumerate(segments):
        out.append(f'{count:>5}\t{_hmsf(segment["start"], fps, ";")}\t{_plain(segment, chr(10) + chr(9) + chr(9))}\t')
        out.append('\t\t\t\t')
        following = segments[index + 1] if index + 1 < len(segments) else None
        if following is None or abs(float(segment['end']) - float(following['start'])) > 0.05:
            count += 1
            out.append(f'{count:>5}\t{_hmsf(segment["end"], fps, ";")}')
        count += 1
    return '\n'.join(out) + '\n'


_rtf_layout('AUTOCAPTION', 'Image Logic Autocaption', _sniff_autocaption, _read_autocaption, _write_autocaption,
            ('ImageLogicAutocaption', 'UnknownSubtitle21'))


# --- numbered: "0001 00:00:01:00 00:00:03:13", the text under it. Four ways:
# RTF 1 (a [Header], a count after the times), RTF 2 (a [Header]),
# Unknown 24 (Unknown 18 in RTF: a blank line after the time) and
# Unknown 39 (Unknown 38 in RTF: the text right under the time).

_NUMBERED = re.compile(r'^\s*\d+ (\d\d[:;,]\d\d[:;,]\d\d[:;,]\d\d) (\d\d[:;,]\d\d[:;,]\d\d[:;,]\d\d)( \d+)?\s*$')
_HEADER_RATE = re.compile(r'^Frame Rate:\s*([\d.]+)\s*fps', re.I)


def _numbered_kind(lines_):
    """'rtf1', 'rtf2', 'numbered-blank' or 'numbered', or None."""
    times = [index for index, line in enumerate(lines_) if _NUMBERED.match(line)]
    if not times:
        return None
    header = any(line.strip() == '[Header]' for line in lines_[:times[0]])
    counted = all(_NUMBERED.match(lines_[index]).group(3) for index in times)
    if header or counted:
        return 'rtf1' if counted else 'rtf2'
    blank = all(index + 1 < len(lines_) and not lines_[index + 1].strip() for index in times)
    return 'numbered-blank' if blank else 'numbered'


def _read_numbered(lines_, fps):
    for line in lines_:
        match = _HEADER_RATE.match(line.strip())
        if match and 10 < float(match.group(1)) < 200:
            fps = float(match.group(1))
            break
    return _kept([{'start': _frames_clock(match.group(1), fps), 'end': _frames_clock(match.group(2), fps),
                   'text': _text(said)} for match, said in _blocks(lines_, _NUMBERED.match)])


def _rtf_header_layout(counted):
    def write(segments, fps):
        rate = _number(fps)
        out = ['{\\rtf1\\ansi\\ansicpg1252\\deff0\\deflang1039{\\fonttbl{\\f0\\fnil Arial;}}\n'
               '{\\colortbl ;\\red0\\green0\\blue0;}\n'
               '\\viewkind4\\uc1\\pard\\b\\f0\\fs24 [Header]\\par\n'
               'Max Characters Per Line: 36\\par\n'
               f'Frame Rate: {rate} fps\\par\n'
               f'TimeCode Format: {rate} frames/sec\\par\n'
               '[/Header]\\par\n\\par\n\\par\n\n']
        for index, segment in enumerate(_written(segments), 1):
            out.append(f'\\pard {index:04d} {_hmsf(segment["start"], fps)} {_hmsf(segment["end"], fps)} '
                       f'{"27 " if counted else ""}\\par\n\\par\n'
                       f'\\pard\\qc\\cf1\\outl {rtf.part(_plain(segment))}\\par\n\\cf0\\outl0\\par\n')
        out.append('}\n')
        return ''.join(out)
    return write


def _register_numbered(id_, name, kind, se_class, write=None, inner=None):
    def sniff(text, _extension):
        return rtf.is_rtf(text) and _numbered_kind(_unwrapped(text).split('\n')) == kind

    def read(text, fps):
        if not rtf.is_rtf(text):
            raise ValueError('not RTF')
        return _read_numbered(_unwrapped(text).split('\n'), fps)
    if inner:
        def write(segments, fps):
            return rtf.wrap(inner(segments, fps))
    register(Layout(id=id_, name=name, extensions=('rtf',), sniff=sniff, read=read, write=write, se_class=se_class,
                    family='lines', stage='first', frames=True))


def _write_numbered_blank(segments, fps):
    # Unknown 18's "\r\n" line ends inside Subtitle Edit's own, as it writes them.
    return ''.join(f'{index:04d} {_hmsf(segment["start"], fps)} {_hmsf(segment["end"], fps)} \r\n\r\n{_tagged(segment)}\r\n\n'
                   for index, segment in enumerate(_written(segments), 1)).strip()


def _write_numbered(segments, fps):
    return ''.join(f'{index} {_hmsf(segment["start"], fps)} {_hmsf(segment["end"], fps)}\n{_plain(segment)}\n\n'
                   for index, segment in enumerate(_written(segments)))


_register_numbered('RTF1', 'RTF 1 (numbered times and a reading count)', 'rtf1', ('Rtf1',), write=_rtf_header_layout(True))
_register_numbered('RTF2', 'RTF 2 (numbered times)', 'rtf2', ('Rtf2',), write=_rtf_header_layout(False))
_register_numbered('RTFNUMBEREDBLANK', 'RTF: numbered times, a blank line, the text', 'numbered-blank',
                   ('UnknownSubtitle24',), inner=_write_numbered_blank)
_register_numbered('RTFNUMBERED', 'RTF: numbered times, the text under them', 'numbered',
                   ('UnknownSubtitle39',), inner=_write_numbered)


# --- f4's RTF export: the f4 text above in a document

_rtf_layout('F4RTF', 'f4 transcript (RTF)', lambda lines_: bool(_F4_MARK.search('\n'.join(lines_))),
            lambda lines_, _fps: _read_f4('\n'.join(lines_)), _write_f4, ('F4Rtf',), frames=False)
