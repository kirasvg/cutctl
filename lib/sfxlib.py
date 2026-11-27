"""A wider library of synthesised sound effects, built from physical and musical models.

Every sound is computed from a seed with numpy, so a re-render gives the same samples.
Techniques: modal synthesis (sums of decaying partials) for metal, glass, wood, bells and
gongs; Karplus-Strong for plucks; FM for bells; time-varying filtered noise for air, wind and
whooshes; band-limited additive oscillators for brass and stabs; scattered grains for
rain, applause, fire and glass.

Each function returns mono float32 at sound.SR. `treat` adds per-cue processing (pitch,
reverse, filters, reverb, stereo width, pan) and returns stereo.
"""
import numpy as np

from .sound import SR, PEAK_AT, SFX_INFO, _band, _noise, _sweep, _t, sfx


def _rng(seed):
    return np.random.RandomState(int(seed) & 0x7FFFFFFF)


def _f32(x):
    return np.asarray(x, np.float32)


def _norm(x, peak=0.9):
    """Scale to a peak level and end with a 4 ms fade, so no sound stops with a click."""
    m = float(np.abs(x).max()) if len(x) else 0.0
    return _release(_f32(x * (peak / m) if m > 0 else x), 4)


def _attack(x, ms=1.5):
    """Short fade-in so a partial starting at a random phase does not click."""
    n = min(len(x), max(1, int(SR * ms / 1000.0)))
    x = np.array(x, np.float32)
    x[:n] *= np.linspace(0, 1, n, dtype=np.float32)
    return x


def _release(x, ms=8.0):
    n = min(len(x), max(1, int(SR * ms / 1000.0)))
    x = np.array(x, np.float32)
    x[-n:] *= np.linspace(1, 0, n, dtype=np.float32)
    return x


def _modal(t, partials, seed=0):
    """Sum of decaying sines: partials are (freq_hz, amplitude, decay_seconds)."""
    r = _rng(seed)
    out = np.zeros(len(t), np.float64)
    for f, a, d in partials:
        if 20 < f < SR / 2 * 0.95:
            out += a * np.sin(2 * np.pi * f * t + r.uniform(0, 2 * np.pi)) * np.exp(-t / d)
    return _attack(out)


def _saw(freq, t, harmonics=24):
    """Band-limited sawtooth (additive), freq may be an array (glides)."""
    freq = np.broadcast_to(np.asarray(freq, np.float64), t.shape)
    phase = 2 * np.pi * np.cumsum(freq) / SR
    out = np.zeros(len(t))
    top = float(np.max(freq))
    for h in range(1, harmonics + 1):
        if h * top >= SR / 2 * 0.9:
            break
        out += np.sin(h * phase) / h
    return out * (2 / np.pi)


def _square(freq, t, harmonics=15):
    freq = np.broadcast_to(np.asarray(freq, np.float64), t.shape)
    phase = 2 * np.pi * np.cumsum(freq) / SR
    out = np.zeros(len(t))
    top = float(np.max(freq))
    for h in range(1, 2 * harmonics, 2):
        if h * top >= SR / 2 * 0.9:
            break
        out += np.sin(h * phase) / h
    return out * (4 / np.pi)


def _stft_filter(x, gain, size=1024):
    """Filter with a gain curve that changes over time: gain(progress 0..1, freqs) -> array."""
    n = len(x)
    if n == 0:
        return _f32(x)
    hop = size // 4
    w = np.sqrt(np.hanning(size))
    freq = np.fft.rfftfreq(size, 1.0 / SR)
    pad = np.pad(np.asarray(x, np.float64), (size, size))
    out = np.zeros_like(pad)
    weight = np.zeros_like(pad)
    for s in range(0, len(pad) - size + 1, hop):
        p = min(1.0, max(0.0, (s + size / 2.0 - size) / max(n - 1, 1)))
        block = np.fft.irfft(np.fft.rfft(pad[s:s + size] * w) * gain(p, freq), size) * w
        out[s:s + size] += block
        weight[s:s + size] += w * w
    return _f32((out / np.maximum(weight, 1e-6))[size:size + n])


def _tv_band(x, lo=None, hi=None, order=4):
    """Low/high cut whose cutoffs are functions of progress (or constants)."""
    lo_ = lo if callable(lo) or lo is None else (lambda p, v=lo: v)
    hi_ = hi if callable(hi) or hi is None else (lambda p, v=hi: v)

    def gain(p, f):
        g = np.ones_like(f)
        if lo_ is not None:
            g = g / (1 + (lo_(p) / np.maximum(f, 1e-3)) ** order)
        if hi_ is not None:
            g = g / (1 + (f / hi_(p)) ** order)
        return g
    return _stft_filter(x, gain)


def _tv_peak(x, centre, q=2.0):
    """Resonant band-pass whose centre frequency is a function of progress."""
    def gain(p, f):
        c = centre(p) if callable(centre) else centre
        ratio = np.maximum(f, 1e-3) / c
        return 1 / (1 + (q * (ratio - 1 / ratio)) ** 2)   # 12 dB/octave skirts
    return _stft_filter(x, gain)


def _conv(x, ir):
    n = len(x) + len(ir) - 1
    size = 1 << int(np.ceil(np.log2(max(n, 2))))
    return np.fft.irfft(np.fft.rfft(x, size) * np.fft.rfft(ir, size), size)[:n]


def _room_ir(size_s, seed, damp_hz=7000.0):
    """Exponentially decaying noise, darker as it decays (air absorbs highs), unit energy."""
    t = _t(max(0.05, size_s))
    ir = _noise(len(t), seed) * np.exp(-6.9 * t / size_s)
    ir = _tv_band(ir, hi=lambda p: damp_hz * (1 - 0.8 * p) + 200)
    ir[: int(0.004 * SR)] *= np.linspace(0, 1, int(0.004 * SR))
    return ir / max(1e-9, float(np.sqrt((ir.astype(np.float64) ** 2).sum())))


