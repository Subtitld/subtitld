"""Subtitld's formats held to Subtitle Edit's own files (tests/formats_se,
made by Subtitle Edit's library with tests/se_oracle):

1. every Subtitle Edit format class Subtitld claims to read
   (modules.layouts.parity) is read from Subtitle Edit's file for it as
   Subtitle Edit reads it: the same cues, times and words (se_parity);
   a claim that does not hold yet is in KNOWN_FAILURES, with why, and one
   there that now holds fails the suite until it is taken out;
2. no layout takes a file of a class it does not claim: Subtitle Edit's
   files for the others, and the real-file corpus when it is fetched;
3. every layout written is read back as itself, with the cues it keeps;
4. every class written as an option of one of Subtitld's formats
   (parity.WRITE_VARIANTS) is written so and read back, the option kept.

Where Subtitle Edit cannot read its own file back (its writer and reader
disagree, or another class's reader takes it first), the file is held to
the subtitle that was written instead.

Standalone script, like the other suites here.

    python tests/test_formats_se.py [--report]
"""
import os, sys, tempfile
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
from subtitld.modules.layouts import parity
from subtitld.modules.segment import text_of
import se_parity

REPORT = '--report' in sys.argv
SCRATCH = Path(tempfile.mkdtemp())
SAMPLE_TEXTS = ['Hello world.', 'Two lines here,\nsecond line.', '<i>Italic text.</i>', 'Past an hour.']
SAMPLE = [{'start': start, 'end': end, 'text': text} for (start, end), text in zip(se_parity.SAMPLE, SAMPLE_TEXTS)]

# Claims that do not hold yet: the class, and why. Each is work to do (see
# FORMAT_PARITY_PLAN.md); take one out when it is fixed.
KNOWN_FAILURES = {
    'CaptionsInc': "Subtitle Edit's writer puts colons in the times; Subtitld reads the real files",
    'JacoSub': "Subtitle Edit writes the fraction in frames of the video and no #TIMERES; JACOsub's own "
               'default (and FFmpeg\'s) is thirtieths, which Subtitld keeps for real files',
    'JsonType13': "Subtitle Edit's writer makes invalid JSON (a trailing comma in its fixed header); "
                  'the valid file reads',
    'JsonType6': "Subtitle Edit's reader runs subtitles across gaps and drops words ('here,'); Subtitld "
                 'groups the words into the four subtitles written',
    'JsonType7': "Subtitle Edit's writer makes invalid JSON (a second '{' before \"end\"); the valid file reads",
    'JsonType9': "Subtitle Edit's writer makes invalid JSON (no comma between a subtitle's lines); "
                 'the valid file reads',
    'MacSub': "Subtitle Edit counts '/25' in frames of the video; MacSubtitler counts tenths of a second "
              "(Sconv's reader, the only specification there is), which Subtitld keeps",
    'PhoenixSubtitle': "Subtitle Edit counts PJS times in frames of the video; FFmpeg reads tenths of a second "
                       "(FATE's sample, the same lines as Subtitle Edit's own comment), which Subtitld keeps",
    'QuickTimeText': "Subtitle Edit writes {timeScale:30} but its fractions in frames of the video (25); "
                     'Subtitld counts them in the time scale the file declares, as QuickTime does',
    'ScenaristClosedCaptions': 'Subtitle Edit (and FFmpeg) read a non-drop timecode as a clock; Subtitld counts its '
                               'frames at 29.97 (SMPTE 12M, pycaption), 3.6 s an hour later',
    'Spt': "Subtitle Edit's Spot writer writes no subtitles",
    'NVivoTranscript': 'Subtitle Edit writes an hour as one digit ("1:02:03") but reads only two ("01:02:03"), '
                       'so it drops the subtitle past the hour; Subtitld reads all four',
    'UnknownSubtitle59': "Subtitle Edit reads its own file as YouTube's one-line transcript (its detection's "
                         'order), the end times left in the text; Subtitld reads the whole seconds written '
                         '(tests/test_layouts_promoted.py)',
}

