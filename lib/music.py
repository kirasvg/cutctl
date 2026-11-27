"""Musical maths: key detection, chord progressions, synth voices and mix effects. Numpy only."""
import math
import re

import numpy as np

SR = 48000
NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
# Krumhansl-Kessler key profiles (probe-tone ratings), major and minor.
MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


# ---------------------------------------------------------------- key detection

def chroma(x, sr, lo=55, hi=2000):
    """Energy per pitch class (12 values), from the magnitude spectrum between lo and hi Hz."""
    n = 1 << 14
    hop = n // 2
    if len(x) < n:
        x = np.pad(x, (0, n - len(x)))
    win = np.hanning(n)
    freqs = np.fft.rfftfreq(n, 1.0 / sr)
    band = (freqs > lo) & (freqs < hi)
    pc = np.round(12 * np.log2(freqs[band] / 440.0) + 9) % 12
    out = np.zeros(12)
    for s in range(0, len(x) - n + 1, hop):
        mag = np.abs(np.fft.rfft(x[s:s + n] * win))[band]
        out += np.bincount(pc.astype(int), weights=mag ** 2, minlength=12)
    return out / (out.sum() + 1e-12)


def detect_key(x, sr):
    """Best-matching key, e.g. ("E", "minor", 0.83), by correlating chroma with key profiles."""
    # The bass register usually sits on the tonic, which separates a minor key from its
    # relative major (same notes, different home note).
    c = chroma(x, sr) + 1.0 * chroma(x, sr, 40, 260)
    scores = []
    for mode, prof in (("major", MAJOR), ("minor", MINOR)):
        for r in range(12):
            scores.append((float(np.corrcoef(c, np.roll(prof, r))[0, 1]), NAMES[r], mode))
    scores.sort(reverse=True)
    best = scores[0]
    return best[1], best[2], round(best[0], 3)


def detect_key_full(x, sr):
    """Key plus a runner-up when it's nearly as likely (often the relative major/minor,
    which shares every note)."""
    c = chroma(x, sr) + 1.0 * chroma(x, sr, 40, 260)
    scores = sorted(((float(np.corrcoef(c, np.roll(p, r))[0, 1]), NAMES[r], m)
                     for m, p in (("major", MAJOR), ("minor", MINOR)) for r in range(12)), reverse=True)
    out = {"key": "%s %s" % (scores[0][1], scores[0][2]), "confidence": round(scores[0][0], 3)}
    if scores[0][0] - scores[1][0] < 0.08:
        out["or"] = "%s %s" % (scores[1][1], scores[1][2])
    return out


# ---------------------------------------------------------------- notes and chords

def parse_key(key):
    m = re.match(r"^([A-G][#b]?)\s*(major|minor|maj|min|m)?$", key.strip(), re.I)
    if not m:
        raise ValueError("key like 'E minor' or 'C major'")
    root = m.group(1).replace("b", "#") if len(m.group(1)) > 1 else m.group(1)
    flats = {"Db": "C#", "Eb": "D#", "Gb": "F#", "Ab": "G#", "Bb": "A#"}
    root = flats.get(m.group(1), root)
    mode = "minor" if (m.group(2) or "").lower() in ("minor", "min", "m") else "major"
    return NAMES.index(root), mode


SCALE = {"major": [0, 2, 4, 5, 7, 9, 11], "minor": [0, 2, 3, 5, 7, 8, 10]}
ROMAN = {"i": 0, "ii": 1, "iii": 2, "iv": 3, "v": 4, "vi": 5, "vii": 6}


