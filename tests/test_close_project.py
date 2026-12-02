"""Close project: back to the start screen with nothing of the project left,
and the next project opens in the same window as the first did.

A child process starts Subtitld as a file association does, with project A
(a subtitle and its video) on its command line. Once A is up it is closed
from the title bar's Close, first with unsaved changes called off at the
question, then closed without saving; then project B is opened from the
start screen. What A left must be gone after the close: its subtitles,
speakers, video, the player's sound, the waveform, the save and export tabs;
and B must open whole: its subtitles only, its waveform, one sound of its
video in the player. Then Subtitld quits cleanly.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, subprocess, sys, tempfile
from pathlib import Path

SRC = str(Path(__file__).resolve().parents[1] / 'src')

CHILD = r'''
import json, sys
sys.path.insert(0, SRC)
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

import asyncio, edge_tts


async def voices():
    return []


edge_tts.list_voices = voices

import urllib.error
from subtitld.modules import subtitldcc_service


def offline(request, timeout):
    raise urllib.error.URLError('offline in this test')


subtitldcc_service._open = offline

from subtitld.modules import session
from subtitld.interface import startscreen, utils

results = {}
state = {'window': None, 'answer': 'cancel'}


def answer(dialog):
    """The close's question, answered as the step says: Don't save and close, or the dialog's own close
    button (calling the close off)."""
    from subtitld.interface.translation import _
    results.setdefault('dialog_buttons', [dialog.reject_button.text(), dialog.accept_button.text()] == [
        _('close_project_dialog.dont_save_button'), _('close_project_dialog.save_button')])
    if state['answer'] == 'discard':
        dialog.reject_button.click()
    else:
        dialog.close_button_clicked() if hasattr(dialog, 'close_button_clicked') else dialog.reject()
    return 0


utils.SimpleDialog.exec = answer
utils.SimpleDialog.exec_ = answer


def sound_tracks(window):
    device = window.preview_panel_player._audio_device
    return [track for track in device.tracks if track not in device.speaker_tracks.values()]


def editor_up(window):
    return window.central_widget.layout().currentWidget() is not window.start_screen


def step_close():
    window = state['window']
    results['a_open'] = editor_up(window)
    results['a_texts'] = [segment['text'] for segment in session.SUBTITLE.segments]
    results['a_sound_tracks'] = len(sound_tracks(window))
    results['a_waveform'] = window.timeline_widget.waveform_manager.samples is not None

    session.set_unsaved(True)
    window.titleBar_close_project_button.click()
    results['cancel_kept_open'] = editor_up(window) and session.UNSAVED and bool(session.SUBTITLE.segments)

    state['answer'] = 'discard'
    window.titleBar_close_project_button.click()
    results['closed'] = not editor_up(window)
    results['closed_segments'] = len(session.SUBTITLE.segments)
    results['closed_filepath'] = session.SUBTITLE.filepath
    results['closed_video'] = dict(session.VIDEO)
    results['closed_speakers'] = dict(session.SPEAKERS)
    results['closed_unsaved'] = session.UNSAVED
    results['closed_sound_tracks'] = len(sound_tracks(window))
    results['closed_dub_clips'] = len(window.preview_panel_player._audio_device.subtitle_clips)
    results['closed_waveform'] = window.timeline_widget.waveform_manager.samples is not None
    results['closed_tabs_enabled'] = window.titleBar_left_container.isEnabled()
    results['closed_button_shown'] = window.titleBar_close_project_button.isVisible()

    startscreen.open_files(window, [B_SRT, B_VIDEO], ask=False)
    QTimer.singleShot(6000, step_check_b)


def step_check_b():
    window = state['window']
    results['b_open'] = editor_up(window)
    results['b_texts'] = [segment['text'] for segment in session.SUBTITLE.segments]
    results['b_video'] = session.VIDEO.get('filepath')
    results['b_speakers'] = sorted(session.SPEAKERS)
    results['b_sound_tracks'] = len(sound_tracks(window))
    results['b_waveform_of'] = window.timeline_widget.waveform_manager.filepath
    results['b_waveform'] = window.timeline_widget.waveform_manager.samples is not None
    results['b_tabs_enabled'] = window.titleBar_left_container.isEnabled()
    print('RESULTS ' + json.dumps(results), flush=True)
    session.set_unsaved(False)
    QApplication.quit()


_load = startscreen.load_productionscreen


def load(window, *args, **kwargs):
    _load(window, *args, **kwargs)
    if state['window'] is None:
        state['window'] = window
        QTimer.singleShot(6000, step_close)


startscreen.load_productionscreen = load

sys.argv = ['subtitld', A_SRT, A_VIDEO]
from subtitld import __main__ as subtitld_main
try:
    subtitld_main.main()
except SystemExit:
    pass
print('left main()', flush=True)
'''

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def environment(folder):
    env = dict(os.environ, QT_QPA_PLATFORM=os.environ.get('QT_QPA_PLATFORM', 'offscreen'))
    for key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
        env[key] = str(folder / key.lower())
    return env


def make_video(path, frequency):
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y',
                    '-f', 'lavfi', '-i', 'testsrc=size=320x240:rate=25:duration=4',
                    '-f', 'lavfi', '-i', f'sine=frequency={frequency}:duration=4',
                    '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest', str(path)],
                   check=True)


def make_srt(path, lines):
    blocks = [f'{index + 1}\n00:00:0{index},000 --> 00:00:0{index},800\n{line}\n' for index, line in enumerate(lines)]
    path.write_text('\n'.join(blocks), encoding='utf-8')


folder = Path(tempfile.mkdtemp())
paths = {name: folder / name for name in ('a.mp4', 'b.mp4', 'a.srt', 'b.srt')}
make_video(paths['a.mp4'], 440)
make_video(paths['b.mp4'], 660)
make_srt(paths['a.srt'], ['First of A', 'Second of A', 'Third of A'])
make_srt(paths['b.srt'], ['Only B'])

header = ''.join(f'{name} = {str(paths[file])!r}\n' for name, file in
                 (('A_SRT', 'a.srt'), ('A_VIDEO', 'a.mp4'), ('B_SRT', 'b.srt'), ('B_VIDEO', 'b.mp4')))
done = subprocess.run([sys.executable, '-c', f'SRC = {SRC!r}\n' + header + CHILD],
                      env=environment(folder), capture_output=True, text=True, timeout=180)
output = done.stdout + done.stderr
line = next((line for line in output.splitlines() if line.startswith('RESULTS ')), None)
if line is None:
    print(output[-4000:])
    raise SystemExit('the child gave no results')
import json
r = json.loads(line[len('RESULTS '):])

print('project A open')
check('editor up', r['a_open'], True)
check('its subtitles', r['a_texts'], ['First of A', 'Second of A', 'Third of A'])
check('its waveform', r['a_waveform'], True)
check('its sound in the player', r['a_sound_tracks'] >= 1, True)

print('Close with unsaved changes, called off')
check("two answers: Don't save and close, Save and close", r['dialog_buttons'], True)
check('still open, still unsaved', r['cancel_kept_open'], True)

print('Close without saving')
check('start screen up', r['closed'], True)
check('no subtitles', r['closed_segments'], 0)
check('no subtitle file', r['closed_filepath'], None)
check('no video', r['closed_video'], {})
check('no speakers', r['closed_speakers'], {})
check('nothing unsaved', r['closed_unsaved'], False)
check('no sound in the player', r['closed_sound_tracks'], 0)
check('no dubs in the player', r['closed_dub_clips'], 0)
check('no waveform', r['closed_waveform'], False)
check('save and export tabs off', r['closed_tabs_enabled'], False)
check('Close button hidden', r['closed_button_shown'], False)

print('project B opened from the start screen')
check('editor up', r['b_open'], True)
check('only its subtitles', r['b_texts'], ['Only B'])
check('its video', r['b_video'], str(paths['b.mp4']))
check('its speakers only', r['b_speakers'], ['A'])
check('as much sound in the player as A had', r['b_sound_tracks'], r['a_sound_tracks'])
check('the waveform is its video\'s', r['b_waveform_of'], str(paths['b.mp4']))
check('its waveform loaded', r['b_waveform'], True)
check('save and export tabs on', r['b_tabs_enabled'], True)

print('quitting')
check('exit code', done.returncode, 0)
check('no "Destroyed while thread" abort', 'Destroyed while thread' in output, False)
check('no traceback', 'Traceback' in output, False)
if fails:
    print(output[-4000:])

print()
print('FAILED:' if fails else 'ALL PASS', fails if fails else '')
sys.exit(1 if fails else 0)
