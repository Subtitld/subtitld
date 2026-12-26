"""How fast the decoder prototype is (VIDEO_ENGINE_PLAN.md, M0).

    python bench.py LIBRARY VIDEOS_FOLDER OUT.json [THREADS]

- as fast as it goes: frames a second decoded and converted, in turn;
- played: each frame asked for when it is due, without waiting; how many
  were not ready;
- jumps: the wait for an exact frame at a random place;
- steps: one frame back (inside what is kept, and past it), one forward;
- the copy of a frame that is ready, and laying a picture over one.
"""

import json
import random
import statistics
import sys
import time

import numpy

import sv


def spread(values):
    values = sorted(values)
    return {'median': round(statistics.median(values), 2),
            'p95': round(values[min(len(values) - 1, int(len(values) * 0.95))], 2),
            'max': round(values[-1], 2)}


def flat_out(lib, path, size, threads, seconds=6.0):
    decoder = sv.Decoder(lib, path, size=size, threads=threads)
    decoder.frame_at(0.0)
    began, index = time.perf_counter(), 0
    last = int(decoder.info.duration_us / 1e6 * decoder.rate) - 2
    while time.perf_counter() - began < seconds and index < last:
        index += 1
        decoder.frame_at((index + 0.5) / decoder.rate)
    took = time.perf_counter() - began
    rate = decoder.rate
    decoder.close()
    return {'fps': round(index / took, 1), 'times_real': round(index / took / rate, 2)}


def played(lib, path, size, threads, seconds=10.0):
    """Each frame asked for at its time, as a presenter would; never waiting."""
    decoder = sv.Decoder(lib, path, size=size, threads=threads)
    start_at = 2.0
    decoder.frame_at(start_at)
    time.sleep(0.3)                     # what is ahead gets decoded, as before a play
    count = int(seconds * decoder.rate)
    first = int(start_at * decoder.rate)
    began = time.perf_counter()
    missed = 0
    for k in range(count):
        due = began + k / decoder.rate
        delay = due - time.perf_counter()
        if delay > 0:
            time.sleep(delay)
        image, _at = decoder.frame_at((first + k + 0.5) / decoder.rate, wait_ms=0)
        if image is None:
            missed += 1
    decoder.close()
    return {'frames': count, 'not_ready': missed}


def jumps(lib, path, size, threads, count=60):
    decoder = sv.Decoder(lib, path, size=size, threads=threads)
    duration = decoder.info.duration_us / 1e6
    random.seed(11)
    waits = []
    for _ in range(count):
        at = random.uniform(0.5, duration - 0.5)
        began = time.perf_counter()
        decoder.frame_at(at)
        waits.append((time.perf_counter() - began) * 1000)
        time.sleep(0.05)
    decoder.close()
    return spread(waits)


def steps(lib, path, size, threads):
    decoder = sv.Decoder(lib, path, size=size, threads=threads)
    duration = decoder.info.duration_us / 1e6
    rate = decoder.rate
    random.seed(5)
    kept, past, forward, ready = [], [], [], []
    for _ in range(12):
        frame = int(random.uniform(2.0, duration - 2.0) * rate)
        decoder.frame_at((frame + 0.5) / rate)
        time.sleep(0.15)
        for k in range(1, 20):
            began = time.perf_counter()
            decoder.frame_at((frame - k + 0.5) / rate)
            (kept if k <= 8 else past).append((time.perf_counter() - began) * 1000)
        frame -= 19
        time.sleep(0.15)
        for k in range(1, 6):
            began = time.perf_counter()
            decoder.frame_at((frame + k + 0.5) / rate)
            forward.append((time.perf_counter() - began) * 1000)
        for _ in range(20):
            began = time.perf_counter()
            decoder.frame_at((frame + 5.5) / rate)
            ready.append((time.perf_counter() - began) * 1000)
    decoder.close()
    return {'back_kept_ms': spread(kept), 'back_past_ms': spread(past), 'forward_ms': spread(forward),
            'ready_copy_ms': spread(ready)}


def blend(lib):
    out = {}
    for name, (w, h) in (('quarter', (640, 360)), ('whole', (1280, 720))):
        under = numpy.full((720, 1280, 4), 200, numpy.uint8)
        over = numpy.random.default_rng(1).integers(0, 120, (h, w, 4), dtype=numpy.uint8)
        over[:, :, 3] = 128
        took = []
        for _ in range(200):
            began = time.perf_counter()
            lib.sv_blend(under.ctypes.data, 1280, 720, under.strides[0], over.ctypes.data, w, h, over.strides[0], 40, 30)
            took.append((time.perf_counter() - began) * 1000)
        out[name] = spread(took)
    return out


def main():
    lib = sv.load(sys.argv[1])
    folder = sys.argv[2].rstrip('/')
    threads = int(sys.argv[4]) if len(sys.argv) > 4 else 0
    results = {'library': lib.sv_version().decode(), 'threads': threads}
    files = {'1080p25': 'long.mp4', '1080p60': 'p60.mp4', '2160p30': 'uhd.mp4', 'hevc 1080p30': 'hevc_b.mkv'}
    for name, file in files.items():
        path = f'{folder}/{file}'
        for size in ((1280, 720), (1920, 1080)):
            label = f'{name} at {size[1]}'
            results[f'flat out, {label}'] = flat_out(lib, path, size, threads)
            results[f'played, {label}'] = played(lib, path, size, threads)
            print(label, results[f'flat out, {label}'], results[f'played, {label}'], flush=True)
    for name in ('1080p25', '2160p30', 'hevc 1080p30'):
        results[f'jumps, {name}'] = jumps(lib, f'{folder}/{files[name]}', (1280, 720), threads)
        print('jumps', name, results[f'jumps, {name}'], flush=True)
        results[f'steps, {name}'] = steps(lib, f'{folder}/{files[name]}', (1280, 720), threads)
        print('steps', name, results[f'steps, {name}'], flush=True)
    results['blend_ms'] = blend(lib)
    print('blend', results['blend_ms'], flush=True)
    with open(sys.argv[3], 'w') as out:
        json.dump(results, out, indent=1)


if __name__ == '__main__':
    main()
