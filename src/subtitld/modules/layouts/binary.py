"""Batch F: the binary layouts Subtitle Edit reads (Wincaps, Avid STL, IAI,
PNS...), read as its readers read them.

None of these is written down by its maker: what is known of each is what
Subtitle Edit's reader (src/libse/SubtitleFormats/<class>.cs, MIT) makes
of the bytes, and that is followed here, its quirks included where they
decide which times or words come out. Subtitle Edit writes only Avid STL
of them, so only Avid STL is written here.

Times counted in frames are at the video's rate (else 25), as Subtitle
Edit counts them at its current frame rate; the NTSC rates are the exact
1000/1001 ones. Where a layout carries no end time Subtitle Edit makes one
from the text's length (its "recalculate durations" at its default
settings), and so does this.
"""
import math
import re

from subtitld.modules.layouts import Layout, common, jet, rtf, register

# ------------------------------------------------------------ Subtitle Edit's arithmetic


def _rate(fps):
    """The rate frames are counted at: 29.97 is 30000/1001, and so on."""
    fps = float(fps or 25.0)
    for nominal in (24, 30, 60):
        if abs(fps - nominal * 1000 / 1001) < 0.001:
            return nominal * 1000 / 1001
    return fps


def _half_up(value):
    """Rounded as .NET's MidpointRounding.AwayFromZero rounds."""
    return math.floor(value + 0.5) if value >= 0 else -math.floor(-value + 0.5)


def _frames_ms(frames, fps):
    return _half_up(frames * 1000.0 / _rate(fps))


def _frames_ms_999(frames, fps):
    """Frames as the milliseconds of a time code, never a whole second."""
    return min(_frames_ms(frames, fps), 999)


def _time(hours, minutes, seconds, millis):
    return (hours * 3600 + minutes * 60 + seconds) * 1000 + millis


def _seconds(millis):
    return round(millis / 1000.0, 3)


def _signed32(value):
    return value - 0x100000000 if value & 0x80000000 else value


_TAGS = re.compile(r'<[^>]*>|\{[^}]*\}')
_CONTROL = re.compile('[\x00-\x1f\x7f-\x9f]')

# Subtitle Edit's default settings, which its readers use for the times a
# layout leaves out.
_MIN_GAP_MS = 24
_MIN_SHOWN_MS = 1000
_MAX_SHOWN_MS = 8000
_MAX_CPS = 25.0
_OPTIMAL_CPS = 15.0


def _characters(text):
    """Characters counted for reading speed: no tags, no line breaks."""
    return len(_CONTROL.sub('', _TAGS.sub('', text)))


def _optimal_ms(text):
    """How long Subtitle Edit shows `text` by default (GetOptimalDisplayMilliseconds)."""
    duration = _characters(text) / _OPTIMAL_CPS * 1000
    if duration < 1400:
        duration *= 1.2
    elif duration < 1400 * 1.2:
        duration = 1400 * 1.2
    elif duration > 2900:
        duration = max(2900, duration * 0.96)
    return min(max(duration, _MIN_SHOWN_MS), _MAX_SHOWN_MS)


def _gap_before_next(cues, index, end):
    """`end`, kept the minimum gap before the next cue starts."""
    if index + 1 < len(cues):
        end = min(end, cues[index + 1]['start'] - _MIN_GAP_MS)
    return end if end - cues[index]['start'] > 0 else cues[index]['start'] + 1


def _recalculate(cues):
    """Ends made from each text's length, as Subtitle Edit's "recalculate
    durations" makes them (cues in milliseconds)."""
    for index, cue in enumerate(cues):
        end = cue['start'] + _optimal_ms(cue['text'])
        count = _characters(cue['text'])
        if end - cue['start'] >= 1 and count / ((end - cue['start']) / 1000.0) > _MAX_CPS:
            longest = math.floor(count / _MAX_CPS * 1000.0)
            if longest and count / (longest / 1000.0) > _MAX_CPS:
                longest += 1
            end = cue['start'] + longest
        cue['end'] = _gap_before_next(cues, index, end)
    return cues


def _fixed_duration(cues, millis):
    for index, cue in enumerate(cues):
        cue['end'] = _gap_before_next(cues, index, cue['start'] + millis)
    return cues


def _finished(cues):
    """Cues in milliseconds as Subtitld's segments."""
    return [{'start': _seconds(cue['start']), 'end': _seconds(cue['end']), 'text': _clean(cue['text'])}
            for cue in cues]


def _clean(text):
    """A reader's text as Subtitld's: line breaks as "\\n", no NULs or other
    control characters, the lines trimmed and the empty ones gone."""
    text = str(text or '').replace('\r\n', '\n').replace('\r', '\n')
    text = re.sub('[\x00-\x09\x0b-\x1f\x7f]', '', text)
    return '\n'.join(line.strip() for line in text.split('\n') if line.strip())


def _decode(data, encoding):
    """Bytes as text in a Windows code page; bytes it leaves undefined are
    their Latin-1 characters, as .NET maps them."""
    try:
        return bytes(data).decode(encoding)
    except UnicodeDecodeError:
        return ''.join(_decode_byte(byte, encoding) for byte in bytes(data))


def _decode_byte(byte, encoding):
    try:
        return bytes((byte,)).decode(encoding)
    except UnicodeDecodeError:
        return chr(byte)


def _padded(data, extra=512):
    """`data` with zeros after it, so a reader reaching past the end of a
    cut-off file reads nothing rather than failing."""
    return bytes(data) + bytes(extra)