def _tail(x, size_s=1.2, wet=0.3, seed=0, damp_hz=6000.0):
    """Mono room tail baked into a sound; the output is longer by the tail."""
    ir = _room_ir(size_s, seed + 911, damp_hz)
    x = _release(x, 40)                       # the dry sound must end smoothly under its tail
    wetsig = _conv(np.asarray(x, np.float64), ir)
    dry = np.pad(np.asarray(x, np.float64), (0, len(wetsig) - len(x)))
    scale = float(np.abs(x).max()) / max(1e-9, float(np.abs(wetsig).max()))
    return _f32(dry * (1 - 0.4 * wet) + wet * wetsig * scale)


def _scatter(n, times, grain, seed, gains=None):
    """Add `grain(seed_i)` at each time in seconds into an n-sample buffer."""
    out = np.zeros(n, np.float64)
    for i, at in enumerate(times):
        g = grain(seed + i)
        k = int(at * SR)
        m = min(len(g), n - k)
        if m > 0 and k >= 0:
            out[k:k + m] += g[:m] * (1.0 if gains is None else gains[i])
    return out


def _pluck(freq, dur, seed, damp=0.996, bright=0.6):
    """Karplus-Strong string, vectorised one period at a time."""
    n = int(SR * dur)
    p = max(2, int(round(SR / freq)))
    y = np.zeros(n + p + 1)
    y[:p + 1] = _band(_noise(p + 1, seed), None, 2000 + 9000 * bright)
    for b in range(p + 1, n + p + 1, p):
        e = min(b + p, n + p + 1)
        y[b:e] = damp * 0.5 * (y[b - p:e - p] + y[b - p - 1:e - p - 1])
    return _attack(_band(_f32(y[p + 1:p + 1 + n]), 40), 0.5)


def _root(k, octave_mul, default):
    r = k.get("root_hz")
    return r * octave_mul if r else default


def _info(name, group, text, peak=0.0, dur=None):
    SFX_INFO[name] = {"group": group, "about": text, "peak": peak, "dur_s": dur}
    if peak:
        PEAK_AT[name] = peak


# ---------------------------------------------------------------- impacts and hits

@sfx("boom")
def boom(seed=0, dur_s=2.2, **k):
    t = _t(dur_s)
    end = _root(k, 1, 32.0)
    sub = _sweep(end * 2.2, end, t, 6) * np.exp(-t * 1.6)
    body = _band(_noise(len(t), seed + 11), 30, 380) * np.exp(-t * 7)
    crack = _band(_noise(len(t), seed + 12), 200, 4000) * np.exp(-t * 35)
    x = np.tanh(1.8 * (0.9 * sub + 0.7 * body)) + 0.35 * crack
    return _norm(_tail(_attack(x, 2), 1.6, 0.25, seed))


@sfx("braam")
def braam(seed=0, dur_s=2.6, **k):
    """Low brass-like cluster that opens up and closes, the trailer 'braam'."""
    t = _t(dur_s)
    f = _root(k, 2, 82.4)
    vib = 1 + 0.003 * np.sin(2 * np.pi * 5.2 * t)
    voices = [(1.0, 1.0), (1.004, 0.8), (1.5, 0.55), (1.996, 0.5), (0.5, 0.6)]
    x = sum(a * _saw(f * m * vib, t, 40) for m, a in voices)
    x = _tv_band(x, hi=lambda p: 220 + 2600 * min(1, p / 0.18) * (1 - 0.75 * max(0, p - 0.18) / 0.82))
    env = np.minimum(1, t / 0.09) * np.where(t > dur_s - 0.8, np.maximum(0, (dur_s - t) / 0.8), 1)
    return _norm(_tail(np.tanh(1.8 * x * env), 1.8, 0.3, seed))


@sfx("trailer_hit")
def trailer_hit(seed=0, dur_s=2.6, **k):
    t = _t(dur_s)
    f = _root(k, 2, 55.0)
    ratios = [1, 2.32, 4.25, 6.63, 9.38, 12.6]
    clang = _modal(t, [(f * r * 2, 1 / (1 + i) ** 0.7, 1.4 / (1 + 0.4 * i)) for i, r in enumerate(ratios)], seed)
    slam = _band(_noise(len(t), seed + 13), 150, 6000) * np.exp(-t * 28)
    b = boom(seed, dur_s, **k)[:len(t)]
    x = 0.8 * b + 0.35 * clang + 0.45 * slam
    return _norm(_tail(x, 2.6, 0.35, seed + 1))


@sfx("thud")
def thud(seed=0, **k):
    t = _t(0.45)
    body = _sweep(110, 48, t, 25) * np.exp(-t * 14)
    dirt = _band(_noise(len(t), seed + 14), 40, 600) * np.exp(-t * 30)
    return _norm(np.tanh(1.5 * (body + 0.6 * dirt)), 0.85)


@sfx("punch")
def punch(seed=0, **k):
    t = _t(0.28)
    low = _sweep(150, 58, t, 40) * np.exp(-t * 22)
    crack = _band(_noise(len(t), seed + 15), 1500, 7000) * np.exp(-t * 95)
    meat = _band(_noise(len(t), seed + 16), 350, 1500) * np.exp(-t * 45)
    return _norm(np.tanh(2.2 * (0.9 * low + 0.6 * meat)) + 0.5 * crack)


@sfx("slap")
def slap(seed=0, **k):
    t = _t(0.16)
    x = _band(_noise(len(t), seed + 17), 1200, 9000) * np.exp(-t * 70) \
        + 0.35 * _band(_noise(len(t), seed + 18), 300, 1200) * np.exp(-t * 40)
    return _norm(x, 0.85)


@sfx("metal_hit")
def metal_hit(seed=0, dur_s=2.2, **k):
    t = _t(dur_s)
    f = _root(k, 8, 330.0) * (1 + 0.04 * _rng(seed).uniform(-1, 1))
    ratios = [1, 2.32, 4.25, 6.63, 9.38, 12.6, 16.2]
    parts = []
    for i, r in enumerate(ratios):
        a, d = 1 / (1 + i) ** 0.6, 1.8 / (1 + 0.35 * i)
        parts += [(f * r, a, d), (f * r * 1.0021, 0.6 * a, d * 0.9)]   # close pairs beat like real metal
    strike = _band(_noise(len(t), seed + 19), 2000, 9000) * np.exp(-t * 120)
    return _norm(_release(_modal(t, parts, seed) + 0.6 * strike, 250))


