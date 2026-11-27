"""Per-frame measurements of the edit's unmixed audio buses."""
import numpy as np

BUSES = ("score", "sfx", "location", "mix")
FEATURES = ("level", "low", "high", "onset")


def values(node):
    if isinstance(node, dict):
        if node.get("audio") in BUSES and "feature" in node:
            yield node
        for value in node.values():
            yield from values(value)
    elif isinstance(node, list):
        for item in node:
            yield from values(item)


def collect(buses, fps, sr, frames, requests):
    data = {}
    for name in {req["audio"] for req in requests}:
        samples = sum(buses.values()) if name == "mix" else buses[name]
        measure = np.zeros((frames, 3), np.float32)
        span = max(2, round(sr/fps))
        window = np.hanning(span)[:, None]
        hz = np.fft.rfftfreq(span, 1/sr)
        low, high = hz <= 150, hz >= 4000
        for i in range(frames):
            start = round(i*sr/fps)
            frame = samples[start:start+span]
            if not len(frame):
                continue
            measure[i, 0] = np.sqrt(np.mean(frame**2))
            spectrum = np.abs(np.fft.rfft(frame*window[:len(frame)], n=span, axis=0))**2
            measure[i, 1] = np.sqrt(spectrum[low].sum())
            measure[i, 2] = np.sqrt(spectrum[high].sum())
        strength = np.maximum(0, np.diff(np.r_[0, measure[:, 0]]))
        onset = (strength > max(1e-7, .13*strength.max())) & (strength >= np.r_[strength[1:], 0])
        rows = measure / np.maximum(measure.max(axis=0), 1e-9)
        data[name] = {feature: rows[:, k] for k, feature in enumerate(FEATURES[:3])}
        data[name]["onset"] = onset.astype(np.float32)
        data[name]["last_onset"] = np.maximum.accumulate(np.where(onset, np.arange(frames), -1))
    return data
