"""What the layouts share: times in their many notations, a subtitle's
lines as plain text, and the frame arithmetic.

Times are seconds (floats, rounded to the millisecond) everywhere in
Subtitld; these turn them into a layout's notation and back.
"""
import re

from subtitld.modules import markup

DEFAULT_FPS = 25.0


def rounded(seconds):
    return round(max(0.0, float(seconds)), 3)


# ------------------------------------------------------------------ frames

def to_frames(seconds, fps=DEFAULT_FPS):
    """Whole frames in `seconds` at `fps`, rounded to the nearest."""
    return int(round(float(seconds) * float(fps)))


def from_frames(frames, fps=DEFAULT_FPS):
    return rounded(int(frames) / float(fps))


def split(seconds, fps=None):
    """(hours, minutes, seconds, fraction) of `seconds`: the fraction in
    frames at `fps`, else in milliseconds. A fraction that rounds up to a
    whole second carries into it."""
    if fps:
        total = to_frames(seconds, fps)
        per_second = int(round(float(fps)))
        whole, fraction = divmod(total, per_second)
    else:
        total = int(round(float(seconds) * 1000))
        whole, fraction = divmod(total, 1000)
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    return hours, minutes, secs, fraction


def clock(seconds, separator=':', fraction='ms', fps=DEFAULT_FPS, hour_digits=2, fraction_separator=None):
    """`seconds` as "HH:MM:SS<sep>FFF": `fraction` is 'ms' (three digits),
    'cs' (hundredths), 'ds' (tenths), 'ff' (frames at `fps`, two digits)
    or None (whole seconds). `separator` goes between the clock's fields,
    `fraction_separator` (default: "," for ms, "." for cs and ds, ":" for
    frames) before the fraction."""
    if fraction == 'ff':
        hours, minutes, secs, part = split(seconds, fps)
        text = f'{part:02d}'
    else:
        hours, minutes, secs, millis = split(seconds)
        if fraction == 'cs':
            part, carry = divmod(int(round(millis / 10)), 100)
            text = f'{part:02d}'
        elif fraction == 'ds':
            part, carry = divmod(int(round(millis / 100)), 10)
            text = f'{part:d}'
        else:
            carry, text = 0, f'{millis:03d}'
        if fraction in ('cs', 'ds') and carry:
            return clock(rounded(int(seconds) + 1), separator, fraction, fps, hour_digits, fraction_separator)
    head = f'{hours:0{hour_digits}d}{separator}{minutes:02d}{separator}{secs:02d}'
    if fraction is None:
        return head
    if fraction_separator is None:
        fraction_separator = {'ms': ',', 'cs': '.', 'ds': '.', 'ff': ':'}[fraction]
    return head + fraction_separator + text


_CLOCK = re.compile(r'^\s*(?:(\d+)[:.;])?(\d{1,2})[:.;](\d{1,2})(?:([:.,;])(\d{1,3}))?\s*$')


def parse_clock(text, fps=DEFAULT_FPS, frames=None):
    """Seconds of a clock "H:MM:SS", "HH:MM:SS,mmm", "HH:MM:SS:FF"... The
    fraction is frames when `frames` is True, milliseconds (or tenths,
    hundredths by its digits) when False; when None, a ":" or ";" before
    it means frames and "," or "." a decimal fraction."""
    match = _CLOCK.match(text)
    if not match:
        raise ValueError(f'not a time: {text!r}')
    hours, minutes, secs, mark, part = match.groups()
    value = int(hours or 0) * 3600 + int(minutes) * 60 + int(secs)
    if part:
        as_frames = frames if frames is not None else mark in ':;'
        value += int(part) / float(fps) if as_frames else int(part) / 10 ** len(part)
    return rounded(value)


def feet_frames(seconds, fps=DEFAULT_FPS, per_foot=16):
    """`seconds` as 35 mm film's feet and frames, "FEET.FF" (16 frames a foot)."""
    feet, frames = divmod(to_frames(seconds, fps), per_foot)
    return f'{feet}.{frames:02d}'


def parse_feet_frames(text, fps=DEFAULT_FPS, per_foot=16):
    feet, _dot, frames = text.strip().partition('.')
    return from_frames(int(feet) * per_foot + int(frames or 0), fps)


# ------------------------------------------------------------------- text

def lines(segment):
    """A subtitle's lines as plain text, no markup, the empty ones gone."""
    text = markup.plain(str(segment.get('text') or '')).replace('\r\n', '\n').replace('\r', '\n')
    return [line.strip() for line in text.split('\n') if line.strip()]


def italic(segment):
    """True when the whole of a subtitle's text is italic."""
    _lead, rest = markup.split_lead(str(segment.get('text') or ''))
    runs = [style for run, style in markup.without_readings(markup.spans(rest)) if run.strip()]
    return bool(runs) and all(style.italic for style in runs)


def joined(segment, separator='\n'):
    return separator.join(lines(segment))


def text_of(lines_, italic_=False):
    """Subtitld's text for `lines_`, in italics when `italic_`."""
    body = '\n'.join(line.strip() for line in lines_ if line.strip())
    return f'<i>{body}</i>' if italic_ and body else body


def html_text(text):
    """A layout's text that uses <i>, <b>, <u> and <br> (or "|") as tags,
    as Subtitld's markup: those three kept, <br> a line break, the rest
    dropped."""
    text = re.sub(r'<\s*br\s*/?\s*>', '\n', text, flags=re.I)
    text = re.sub(r'<(?!/?[biu]\s*>)[^>]*>', '', text)
    return '\n'.join(line.strip() for line in text.split('\n') if line.strip())


def ends_at_next(segments, tail=2.0):
    """Give each subtitle with no end the next one's start (the last one,
    `tail` seconds), for the layouts that only say when a subtitle begins."""
    for index, segment in enumerate(segments):
        if segment.get('end') is None:
            following = segments[index + 1]['start'] if index + 1 < len(segments) else None
            segment['end'] = following if following is not None else rounded(segment['start'] + tail)
    return segments


def nonempty_lines(text):
    return [line for line in text.split('\n') if line.strip()]
