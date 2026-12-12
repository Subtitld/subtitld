"""The numbered-block layouts and named text exports (modules.layouts.blocks)
beyond what Subtitle Edit's own files test (test_formats_se.py): other
frame rates, header variants, placement and styling codes, the 7-bit
Yugoslav tables, the read-only Timeline and Vid Icelandic files, and
files of other formats they must leave alone.

Standalone script, like the other suites here.

    python tests/test_layouts_blocks.py
"""
import os, sys, tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from subtitld.modules import layouts

LAYOUTS = layouts.load()
SCRATCH = Path(tempfile.mkdtemp())
fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def cues(segments):
    return [(segment['start'], segment['end'], segment['text']) for segment in segments]


def read(layout_id, data, fps=25.0):
    layout = LAYOUTS[layout_id]
    if layout.binary and isinstance(data, str):
        data = data.encode('utf-8')
    return cues(layouts.read_data(data, layout, fps))


def detected(name, data):
    path = SCRATCH / name
    path.write_bytes(data if isinstance(data, bytes) else data.encode('utf-8'))
    found = layouts.detect(str(path), 'first') or layouts.detect(str(path), 'last')
    return found.id if found else None


def round_trip(layout_id, segments, fps):
    layout = LAYOUTS[layout_id]
    data = layouts.write(segments, layout_id, fps)
    if isinstance(data, str) and layout.binary:
        data = data.encode(layout.encoding)
    return cues(layouts.read_data(data, layout, fps))


SAMPLE = [{'start': 1.0, 'end': 3.5, 'text': 'Hello world.'},
          {'start': 4.0, 'end': 6.2, 'text': 'Two lines,\nsecond one.'}]

print('frame rates other than 25')
for fps, want in ((24.0, [(1.0, 3.5, 'Hello world.'), (4.0, 6.208, 'Two lines,\nsecond one.')]),
                  (29.97, [(1.0, 3.501, 'Hello world.'), (4.0, 6.2, 'Two lines,\nsecond one.')]),
                  (30.0, [(1.0, 3.5, 'Hello world.'), (4.0, 6.2, 'Two lines,\nsecond one.')])):
    check(f'DigiBeta at {fps}', round_trip('DIGIBETA', SAMPLE, fps), want)
check('DigiBeta: 00 00 03 12 is twelve frames at 24', read('DIGIBETA', '00 00 01 00\t00 00 03 12\tHi\n', 24.0),
      [(1.0, 3.5, 'Hi')])
check('ELR print at 30: frames to thirtieths', read('ELRPRINT', '1 - 0 00:00:01:15 00:00:03:00 01:15\nHi\n', 30.0),
      [(1.5, 3.0, 'Hi')])
check('Footage at 24: a foot is 16 frames, 24ths of it after the comma',
      read('FOOTAGE', '1.\n   01,12\n   03,00\nHi\n', 24.0), [(1.0, 2.0, 'Hi')])
check('feet and frames at 24: "1.08" is 24 frames', read('FEETFRAMES', '1.\n1.08\n3.00\nHi\n', 24.0),
      [(1.0, 2.0, 'Hi')])
check('film feet: always 24 fps, whatever the video\'s rate', read('FEETFILM', '1.8\nHi\n3.0/\n', 25.0),
      [(1.0, 2.0, 'Hi')])
check('UTX frame counts at 30', read('UTXFRAMES', 'Hi\n#30,90\n', 30.0), [(1.0, 3.0, 'Hi')])
check('a frame field past the last frame is the second\'s end', read('SPC', '00:00:01:30&00:00:02:00#Hi\n', 25.0),
      [(1.999, 2.0, 'Hi')])
check('frames written carry into the next second', layouts.write([{'start': 0.99, 'end': 1.999, 'text': 'Hi'}], 'SPC', 25.0),
      '00:00:01:00&00:00:02:00#Hi\n')

print('headers and their variants')
SCRIPT_NO_HEADER = '     1:  00:00:01.00  00:00:03.00\n        Hello\n\n     2:  00:00:04.00  00:00:06.00\n        #World#@+\n'
check('subtitler\'s script with no header', read('SUBTITLERSCRIPT', SCRIPT_NO_HEADER),
      [(1.0, 3.0, 'Hello'), (4.0, 6.0, '{\\an8}<i>World</i>')])
check('subtitler\'s script, the Enigma variant (lengths and counts)',
      read('SUBTITLERSCRIPT', 'Title\n\n     1:  00:00:01.00  00:00:03.00  02.00  5\n        #Hello\n'),
      [(1.0, 3.0, '<i>Hello</i>')])
