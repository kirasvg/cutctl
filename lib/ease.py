"""Easing curves and animated values: the timing maths every effect and layer shares."""
import math


def _c(t):
    return 0.0 if t < 0 else 1.0 if t > 1 else float(t)


def _back(t, s=2.2):
    t = _c(t) - 1
    return t * t * ((s + 1) * t + s) + 1


def _elastic(t):
    t = _c(t)
    if t in (0.0, 1.0):
        return t
    return 2 ** (-9 * t) * math.sin((t * 10 - 0.75) * (2 * math.pi) / 3) + 1


def _inout(p):
    def f(t):
        t = _c(t)
        return 0.5 * (2 * t) ** p if t < 0.5 else 1 - 0.5 * (2 - 2 * t) ** p
    return f


EASE = {
    "linear": _c,
    "in_quad": lambda t: _c(t) ** 2, "out_quad": lambda t: 1 - (1 - _c(t)) ** 2, "inout_quad": _inout(2),
    "in_cubic": lambda t: _c(t) ** 3, "out_cubic": lambda t: 1 - (1 - _c(t)) ** 3, "inout_cubic": _inout(3),
    "in_expo": lambda t: 0.0 if _c(t) == 0 else 2 ** (10 * _c(t) - 10),
    "out_expo": lambda t: 1.0 if _c(t) == 1 else 1 - 2 ** (-10 * _c(t)),
    "out_back": _back, "out_elastic": _elastic,
}


class Ctx(object):
    """Where we are: i = frame within the shot or layer, n = its length, g = frame in the edit."""

    def __init__(self, i, n, g, fps, beat, W, H, seed, audio=None, tempo_clock=None):
        self.i, self.n, self.g, self.fps, self.beat = i, n, g, fps, beat
        self.W, self.H, self.seed = W, H, seed
        self.audio = audio
        self.tempo_clock = tempo_clock

    def local(self, i, n):
        return Ctx(i, n, self.g, self.fps, self.beat, self.W, self.H, self.seed, self.audio, self.tempo_clock)

    def rng(self, salt=0):
        import numpy as np
        return np.random.RandomState((self.seed * 1000003 + self.g * 7919 + salt * 104729) % (2 ** 32))


def spring(t, sp):
    """Progress 0 -> 1 of a damped spring released at t = 0 (closed form).

    stiffness k, damping c, mass m (defaults 170, 14, 1 feel like a confident UI spring).
    damping ratio z = c / (2 sqrt(k m)): z < 1 overshoots and rings, z = 1 settles
    fastest without overshoot, z > 1 creeps in. `velocity` is the initial speed in
    progress units per second.
    """
    k, c, m = float(sp.get("stiffness", 170)), float(sp.get("damping", 14)), float(sp.get("mass", 1))
    v0 = float(sp.get("velocity", 0.0))
    w0 = math.sqrt(k / m)
    z = c / (2 * math.sqrt(k * m))
    x0 = -1.0  # displacement from the target at release
    if z < 1:
        wd = w0 * math.sqrt(1 - z * z)
        x = math.exp(-z * w0 * t) * (x0 * math.cos(wd * t) + (v0 + z * w0 * x0) / wd * math.sin(wd * t))
    elif z == 1:
        x = math.exp(-w0 * t) * (x0 + (v0 + w0 * x0) * t)
    else:
        r1 = -w0 * (z - math.sqrt(z * z - 1))
        r2 = -w0 * (z + math.sqrt(z * z - 1))
        b = (v0 - r1 * x0) / (r2 - r1)
        a = x0 - b
        x = a * math.exp(r1 * t) + b * math.exp(r2 * t)
    return 1.0 + x


def bezier(pts, p):
    """Point at progress p along a quadratic or cubic Bezier (or a polyline of more points)."""
    p = 0.0 if p < 0 else 1.0 if p > 1 else p
    if len(pts) == 2:
        return [pts[0][k] + (pts[1][k] - pts[0][k]) * p for k in range(2)]
    if len(pts) == 3:
        a, b, c = pts
        return [(1 - p) ** 2 * a[k] + 2 * (1 - p) * p * b[k] + p * p * c[k] for k in range(2)]
    if len(pts) == 4:
        a, b, c, d = pts
        return [(1 - p) ** 3 * a[k] + 3 * (1 - p) ** 2 * p * b[k] + 3 * (1 - p) * p * p * c[k] + p ** 3 * d[k]
                for k in range(2)]
    seg = min(len(pts) - 2, int(p * (len(pts) - 1)))
    q = p * (len(pts) - 1) - seg
    return [pts[seg][k] + (pts[seg + 1][k] - pts[seg][k]) * q for k in range(2)]