@sfx("glass")
def glass(seed=0, dur_s=1.1, **k):
    t = _t(dur_s)
    r = _rng(seed + 20)
    times = np.minimum(r.exponential(0.11, 80), dur_s * 0.75)
    gains = np.exp(-times / 0.25) * r.uniform(0.3, 1, len(times))

    def shard(s):
        q = _rng(s)
        tt = _t(0.14)
        f = q.uniform(2600, 9500)
        return _modal(tt, [(f, 1, q.uniform(0.015, 0.09)), (f * q.uniform(1.4, 2.3), 0.5, 0.02)], s)
    x = _scatter(len(t), times, shard, seed + 100, gains)
    burst = _band(_noise(len(t), seed + 21), 3000, 15000) * np.exp(-t * 22)
    crunch = _band(_noise(len(t), seed + 22), 300, 2200) * np.exp(-t * 40)
    return _norm(0.55 * x + 0.5 * burst + 0.45 * crunch)


@sfx("wood")
def wood(seed=0, **k):
    t = _t(0.3)
    f = 300 * (1 + 0.1 * _rng(seed).uniform(-1, 1))
    x = _modal(t, [(f, 1, 0.06), (f * 2.57, 0.5, 0.035), (f * 4.52, 0.3, 0.02)], seed)
    click = _band(_noise(len(t), seed + 23), 1000, 6000) * np.exp(-t * 300)
    return _norm(x + 0.4 * click, 0.85)


@sfx("knock")
def knock(seed=0, **k):
    t = _t(0.72)
    x = _scatter(len(t), [0.0, 0.17, 0.33], lambda s: wood(s), seed, [1.0, 0.8, 0.9])
    return _norm(x, 0.85)


# ---------------------------------------------------------------- transitions and movement

@sfx("swish")
def swish(seed=0, dur_s=0.3, **k):
    t = _t(dur_s)
    env = np.exp(-0.5 * ((t - 0.6 * dur_s) / (0.16 * dur_s)) ** 2)
    x = _tv_peak(_noise(len(t), seed + 24), lambda p: 700 + 4200 * p ** 1.5, 1.1)
    return _norm(x * env, 0.85)


@sfx("whip")
def whip(seed=0, dur_s=0.5, **k):
    """A whip pan: rushing air that snaps at 85% of its length."""
    t = _t(dur_s)
    snap_at = 0.85 * dur_s
    air = _tv_peak(_noise(len(t), seed + 25), lambda p: 500 + 3200 * p ** 2, 0.9)
    air *= np.exp(-0.5 * ((t - snap_at) / (0.22 * dur_s)) ** 2)
    after = np.maximum(t - snap_at, 0)
    crack = _band(_noise(len(t), seed + 26), 2000, 11000) * np.exp(-after * 140) * (t >= snap_at)
    return _norm(air + 0.8 * crack, 0.85)


@sfx("swoosh_deep")
def swoosh_deep(seed=0, dur_s=0.9, **k):
    """Heavy pass-by with a doppler rise and fall, for big reveals."""
    t = _t(dur_s)
    env = np.exp(-0.5 * ((t - 0.55 * dur_s) / (0.2 * dur_s)) ** 2)
    rumble = _band(_noise(len(t), seed + 27), 35, 260)
    mid = _tv_peak(_band(_noise(len(t), seed + 28), None, 3500), lambda p: 320 + 1100 * np.exp(-((p - 0.55) / 0.2) ** 2), 1.3)
    return _norm(np.tanh(1.4 * (0.8 * rumble + mid) * env))


@sfx("zip")
def zip_(seed=0, dur_s=0.35, **k):
    t = _t(dur_s)
    rate = np.linspace(25, 95, len(t))
    clicks = np.diff(np.floor(np.cumsum(rate) / SR), prepend=0) > 0
    x = _noise(len(t), seed + 29) * clicks * 4
    x = _tv_peak(x, lambda p: 2400 + 1800 * p, 2.5) + 0.3 * _band(_noise(len(t), seed + 30), 3000, 9000) * clicks
    return _norm(x * np.minimum(1, 0.3 + t / dur_s), 0.8)


@sfx("crash")
def crash(seed=0, dur_s=2.4, **k):
    t = _t(dur_s)
    r = _rng(seed + 31)
    parts = [(f, r.uniform(0.2, 1), r.uniform(0.7, 2.0)) for f in r.uniform(2800, 13000, 70)]
    shimmer = _modal(t, parts, seed)
    wash = _band(_noise(len(t), seed + 32), 4000, 16000) * np.exp(-t * 2.0)
    stick = _band(_noise(len(t), seed + 33), 1500, 9000) * np.exp(-t * 60)
    return _norm(0.35 * shimmer / max(1e-9, float(np.abs(shimmer).max())) + 0.6 * wash + 0.5 * stick)


@sfx("reverse_cymbal")
def reverse_cymbal(seed=0, dur_s=1.6, **k):
    """A crash played backwards: swells and stops dead on its frame."""
    x = crash(seed, dur_s)[::-1].copy()
    return _release(_norm(x), 3)


@sfx("downlifter")
def downlifter(seed=0, dur_s=1.6, **k):
    t = _t(dur_s)
    p = t / dur_s
    air = _tv_band(_noise(len(t), seed + 34), lo=120, hi=lambda q: 9000 * (1 - q) + 350)
    tone = np.sin(2 * np.pi * np.cumsum(600 * 0.1 ** p) / SR)
    return _norm(_attack((0.7 * air + 0.35 * tone) * (1 - p) ** 1.6, 4))


@sfx("tension")
def tension(seed=0, dur_s=3.0, **k):
    """A shaking string-like cluster that builds and ends on its frame."""
    t = _t(dur_s)
    p = t / dur_s
    f = _root(k, 4, 165.0)
    r = _rng(seed + 35)
    trem = 0.6 + 0.4 * np.sin(2 * np.pi * np.cumsum(3 + 10 * p ** 2) / SR)
    cluster = sum(_saw(f * c * (1 + 0.02 * p * d), t, 18) for c, d in
                  zip([1, 1.059, 1.498, 2.0, 2.119], r.uniform(-1, 1, 5)))
    cluster = _tv_band(cluster, hi=lambda q: 600 + 5000 * q ** 2)
    air = _band(_noise(len(t), seed + 36), 1500, 9000) * p ** 3
    return _release(_norm((0.6 * cluster * trem + 0.4 * air) * p ** 1.5), 3)


