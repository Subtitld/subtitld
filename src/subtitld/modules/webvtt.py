"""WebVTT (.vtt): read the files browsers and players read, write what they show.

Reading forgives, as for SRT (modules.srt):

- the bytes are decoded as SRT's are (a byte order mark, else UTF-8, else
  the detected encoding), with any line ends;
- the header ("WEBVTT", a title, header lines) and the NOTE, STYLE and
  REGION blocks are not subtitles; a NOTE block is a note
  (modules.review) on the cue after it; the colours a STYLE block gives classes
  (``::cue(.gold) { color: #ffd700 }``) are kept for the cues, and so are
  its bold (font-weight bold, or 600 and up), italic (font-style italic or
  oblique) and underline (text-decoration underline), which Apple TV+'s
  files give their classes with the colour;
- cues are found by their timing lines: an identifier before one is
  skipped, hours may be left out, a comma reads as the dot; the cue settings
  give where the subtitle sits (``line:``, ``align:``, ``position:``) and
  whether it is written down the picture (``vertical:rl`` or ``lr``, the
  subtitle's 'writing'), where ``line:`` then counts across, from the side
  the columns start at, and ``position:`` down;
- the cue text keeps <i>, <b> and <u>, and <ruby> with its readings
  (<rt>), which Subtitld keeps the same way; <c.class> takes the colour
  (and the bold, italic, underline) its class has (WebVTT's own colour
  classes, or a STYLE block's);
  <v Name> is the subtitle's speaker; <lang> goes; karaoke timestamps
  (<00:00:01.500>) time it word by word (modules.segment), each piece
  lasting to the next and the last to the cue's end; entities (&amp;,
  &lt;, &nbsp;, ...) are characters.

Writing gives "WEBVTT" and the cues in order of start, each after its
notes as NOTE blocks when the export asks for them (export_options): times as
"HH:MM:SS.mmm"; italic, bold and underline as tags (WebVTT has no
strikeout); a ruby around each reading and what it reads; a colour as a
class, WebVTT's own where it is one of them, else one a STYLE block
defines; the position as cue settings, ``vertical:`` with them for a
subtitle written in columns; the speaker as a voice tag when
asked; &, < and > escaped; no blank line in a cue and no "-->" in its text.
A subtitle timed word by word (its text with karaoke codes, as
export_options.prepare gives one) has a timestamp before each piece but a
first that starts with the cue; a pause between two is lost, as WebVTT has
none.
"""

import html
import re

from subtitld.modules import karaoke, markup, position
from subtitld.modules.srt import decode
from subtitld.modules.video_link import web_link

_STAMP = r'(?:(\d+):)?(\d{1,2}):(\d{1,2})(?:[.,](\d+))?'
_TIMING = re.compile(r'^\s*' + _STAMP + r'\s*-{1,2}>\s*' + _STAMP + r'(.*)$')
_BLOCK = re.compile(r'^(NOTE|STYLE|REGION)(?:[ \t]|$)')
_TAG = re.compile(r'<(/?)([a-zA-Z]*)((?:\.[\w-]+)*)(?:[ \t]+([^>]*))?>|<(\d[\d:.]*)>')
_CUE_RULE = re.compile(r'::cue\(\s*(?:c)?\.([\w-]+)\s*\)\s*\{([^}]*)\}')
_CSS_COLOR = re.compile(r'(?:^|;)\s*color\s*:\s*([^;]+)')
_CSS_WEIGHT = re.compile(r'(?:^|;)\s*font-weight\s*:\s*([^;]+)')
_CSS_STYLE = re.compile(r'(?:^|;)\s*font-style\s*:\s*([^;]+)')
_CSS_DECORATION = re.compile(r'(?:^|;)\s*text-decoration(?:-line)?\s*:\s*([^;]+)')

