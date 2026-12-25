"""Make speech sit at one level: hum out, clips matched to each other, quiet words brought up.

  "audio": {"dialogue": true}
  "audio": {"dialogue": {"hum": "auto", "match": true, "level": 0.6}}

It works on each piece of original sound (`keep_audio` shots and `clips`) before they are mixed, because a
different microphone or distance is a different problem in each piece. Everything is measured, and the render
report says what was done to which clip. Pieces with no voice-like movement (room tone, music, a steady engine)
are left alone. Runs on numpy: no model, no download.
"""
import math

import numpy as np

SR = 48000
KEYS = {"hum", "match", "level"}
HOP = SR // 50           # 20 ms steps
MAX_MATCH = 14.          # dB either way when bringing clips together
MAX_RIDE = 9.            # dB either way inside a clip


def normal(spec):
    if not spec:
        return None
    spec = {} if spec is True else spec
    return {"hum": spec.get("hum", "auto"), "match": spec.get("match", True), "level": float(spec.get("level", .6))}


def problem(spec):
    if spec is True or spec is False:
        return None
    if not isinstance(spec, dict) or set(spec) - KEYS:
        return "audio.dialogue is true, or takes " + ", ".join(sorted(KEYS))
    if spec.get("hum", "auto") not in ("auto", False, 50, 60) or spec.get("hum") is True:
        return 'audio.dialogue hum is "auto", 50, 60 or false'
    if type(spec.get("match", True)) is not bool:
        return "audio.dialogue match is true or false"
    v = spec.get("level", .6)
    if type(v) not in (int, float) or not 0 <= v <= 1:
        return "audio.dialogue level is 0 (leave the performance alone) to 1 (very even)"
    return None


def _db(p):
    return 10 * np.log10(np.maximum(p, 1e-12))


def _speech_band(mono):
    """Rough 150 Hz to 6 kHz, so rumble and hiss don't count as loudness."""
    n = len(mono)
    f = np.fft.rfftfreq(n, 1. / SR)
    w = (1 / (1 + (150 / np.maximum(f, 1)) ** 4)) * (1 / (1 + (f / 6000) ** 4))
    return np.fft.irfft(np.fft.rfft(mono) * w, n).astype(np.float32)


