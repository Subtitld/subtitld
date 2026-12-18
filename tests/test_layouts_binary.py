"""The binary layouts Subtitle Edit only reads (modules.layouts.binary) and
its image HTML index (modules.picture_indexes), beyond what
test_formats_se.py covers, which has no file for them:

1. the files in tests/formats_se/extra, built byte by byte as Subtitle
   Edit's readers take them (make_binary.py there), open as the layout they
   are and give what Subtitle Edit reads from them (binary_expected.json,
   from tests/se_oracle/run.sh read);
2. Avid STL, the one written, at other frame rates, with long and foreign
   text, and its header;
3. the corners of the readers: times by text length, parts of an FTE file,
   BCD times with letters, PNS's hidden bytes, a .tmm without its .rtf, the
   Jet reader's compressed text, CANVASs' own frame rate;
4. files of other kinds left alone.

Standalone script, like the other suites here.

    python tests/test_layouts_binary.py
"""
import json, os, shutil, struct, sys, tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import file_io, layouts, picture_indexes, session
from subtitld.modules.layouts import binary, jet
from subtitld.modules.segment import text_of
import se_parity

EXTRA = Path(__file__).resolve().parent / 'formats_se' / 'extra'
EXPECTED = json.loads((EXTRA / 'binary_expected.json').read_text(encoding='utf-8'))
SCRATCH = Path(tempfile.mkdtemp())
fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def near(name, got, want, tolerance=0.0015):
    ok = len(got) == len(want) and all(abs(a - b) <= tolerance for a, b in zip(got, want))
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def open_file(path, fps=25.0):
    session.FORMAT = {}
    session.VIDEO = {'framerate': fps}
    segments, fmt = file_io.process_subtitles_file(str(path))
    return [{'start': s['start'], 'end': s['end'], 'text': text_of(s)} for s in segments], fmt


def write_file(name, data):
    path = SCRATCH / name
    path.write_bytes(data)
    return path


# 1. Subtitle Edit's readings ---------------------------------------------------
print("The extra files, read as Subtitle Edit reads them")
LAYOUT_OF = {'AvidStlNumbered.stl': 'AVIDSTL', 'CanvassSstg1.sdb': 'CANVASSSTG1', 'Chk.chk': 'CHK',
             'ELRStudioClosedCaption.elr': 'ELRSTUDIO', 'Fte.fte': 'FTE', 'IaiSub.sub': 'IAISUB',
             'PlayCaptionsFreeEditor.tmm': 'PLAYCAPTIONS', 'Pns.pns': 'PNS', 'Ted20.ted': 'TED20',
             'TimeLineMvt.mvt': 'TIMELINEMVT', 'VideoCdDat.dat': 'VIDEOCDDAT', 'WinCaps32.w32': 'WINCAPS32',
             'Wsb.wsb': 'WSB'}
for name, layout_id in LAYOUT_OF.items():
    want = list(EXPECTED[name]['cues'])
    if name == 'Wsb.wsb':
        # Subtitle Edit's WSB reader adds the last record twice (Wsb.cs ends
        # by adding the cue it has just added): read once here.
        check('Wsb: Subtitle Edit has the last cue twice', want[-1] == want[-2], True)
        want = want[:-1]
    try:
        got, fmt = open_file(EXTRA / name)
        why = None if fmt == layout_id else f'read as {fmt}'
        why = why or se_parity.compare(got, want)
    except Exception as error:      # noqa: BLE001 - a reader's crash is a failure to report
        why = f'{type(error).__name__}: {error}'
    check(f'{name} ({EXPECTED[name]["class"]}) as {layout_id}', why, None)

print("Subtitle Edit's image HTML index")
html = EXTRA / 'se_image_html' / 'SeImageHtmlIndex.html'
check('telling it', picture_indexes.kind(html), 'SEIMAGEHTML')
try:
    open_file(html)
    check('opened for OCR', None, 'PictureSubtitlesError')
except file_io.PictureSubtitlesError as error:
    check('opened for OCR', error.kind, 'seimagehtml')
pictures, which = picture_indexes.read(str(html))
check('its pictures', (which, len(pictures), [(p.width, p.height) for p in pictures][:1]), ('SEIMAGEHTML', 4, [(64, 16)]))
near('their times as Subtitle Edit reads them',
     [value for p in pictures for value in (p.start, p.end)],
     [value for cue in EXPECTED['SeImageHtmlIndex.html']['cues'] for value in (cue['start'], cue['end'])])
escaped = html.read_text(encoding='utf-8').replace('->', '-&gt;')
entries, _settings = picture_indexes.parse(escaped.encode('utf-8'), 'SEIMAGEHTML')
check('an arrow written "-&gt;" read too', [(e['start'], e['end'], e['href']) for e in entries][:1], [(1.0, 3.52, '0001.png')])
check('an HTML page of other things is not one', picture_indexes.looks_like('<html><body><p>#1:2 a.png</p></body></html>', 'html'), '')

