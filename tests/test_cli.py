"""The command line without a window (modules.cli): `subtitld convert`,
`check`, `formats` and `presets`, run as a person runs them, through
`python -m subtitld`, with scratch settings folders.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / 'src'
WORK = Path(tempfile.mkdtemp(prefix='subtitld-cli-'))
ENV = dict(os.environ, PYTHONPATH=str(SRC), QT_QPA_PLATFORM='offscreen', LANGUAGE='en_US', LC_ALL='C')
for key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    ENV[key] = str(WORK / key.lower())

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def run(*args):
    done = subprocess.run([sys.executable, '-m', 'subtitld', *map(str, args)], env=ENV, capture_output=True,
                          text=True, timeout=300)
    return done.returncode, done.stdout, done.stderr


def srt(path, cues):
    def stamp(seconds):
        ms = int(round(seconds * 1000))
        return f'{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}'
    path.write_text(''.join(f'{n}\n{stamp(a)} --> {stamp(b)}\n{text}\n\n' for n, (a, b, text) in enumerate(cues, 1)),
                    encoding='utf-8')
    return path


BAD = srt(WORK / 'bad.srt', [(1.0, 1.3, 'Hello there, this is a rather long line that goes on and on past forty two'),
                             (1.31, 4.0, 'Second line')])
GOOD = srt(WORK / 'good.srt', [(1.0, 3.0, 'Hello there.'), (4.0, 6.0, 'Second line.')])


print('formats and presets')
code, out, _err = run('formats')
check('formats exit', code, 0)
check('SRT read and written', any(line.split()[:2] == ['SRT', 'read+write'] for line in out.splitlines()), True)
code, out, _err = run('formats', '--json')
table = json.loads(out)
check('EZT only read', (table['EZT']['read'], table['EZT']['write']), (True, False))
check('PGS is pictures', table['PGS']['kind'], 'pictures')
code, out, _err = run('presets', '--json')
ids = [preset['id'] for preset in json.loads(out)]
check('netflix.en listed', 'netflix.en' in ids, True)

print('convert')
code, out, err = run('convert', GOOD, '-o', WORK / 'good.vtt')
check('srt -> vtt exit', code, 0)
check('vtt written', (WORK / 'good.vtt').read_text(encoding='utf-8').startswith('WEBVTT'), True)
code, out, err = run('--convert', GOOD, '-o', WORK / 'good.stl')
check('.stl ambiguous exit', code, 3)
check('.stl candidates listed', 'STL, DVDSTUDIOPRO, SPRUCE' in err, True)
code, out, err = run('convert', GOOD, '-o', WORK / 'good.stl', '--format', 'stl')
check('--format stl exit', code, 0)
check('EBU STL header', (WORK / 'good.stl').read_bytes()[3:11], b'STL25.01')
code, out, err = run('convert', GOOD, '-o', WORK / 'good.vtt')
check('no overwrite exit', code, 3)
code, out, err = run('convert', GOOD, '-o', WORK / 'good.vtt', '--overwrite', '--offset', '1.5')
check('--overwrite --offset exit', code, 0)
check('offset applied', '00:00:02.500 --> 00:00:04.500' in (WORK / 'good.vtt').read_text(encoding='utf-8'), True)
code, out, err = run('convert', GOOD, '-o', GOOD, '--overwrite')
check('not over itself', code, 3)
code, out, err = run('convert', GOOD, '-o', WORK / 'good.crlf.srt', '--encoding', 'utf-16', '--line-ends', 'crlf')
check('encoding exit', code, 0)
check('utf-16 crlf', (WORK / 'good.crlf.srt').read_bytes().decode('utf-16').count('\r\n') >= 4, True)
code, out, err = run('convert', GOOD, '-o', WORK / 'x.srt', '--encoding', 'latin9')
check('unknown encoding exit', code, 3)
code, out, err = run('convert', WORK / 'missing.srt', '-o', WORK / 'x.vtt')
check('missing input exit', code, 3)
(WORK / 'not.srt').write_text('nothing here', encoding='utf-8')
code, out, err = run('convert', WORK / 'not.srt', '-o', WORK / 'x.vtt')
check('unreadable input exit', code, 3)

print('batch')
batch = WORK / 'batch'
(batch / 'season' / 'ep2').mkdir(parents=True)
shutil.copy(GOOD, batch / 'one.srt')
shutil.copy(BAD, batch / 'two.srt')
shutil.copy(GOOD, batch / 'season' / 'ep2' / 'three.srt')
code, out, err = run('convert', batch, '-o', WORK / 'out')
check('folder needs --format', code, 3)
code, out, err = run('convert', batch, '-o', WORK / 'out', '--format', 'ttml')
check('folder exit', code, 0)
check('folder files', sorted(p.name for p in (WORK / 'out').iterdir()), ['one.ttml', 'two.ttml'])
code, out, err = run('convert', batch, '-o', WORK / 'outr', '--format', 'SRT', '--recursive')
check('recursive keeps folders', (WORK / 'outr' / 'season' / 'ep2' / 'three.srt').is_file(), True)
code, out, err = run('convert', str(batch / '*.srt'), '-o', WORK / 'outg', '--format', 'sbv')
check('glob exit', code, 0)
check('glob files', sorted(p.name for p in (WORK / 'outg').iterdir()), ['one.sbv', 'two.sbv'])
code, out, err = run('convert', batch / 'one.srt', WORK / 'not.srt', '-o', WORK / 'outp', '--format', 'vtt')
check('one bad file of two: exit 3', code, 3)
check('the good one still written', (WORK / 'outp' / 'one.vtt').is_file(), True)

print('a project: translations, marks, titles, review notes')
rich = WORK / 'rich.usfx'
subprocess.run([sys.executable, '-c', f'''
from subtitld.modules import session, file_io, cue_kinds, review
segments, _ = file_io.process_subtitles_file({str(GOOD)!r})
segments[0]['translations'] = {{'pt-br': 'Olá.', 'fr': 'Bonjour.'}}
segments.append(cue_kinds.new_mark(0.5, 'Chapter one'))
segments.append(cue_kinds.new_title(0.0, 0.8, 'Big title'))
session.SUBTITLE.segments = segments
review.add_note(session.SUBTITLE.segments[0], 'Too formal?')
session.SUBTITLE.language = 'en-us'
file_io.save_file({str(rich)!r}, 'USFX')
'''], env=ENV, check=True, capture_output=True)
code, out, err = run('convert', rich, '-o', WORK / 'rich.srt')
check('usfx -> srt exit', code, 0)
check('marks said left out', '1 mark left out' in err, True)
check('titles said left out', '1 title left out' in err, True)
check('translations said left out', 'translations left out (fr-fr, pt-br)' in err, True)
check('notes said left out', '1 open review note left out' in err, True)
code, out, err = run('convert', rich, '-o', WORK / 'rich_pt.srt', '--translation', 'pt-br')
check('translation written', 'Olá.' in (WORK / 'rich_pt.srt').read_text(encoding='utf-8'), True)
code, out, err = run('convert', rich, '-o', WORK / 'rich.vtt', '--notes')
check('notes written as NOTE', 'Too formal?' in (WORK / 'rich.vtt').read_text(encoding='utf-8'), True)
code, out, err = run('convert', rich, '-o', WORK / 'rich.ass', '--titles')
check('titles in ASS', 'Big title' in (WORK / 'rich.ass').read_text(encoding='utf-8'), True)
code, out, err = run('convert', rich, '-o', WORK / 'rich2.usfx')
check('usfx -> usfx: nothing left out', (code, 'left out' in err), (0, False))

print('pictures')
code, out, err = run('convert', GOOD, '-o', WORK / 'good.sup', '--format', 'pgs')
if 'no renderer' in err:
    print('  SKIP: this build has no renderer')
else:
    check('pgs exit', code, 0)
    check('pgs segments', (WORK / 'good.sup').read_bytes()[:2], b'PG')

print('check')
code, out, err = run('check', GOOD, '--no-spelling')
check('clean file exit', code, 0)
code, out, err = run('check', BAD, '--preset', 'netflix.en', '--no-spelling')
check('errors exit', code, 2)
check('summary', '4 errors, 0 warnings, by Netflix' in out, True)
check('shot changes note', 'shot changes not checked: give --video' in out, True)
code, out, err = run('check', BAD, '--preset', 'netflix.en', '--no-spelling', '--json')
report = json.loads(out)
issues = report['files'][0]['issues']
check('json rules', sorted(issue['rule'] for issue in issues), ['duration', 'gap', 'line_length', 'reading_speed'])
check('json in English', issues[0]['message'].startswith('Reading speed'), True)
check('json exit field', report['exit'], 2)
check('line length fixable', next(i['fixable'] for i in issues if i['rule'] == 'line_length'), True)
code, out, err = run('check', GOOD, '--preset', 'no.such.preset')
check('unknown preset exit', code, 3)
code, out, err = run('check', GOOD, '--preset', 'netflix.en', '--variant', 'nope')
check('unknown variant exit', code, 3)
code, out, err = run('check', GOOD, '--preset', 'netflix.en', '--variant', 'children', '--json', '--no-spelling')
check('variant used', json.loads(out)['files'][0]['checked']['original']['variants'], ['children'])
preset_file = WORK / 'mine.json'
preset_file.write_text(json.dumps({'format': 'subtitld.quality-preset', 'format_version': 1, 'id': 'user.tight',
                                   'name': 'Tight', 'languages': ['*'], 'rules': {'line_length': {'characters': 5}}}),
                       encoding='utf-8')
code, out, err = run('check', GOOD, '--preset', preset_file, '--json')
check('preset from a file', [i['rule'] for i in json.loads(out)['files'][0]['issues']], ['line_length', 'line_length'])
warn = srt(WORK / 'warn.srt', [(1.0, 3.0, 'One.'), (3.2, 5.0, 'Two.')])   # a gap of 5 frames: close it (a warning)
code, out, err = run('check', warn, '--preset', 'netflix.en', '--no-spelling', '--json')
severities = {i['severity'] for i in json.loads(out)['files'][0]['issues']}
check('warnings only', severities, {'warning'})
check('warnings: exit 0', code, 0)
code, out, err = run('check', warn, '--preset', 'netflix.en', '--no-spelling', '--strict')
check('warnings --strict: exit 1', code, 1)

print('the language spelling is checked in')
pt = srt(WORK / 'film.srt', [(1.0, 3.0, 'Você tem seus membros robóticos.'), (4.0, 6.0, 'Isso é muito estranho.')])
code, out, err = run('check', pt, '--json')
files = json.loads(out)['files'][0]
check('no language: spelling not guessed', [i['rule'] for i in files['issues'] if i['rule'] == 'spelling'], [])
check('no language: a note says so', any('give --language' in note for note in files['notes']), True)
named = shutil.copy(pt, WORK / 'film.pt-BR.srt')
code, out, err = run('check', named, '--preset', 'netflix.en', '--json')
check('language from the name', json.loads(out)['files'][0]['checked']['original'].get('language'), 'pt-br')
code, out, err = run('check', pt, '--preset', 'netflix.pt-br', '--json')
check('language from the preset', json.loads(out)['files'][0]['checked']['original'].get('language'), 'pt-br')
code, out, err = run('check', pt, '--language', 'pt-BR', '--json')
check('language given', json.loads(out)['files'][0]['checked']['original'].get('language'), 'pt-br')
code, out, err = run('check', GOOD, '--preset', 'bbc.online', '--json')
check('a preset for British English', json.loads(out)['files'][0]['checked']['original'].get('language'), 'en-gb')

print('fix')
code, out, err = run('check', BAD, '--fix')
check('--fix needs a target', code, 3)
code, out, err = run('check', BAD, '--preset', 'netflix.en', '--no-spelling', '--fix', '-o', WORK / 'fixed.vtt')
check('fix -o exit (reading speed left)', code, 2)
check('fix written', (WORK / 'fixed.vtt').read_text(encoding='utf-8').startswith('WEBVTT'), True)
check('left said', 'reading_speed' in out and '1 error,' in out, True)
in_place = WORK / 'in_place.srt'
shutil.copy(BAD, in_place)
code, out, err = run('check', in_place, '--preset', 'netflix.en', '--no-spelling', '--fix', '--in-place')
check('backup kept', (WORK / 'in_place.srt.bak').read_text(encoding='utf-8'), BAD.read_text(encoding='utf-8'))
check('line broken', 'rather long\nline' in in_place.read_text(encoding='utf-8'), True)
fixable = srt(WORK / 'fixable.srt', [(1.0, 3.0, 'One.'), (3.2, 5.0, 'Two.')])
code, out, err = run('check', fixable, '--preset', 'netflix.en', '--no-spelling', '--fix', '--in-place', '--strict')
check('all fixed: exit 0', code, 0)

print('shot changes')
ffmpeg = shutil.which('ffmpeg')
if not ffmpeg:
    print('  SKIP: no ffmpeg')
else:
    video = WORK / 'cut.mp4'
    subprocess.run([ffmpeg, '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=red:s=320x240:r=25:d=2', '-f', 'lavfi',
                    '-i', 'color=blue:s=320x240:r=25:d=4', '-filter_complex', '[0][1]concat=n=2:v=1', str(video)],
                   check=True)
    crossing = srt(WORK / 'cut.srt', [(0.5, 2.1, 'Crossing the cut.'), (2.5, 5.0, 'After it.')])
    code, out, err = run('check', crossing, '--video', video, '--preset', 'netflix.en', '--no-spelling', '--json')
    found = json.loads(out)['files'][0]
    check('shot changes checked', found['shot_changes'], True)
    check('ends after a cut', any(i['rule'] == 'shot_changes' and i['cue'] == 1 for i in found['issues']), True)
    code, out, err = run('check', crossing, '--video', video, '--preset', 'netflix.en', '--no-spelling', '--fix', '-o',
                         WORK / 'cut_fixed.srt')
    check('cut fixed: out 2 frames before it', '00:00:01,920' in (WORK / 'cut_fixed.srt').read_text(encoding='utf-8'),
          True)

shutil.rmtree(WORK, ignore_errors=True)
print()
print('ALL PASS' if not fails else f'{len(fails)} FAILED: {fails}')
sys.exit(1 if fails else 0)