# WebVTT's own colour classes, which players colour without a STYLE block.
DEFAULT_CLASSES = {
    'white': '#ffffff', 'lime': '#00ff00', 'cyan': '#00ffff', 'red': '#ff0000',
    'yellow': '#ffff00', 'magenta': '#ff00ff', 'blue': '#0000ff', 'black': '#000000',
}


def _seconds(hours, minutes, seconds, fraction):
    value = int(hours or 0) * 3600 + int(minutes) * 60 + int(seconds)
    if fraction:
        value += int(fraction) / 10 ** len(fraction)
    return round(value, 3)


def _style_classes(css):
    """{class: {'color': '#rrggbb', 'b', 'i', 'u': True}} for the
    ::cue(.class) rules of a STYLE block, what each one sets."""
    classes = {}
    for match in _CUE_RULE.finditer(css):
        rule, found = match.group(2), {}
        color = _CSS_COLOR.search(rule)
        if color and markup.color_hex(color.group(1).strip()):
            found['color'] = markup.color_hex(color.group(1).strip())
        weight = _CSS_WEIGHT.search(rule)
        if weight:
            weight = weight.group(1).strip().lower()
            if weight in ('bold', 'bolder') or (weight.isdigit() and int(weight) >= 600):
                found['b'] = True
        style = _CSS_STYLE.search(rule)
        if style and style.group(1).strip().lower().split()[:1] in (['italic'], ['oblique']):
            found['i'] = True
        decoration = _CSS_DECORATION.search(rule)
        if decoration and 'underline' in decoration.group(1).lower().split():
            found['u'] = True
        if found:
            classes.setdefault(match.group(1), {}).update(found)
    return classes


# A cue written down the picture, as the subtitle's 'writing' says it.
_VERTICAL = {'rl': 'vertical-rl', 'lr': 'vertical-lr'}
_VERTICAL_OUT = {value: key for key, value in _VERTICAL.items()}


def _keypad(settings):
    """Where cue settings put a subtitle, as a keypad number (2: bottom centre)."""
    values = dict(token.split(':', 1) for token in settings.split() if ':' in token)
    if values.get('vertical') in _VERTICAL:
        return _keypad_down(values, _VERTICAL[values['vertical']])
    row, column = 0, 1                                     # bottom, centre
    line = values.get('line', '').split(',')[0]
    if line.endswith('%'):
        try:
            percent = float(line[:-1])
        except ValueError:
            percent = 100
        row = 2 if percent <= 33 else 1 if percent < 66 else 0
    elif re.fullmatch(r'-?\d+', line):
        row = 2 if int(line) >= 0 else 0
    align = values.get('align', '')
    if align in ('start', 'left'):
        column = 0
    elif align in ('end', 'right'):
        column = 2
    elif not align and values.get('position', '').split(',')[0].endswith('%'):
        try:
            percent = float(values['position'].split(',')[0][:-1])
            column = 0 if percent < 33 else 2 if percent > 66 else 1
        except ValueError:
            pass
    return (1, 4, 7)[row] + column


