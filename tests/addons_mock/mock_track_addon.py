"""Minimal mock `video.track` add-on (MOTION_TRACKING_PLAN.md): trackers to test the protocol with.

Trackers:
  steady  moves the box's centre 0.01 of the picture right a frame from the reference frame (left before it),
          reading every frame of `frames_path`; frames more than 10 after the reference are lost.
          Sends its samples in two parts, then all of them.
  slow    waits for a cancel.
  fail    an error.

The request it was asked with, and the frames it read (count and size), go to `last_request.json` next to its
manifest. Tests that go through discovery call `install(session.PATH_SUBTITLD_ADDONS)` first.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path

ADDON_ID = 'mock-track'
TRACKERS = [
    {'id': 'steady', 'name': 'Steady', 'kind': 'surface', 'speed': 'fast'},
    {'id': 'grey', 'name': 'Grey', 'kind': 'surface', 'speed': 'fast', 'frames': 'gray'},
    {'id': 'colour', 'name': 'Colour', 'kind': 'object', 'speed': 'fast', 'frames': 'rgb'},
    {'id': 'slow', 'name': 'Slow', 'kind': 'object', 'speed': 'slow'},
    {'id': 'fail', 'name': 'Fail', 'kind': 'weird', 'speed': 'weird'},
    {'id': 'bad/id', 'name': 'Not one'},
]
HERE = Path(__file__).resolve()


def install(addons_dir) -> Path:
    root = Path(addons_dir) / ADDON_ID
    exe = root / 'bin' / 'mock-track-addon'
    exe.parent.mkdir(parents=True, exist_ok=True)
    (root / 'manifest.json').write_text(json.dumps({
        'manifest_version': 1, 'id': ADDON_ID, 'version': '0.0.1', 'display_name': 'Mock track',
        'executable': 'bin/mock-track-addon', 'protocol': 1, 'startup_timeout_sec': 10,
        'tasks': ['video.track'], 'trackers': TRACKERS,
    }, indent=2), encoding='utf-8')
    exe.write_text('#!/bin/sh\n'
                   f'MOCK_TRACK_ROOT={shlex.quote(str(root))} exec {shlex.quote(sys.executable)} '
                   f'{shlex.quote(str(HERE))} "$@"\n', encoding='utf-8')
    exe.chmod(0o755)
    return root


_lock = threading.Lock()
_cancelled = set()


def emit(frame):
    with _lock:
        sys.stdout.write(json.dumps(frame) + '\n')
        sys.stdout.flush()


def frames_read(path, params=None):
    if params and params.get('frames_format') in ('gray', 'rgb'):
        width, height = params['frames_size']
        pixel = 3 if params['frames_format'] == 'rgb' else 1
        return os.path.getsize(path) // (width * height * pixel), width, height
    probe = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-count_frames', '-show_entries',
                            'stream=width,height,nb_read_frames', '-of', 'json', path], capture_output=True, text=True)
    stream = json.loads(probe.stdout)['streams'][0]
    return int(stream['nb_read_frames']), int(stream['width']), int(stream['height'])


def steady(req_id, params):
    count, width, height = frames_read(params['frames_path'], params)
    with open(os.path.join(os.environ['MOCK_TRACK_ROOT'], 'last_request.json'), 'w') as handle:
        json.dump({'params': params, 'frames': count, 'size': [width, height]}, handle)
    x, y, w, h = params['box']
    cx, cy = x + w / 2, y + h / 2
    reference = params['reference_frame']
    samples = []
    for frame in range(params['start_frame'], params['start_frame'] + count):
        lost = frame - reference > 10
        step = min(frame - reference, 10)
        samples.append([frame, round(cx + 0.01 * step, 6), cy, w, h, 0.0 if lost else 0.9])
    half = len(samples) // 2
    emit({'id': req_id, 'type': 'partial', 'data': {'samples': samples[:half]}})
    emit({'id': req_id, 'type': 'progress', 'value': 0.5, 'message': ''})
    emit({'id': req_id, 'type': 'partial', 'data': {'samples': samples[half:]}})
    emit({'id': req_id, 'type': 'result', 'data': {'samples': samples}})


def slow(req_id, params):
    for _ in range(2000):
        if req_id in _cancelled:
            emit({'id': req_id, 'type': 'error', 'code': 'cancelled', 'message': 'cancelled'})
            return
        time.sleep(0.01)
    emit({'id': req_id, 'type': 'error', 'code': 'failed', 'message': 'never cancelled'})


def fail(req_id, params):
    emit({'id': req_id, 'type': 'error', 'code': 'failed', 'message': 'asked to fail'})


def main():
    emit({'type': 'hello', 'protocol': 1, 'addon': ADDON_ID, 'version': '0.0.1',
          'capabilities': [{'task': 'video.track'}]})
    for line in sys.stdin:
        frame = json.loads(line)
        kind = frame.get('type')
        if kind == 'shutdown':
            return
        if kind == 'cancel':
            _cancelled.add(frame.get('target') or frame.get('id'))
            continue
        if kind == 'video.track':
            params = frame.get('params') or {}
            work = {'steady': steady, 'grey': steady, 'colour': steady, 'slow': slow}.get(params.get('tracker'), fail)
            threading.Thread(target=work, args=(frame['id'], params), daemon=True).start()


if __name__ == '__main__':
    main()