@sfx("glitch")
def glitch(seed=0, dur_s=0.35, **k):
    """Digital stutter: slices of tones, crushed noise, repeats and gaps."""
    r = _rng(seed + 37)
    n = int(SR * dur_s)
    out = np.zeros(n)
    k0, prev = 0, None
    while k0 < n:
        m = min(n - k0, int(SR * r.uniform(0.008, 0.045)))
        tt = np.arange(m) / SR
        kind = r.randint(4)
        if kind == 0:
            seg = np.sign(np.sin(2 * np.pi * r.uniform(180, 3500) * tt)) * 0.6
        elif kind == 1:
            seg = np.round(_noise(m, r.randint(1 << 30)) * 3) / 3
        elif kind == 2 and prev is not None:
            seg = np.resize(prev, m)
        else:
            seg = np.zeros(m)
        out[k0:k0 + m] = seg
        prev, k0 = seg, k0 + m
    out = _band(_f32(out), 80, 12000)
    return _release(_norm(out * np.exp(-np.arange(n) / SR * 2.5), 0.75), 4)


@sfx("static")
def static(seed=0, dur_s=0.5, **k):
    t = _t(dur_s)
    r = _rng(seed + 38)
    crackle = (r.uniform(size=len(t)) > 0.996) * r.uniform(-1, 1, len(t)) * 3
    hiss = _band(_noise(len(t), seed + 39), 900, 6500)
    env = np.minimum(1, t / 0.01) * np.minimum(1, (dur_s - t) / 0.05)
    return _norm((0.6 * hiss + _band(_f32(crackle), 500, 8000)) * env, 0.75)


@sfx("rewind")
def rewind(seed=0, dur_s=1.0, **k):
    """Tape rewind chirp: a warbling squeal that rises."""
    t = _t(dur_s)
    p = t / dur_s
    f = 300 * 10 ** p * (1 + 0.25 * np.sin(2 * np.pi * 33 * t))
    tone = _saw(f, t, 10)
    noise = _tv_peak(_noise(len(t), seed + 40), lambda q: 600 * 10 ** q, 3)
    env = np.minimum(1, t / 0.04) * np.minimum(1, (dur_s - t) / 0.06)
    return _norm((0.5 * tone + 0.6 * noise) * env, 0.75)


def _record(seed, seconds):
    """A few seconds of 'music on a record' for the scratches to play."""
    t = _t(seconds)
    x = sum(np.sin(2 * np.pi * f * t) * (0.5 + 0.5 * np.sin(2 * np.pi * 2.2 * t + i))
            for i, f in enumerate([196, 247, 294, 392, 587]))
    return x * 0.3 + 0.7 * _band(_noise(len(t), seed), 200, 4000)


def _scratch(seed, rate, dur_s):
    t = _t(dur_s)
    src = _record(seed + 41, 2.0)
    pos = np.clip(0.6 * SR + np.cumsum(rate(t)), 0, len(src) - 2)
    x = np.interp(pos, np.arange(len(src)), src)
    speed = np.abs(rate(t))
    x = x * np.clip(speed / 1.2, 0, 1)
    return _norm(_band(_f32(x), 250, 6000), 0.8)


@sfx("vinyl_scratch")
def vinyl_scratch(seed=0, dur_s=0.55, **k):
    return _scratch(seed, lambda t: 2.4 * np.sin(2 * np.pi * (2 / dur_s) * t), dur_s)


@sfx("record_scratch")
def record_scratch(seed=0, dur_s=0.4, **k):
    """The comedy 'record stops' scratch: a fast pull back, then nothing."""
    return _scratch(seed, lambda t: np.where(t < 0.08, 1.0, -3.2 * np.exp(-(t - 0.08) * 9)), dur_s)


# ---------------------------------------------------------------- interface and notifications

def _fm_bell(t, fc, ratio=1.4, index=3.0, decay=2.2, seed=0):
    mod = index * np.exp(-t * 4) * np.sin(2 * np.pi * fc * ratio * t)
    return _attack(np.sin(2 * np.pi * fc * t + mod) * np.exp(-t * decay))


@sfx("ding")
def ding(seed=0, dur_s=1.6, **k):
    t = _t(dur_s)
    fc = _root(k, 32, 1318.5)
    return _norm(_fm_bell(t, fc) + 0.25 * _fm_bell(t, fc * 2.01, 1.4, 1.5, 3.5), 0.8)


@sfx("chime")
def chime(seed=0, dur_s=1.4, **k):
    t = _t(dur_s)
    fc = _root(k, 32, 1046.5)
    a = _fm_bell(t, fc, 1.4, 2, 3)
    b = _fm_bell(t, fc * 1.26, 1.4, 2, 3)
    shift = int(0.13 * SR)
    b = np.concatenate([np.zeros(shift), b[:-shift]])
    return _norm(a + 0.9 * b, 0.8)


@sfx("notify")
def notify(seed=0, **k):
    t = _t(0.45)
    fc = _root(k, 32, 1568.0)
    a = np.sin(2 * np.pi * fc * t) * np.exp(-t * 18)
    b = _attack(np.sin(2 * np.pi * fc * 1.5 * t) * np.exp(-t * 12))
    shift = int(0.09 * SR)
    b = np.concatenate([np.zeros(shift), b[:-shift]])
    return _norm(_attack(a + b), 0.75)


@sfx("coin")
def coin(seed=0, **k):
    t = _t(0.45)
    f = np.where(t < 0.07, 988.0, 1319.0)
    return _norm(_release(_attack(_square(f, t, 8) * np.where(t < 0.07, 1, np.exp(-(t - 0.07) * 7))), 60), 0.6)


@sfx("blip")
def blip(seed=0, **k):
    t = _t(0.08)
    return _norm(_attack(np.sin(2 * np.pi * 1200 * t) * np.exp(-t * 40), 2), 0.7)


