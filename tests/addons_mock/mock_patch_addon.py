"""Minimal mock `video.patch` add-on (VIDEO_LAYERS_PLAN.md): video layer effects to test the protocol with.

Effects:
  invert  the layer's region (or the whole picture) with its colours turned over, read from `frames_path`:
          two inverts stacked give the picture back, which shows the layer below was laid over the frames.
          Settings: `every` (a patch every n frames), `slow` (waits for a cancel), `fail` (an error),
          `outside` (a patch outside the picture), `escape` (a file outside output_dir).
  listen  needs sound: one white patch on the first frame when an audio_path came, none without.
  erase   works on a selection ("selection": true): its frames_rect, the selection white in mask_path,
          painted magenta where the selection is and clear elsewhere; the params it was asked with are kept
          in patches.json.
  steady  as invert, told in `partial`s as each frame is finished: `pace` ms a frame; `recant` gives the
          first frame no patch in patches.json after all; `stray` says it wrote a file it did not.
  bright  makes a mask ("makes": "mask"): opaque where the region's picture is at least `threshold` bright,
          clear elsewhere.

Tests that go through discovery call `install(session.PATH_SUBTITLD_ADDONS)` first.
"""

from __future__ import annotations

import json
import os
import shlex
import struct
import subprocess
import sys
import threading
import time
import zlib
from pathlib import Path

ADDON_ID = 'mock-patch'
EFFECTS = [
    {'id': 'invert', 'name': 'Invert', 'needs_region': True, 'settings': [
        {'key': 'every', 'label': 'Every', 'type': 'int', 'default': 1, 'min': 1, 'max': 10},
        {'key': 'slow', 'label': 'Slow', 'type': 'bool', 'default': False},
        {'key': 'fail', 'label': 'Fail', 'type': 'bool', 'default': False},
        {'key': 'outside', 'label': 'Outside', 'type': 'bool', 'default': False},
        {'key': 'escape', 'label': 'Escape', 'type': 'bool', 'default': False}]},
    {'id': 'listen', 'name': 'Listen', 'needs_region': False, 'needs_audio': True, 'settings': []},
    {'id': 'erase', 'name': 'Erase', 'needs_region': True, 'selection': True, 'settings': []},
    {'id': 'steady', 'name': 'Steady', 'needs_region': True, 'settings': [
        {'key': 'pace', 'label': 'Pace', 'type': 'int', 'default': 0, 'min': 0, 'max': 1000},
        {'key': 'recant', 'label': 'Recant', 'type': 'bool', 'default': False},
        {'key': 'stray', 'label': 'Stray', 'type': 'bool', 'default': False}]},
    {'id': 'bright', 'name': 'Bright parts', 'needs_region': True, 'makes': 'mask', 'settings': [
        {'key': 'threshold', 'label': 'Threshold', 'type': 'int', 'default': 128, 'min': 0, 'max': 255}]},
]


def install(addons_dir) -> Path:
    root = Path(addons_dir) / ADDON_ID
    exe = root / 'bin' / 'mock-patch-addon'
    exe.parent.mkdir(parents=True, exist_ok=True)
    (root / 'manifest.json').write_text(json.dumps({
        'manifest_version': 1, 'id': ADDON_ID, 'version': '0.0.1', 'display_name': 'Mock patch',
        'executable': 'bin/mock-patch-addon', 'protocol': 1, 'startup_timeout_sec': 10,
        'tasks': ['video.patch'], 'effects': EFFECTS,
    }, indent=2), encoding='utf-8')
    exe.write_text('#!/bin/sh\n'
                   f'exec {shlex.quote(sys.executable)} {shlex.quote(os.path.abspath(__file__))} "$@"\n',
                   encoding='utf-8')
    exe.chmod(0o755)
    return root


_lock = threading.Lock()
_cancelled = set()


def emit(frame):
    with _lock:
        sys.stdout.write(json.dumps(frame) + '\n')
        sys.stdout.flush()


def png(width, height, rows):
    """An RGBA PNG of `rows` (bytes of width*4 each)."""
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
    raw = b''.join(b'\0' + row for row in rows)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 6, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw, 1)) + chunk(b'IEND', b''))


def invert(req_id, params):
    options = params.get('options') or {}
    if options.get('fail'):
        emit({'id': req_id, 'type': 'error', 'code': 'failed', 'message': 'asked to fail'})
        return
    fx, fy, fw, fh = params['frames_rect']
    rx, ry, rw, rh = params.get('region') or [fx, fy, fw, fh]
    first, end = params['start_frame'], params['end_frame']
    out = params['output_dir']
    decoder = subprocess.Popen(['ffmpeg', '-v', 'error', '-nostdin', '-i', params['frames_path'], '-f', 'rawvideo',
                                '-pix_fmt', 'rgba', '-'], stdout=subprocess.PIPE)
    patches = []
    every = int(options.get('every') or 1)
    for index in range(end - first):
        if options.get('slow'):
            for _ in range(400):
                if req_id in _cancelled:
                    break
                time.sleep(0.01)
        if req_id in _cancelled:
            decoder.kill()
            emit({'id': req_id, 'type': 'error', 'code': 'cancelled', 'message': 'cancelled'})
            return
        data = decoder.stdout.read(fw * fh * 4)
        if len(data) < fw * fh * 4:
            break
        if index % every:
            continue
        rows = []
        for y in range(ry - fy, ry - fy + rh):
            row = bytearray(data[(y * fw + rx - fx) * 4:(y * fw + rx - fx + rw) * 4])
            for i in range(0, len(row), 4):
                row[i], row[i + 1], row[i + 2], row[i + 3] = 255 - row[i], 255 - row[i + 1], 255 - row[i + 2], 255
            rows.append(bytes(row))
        name = f'{first + index}.png'
        with open(os.path.join(out, name), 'wb') as handle:
            handle.write(png(rw, rh, rows))
        x = params['width'] - 4 if options.get('outside') else rx
        patches.append({'frame': first + index, 'x': x, 'y': ry, 'w': rw, 'h': rh,
                        'file': '../escape.png' if options.get('escape') else name})
        emit({'id': req_id, 'type': 'progress', 'value': (index + 1) / (end - first), 'message': ''})
        if params['effect'] == 'steady':
            told = dict(patches[-1], file='nowhere.png') if options.get('stray') else patches[-1]
            emit({'id': req_id, 'type': 'partial', 'data': {'patches': [told], 'through': first + index + 1}})
            time.sleep(int(options.get('pace') or 0) / 1000 if end - first > 1 else 0)
    decoder.stdout.close()
    decoder.wait()
    if options.get('recant'):
        patches = patches[1:]
    manifest = os.path.join(out, 'patches.json')
    with open(manifest, 'w') as handle:
        json.dump({'patches': patches}, handle)
    emit({'id': req_id, 'type': 'result', 'data': {'manifest': manifest}})


