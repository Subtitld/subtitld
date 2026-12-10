"""The review's notes in other formats (modules.review, export_options):
written, when an export asks, as ASS Comment lines, WebVTT NOTE blocks and
TTML ttm:desc (the open ones, of the text written); read back as notes:
an ASS Comment line on the subtitle with its times (an automation
script's left alone), a WebVTT NOTE block on the cue after it, a TTML
paragraph's ttm:desc on it. Through file_io too, and on the real-file
corpus where it has been fetched (tests/corpus/fetch.py).

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, sys, tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import ass, export_options, file_io, review, session, substation, ttml, webvtt
from subtitld.modules.segment import Subtitle

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def noted(segments):
    return [[note['text'] for _id, note, _answers in review.threads(cue)] for cue in segments]


session.CONFIG = {'review': {'author_name': 'Me'}, 'translation': {}}
JOAO = ('joao', 'João Lima')
cues = [
    {'id': 'a', 'start': 1.0, 'end': 2.0, 'text': 'I never said that.', 'translations': {'pt-br': 'Eu nunca disse isso.'}},
    {'id': 'b', 'start': 3.0, 'end': 4.0, 'text': 'Then who did?', 'translations': {'pt-br': 'Então quem disse?'}},
    {'id': 'c', 'start': 5.0, 'end': 6.0, 'text': 'Nobody.'},
]
a, b, c = cues
first = review.add_note(a, 'Too formal?', quote=(2, 7), who=JOAO)
review.add_note(a, 'Fine as it is --> keep it', reply_to=first, who=('', 'Ana'))
review.add_note(b, '"Então quem foi?"', track='pt-br', who=JOAO)
done = review.add_note(c, 'Resolved already', who=JOAO)
review.resolve(c, done)

print('What an export writes')
check('a thread: "Name: text", its quote, its answers', review.export_lines(a),
      ['João Lima: “never” — Too formal?\n↳ Ana: Fine as it is --> keep it'])
check('a resolved one: none', review.export_lines(c), [])
check("another track's: not in the original's", review.export_lines(b), [])
check('both tracks: the translation named', review.export_lines(b, ['', 'pt-br']), ['[pt-br] João Lima: "Então quem foi?"'])
prepared = export_options.prepare(cues, {})
check('off by default', [cue.get('note_lines') for cue in prepared], [None, None, None])
prepared = export_options.prepare(cues, {'notes': True})
check('on: the original\'s', [bool(cue.get('note_lines')) for cue in prepared], [True, False, False])
check('the translation written: its notes',
      [cue.get('note_lines') for cue in export_options.prepare(cues, {'notes': True, 'text': 'translation',
                                                                     'language': 'pt-br'})][1],
      ['João Lima: "Então quem foi?"'])
check('NOTE_FORMATS', export_options.NOTE_FORMATS, ('ASS', 'VTT', 'DFXP', 'TTML'))

print('WebVTT')
written = webvtt.write(prepared)
check('a NOTE block before its cue', written.split('\n\n')[1],
      'NOTE\nJoão Lima: “never” — Too formal?\n↳ Ana: Fine as it is → keep it')
check('no "-->" in a NOTE', written.count('-->'), 3)
back = webvtt.parse(written)
check('read back: the cues', [cue['text'] for cue in back], ['I never said that.', 'Then who did?', 'Nobody.'])
check('read back: the note on its cue', noted(back),
      [['João Lima: “never” — Too formal?\n↳ Ana: Fine as it is → keep it'], [], []])
check("a note read is the opener's", next(iter(back[0]['notes'].values())).get('author_name'), 'Me')
wild = ('WEBVTT\n\nNOTE written by hand\n\n00:01.000 --> 00:02.000\nOne\n\nNOTE\nabout two\nlines\n\n'
        '00:03.000 --> 00:04.000\nTwo\n\nNOTE at the end\n')
check('NOTE blocks: on the cue after, the last on the last', noted(webvtt.parse(wild)),
      [['written by hand'], ['about two\nlines', 'at the end']])
check('no cues: no notes, nothing else', webvtt.parse('WEBVTT\n\nNOTE alone\n'), [])

print('ASS')
written = ass.write(prepared)
events = [line for line in written.splitlines() if line.startswith(('Dialogue:', 'Comment:'))]
check('a Comment line after its subtitle, with its times', events[:2],
      ['Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,I never said that.',
       'Comment: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,Note,'
       'João Lima: “never” — Too formal?\\N↳ Ana: Fine as it is --> keep it'])
back = ass.segments_of(substation.parse(written))
check('read back: no Comment is a subtitle', len(back), 3)
check('read back: the note on its subtitle', noted(back)[0],
      ['João Lima: “never” — Too formal?\n↳ Ana: Fine as it is --> keep it'])
braces = ass.write([dict(c, note_lines=['Use {\\i1} here?'])])
check('braces: not override codes', [line.split(',', 9)[9] for line in braces.splitlines() if line.startswith('Comment')],
      ['Use (\\i1) here?'])
script = '\n'.join([
    '[Script Info]', 'ScriptType: v4.00+', '', '[V4+ Styles]',
    'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, '
    'Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, '
    'MarginR, MarginV, Encoding',
    'Style: Default,Arial,20,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,2,2,10,10,10,1',
    '', '[Events]',
    'Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text',
    'Comment: 0,0:00:00.00,0:00:00.00,Default,,0,0,0,template line,{\\fad(100,100)}',
    'Comment: 0,0:00:00.00,0:00:00.00,Default,,0,0,0,code once,x = 1',
    'Comment: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,karaoke,{\\k20}la{\\k20}la',
    'Dialogue: 0,0:00:01.00,0:00:02.00,Default,Ana,0,0,0,,{\\i1}Hello{\\i0} there',
    'Comment: 0,0:00:01.00,0:00:02.00,Default,Ana,0,0,0,,Hallo{\\i1} da\\Nzweite Zeile',
    'Comment: 0,0:00:01.50,0:00:01.80,Default,,0,0,0,,inside it',
    'Dialogue: 0,0:00:04.00,0:00:05.00,Default,,0,0,0,,Later',
    'Comment: 0,0:00:09.00,0:00:10.00,Default,,0,0,0,,after everything',
])
back = ass.segments_of(substation.parse(script))
check("an automation script's Comment lines: not notes", sum(len(review.notes(cue)) for cue in back), 3)
check('same times, inside, nearest; codes gone, \\N a line', noted(back),
      [['Hallo da\nzweite Zeile', 'inside it'], ['after everything']])

print('TTML')
written = ttml.write(prepared)
import re  # noqa: E402
check('a ttm:desc first in its paragraph', bool(re.search(r'<p [^>]*><ttm:desc>João Lima[^<]*</ttm:desc><span[^>]*>I never said'
                                                         r'|<p [^>]*><ttm:desc>João Lima[^<]*</ttm:desc>I never said', written)), True)
back = ttml.read_text(written)[0]
check('read back: the text alone', [cue['text'] for cue in back], ['I never said that.', 'Then who did?', 'Nobody.'])
check('read back: the note', noted(back)[0], ['João Lima: “never” — Too formal?\n↳ Ana: Fine as it is --> keep it'])
check('EBU-TT-D: none', '<ttm:desc' in ttml.write(prepared, profile='ebu-tt-d'), False)
problems = ttml.check(ttml.write(prepared, profile='imsc1.1'), 'imsc1.1')
check('IMSC 1.1 with notes: still clean', problems, [])

print('Through file_io')
folder = Path(tempfile.mkdtemp())
session.SUBTITLE = Subtitle({'segments': cues})
session.VIDEO = {}
for fmt, name in (('VTT', 'out.vtt'), ('ASS', 'out.ass'), ('TTML', 'out.ttml')):
    session.FORMAT = {'options': {'notes': True}}
    file_io.save_file(str(folder / name), fmt)
    session.FORMAT = {}
    opened, got = file_io.process_subtitles_file(str(folder / name))
    check(f'{fmt}: saved with the notes, opened with them', (got, [len(review.notes(cue)) for cue in opened]),
          (fmt, [1, 0, 0]))
    session.FORMAT = {'options': {}}
    file_io.save_file(str(folder / name), fmt)
    session.FORMAT = {}
    opened, _got = file_io.process_subtitles_file(str(folder / name))
    check(f'{fmt}: saved without', [len(review.notes(cue)) for cue in opened], [0, 0, 0])

print('The corpus')
sys.path.insert(0, str(Path(__file__).resolve().parent))
from corpus_common import CORPUS  # noqa: E402
tester = CORPUS / 'fate/sub/WebVTT_extended_tester.vtt'
if tester.is_file():
    read = webvtt.read(str(tester))
    check("FFmpeg's extended tester: its two NOTE blocks, on the credit after them",
          (noted(read)[-1], sum(1 for cue in read if cue.get('notes'))),
          (['This comment\nshould be ignored by the parser', 'or turned\ninto an ASS comment'], 1))
else:
    print('  (corpus not fetched: skipped)')
others = sorted(path for path in CORPUS.rglob('*') if path.suffix.lower() in ('.ass', '.ssa', '.vtt', '.webvtt'))
for path in others:
    if path == tester:
        continue
    reader = ass.read if path.suffix.lower() in ('.ass', '.ssa') else webvtt.read
    try:
        found = sum(len(review.notes(cue)) for cue in reader(str(path)))
    except Exception as error:      # a file the reader could not read before is not this suite's
        found = f'unread: {type(error).__name__}'
    check(f'{path.relative_to(CORPUS)}: no notes made up', found, 0)

print()
print('FAILED: ' + ', '.join(fails) if fails else 'ALL PASS')
sys.exit(1 if fails else 0)