check('subtitler\'s script: "@|" places in the middle, "@/" dropped',
      read('SUBTITLERSCRIPT', '     1:  00:00:01.00  00:00:03.00\n        Hi@|@/\n'), [(1.0, 3.0, '{\\an5}Hi')])
check('written: top as "@+", italics as "#"',
      layouts.write([{'start': 1.0, 'end': 3.0, 'text': '{\\an8}<i>Up</i> here'}], 'SUBTITLERSCRIPT', 25.0).split('\n')[-1],
      '        #Up# here@+')
check('structured titles: row 1 is the top',
      read('STRUCTUREDTITLES', 'Structured titles\n0001 : 00:00:01:00,00:00:03:00,1\n80 80 80\nC1Y00 <Hi>\n'),
      [(1.0, 3.0, '{\\an8}<i>Hi</i>')])
check('structured titles: written top', layouts.write([{'start': 1.0, 'end': 3.0, 'text': '{\\an8}Hi'}],
                                                       'STRUCTUREDTITLES', 25.0).split('\n')[1],
      '0001 : 00:00:01:00,00:00:03:00,1')
check('Belle Nuit: /STYLE TOP and /STYLE LEFT',
      read('BELLENUIT', '<xmldict><key>titlelist</key><string>/tc 00:00:01:00 00:00:03:00\n/STYLE TOP\nUp\n\n'
                        '/tc 00:00:04:00 00:00:06:00\n/STYLE LEFT\nLeft\n\n</string></xmldict>'),
      [(1.0, 3.0, '{\\an8}Up'), (4.0, 6.0, '{\\an1}Left')])
check('Belle Nuit: top written and read back', round_trip('BELLENUIT', [{'start': 1.0, 'end': 3.0, 'text': '{\\an8}A & <i>B</i>'}], 25.0),
      [(1.0, 3.0, '{\\an8}A & <i>B</i>')])
check('Caption Assistant: alignment', round_trip('CAPTIONASSISTANT', [{'start': 1.0, 'end': 3.0, 'text': '{\\an1}Left "q" & <x>'}], 25.0),
      [(1.0, 3.0, '{\\an1}Left "q" & <x>')])
check('SUB [9 B ...]: the top, bold', read('SUBBRACKETSPACED', 'SUB [9 B 00:00:01:00>00:00:03:00]\nLoud\n'),
      [(1.0, 3.0, '{\\an8}<b>Loud</b>')])
check('SUB [...]: written placed and styled', layouts.write([{'start': 1.0, 'end': 3.0, 'text': '{\\an5}<b>Mid</b>'}],
                                                            'SUBBRACKETSPACED', 25.0).split('\n')[0],
      'SUB [5 B 00:00:01:00>00:00:03:00]')
check('FILE_INFO: the header kept out of the text', round_trip('FILEINFO', SAMPLE, 25.0),
      [(1.0, 3.52, 'Hello world.'), (4.0, 6.2, 'Two lines,\nsecond one.')])
check('the reel list drops its closing "END OF THE FILM"',
      read('REELSECONDS', 'T\nREEL 1\n0001:   01+00    03+00\nHi\n0002:   04+00    06+00\nEND OF THE FILM\n'),
      [(1.0, 3.0, 'Hi')])
check('Titra: header and character room', layouts.write(SAMPLE[:1], 'TITRA', 25.0).split('\n')[14],
      '* 1 :\t00:00:01:00\t00:00:03:13\t39c')

print('starts only: the ends the layouts leave out')
check('padded starts: an end line under a subtitle is its end',
      read('PADDEDSTARTS', 'Hello world.'.ljust(35) + '00:00:01:00\n' + ' ' * 34 + '00:00:02:00\n'
           + 'Next.'.ljust(35) + '00:00:04:00\n'),
      [(1.0, 2.0, 'Hello world.'), (4.0, 5.0, 'Next.')])
check('padded starts: no end line, the next start less a gap',
      read('PADDEDSTARTS', 'One.'.ljust(35) + '00:00:01:00\n' + 'Two.'.ljust(35) + '00:00:02:00\n'),
      [(1.0, 1.976, 'One.'), (2.0, 3.0, 'Two.')])
check('padded starts: never longer than eight seconds',
      read('PADDEDSTARTS', 'One.'.ljust(35) + '00:00:01:00\n' + 'Two.'.ljust(35) + '00:01:00:00\n')[0],
      (1.0, 9.0, 'One.'))
