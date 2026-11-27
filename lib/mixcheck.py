"""Mix measurements for the critic: what a phone speaker keeps, spectral balance, stereo,
whether a voice stays clear over the music, and whether sound effects are buried.

Works on any export. With studio's stems (`<video>_stems/`), it can also separate voice
(location), score and sound effects, which the finished mix alone can't.

These describe the mix; thresholds live in the profile (`mix_*` keys) and are taste. None
of them replaces listening on a phone speaker and on headphones.
"""
import os

import numpy as np

from . import sound

SR = sound.SR
OCTAVES = [31.5, 63, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
DEFAULTS = {"mix_tilt_db_oct": [-7.0, -1.0], "mix_phone_drop_db": 9.0, "mix_voice_margin_db": 6.0,
            "mix_sfx_buried_db": -9.0, "mix_mono_drop_db": 3.0}


def _psd(mono, n=16384):
    if len(mono) < n:
        mono = np.pad(mono, (0, n - len(mono)))
    w = np.hanning(n)
    acc = np.zeros(n // 2 + 1)
    for s in range(0, len(mono) - n + 1, n // 2):
        acc += np.abs(np.fft.rfft(mono[s:s + n] * w)) ** 2
    return np.fft.rfftfreq(n, 1.0 / SR), acc


def phone_gain(f):
    """Rough small-phone-speaker response: little below ~200 Hz, rolling off above ~12 kHz."""
    f = np.maximum(f, 1e-3)
    return 1 / (1 + (200.0 / f) ** 4) / (1 + (f / 12000.0) ** 4)


def _frames(x, size, hop):
    n = max(0, (len(x) - size) // hop + 1)
    if n == 0:
        return np.zeros((0, size))
    idx = np.arange(size)[None, :] + hop * np.arange(n)[:, None]
    return x[idx]


def _band_power(frames, lo, hi):
    spec = np.abs(np.fft.rfft(frames * np.hanning(frames.shape[1]), axis=1)) ** 2
    f = np.fft.rfftfreq(frames.shape[1], 1.0 / SR)
    sel = (f >= lo) & (f < hi)
    return spec[:, sel].sum(1), spec.sum(1)


def measure(path, stems=None, cues=None):
    """Mix metrics for an export (or a WAV). `stems` is a folder with score/sfx/location.wav;
    `cues` is the render's list of sound-effect cues ({"sound", "at_s"}) to measure exactly."""
    st = sound._file(path).astype(np.float64)
    out = {}
    if not len(st) or float(np.abs(st).max()) < 1e-5:
        return {"silent": True}
    mono = st.mean(1)
    f, psd = _psd(mono)
    total = psd.sum() + 1e-20
    levels = np.array([10 * np.log10(psd[(f >= c / 2 ** .5) & (f < c * 2 ** .5)].sum() + 1e-20) for c in OCTAVES])
    levels -= levels.max()
    out["octaves_db"] = {("%g" % c): round(float(v), 1) for c, v in zip(OCTAVES, levels)}
    out["tilt_db_per_octave"] = round(float(np.polyfit(np.log2(OCTAVES[2:9]), levels[2:9], 1)[0]), 2)
    out["below_80hz_share"] = round(float(psd[f < 80].sum() / total), 3)
    out["phone_drop_db"] = round(float(-10 * np.log10((psd * phone_gain(f) ** 2).sum() / total)), 1)
    L, R = st[:, 0], st[:, 1]
    out["stereo_correlation"] = round(float((L * R).sum() / np.sqrt((L * L).sum() * (R * R).sum() + 1e-20)), 3)
    side_power = (((L + R) / 2) ** 2).sum() / (((L ** 2 + R ** 2) / 2).sum() + 1e-20)
    out["mono_drop_db"] = round(float(-10 * np.log10(max(side_power, 1e-12))), 2)
    if stems and os.path.isdir(stems):
        out.update(_stem_metrics(stems, cues))
    return out


def _load(stems, name):
    p = os.path.join(stems, name + ".wav")
    return sound._file(p).astype(np.float64).mean(1) if os.path.exists(p) else None


def _stem_metrics(stems, cues=None):
    out = {}
    score, sfx, loc = (_load(stems, k) for k in ("score", "sfx", "location"))
    n = max(len(x) for x in (score, sfx, loc) if x is not None) if any(
        x is not None for x in (score, sfx, loc)) else 0
    pad = lambda x: np.zeros(n) if x is None else np.pad(x, (0, n - len(x)))
    score, sfx, loc = pad(score), pad(sfx), pad(loc)
    size, hop = int(0.4 * SR), int(0.2 * SR)
    if np.abs(loc).max() > 1e-4:
        speech, whole = _band_power(_frames(loc, size, hop), 300, 3400)
        bed, _ = _band_power(_frames(score + sfx, size, hop), 300, 3400)
        active = (speech > speech.max() * 10 ** (-25 / 10)) & (speech > 1e-6)
        voice_like = speech[active].sum() / (whole[active].sum() + 1e-20) if active.any() else 0
        if active.any():
            margin = 10 * np.log10((speech[active] + 1e-12) / (bed[active] + 1e-12))
            times = (np.nonzero(active)[0] * hop + size / 2) / SR
            worst = np.argsort(margin)[:5]
            out["voice"] = {"voice_like": round(float(voice_like), 2), "active_s": round(float(active.sum() * hop / SR), 1),
                            "median_margin_db": round(float(np.median(margin)), 1),
                            "p10_margin_db": round(float(np.percentile(margin, 10)), 1),
                            "worst": [[round(float(times[i]), 2), round(float(margin[i]), 1)] for i in worst]}
    if np.abs(sfx).max() > 1e-4:
        out["sfx_cues"] = _at_cues(sfx, score + loc, cues) if cues else _sfx_cues(sfx, score + loc)
    return out


def _margin(mine, other):
    return round(float(max(-60.0, min(60.0, 10 * np.log10((mine + 1e-12) / (other + 1e-12))))), 1)


def _at_cues(sfx, bed, cues):
    """For each cue, the loudest 150 ms of the effect stem within 0.3 s of its frame against the bed."""
    w = int(0.15 * SR)
    out = []
    for c in cues:
        k = int(c["at_s"] * SR)
        a, b = max(0, k - int(0.3 * SR)), min(len(sfx), k + int(0.3 * SR))
        if b - a <= w:
            continue
        energy = np.convolve(sfx[a:b] ** 2, np.ones(w), "valid")
        s0 = a + int(np.argmax(energy))
        out.append([round(c["at_s"], 2), _margin((sfx[s0:s0 + w] ** 2).mean(), (bed[s0:s0 + w] ** 2).mean()), c["sound"]])
    return out


def _sfx_cues(sfx, bed):
    """Each sound-effect onset with how far it sits above (+) or below (-) the bed, over 150 ms."""
    w = int(0.01 * SR)
    env = np.sqrt(np.convolve(sfx ** 2, np.ones(w) / w, "same"))
    floor = env.max() * 10 ** (-40 / 20)
    cues, last = [], -1e9
    step = int(0.005 * SR)
    for k in range(int(0.05 * SR), len(env) - step, step):
        before = env[k - int(0.05 * SR):k].mean()
        if env[k] > floor and env[k] > 3 * before + 1e-9 and (k - last) > 0.15 * SR:
            a, b = k, min(len(sfx), k + int(0.15 * SR))
            mine = (sfx[a:b] ** 2).mean()
            other = (bed[a:b] ** 2).mean()
            cues.append([round(k / SR, 2), _margin(mine, other), "?"])
            last = k
    return cues


def checks(m, P, add):
    """Turn metrics into critic checks."""
    if m.get("silent"):
        return
    get = lambda k: P.get(k, DEFAULTS[k])
    lo, hi = get("mix_tilt_db_oct")
    tilt = m["tilt_db_per_octave"]
    ok = lo <= tilt <= hi
    add("spectral_balance", "PASS" if ok else "WARN", m["octaves_db"],
        "Spectral tilt %.1f dB/octave from 125 Hz to 8 kHz (profile range %g to %g)."
        % (tilt, lo, hi) + ("" if ok else " The mix reads %s." % ("bright and thin" if tilt > hi else "dull and boomy")),
        None if ok else ("Lower the hats, risers and noise sweeps, or add body (100-400 Hz) to the score."
                         if tilt > hi else "Cut 200-500 Hz in the score, add a little 3-6 kHz presence."))
    drop = m["phone_drop_db"]
    ok = drop <= get("mix_phone_drop_db")
    add("phone_speaker", "PASS" if ok else "WARN", {"drop_db": drop, "below_80hz": m["below_80hz_share"]},
        "On a phone speaker the mix loses about %.1f dB; %d%% of its energy is below 80 Hz, which phones barely play."
        % (drop, round(100 * m["below_80hz_share"])),
        None if ok else "Give the low hits harmonics a phone can play: saturate the 808/kick/impact, add 120-250 Hz "
                        "body, or layer a punch/thud on the big hits. Check the export on a phone speaker.")
    corr, md = m["stereo_correlation"], m["mono_drop_db"]
    if corr < 0 or md > get("mix_mono_drop_db"):
        add("stereo", "WARN", {"correlation": corr, "mono_drop_db": md},
            "Left and right partly cancel (correlation %.2f): played in mono, the mix loses %.1f dB." % (corr, md),
            "Reduce width on the widest sounds, or check for a channel with inverted polarity.")
    else:
        add("stereo", "PASS" if corr < 0.98 else "INFO", {"correlation": corr, "mono_drop_db": md},
            "Stereo correlation %.2f%s." % (corr, " (essentially mono; `width` and `reverb` on sfx cues add space)"
                                            if corr >= 0.98 else ", mono-safe"))
    v = m.get("voice")
    if v and v["voice_like"] >= 0.4:
        ok = v["median_margin_db"] >= get("mix_voice_margin_db") and v["p10_margin_db"] >= get("mix_voice_margin_db") - 6
        add("voice_clarity", "PASS" if ok else "WARN", v,
            "Voice sits %.1f dB over the music and effects in the speech band (worst tenth %.1f dB; aim for %g+)."
            % (v["median_margin_db"], v["p10_margin_db"], get("mix_voice_margin_db")),
            None if ok else "Duck the score harder under speech (audio.duck_db, e.g. -10), lower the score, or "
                            "move effects off the spoken words. Worst moments (s, dB): %s" % v["worst"][:3])
    cues = m.get("sfx_cues") or []
    if cues:
        buried = [c for c in cues if c[1] < get("mix_sfx_buried_db")]
        add("sfx_audibility", "WARN" if buried else "PASS", buried or cues[:8],
            ("%d of %d sound-effect hits sit more than %g dB under the score: %s"
             % (len(buried), len(cues), -get("mix_sfx_buried_db"), ", ".join("%s at %.2fs (%+.0f dB)" % (c[2], c[0], c[1]) for c in buried[:6])))
            if buried else "All %d sound-effect hits stand out from the bed (quietest %+.0f dB)." % (
                len(cues), min(c[1] for c in cues)),
            "Raise those cues' gain_db, choose a brighter sound, or dip the score under them." if buried else None)
