"""Batch A's layouts (modules.layouts.promoted) beyond Subtitle Edit's own
files: written byte for byte as Subtitle Edit writes them, read back at
other frame rates, the header variants and the readings Subtitle Edit gets
wrong, and the files of other formats they must leave alone.

Standalone script, like the other suites here.

    python tests/test_layouts_promoted.py
"""
import os
import sys
import tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import file_io, layouts, session
from subtitld.modules.segment import text_of
import se_parity

HERE = Path(__file__).resolve().parent
SCRATCH = Path(tempfile.mkdtemp())
TEXTS = ['Hello world.', 'Two lines here,\nsecond line.', '<i>Italic text.</i>', 'Past an hour.']
SAMPLE = [{'start': start, 'end': end, 'text': text} for (start, end), text in zip(se_parity.SAMPLE, TEXTS)]
PROMOTED = [layout for layout in layouts.load().values() if layout.family == 'promoted']
fails = []


def check(name, got, want):
    ok = got == want
    print(f"  [{'OK ' if ok else 'FAIL'}] {name}: {got!r}" + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def opened(name, data, fps=None):
    path = SCRATCH / name
    path.write_bytes(data.encode('utf-8') if isinstance(data, str) else data)
    session.FORMAT = {}
    session.VIDEO = {'framerate': fps} if fps else {}
    segments, fmt = file_io.process_subtitles_file(str(path))
    return fmt, [(s['start'], s['end'], text_of(s)) for s in segments]


def times(cues):
    return [(start, end) for start, end, _text in cues]


print("Written as Subtitle Edit writes them (its file for the class, line ends aside)")
for layout in PROMOTED:
    if layout.write is None:
        continue
    se_class = layout.se_class[0]
    want = (HERE / 'formats_se' / se_parity.EXPECTED[se_class]['file']).read_bytes().decode('utf-8-sig')
    got = layouts.write(SAMPLE, layout.id, 25.0)
    check(f'{layout.id} ({se_class})', got.rstrip() == want.replace('\r\n', '\n').rstrip(), True)

print('Frames at other rates: written at the rate and read back at it')
for fps in (24.0, 29.97, 30.0, 50.0):
    for layout in PROMOTED:
        if not (layout.frames and layout.write):
            continue
        path = SCRATCH / f'{layout.id}-{fps}.{layout.extensions[0]}'
        layouts.save(str(path), SAMPLE, layout.id, fps=fps)
        fmt, cues = opened(path.name, path.read_bytes(), fps)
        # A frame is 1/fps; starts only where the layout says so.
        ok = fmt == layout.id and all(abs(cue[0] - want['start']) <= 0.5 / fps + 0.001 for cue, want in zip(cues, SAMPLE))
        check(f'{layout.id} at {fps}', (ok, len(cues)), (True, 4))

print('Rates the layouts fix themselves')
check('Pinnacle counts thirtieths whatever the video', times(opened('p.txt', '#INPOINT OUTPOINT PATH\n'
      '00:00:01:15 00:00:02:00 Hi.\n', 25.0)[1]), [(1.5, 2.0)])
check('Ulead counts twenty-fifths whatever the video', times(opened('u.txt', '#Ulead subtitle format\n'
      '#Subtitle text begin\n#0 00;00;01;10 00;00;02;00\nHi.\n#Subtitle text end\n', 30.0)[1]), [(1.4, 2.0)])

print('Header variants and what the fixtures leave out')
check('Csv with no header', opened('nohead.csv', '1;1000;3000;"Hello"\n2;4000;6000;"Say ""hi"""\n'),
      ('CSVMS', [(1.0, 3.0, 'Hello'), (4.0, 6.0, 'Say "hi"')]))
check('Csv2 with no header', opened('c2.csv', '1,00:00:01:00,00:00:03:00,"Hello"\n')[0], 'CSVFRAMES')
check('CsvExcel: tenths and frames', opened('x.csv', '"Number","Start time","End time","Text","Actor","Forced"\n'
      '"1","00:00:01.5","00:00:02.05","Hello","",""\n"2","00:00:03:00","00:00:04:00","World","Anna","True"\n')[1],
      [(1.5, 2.05, 'Hello'), (3.0, 4.0, 'World')])
check('CsvExcel: the actor is the speaker', session.SUBTITLE and file_io.process_subtitles_file(str(SCRATCH / 'x.csv'))[0][1]
      .get('speaker'), 'Anna')
davinci = layouts.write([{'start': 1.0, 'end': 3.0, 'text': 'Quote "inside", and commas.', 'speaker': 'Bob'}], 'CSVDAVINCI', 25)
check('DaVinci: quotes doubled, the speaker written', davinci, '"1","00:00:01:00","00:00:03:00","Bob",'
      '"Quote ""inside"", and commas.","False"\n')
check('DaVinci read back', opened('d.csv', davinci)[1], [(1.0, 3.0, 'Quote "inside", and commas.')])
check('Nuendo: a speaker', layouts.read_data('"Character","Timecode In","Timecode Out","Dialogue"\n'
      '"ANNA",00:00:01:00,00:00:02:00,"Hi."\n', layouts.LAYOUTS['CSVNUENDO'])[0].get('speaker'), 'ANNA')
check('Tsv1 with no header', opened('t.tsv', '1\t1000\t3000\tHello\n')[0], 'TSVNUMBERED')
check('Tsv2 with a header', opened('t2.tsv', 'Start time in milliseconds\tEnd time in milliseconds\tText\n1000\t3000\tHi\n'),
      ('TSVMS', [(1.0, 3.0, 'Hi')]))
check('a .tsv of clocks is still a table of nobody\'s', opened('clocks.tsv', '00:00:01,000\t00:00:03,000\tHello\n'
                                                              '00:00:04,000\t00:00:06,000\tWorld\n')[0], 'TABLE')
check('TitleExchange Pro: "@Italic@" around italics', opened('te.txt', '00:00:01:00,\t00:00:02:00,\t@Italic@Hi@Italic@ there\n')[1],
      [(1.0, 2.0, '<i>Hi</i> there')])
check('Softitler: [i]...[/i] a whole line', opened('s.txt', '[HEADER]\n[/HEADER]\n[BODY]\n[1]\n00:00:01:00\n00:00:02:00\n'
      '[i]Hi[/i]\n[/BODY]\n')[1], [(1.0, 2.0, '<i>Hi</i>')])
check('caption log: ",b" sets italics', opened('log.txt', ';» Video file: x\n\n,b\nHi.\n  00:00:01F00   00:00:02F00\n')[1],
      [(1.0, 2.0, '<i>Hi.</i>')])
check('caption log: a start only ends at the next', times(opened('log2.txt', ';» x\n\nOne\n  00:00:01F00\n\nTwo\n'
      '  00:00:04F00   00:00:05F00\n')[1]), [(1.0, 3.976), (4.0, 5.0)])
check('Unknown 10: <br> in the content', opened('j.txt', '{"subtitles":[{"content":"One <br> two","start_time":1000,'
      '"end_time":2000}]}')[1], [(1.0, 2.0, 'One\ntwo')])
check('Unknown 53: "\\M" is a note', opened('m.txt', '00:00:01:00 \\M la la\n00:00:04:00 Next\n')[1][0][2], '♪ la la')

print("Readings Subtitle Edit gets wrong")
check('nVivo: the hour Subtitle Edit writes as one digit', opened('nv.txt', '00:01\tUNKNOWN1:\tOne\n1:02:03\tANNA:\tTwo\n')[1],
      [(1.0, 2.0, 'One'), (3723.0, 3725.0, 'Two')])
check('Unknown 59: the whole seconds written', opened('u59.txt', '00:00:01\tOne\t00:00:04\n00:00:05\tTwo\t00:00:06\n'
      '\tmore\n'), ('SECONDSTABEND', [(1.0, 4.0, 'One'), (5.0, 6.0, 'Two\nmore')]))
check('Unknown 34: the next line after a tab', opened('u34.txt', '00:00:01\tOne\n\tmore\n00:00:05\tTwo\n')[1],
      [(1.0, 4.999, 'One\nmore'), (5.0, 6.0, 'Two')])
check('Unknown 47: frames', opened('u47.txt', '0:00:01:12\tOne\n0:00:05:00\tTwo\n', 25.0)[1][0][0], 1.48)
check('Unknown 97: two tabs before the next line', opened('u97.txt', '00:00:01 One\n\n00:00:05 Two\n\t\tmore\n')[1],
      [(1.0, 2.0, 'One'), (5.0, 6.0, 'Two\nmore')])

print('YouTube: chapters, transcripts, logs')
check('chapters from 0:00', opened('ch.txt', '0:00 Intro\n0:45 - Setup\n12:30 Results\n1:02:03 The end\n'),
      ('YOUTUBECHAPTERSTEXT', [(0.0, 45.0, 'Intro'), (45.0, 750.0, 'Setup'), (750.0, 3723.0, 'Results'),
                               (3723.0, 3727.0, 'The end')]))
check('a transcript a line, not from 0:00', opened('yt.txt', '0:05 Hello there\n0:09 General Kenobi\n')[0],
      'YOUTUBETRANSCRIPTLINE')
check('a transcript, its markdown bold times', opened('ytb.txt', '**0:05**\nHello there\n**0:09**\nGeneral Kenobi\n')[0],
      'YOUTUBETRANSCRIPT')
IDS = {layout.id for layout in PROMOTED}
check('a log stamped by the second is no layout of these',
      opened('log.txt', '10:00:01 started\n10:00:01 ready\n10:00:02 done\n')[0] in IDS, False)

print("Karaoke CDG Creator's syllables (read only, as Subtitle Edit)")
check('the first under a minute, "*" dropped', opened('k.txt', '59.874 : 1:00.113 : Toa*\n1:00.113 : 1:00.500 : dy\n'),
      ('KARAOKECDG', [(59.874, 60.113, 'Toa'), (60.113, 60.5, 'dy')]))

print("Other formats' files left alone")
for name in ('Spruce.stl', 'DvdSubtitleSystem.txt', 'CheetahCaptionAsc.asc', 'AdobePremiereMarkersCsv.csv',
             'EdiusMarkerList3Frames.csv', 'SonicDvdProducer.txt', 'TMPlayer.txt'):
    check(f'{name}: no layout of these', opened(name, (HERE / 'formats_se' / name).read_bytes())[0] in IDS, False)
check('Unknown 31 (feet and frames) is no .asc of numbered captions',
      layouts.detect(str(HERE / 'formats_se' / 'UnknownSubtitle31.txt'), 'first'), None)

print()
print('FAILED:' if fails else 'ALL PASS', fails if fails else '')
sys.exit(1 if fails else 0)
