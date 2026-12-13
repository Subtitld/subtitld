"""Rich Text Format, as far as the subtitle layouts in it need: the text a
word processor shows for an .rtf file, and plain text wrapped as one.

Several caption tools save their scripts as RTF (Subtitle Edit's Rtf1,
Rtf2, the RTF "Unknown" layouts): the subtitles are lines of text with
paragraph marks, in a document of control words. Reading keeps what is
shown: the text, \\par and \\line as line ends, \\tab as a tab, \\'hh and
\\uN as their characters; the destinations nobody sees (the font and colour
tables, \\*\\ groups, pictures, the info block) are skipped. Formatting
(bold, centring, colour) is dropped: the layouts inside say italic in
their own way when they do.

Writing wraps text as Subtitle Edit's RTF writer does (a font table, then
the lines with \\par), escaping \\, { and } and writing what is not ASCII
as \\uN?. `wrap` is that writer to the byte (Helvetica, one \\pard, a \\par
at each line end), which the RTF layouts are written with, so a file saved
here is the file Subtitle Edit saves.
"""
import re

_SKIP = {'fonttbl', 'colortbl', 'stylesheet', 'info', 'pict', 'header', 'footer', 'listtable',
         'listoverridetable', 'rsidtbl', 'generator', 'xmlnstbl', 'themedata', 'colorschememapping',
         'latentstyles', 'datastore', 'filetbl', 'revtbl', 'pgdsctbl', 'object', 'fldinst'}
_TOKEN = re.compile(r"\\([a-zA-Z]+)(-?\d+)? ?|\\'([0-9a-fA-F]{2})|\\(.)|([{}])|(\r?\n)|([^\\{}\r\n]+)", re.S)


def is_rtf(text):
    return text.lstrip('\ufeff \t\r\n').startswith('{\\rtf')


def to_text(rtf):
    """The text an RTF document shows, "\\n" at each paragraph's end."""
    out = []
    stack = []
    skip = False
    codepage = 'cp1252'
    uc = 1
    pending_skip = 0
    for match in _TOKEN.finditer(rtf):
        word, arg, hexa, symbol, brace, newline, text = match.groups()
        if brace == '{':
            stack.append((skip, uc))
            continue
        if brace == '}':
            skip, uc = stack.pop() if stack else (False, 1)
            continue
        if newline:
            continue
        if pending_skip and (text or hexa):
            if text:
                taken = min(pending_skip, len(text))
                text = text[taken:]
                pending_skip -= taken
                if not text:
                    continue
            else:
                pending_skip -= 1
                continue
        if symbol is not None:
            if symbol == '*':
                skip = True
            elif not skip and symbol in '\\{}':
                out.append(symbol)
            elif not skip and symbol == '~':
                out.append('\u00a0')
            elif not skip and symbol in '-_':
                out.append('-' if symbol == '_' else '')
            continue
        if word is not None:
            if word in _SKIP:
                skip = True
            elif word == 'ansicpg' and arg:
                codepage = f'cp{arg}'
            elif word == 'uc' and arg:
                uc = int(arg)
            elif skip:
                pass
            elif word in ('par', 'line', 'sect', 'page'):
                out.append('\n')
            elif word == 'tab':
                out.append('\t')
            elif word == 'u' and arg:
                out.append(chr(int(arg) % 65536))
                pending_skip = uc
            elif word in ('emdash', 'endash'):
                out.append('—' if word == 'emdash' else '–')
            elif word in ('lquote', 'rquote'):
                out.append('‘' if word == 'lquote' else '’')
            elif word in ('ldblquote', 'rdblquote'):
                out.append('“' if word == 'ldblquote' else '”')
            continue
        if hexa is not None:
            if not skip:
                try:
                    out.append(bytes([int(hexa, 16)]).decode(codepage))
                except (LookupError, UnicodeDecodeError):
                    out.append(bytes([int(hexa, 16)]).decode('cp1252', 'replace'))
            continue
        if text and not skip:
            out.append(text)
    text = ''.join(out).replace('\r', '')
    # A character past the Basic Multilingual Plane is written as its two
    # UTF-16 halves, each a \\uN: put them back together.
    return text.encode('utf-16-le', 'surrogatepass').decode('utf-16-le', 'replace')


def _escaped(text):
    out = []
    for char in text:
        if char in '\\{}':
            out.append('\\' + char)
        elif char == '\t':
            out.append('\\tab ')
        elif ord(char) > 127:
            code = ord(char)
            out.append(f'\\u{code - 65536 if code > 32767 else code}?')
        else:
            out.append(char)
    return ''.join(out)


def from_text(text, font='Microsoft Sans Serif', size=17):
    """`text` ("\\n" between lines) as an RTF document."""
    body = '\\par\n'.join(_escaped(line) for line in text.split('\n'))
    return ('{\\rtf1\\ansi\\ansicpg1252\\deff0\\deflang1033{\\fonttbl{\\f0\\fnil\\fcharset0 ' + font + ';}}\n'
            '\\viewkind4\\uc1\\pard\\f0\\fs' + str(size) + ' ' + body + '\\par\n}\n')


def part(text):
    """`text` as RTF body text, as Subtitle Edit escapes it: \\, { and }
    escaped, "\\par" before each line end, each UTF-16 unit past ASCII as
    \\uN? (unsigned, as it writes them; readers take either)."""
    text = text.replace('\\', '\\\\').replace('{', '\\{').replace('}', '\\}').replace('\n', '\\par\n')
    out = []
    for char in text:
        if ord(char) <= 0x7f:
            out.append(char)
            continue
        units = char.encode('utf-16-le', 'surrogatepass')
        for index in range(0, len(units), 2):
            out.append(f'\\u{int.from_bytes(units[index:index + 2], "little")}?')
    return ''.join(out)


def wrap(text):
    """`text` ("\\n" between lines) as the RTF document Subtitle Edit makes
    of a text layout."""
    return '{\\rtf1\\ansi\\ansicpg1252\\deff0{\\fonttbl\\f0\\fswiss Helvetica;}\\f0\\pard ' + part(text) + '\\par\n}'