@sfx("beep")
def beep(seed=0, dur_s=0.5, **k):
    """A steady 1 kHz censor beep."""
    return _norm(_release(_attack(np.sin(2 * np.pi * 1000 * _t(dur_s)), 5), 5), 0.6)


@sfx("tick")
def tick(seed=0, **k):
    t = _t(0.06)
    x = _band(_noise(len(t), seed + 42), 3000, 12000) * np.exp(-t * 400) \
        + _modal(t, [(4200, 0.6, 0.01), (6100, 0.3, 0.006)], seed)
    return _norm(x, 0.7)


@sfx("key")
def key(seed=0, **k):
    """One typewriter or mechanical keyboard key."""
    t = _t(0.12)
    j = 1 + 0.08 * _rng(seed).uniform(-1, 1)
    x = _band(_noise(len(t), seed + 43), 2500, 10000) * np.exp(-t * 350) \
        + 0.7 * np.sin(2 * np.pi * 180 * j * t) * np.exp(-t * 60) \
        + _modal(t, [(2600 * j, 0.35, 0.03)], seed)
    return _norm(x, 0.75)


@sfx("typing")
def typing(seed=0, dur_s=1.5, **k):
    r = _rng(seed + 44)
    times, at = [], 0.0
    while at < dur_s - 0.12:
        times.append(at)
        at += r.gamma(4, 0.028)
    gains = r.uniform(0.55, 1, len(times))
    return _norm(_scatter(int(SR * dur_s), times, key, seed, gains), 0.75)


@sfx("swipe")
def swipe(seed=0, dur_s=0.2, **k):
    t = _t(dur_s)
    x = _tv_peak(_noise(len(t), seed + 45), lambda p: 1200 + 2400 * p, 1.5) * np.sin(np.pi * t / dur_s)
    return _norm(x, 0.6)


@sfx("bubble")
def bubble(seed=0, **k):
    t = _t(0.15)
    f = 400 * 2.8 ** (t / 0.15)
    return _norm(_attack(np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 24), 2), 0.75)


@sfx("success")
def success(seed=0, **k):
    root = _root(k, 8, 523.25)
    t = _t(1.0)
    x = np.zeros(len(t))
    for i, m in enumerate([1, 1.26, 1.5, 2.0]):
        note = _pluck(root * m, 1.0 - 0.08 * i, seed + i, 0.997, 0.8)
        at = int(0.08 * i * SR)
        x[at:at + len(note)] += note[:len(x) - at]
    return _norm(x, 0.75)


@sfx("error")
def error(seed=0, **k):
    t = _t(0.32)
    gate = ((t < 0.12) | ((t > 0.18) & (t < 0.30))).astype(float)
    gate = np.convolve(gate, np.ones(int(0.003 * SR)) / int(0.003 * SR), "same")   # 3 ms edges
    return _norm(_release(_square(140, t, 25) * gate, 4), 0.6)


# ---------------------------------------------------------------- comedy

@sfx("boing")
def boing(seed=0, dur_s=0.7, **k):
    t = _t(dur_s)
    f = 170 * (1 + 0.4 * np.exp(-t * 4) * np.sin(2 * np.pi * 11 * t))
    ph = 2 * np.pi * np.cumsum(f) / SR
    return _norm(_attack((np.sin(ph) + 0.3 * np.sin(2 * ph)) * np.exp(-t * 3.2)), 0.8)


@sfx("slide_whistle")
def slide_whistle(seed=0, dur_s=0.9, direction="up", **k):
    t = _t(dur_s)
    p = t / dur_s
    p = p if direction == "up" else 1 - p
    f = (500 * 3.6 ** (0.5 - 0.5 * np.cos(np.pi * p))) * (1 + 0.015 * np.sin(2 * np.pi * 6 * t))
    tone = np.sin(2 * np.pi * np.cumsum(f) / SR)
    breath = _tv_peak(_noise(len(t), seed + 46), lambda q: float(np.interp(q, np.linspace(0, 1, len(f)), f)), 6)
    env = np.minimum(1, t / 0.03) * np.minimum(1, (dur_s - t) / 0.08)
    return _norm((tone + 0.25 * breath) * env, 0.7)


@sfx("rimshot")
def rimshot(seed=0, **k):
    """Ba-dum-tss."""
    from .sound import snare
    t = _t(1.4)
    x = np.zeros(len(t))
    tt = _t(0.3)
    tom = _sweep(190, 140, tt, 12) * np.exp(-tt * 14)
    cym = crash(seed, 1.1) * np.exp(-_t(1.1) * 1.5)
    for at, snd, g in [(0, snare(seed), 0.9), (0.16, tom, 0.8), (0.32, cym, 0.7)]:
        a = int(at * SR)
        x[a:a + len(snd)] += g * snd[:len(x) - a]
    return _norm(x, 0.85)


@sfx("honk")
def honk(seed=0, **k):
    t = _t(0.38)
    f = 330 * (1 - 0.05 * t / 0.38)
    x = _saw(f, t, 30) + _saw(f * 1.015, t, 30)
    x = _tv_peak(x, 1000, 2) + 0.6 * _tv_peak(x, 2400, 3)
    env = np.minimum(1, t / 0.015) * np.minimum(1, (0.38 - t) / 0.04)
    return _norm(np.tanh(2 * x * env), 0.7)


@sfx("squeak")
def squeak(seed=0, **k):
    t = _t(0.25)
    f = (2200 + 700 * np.sin(np.pi * t / 0.25)) * (1 + 0.04 * np.sin(2 * np.pi * 25 * t))
    env = np.sin(np.pi * t / 0.25) ** 0.7
    return _norm(np.sin(2 * np.pi * np.cumsum(f) / SR) * env, 0.6)