def cue_text(text, classes=None, stamps=None):
    """(text with tags, speaker or None) for a cue's WebVTT text. Given a
    list `stamps`, each karaoke timestamp is karaoke.MARK in the text and
    its time in seconds in `stamps`."""
    classes = dict(DEFAULT_CLASSES, **(classes or {}))
    out = []
    stack = []                                  # [(tag name, what closes what it opened)]
    speaker = None
    position = 0
    for match in _TAG.finditer(text):
        if match.start() > position:
            out.append(html.unescape(text[position:match.start()]))
        position = match.end()
        if match.group(5):                      # a karaoke timestamp
            stamp = re.fullmatch(_STAMP, match.group(5))
            if stamps is not None and stamp:
                out.append(karaoke.MARK)
                stamps.append(_seconds(*stamp.groups()))
            continue
        closing, name, dotted = match.group(1), match.group(2).lower(), match.group(3)
        if closing:
            for index in range(len(stack) - 1, -1, -1):
                if stack[index][0] == name:
                    # Close down to it, then open again what was inside it
                    # and is still open, so the tags stay well nested.
                    for item in reversed(stack[index:]):
                        out.append(item[1])
                    reopen = stack[index + 1:]
                    del stack[index:]
                    for item in reopen:
                        out.append(item[2])
                        stack.append(item)
                    break
            continue
        opened, closer = '', ''
        if name in ('i', 'b', 'u', 'ruby', 'rt'):
            opened, closer = f'<{name}>', f'</{name}>'
        elif name == 'c':
            # What its classes set, a colour class of WebVTT's own being
            # a colour alone; the first class with a colour gives it.
            sets = [{'color': classes[c]} if isinstance(classes[c], str) else classes[c]
                    for c in dotted.split('.') if c in classes]
            color = next((found['color'] for found in sets if found.get('color')), '')
            tags = [tag for tag in ('b', 'i', 'u') if any(found.get(tag) for found in sets)]
            opened = (f'<font color="{color}">' if color else '') + ''.join(f'<{tag}>' for tag in tags)
            closer = ''.join(f'</{tag}>' for tag in reversed(tags)) + ('</font>' if color else '')
        elif name == 'v':
            voice = html.unescape((match.group(4) or '').strip())
            if voice and speaker is None:
                speaker = voice
            elif voice and voice != speaker:
                out.append(f'{voice}: ')
        out.append(opened)
        stack.append((name, closer, opened))
    if position < len(text):
        out.append(html.unescape(text[position:]))
    for item in reversed(stack):
        out.append(item[1])
    return ''.join(out), speaker


def _keypad_down(values, writing):
    """_keypad for a cue written down the picture. Its line counts across
    from the side the columns start at — the right for vertical:rl — and
    a line it does not give is the last one, the far side, as WebVTT puts
    one; its position and align say how far down, the middle when they do
    not."""
    first, last = (2, 0) if writing == 'vertical-rl' else (0, 2)
    column, row = last, 1
    line = values.get('line', '').split(',')[0]
    if line.endswith('%'):
        try:
            percent = float(line[:-1])
        except ValueError:
            percent = 100
        from_first = 0 if percent <= 33 else 1 if percent < 66 else 2
        column = (first, 1, last)[from_first]
    elif re.fullmatch(r'-?\d+', line):
        column = first if int(line) >= 0 else last
    align = values.get('align', '')
    if align in ('start', 'left'):
        row = 2
    elif align in ('end', 'right'):
        row = 0
    elif not align and values.get('position', '').split(',')[0].endswith('%'):
        try:
            percent = float(values['position'].split(',')[0][:-1])
            row = 2 if percent < 33 else 0 if percent > 66 else 1
        except ValueError:
            pass
    return (1, 4, 7)[row] + column


