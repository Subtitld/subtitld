"""The batch C layouts (modules.layouts.lines) beyond Subtitle Edit's files
for them (tests/test_formats_se.py): other frame rates, header variants,
the RTF wrapping with text past ASCII, and the files of near neighbours
each layout must leave alone.

Standalone script, like the other suites here.

    python tests/test_layouts_lines.py
"""
import os, sys, tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from subtitld.modules import layouts  # noqa: E402
from subtitld.modules.layouts import rtf  # noqa: E402

failures = []


def check(label, condition, detail=''):
    print(f'  [{"OK " if condition else "FAIL"}] {label}' + (f': {detail}' if detail != '' else ''))
    if not condition:
        failures.append(label)


def sniffed(text, extension, stage='first'):
    found = layouts.sniff_text(text, extension, stage)
    return found.id if found else None


def read(text, layout_id, fps=25.0):
    return layouts.read_data(text, layouts.load()[layout_id], fps)


def times(segments):
    return [(segment['start'], segment['end']) for segment in segments]


SAMPLE = [{'start': 1.0, 'end': 3.52, 'text': 'Hello world.'},
          {'start': 4.0, 'end': 6.24, 'text': 'Two lines here,\nsecond line.'},
          {'start': 10.48, 'end': 12.0, 'text': '<i>Italic text.</i>'},
          {'start': 3723.04, 'end': 3725.52, 'text': 'Past an hour.'}]
layouts.load()

print('Frame rates: written and read back at the same rate')
FRAMES = [layout for layout in layouts.LAYOUTS.values() if layout.family == 'lines' and layout.frames and layout.write]
for fps in (23.976, 29.97, 30.0, 50.0):
    for layout in FRAMES:
        data = layouts.write(SAMPLE, layout.id, fps)
        if isinstance(data, bytes):
            data = data.decode()
        back = read(data.replace('\r', ''), layout.id, fps)
        # A frame is the most a time can move; RTF 1 and 2 declare their rate.
        worst = max(abs(a - b) for got, want in zip(times(back), times(SAMPLE)) for a, b in zip(got, want)) \
            if len(back) == len(SAMPLE) else None
        if layout.id in ('RTFSTARTTAB', 'RTFSTARTALONE'):
            worst = max(abs(got['start'] - want['start']) for got, want in zip(back, SAMPLE))
        check(f'{layout.id} at {fps}', worst is not None and worst <= 1.0 / fps + 0.001, worst)

print('RTF 1 and 2 say their rate')
written = layouts.write(SAMPLE, 'RTF1', 29.97)
check('the header gives 29.97', 'Frame Rate: 29.97 fps' in written and 'TimeCode Format: 29.97 frames/sec' in written)
check('read at it, whatever the video', abs(read(written, 'RTF1', 25.0)[0]['end'] - 3.52) < 0.034,
      read(written, 'RTF1', 25.0)[0]['end'])
check('RTF 2 without its count', '00:00:03:13 \\par' in layouts.write(SAMPLE, 'RTF2', 25.0))
headerless = rtf.wrap('0001 00:00:01:00 00:00:03:13 27\n\nHello.\n')
check('a counted list without a header is RTF 1', sniffed(headerless, 'rtf') == 'RTF1', sniffed(headerless, 'rtf'))

print('RTF: text past ASCII, braces and backslashes')
odd = [{'start': 1.0, 'end': 2.0, 'text': 'Ça {va} \\ bien? 😀 日本'}]
for layout_id in ('RTFNUMBERED', 'RTFSTARTALONE', 'RTF2', 'F4RTF', 'RTFCOUNTED'):
    data = layouts.write(odd, layout_id, 25.0)
    back = read(data, layout_id)
    check(f'{layout_id} keeps it', back and back[0]['text'] == odd[0]['text'], back and back[0]['text'])
check('written as \\uN? escapes, ASCII only', all(ord(char) < 128 for char in layouts.write(odd, 'RTFNUMBERED', 25.0)))