@sfx("crickets")
def crickets(seed=0, dur_s=2.5, **k):
    """Awkward silence."""
    n = int(SR * dur_s)
    r = _rng(seed + 47)

    def chirp(s, f):
        tt = _t(0.1)
        gate = np.maximum(0, np.sin(2 * np.pi * 50 * tt)) ** 2 * (tt < 0.08)
        return np.sin(2 * np.pi * f * tt) * gate * np.hanning(len(tt))
    x = np.zeros(n)
    for f, period, g in [(4500, 0.55, 1.0), (4850, 0.71, 0.6)]:
        at = r.uniform(0, period)
        while at < dur_s - 0.1:
            a = int(at * SR)
            c = chirp(0, f * r.uniform(0.99, 1.01))
            x[a:a + len(c)] += g * c[:n - a]
            at += period * r.uniform(0.9, 1.1)
    night = _band(_noise(n, seed + 48), 200, 3000) * 0.03
    return _norm(x + night, 0.5)


# ---------------------------------------------------------------- foley and body

@sfx("clap")
def clap(seed=0, **k):
    t = _t(0.3)
    r = _rng(seed + 49)
    x = np.zeros(len(t))
    for i in range(4):
        at = int((0.008 * i + r.uniform(0, 0.002)) * SR)
        burst = _band(_noise(int(0.04 * SR), seed + 50 + i), 900, 4200) * np.exp(-_t(0.04) * 160)
        x[at:at + len(burst)] += burst[:len(x) - at]
    x += 0.5 * _band(_noise(len(t), seed + 55), 900, 4000) * np.exp(-np.maximum(t - 0.025, 0) * 28) * (t > 0.025)
    return _norm(x, 0.85)


@sfx("snap")
def snap(seed=0, **k):
    t = _t(0.12)
    x = _band(_noise(len(t), seed + 56), 1800, 9000) * np.exp(-t * 160) \
        + _modal(t, [(2100, 0.5, 0.015), (300, 0.4, 0.01)], seed)
    return _norm(x, 0.85)


@sfx("footstep")
def footstep(seed=0, **k):
    t = _t(0.3)
    r = _rng(seed + 57)
    heel = _sweep(95, 55, t, 30) * np.exp(-t * 30)
    grit = (r.uniform(size=len(t)) > 0.985) * r.uniform(-1, 1, len(t)) * (t < 0.07)
    scuff = _band(_noise(len(t), seed + 58), 400, 3000) * np.exp(-t * 35)
    return _norm(heel + 0.5 * _band(_f32(grit), 600, 4000) + 0.35 * scuff, 0.8)


@sfx("heartbeat")
def heartbeat(seed=0, dur_s=0.9, **k):
    n = int(SR * dur_s)

    def beat(s):
        tt = _t(0.18)
        return _release(np.sin(2 * np.pi * 52 * tt) * np.exp(-tt * 22) * np.minimum(1, tt / 0.01), 30)
    times = []
    at = 0.0
    while at < dur_s - 0.2:
        times += [at, at + 0.28]
        at += 60 / 72.0
    gains = [1.0 if i % 2 == 0 else 0.7 for i in range(len(times))]
    return _norm(np.tanh(2 * _scatter(n, times, beat, seed, gains)), 0.85)


@sfx("applause")
def applause(seed=0, dur_s=3.0, **k):
    n = int(SR * dur_s)
    r = _rng(seed + 59)
    count = int(45 * dur_s)
    times = np.sort(r.uniform(0, dur_s - 0.05, count))
    env = lambda at: min(1, at / 0.35) * min(1, (dur_s - at) / 1.0)
    gains = [env(at) * r.uniform(0.4, 1) for at in times]

    def one(s):
        q = _rng(s)
        c = q.uniform(800, 2600)
        return _band(_noise(int(0.03 * SR), s), c * 0.6, c * 1.8) * np.exp(-_t(0.03) * 180)
    x = _scatter(n, times, one, seed + 300, gains)
    tt = _t(dur_s)
    bed = _band(_noise(n, seed + 60), 500, 5000) * np.minimum(1, tt / 0.35) * np.minimum(1, (dur_s - tt) / 1.0)
    return _norm(x + 0.25 * bed, 0.8)


def _walk(n, seed, step_s=0.25, lo=0.0, hi=1.0):
    """Smooth seeded random curve sampled per audio sample, between lo and hi."""
    r = _rng(seed)
    knots = max(2, int(n / (step_s * SR)) + 2)
    v = r.uniform(lo, hi, knots)
    return np.interp(np.arange(n), np.linspace(0, n, knots), v)


@sfx("wind")
def wind(seed=0, dur_s=4.0, **k):
    t = _t(dur_s)
    n = len(t)
    gust = _walk(n, seed + 61, 0.6, 0.25, 1.0)
    centre = _walk(n, seed + 62, 0.8, 250, 900)
    x = _tv_peak(_band(_noise(n, seed + 63), None, 2500), lambda p: float(centre[min(n - 1, int(p * (n - 1)))]), 1.6)
    low = _band(_noise(n, seed + 64), 30, 180)
    fade = np.minimum(1, t / 0.6) * np.minimum(1, (dur_s - t) / 0.8)
    return _norm((x + 0.4 * low) * gust * fade, 0.7)


@sfx("rain")
def rain(seed=0, dur_s=4.0, **k):
    n = int(SR * dur_s)
    r = _rng(seed + 65)
    times = np.sort(r.uniform(0, dur_s - 0.02, int(140 * dur_s)))

    def drop(s):
        q = _rng(s)
        tt = _t(0.02)
        return np.sin(2 * np.pi * q.uniform(1500, 5000) * tt) * np.exp(-tt * q.uniform(200, 500))
    drops = _scatter(n, times, drop, seed + 500, r.uniform(0.2, 1, len(times)))
    tt = _t(dur_s)
    bed = _band(_noise(n, seed + 66), 600, 9000)
    fade = np.minimum(1, tt / 0.5) * np.minimum(1, (dur_s - tt) / 0.8)
    return _norm((0.5 * bed + 0.5 * drops) * fade, 0.6)


@sfx("fire")
def fire(seed=0, dur_s=3.0, **k):
    n = int(SR * dur_s)
    r = _rng(seed + 67)
    tt = _t(dur_s)
    roar = _band(_noise(n, seed + 68), 40, 320) * _walk(n, seed + 69, 0.3, 0.4, 1.0)
    times = np.sort(r.uniform(0, dur_s - 0.03, int(28 * dur_s)))

    def pop_(s):
        q = _rng(s)
        g = _t(0.02)
        return _band(_noise(len(g), s), q.uniform(600, 1800), 6000) * np.exp(-g * q.uniform(250, 600))
    crackle = _scatter(n, times, pop_, seed + 700, r.uniform(0.2, 1, len(times)) ** 2)
    fade = np.minimum(1, tt / 0.4) * np.minimum(1, (dur_s - tt) / 0.6)
    return _norm((1.4 * roar + crackle) * fade, 0.7)


