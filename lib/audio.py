"""Onsets, tempo, beat grid and cut-to-beat sync. Numpy only."""
import numpy as np

N = 1024      # analysis window, samples
HOP = 256     # hop, samples
LEAD = 0.75   # where in the window an attack registers (calibrated by `studio selftest`)


def env_time(i, sr):
    """Time in seconds of onset-envelope frame i."""
    return (np.asarray(i, np.float64) * HOP + LEAD * N) / sr


def onset_env(x, sr):
    """Spectral-flux onset envelope. Returns (env, frames_per_second)."""
    fr = sr / float(HOP)
    if len(x) < 2 * N:
        return np.zeros(0, np.float32), fr
    win = np.hanning(N).astype(np.float32)
    nfr = 1 + (len(x) - N) // HOP
    env = np.zeros(nfr, np.float32)
    prev = None
    for s in range(0, nfr, 4000):
        e = min(nfr, s + 4000)
        idx = np.arange(N)[None, :] + HOP * np.arange(s, e)[:, None]
        m = np.log1p(20 * np.abs(np.fft.rfft(x[idx] * win, axis=1))).astype(np.float32)
        d = np.diff(m, axis=0, prepend=m[:1] if prev is None else prev)
        env[s:e] = np.maximum(d, 0).sum(1)
        prev = m[-1:]
    k = max(3, int(fr * 0.4)) | 1
    env = np.maximum(env - np.convolve(env, np.ones(k) / k, "same"), 0)
    return env.astype(np.float32), fr


def onsets(env, sr, min_gap_s=0.06):
    """Times of clear attacks in the audio."""
    if not len(env) or env.max() <= 0:
        return []
    thr = env.mean() + 1.5 * env.std()
    gap = max(1, int(min_gap_s * sr / HOP))
    out, last = [], -gap
    for i in range(1, len(env) - 1):
        if env[i] >= thr and env[i] >= env[i - 1] and env[i] > env[i + 1] and i - last >= gap:
            out.append(round(float(env_time(i, sr)), 3))
            last = i
    return out


def tempo(env, sr, bpm_hint=None, lo=70.0, hi=180.0):
    """Estimate one constant tempo and its beat grid.

    Returns None when there isn't enough audio, else
    {"bpm", "beat_s", "first_beat_s", "confidence", "beats"}.
    Confidence is how much louder the onsets are on the grid than on average;
    under ~1.5 the grid should not be trusted. Tempo changes are not tracked.
    """
    fr = sr / float(HOP)
    if len(env) < fr * 4 or env.max() <= 0:
        return None
    if bpm_hint:
        bpm, spread, steps = float(bpm_hint), 0.004, 41
    else:
        e = env - env.mean()
        n = 1 << int(np.ceil(np.log2(2 * len(e))))
        ac = np.fft.irfft(np.abs(np.fft.rfft(e, n)) ** 2)[:len(e)]
        ac = ac / (ac[0] + 1e-9)
        bpms = np.arange(lo, hi + 0.25, 0.25)
        lags = 60.0 * fr / bpms
        x = np.arange(len(ac))

        def at(lag):
            return np.where(lag < len(ac) - 1, np.interp(lag, x, ac), 0.0)

        score = at(lags) + 0.5 * at(2 * lags) + 0.25 * at(4 * lags)
        prior = np.exp(-0.5 * (np.log2(bpms / 120.0) / 0.9) ** 2)
        bpm, spread, steps = float(bpms[int(np.argmax(score * prior))]), 0.03, 121
    t = np.arange(len(env))
    best = (-1.0, None, None)
    for period in (60.0 / bpm) * fr * np.linspace(1 - spread, 1 + spread, steps):
        for ph in np.linspace(0, period, 48, endpoint=False):
            pos = np.arange(ph, len(env) - 1, period)
            sc = float(np.interp(pos, t, env).mean())
            if sc > best[0]:
                best = (sc, period, ph)
    sc, period, ph = best
    beats = env_time(np.arange(ph, len(env) - 1, period), sr)
    return {"bpm": round(60.0 * fr / period, 2), "beat_s": round(period / fr, 5),
            "first_beat_s": round(float(beats[0]), 4),
            "confidence": round(sc / (float(env.mean()) + 1e-9), 2),
            "beats": [round(float(b), 3) for b in beats]}


def sync(times, grid, division=2):
    """How tightly a set of event times (cuts) locks to the beat grid.

    division=2 measures against half-beats. Returns
      lock       0..1, 1 = every event on the grid
      chance_lock  the lock that unrelated events would score on average (1/sqrt(n))
      offset_ms  systematic lead (-) or lag (+) of events against the audio
      median_error_ms  typical distance from the nearest grid line
    """
    if grid is None or len(times) < 4:
        return None
    step = grid["beat_s"] / division
    ph = ((np.asarray(times, np.float64) - grid["first_beat_s"]) / step) % 1.0
    z = np.exp(2j * np.pi * ph).mean()
    err = (ph + 0.5) % 1.0 - 0.5
    return {"lock": round(float(abs(z)), 3),
            "offset_ms": round(float(np.angle(z) / (2 * np.pi) * step * 1000), 1),
            "median_error_ms": round(float(np.median(np.abs(err)) * step * 1000), 1),
            "grid_step_ms": round(step * 1000, 1), "events": int(len(times)),
            "chance_lock": round(1.0 / float(np.sqrt(len(times))), 2)}


def level_curve(x, sr, step_s=0.5):
    """RMS level in dBFS per `step_s` window."""
    n = int(sr * step_s)
    if n <= 0 or len(x) < n:
        return []
    k = len(x) // n
    rms = np.sqrt((x[:k * n].reshape(k, n) ** 2).mean(1))
    return [round(float(v), 1) for v in 20 * np.log10(rms + 1e-9)]