# 2. Avid STL, written ----------------------------------------------------------
print('Avid STL written')
sample = [{'start': 1.0, 'end': 3.52, 'text': 'Hello world.'}, {'start': 4.0, 'end': 6.24, 'text': 'Two\nlines.'},
          {'start': 3723.04, 'end': 3725.99, 'text': '<i>Late.</i>'}]
for fps in (23.976, 24.0, 29.97, 30.0, 50.0):
    data = layouts.write(sample, 'AVIDSTL', fps)
    back = layouts.read_data(data, layouts.LAYOUTS['AVIDSTL'], fps)
    frame = 1.0 / fps
    ok = all(abs(a['start'] - b['start']) <= frame / 2 + 0.001 and abs(a['end'] - b['end']) <= frame / 2 + 0.001
             for a, b in zip(sample[:2], back[:2]))
    check(f'{fps} fps: times back to the frame', ok, True)
    # 3725.99 s is past the last whole frame: the frame count stops below the rate.
    check(f'{fps} fps: frames stay below the rate', data[1024 + 2 * 128 + 12] < fps, True)
data = layouts.write(sample, 'AVIDSTL', 25)
check('header: "850", the count twice, "001", "11"', (data[:3], data[238:251], data[272:274], len(data)),
      (b'850', b'0000300003001', b'11', 1024 + 3 * 128))
check('a line break is 8A, the rest 8F', (data[1024 + 128 + 16:1024 + 128 + 26], data[1024 + 128 + 30]),
      (b'Two\x8alines.', 0x8F))
check('italic kept as Subtitle Edit writes it', layouts.read_data(data, layouts.LAYOUTS['AVIDSTL'])[2]['text'], '<i>Late.</i>')
long_text = [{'start': 1, 'end': 2, 'text': 'x' * 130}, {'start': 3, 'end': 4, 'text': 'Ωmega 漢字'}]
back = layouts.read_data(layouts.write(long_text, 'AVIDSTL', 25), layouts.LAYOUTS['AVIDSTL'])
check('text cut at 112 bytes, what Windows-1252 lacks a "?"', [s['text'] for s in back], ['x' * 112, '?mega ??'])
check('an empty subtitle is not written', len(layouts.write(sample + [{'start': 9, 'end': 10, 'text': ' '}], 'AVIDSTL', 25)),
      1024 + 3 * 128)
check('EBU STL is not Avid STL', layouts.detect(str(se_parity.HERE / 'Ebu.stl'), 'first'), None)
ebu_like = bytearray(layouts.write(sample, 'AVIDSTL', 25))
ebu_like[3:11] = b'STL25.01'
check('...not even with Avid\'s blocks', binary._sniff_avid_stl(bytes(ebu_like), 'stl'), False)
check('too short to be one', binary._sniff_avid_stl(bytes(ebu_like[:1100]), 'stl'), False)

# 3. The readers' corners ---------------------------------------------------------
print('Readers')
got, _fmt = open_file(EXTRA / 'Chk.chk', 30.0)
near('CHK at 30 fps: the frame counts at that rate', [got[0]['start'], got[0]['end']], [25 / 30, 88 / 30], 0.001)
check('CHK: colours and two-character accents', open_file(EXTRA / 'Chk.chk')[0][2]['text'],
      '<font color="#ffff00">Yellow École.</font>')
check('ELR: a BCD byte with a letter is a time of 0', binary._elr_time(bytes((0x1A, 0x02, 0, 0)), 0, 25.0), 0)
check('ELR: BCD read as decimal digits', binary._elr_time(bytes((0x12, 0x34, 0x01, 0x01)), 0, 25.0),
      ((1 * 60 + 1) * 60 + 34) * 1000 + 480)


def fte_record(first, second, millis):
    return first.ljust(31).encode('cp1252') + b'  ' + second.ljust(31).encode('cp1252') + f'{millis:07d}'.encode() + b'\r\n'


fte = b'\0\0' + fte_record('One.', '', 1000) + fte_record('# end', '', 5000) + fte_record('Two.', '', 2000) + \
    fte_record('Three.', 'More.', 2500) + b'\0'
got = layouts.read_data(fte, layouts.LAYOUTS['FTE'])
near('FTE: after "# end" the times count from where it was', [s['start'] for s in got], [1.0, 3.0, 3.5])
near('FTE: ends a second on, cut before the next, then by reading time', [s['end'] for s in got], [2.0, 3.476, 4.5])
check('FTE: two lines', got[2]['text'], 'Three.\nMore.')

ted = (EXTRA / 'Ted20.ted').read_bytes()
cues, _errors = binary._ted_cues(ted, 25.0)
check('TED: no end before the next starts it 24 ms before', cues[1]['end'], 10480 - 24)
stopped = bytearray(ted)
stopped[244 + 3 * 14 + 10:244 + 3 * 14 + 14] = b'\xff' * 4
cues, _errors = binary._ted_cues(bytes(stopped), 25.0)
check('TED: the last with no end lasts its reading time', cues[3]['end'] - cues[3]['start'],
      binary._optimal_ms('Past an hour.'))