# ------------------------------------------------------------------------ CHK
# 128-byte blocks after a 256-byte header (the file starts with 0x1D). A
# block of times holds 15 cues' start (24-bit frame count, its bytes in
# the order high, low, middle) and duration (frames); the text blocks
# (first byte 1) take them in turn: the length at byte 2 (+11), the cue's
# number at 3-4, the text from byte 13 in code page 850 (or Big5 after
# "\x1fW16"), FE and two bytes for a new line, a 0 to end it. Accented
# letters are two characters ("ÔE" is É), and bytes 2, 3, 6 and 7 switch
# the colour (green, yellow, cyan, red).

_CHK_ACCENTS = (('ÔA', 'Á'), ('ÔE', 'É'), ('ÔI', 'Í'), ('ÓN', 'Ñ'), ('ÔO', 'Ó'), ('ÔU', 'Ú'),
                ('Ôa', 'á'), ('Ôe', 'é'), ('Ôi', 'í'), ('Ón', 'ñ'), ('Ôo', 'ó'), ('Ôu', 'ú'),
                ('ÒA', 'À'), ('ÒE', 'È'), ('ÒU', 'Ù'), ('Òa', 'à'), ('Òe', 'è'), ('Òu', 'ù'),
                ('ÕU', 'Ü'), ('ÕA', 'Ä'), ('ÕO', 'Ö'), ('Õu', 'ü'), ('Õa', 'ä'), ('Õo', 'ö'),
                ('õa', 'â'), ('õe', 'ê'), ('õi', 'î'), ('õu', 'û'), ('õA', 'Â'), ('õE', 'Ê'),
                ('õI', 'Î'), ('õU', 'Û'))
_CHK_COLOURS = {'red': '#ff0000', 'cyan': '#00ffff', 'green': '#008000', 'yellow': '#ffff00'}


def _chk_colours(text):
    out = []
    closing = ''
    index = 0
    while index < len(text):
        char = text[index]
        colour = None
        if char == '\x01' and index < len(text) - 4 and text[index + 1] == '\x1d' and text[index + 2] == '\x07':
            colour, index = 'red', index + 2
        elif char == '\x01' and index < len(text) - 4 and text[index + 1] == '\x06':
            colour, index = 'cyan', index + 1
        elif char in '\x02\x03\x06\x07':
            colour = {'\x02': 'green', '\x03': 'yellow', '\x06': 'cyan', '\x07': 'red'}[char]
        if colour:
            out.append(closing + f'<font color="{_CHK_COLOURS[colour]}">')
            closing = '</font>'
        else:
            out.append(char)
        index += 1
    text = ''.join(out) + closing
    return text if _clean(_TAGS.sub('', text)) else ''


def _chk_text(data, start, end):
    if data[start:start + 4] == b'\x1fW16':
        text = _decode(data[start + 4:end], 'cp950') if end - start > 4 else ''
    else:
        text = _decode(data[start:end], 'cp850') if end - start > 0 else ''
    if len(text) > 4 and text[0] == '\x1f' and text[1] == 'R' and text[4] == '.' and text[2:4].isdigit():
        text = text[5:]
    for pair, letter in _CHK_ACCENTS:
        text = text.replace(pair, letter)
    return _chk_colours(text)


def _sniff_chk(data, _extension):
    return len(data) > 256 and data[0] == 0x1D and bool(_read_chk(data, 25.0))


def _read_chk(data, fps):
    buffer = _padded(data)
    queue = []
    cues = []
    for index in range(256, len(data), 128):
        if buffer[index] == 1 and queue:
            lines = []
            current = ''
            skip = 0
            length = buffer[index + 2] - 11
            start = index + 13
            for i in range(length + 1):
                at = index + 13 + i
                if skip:
                    skip -= 1
                elif buffer[at] == 0xFE:
                    lines.append(current + _chk_text(buffer, start, at))
                    current = ''
                    start, skip = at + 3, 2
                elif buffer[at] == 0:
                    current += _chk_text(buffer, start, at)
                    break
                if i == length:
                    current += _chk_text(buffer, start, at + 1)
            cue = queue.pop(0)
            cue['text'] = '\n'.join(lines + [current])
            cues.append(cue)
        elif buffer[index] in (0x09, 0x0A) and queue:
            continue
        else:
            found = []
            for i in range(15):
                at = index + 2 + i * 8
                frame = (buffer[at + 3] << 16) + (buffer[at + 5] << 8) + buffer[at + 4]
                found.append({'start': _frames_ms(frame, fps), 'end': _frames_ms(frame + buffer[at + 6], fps)})
            starts = [cue['start'] for cue in found]
            # A block of times out of order does not replace a full queue.
            if len(queue) != 15 or starts == sorted(starts):
                queue = found
    if len(cues) > 1 and not _clean(cues[0]['text']):
        cues.pop(0)
    if len(cues) > 1 and not _clean(cues[-1]['text']):
        cues.pop()
    if not cues:
        raise ValueError('no subtitles')
    return _finished(cues)


register(Layout(
    id='CHK', name='CHK subtitles (128-byte blocks)', extensions=('chk',), sniff=_sniff_chk, read=_read_chk,
    se_class=('Chk',), family='binary', stage='last', binary=True, frames=True))

# ------------------------------------------------------------------- Avid STL
# Avid's binary STL: EBU STL's shape, a 1024-byte header ("850", then
# zeros where EBU's says "STL25.01") and 128-byte blocks: a number, FF,
# start and end as hours, minutes, seconds, frames, then 112 bytes of
# Windows-1252 text, 8A between lines, 8F after it.

_AVID_TEXT = 112


def _sniff_avid_stl(data, extension):
    if not 1150 < len(data) < 1024000 or data[3:6] == b'STL':
        # EBU STL, whose blocks look the same, names itself there.
        return False
    if data[:3] == b'850' and data[1024:1028] == b'\x00\x00\x00\xff':
        return True
    return (extension == 'stl' and len(data) > 1283 and data[1024:1028] == b'\x00\x01\x00\xff'
            and data[1152:1156] == b'\x00\x02\x00\xff' and data[1280:1284] == b'\x00\x03\x00\xff')