def parse(text):
    """The subtitles in WebVTT text: [{'start', 'end', 'text'[, 'speaker']}], by start."""
    lines = text.split('\n')
    index = 0
    classes = {}
    if lines and lines[0].lstrip('﻿').startswith('WEBVTT'):
        while index < len(lines) and lines[index].strip():
            index += 1
    segments = []
    notes = []                  # [(the time of the cue it comes before, None, text)]
    waiting = []                # NOTE blocks read, for the next cue
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            index += 1
            continue
        block = _BLOCK.match(line)
        if block and not _TIMING.match(line):
            body = []
            index += 1
            while index < len(lines) and lines[index].strip():
                body.append(lines[index])
                index += 1
            if block.group(1) == 'STYLE':
                classes.update(_style_classes(' '.join([line[5:]] + body)))
            elif block.group(1) == 'NOTE':
                said = '\n'.join(part.strip() for part in [line[4:]] + body if part.strip())
                if said:
                    waiting.append(said)
            continue
        timing = _TIMING.match(line)
        if not timing:
            # A cue's identifier, or a stray line: either way not text.
            index += 1
            continue
        body = []
        index += 1
        while index < len(lines) and lines[index].strip() and not _TIMING.match(lines[index]):
            body.append(lines[index].strip())
            index += 1
        groups = timing.groups()
        start, end = _seconds(*groups[0:4]), _seconds(*groups[4:8])
        stamps = []
        text_, speaker = cue_text('\n'.join(body), classes, stamps)
        text_ = '\n'.join(part.strip() for part in text_.split('\n') if part.strip())
        if stamps:
            # Timed word by word: the text before the first timestamp from
            # the cue's start, each piece to the next, the last to its end.
            starts = [start] + [min(max(start, stamp), end) for stamp in stamps]
            times = [(at - start, (starts[number + 1] if number + 1 < len(starts) else end) - start, {})
                     for number, at in enumerate(starts)]
            text_ = karaoke.pieces_at(karaoke.MARK + text_, times) or text_.replace(karaoke.MARK, '')
        keypad = _keypad(groups[8] or '')
        if keypad != 2:
            if isinstance(text_, list):
                text_[0]['text'] = markup.with_alignment('', keypad) + text_[0]['text']
            else:
                text_ = markup.with_alignment('', keypad) + text_
        segment = {'start': start, 'end': max(start, end), 'text': text_}
        notes += [(start, None, said) for said in waiting]
        waiting = []
        vertical = re.search(r'(?:^|\s)vertical:(rl|lr)(?:\s|$)', groups[8] or '')
        if vertical:
            segment['writing'] = _VERTICAL[vertical.group(1)]
        if speaker:
            segment['speaker'] = speaker
        segments.append(segment)
    segments.sort(key=lambda segment: segment['start'])
    # A NOTE block is a note on the cue after it (one after the last, on
    # the last): modules.review.
    notes += [(float('inf'), None, said) for said in waiting]
    if notes and segments:
        from subtitld.modules import review
        review.attach_read_notes(segments, notes)
    return segments


def read(path):
    """The subtitles in the WebVTT file at `path`."""
    with open(path, 'rb') as vtt_file:
        return parse(decode(vtt_file.read()))


def format_time(seconds):
    """WebVTT time for `seconds`: "HH:MM:SS.mmm", to the nearest millisecond."""
    total = max(0, int(round(float(seconds) * 1000)))
    hours, rest = divmod(total, 3600000)
    minutes, rest = divmod(rest, 60000)
    secs, millis = divmod(rest, 1000)
    return f'{hours:02d}:{minutes:02d}:{secs:02d}.{millis:03d}'


def _share(value):
    """A share of the picture as a cue setting says it: '72.5%', never off it."""
    return f'{round(min(max(value, 0.0), 100.0), 1):g}%'


def _settings(keypad, writing='', place=position.NOWHERE):
    """Cue settings that put a subtitle at `keypad`, by the margins `place`
    (modules.position) holds where it holds any, written down the picture
    where `writing` says so."""
    if writing in _VERTICAL_OUT:
        return _settings_down(keypad, writing, place)
    across, down = position.as_percent(place.h), position.as_percent(place.v)
    column, row = (keypad - 1) % 3, (keypad - 1) // 3
    settings = []
    if down is not None:
        settings.append('line:' + (f'{_share(100 - down)},end', f'{_share(50 + down)},center', _share(down))[row])
    elif row:
        settings.append(('', 'line:50%,center', 'line:0')[row])
    if column == 1:
        if across:
            settings.append(f'position:{_share(50 + across)} align:center')
    else:
        across = 10 if across is None else across
        settings.append(f'position:{_share(across)} align:start' if column == 0 else
                        f'position:{_share(100 - across)} align:end')
    return ' '.join(settings)