pns = bytearray((EXTRA / 'Pns.pns').read_bytes())
first_text = 40 + 16
pns[first_text:first_text + 12] = b'\x01xHe\x02yyllo.!'
check('PNS: 01 and 02 hide the bytes after them', layouts.read_data(bytes(pns), layouts.LAYOUTS['PNS'])[0]['text'], 'Hello.!')

tmm_alone = SCRATCH / 'alone.tmm'
shutil.copy(EXTRA / 'PlayCaptionsFreeEditor.tmm', tmm_alone)
got, fmt = open_file(tmm_alone)
check('.tmm without its .rtf: the times, no words', (fmt, len(got), got[0]['text']), ('PLAYCAPTIONS', 4, ''))

got, fmt = open_file(EXTRA / 'IaiSub.sub', 30.0)
near('IAI at 30 fps', [got[0]['start'], got[0]['end']], [25 / 30, 25 / 30 + 1.0], 0.001)

got, fmt = open_file(EXTRA / 'CanvassSstg1.sdb', 25.0)
check("CANVASs: the project's own rate (29.97 drop frame), not the video's",
      (fmt, got[-2]['start']), ('CANVASSSTG1', 4105.234))
check('CANVASs: ruby as Subtitld writes it', got[3]['text'], 'きょうは<ruby>訛<rt>なま</rt></ruby>りだ\n二行目')
check('CANVASs: italics across lines', got[4]['text'], '<i>あいうえおか\nきくけこさしすせそた</i>')
compressed = bytes((0xFF, 0xFE, 0x41, 0x42, 0x00, 0x42, 0x30))
check("Jet: compressed text (Subtitle Edit's test)", jet.decode_text(compressed, 0, len(compressed)), 'ABあ')
check('Jet: the catalog', sorted(jet.Database((EXTRA / 'CanvassSstg1.sdb').read_bytes()).tables())[:4],
      ['format', 'globals', 'kerning', 'marker'])

vcd = bytearray((EXTRA / 'VideoCdDat.dat').read_bytes())
got = layouts.read_data(bytes(vcd), layouts.LAYOUTS['VIDEOCDDAT'])
check('Video CD: a continued record and two with one start are one subtitle each',
      [s['text'] for s in got], ['Hello world.', 'Two lines here,\nsecond line.', '{\\an8}At the top.',
                                 'Past an hour.\nSame start.'])
check('Video CD: two sectors', len(layouts.read_data(bytes(vcd) * 2, layouts.LAYOUTS['VIDEOCDDAT'])), 8)

# 4. Not theirs -------------------------------------------------------------------
print('Files of other kinds')
import random
noise = random.Random(7)
check('noise named .dat', layouts.detect(str(write_file('noise.dat', bytes(noise.randrange(256) for _ in range(8192)))), 'last'), None)
check('text named .dat', layouts.detect(str(write_file('text.dat', b'key=value\r\n' * 400)), 'last'), None)
check('zeros named .dat', layouts.detect(str(write_file('zeros.dat', bytes(4096))), 'last'), None)
check('a .chk not starting 1D', layouts.detect(str(write_file('other.chk', b'\x00' + bytes(900))), 'last'), None)
check('a .sub that is MicroDVD', layouts.detect(str(se_parity.HERE / 'MicroDvd.sub'), 'first'), None)
check('a .w32 without FCX', layouts.detect(str(write_file('a.w32', b'XYZ' + bytes(700))), 'first'), None)
check('a short Wincaps file', binary._sniff_wincaps32(b'FCX' + bytes(500), 'w32'), False)
check('an .mvt without TPF', layouts.detect(str(write_file('a.mvt', b'ABC' + bytes(300))), 'first'), None)
check('a .ted without CAPT', layouts.detect(str(write_file('a.ted', bytes(400))), 'first'), None)
check('an .elr without the name', layouts.detect(str(write_file('a.elr', bytes(800))), 'first'), None)
check('a .tmm of text', layouts.detect(str(write_file('a.tmm', b'hello there\r\n' * 20)), 'last'), None)
check('a .pns of zeros', layouts.detect(str(write_file('a.pns', bytes(300))), 'last'), None)
check('an .fte of text', layouts.detect(str(write_file('a.fte', b'Just some words.\r\n' * 30)), 'last'), None)
check('a .wsb of text', layouts.detect(str(write_file('a.wsb', b'Just some words.\r\n' * 30)), 'last'), None)
check('an .sdb that is no database', layouts.detect(str(write_file('a.sdb', bytes(20000))), 'last'), None)

shutil.rmtree(SCRATCH, ignore_errors=True)
print()
print('FAILED:' if fails else 'ALL PASS', fails if fails else '')
sys.exit(1 if fails else 0)