def _read_avid_stl(data, fps):
    cues = []
    for index in range(1024, len(data) - 127, 128):
        times = []
        for at in (index + 5, index + 9):
            times.append(_time(data[at], data[at + 1], data[at + 2], _frames_ms_999(data[at + 3], fps)))
        raw = bytes(32 if byte in (0x8F, 0) else 0x0A if byte == 0x8A else byte
                    for byte in data[index + 16:index + 16 + _AVID_TEXT])
        cues.append({'start': times[0], 'end': times[1], 'text': _decode(raw, 'cp1252').strip()})
    if not cues:
        raise ValueError('no subtitles')
    return _finished(cues)


def _avid_time(seconds, fps):
    millis = int(round(float(seconds) * 1000))
    whole, part = divmod(millis, 1000)
    frames = _half_up(part / (1000.0 / _rate(fps)))
    if frames >= fps:
        frames = int(fps - 0.01)
    return bytes(((whole // 3600) % 256, whole // 60 % 60, whole % 60, frames))


def _write_avid_stl(segments, fps):
    segments = [segment for segment in segments if common.lines(segment)]
    count = f'{len(segments):05d}'.encode('ascii')
    header = bytearray(b'850' + bytes(9) + b'0009' + bytes(0xDE) + count + count + b'001' + bytes(0x15) + b'11')
    header += bytes(1024 - len(header))
    out = bytearray(header)
    for number, segment in enumerate(segments):
        text = common.joined(segment)
        if common.italic(segment):
            text = f'<i>{text}</i>'
        raw = text.replace('\n', 'Š').encode('cp1252', 'replace')[:_AVID_TEXT]
        out += bytes((0, number % 256, number // 256 % 256, 0xFF, 0))
        out += _avid_time(segment['start'], fps) + _avid_time(segment['end'], fps)
        out += b'\x01\x02\x00' + raw + b'\x8f' * (_AVID_TEXT - len(raw))
    return bytes(out)


register(Layout(
    id='AVIDSTL', name='Avid STL (binary)', extensions=('stl',), sniff=_sniff_avid_stl, read=_read_avid_stl,
    write=_write_avid_stl, se_class=('AvidStl',), family='binary', stage='first', binary=True, frames=True))

# ---------------------------------------------------------------- Wincaps W32
# "FCX" first; from byte 100, 528-byte blocks starting 10 00 01. In each,
# "TAEMIT" then (ten bytes on) start and end as frames, seconds, minutes;
# "OFf" before each line of text, its length (+2) two bytes on and the
# UTF-16 text from the sixth.


def _sniff_wincaps32(data, _extension):
    return 640 <= len(data) < 1024000 and data[:3] == b'FCX'


def _read_wincaps32(data, fps):
    block = 528
    buffer = _padded(data, block + 64)
    cues = []
    index = 100
    while index < len(data) - block:
        if buffer[index:index + 3] != b'\x10\x00\x01':
            index += 1
            continue
        cue = {'start': 0, 'end': 0}
        lines = []
        at, following = index, index + block
        while at < following:
            if buffer[at:at + 3] == b'OFf':
                length = buffer[at + 4] - 2
                lines.append(bytes(buffer[at + 6:at + 6 + max(0, length)]).decode('utf-16-le', 'replace'))
                at += length + 4
            elif buffer[at:at + 6] == b'TAEMIT':
                for key, offset in (('start', 10), ('end', 14)):
                    frames, secs, minutes = buffer[at + offset:at + offset + 3]
                    cue[key] = _time(0, minutes, secs, _frames_ms_999(frames, fps))
                at += 15
            else:
                at += 1
        cue['text'] = '\n'.join(lines)
        if _clean(cue['text']):
            cues.append(cue)
        index = following
    if not cues:
        raise ValueError('no subtitles')
    return _finished(cues)


register(Layout(
    id='WINCAPS32', name='Wincaps W32', extensions=('w32',), sniff=_sniff_wincaps32, read=_read_wincaps32,
    se_class=('WinCaps32',), family='binary', stage='first', binary=True, frames=True))

# ---------------------------------------------------------------- IAI subtitle
# "IAI_SUBT" first, then from byte 32 the subtitles, each after eight FF
# bytes (or 1A 00 xx xx 00 00): start and end as 16-bit frame counts, then
# its lines as records of a length byte, six more and the text. The end
# Subtitle Edit reads is not the file's: it times each subtitle by its
# text's length (the file's ends are frames it does not trust), and so
# does this.


def _sniff_iai(data, _extension):
    return 100 < len(data) < 1024000 and data[:8] == b'IAI_SUBT'


def _iai_frames(buffer, index, fps):
    return _frames_ms(buffer[index] + (buffer[index + 1] << 8), fps)


def _read_iai(data, fps):
    buffer = _padded(data)
    size = len(data)
    cues = []
    index = 32
    while index < size:
        first = second = False
        while index < size and not (first or second):
            if index > size - 15:
                index += 20
                break
            first = buffer[index:index + 8] == b'\xff' * 8
            second = (buffer[index] == 0x1A and buffer[index + 1] == 0 and buffer[index + 4] == 0
                      and buffer[index + 5] == 0)
            index += 1
        if not (first or second):
            continue
        index += 7 if first else 9
        if index + 5 >= size:
            break
        start = _iai_frames(buffer, index, fps)
        index += 4
        if index + 5 >= size:
            break
        end = _iai_frames(buffer, index, fps)
        index += 12
        text_start = index
        lines = []
        cut = False
        while (index < size - 5 and buffer[index] > 0 and index < text_start + 100
               and not (index > text_start and buffer[index - 1] == 0 and buffer[index] == 0x1A
                        and buffer[index + 1] == 0
                        and buffer[index + 4:index + 6] in (b'\x00\x00', b'\xff\xff'))):
            length = buffer[index]
            if index + length > size:
                cut = True
                break
            lines.append(''.join(chr(byte) if byte < 0x80 else '�'
                                 for byte in buffer[index + 7:index + length] if byte >= 32))
            index += length
        text = '\n'.join(lines).strip()
        if cut:
            # A record running past the end: what came before it is kept,
            # and the search goes on from that record.
            if text:
                cues.append({'start': start, 'end': end, 'text': text})
            continue
        index -= 1
        cues.append({'start': start, 'end': end, 'text': text})
    if not cues:
        raise ValueError('no subtitles')
    return _finished(_recalculate(cues))


register(Layout(
    id='IAISUB', name='IAI subtitle', extensions=('sub',), sniff=_sniff_iai, read=_read_iai,
    se_class=('IaiSub',), family='binary', stage='first', binary=True, frames=True))

# ---------------------------------------------------- ELRStudio closed caption
# "©Elrom Studio" in UTF-16 from byte 6. Each caption: 00 00 FE FF FF FF
# and a 24-bit number, start and end (frames, seconds, minutes, hours in
# binary-coded decimal) in the 12 bytes before it, then its lines, each a
# marker (a byte of 9 or more, 00, 44) with the length in characters just
# before it and the text 12 bytes on, a UTF-16 character every 4 bytes.
# ELR Studio saves the same as .ela and .elb.

_ELR_SIGNATURE = '©Elrom Studio'.encode('utf-16-le')


def _sniff_elr(data, _extension):
    if not 640 <= len(data) < 1024000 or data[6:32] != _ELR_SIGNATURE:
        return False
    try:
        return bool(_read_elr(data, 25.0))
    except ValueError:
        return False


def _elr_number(buffer, index):
    return buffer[index:index + 6] == b'\x00\x00\xfe\xff\xff\xff'


def _elr_time(buffer, index, fps):
    """Each byte read as its two hex digits taken for decimal ones; a byte
    with a letter in it makes the time 0, as Subtitle Edit has it."""
    try:
        frames, secs, minutes, hours = (int(f'{byte:X}') for byte in buffer[index:index + 4])
    except ValueError:
        return 0
    return _time(hours, minutes, secs, _frames_ms_999(frames, fps))


def _read_elr(data, fps):
    buffer = bytes(data)
    size = len(buffer)
    cues = []
    index = 128
    while index < size - 40:
        try:
            if not _elr_number(buffer, index):
                index += 1
                continue
            cue = {'start': _elr_time(buffer, index - 12, fps), 'end': _elr_time(buffer, index - 4, fps)}
            index += 9
            lines = []
            while index < size - 10 and not _elr_number(buffer, index):
                if buffer[index] >= 9 and buffer[index + 1] == 0 and buffer[index + 2] == 0x44:
                    length = buffer[index - 1]
                    first = index + 12
                    if first + length * 4 - 2 > size:
                        raise IndexError('text past the end')
                    lines.append(''.join(bytes(buffer[at:at + 2]).decode('utf-16-le', 'replace')
                                         for at in range(first, first + length * 4, 4)))
                    index = first
                else:
                    index += 1
            cue['text'] = '\n'.join(lines).strip()
            cues.append(cue)
        except IndexError:
            index += 5
    if not cues:
        raise ValueError('no subtitles')
    return _finished(cues)


register(Layout(
    id='ELRSTUDIO', name='ELRStudio closed captions', extensions=('elr', 'ela', 'elb'), sniff=_sniff_elr,
    read=_read_elr, se_class=('ELRStudioClosedCaption',), family='binary', stage='first', binary=True,
    frames=True))

# --------------------------------------------------------------- Timeline mvt
# Timeline, "the movie titre editor" (priidu@pld.ttu.ee): "TPF", the title
# and the two languages each ended by 06 and a byte, then each subtitle at
# 05 00 00: start and end 32-bit counts at 6 and 17 bytes on (in 1/1800
# milliseconds, Subtitle Edit's guess), the first line after the next 06
# and a byte, in the first language's code page, the second up to the next
# 05 in the second's.


def _mvt_encoding(language):
    if language == 'Russian':
        return 'cp1251'
    if language in ('Estonian', 'Latvian', 'Lithuanian'):
        return 'cp1257'
    return 'cp1252'


def _mvt_time(buffer, index):
    if len(buffer) < index + 8:
        return 0
    return _signed32(int.from_bytes(buffer[index + 2:index + 6], 'little')) / 1800.0


def _sniff_mvt(data, _extension):
    try:
        return bool(_read_mvt(data, 25.0))
    except ValueError:
        return False


def _read_mvt(data, _fps):
    buffer = bytes(data)
    size = len(buffer)
    if size < 100 or buffer[:3] != b'TPF':
        raise ValueError('not a Timeline file')
    index = 9
    fields = []
    for _field in range(3):
        start = index
        while index < size and buffer[index] != 0x06:
            index += 1
        if index + 1 >= size:
            raise ValueError('no subtitles')
        fields.append(buffer[start:index].decode('utf-8', 'replace'))
        index += 2
    index -= 2
    first_encoding, second_encoding = _mvt_encoding(fields[1]), _mvt_encoding(fields[2])
    cues = []
    while index < size - 20:
        if buffer[index:index + 3] == b'\x05\x00\x00':
            start_at, end_at = index + 4, index + 15
            index += 22
            while index < size and buffer[index] != 0x06:
                index += 1
            index += 2
            while index < size and buffer[index] == 0x06:
                index += 2
            if index < size - 3:
                start = index
                while index < size and buffer[index] != 0x06:
                    index += 1
                if index < size - 3:
                    first_line = _decode(buffer[start:index], first_encoding)
                    index += 2
                    start = index
                    while index < size and buffer[index] != 0x05:
                        index += 1
                    if index + 1 < size:
                        second_line = _decode(buffer[start:index], second_encoding)
                        cues.append({'start': _mvt_time(buffer, start_at), 'end': _mvt_time(buffer, end_at),
                                     'text': first_line + '\n' + second_line})
                        index -= 1
        index += 1
    if not cues:
        raise ValueError('no subtitles')
    return _finished(cues)


register(Layout(
    id='TIMELINEMVT', name='Timeline mvt', extensions=('mvt',), sniff=_sniff_mvt, read=_read_mvt,
    se_class=('TimeLineMvt',), family='binary', stage='first', binary=True))

# ------------------------------------------------------------------------ PNS
# From byte 40, each subtitle a 16-byte head, 00 00, the start's seconds
# (16 bits), 00 00, its frame and a byte of 0 or 1, the end the same way,
# the text's length and 00, then the text in Windows-1250: 05 and 0F open
# and close italics, 01 and 02 hide the next one and two bytes.


def _sniff_pns(data, _extension):
    if not 100 < len(data) < 1024000 or data[0] == 0 or data[1] != 0:
        return False
    try:
        return bool(_read_pns(data, 25.0))
    except ValueError:
        return False


def _pns_head(buffer, index):
    return (buffer[index] == 0 and buffer[index + 1] == 0 and buffer[index + 4] == 0 and buffer[index + 5] == 0
            and buffer[index + 7] <= 1 and buffer[index + 10] == 0 and buffer[index + 11] == 0
            and buffer[index + 13] <= 1 and buffer[index + 15] == 0)


def _pns_text(raw):
    out = []
    skip = 0
    for byte in raw:
        if skip:
            skip -= 1
        elif byte < 32 and byte not in (0x0D, 0x0A):
            skip = {1: 1, 2: 2}.get(byte, 0)
            out.append({5: '<i>', 15: '</i>'}.get(byte, ''))
        else:
            out.append(_decode_byte(byte, 'cp1250'))
    text = ''.join(out).replace('\0', '').replace('\r\n', '\n').replace('\r', '\n')
    text = '\n'.join(line for line in text.split('\n') if line)
    if text.startswith('</i>'):
        text = text[4:]
    text = text.strip()
    if text.startswith('<i>') and '</i>' not in text:
        text = '<i>' + text.replace('<i>', '') + '</i>'
    return text


def _read_pns(data, fps):
    buffer = bytes(data)
    size = len(buffer)
    cues = []
    index = 40
    while index < size:
        found = False
        while index < size - 20:
            if size > index + 20 and _pns_head(buffer, index):
                found = True
                break
            index += 1
        if not found:
            index += 1
            continue
        length = buffer[index + 14]
        if size <= index + 15 + length:
            index += 100
            continue
        text = _pns_text(buffer[index + 16:index + 16 + length])
        start = (buffer[index + 3] * 256 + buffer[index + 2]) * 1000 + _frames_ms_999(buffer[index + 6], fps)
        end = (buffer[index + 9] * 256 + buffer[index + 8]) * 1000 + _frames_ms_999(buffer[index + 12], fps)
        index += 15 + length
        if text.strip():
            cues.append({'start': start, 'end': end, 'text': text})
    if not cues:
        raise ValueError('no subtitles')
    return _finished(cues)


register(Layout(
    id='PNS', name='PNS subtitles', extensions=('pns',), sniff=_sniff_pns, read=_read_pns,
    se_class=('Pns',), family='binary', stage='last', binary=True, frames=True))

# -------------------------------------------------- Play Captions FreeEditor
# The times in the .tmm, a 26-byte record a subtitle ending in CR LF: start
# and end frame counts in three bytes each (the bytes taken as digits of
# base 255, as Subtitle Edit takes them); the words in the .rtf of the same
# name beside it, a paragraph a subtitle and an empty line after each.


def _tmm_records(data):
    """(records [(start frames, end frames)], how many were not records)."""
    records, bad = [], 0
    for index in range(0, len(data) - 25, 26):
        record = data[index:index + 26]
        if record[24:26] == b'\r\n':
            records.append((record[0] + record[1] * 255 + record[2] * 255 * 255,
                            record[4] + record[5] * 255 + record[6] * 255 * 255))
        else:
            bad += 1
    while records and records[-1][1] == 0:
        records.pop()
    return records, bad


def _sniff_tmm(data, _extension):
    # Records Subtitle Edit takes, and more than it: binary (a text file
    # with lines of 13 characters would otherwise do), times forward.
    data = bytes(data)
    records, bad = _tmm_records(data)
    return (len(data) % 26 == 0 and len(records) > bad and re.search(b'[\x00-\x08\x0e-\x1f]', data) is not None
            and all(end >= start for start, end in records))


def _tmm_texts(path):
    import os
    rtf_path = os.path.splitext(path)[0] + '.rtf'
    if not os.path.isfile(rtf_path):
        return []
    with open(rtf_path, 'rb') as rtf_file:
        text = rtf.to_text(rtf_file.read().decode('ascii', 'replace'))
    texts, block = [], []
    for line in text.replace('\r\n', '\n').replace('\r', '\n').split('\n'):
        if line:
            block.append(line)
        elif block:
            # A paragraph counts once an empty line follows it.
            texts.append('\n'.join(block).strip())
            block = []
    return texts


def _read_tmm(data, fps, texts=()):
    records, _bad = _tmm_records(bytes(data))
    if not records:
        raise ValueError('no subtitles')
    texts = list(texts)
    return _finished([{'start': _frames_ms(start, fps), 'end': _frames_ms(end, fps),
                       'text': texts[index] if index < len(texts) else ''}
                      for index, (start, end) in enumerate(records)])


def _read_tmm_file(path, fps):
    with open(path, 'rb') as tmm_file:
        data = tmm_file.read()
    return _read_tmm(data, fps, _tmm_texts(path))


register(Layout(
    id='PLAYCAPTIONS', name='Play Captions FreeEditor (.tmm times, .rtf words)', extensions=('tmm',),
    sniff=_sniff_tmm, read=_read_tmm, read_path=_read_tmm_file, se_class=('PlayCaptionsFreeEditor',),
    family='binary', stage='last', binary=True, frames=True))

# ---------------------------------------------------------------- Video CD DAT
# A Video CD's subtitle track: 2048-byte sectors, each two 32-bit times
# then records of a zero byte, a "continued on the next record" flag, x
# and y (16 bits), start and end (32 bits, 22500 a second) and the text's
# length (16 bits, a padding NUL counted), then the Latin-1 text and a
# byte. A record continued has its next as its next line; records with the
# same start are lines of one subtitle; one placed in the top 200 lines is
# at the top.

_VCD_SECTOR = 2048


def _vcd_int(buffer, index, size):
    value = int.from_bytes(buffer[index:index + size], 'big')
    return _signed32(value) if size == 4 else value


def _vcd_sector(buffer, cues):
    index = 8
    last = None
    continued = False
    while index < len(buffer) - 18:
        flag = buffer[index + 1]
        y = _vcd_int(buffer, index + 4, 2)
        start, end = _vcd_int(buffer, index + 6, 4), _vcd_int(buffer, index + 10, 4)
        length = _vcd_int(buffer, index + 14, 2)
        index += 16
        if index + length >= len(buffer) or length > 200 or (start == -1 and end == -1):
            break
        if length == 0:
            # Padding: no text, the byte after it skipped.
            index += 1
            continued = last is not None and flag == 1
            continue
        if buffer[index + length] == 0:
            length -= 1
        text = buffer[index:index + length].decode('latin-1')
        index += length + 1
        if continued:
            last['text'] += '\n' + text
            last['end'] = end / 22500.0 * 1000.0
        else:
            last = {'start': start / 22500.0 * 1000.0, 'end': end / 22500.0 * 1000.0,
                    'text': ('{\\an8}' if y <= 200 else '') + text}
            cues.append(last)
        continued = flag == 1


def _vcd_cues(data):
    cues = []
    for index in range(0, len(data) - _VCD_SECTOR + 1, _VCD_SECTOR):
        _vcd_sector(data[index:index + _VCD_SECTOR], cues)
    # Records with the same start are lines of one subtitle: folded into
    # the first, from the end so a run of three folds whole.
    for index in range(len(cues) - 2, -1, -1):
        cue, following = cues[index], cues[index + 1]
        if abs(cue['start'] - following['start']) < 0.01:
            cue['text'] += '\n' + following['text'].replace('{\\an8}', '')
            cue['end'] = following['end']
            following['text'] = ''
    return [cue for cue in cues if cue['text'].strip(' \t\r\n\0')]


def _sniff_vcd(data, _extension):
    # ".dat" is anybody's: Subtitle Edit's own test, forward times and
    # printable text in nine of ten, and some words besides.
    cues = _vcd_cues(bytes(data))
    plausible = [cue for cue in cues if cue['end'] >= cue['start']
                 and not re.search('[\x01-\x09\x0b\x0c\x0e-\x1f\x7f-\x9f]', cue['text'])]
    return bool(cues) and len(plausible) >= len(cues) * 0.9 and any(_clean(cue['text']) for cue in cues)


def _read_vcd(data, _fps):
    cues = _vcd_cues(bytes(data))
    if not cues:
        raise ValueError('no subtitles')
    return _finished(cues)


register(Layout(
    id='VIDEOCDDAT', name='Video CD subtitles (.dat)', extensions=('dat',), sniff=_sniff_vcd, read=_read_vcd,
    se_class=('VideoCdDat',), family='binary', stage='last', binary=True))

# -------------------------------------------------------------- CANVASs SSTG1
# CANVASs' SSTG1 projects (SSTG1Pro, SSTG1Lite, NetSSTG1): a Jet 4 database
# (modules.layouts.jet) with "CANVASs SST FMT" where Access writes
# "Standard Jet DB". Track holds the subtitles (media frames in and out,
# the translation, else the original), Timecodes maps media frames to the
# programme's timecode (a row a continuous run), Globals the frame rate,
# Format the italics and ruby by character (a line break counting two).
# Asked last though its mark is its own: nothing else reads .sdb, and the
# test corpus holds Subtitle Edit's own sample, which a first-stage layout
# may not take.

_SSTG1_SIGNATURE = b'CANVASs SST FMT'
_SSTG1_RATES = {0: 29.97, 1: 25.0, 2: 24.0, 4: 23.976}
_FORMAT_RUBY, _FORMAT_ITALIC = 2, 8


def _int(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return _half_up(value)
    return None


def _sstg1_frames(frame, runs):
    """The programme timecode's frame count at media frame `frame`."""
    if not runs:
        return max(0, frame - 1)
    nearest = None
    for first, last, base in runs:
        if first <= frame <= last:
            return base + frame - first
        if first <= frame:
            nearest = (first, last, base)
    first, _last, base = nearest or runs[0]
    return max(0, base + frame - first)


def _sstg1_text(raw, entries):
    """The text with its italics and ruby as Subtitld's markup."""
    raw = raw.rstrip('\r\n')
    tokens = []
    index = 0
    while index < len(raw):
        if raw[index] == '\r' and index + 1 < len(raw) and raw[index + 1] == '\n':
            tokens.append({'newline': True, 'from': index, 'to': index + 1, 'italic': False})
            index += 2
            continue
        tokens.append({'newline': raw[index] in '\r\n', 'text': raw[index], 'from': index, 'to': index,
                       'italic': False})
        index += 1
    for ruby in sorted((e for e in entries if e['format'] == _FORMAT_RUBY and e['text']), key=lambda e: e['from']):
        inside = [i for i, token in enumerate(tokens)
                  if not token['newline'] and token['from'] >= ruby['from'] and token['to'] <= ruby['to']]
        if inside:
            first, last = inside[0], inside[-1]
            base = ''.join(token['text'] for token in tokens[first:last + 1])
            tokens[first:last + 1] = [{'newline': False, 'text': f'<ruby>{base}<rt>{ruby["text"]}</rt></ruby>',
                                       'from': tokens[first]['from'], 'to': tokens[last]['to'],
                                       'italic': tokens[first]['italic']}]
    for italic in (e for e in entries if e['format'] == _FORMAT_ITALIC and e['param']):
        # A run across a line break is taken for the whole subtitle: the
        # editor's selections are not reliable across lines.
        across = any(token['newline'] and token['from'] <= italic['to'] and token['to'] >= italic['from']
                     for token in tokens)
        for token in tokens:
            if across or (not token['newline'] and token['to'] >= italic['from'] and token['from'] <= italic['to']):
                token['italic'] = True
    lines, line = [], []
    for token in tokens + [{'newline': True}]:
        if token['newline']:
            lines.append(line)
            line = []
        else:
            line.append(token)
    if all(line and all(token['italic'] for token in line) for line in lines):
        return '<i>' + '\n'.join(''.join(token['text'] for token in line) for line in lines) + '</i>'
    out = []
    for line in lines:
        text, inside = '', False
        for token in line:
            if token['italic'] != inside:
                text += '<i>' if token['italic'] else '</i>'
                inside = token['italic']
            text += token['text']
        out.append(text + ('</i>' if inside else ''))
    return '\n'.join(out)


def _sstg1_cues(data, fps):
    if not jet.is_jet4(data):
        return []
    try:
        database = jet.Database(data)
        if database.encrypted or not database.has_table('Track'):
            return []
        globals_ = database.read_table('Globals')
        rate = _SSTG1_RATES.get(_int(globals_[0].get('iframetype')) if globals_ else None, float(fps or 29.97))
        runs = sorted((_int(row.get('istartframe')), _int(row.get('iendframe')), _int(row.get('ibaseframes')))
                      for row in database.read_table('Timecodes')
                      if None not in (_int(row.get('istartframe')), _int(row.get('iendframe')),
                                      _int(row.get('ibaseframes'))))
        formats = {}
        for row in database.read_table('Format'):
            values = [_int(row.get(key)) for key in ('isubtitleid', 'ifrom', 'ito', 'iformat')]
            if None in values or (_int(row.get('irubyid')) or 0):
                continue
            formats.setdefault(values[0], []).append({
                'from': values[1], 'to': values[2], 'format': values[3], 'param': _int(row.get('iparam')) or 0,
                'text': row.get('strparam') if isinstance(row.get('strparam'), str) else ''})
        cues = []
        for row in database.read_table('Track'):
            first, last = _int(row.get('iinframe')), _int(row.get('ioutframe'))
            if first is None or last is None:
                continue
            text = row.get('strtranslation') if isinstance(row.get('strtranslation'), str) else ''
            if not text.strip():
                text = row.get('stroriginal') if isinstance(row.get('stroriginal'), str) else ''
            if not text.strip():
                continue
            number = _int(row.get('iid')) or 0
            cues.append({'id': number, 'text': _sstg1_text(text, formats.get(number, [])),
                         'start': _frames_ms(_sstg1_frames(first, runs), rate),
                         'end': _frames_ms(_sstg1_frames(last, runs), rate)})
    except (ValueError, IndexError, KeyError, TypeError):
        return []
    # Stored in the order they were edited: put in time order, a second
    # track (signs over dialogue) merged in by time.
    return sorted(cues, key=lambda cue: (cue['start'], cue['id']))


def _sniff_sstg1(data, _extension):
    if not 3 * 4096 <= len(data) <= 512 * 1024 * 1024:
        return False
    if data[4:4 + len(_SSTG1_SIGNATURE)] == _SSTG1_SIGNATURE:
        return True
    return bool(_sstg1_cues(bytes(data), 29.97))


def _read_sstg1(data, fps):
    cues = _sstg1_cues(bytes(data), fps)
    if not cues:
        raise ValueError('no subtitles in the project')
    return _finished(cues)


register(Layout(
    id='CANVASSSTG1', name='CANVASs SSTG1 project', extensions=('sdb',), sniff=_sniff_sstg1, read=_read_sstg1,
    se_class=('CanvassSstg1',), family='binary', stage='last', binary=True))

# ----------------------------------------------------------- TED Caption 2.0
# "CAPT\0" "2." first. From byte 244, 14-byte time records numbered from 1
# (16 bits): start and end as hours, minutes, seconds, frames at 6 and
# 10, FF FF FF FF for no end; after them the texts, 64-byte blocks that
# start FF FF 01 01 01, the words from byte 21 to an 03. A subtitle with
# no end ends before the next, or after as long as its text takes to read.

_TED_TEXT = 64


def _sniff_ted(data, _extension):
    if not 200 <= len(data) < 1024000 or data[:7] != b'CAPT\x002.':
        return False
    cues, errors = _ted_cues(bytes(data), 25.0)
    return len(cues) > errors or errors > 25


def _ted_text(buffer, index):
    out = bytearray()
    at = 21
    while at < _TED_TEXT:
        byte = buffer[index + at]
        if byte == 3:
            break
        if buffer[index + at:index + at + 3] == b'\x0d\x02\x01':
            at += 3
        elif buffer[index + at:index + at + 2] == b'\x12\x29':
            at += 2
        elif byte == 0:
            at += 1
        else:
            out.append(byte)
            at += 1
    return ''.join(chr(byte) if byte < 0x80 else '�' for byte in out)


def _ted_cues(data, fps):
    buffer = _padded(data)
    size = len(data)
    cues = []
    index = 244
    number = 1
    while index < size - 15:
        if buffer[index] + buffer[index + 1] * 256 != number:
            index += 14
            break
        start = _time(*buffer[index + 6:index + 9], _frames_ms_999(buffer[index + 9], fps))
        if buffer[index + 10:index + 14] == b'\xff\xff\xff\xff':
            end = 0
        else:
            end = _time(*buffer[index + 10:index + 13], _frames_ms_999(buffer[index + 13], fps))
        cues.append({'start': start, 'end': end, 'text': ''})
        index += 14
        number += 1
    texts = []
    while index < size - _TED_TEXT:
        if buffer[index:index + 5] == b'\xff\xff\x01\x01\x01' and buffer[index + _TED_TEXT] == 0xFF:
            texts.append(_ted_text(buffer, index))
            index += _TED_TEXT
        else:
            index += 1
    errors = 0
    for position, cue in enumerate(cues):
        if position < len(texts):
            cue['text'] = texts[position]
        if cue['end'] - cue['start'] > 100000:
            errors += 1
        if abs(cue['end']) < 0.1 or cue['end'] - cue['start'] < 0.1:
            following = cues[position + 1] if position + 1 < len(cues) else None
            if following:
                cue['end'] = following['start'] - _MIN_GAP_MS
            if following is None or cue['end'] - cue['start'] > _MAX_SHOWN_MS:
                cue['end'] = cue['start'] + _optimal_ms(cue['text'])
    return [cue for cue in cues if cue['text'].strip()], errors


def _read_ted(data, fps):
    cues, _errors = _ted_cues(bytes(data), fps)
    if not cues:
        raise ValueError('no subtitles')
    return _finished(cues)


register(Layout(
    id='TED20', name='TED Caption 2.0', extensions=('ted',), sniff=_sniff_ted, read=_read_ted,
    se_class=('Ted20',), family='binary', stage='first', binary=True, frames=True))

# ------------------------------------------------------------------------ WSB
# Records a line, binary around the text: the text, "     10     " after
# it, and later the times as 16 digits (start and end, HHMMSSFF each)
# just before the bytes 37 01 01 00.

_WSB_TIMES = re.compile(r'(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})$')


def _wsb_lines(data):
    try:
        text = bytes(data).decode('utf-8')
    except UnicodeDecodeError:
        text = _decode(data, 'cp1252')
    return text.replace('\r\n', '\n').replace('\r', '\n').split('\n')


def _wsb_cues(data, fps):
    cues, errors = [], 0
    for line in _wsb_lines(data):
        if not line.strip():
            continue
        marker, ten = line.find('7\x01\x01\0'), line.find('     10     ')
        if marker >= 16 and ten > 0:
            times = _WSB_TIMES.match(line[marker - 16:marker])
            if not times:
                errors += 1
                continue
            hours, minutes, secs, frames, *end = (int(value) for value in times.groups())
            cues.append({'start': _time(hours, minutes, secs, _frames_ms_999(frames, fps)),
                         'end': _time(*end[:3], _frames_ms_999(end[3], fps)), 'text': line[:ten].strip()})
        elif cues:
            errors += 1
    return cues, errors


def _sniff_wsb(data, _extension):
    cues, errors = _wsb_cues(data, 25.0)
    return bool(cues) and len(cues) > errors


def _read_wsb(data, fps):
    cues, _errors = _wsb_cues(data, fps)
    if not cues:
        raise ValueError('no subtitles')
    return _finished(cues)


register(Layout(
    id='WSB', name='WSB subtitles', extensions=('wsb',), sniff=_sniff_wsb, read=_read_wsb,
    se_class=('Wsb',), family='binary', stage='last', binary=True, frames=True))

# ------------------------------------------------------------------------ FTE
# From byte 2, 73-byte records: two lines of 31 Windows-1252 characters
# (two bytes between), then the start in milliseconds as 7 digits. A
# record whose first line starts "# end" ends a part: the times after it
# count from where it was. No ends: a second each, at most until the next,
# then as long as the text takes to read.

_FTE_RECORD = 73


def _fte_cues(data):
    cues, errors = [], 0
    if len(data) < 200:
        return cues, errors
    index, offset, last = 2, 0, 0
    while index + _FTE_RECORD < len(data):
        first_line = _decode(data[index:index + 31], 'cp1252')
        second_line = _decode(data[index + 33:index + 64], 'cp1252')
        digits = data[index + 64:index + 71]
        if '\0' in first_line or b'\0' in digits:
            errors += 1
            if errors > 10:
                return cues, errors
        if digits.isdigit() and len(digits) == 7:
            millis = int(digits)
            if first_line.startswith('# end'):
                offset += last
            else:
                millis += offset
                cues.append({'start': millis, 'end': millis + 2000,
                             'text': (first_line.strip() + '\n' + second_line.strip()).strip()})
            last = millis
        else:
            errors += 1
        index += _FTE_RECORD
    return cues, errors


def _sniff_fte(data, _extension):
    cues, errors = _fte_cues(bytes(data))
    return len(cues) > errors


def _read_fte(data, _fps):
    cues, _errors = _fte_cues(bytes(data))
    if not cues:
        raise ValueError('no subtitles')
    return _finished(_recalculate(_fixed_duration(cues, 1000)))


register(Layout(
    id='FTE', name='FTE subtitles', extensions=('fte',), sniff=_sniff_fte, read=_read_fte,
    se_class=('Fte',), family='binary', stage='last', binary=True))
