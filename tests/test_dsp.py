"""modules.dsp: biquads filtered block by block exactly as sample by sample,
from silence, and 4x oversampling that keeps the samples and finds the peak
between them. Also the EQ that runs on them.

Standalone, like the other suites here; puts this checkout's src/ on the path.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import numpy as np
from subtitld.modules import audio_effects, dsp

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got}' + ('' if ok else f'   (want {want})'))
    if not ok:
        fails.append(name)


def by_sample(sos, x):
    """The cascade, one sample at a time (transposed direct form II)."""
    y = x.astype(np.float64)
    for b0, b1, b2, _a0, a1, a2 in sos:
        out, z1, z2 = np.empty_like(y), np.zeros(y.shape[1]), np.zeros(y.shape[1])
        for k, v in enumerate(y):
            out[k] = b0 * v + z1
            z1, z2 = b1 * v - a1 * out[k] + z2, b2 * v - a2 * out[k]
        y = out
    return y


rate = 48000
rng = np.random.default_rng(0)
x = rng.normal(0, 0.3, (rate // 2, 2))
# A deep, narrow cut and a shelf at 20 Hz: poles close to the unit circle,
# responses far longer than a block.
bands = [{'type': 'lowshelf', 'freq': 20.0, 'gain': 12.0, 'q': 2.0},
         {'type': 'peak', 'freq': 60.0, 'gain': -18.0, 'q': 8.0},
         {'type': 'highshelf', 'freq': 12000.0, 'gain': -9.0, 'q': 0.707}]
sos = np.array([audio_effects._biquad_sos(b, rate) for b in bands])
want = by_sample(sos, x)

print('biquads')
for label, sizes in (('2048-frame blocks', lambda: 2048), ('blocks of 1 to 5000 frames', lambda: int(rng.integers(1, 5000)))):
    filters, out, i = dsp.Biquads(sos, 2), [], 0
    while i < len(x):
        n = sizes()
        out.append(filters.process(x[i:i + n]))
        i += n
    check(f'{label}: as sample by sample', bool(np.abs(np.concatenate(out) - want).max() < 1e-9), True)
check('biquad_filter: one filter over a whole signal, mono',
      bool(np.abs(dsp.biquad_filter(sos[0, :3], sos[0, 3:], x[:, 0]) - by_sample(sos[:1], x[:, :1])[:, 0]).max() < 1e-9), True)
check('biquad_filter: (b, a) with a[0] not 1',
      bool(np.abs(dsp.biquad_filter(sos[1, :3] * 2, sos[1, 3:] * 2, x) - by_sample(sos[1:2], x)).max() < 1e-9), True)

print('the EQ')
eq = audio_effects.EQProcessor({'bands': bands}, rate)
block = np.zeros((2048, 2), np.float32)
eq.process(block)
check('silence in, silence out (it starts from silence)', float(np.abs(block).max()), 0.0)
block = x[:2048].astype(np.float32)
eq.process(block)
check('a block, in place, as sample by sample', bool(np.abs(block - want[:2048]).max() < 1e-6), True)

print('4x oversampling')
t = np.arange(4800) / rate
# 12 kHz, four samples a cycle, an eighth of a cycle off: every sample at
# 0.71, the peak of 1 always between two of them.
sine = np.sin(2 * np.pi * 12000 * t + np.pi / 4)[:, None]
up = dsp.oversample(sine, 4)
check('four times as long', up.shape, (4800 * 4, 1))
check('the original samples kept', bool(np.abs(up[::4] - sine)[200:-200].max() < 1e-3), True)
check('the peak between the samples found', (round(float(np.abs(sine).max()), 2), round(float(np.abs(up[800:-800]).max()), 2)), (0.71, 1.0))
check('nothing in, nothing out', dsp.oversample(np.zeros((0, 2)), 4).shape, (0, 2))

print()
print('FAILED:' if fails else 'ALL PASS', fails if fails else '')
sys.exit(1 if fails else 0)