check('DVDSubtitle: a block shows until the next; milliseconds in three digits',
      read('DVDSUBTITLE', '{T 00:00:01:500\nHi\n}\n{T 00:00:03:25\n\n}\n'), [(1.5, 3.25, 'Hi')])
check('actor lines: a line not in capitals is text', read('ACTORSTARTS', '00:00:01:00\nhello there\n\n'),
      [(1.0, 2.0, 'hello there')])
check('line counter: page numbers left out', read('LINECOUNT', '00:00:01  1    Hello\n' + ' ' * 38 + '1\n\n00:00:05  2    World\n'),
      [(1.0, 4.999, 'Hello'), (5.0, 6.0, 'World')])
check('line counter: 26 lines a page', layouts.write([{'start': float(i), 'end': i + 0.5, 'text': f'L{i}'} for i in range(27)],
                                                     'LINECOUNT', 25.0).split('\n')[26:29],
      [' ' * 38 + '1', '', '00:00:26  1    L26'])
check('NCI roll-up: a caption more than 12 s before the next ends on its erase',
      round_trip('NCIROLLUP', [{'start': 1.0, 'end': 3.0, 'text': "It's ♪"}, {'start': 20.0, 'end': 22.0, 'text': 'Two\nrows'}], 25.0),
      [(1.0, 3.0, "It's ♪"), (20.0, 22.0, 'Two\nrows')])

print("Subtitle Edit's unit tests' samples")
WORD_TABLE = ('No.\tTimecode\tEr.\tDur.\tSubtitle text\n\n1\t00:02:10:01\t5:02\tFirst line one,\n\t00:02:15:03\t\tfirst line two\n\n'
              '2\t00:05:11:23\t1:24\n\t00:05:13:22\t\tSingle line\n\n3 \t00:15:36:04       W         4:15\tWord… marker\n'
              '\t00:15:40:19\t\tsecond\n\n4\t01:03:02.13\t2:11\t\n\t01:03:04:24\t\tDot frames\n\n5\t00:00:00:00        W\t\t\n'
              '\t00:00:00:00\n')
check('tab columns: a word table, its header row, "W" marks and durations',
      [text for _start, _end, text in read('TABCOLUMNS', WORD_TABLE)],
      ['First line one,\nfirst line two', 'Single line', 'Word… marker\nsecond', 'Dot frames'])
check('tab columns: detected', detected('word.txt', WORD_TABLE), 'TABCOLUMNS')
check('tab columns: "01:03:02.13" frames after a dot', read('TABCOLUMNS', WORD_TABLE)[3][0], 3782.52)
NUMBERED = ('0\r\n00:00:00:00\r\n00:00:00:08\r\nTITLE\r\n\r\n1\r\n10:00:32:07\r\n10:00:38:04\r\nFirst subtitle.\r\n'
            '\r\n2\r\n10:00:38:07\r\n10:00:45:19\r\nSecond subtitle.\r\n')
check('numbered entries (times under the number) are not QubeMaster', detected('numbered.txt', NUMBERED), None)
GRID = ['1', '00:00:01,886 --> 00:00:03,819'] + [' ' * 32 + '9' * 32 + 'R' * 32] * 13 + \
    ['  - Previously on The Tudors...'.ljust(32) + '9' * 32 + 'R' * 32, '  - Your Holy Father offs you'.ljust(32) + '9' * 32 + 'R' * 32,
     '', '2', '00:00:03,854 --> 00:00:05,454'] + [' ' * 32 + '9' * 32 + 'R' * 32] * 14 + ['Ah, yes sir.'.ljust(32) + '0' * 32 + 'I' * 32]
check('Grid 608: rows, indents, an italic row', read('GRID608', '\n'.join(GRID)),
      [(1.886, 3.819, '- Previously on The Tudors...\n- Your Holy Father offs you'), (3.854, 5.454, '<i>Ah, yes sir.</i>')])
check('SPC before TMPlayer', detected('subs.spc', '00:00:05:00&00:00:08:00#come here\r\n00:00:09:00&00:00:12:00#Line one|Line two\r\n'),
      'SPC')
check('SPC: "^I" toggles italics', read('SPC', '00:00:05:00&00:00:08:00#^IBrillstein^I here\n'),
      [(5.0, 8.0, '<i>Brillstein</i> here')])

