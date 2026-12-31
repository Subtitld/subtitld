"""Minimal mock `camera.record` add-on (interface.camera_recording): a camera that films nothing.

It answers `camera.list` with two cameras, says it is live, sends a preview, and on `camera.stop` writes a
video as long as the moments it was given, a plain colour, 320x240, made with FFmpeg. The camera 'gone' fails
as an unplugged one does. What it was told goes to `last_take.json` next to its manifest.
"""

from __future__ import annotations

import base64
import json
import os
import shlex
import subprocess
import sys
import threading
from pathlib import Path

ADDON_ID = 'mock-camera'
HERE = Path(__file__).resolve()


def install(addons_dir) -> Path:
    root = Path(addons_dir) / ADDON_ID
    exe = root / 'bin' / 'mock-camera-addon'
    exe.parent.mkdir(parents=True, exist_ok=True)
    (root / 'manifest.json').write_text(json.dumps({
        'manifest_version': 1, 'id': ADDON_ID, 'version': '0.0.1', 'display_name': 'Mock camera',
        'executable': 'bin/mock-camera-addon', 'protocol': 1, 'startup_timeout_sec': 10,
        'tasks': ['camera.record', 'camera.list'],
    }, indent=2), encoding='utf-8')
    exe.write_text('#!/bin/sh\n'
                   f'MOCK_CAMERA_ROOT={shlex.quote(str(root))} exec {shlex.quote(sys.executable)} '
                   f'{shlex.quote(str(HERE))} "$@"\n', encoding='utf-8')
    exe.chmod(0o755)
    return root


_lock = threading.Lock()


def emit(frame):
    with _lock:
        sys.stdout.write(json.dumps(frame) + '\n')
        sys.stdout.flush()


def ffmpeg(*arguments):
    return subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', *arguments], check=True,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE).stdout


def main():
    takes = {}
    emit({'type': 'hello', 'protocol': 1, 'addon': ADDON_ID, 'version': '0.0.1',
          'capabilities': [{'task': 'camera.record'}, {'task': 'camera.list'}]})
    jpeg = base64.b64encode(ffmpeg('-i', 'color=red:size=64x48', '-frames:v', '1', '-f', 'mjpeg', '-')).decode()
    for line in sys.stdin:
        frame = json.loads(line)
        kind, req_id = frame.get('type'), frame.get('id')
        if kind == 'shutdown':
            return
        if kind == 'camera.list':
            emit({'id': req_id, 'type': 'result', 'data': {'cameras': [
                {'id': 'one', 'name': 'First'}, {'id': 'gone', 'name': 'Second'}]}})
        elif kind == 'camera.record':
            if frame['params']['camera'] == 'gone':
                emit({'id': req_id, 'type': 'error', 'code': 'camera_missing', 'message': 'unplugged'})
                continue
            takes[req_id] = {'params': frame['params']}
            emit({'id': req_id, 'type': 'partial', 'data': {'live': {'width': 320, 'height': 240, 'fps': 25}}})
            emit({'id': req_id, 'type': 'partial', 'data': {'preview': jpeg}})
        elif kind == 'cancel' and takes.pop(frame.get('target'), None) is not None:
            emit({'id': frame['target'], 'type': 'error', 'code': 'cancelled', 'message': 'cancelled'})
        elif kind == 'camera.begin' and req_id in takes:
            takes[req_id]['begin'] = frame['data']['at']
        elif kind == 'camera.stop' and req_id in takes:
            take = takes.pop(req_id)
            take['stop'] = frame['data']['at']
            count = max(1, round((take['stop'] - take['begin']) * 25))
            path = take['params']['output_path']
            ffmpeg('-i', 'color=blue:size=320x240:rate=25', '-frames:v', str(count), '-pix_fmt', 'yuv420p', path)
            Path(os.environ['MOCK_CAMERA_ROOT'], 'last_take.json').write_text(json.dumps(take))
            emit({'id': req_id, 'type': 'result', 'data': {
                'path': path, 'width': 320, 'height': 240, 'fps': 25, 'frames': count, 'duration': count / 25,
                'skipped': 0}})


if __name__ == '__main__':
    main()
