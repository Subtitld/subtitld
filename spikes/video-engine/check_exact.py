"""Is every frame the decoder gives the one FFmpeg gives for that time?

    python check_exact.py LIBRARY VIDEO...

The reference is the `ffmpeg` program's own output of the file, every frame
in the order shown, small (320 × 180), with ffprobe's timestamp for each.
The decoder is asked, at the same size:

- for every frame in turn, at the middle of its time;
- for 300 frames at random (each a jump);
- at a frame's very first microsecond, and the one before it;
- back one frame at a time, 40 times, from 5 places;
- as a dragged playhead asks: many places without waiting, then the last.

A frame passes when its timestamp is the reference's and its picture is
nearer the reference's for that frame than for either neighbour.
"""

import json
import random
import subprocess
import sys
import time
from fractions import Fraction

import numpy

import sv

W, H = 320, 180


def reference(path):
    probe = json.loads(subprocess.run(
        ['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
         'stream=time_base,height,color_space,color_range:frame=best_effort_timestamp', '-of', 'json', path],
        capture_output=True, check=True).stdout)
    base = Fraction(probe['streams'][0]['time_base'])
    times = sorted(int(frame['best_effort_timestamp']) for frame in probe['frames'])
    # Microseconds, rounded as av_rescale_q rounds (halves away from zero).
    times = [int(t * base * 1_000_000 + Fraction(1, 2)) for t in times]
    # The colours as the app reads them (modules.video_layers.colors_from).
    stream = probe['streams'][0]
    matrix = {'bt709': 'bt709', 'bt470bg': 'bt601', 'smpte170m': 'bt601'}.get(
        stream.get('color_space'), 'bt709' if int(stream['height']) > 576 else 'bt601')
    span = 'pc' if stream.get('color_range') in ('pc', 'jpeg') else 'tv'
    raw = subprocess.run(
        ['ffmpeg', '-v', 'error', '-i', path, '-map', '0:v:0', '-fps_mode', 'passthrough', '-vf',
         f'scale={W}:{H}:flags=bilinear:in_color_matrix={matrix}:in_range={span}:out_range=pc,format=bgra',
         '-f', 'rawvideo', '-'],
        capture_output=True, check=True).stdout
    pictures = numpy.frombuffer(raw, numpy.uint8).reshape(-1, H, W, 4)
    if len(pictures) != len(times):
        raise RuntimeError(f'{path}: ffmpeg gave {len(pictures)} frames, ffprobe {len(times)}')
    return times, pictures


def difference(a, b):
    return float(numpy.abs(a[:, :, :3].astype(numpy.int16) - b[:, :, :3].astype(numpy.int16)).mean())


class Check:
    def __init__(self, decoder, times, pictures):
        self.decoder, self.times, self.pictures = decoder, times, pictures
        self.failures = []
        self.asked = 0
        self.worst = 0.0

    def middle(self, index):
        start = self.times[index]
        end = self.times[index + 1] if index + 1 < len(self.times) else start + 2000
        return (start + end) / 2 / 1_000_000

    def expect(self, seconds, index, what):
        self.asked += 1
        image, at = self.decoder.frame_at(seconds, wait_ms=20000)
        if image is None:
            self.failures.append(f'{what}: frame {index} never came')
            return
        got = int(round(at * 1_000_000))
        if got != self.times[index]:
            near = min(range(len(self.times)), key=lambda k: abs(self.times[k] - got))
            self.failures.append(f'{what}: asked frame {index}, got frame {near} ({got} for {self.times[index]} us)')
            return
        own = difference(image, self.pictures[index])
        self.worst = max(self.worst, own)
        others = [difference(image, self.pictures[k]) for k in (index - 1, index + 1) if 0 <= k < len(self.times)]
        if others and own >= min(others):
            self.failures.append(f'{what}: frame {index} looks like a neighbour ({own:.2f} against {min(others):.2f})')


def check(lib, path):
    times, pictures = reference(path)
    count = len(times)
    decoder = sv.Decoder(lib, path, size=(W, H))
    test = Check(decoder, times, pictures)
    random.seed(7)
    began = time.perf_counter()

    for index in range(count):
        test.expect(test.middle(index), index, 'in turn')
    for index in random.sample(range(count), min(300, count)):
        test.expect(test.middle(index), index, 'jump')
    for index in random.sample(range(1, count), min(60, count - 1)):
        test.expect(times[index] / 1_000_000, index, 'first microsecond')
        test.expect((times[index] - 1) / 1_000_000, index - 1, 'microsecond before')
    for start in random.sample(range(40, count), 5):
        for index in range(start, start - 40, -1):
            test.expect(test.middle(index), index, 'step back')
    for _ in range(20):
        for index in random.sample(range(count), 30):
            decoder.frame_at(test.middle(index), wait_ms=0)
            time.sleep(0.002)
        test.expect(test.middle(index), index, 'after a scrub')
    test.expect(test.middle(0), 0, 'the first frame')
    test.expect(test.middle(count - 1), count - 1, 'the last frame')
    test.expect(times[-1] / 1_000_000 + 5, count - 1, 'past the end')

    stats = decoder.stats()
    decoder.close()
    name = path.rsplit('/', 1)[-1]
    print(f'{name}: {count} frames, {test.asked} asked, {len(test.failures)} wrong, '
          f'worst picture difference {test.worst:.2f}, {time.perf_counter() - began:.1f} s, {stats}', flush=True)
    for line in test.failures[:12]:
        print('   ', line)
    return not test.failures


if __name__ == '__main__':
    library = sv.load(sys.argv[1])
    print(library.sv_version().decode())
    results = [check(library, path) for path in sys.argv[2:]]
    sys.exit(0 if all(results) else 1)