def _levels(mono):
    """Loudness every 20 ms over 60 ms, in dB."""
    p = _speech_band(mono) ** 2
    k = max(1, len(p) // HOP)
    p = p[:k * HOP].reshape(k, -1).mean(1) if len(p) >= HOP else np.array([p.mean() if len(p) else 0.])
    return _db(np.convolve(np.pad(p, 1, "edge"), np.ones(3) / 3, "valid"))


def measure(x):
    """{"voice": dB of the spoken parts, "floor": dB between words, "spoken": which 20 ms steps}, or None
    when the sound doesn't come and go the way a voice does."""
    if len(x) < SR // 4:
        return None
    lv = _levels(x.mean(1) if x.ndim > 1 else x)
    floor, top = np.percentile(lv, 10), np.percentile(lv, 95)
    if top < -62 or top - floor < 9:
        return None
    spoken = lv > max(top - 22, floor + 5)
    if spoken.sum() < 8:
        return None
    return {"voice": float(_db(np.mean(10 ** (lv[spoken] / 10)))), "floor": float(floor), "spoken": spoken, "levels": lv}


def find_hum(x):
    """50 or 60 when mains hum stands out, with the harmonics that carry it; None otherwise."""
    mono = (x.mean(1) if x.ndim > 1 else x).astype(np.float64)
    n = len(mono)
    if n < 2 * SR:
        return None
    # A voice slides in pitch, so its energy smears across several hertz and comes and goes. Mains hum is a line
    # less than a hertz wide that is there in every stretch: ask for that in most of the 2-second stretches.
    seg = 2 * SR
    window = np.blackman(seg)
    starts = np.unique(np.linspace(0, n - seg, min(24, 1 + (n - seg) // (SR // 2))).astype(int))
    spectra = [np.abs(np.fft.rfft(mono[a:a + seg] * window)) ** 2 for a in starts]
    df = SR / float(seg)
    best = None
    for base in (50, 60):
        hot = []
        for h in range(1, 17):
            k = int(round(base * h / df))
            near = [s[k - 2:k + 3].max() for s in spectra]
            side = [max(s[k - 14:k - 5].max(), s[k + 6:k + 15].max()) for s in spectra]
            rise = float(np.percentile(10 * np.log10(np.maximum(near, 1e-12) / np.maximum(side, 1e-12)), 20))
            if rise > 6:
                hot.append((h, rise))
        score = sum(r for _, r in hot)
        # One lone line can be a note in the room; hum brings harmonics, low ones first.
        if len(hot) >= 2 and hot[0][0] <= 3 and (best is None or score > best[2]):
            best = base, [h for h, _ in hot], score
    return None if best is None else {"hz": best[0], "harmonics": list(range(1, max(9, best[1][-1] + 1)))}


def remove_hum(x, hz, harmonics=None):
    """Narrow, zero-phase cuts at the hum and its harmonics; the voice between them is untouched."""
    n = len(x)
    pad = min(n, SR // 2)
    wide = np.pad(x, ((pad, pad), (0, 0)), "reflect") if pad > 1 and n > pad else x
    m = len(wide)
    f = np.fft.rfftfreq(m, 1. / SR)
    keep = np.ones(len(f))
    for h in harmonics or range(1, 13):
        keep *= 1 - np.exp(-.5 * ((f - hz * h) / (.9 + .1 * h)) ** 2)
    out = np.fft.irfft(np.fft.rfft(wide, axis=0) * keep[:, None], m, axis=0)
    return out[pad:pad + n].astype(np.float32) if m > n else out.astype(np.float32)


def _ride(x, m, amount):
    """Bring quiet words up and shouts down, slowly, holding still in the gaps so the room doesn't breathe."""
    lv, spoken = m["levels"], m["spoken"]
    k = 25                                   # words are judged over about half a second each side
    power = np.where(spoken, 10 ** (lv / 10), 0)
    kernel = np.hanning(2 * k + 1)
    total = np.convolve(power, kernel, "same")[:len(lv)] if len(lv) >= len(kernel) else np.full(len(lv), power.sum())
    count = np.convolve(spoken.astype(float), kernel, "same")[:len(lv)] if len(lv) >= len(kernel) \
        else np.full(len(lv), float(spoken.sum()))
    known = count > .5
    gain = np.zeros(len(lv))
    gain[known] = np.clip((m["voice"] - _db(total[known] / count[known])) * amount, -MAX_RIDE, MAX_RIDE)
    if known.any():
        gain = np.interp(np.arange(len(lv)), np.flatnonzero(known), gain[known])
    smooth = np.hanning(17)
    gain = np.convolve(np.pad(gain, 8, "edge"), smooth / smooth.sum(), "valid")
    at = (np.arange(len(gain)) + .5) * HOP
    return x * (10 ** (np.interp(np.arange(len(x)), at, gain) / 20)).astype(np.float32)[:, None], \
        float(np.abs(gain[spoken[:len(gain)]]).max())


def treat(pieces, spec):
    """pieces: [{"name", "audio": stereo float32, "gain_db"}]. Changes `audio` in place and returns a report."""
    spec = normal(spec)
    report = []
    for p in pieces:
        row = {"clip": p["name"]}
        hum = find_hum(p["audio"]) if spec["hum"] == "auto" else \
            {"hz": spec["hum"], "harmonics": None} if spec["hum"] else None
        if hum:
            p["audio"] = remove_hum(p["audio"], hum["hz"], hum["harmonics"])
            row["hum_removed_hz"] = hum["hz"]
        m = measure(p["audio"])
        if m is None:
            row["voice"] = "none found: level left alone"
        else:
            if spec["level"]:
                p["audio"], row["largest_ride_db"] = _ride(p["audio"], m, spec["level"])
                row["largest_ride_db"] = round(row["largest_ride_db"], 1)
                m = measure(p["audio"]) or m
            row["voice_db"] = round(m["voice"] + p.get("gain_db", 0), 1)
            p["_voice"] = m["voice"]
        report.append(row)
    voices = [p["_voice"] for p in pieces if "_voice" in p]
    if spec["match"] and len(voices) > 1:
        # Meet in the middle: the median clip stays put and the others come to it. gain_db stays the person's.
        target = float(np.median(voices))
        for p, row in zip(pieces, report):
            if "_voice" in p:
                change = float(np.clip(target - p["_voice"], -MAX_MATCH, MAX_MATCH))
                p["audio"] = p["audio"] * np.float32(10 ** (change / 20))
                row["matched_db"] = round(change, 1)
                row["voice_db"] = round(row["voice_db"] + change, 1)
    for p in pieces:
        p.pop("_voice", None)
    return report