# Layouts that say only when a subtitle begins: their ends are made up by
# each program its own way, so only the starts are compared. Where Subtitle
# Edit reads the class's file as another class (and gets the words wrong),
# the starts are held to the subtitle written, to the second, as several
# of these layouts write whole seconds.
STARTS_ONLY = {'NVivoTranscript', 'UnknownSubtitle98', 'UnknownSubtitle99', 'UnknownSubtitle34', 'UnknownSubtitle47', 'UnknownSubtitle72', 'UnknownSubtitle97'}

failures = []
report = []


def fail(message):
    failures.append(message)
    print(f'  [FAIL] {message}')


def open_with_subtitld(path, fps=25.0):
    session.FORMAT = {}
    session.VIDEO = {'framerate': fps}
    segments, fmt = file_io.process_subtitles_file(str(path))
    return [{'start': s.get('start'), 'end': s.get('end'), 'text': text_of(s)} for s in segments], fmt


def reference(se_class):
    """What a file of `se_class` holds: Subtitle Edit's reading of it, unless
    Subtitle Edit cannot read its own file back, then what was written."""
    expected = se_parity.EXPECTED[se_class]
    if se_class in STARTS_ONLY:
        def starts(cues):
            return [dict(cue, end=None) for cue in cues]
    else:
        def starts(cues):
            return cues
    if expected['se_detects'] == se_class and expected['cues']:
        return starts(expected['cues']), se_parity.TOLERANCE
    # Read back by a sibling class that writes the same layout: its reading
    # still says which times the layout keeps, when it got the words right.
    if [se_parity.words(cue['text']) for cue in expected['cues']] == [se_parity.words(text) for text in SAMPLE_TEXTS]:
        return starts(expected['cues']), se_parity.TOLERANCE
    return starts(SAMPLE), 0.5 if se_class in STARTS_ONLY else 0.05


def fps_of(se_class):
    import re
    return 29.97 if re.search('Ntsc|DropFrame|Semicolon|ScenaristClosedCaptions|UnknownSubtitle107', se_class) else 25.0


# 1. Claimed reads -------------------------------------------------------------
print('Reading Subtitle Edit\'s files')
rows = {row['se_class']: row for row in parity.rows() if row['se_class']}
claimed = 0
for se_class, row in sorted(rows.items()):
    if not row['read'] or se_class not in se_parity.EXPECTED:
        continue
    claimed += 1
    path = se_parity.HERE / se_parity.EXPECTED[se_class]['file']
    try:
        got, fmt = open_with_subtitld(path, fps_of(se_class))
        want, tolerance = reference(se_class)
        why = se_parity.compare(got, want, tolerance)
    except Exception as error:      # noqa: BLE001 - a reader's crash is a failure to report
        fmt, why = None, f'{type(error).__name__}: {error}'
    report.append((se_class, fmt, why))
    if why and se_class not in KNOWN_FAILURES:
        fail(f'{se_class}: read as {fmt}: {why}')
    elif not why and se_class in KNOWN_FAILURES:
        fail(f'{se_class}: now read right; take it out of KNOWN_FAILURES')
print(f'  {claimed} claimed, {claimed - len([r for r in report if r[2]])} read right, '
      f'{len(KNOWN_FAILURES)} known failures')

# 2. No layout takes another class's file ---------------------------------------
print('Layouts taking files not theirs')
claims = {}
for layout in layouts.load().values():
    for se_class in layout.se_class:
        claims.setdefault(se_class, set()).add(layout.id)
for se_class, expected in sorted(se_parity.EXPECTED.items()):
    path = se_parity.HERE / expected['file']
    for stage in ('first', 'last'):
        found = layouts.detect(str(path), stage)
        if not found:
            continue
        # Subtitle Edit's own detection names the class it would read this
        # file as when two classes write the same thing: either is fine.
        theirs = {se_class, expected['se_detects']}
        if not theirs & set(found.se_class):
            fail(f'{found.id} ({stage}) takes {expected["file"]}, a {se_class} file')
