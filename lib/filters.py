"""Short overlapping FFT windows for score filter moves."""
import numpy as np

from .ease import EASE


def _response(spec, progress, freq):
    f0, f1 = spec["from_hz"], spec["to_hz"]
    hz = f0 * (f1 / f0) ** EASE[spec.get("ease", "linear")](progress)
    exponent = np.clip(4 * spec.get("q", .7) * np.log(np.maximum(freq, 1e-30) / hz), -80, 80)
    response = 1 / np.sqrt(1 + np.exp(exponent))
    if spec.get("mode", "lowpass") == "highpass":
        response = np.sqrt(1 - response ** 2)
    return response


def sweep(bus, at, spec, sr):
    """One filter move: cutoff glides from from_hz to to_hz over dur_s, starting at `at` seconds."""
    sweeps(bus, [(at, spec)], sr)


def sweeps(bus, moves, sr):
    """Apply every filter move as one cutoff timeline.

    Moves that touch or overlap are processed in a single pass, so a hold followed by a
    sweep joins without a gap. The unfiltered sound returns only where no move is active,
    with a short crossfade so entering or leaving a filtered range doesn't click.
    """
    spans = []
    for at, spec in moves:
        start = round(at * sr)
        duration = round(spec.get("dur_s", 1) * sr)
        a, b = max(0, start), min(len(bus), start + duration)
        if b > a and duration > 0:
            spans.append((a, b, start, duration, spec))
    spans.sort(key=lambda s: s[0])
    segments = []
    for span in spans:
        if segments and span[0] <= segments[-1][1]:
            segments[-1][1] = max(segments[-1][1], span[1])
            segments[-1][2].append(span)
        else:
            segments.append([span[0], span[1], [span]])
    for a, b, members in segments:
        _segment(bus, a, b, members, sr)


def _segment(bus, a, b, members, sr):
    size = 2048
    hop = size // 4
    window = np.sqrt(np.hanning(size))
    freq = np.fft.rfftfreq(size, 1 / sr)
    out = np.zeros((b - a, bus.shape[1]), dtype=np.float64)
    weights = np.zeros(b - a)
    for i in range(a - size + hop, b, hop):
        # Keep window centres inside the segment so its edges use the edge cutoff.
        centre = min(max(i + size / 2, a), b - 1)
        # Every point of a merged segment lies inside at least one move; overlapping moves multiply.
        response = np.ones_like(freq)
        for lo_, hi_, start, duration, spec in members:
            if lo_ <= centre < hi_:
                response = response * _response(spec, (centre - start) / duration, freq)
        data = np.zeros((size, bus.shape[1]))
        lo, hi = max(0, i), min(len(bus), i + size)
        data[lo - i:hi - i] = bus[lo:hi]
        block = np.fft.irfft(np.fft.rfft(data * window[:, None], axis=0) * response[:, None], n=size, axis=0)
        lo, hi = max(a, i), min(b, i + size)
        w = window[lo - i:hi - i]
        out[lo - a:hi - a] += block[lo - i:hi - i] * w[:, None]
        weights[lo - a:hi - a] += w * w
    processed = out / np.maximum(weights[:, None], 1e-9)
    # Avoid a click when entering or leaving a filtered range.
    fade = min(round(.012 * sr), (b - a) // 2)
    if fade:
        ramp = np.linspace(0, 1, fade)[:, None]
        processed[:fade] = bus[a:a + fade] * (1 - ramp) + processed[:fade] * ramp
        processed[-fade:] = bus[b - fade:b] * ramp + processed[-fade:] * (1 - ramp)
    bus[a:b] = processed
