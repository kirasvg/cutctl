"""Synthesised sound effects, a beat-locked drum and bass bed, and the mix. Numpy only."""
import os
import subprocess
import wave

import numpy as np

from . import media

SR = 48000
SFX = {}
SFX_INFO = {}   # name -> {"group", "about", "peak", "dur_s"} (filled in by sfxlib)
NOTES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
PATTERNS = {  # 16 steps per bar: kick, snare, hat
    "four":  ("x...x...x...x...", "....x.......x...", "..x...x...x...x."),
    "drive": ("x...x..xx...x.x.", "....x.......x...", "x.x.x.x.x.x.x.xx"),
    "half":  ("x.........x.....", "........x.......", "x.x.x.x.x.xxx.x."),
    "build": ("x.x.x.x.xxxxxxxx", "x.x.x.x.xxxxxxxx", "................"),
}


def sfx(name):
    def reg(f):
        SFX[name] = f
        return f
    return reg


def _t(dur):
    return np.arange(int(SR * dur)) / float(SR)


def _noise(n, seed):
    return np.random.RandomState(seed).uniform(-1, 1, n).astype(np.float32)


def _band(x, lo=None, hi=None):
    """Zero-phase band limit via FFT (fine for short one-shots)."""
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1.0 / SR)
    g = np.ones(len(f))
    if lo:
        g *= 1 / (1 + (lo / np.maximum(f, 1e-3)) ** 4)
    if hi:
        g *= 1 / (1 + (f / hi) ** 4)
    return np.fft.irfft(X * g, len(x)).astype(np.float32)


def _sweep(f0, f1, t, k):
    """Sine whose pitch falls (or rises) exponentially from f0 to f1 at rate k."""
    freq = f1 + (f0 - f1) * np.exp(-t * k)
    return np.sin(2 * np.pi * np.cumsum(freq) / SR)


def note_hz(name):
    n = NOTES[name[0].upper()] + (1 if "#" in name else -1 if "b" in name[1:] else 0)
    return 440.0 * 2 ** ((n - 9) / 12.0 + int(name[-1]) - 4)


@sfx("kick")
def kick(seed=0, **k):
    t = _t(0.32)
    return (_sweep(160, 46, t, 38) * np.exp(-t * 11) + 0.25 * _noise(len(t), seed) * np.exp(-t * 400)).astype(np.float32)


@sfx("snare")
def snare(seed=0, **k):
    t = _t(0.2)
    return (0.75 * _band(_noise(len(t), seed + 1), 900, 9000) * np.exp(-t * 26)
            + 0.5 * _sweep(240, 170, t, 50) * np.exp(-t * 34)).astype(np.float32)


@sfx("hat")
def hat(seed=0, **k):
    t = _t(0.06)
    return (0.5 * _band(_noise(len(t), seed + 2), 6500) * np.exp(-t * 85)).astype(np.float32)


@sfx("impact")
def impact(seed=0, dur_s=1.4, **k):
    t = _t(dur_s)
    end = k.get("root_hz") or 34.0  # tuned: lands on the key's root, an octave or two down
    body = np.tanh(2.2 * _sweep(end * 2.8, end, t, 9) * np.exp(-t * 3.2))
    crack = _band(_noise(len(t), seed + 3), 60, 2500) * np.exp(-t * 18)
    return (0.85 * body + 0.55 * crack).astype(np.float32)


@sfx("whoosh")
def whoosh(seed=0, dur_s=0.45, **k):
    """Peaks 70% of the way through, so place it to peak on the cut (see mix)."""
    t = _t(dur_s)
    env = np.exp(-0.5 * ((t - 0.7 * dur_s) / (0.17 * dur_s)) ** 2)
    n = _noise(len(t), seed + 4)
    low, high = _band(n, 250, 1800), _band(n, 1800, 9000)
    mix = np.clip(t / (0.7 * dur_s), 0, 1)
    return (0.9 * env * (low * (1 - mix) + high * mix)).astype(np.float32)


@sfx("riser")
def riser(seed=0, dur_s=1.6, **k):
    """Builds and stops dead at its end: place the end on the hit."""
    t = _t(dur_s)
    p = t / dur_s
    base = (k.get("root_hz") or 45.0) * 4  # tuned risers start on the root (octave 3)
    tone = np.sin(2 * np.pi * np.cumsum(base * 2 ** (2.6 * p)) / SR)
    return ((0.35 * tone + 0.6 * _band(_noise(len(t), seed + 5), 1200)) * p ** 2.2).astype(np.float32)


