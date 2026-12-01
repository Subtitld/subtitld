"""The few signal-processing pieces Subtitld uses, in NumPy: biquad filters
(the mixer's EQ, loudness's K-weighting) and 4x oversampling (true peak).

A biquad is recursive, so it cannot be run sample by sample in NumPy at the
speed the mixer needs. Within a block it is exact all the same as a
convolution: the block convolved (by FFT) with the filter's impulse response,
plus what the state left by the previous block rings out as. The state at the
block's end follows from its last two inputs and outputs, as in scipy's
transposed direct form II, so nothing drifts from block to block.
"""
import numpy as np

# Long signals are filtered this many frames at a time.
CHUNK = 16384


def _impulse(a1, a2, n):
    """The first `n` samples of 1 / (1 + a1 z^-1 + a2 z^-2)'s impulse response."""
    h = np.zeros(n)
    if n:
        h[0] = 1.0
    if n > 1:
        h[1] = -a1
    for i in range(2, n):  # once per block length a filter meets, then cached
        h[i] = -a1 * h[i - 1] - a2 * h[i - 2]
    return h


class Biquads:
    """A cascade of biquads (rows b0, b1, b2, 1, a1, a2, as scipy's sos) over
    `channels` channels, its state carried from one block to the next."""

    def __init__(self, sos, channels):
        self.sos = np.asarray(sos, dtype=np.float64).reshape(-1, 6)
        self.state = np.zeros((len(self.sos), 2, channels))
        self._responses = {}

    def _response(self, n):
        """The FFT size for an n-frame block and, for each section, (the
        impulse response's rfft, the all-pole part's response). A shorter
        block's responses are the start of a longer one's, so they are kept
        per FFT size (a power of two), whatever the block's length."""
        size = 1 << (2 * n - 1).bit_length()
        found = self._responses.get(size)
        if found is None:
            half = size // 2  # n <= half: the convolution does not wrap
            found = []
            for b0, b1, b2, _a0, a1, a2 in self.sos:
                poles = _impulse(a1, a2, half)
                h = b0 * poles
                h[1:] += b1 * poles[:-1]
                h[2:] += b2 * poles[:-2]
                found.append((np.fft.rfft(h, size), poles))
            self._responses[size] = found
        return size, found

    def process(self, block):
        """`block` (frames, channels) filtered, as float64; the state moves on."""
        y = np.asarray(block, dtype=np.float64)
        n = len(y)
        if n < 2:
            return self._process_short(y)
        size, responses = self._response(n)
        for i, ((b0, b1, b2, _a0, a1, a2), (spectrum, poles)) in enumerate(zip(self.sos, responses)):
            x = y
            z1, z2 = self.state[i]
            y = np.fft.irfft(np.fft.rfft(x, size, axis=0) * spectrum[:, None], size, axis=0)[:n]
            y += poles[:n, None] * z1
            y[1:] += poles[:n - 1, None] * z2
            self.state[i, 0] = b1 * x[-1] - a1 * y[-1] + b2 * x[-2] - a2 * y[-2]
            self.state[i, 1] = b2 * x[-1] - a2 * y[-1]
        return y

    def _process_short(self, y):
        for i, (b0, b1, b2, _a0, a1, a2) in enumerate(self.sos):
            out = np.empty_like(y)
            for k, x in enumerate(y):
                z1, z2 = self.state[i]
                out[k] = b0 * x + z1
                self.state[i] = (b1 * x - a1 * out[k] + z2, b2 * x - a2 * out[k])
            y = out
        return y


def biquad_filter(b, a, signal):
    """`signal` (frames[, channels]) through one biquad (b, a), from silence:
    scipy's lfilter for second-order filters."""
    b = np.asarray(b, dtype=np.float64)
    a = np.asarray(a, dtype=np.float64)
    b = np.pad(b, (0, 3 - len(b))) / a[0]
    a = np.pad(a, (0, 3 - len(a))) / a[0]
    signal = np.asarray(signal)
    flat = signal.ndim == 1
    frames = signal[:, None] if flat else signal
    filters = Biquads([*b, *a], frames.shape[1])
    out = np.concatenate([filters.process(frames[i:i + CHUNK]) for i in range(0, len(frames), CHUNK)]
                         or [np.zeros((0, frames.shape[1]))])
    return out[:, 0] if flat else out


def _oversampling_filter(factor):
    """scipy resample_poly's filter: Kaiser-windowed sinc (beta 5), 10 taps a
    phase either side, cut at the original Nyquist, gain `factor`."""
    half = 10 * factor
    m = np.arange(2 * half + 1) - half
    h = np.sinc(m / factor) / factor * np.kaiser(2 * half + 1, 5.0)
    return h / h.sum() * factor, half


def oversample(signal, factor):
    """`signal` (frames, channels) at `factor` times its rate, aligned to it:
    scipy's resample_poly(signal, factor, 1, axis=0)."""
    signal = np.asarray(signal, dtype=np.float64)
    if len(signal) == 0:
        return np.zeros((0,) + signal.shape[1:])
    h, half = _oversampling_filter(factor)
    stuffed = np.zeros((len(signal) * factor,) + signal.shape[1:])
    stuffed[::factor] = signal
    size = 1 << (len(stuffed) + len(h) - 2).bit_length()
    spectrum = np.fft.rfft(h, size)
    if stuffed.ndim > 1:
        spectrum = spectrum[:, None]
    full = np.fft.irfft(np.fft.rfft(stuffed, size, axis=0) * spectrum, size, axis=0)
    return full[half:half + len(stuffed)]