@sfx("rumble")
def rumble(seed=0, dur_s=3.0, **k):
    t = _t(dur_s)
    x = _band(_noise(len(t), seed + 70), 18, 120) * (0.6 + 0.4 * np.sin(2 * np.pi * 0.7 * t))
    fade = np.minimum(1, t / 0.5) * np.minimum(1, (dur_s - t) / 0.8)
    return _norm(np.tanh(2 * x) * fade, 0.85)


# ---------------------------------------------------------------- musical hits

@sfx("808")
def eight_oh_eight(seed=0, dur_s=1.4, **k):
    t = _t(dur_s)
    end = _root(k, 1, 41.2)
    end = end * 2 if end < 34 else end
    body = _sweep(end * 2.6, end, t, 30) * np.exp(-t * 1.8)
    click = _band(_noise(len(t), seed + 71), 1000, 6000) * np.exp(-t * 300)
    return _norm(_release(np.tanh(2.5 * body) + 0.2 * click, 30))


@sfx("gong")
def gong(seed=0, dur_s=4.0, **k):
    t = _t(dur_s)
    r = _rng(seed + 72)
    f = _root(k, 2, 98.0)
    ratios = [1, 1.52, 2.0, 2.48, 2.95, 3.6, 4.2, 4.9, 5.7, 6.6, 7.4, 8.5]
    x = np.zeros(len(t))
    for i, m in enumerate(ratios):
        swell = 1 - np.exp(-t / (0.05 + 0.06 * i))          # high partials bloom after the strike
        x += (1 / (1 + 0.4 * i)) * np.sin(2 * np.pi * f * m * (1 + 0.003 * r.uniform(-1, 1)) * t
                                          + r.uniform(0, 6.28)) * np.exp(-t / (3.2 / (1 + 0.15 * i))) * swell
    mallet = _band(_noise(len(t), seed + 73), 40, 400) * np.exp(-t * 25)
    return _norm(_release(_attack(x + 0.8 * mallet, 3), 400))


@sfx("stab")
def stab(seed=0, dur_s=0.5, chord="minor", **k):
    t = _t(dur_s)
    root = _root(k, 8, 329.6)
    third = 1.189 if chord == "minor" else 1.26
    x = sum(_saw(root * m * d, t, 14) for m in (1, third, 1.498, 2) for d in (1, 1.006))
    x = _tv_band(x, hi=lambda p: 4500 * (1 - p) + 700)
    env = np.minimum(1, t / 0.004) * (0.3 + 0.7 * np.exp(-t * 9)) * np.minimum(1, (dur_s - t) / 0.06)
    return _norm(np.tanh(1.5 * x * env), 0.8)


@sfx("pluck")
def pluck(seed=0, dur_s=1.2, **k):
    return _norm(_release(_pluck(_root(k, 8, 329.6), dur_s, seed, 0.996, 0.6), 60), 0.8)


# ---------------------------------------------------------------- catalogue