print('Image Logic Autocaption: subtitles end to end, one row between them')
touching = [{'start': 1.0, 'end': 2.0, 'text': 'One.'}, {'start': 2.0, 'end': 3.0, 'text': 'Two.'}]
data = layouts.write(touching, 'AUTOCAPTION', 25.0)
check('no end row where the next one starts', rtf.to_text(data).count('\n') == 8, repr(rtf.to_text(data)))
check('read back end to end', times(read(data, 'AUTOCAPTION'))[0] == (1.0, 2.0), times(read(data, 'AUTOCAPTION')))

print('Unknown 58: a note after a time')
noted = rtf.wrap('[00:00:01:00]<note>\n\nHello.\n\n[00:00:02:00]\n')
check('read', times(read(noted, 'RTFBRACKETTIMES')) == [(1.0, 2.0)], times(read(noted, 'RTFBRACKETTIMES')))

print('InqScribe: its own rate')
inq = 'app=InqScribe\ntext=[00:00:01.12]\\rHello.\\r[00:00:02.00]\\r\ntimecode.fps=24\n'
check('frames at 24', times(read(inq, 'INQSCRIBE', 30.0)) == [(1.5, 2.0)], times(read(inq, 'INQSCRIBE', 30.0)))

print('FFmpeg chapters: time bases, escapes, no END')
meta = (';FFMETADATA1\ntitle=Film\n\n[CHAPTER]\nTIMEBASE=1/1000000000\nSTART=1500000000\nEND=4000000000\n'
        'title=One\\=two\\;three\n\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=5000\ntitle=Last\n\n[STREAM]\ntitle=not a chapter\n')
got = read(meta, 'FFMETADATACHAPTERS')
check('chapters read', [(s['start'], s['end'], s['text']) for s in got] == [(1.5, 4.0, 'One=two;three'), (5.0, 9.0, 'Last')], got)
check('found among the first readers', sniffed(meta, 'ffmeta') == 'FFMETADATACHAPTERS')
check('an ini without ;FFMETADATA1 is not it', sniffed(meta.split('\n', 1)[1], 'txt') is None)

print('Neighbours left alone')
check('MPL2 is not Unknown 70', sniffed('[10][35]Hello.\n[40][60]/Italic.\n', 'txt') is None)
check('Unknown 70 with a MicroDVD code is', sniffed('[25][88]{y:i}Hello.\n[100][150]Two.\n', 'txt') == 'MICRODVDBRACKETS')
check('DKS is not Unknown 104', sniffed('[00:00:01]Hello.\n[00:00:03]\n[00:00:04]Two.\n[00:00:06]\n', 'txt') is None)
check('VPlayer is not Unknown 65', sniffed('00:00:01:Hello.\n00:00:04:Two.\n', 'txt') is None)
check('a time with the words beside it is not Unknown 89',
      sniffed('00:00:01 Hello world.\n\n00:00:04 Two lines,\n\t\tsecond.\n', 'txt', 'last') != 'TIMESPEAKER')
check('a one-word CTM is CTM\'s', sniffed('data_1 1 1.00 0.50 Hello\ndata_1 1 1.50 0.50 world\n', 'ctm') is None)
check('Otter needs its signature', sniffed('Speaker  0:01\nHello.\n', 'txt') is None)
check('Otter keeps a named speaker\'s words', read('Ann Lee  0:01\nHello.\n\nTranscribed by https://otter.ai\n',
                                                     'OTTERAI')[0]['text'] == 'Hello.')
check('plain text with a "#" is not f4', sniffed('Issue #12 fixed.\nNothing else.\n', 'txt') is None)


def _raises(call):
    try:
        call()
    except ValueError:
        return True
    return False


check('no subtitles: ValueError', _raises(lambda: read('[1.00s -> 2.00s]   \n', 'WHISPERSECONDS')))

if failures:
    print(f'FAILED: {len(failures)}')
    sys.exit(1)
print('ALL PASS')
