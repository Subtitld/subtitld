"""The Import tab's "Import from file" engine: a .txt, .srt or .docx adds its
subtitles to the project once, next to the ones already there; a .txt gives
a subtitle a line and a .docx one a paragraph, blank ones left out.

file_io.import_file used to empty the project's own list and hand that same
list back. The panel's one-liner got away with it only because Python reads
`session.SUBTITLE.segments` before calling import_file; written as two
statements it added the list to itself, and SegmentList.extend, reading a
list it was growing, never stopped. Now import_file leaves the project alone
and SegmentList.extend copes with itself.

Each import runs in a child process with a time limit, so a hang fails the
suite instead of stalling it.

Pure module — no Qt window. Standalone script, like the other suites here.
It puts this checkout's src/ on the path itself.
"""
import json, os, subprocess, sys, tempfile
from pathlib import Path

SRC = str(Path(__file__).resolve().parents[1] / 'src')

CHILD = r'''
import json, os, sys, tempfile
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, SRC)
from subtitld.modules import file_io, session

existing = [{'start': 100.0, 'end': 101.0, 'text': 'Already here.'}]
texts = lambda: [s['text'] for s in session.SUBTITLE.segments]

session.SUBTITLE.segments = existing
read = file_io.import_file(filename=PATH)[0]
untouched = texts()

# the panel's way (interface/left_panel_import._import_subtitles_from_file)
session.SUBTITLE.segments = existing
session.SUBTITLE.segments += file_io.import_file(filename=PATH)[0]
session.SUBTITLE.segments.sort(key=lambda s: s.get('start', 0))
panel = texts()

# the same in two statements: this one hung
session.SUBTITLE.segments = existing
imported = file_io.import_file(filename=PATH)[0]
session.SUBTITLE.segments += imported
session.SUBTITLE.segments.sort(key=lambda s: s.get('start', 0))
two_steps = texts()

print(json.dumps({'untouched': untouched, 'panel': panel, 'two_steps': two_steps,
                  'read': [s['text'] for s in read]}))
'''

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got}' + ('' if ok else f'   (want {want})'))
    if not ok:
        fails.append(name)


def run_import(path):
    code = f'SRC = {SRC!r}\nPATH = {str(path)!r}\n' + CHILD
    try:
        done = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=20)
    except subprocess.TimeoutExpired:
        return 'hung'
    if done.returncode:
        return 'failed: ' + done.stderr.strip().splitlines()[-1]
    return json.loads(done.stdout.strip().splitlines()[-1])


folder = Path(tempfile.mkdtemp())

txt = folder / 'lyrics.txt'
txt.write_text('First line\n\nSecond line. Still second\n', encoding='utf-8')

srt = folder / 'cues.srt'
srt.write_text('1\n00:00:01,000 --> 00:00:02,000\nOne\n\n2\n00:00:03,000 --> 00:00:04,000\nTwo\n', encoding='utf-8')

docx_path = folder / 'script.docx'
from docx import Document  # noqa: E402
document = Document()
document.add_paragraph('Hello there. General Kenobi')
document.add_paragraph('')
document.add_paragraph('Next paragraph')
document.save(str(docx_path))

for name, path, want in (
    ('.txt', txt, ['First line', 'Second line. Still second', 'Already here.']),
    ('.srt', srt, ['One', 'Two', 'Already here.']),
    ('.docx', docx_path, ['Hello there. General Kenobi', 'Next paragraph', 'Already here.']),
):
    print(f'Importing a {name} adds its subtitles once, keeping the project\'s own')
    got = run_import(path)
    if isinstance(got, str):
        check(f'{name} import finishes', got, 'finished')
        continue
    check(f'{name} read', got['read'], want[:-1])
    check(f'{name} reading leaves the project as it was', got['untouched'], ['Already here.'])
    check(f'{name} added the panel\'s way', got['panel'], want)
    check(f'{name} added in two statements', got['two_steps'], want)

print('A SegmentList extended by itself doubles, like a list')
CHILD_SELF = f'import sys; sys.path.insert(0, {SRC!r})\n' + r'''
from subtitld.modules.segment import SegmentList
segments = SegmentList([{'start': 0, 'end': 1, 'text': 'a'}])
segments += segments
print(len(segments))
'''
try:
    done = subprocess.run([sys.executable, '-c', CHILD_SELF], capture_output=True, text=True, timeout=20)
    check('length', done.stdout.strip(), '2')
except subprocess.TimeoutExpired:
    check('length', 'hung', '2')

print()
print('FAILED: ' + ', '.join(fails) if fails else 'All passed.')
sys.exit(1 if fails else 0)