corpus = Path(__file__).resolve().parent / 'corpus'
try:
    sys.path.insert(0, str(corpus))
    from fetch import folder
    corpus_files = [path for path in Path(folder()).rglob('*') if path.is_file()] if Path(folder()).is_dir() else []
except Exception:       # noqa: BLE001 - no corpus, nothing to check there
    corpus_files = []
for path in corpus_files:
    found = layouts.detect(str(path), 'first')
    if found:
        fail(f'{found.id} takes the corpus file {path.name}')
print(f'  {len(se_parity.EXPECTED)} files, {len(corpus_files)} corpus files checked')

# 3. Layouts written read back ---------------------------------------------------
print('Layouts written and read back')
written = 0
for layout in layouts.load().values():
    if layout.write is None:
        continue
    written += 1
    path = SCRATCH / f'{layout.id}.{layout.extensions[0]}'
    try:
        layouts.save(str(path), SAMPLE, layout.id, fps=25.0)
        got, fmt = open_with_subtitld(path)
        # The cues the layout keeps: Subtitle Edit's reading of its own
        # file for the class, else what was written.
        se_class = next((name for name in layout.se_class if name in se_parity.EXPECTED), None)
        want, tolerance = reference(se_class) if se_class else (SAMPLE, se_parity.TOLERANCE)
        if se_class in KNOWN_FAILURES:
            # Subtitle Edit's reading of the class is known to be wrong:
            # what was written, to the second (these write whole seconds).
            want, tolerance = [dict(cue, end=None) if se_class in STARTS_ONLY else cue for cue in SAMPLE], 0.5
        why = None if fmt == layout.id else f'read back as {fmt}'
        why = why or se_parity.compare(got, want, tolerance)
    except Exception as error:      # noqa: BLE001
        why = f'{type(error).__name__}: {error}'
    if why:
        fail(f'{layout.id} written and read back: {why}')
print(f'  {written} layouts written')

# 4. Write variants of Subtitld's formats, read back -----------------------------
print("Subtitle Edit's layouts written as options of Subtitld's formats, and read back")
from subtitld.modules.segment import Subtitle
for se_class, (variant_format, options) in sorted(parity.WRITE_VARIANTS.items()):
    extension = Path(se_parity.EXPECTED[se_class]['file']).suffix if se_class in se_parity.EXPECTED else '.txt'
    path = SCRATCH / f'variant-{se_class}{extension}'
    try:
        session.SUBTITLE = Subtitle({'segments': [dict(cue) for cue in SAMPLE], 'language': 'en'})
        session.VIDEO = {'framerate': 25.0}
        session.FORMAT = {'options': dict(options, fps=25.0)}
        file_io.save_file(str(path), variant_format)
        got, fmt = open_with_subtitld(path)
        want, tolerance = reference(se_class)
        why = None if fmt == variant_format else f'read back as {fmt}'
        why = why or se_parity.compare(got, want, tolerance)
        kept = {key: value for key, value in (session.FORMAT.get('options') or {}).items() if key in options}
        if not why and kept != options:
            why = f'opened again with {kept}, written with {options}'
    except Exception as error:      # noqa: BLE001
        why = f'{type(error).__name__}: {error}'
    if why:
        fail(f'{se_class} ({variant_format} {options}) written and read back: {why}')
print(f'  {len(parity.WRITE_VARIANTS)} variants written')

if REPORT:
    for se_class, fmt, why in report:
        print(f'{se_class:<36} {str(fmt):<22} {why or "ok"}')

numbers = parity.counts()
print(f"Counted Subtitle Edit's way: {numbers['total']} formats ({numbers['se_covered']} of Subtitle Edit's "
      f"{numbers['se_classes']}, {numbers['subtitld_only']} of Subtitld's own)")
if failures:
    print(f'FAILED: {len(failures)}')
    sys.exit(1)
print('ALL PASS')