def bright(req_id, params):
    fx, fy, fw, fh = params['frames_rect']
    rx, ry, rw, rh = params.get('region') or [fx, fy, fw, fh]
    threshold = int((params.get('options') or {}).get('threshold', 128))
    first, end = params['start_frame'], params['end_frame']
    out = params['output_dir']
    decoder = subprocess.Popen(['ffmpeg', '-v', 'error', '-nostdin', '-i', params['frames_path'], '-f', 'rawvideo',
                                '-pix_fmt', 'rgba', '-'], stdout=subprocess.PIPE)
    patches = []
    for index in range(end - first):
        data = decoder.stdout.read(fw * fh * 4)
        if len(data) < fw * fh * 4:
            break
        rows = []
        for y in range(ry - fy, ry - fy + rh):
            row = bytearray()
            for x in range(rx - fx, rx - fx + rw):
                r, g, b = data[(y * fw + x) * 4:(y * fw + x) * 4 + 3]
                row += b'\xff\xff\xff' + (b'\xff' if (r + g + b) / 3 >= threshold else b'\x00')
            rows.append(bytes(row))
        name = f'{first + index}.png'
        with open(os.path.join(out, name), 'wb') as handle:
            handle.write(png(rw, rh, rows))
        patches.append({'frame': first + index, 'x': rx, 'y': ry, 'w': rw, 'h': rh, 'file': name})
    decoder.stdout.close()
    decoder.wait()
    manifest = os.path.join(out, 'patches.json')
    with open(manifest, 'w') as handle:
        json.dump({'patches': patches}, handle)
    emit({'id': req_id, 'type': 'result', 'data': {'manifest': manifest}})


def erase(req_id, params):
    fx, fy, fw, fh = params['frames_rect']
    first, end = params['start_frame'], params['end_frame']
    out = params['output_dir']
    masks = subprocess.Popen(['ffmpeg', '-v', 'error', '-nostdin', '-i', params['mask_path'], '-f', 'rawvideo',
                              '-pix_fmt', 'gray', '-'], stdout=subprocess.PIPE)
    patches = []
    for index in range(end - first):
        data = masks.stdout.read(fw * fh)
        if len(data) < fw * fh:
            break
        rows = []
        for y in range(fh):
            row = bytearray()
            for value in data[y * fw:(y + 1) * fw]:
                row += b'\xff\x00\xff' + bytes([255 if value >= 128 else 0])
            rows.append(bytes(row))
        name = f'{first + index}.png'
        with open(os.path.join(out, name), 'wb') as handle:
            handle.write(png(fw, fh, rows))
        patches.append({'frame': first + index, 'x': fx, 'y': fy, 'w': fw, 'h': fh, 'file': name})
    masks.stdout.close()
    masks.wait()
    manifest = os.path.join(out, 'patches.json')
    with open(manifest, 'w') as handle:
        json.dump({'patches': patches, 'params': params}, handle)
    emit({'id': req_id, 'type': 'result', 'data': {'manifest': manifest}})


def listen(req_id, params):
    out = params['output_dir']
    patches = []
    if params.get('audio_path') and os.path.getsize(params['audio_path']) > 44:
        with open(os.path.join(out, 'heard.png'), 'wb') as handle:
            handle.write(png(4, 4, [b'\xff' * 16] * 4))
        patches.append({'frame': params['start_frame'], 'x': 0, 'y': 0, 'w': 4, 'h': 4, 'file': 'heard.png'})
    manifest = os.path.join(out, 'patches.json')
    with open(manifest, 'w') as handle:
        json.dump({'patches': patches, 'params': params}, handle)
    emit({'id': req_id, 'type': 'result', 'data': {'manifest': manifest}})


def main():
    emit({'type': 'hello', 'protocol': 1, 'addon': ADDON_ID, 'version': '0.0.1',
          'capabilities': [{'task': 'video.patch'}]})
    for line in sys.stdin:
        frame = json.loads(line)
        kind = frame.get('type')
        if kind == 'shutdown':
            return
        if kind == 'cancel':
            _cancelled.add(frame.get('target') or frame.get('id'))
            continue
        if kind == 'video.patch':
            params = frame.get('params') or {}
            work = {'invert': invert, 'steady': invert, 'bright': bright, 'erase': erase}.get(params.get('effect'), listen)
            threading.Thread(target=work, args=(frame['id'], params), daemon=True).start()


if __name__ == '__main__':
    main()