print('the 7-bit Yugoslav tables')
SERBIAN = [{'start': 1.0, 'end': 3.0, 'text': 'Đorđe Šćepanović, čaša, džem.'},
           {'start': 4.0, 'end': 6.0, 'text': 'Ljubav i njega.'}]
check('DV Subtitle: the letters written and read back', round_trip('DVSUBTITLE', SERBIAN, 25.0), cues(SERBIAN))
check('DV Subtitle: a digraph among capitals is in capitals', read('DVSUBTITLE', "c 1 00000025 00000075 'WEGO@' 'MA`' 0\n"),
      [(1.0, 3.0, 'NJEGOŽ\nMAŽ')])
check('DV Subtitle: and in a word as it is', read('DVSUBTITLE', "c 1 00000025 00000075 'Wegov mu`' '' 0\n"),
      [(1.0, 3.0, 'Njegov muž')])
check('DV Subtitle: its line', layouts.write(SERBIAN[1:], 'DVSUBTITLE', 25.0), "c 1 00000100 00000150 'Qubav i wega.' '' 0")
check('Smart Titler: the letters written and read back', round_trip('SMARTTITLER', SERBIAN, 25.0), cues(SERBIAN))
check('Magic Video Titler: the letters written and read back, ":" and quotes too',
      round_trip('MAGICVIDEOTITLER', SERBIAN + [{'start': 7.0, 'end': 8.0, 'text': 'Pazi: "ćao"'}], 25.0),
      cues(SERBIAN) + [(7.0, 8.0, 'Pazi: "ćao"')])

print('read only: Timeline ASCII, Timeline footage, Vid Icelandic')
TIMELINE = (b'1.\r\n00:00:01.00\r\n00:00:03.00\r\n\xb5Hello\r\n\xb5#Italic\r\n'
            b'2.\r\n00:00:04.00\r\n00:00:06.00\r\n\xb3\xcf\xf0\xe8\xe2\xe5\xf2\r\n')
check('Timeline ASCII: code-page byte before each line', read('TIMELINEASCII', TIMELINE),
      [(1.0, 3.0, 'Hello\n<i>Italic</i>'), (4.0, 6.0, 'Привет')])
check('Timeline ASCII: detected in a .asc', detected('timeline.asc', TIMELINE), 'TIMELINEASCII')
FOOTAGE = b'1.\r\n   01,12\r\n   03,00\r\n\xb1' + 'Ačiū'.encode('cp1257') + b'\r\n'
check('Timeline footage: feet, Baltic code page', read('TIMELINEFOOTAGE', FOOTAGE, 24.0), [(1.0, 2.0, 'Ačiū')])
check('Timeline footage: detected in a .asc', detected('footage.asc', FOOTAGE), 'TIMELINEFOOTAGE')
# "#S", the start as HMMSSFF, a digit, the length as SSFF, two more.
VID = '#S00001000030000\r\nDG @015 A Þetta er\r\nB          gott og blessað\r\n#T00004000020000\r\nDG @015 A Næsta\r\n'.encode('cp861')
check('Vid Icelandic: the start, the length, the DOS code page', read('VIDICELANDIC', VID),
      [(1.0, 4.0, 'Þetta er\ngott og blessað'), (4.0, 6.0, 'Næsta')])
check('Vid Icelandic: detected', detected('icelandic.vid', VID), 'VIDICELANDIC')
check('the millisecond .vid is not Icelandic', detected('ms.vid', '#00001000002520\nDG @015 A Hello\n'), 'VIDMILLISECONDS')

print('files of other formats left alone')
SRT = '1\n00:00:01,000 --> 00:00:03,000\nHello\n\n2\n00:00:04,000 --> 00:00:06,000\nWorld\n'
check('an SRT in a .txt', detected('subrip.txt', SRT), None)
check('an MPSub .sub is not DVDSubtitle', detected('mpsub.sub', 'TITLE=x\nFORMAT=TIME\n\n1 2\nHello\n\n1 2\nWorld\n'), None)
check('a MicroDVD .sub is not DVDSubtitle', detected('micro.sub', '{25}{75}Hello\n{100}{150}World\n'), None)
check('a Grid 608 is not taken without its grid', detected('plain.g608', SRT), None)
check('prose is nobody\'s', detected('prose.txt', 'It was a dark night.\n\nThe rain fell. 12.04\nThe end.\n'), None)
check('a list of numbers is nobody\'s', detected('numbers.txt', '1.\n2.\n3.\n'), None)

print('ALL PASS' if not fails else f'FAILED: {fails}')
sys.exit(1 if fails else 0)