@sfx("shutter")
def shutter(seed=0, **k):
    t = _t(0.16)
    click = _band(_noise(len(t), seed + 6), 1500, 9000)
    env = np.exp(-t * 120) + 0.8 * np.exp(-np.maximum(t - 0.07, 0) * 150) * (t >= 0.07)
    return (0.8 * click * env).astype(np.float32)


@sfx("pop")
def pop(seed=0, **k):
    t = _t(0.09)
    return (0.8 * _sweep(900, 240, t, 60) * np.exp(-t * 45)).astype(np.float32)


@sfx("click")
def click(seed=0, **k):
    t = _t(0.03)
    return (0.7 * _band(_noise(len(t), seed + 7), 2500) * np.exp(-t * 260)).astype(np.float32)


@sfx("sub_drop")
def sub_drop(seed=0, dur_s=1.0, **k):
    t = _t(dur_s)
    end = k.get("root_hz") or 28.0
    return (0.9 * _sweep(end * 3.9, end, t, 4.5) * np.exp(-t * 2.4)).astype(np.float32)


@sfx("swell")
def swell_sfx(seed=0, dur_s=0.8, **k):
    from . import music
    return music.swell(dur_s, seed)


PEAK_AT = {"whoosh": 0.7, "riser": 1.0, "swell": 1.0}   # fraction of the sound that lands on the given frame


def _place(bus, mono, at_s, gain_db=0.0, pan=0.0):
    k = int(round(at_s * SR))
    if k < 0:
        mono, k = mono[-k:], 0
    m = min(len(mono), bus.shape[0] - k)
    if m <= 0:
        return
    g = 10 ** (gain_db / 20.0)
    bus[k:k + m, 0] += mono[:m] * g * min(1.0, 1 - pan)
    bus[k:k + m, 1] += mono[:m] * g * min(1.0, 1 + pan)


def _file(path, in_s=0.0, dur_s=None):
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-ss", str(in_s), "-i", path, "-vn", "-sn"]
    if dur_s:
        cmd += ["-t", str(dur_s)]
    raw = subprocess.run(cmd + ["-ac", "2", "-ar", str(SR), "-f", "f32le", "-"], capture_output=True).stdout
    return np.frombuffer(raw, np.float32).reshape(-1, 2).copy()