def chord(key, numeral, octave=3):
    """MIDI notes of a diatonic triad: 'i', 'VI', 'v7'... in the given key."""
    root, mode = parse_key(key)
    m = re.match(r"^(b?)([ivIV]+)(7?)$", numeral)
    if not m:
        raise ValueError("roman numeral like i, IV, VI, v7")
    deg = ROMAN[m.group(2).lower()]
    sc = SCALE[mode]
    notes = []
    for k in (0, 2, 4) + ((6,) if m.group(3) else ()):
        d = deg + k
        notes.append(12 * (octave + 1) + root + sc[d % 7] + 12 * (d // 7) - (1 if m.group(1) else 0))
    return notes


def hz(midi):
    return 440.0 * 2 ** ((midi - 69) / 12.0)


# ---------------------------------------------------------------- voices

def _t(dur):
    return np.arange(int(SR * dur)) / float(SR)


def _lowpass(x, cutoff):
    a = math.exp(-2 * math.pi * cutoff / SR)
    y = np.empty_like(x)
    acc = 0.0
    for i in range(len(x)):  # one-pole; fine for short notes
        acc = (1 - a) * x[i] + a * acc
        y[i] = acc
    return y


def _lp_fft(x, cutoff):
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1.0 / SR)
    return np.fft.irfft(X / np.sqrt(1 + (f / cutoff) ** 4), len(x)).astype(np.float32)


def pad(notes, dur, seed=0, *, sample_count=None):
    """Supersaw pad: 5 detuned saws per note, low-passed, slow attack and release."""
    t = _t(dur) if sample_count is None else np.arange(sample_count) / float(SR)
    r = np.random.RandomState(seed)
    out = np.zeros(len(t), np.float32)
    for n in notes:
        for d in (-0.12, -0.05, 0, 0.05, 0.12):
            f = hz(n) * 2 ** (d / 12.0)
            ph = r.uniform(0, 1)
            out += (2 * ((t * f + ph) % 1) - 1).astype(np.float32)
    out = _lp_fft(out, 1800) / (5 * len(notes))
    env = np.minimum(1, t / 0.25) * np.minimum(1, (dur - t) / 0.35)
    return (out * np.clip(env, 0, 1) * 0.9).astype(np.float32)


def pluck(note, dur=0.6, seed=0, *, sample_count=None):
    """Karplus-Strong plucked string."""
    f = hz(note)
    n = max(2, int(SR / f))
    r = np.random.RandomState(seed + note)
    buf = r.uniform(-1, 1, n).astype(np.float32)
    out = np.zeros(int(SR * dur) if sample_count is None else sample_count, np.float32)
    for i in range(len(out)):
        out[i] = buf[i % n]
        buf[i % n] = 0.996 * 0.5 * (buf[i % n] + buf[(i + 1) % n])
    return out * 0.8


def bell(note, dur=1.2, seed=0, *, sample_count=None):
    """FM bell: inharmonic sidebands (ratio 3.5) that decay faster than the body."""
    t = _t(dur) if sample_count is None else np.arange(sample_count) / float(SR)
    f = hz(note)
    idx = 4.0 * np.exp(-t * 3)
    return (0.6 * np.sin(2 * np.pi * f * t + idx * np.sin(2 * np.pi * f * 3.5 * t)) * np.exp(-t * 2.5)).astype(np.float32)


def progression(key, numerals, beat_s, beats_per_chord, instrument="pad", seed=0):
    """Mono audio of a chord progression played once through."""
    dur = beat_s * beats_per_chord
    parts = []
    for k, num in enumerate(numerals):
        notes = chord(key, num, 3 if instrument == "pad" else 4)
        if instrument == "pad":
            seg = pad(notes, dur, seed + k)
        else:
            seg = np.zeros(int(SR * dur), np.float32)
            voice = pluck if instrument == "pluck" else bell
            steps = int(beats_per_chord * 2)
            for s in range(steps):  # arpeggio in eighth notes
                n = notes[s % len(notes)] + (12 if s % 6 >= 3 else 0)
                v = voice(n, min(dur, 1.0), seed + s)
                a = int(s * beat_s / 2 * SR)
                m = min(len(v), len(seg) - a)
                if m > 0:
                    seg[a:a + m] += v[:m] * 0.5
        parts.append(seg)
    return np.concatenate(parts) if parts else np.zeros(0, np.float32)


# ---------------------------------------------------------------- mix effects on a stereo bus

def tape_stop(bus, at_s, dur_s=0.6):
    """Playback slows to a stop over dur_s (pitch and speed fall together), then silence."""
    a = int(at_s * SR)
    n = int(dur_s * SR)
    if a >= len(bus):
        return bus
    n = min(n, len(bus) - a)
    pos = a + np.cumsum(np.linspace(1, 0, n) ** 1.5)
    pos = np.clip(pos, 0, len(bus) - 1)
    for ch in range(bus.shape[1]):
        bus[a:a + n, ch] = np.interp(pos, np.arange(len(bus)), bus[:, ch])
    bus[a + n:a + n + int(0.25 * SR)] *= 0.0
    return bus


def stutter(bus, at_s, slice_s=0.125, repeats=4):
    """Repeat a short slice of the bus several times from at_s (a DJ-style stutter)."""
    a = int(at_s * SR)
    n = int(slice_s * SR)
    if a + n >= len(bus):
        return bus
    piece = bus[a:a + n].copy()
    fade = min(64, n // 4)
    piece[:fade] *= np.linspace(0, 1, fade)[:, None]
    piece[-fade:] *= np.linspace(1, 0, fade)[:, None]
    for k in range(1, repeats):
        s = a + k * n
        if s + n > len(bus):
            break
        bus[s:s + n] = piece
    return bus


def pump(bus, kick_times, depth_db=-8.0, release_s=0.18):
    """Sidechain-style ducking: the bus dips on every kick and swells back."""
    gain = np.ones(len(bus), np.float32)
    rel = int(release_s * SR)
    curve = (1 - (1 - 10 ** (depth_db / 20.0)) * np.exp(-np.arange(rel) / (rel / 4.0))).astype(np.float32)
    for t in kick_times:
        a = int(t * SR)
        m = min(rel, len(bus) - a)
        if m > 0:
            gain[a:a + m] = np.minimum(gain[a:a + m], curve[:m])
    return bus * gain[:, None]


def swell(dur=0.8, seed=0):
    """Reverse-reverb style swell: a decaying noise tail played backwards, ending on the hit."""
    t = _t(dur)
    r = np.random.RandomState(seed + 99)
    tail = _lp_fft(r.uniform(-1, 1, len(t)).astype(np.float32), 3500) * np.exp(-t * 5)
    return (tail[::-1] * 0.9).astype(np.float32)