def _settings_down(keypad, writing, place=position.NOWHERE):
    """_settings for a subtitle written down the picture. The line is
    always given, the far side included, so the file says which side
    without leaning on WebVTT's rule for a cue that gives none."""
    across, down = position.as_percent(place.h), position.as_percent(place.v)
    column, row = (keypad - 1) % 3, (keypad - 1) // 3
    first = 2 if writing == 'vertical-rl' else 0
    if across is None:
        line = 'line:0' if column == first else 'line:50%,center' if column == 1 else 'line:-1'
    elif column == 1:
        # Counted from the side the columns start at; a margin goes right.
        line = f'line:{_share(50 - across if first == 2 else 50 + across)},center'
    else:
        line = f'line:{_share(across)}' if column == first else f'line:{_share(100 - across)},end'
    settings = [f'vertical:{_VERTICAL_OUT[writing]}', line]
    if row == 1:
        if down:
            settings.append(f'position:{_share(50 + down)} align:center')
    else:
        down = 10 if down is None else down
        settings.append(f'position:{_share(down)} align:start' if row == 2 else
                        f'position:{_share(100 - down)} align:end')
    return ' '.join(settings)


def _escape(text):
    return text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def _class_for(color, classes):
    for name, value in DEFAULT_CLASSES.items():
        if value == color:
            return name
    return classes.setdefault(color, 'color_' + color.lstrip('#'))


def _nested_cue(runs, classes):
    """Runs of one stretch as WebVTT cue text: tags well nested, a colour as
    a class."""
    out = []
    stack = []
    for run, style in runs:
        if not run:
            continue
        wanted = ([('c', _class_for(style.color, classes))] if style.color else []) + \
                 [(name, True) for name, field in (('b', 'bold'), ('i', 'italic'), ('u', 'underline')) if getattr(style, field)]
        keep = 0
        while keep < len(stack) and stack[keep] in wanted:
            keep += 1
        for name, _value in reversed(stack[keep:]):
            out.append(f'</{name}>')
        del stack[keep:]
        for name, value in wanted:
            if (name, value) not in stack:
                out.append(f'<c.{value}>' if name == 'c' else f'<{name}>')
                stack.append((name, value))
        out.append(_escape(run))
    for name, _value in reversed(stack):
        out.append(f'</{name}>')
    return ''.join(out)


def _cue_body(text, classes):
    """The text as WebVTT cue text. A ruby is written the way WebVTT writes
    one, which is the way Subtitld keeps it."""
    out = []
    for group in markup.ruby_groups(markup.spans(text)):
        if group[0] == 'plain':
            out.append(_nested_cue(group[1], classes))
            continue
        base, reading = _nested_cue(group[1], classes), _nested_cue(group[2], classes)
        out.append(f'<ruby>{base}<rt>{reading}</rt></ruby>' if base and reading else base + reading)
    return ''.join(out)


def _timestamped(body, times, start, end):
    """A cue's text with karaoke.MARK before each piece made a timestamp:
    none before a first piece starting with the cue, and none that would not
    fall after the one before and before the cue's end."""
    out, last = [], start
    for number, part in enumerate(body.split(karaoke.MARK)):
        if number:
            at = round(start + times[number - 1][0], 3)
            if last < at < end:
                out.append(f'<{format_time(at)}>')
                last = at
        out.append(part)
    return ''.join(out)


# A NOTE block after the header, "Video: <link>": where the video was downloaded from (modules/video_link.py).
VIDEO_NOTE = 'Video: '


def video_link(text):
    """The link a NOTE block of WebVTT text says the video was downloaded from, or None."""
    in_note = False
    for line in text.split('\n'):
        line = line.strip()
        if not line:
            in_note = False
        elif _TIMING.match(line):
            return None  # the cues: a NOTE among them is no header's
        elif line == 'NOTE' or line.startswith(('NOTE ', 'NOTE\t')):
            in_note = True
            line = line[4:].strip()
        if in_note and line.startswith(VIDEO_NOTE):
            return web_link(line[len(VIDEO_NOTE):]) or None
    return None


