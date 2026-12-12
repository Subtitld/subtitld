"""Batch C: layouts of one subtitle a line, its times inline (and the
transcripts and chapter lists laid out so), and the layouts wrapped in RTF.

The first one here is the worked example for the others.
"""
import re

from subtitld.modules.layouts import Layout, common, register

# --------------------------------------------------------------- dot frames
# "00:00:01.00 00:00:03.13 Hello world.//Second line": start and end with
# frames after the dot (Subtitle Edit's Unknown 57), "//" between lines.

_DOT_FRAMES = re.compile(r'^(\d\d):(\d\d):(\d\d)\.(\d\d) (\d\d):(\d\d):(\d\d)\.(\d\d) (.*)$')


def _dot_frames_time(groups, fps):
    hours, minutes, secs, frames = (int(value) for value in groups)
    return common.rounded(hours * 3600 + minutes * 60 + secs + frames / fps)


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
    def time(seconds):
        return common.clock(seconds, fraction='ff', fps=fps, fraction_separator='.')
    return ''.join(f'{time(segment["start"])} {time(segment["end"])} {common.joined(segment, "//")}\n'
                   for segment in segments if common.lines(segment))


register(Layout(
    id='DOTFRAMESLINE', name='Times with frames after a dot, a subtitle a line ("//" between lines)',
    extensions=('txt',), sniff=_sniff_dot_frames, read=_read_dot_frames, write=_write_dot_frames,
    se_class=('UnknownSubtitle57',), family='lines', stage='first', frames=True))