for _name, _group, _about, _peak, _dur in [
    ("kick", "drums", "Kick drum.", 0, 0.32),
    ("snare", "drums", "Snare drum.", 0, 0.2),
    ("hat", "drums", "Closed hi-hat.", 0, 0.06),
    ("impact", "impacts", "Low distorted hit with a crack; tune to the key.", 0, 1.4),
    ("whoosh", "transitions", "Air rush that peaks on its frame.", 0.7, 0.45),
    ("riser", "transitions", "Noise and tone build that stops dead on its frame; tune to the key.", 1.0, 1.6),
    ("shutter", "interface", "Camera shutter.", 0, 0.16),
    ("pop", "interface", "Pitched pop for an entrance.", 0, 0.09),
    ("click", "interface", "Short click.", 0, 0.03),
    ("sub_drop", "impacts", "Falling sub-bass; tune to the key.", 0, 1.0),
    ("swell", "transitions", "Reverse-reverb swell that ends on its frame.", 1.0, 0.8),
    ("boom", "impacts", "Cinematic sub boom with a room tail; tune to the key.", 0, 2.2),
    ("braam", "impacts", "Trailer brass cluster that opens and closes; tune to the key.", 0, 2.6),
    ("trailer_hit", "impacts", "Boom, metal clang and slam layered in a large room.", 0, 2.6),
    ("thud", "impacts", "Body or heavy object landing.", 0, 0.45),
    ("punch", "impacts", "Punch: low thump, meaty mid and a crack.", 0, 0.28),
    ("slap", "impacts", "Bright slap.", 0, 0.16),
    ("metal_hit", "impacts", "Struck metal bar with beating partials; tune to the key.", 0, 2.2),
    ("glass", "impacts", "Glass shattering into scattered shards.", 0, 1.1),
    ("wood", "impacts", "Single wooden knock.", 0, 0.3),
    ("knock", "impacts", "Three knocks on a door.", 0, 0.72),
    ("swish", "transitions", "Fast thin swish that peaks on its frame.", 0.6, 0.3),
    ("whip", "transitions", "Whip-pan air that snaps on its frame.", 0.85, 0.5),
    ("swoosh_deep", "transitions", "Heavy pass-by with a doppler rise and fall.", 0.55, 0.9),
    ("zip", "transitions", "Zipper that finishes on its frame.", 1.0, 0.35),
    ("crash", "musical", "Crash cymbal.", 0, 2.4),
    ("reverse_cymbal", "transitions", "Reversed crash that stops dead on its frame.", 1.0, 1.6),
    ("downlifter", "transitions", "Falling noise and tone after a hit.", 0, 1.6),
    ("tension", "transitions", "Trembling string cluster that builds to its frame; tune to the key.", 1.0, 3.0),
    ("glitch", "transitions", "Digital stutter of tones, crushed noise and repeats.", 0, 0.35),
    ("static", "transitions", "Radio static burst.", 0, 0.5),
    ("rewind", "transitions", "Tape rewind squeal.", 0, 1.0),
    ("vinyl_scratch", "transitions", "DJ scratch, back and forth.", 0, 0.55),
    ("record_scratch", "comedy", "Record-stop scratch for a freeze frame.", 0, 0.4),
    ("ding", "interface", "FM bell ding; tune to the key.", 0, 1.6),
    ("chime", "interface", "Two-note rising chime; tune to the key.", 0, 1.4),
    ("notify", "interface", "Phone notification, two quick pings.", 0, 0.45),
    ("coin", "interface", "Two-step square-wave pickup.", 0, 0.45),
    ("blip", "interface", "Short sine blip.", 0, 0.08),
    ("beep", "interface", "Steady 1 kHz censor beep (use dur_s).", 0, 0.5),
    ("tick", "interface", "Clock tick.", 0, 0.06),
    ("key", "interface", "One keyboard or typewriter key.", 0, 0.12),
    ("typing", "interface", "A run of typing (use dur_s).", 0, 1.5),
    ("swipe", "interface", "Soft finger swipe.", 0, 0.2),
    ("bubble", "interface", "Rising water bloop.", 0, 0.15),
    ("success", "interface", "Rising four-note pluck arpeggio; tune to the key.", 0, 1.0),
    ("error", "interface", "Two low buzzes.", 0, 0.32),
    ("boing", "comedy", "Spring boing.", 0, 0.7),
    ("slide_whistle", "comedy", "Slide whistle; direction up or down.", 0, 0.9),
    ("rimshot", "comedy", "Ba-dum-tss.", 0, 1.4),
    ("honk", "comedy", "Clown horn honk.", 0, 0.38),
    ("squeak", "comedy", "Rubber squeak.", 0, 0.25),
    ("crickets", "comedy", "Crickets for an awkward silence.", 0, 2.5),
    ("clap", "foley", "One hand clap.", 0, 0.3),
    ("snap", "foley", "Finger snap.", 0, 0.12),
    ("footstep", "foley", "One footstep on a hard floor.", 0, 0.3),
    ("heartbeat", "foley", "Heartbeat at 72 bpm (use dur_s for more beats).", 0, 0.9),
    ("applause", "foley", "Small crowd applause.", 0, 3.0),
    ("wind", "ambience", "Gusting wind bed.", 0, 4.0),
    ("rain", "ambience", "Rain bed with droplets.", 0, 4.0),
    ("fire", "ambience", "Crackling fire.", 0, 3.0),
    ("rumble", "ambience", "Low earthquake rumble.", 0, 3.0),
    ("808", "musical", "Long tuned 808 bass hit; tune to the key.", 0, 1.4),
    ("gong", "musical", "Gong with blooming high partials; tune to the key.", 0, 4.0),
    ("stab", "musical", "Chord stab (chord minor or major); tune to the key.", 0, 0.5),
    ("pluck", "musical", "Plucked string note; tune to the key.", 0, 1.2),
]:
    _info(_name, _group, _about, _peak, _dur)

# Synthesis options a cue may pass through to its sound.
OPTIONS = {"slide_whistle": {"direction": ("up", "down")}, "stab": {"chord": ("minor", "major")}}


# ---------------------------------------------------------------- per-cue processing

TREAT_KEYS = {"pitch", "reverse", "lowpass", "highpass", "reverb", "room", "width", "pan"}


def _pitch(x, semitones):
    if not semitones:
        return x
    ratio = 2 ** (semitones / 12.0)
    n = max(1, int(len(x) / ratio))
    return _f32(np.interp(np.arange(n) * ratio, np.arange(len(x)), x))


def treat(x, e, seed):
    """Apply a cue's pitch, reverse, filters, reverb, width and pan.

    `x` is mono or stereo float32. Returns (stereo (n, 2), length before the reverb tail), so
    the caller can land the right point of the sound on the cue's frame."""
    st = np.asarray(x, np.float32)
    if st.ndim == 1:
        st = np.stack([st, st], 1)
    if e.get("pitch"):
        st = np.stack([_pitch(st[:, c], e["pitch"]) for c in range(2)], 1)
    if e.get("reverse"):
        st = st[::-1].copy()
    if e.get("lowpass") or e.get("highpass"):
        st = np.stack([_band(st[:, c], e.get("highpass"), e.get("lowpass")) for c in range(2)], 1)
    width = float(e.get("width", 0) or 0)
    if width:
        # Decorrelate the sides with two short, different noise diffusers (mono-safe: mid untouched).
        mid = st.mean(1)
        side = (st[:, 0] - st[:, 1]) / 2
        diff = [_room_ir(0.025, seed + 5 + c, 9000) for c in range(2)]
        wide = (_conv(mid, diff[0])[:len(mid)] - _conv(mid, diff[1])[:len(mid)]) / 2
        side = side + 0.6 * width * _f32(wide)
        st = np.stack([mid + side, mid - side], 1)
    body = len(st)
    wet = float(e.get("reverb", 0) or 0)
    if wet:
        size = float(e.get("room", 1.2))
        irs = [_room_ir(size, seed + 31 + c) for c in range(2)]
        mono = st.mean(1).astype(np.float64)
        tails = np.stack([_conv(mono, ir) for ir in irs], 1)
        dry = np.pad(st, ((0, len(tails) - len(st)), (0, 0)))
        peak = float(np.abs(st).max()) / max(1e-9, float(np.abs(tails).max()))
        st = _f32(dry * (1 - 0.35 * wet) + wet * tails * peak * 0.8)
        # end the tail cleanly
        st = np.stack([_release(st[:, c], 30) for c in range(2)], 1)
    pan = float(e.get("pan", 0) or 0)
    if pan:
        st = st * np.array([min(1.0, 1 - pan), min(1.0, 1 + pan)], np.float32)
    return _f32(st), body


def peak_fraction(e):
    """Where in a cue's sound the given frame lands (0 = start, 1 = end)."""
    p = PEAK_AT.get(e.get("type"), 0.0)
    return 1 - p if e.get("reverse") and p else (1.0 if e.get("reverse") else p)