def read_video_link(path):
    with open(path, 'rb') as vtt_file:
        return video_link(decode(vtt_file.read()))


# How cues are written (the export's vtt_layout): with no identifier, or
# numbered from 1 as SRT numbers them.
LAYOUTS = {'plain': 'WebVTT', 'numbered': 'WebVTT, cues numbered'}


def numbered(text):
    """Whether WebVTT text gives its cues numbers (1, 2, 3...) as their
    identifiers, as SRT does: most of its cues, the first one 1."""
    identifiers = re.findall(r'(?m)^[ \t]*(\S[^\n]*)\n[^\n]*-->', text)
    numbers = [identifier for identifier in identifiers if identifier.strip().isdigit()]
    return bool(numbers) and numbers[0].strip() == '1' and len(numbers) * 2 > len(identifiers)


def write(segments, voices=False, video_url=None, numbers=False):
    """WebVTT text for `segments`; with `voices`, each subtitle's speaker as
    a voice tag; with `video_url`, a NOTE that names it (VIDEO_NOTE); with
    `numbers`, each cue's number, from 1, as its identifier (as SRT numbers
    them, and Subtitle Edit's "WebVTT File with#"), under "WEBVTT FILE"."""
    classes = {}                                # '#rrggbb': class, for the STYLE block
    cues = []
    for segment in sorted(segments, key=lambda s: (float(s.get('start', 0)), float(s.get('end', 0)))):
        raw = str(segment.get('text') or '').replace('\r\n', '\n').replace('\r', '\n')
        start = float(segment.get('start', 0))
        end = max(start, float(segment.get('end', start)))
        timed = karaoke.pieces_of(raw)
        if timed:
            raw, times = karaoke.marked_text(timed)
        lead, rest = markup.split_lead(raw)
        lines = [line.strip() for line in rest.split('\n')]
        rest = '\n'.join(line for line in lines if line)
        if not markup.plain(rest.replace(karaoke.MARK, '')).strip():
            continue
        body = _cue_body(rest, classes)
        if timed:
            body = _timestamped(body, times, start, end)
        speaker = str(segment.get('speaker') or '').strip()
        if voices and speaker:
            body = f'<v {_escape(speaker)}>' + body
        settings = _settings(markup.alignment(lead), position.writing(segment),
                             position.exported(segment, markup.alignment(lead)))
        for note in segment.get('note_lines') or []:
            # Its notes before it, a NOTE block each: no blank line in one, no "-->".
            said = [line.strip().replace('-->', '\u2192') for line in str(note).split('\n') if line.strip()]
            if said:
                cues.append('NOTE\n' + '\n'.join(said))
        identifier = f'{sum(1 for cue in cues if not cue.startswith("NOTE")) + 1}\n' if numbers else ''
        cues.append(identifier + f'{format_time(start)} --> {format_time(end)}' + (f' {settings}' if settings else '')
                    + '\n' + body)
    # Numbered cues under "WEBVTT FILE", as the players and tools that
    # number them write it (WebVTT allows words after the signature).
    head = 'WEBVTT FILE\n' if numbers else 'WEBVTT\n'
    link = web_link(video_url)
    if link and '-->' not in link:
        head += f'\nNOTE\n{VIDEO_NOTE}{link}\n'
    if classes:
        head += '\nSTYLE\n' + '\n'.join(f'::cue(.{name}) {{ color: {color}; }}' for color, name in classes.items()) + '\n'
    return head + ('\n' + '\n\n'.join(cues) + '\n' if cues else '')


def save(path, segments, voices=False, video_url=None, numbers=False):
    """Write `segments` to `path` as WebVTT (always UTF-8, as WebVTT is)."""
    with open(path, 'w', encoding='utf-8', newline='\n') as vtt_file:
        vtt_file.write(write(segments, voices, video_url, numbers))