def _wiggle(v, c):
    base = v.get("base", 0)
    amp = v["wiggle"]
    components = base if isinstance(base, (list, tuple)) else [base]
    amplitudes = amp if isinstance(amp, (list, tuple)) else [amp]*len(components)
    octaves = max(1, min(8, v.get("octaves", 1)))
    t = c.g/c.fps*v.get("freq", 2)

    def sample(index, salt):
        # Integer lattice hash. No random state to share across layers or renders.
        n = (index * 0x9e3779b9 + salt * 0x85ebca6b) & 0xffffffff
        n ^= n >> 16
        n = n * 0x7feb352d & 0xffffffff
        n ^= n >> 15
        return ((n * 0x846ca68b) & 0xffffffff)/0xffffffff*2-1

    result = []
    for k, b in enumerate(components):
        total, weight = 0., 0.
        for o in range(octaves):
            z = t * 2**o
            a = math.floor(z)
            f = z-a
            f = f*f*(3-2*f)
            salt = c.seed*7919+v.get("seed", 0)*101+o*53+k*103
            total += (sample(a, salt)*(1-f)+sample(a+1, salt)*f)*.5**o
            weight += .5**o
        result.append(b+amplitudes[k]*total/weight)
    return result if isinstance(base, (list, tuple)) else result[0]


def _audio_value(v, c):
    bus = (c.audio or {}).get(v["audio"])
    base = v.get("base", 0)
    if not bus:
        return base
    feature = v["feature"]
    rows = bus[feature]
    i = c.g
    if not 0 <= i < len(rows):
        return base
    start = max(0, i - int(v.get("smooth", 0)))
    decay = v.get("decay", 0)
    if feature == "onset" and decay:
        last = bus["last_onset"][start:i+1]
        value = sum(math.exp(-(g-hit)/decay) if hit >= 0 else 0
                    for g, hit in enumerate(last, start)) / len(last)
    else:
        value = float(rows[start:i+1].mean())
    return base + v.get("gain", 1)*value


def val(v, c, default=None):
    """Resolve a parameter for this frame.

    number                      constant
    {"from","to","ease","over","delay"}   eased move; `over` and `delay` in frames (default: whole shot)
    {"base","pulse","decay","every"}      base + pulse * exp(-frames_since_beat / decay), every N beats
    {"base","hit","decay"}                base + hit * exp(-frames_since_start / decay)
    {"base","wave","period","phase"}      base + wave * sin(2 pi (i / period + phase)): sway and bob
    [a, b]                      each item resolved
    """
    if v is None:
        return default
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, (list, tuple)):
        return [val(a, c) for a in v]
    if isinstance(v, dict):
        if "curve" in v:
            from .curves import evaluate
            return evaluate(v,c.i)
        if "audio" in v:
            return _audio_value(v, c)
        if "wiggle" in v:
            return _wiggle(v, c)
        if "spring" in v:
            sp = v["spring"]
            t = max(0.0, (c.i - sp.get("delay", 0)) / float(c.fps))
            f, to = sp.get("from", 0.0), sp.get("to", 1.0)
            if isinstance(f, (list, tuple)):
                return [f[k] + (to[k] - f[k]) * spring(t, sp) for k in range(len(f))]
            return f + (to - f) * spring(t, sp)
        if "path" in v:
            pts = v["path"]
            over = float(v.get("over", max(1, c.n - 1)))
            p = EASE[v.get("ease", "inout_cubic")]((c.i - v.get("delay", 0)) / over)
            return bezier(pts, p)
        if "from" in v:
            over = float(v.get("over", max(1, c.n - 1)))
            p = (c.i - v.get("delay", 0)) / over
            e = EASE[v.get("ease", "linear")](p)
            if isinstance(v["from"], (list, tuple)):  # a pair such as [x, y] moves together
                return [a + (b - a) * e for a, b in zip(v["from"], v["to"])]
            return v["from"] + (v["to"] - v["from"]) * e
        out = float(v.get("base", 0.0))
        if "wave" in v:
            period = float(v.get("period", c.fps))
            out += v["wave"] * math.sin(2 * math.pi * ((c.i - v.get("delay", 0)) / period + v.get("phase", 0)))
            return out
        if "pulse" in v:
            period = v.get("period") or (c.beat * v.get("every", 1) if c.beat else None)
            clock = getattr(c, 'tempo_clock', None)
            if clock is not None and not v.get('period'):
                ph = clock.tick_at_frame(c.g, c.fps, v.get('every', 1))[1]
            else:
                ph = (c.g % period) if period else c.i
            out += v["pulse"] * math.exp(-ph / float(v.get("decay", 2.5)))
        if "hit" in v:
            out += v["hit"] * math.exp(-c.i / float(v.get("decay", 3.0)))
        return out
    raise ValueError("not an animatable value: %r" % (v,))


VALUE_KEYS = {"from", "to", "ease", "over", "delay", "base", "pulse", "decay", "every", "period", "hit",
              "spring", "path", "wave", "phase"}

VALUE_KEYS.update({"audio", "feature", "gain", "smooth", "wiggle", "freq", "octaves", "seed"})

VALUE_KEYS.add('curve')
