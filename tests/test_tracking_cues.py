"""A cue's track on cues (modules.tracking, MOTION_TRACKING_PLAN.md M3): cutting and joining in the editor keep
it (and undo brings it back), USF and USFX keep it, a file with no tracking is written as before, and
co-editing sends it as one field.

Standalone script, like the other suites here. It puts this checkout's src/ on the path itself.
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
from subtitld.modules import docops, file_io, history, keyframes, session, subtitles, tracking, usf
from subtitld.modules.segment import Subtitle

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def tracked_cue(cue_id='a', start=10.0, end=12.0):
    cue = {'id': cue_id, 'start': start, 'end': end, 'text': 'one two', 'position': {'h': '0%', 'v': '10%'}}
    samples = [[i / 25.0, 0.5 + 0.002 * i, 0.5, 0.1, 0.1, 0.9] for i in range(50)]
    tracking.apply(cue, tracking.make('mock/steady', 0.4, [0.45, 0.45, 0.1, 0.1], 25.0, samples, cue=cue))
    return cue


def fresh(*segments):
    history.history_clear()
    session.SUBTITLE.segments = [dict(segment) for segment in segments]
    session.SUBTITLE.selected = None
    return session.SUBTITLE.segments


print('Cutting and joining in the editor')
session.SUBTITLE = Subtitle(segments=[])
original = tracked_cue()
segments = fresh(original)
subtitles.slice_subtitle(selected_subtitle=segments[0], position=11.0, last_text='one', next_text='two')
segments = session.SUBTITLE.segments
check('both halves keep their part', [len(tracking.of(cue)['samples']) for cue in segments], [25, 25])
check('the second counts from its own start', tracking.of(segments[1])['samples'][0][0], 0.0)
history.history_undo()
check('undo brings the one track back', tracking.of(session.SUBTITLE.segments[0]), tracking.of(original))
subtitles.slice_subtitle(selected_subtitle=session.SUBTITLE.segments[0], position=11.0, last_text='one',
                         next_text='two')
subtitles.merge_next_subtitle(selected_subtitle=session.SUBTITLE.segments[0])
merged = session.SUBTITLE.segments[0]
check('joined again: the whole track', len(tracking.of(merged)['samples']), 50)
check('in its place', tracking.of(merged)['samples'][30][0], 1.2)
segments = fresh({'id': 'a', 'start': 0.0, 'end': 2.0, 'text': 'one'}, {'id': 'b', 'start': 2.5, 'end': 4.0, 'text': 'two'})
subtitles.merge_next_subtitle(selected_subtitle=session.SUBTITLE.segments[0])
check('nothing tracked, nothing added', 'tracking' in session.SUBTITLE.segments[0], False)

print('USF and USFX')
cue = tracked_cue('s1', 1.0, 3.0)
written = usf.USFWriter().write([cue], language='en-us')
back = usf.USFReader().read(written)[0]
check('a subtitle keeps its track', tracking.of(back), tracking.of(cue))
check('and its keys', keyframes.of(back), keyframes.of(cue))
plain = [{'id': 'p1', 'start': 1.0, 'end': 2.0, 'text': 'Plain'}]
check('a file with no tracking says nothing of it', 'tracking' in usf.USFWriter().write(plain, language='en'), False)
broken = written.replace("subtitldcc:tracking='", "subtitldcc:tracking='{", 1)
check('a track that is not JSON is dropped, the subtitle kept',
      [('tracking' in found, 'animation' in found) for found in usf.USFReader().read(broken)], [(False, True)])
print(f'     a 2 s track at 25 fps is {len(written) - len(usf.USFWriter().write([dict(cue, tracking=None)], language="en-us"))} bytes in the file')

folder = Path(tempfile.mkdtemp())
session.VIDEO = {}
session.SUBTITLE = Subtitle({'language': 'en-us', 'segments': [dict(cue)]})
project = folder / 'project.usfx'
file_io.save_file(str(project), 'USFX')
opened = file_io.process_subtitles_file(str(project))[0]
file_io.stop_background_loaders()
check('USFX keeps it', tracking.of(opened[0]), tracking.of(cue))

print('Co-editing')
before = docops.snapshot([{key: value for key, value in cue.items() if key != 'tracking'}], {}, {})
ops = docops.diff(before, [dict(cue)], {}, {})
check('the track goes as one field', [(op['op'], op.get('field')) for op in ops], [('cue.set', 'tracking')])
docops.apply(before, ops)
check('and arrives whole', before['segments'][0]['tracking'], cue['tracking'])
ops = docops.diff(before, [{key: value for key, value in cue.items() if key != 'tracking'}], {}, {})
check('taking it away unsets it', [(op['op'], op.get('field')) for op in ops], [('cue.unset', 'tracking')])

print()
print('FAILED: ' + ', '.join(fails) if fails else 'all passed')
sys.exit(1 if fails else 0)
