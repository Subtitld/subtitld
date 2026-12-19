"""Tracking a cue (MOTION_TRACKING_PLAN.md, M2): the `video.track` add-on task through the real AddonManager and
AddonVideoTrackProvider (the mock in addons_mock/), the trackers a manifest declares, the stretch cut at shot
changes, the frames Subtitld writes (scaled down), samples in parts, the track that comes of it, stopping and
failing.

Standalone script, like the other suites here; puts this checkout's src/ on the path itself.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'src'))
sys.path.insert(0, str(HERE / 'addons_mock'))

from PySide6.QtWidgets import QApplication  # noqa: E402
app = QApplication([])

import mock_track_addon  # noqa: E402
from subtitld.modules import keyframes, position, session, tracking, tracking_job  # noqa: E402
from subtitld.modules.addons.manager import get_manager  # noqa: E402

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def wait(condition, seconds=60):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


folder = tempfile.mkdtemp()
clip = os.path.join(folder, 'clip.mp4')
subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=size=1920x1080:rate=25:duration=3',
                '-pix_fmt', 'yuv420p', clip], check=True)

print('the stretch')
cue = {'start': 0.4, 'end': 2.0, 'text': 'Follow'}
check('the cue\'s frames, the reference inside', tracking_job.stretch(cue, 0.4, 25.0), (10, 50, 20))
check('cut at the shot changes either side', tracking_job.stretch(cue, 0.4, 25.0, cuts=[0.2, 0.6, 1.2, 1.6]),
      (15, 30, 20))
check('a cut on the reference frame starts there', tracking_job.stretch(cue, 0.4, 25.0, cuts=[0.8]), (20, 50, 20))
check('scaled to fit', tracking_job.scaled_size(1920, 1080), (1280, 720))
check('a small picture as it is', tracking_job.scaled_size(640, 360), (640, 360))
check('a tall one by its height', tracking_job.scaled_size(1080, 1920), (720, 1280))

print('trackers from add-ons')
mock_track_addon.install(session.PATH_SUBTITLD_ADDONS)
get_manager().discover()
check('declared in the manifest', [tuple(found) for found in tracking_job.available()],
      [('mock-track/steady', 'Steady', 'surface', 'fast', 'ffv1'), ('mock-track/grey', 'Grey', 'surface', 'fast', 'gray'),
       ('mock-track/colour', 'Colour', 'object', 'fast', 'rgb'),
       ('mock-track/slow', 'Slow', 'object', 'slow', 'ffv1'), ('mock-track/fail', 'Fail', 'object', 'fast', 'ffv1')])
check('not one here', tracking_job.get('nobody/nothing'), None)

session.CONFIG = {}
session.VIDEO = {'filepath': clip, 'framerate': 25.0, 'duration': 3.0}
check('no tracker', tracking_job.track(cue, 'nobody/nothing', 0.4, [0.4, 0.4, 0.2, 0.2]), 'no_tracker')

print('tracking')
cue = {'start': 0.4, 'end': 2.0, 'text': 'Follow', 'position': {'h': '0%', 'v': '10%'}}
job = tracking_job.track(cue, 'mock-track/steady', 0.4, [0.4, 0.4, 0.2, 0.2])
parts, result = [], []
job.samples.connect(lambda found: parts.append(len(found)))
job.finished.connect(lambda made, message: result.append((made, message)))
check('finished', wait(lambda: result), True)
made, message = result[0]
check('no message', message, '')
check('samples came in parts, growing', parts, [20, 40])
request = json.loads((Path(session.PATH_SUBTITLD_ADDONS) / 'mock-track' / 'last_request.json').read_text())
params = request['params']
check('asked for its frames', (params['start_frame'], params['end_frame'], params['reference_frame']), (10, 50, 20))
check('with the box and the picture', (params['box'], params['width'], params['height'], params['frames_rect']),
      ([0.4, 0.4, 0.2, 0.2], 1920, 1080, [0, 0, 1920, 1080]))
check('its tracker\'s own id', params['tracker'], 'steady')
check('the frames written, scaled down', (request['frames'], request['size']), (40, [1280, 720]))
check('a track with one sample a frame', len(made['samples']), 40)
check('counted from the cue\'s start', (made['samples'][0][0], made['samples'][-1][0]), (0.0, 1.56))
check('the reference', made['reference'], 0.4)
check('the tracker', made['tracker'], 'mock-track/steady')
check('links by default', made['links'], list(tracking.DEFAULT_LINKS))
check('the anchor: where the cue stood', made['anchor'], {'h': '0%', 'v': '10%'})
check('the lost frames say so', [round(start, 2) for start, _, _ in tracking.gaps(made)], [0.84])
check('no folder left behind', os.listdir(os.path.join(session.PATH_SUBTITLD_USER_CACHE, 'tracking_jobs')), [])
tracking.apply(cue, made, free=False)
check('keys made', keyframes.animates(cue, 'position.h'), True)
check('it moves right with the box', round(position.as_percent(position.at(cue, 0.6).h), 1), 5.0)
check('and held where it was lost', position.as_percent(position.at(cue, 1.5).h), 10.0)
check('left before it', position.as_percent(position.at(cue, 0.0).h), -10.0)

print('grey frames')
job = tracking_job.track(dict(cue), 'mock-track/grey', 0.4, [0.4, 0.4, 0.2, 0.2])
result = []
job.finished.connect(lambda made, message: result.append((made, message)))
wait(lambda: result)
request = json.loads((Path(session.PATH_SUBTITLD_ADDONS) / 'mock-track' / 'last_request.json').read_text())
check('asked for grey frames', (request['params']['frames_format'], request['params']['frames_size']),
      ('gray', [1280, 720]))
check('every frame written, a byte a pixel', request['frames'], 40)
check('the same track', len(result[0][0]['samples']), 40)
check('ffv1 by default', params['frames_format'], 'ffv1')

print('colour frames')
job = tracking_job.track(dict(cue), 'mock-track/colour', 0.4, [0.4, 0.4, 0.2, 0.2])
result = []
job.finished.connect(lambda made, message: result.append((made, message)))
wait(lambda: result)
request = json.loads((Path(session.PATH_SUBTITLD_ADDONS) / 'mock-track' / 'last_request.json').read_text())
check('asked for colour frames', (request['params']['frames_format'], request['params']['frames_size']),
      ('rgb', [1280, 720]))
check('every frame written, three bytes a pixel', request['frames'], 40)
check('the same track', len(result[0][0]['samples']), 40)

print('stopping and failing')
job = tracking_job.track(dict(cue), 'mock-track/slow', 0.4, [0.4, 0.4, 0.2, 0.2])
result = []
job.finished.connect(lambda made, message: result.append((made, message)))
wait(lambda: job.step == job.TRACKING, 30)
job.cancel()
check('stopped: nothing kept', wait(lambda: result, 10) and result[0], (None, ''))
job = tracking_job.track(dict(cue), 'mock-track/fail', 0.4, [0.4, 0.4, 0.2, 0.2])
result = []
job.finished.connect(lambda made, message: result.append((made, message)))
wait(lambda: result)
check('failed: says why', result[0][0] is None and 'asked to fail' in result[0][1], True)

get_manager().shutdown_all() if hasattr(get_manager(), 'shutdown_all') else None
print()
if fails:
    print(f'{len(fails)} FAILED: {fails}')
    sys.exit(1)
print('All passed')