def _place_stereo(bus, st, at_s, gain_db=0.0, fade_s=0.012):
    k = max(0, int(round(at_s * SR)))
    m = min(len(st), bus.shape[0] - k)
    if m <= 0:
        return
    seg = st[:m] * 10 ** (gain_db / 20.0)
    f = min(int(fade_s * SR), m // 2)
    if f > 0:
        ramp = np.linspace(0, 1, f, dtype=np.float32)[:, None]
        seg[:f] *= ramp
        seg[-f:] *= ramp[::-1]
    bus[k:k + m] += seg


def build(E, shots):
    """Return {"score", "sfx", "location"} stereo buses for the whole edit."""
    A = E.get("audio", {})
    fps, total = E["canvas"]["fps"], sum(s["frames"] for s in shots)
    n = int(round(total / float(fps) * SR))
    if "bus_fx" in A:
        from . import busfx
        busfx.normalize(A["bus_fx"],total/float(fps))
    buses = {k: np.zeros((n, 2), np.float32) for k in ("score", "sfx", "location")}
    beat_s = 60.0 / E["bpm"] if E.get("bpm") else None
    seed = E.get("seed", 1)

    if A.get("music"):
        m = A["music"]
        if m.get("edit"):
            from . import song
            source = _file(m["file"])
            song.splice(source, buses["score"], m["edit"], fps, E.get("bpm"), SR)
            buses["score"] *= 10 ** (m.get("gain_db", 0.0) / 20)
        elif m.get("pieces"):
            from . import arrange
            arrange.render(_file(m["file"]), buses["score"], m["pieces"], SR)
            buses["score"] *= 10 ** (m.get("gain_db", 0.0) / 20)
        else:
            _place_stereo(buses["score"], _file(m["file"], m.get("in_s", 0.0)), m.get("start_s", 0.0), m.get("gain_db", 0.0))
        for key, part in (("fade_in_s", slice(None)), ("fade_out_s", slice(None, None, -1))):
            f = min(int(m.get(key, 0) * SR), n)
            if f > 0:           # only the music is on this bus so far; equal-power, so the end doesn't seem to drop early
                buses["score"][part][:f] *= np.sin(np.linspace(0, np.pi / 2, f, dtype=np.float32))[:, None]
    from . import music
    kicks = []
    key = A.get("key") or next((c["key"] for c in A.get("chords", []) if c.get("key")), None)
    root_hz = None
    if key:
        r_, _ = music.parse_key(key)
        root_hz = music.hz(24 + r_)  # the root in octave 1 (e.g. E1 = 41 Hz)
    if 'tempo_map' in E and 'drums' in A:
        from . import tempo_score
        tempo_score.mix(E,buses['score'])
    for sec in ([] if 'tempo_map' in E else A.get("drums", [])):
        if not beat_s:
            break
        ks, ss, hs = PATTERNS[sec.get("pattern", "four")]
        step = beat_s / 4.0
        g = sec.get("gain_db", 0.0)
        bass = note_hz(sec["bass"]) if sec.get("bass") else None
        for k in range(int(sec["from_beat"] * 4), int(sec["to_beat"] * 4)):
            at, j = k * step, k % 16
            if ks[j] == "x" and sec.get("pump"):
                kicks.append(at)
            if ks[j] == "x":
                _place(buses["score"], kick(seed), at, g - 3)
                if bass:
                    t = _t(min(0.5, step * 3))
                    _place(buses["score"], (np.tanh(1.6 * np.sin(2 * np.pi * bass * t)) * np.exp(-t * 5)).astype(np.float32),
                           at, g - 9)
            if ss[j] == "x":
                _place(buses["score"], snare(seed), at, g - 7)
            if hs[j] == "x":
                _place(buses["score"], hat(seed + k), at, g - 13, pan=0.25 if k % 2 else -0.25)

    # chord progressions (pads, plucks, bells) in a key, looped across their beat range
    harm = np.zeros((n, 2), np.float32)
    if 'tempo_map' in E and 'chords' in A:
        from . import tempo_chords
        tempo_chords.mix(E,harm)
    for ci, ch in enumerate([] if 'tempo_map' in E else A.get("chords", [])):
        if not beat_s:
            break
        bpc = ch.get("beats_per_chord", 4)
        once = music.progression(ch["key"], ch["progression"], beat_s, bpc, ch.get("instrument", "pad"), seed + ci)
        span = int((ch.get("to_beat", 1e9) - ch.get("from_beat", 0)) * beat_s * SR)
        a0 = int(ch.get("from_beat", 0) * beat_s * SR)
        span = min(span, n - a0)
        if span <= 0 or not len(once):
            continue
        reps = int(np.ceil(span / float(len(once))))
        part = np.tile(once, reps)[:span]
        f = min(int(0.05 * SR), span // 4)
        part[-f:] *= np.linspace(1, 0, f)
        _place(harm, part, a0 / float(SR), ch.get("gain_db", -6.0), ch.get("pan", 0.0))
    if kicks and np.abs(harm).max() > 0:
        harm = music.pump(harm, kicks, A.get("pump_db", -8.0))
    buses["score"] += harm

    from . import dialogue
    speech = [] if A.get("dialogue") else None      # original sound to even out before it is mixed

    def place_original(name, seg, at, gain, fade=.012):
        if speech is None:
            _place_stereo(buses["location"], seg, at, gain, fade)
        else:
            speech.append({"name": name, "audio": seg, "at": at, "gain_db": gain, "fade": fade})

    starts, f0 = {}, 0
    for s in shots:
        starts[s["name"]] = f0
        if s.get("keep_audio") and s.get("source") and s.get("speed", 1.0) == 1.0 and not any(
                (s.get("hold"), s.get("reverse"), "_source_frames" in s)):
            gain = 0.0 if s["keep_audio"] is True else float(s["keep_audio"])
            in_s = s.get("in_s", 0.0)
            at = f0 / float(fps)
            lead = min(s.get("audio_lead_s", 0), in_s, at)
            tail = min(s.get("audio_tail_s", 0), (total-f0-s["frames"])/fps)
            seg = _file(E["sources"][s["source"]], in_s-lead, s["frames"]/fps+lead+tail)
            place_original(s["name"], seg, at-lead, gain)
        f0 += s["frames"]
    for clip in A.get("clips", []):
        frame = clip.get("frame", 0) + (starts[clip["shot"]] if "shot" in clip else 0)
        duration = min(clip.get("dur_s", total / fps), (total - frame) / fps)
        if duration <= 0:
            continue
        seg = _file(E["sources"][clip["source"]], clip.get("in_s", 0.0), duration)
        place_original("%s at %.2f s" % (clip["source"], frame / fps), seg, frame / fps, clip.get("gain_db", 0.0), clip.get("fade_s", 0.012))
    if speech:
        E["_dialogue"] = dialogue.treat(speech, A["dialogue"])
        for p in speech:
            _place_stereo(buses["location"], p["audio"], p["at"], p["gain_db"], p["fade"])
    final_hit = ((A.get("music") or {}).get("edit") or {}).get("ending_hit")
    cues = list(A.get("sfx", [])) + ([final_hit] if final_hit else [])
    voice = heard_level(buses["location"], .9) if "sfx_vs_voice_db" in A else None
    for k, e in enumerate(cues):
        frame = e.get("frame", 0) + (starts[e["shot"]] if "shot" in e else 0)
        at = frame / float(fps)
        cue_seed = seed + k if e.get("variant") is None else seed * 7919 + 104729 * int(e["variant"])
        snd, frac, gain = cue_sound(e, cue_seed, root_hz)
        if voice is not None:
            # Set against this speaker: gain_db on the cue is then an offset from that level.
            level = heard_level(snd)
            if level is not None:
                gain = float(np.clip(voice + A["sfx_vs_voice_db"] - level, -40, 24)) + e.get("gain_db", 0.0)
        if "file" not in e and "sample" not in e and not sfxlib.TREAT_KEYS & set(e):
            # Unprocessed synth cue: placed exactly as before.
            _place(buses["sfx"], snd, at - frac * len(snd) / float(SR), gain, e.get("pan", 0.0))
            continue
        st, body = sfxlib.treat(snd, e, cue_seed)
        _place_stereo(buses["sfx"], st, at - frac * body / float(SR), gain, 0.012 if "file" in e else 0.004)

    sweeps = []
    for e in A.get("fx", []):  # mix moves on the score: tape stop, stutter, filter
        at = (e.get("frame", 0) + (starts[e["shot"]] if "shot" in e else 0)) / float(fps)
        if e["type"] == "tape_stop":
            music.tape_stop(buses["score"], at, e.get("dur_s", 0.6))
        elif e["type"] == "stutter":
            music.stutter(buses["score"], at, e.get("slice_s", beat_s / 4 if beat_s else 0.125), e.get("repeats", 4))
        elif e["type"] == "filter":
            sweeps.append((at, e))
    if sweeps:
        # All filter moves form one cutoff timeline, so back-to-back moves join without a gap.
        from . import filters
        filters.sweeps(buses["score"], sweeps, SR)

    duck = A.get("duck_db", -6.0)
    if duck and np.abs(buses["location"]).max() > 1e-4:
        w = int(0.15 * SR)
        energy = (buses["location"] ** 2).mean(1)
        padded = np.pad(energy, (w // 2, w - w // 2 - 1))
        sums = np.cumsum(np.r_[0.0, padded], dtype=np.float64)
        env = np.sqrt(np.maximum(0, (sums[w:] - sums[:-w]) / w))
        amt = np.clip(env / 0.05, 0, 1)[:, None]
        buses["score"] *= 10 ** (duck * amt / 20.0)
    if A.get("bus_fx"):return busfx.apply(buses,A["bus_fx"],SR)
    return buses


def heard_level(x, quantile=1.0):
    """How loud a sound seems, in dB: the loudest 0.1 s (or a high quantile, for a voice that comes and goes),
    weighted towards what ears and small speakers favour. None when it is silent."""
    mono = x if x.ndim == 1 else x.mean(1)
    size, hop = int(.1 * SR), int(.05 * SR)
    mono = np.pad(mono, size)       # so a sound shorter than the window is still heard whole
    n = (len(mono) - size) // hop + 1
    f = np.fft.rfftfreq(size, 1.0 / SR)
    weight = (f / (f + 180)) ** 4 / (1 + (f / 11000) ** 4)
    power = np.empty(n)
    window = np.hanning(size)
    for first in range(0, n, 400):
        idx = np.arange(size)[None, :] + hop * np.arange(first, min(n, first + 400))[:, None]
        power[first:first + 400] = (np.abs(np.fft.rfft(mono[idx] * window, axis=1)) ** 2 * weight).sum(1) / size ** 2
    top = power.max()
    if top < 1e-10:
        return None
    speaking = power[power > top * 1e-3]        # within 30 dB of the loudest moment
    return float(10 * np.log10(np.quantile(speaking, quantile)))


def cue_sound(e, seed, root_hz=None):
    """The raw sound for an sfx cue, where its frame lands (fraction), and its default gain."""
    if "file" in e or "sample" in e:
        path = e["file"] if "file" in e else samples.find(e["sample"], seed)
        snd = _file(path)
        if e.get("dur_s"):
            snd = snd[:int(e["dur_s"] * SR)]
        frac = _align(snd, e.get("align", "start" if "sample" in e else "raw"))
        return snd, (1 - frac if e.get("reverse") else frac), e.get("gain_db", 0.0)
    kw = {key: e[key] for key in ("dur_s",) + tuple(sfxlib.OPTIONS.get(e["type"], {})) if key in e}
    if e.get("tune") and root_hz:
        kw["root_hz"] = root_hz
    snd = SFX[e["type"]](seed, **kw)
    frac = _align(snd, e["align"]) if "align" in e else sfxlib.peak_fraction(e)
    if "align" in e and e.get("reverse"):
        frac = 1 - frac
    return snd, frac, e.get("gain_db", -4.0)


def _align(snd, how):
    """Fraction of the sound to land on the cue's frame: start (first sound), peak or end."""
    mono = np.abs(snd if snd.ndim == 1 else snd.mean(1))
    if how == "raw":
        return 0.0
    if not len(mono) or how == "end":
        return 1.0
    if how == "peak":
        w = max(1, int(0.01 * SR))
        env = np.convolve(mono, np.ones(w) / w, "same")
        return float(np.argmax(env)) / len(mono)
    above = np.nonzero(mono > 0.02 * max(1e-9, float(mono.max())))[0]   # skip leading silence
    return float(above[0]) / len(mono) if len(above) else 0.0


def write_wav(path, st):
    with wave.open(path, "wb") as wf:
        wf.setnchannels(2); wf.setsampwidth(2); wf.setframerate(SR)
        wf.writeframes((np.clip(st, -1, 1) * 32767).astype(np.int16).tobytes())


def master(buses, out_dir, target_lufs=-11.0):
    """Write stems and a mix levelled to the target. Returns the mix path."""
    os.makedirs(out_dir, exist_ok=True)
    if getattr(buses,"dsp_report",None):
        import json
        from . import fsutil
        from pathlib import Path
        fsutil.atomic_write(Path(out_dir)/"bus-dsp.json",(json.dumps(dict(buses.dsp_report,master_target_lufs=target_lufs),indent=2,allow_nan=False)+"\n").encode())
    mix = sum(buses.values())
    peak = float(np.abs(mix).max())
    if peak < 1e-5:
        write_wav(os.path.join(out_dir, "mix.wav"), mix)
        return os.path.join(out_dir, "mix.wav"), None
    pre = 0.5 / peak
    tmp = os.path.join(out_dir, "_premix.wav")
    write_wav(tmp, mix * pre)
    lufs = media.loudness(tmp)["integrated_lufs"]
    os.remove(tmp)
    gain = pre * (10 ** ((target_lufs - lufs) / 20.0) if lufs is not None else 1.0)
    ceil = 10 ** (-2.5 / 20.0)  # AAC encoding overshoots by ~1 dB; this lands true peak under -1 dBTP

    def limit(x):  # soft knee into the ceiling instead of clipping
        return np.where(np.abs(x) < 0.7 * ceil, x,
                        np.sign(x) * (0.7 * ceil + 0.3 * ceil * np.tanh((np.abs(x) - 0.7 * ceil) / (0.3 * ceil))))

    final = limit(mix * gain)
    # True peak: peaks between samples (4x oversampled) plus ~1 dB of AAC overshoot. Trim so
    # the encoded file stays under -1 dBTP even for dense, sustained mixes.
    trim = 1.0
    try:
        from scipy.signal import resample_poly
        tp = max(float(np.abs(resample_poly(final[:, ch], 4, 1)).max()) for ch in range(final.shape[1]))
        limit_tp = 10 ** (-2.2 / 20.0)
        if tp > limit_tp:
            trim = limit_tp / tp
    except ImportError:
        pass
    for name, bus in buses.items():
        if np.abs(bus).max() > 1e-5:
            write_wav(os.path.join(out_dir, name + ".wav"), limit(bus * gain) * trim)
    out = os.path.join(out_dir, "mix.wav")
    write_wav(out, final * trim)
    return out, lufs


from . import samples, sfxlib  # noqa: E402  (registers the wider library)
