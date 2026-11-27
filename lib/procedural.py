"""Procedural backgrounds: animated, seeded, resolution-independent maths. No assets.

background: {"noise":   {"colors": ["#1a1033", "#ff2e88", "#ffe600"], "scale": 3, "speed": 0.3}}
            {"rays":    {"colors": ["#ffe600", "#ff9a00"], "count": 18, "speed": 12, "center": [0.5, 0.4]}}
            {"stripes": {"colors": ["#111111", "#ff2e88"], "width": 0.08, "angle": 30, "speed": 0.15}}
            {"dots":    {"color": "#ffffff", "bg": "#101018", "spacing": 0.06, "size": 0.35, "pulse": true}}
            {"grid":    {"color": "#ff2e88", "bg": "#0b0618", "horizon": 0.42, "speed": 0.6}}
Each is drawn per frame from time t, so any frame renders on its own.
"""
import math

import numpy as np

KINDS = ("noise", "rays", "stripes", "dots", "grid")


def _col(c):
    c = c.lstrip("#")
    return np.array([int(c[i:i + 2], 16) for i in (0, 2, 4)], np.float32) / 255.0


def _ramp(v, colors):
    """Map v in 0..1 through a list of colours."""
    cs = [_col(c) for c in colors]
    if len(cs) == 1:
        return np.broadcast_to(cs[0], v.shape + (3,)).copy()
    x = np.clip(v, 0, 1) * (len(cs) - 1)
    i = np.minimum(x.astype(np.int32), len(cs) - 2)
    f = (x - i)[..., None]
    lo = np.stack(cs)[i]
    hi = np.stack(cs)[i + 1]
    return lo * (1 - f) + hi * f


def _smooth(t):
    return t * t * (3 - 2 * t)


def _value_noise(h, w, scale, seed, t):
    """Smooth 2D value noise that drifts through time (time blends two lattices)."""
    out = np.zeros((h, w), np.float32)
    amp, tot = 1.0, 0.0
    for o in range(4):
        sc = scale * (2 ** o)
        k = int(math.floor(t))
        ft = _smooth(t - k)
        layers = []
        for kk in (k, k + 1):
            r = np.random.RandomState((seed * 9973 + o * 131 + kk * 7919) % (2 ** 32))
            gy, gx = int(math.ceil(sc * h / float(w))) + 2, int(math.ceil(sc)) + 2
            lat = r.uniform(0, 1, (gy, gx)).astype(np.float32)
            ys = np.linspace(0, sc * h / float(w), h, dtype=np.float32)
            xs = np.linspace(0, sc, w, dtype=np.float32)
            y0, x0 = ys.astype(np.int32), xs.astype(np.int32)
            fy, fx_ = _smooth(ys - y0)[:, None], _smooth(xs - x0)[None, :]
            a = lat[y0][:, x0]
            b = lat[y0][:, x0 + 1]
            c = lat[y0 + 1][:, x0]
            d = lat[y0 + 1][:, x0 + 1]
            layers.append((a * (1 - fx_) + b * fx_) * (1 - fy) + (c * (1 - fx_) + d * fx_) * fy)
        out += amp * (layers[0] * (1 - ft) + layers[1] * ft)
        tot += amp
        amp *= 0.5
    return out / tot


def frame(bg, W, H, t, seed):
    """One background frame (float32 HxWx3) at time t seconds."""
    kind = next(k for k in KINDS if k in bg)
    p = bg[kind]
    if kind == "noise":
        h, w = max(2, H // 6), max(2, W // 6)
        v = _value_noise(h, w, p.get("scale", 3.0), seed, t * p.get("speed", 0.3))
        v = (v - 0.25) / 0.5  # value noise sits around 0.25..0.75
        small = _ramp(v, p.get("colors", ["#120a2a", "#5b2a86", "#ff2e88"]))
        from PIL import Image
        img = Image.fromarray((np.clip(small, 0, 1) * 255).astype(np.uint8)).resize((W, H), Image.BICUBIC)
        return np.asarray(img, np.float32) / 255.0
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    if kind == "rays":
        cx, cy = p.get("center", [0.5, 0.4])
        ang = np.arctan2(yy - cy * H, xx - cx * W) + math.radians(p.get("speed", 12) * t)
        v = (np.sin(ang * p.get("count", 18) / 2.0) > 0).astype(np.float32)
        r = np.hypot(xx - cx * W, yy - cy * H) / float(max(W, H))
        cols = p.get("colors", ["#ffe600", "#ff9a00"])
        img = _ramp(v, cols)
        return img * (1 - 0.35 * np.clip(r, 0, 1))[..., None]
    if kind == "stripes":
        a = math.radians(p.get("angle", 30))
        d = (xx * math.cos(a) + yy * math.sin(a)) / W + p.get("speed", 0.15) * t
        v = ((d / p.get("width", 0.08)) % 2 < 1).astype(np.float32)
        return _ramp(v, p.get("colors", ["#111111", "#ff2e88"]))
    if kind == "dots":
        sp = p.get("spacing", 0.06) * W
        gx, gy = (xx % sp) - sp / 2, (yy % sp) - sp / 2
        size = p.get("size", 0.35)
        if p.get("pulse", True):
            ci, cj = np.floor(xx / sp), np.floor(yy / sp)
            size = size * (0.6 + 0.4 * np.sin(t * 3 + (ci + cj) * 0.5))
        r = np.hypot(gx, gy) / sp
        v = np.clip((size - r) * sp * 0.5, 0, 1)
        return _col(p.get("bg", "#101018")) * (1 - v[..., None]) + _col(p.get("color", "#ffffff")) * v[..., None]
    # grid: a perspective floor grid scrolling towards the viewer
    hz = p.get("horizon", 0.42) * H
    below = yy > hz
    z = np.where(below, (H - hz) / np.maximum(yy - hz, 1.0), 0)
    x3 = (xx - W / 2) / W * z
    zz = z + p.get("speed", 0.6) * t * 4
    across = (x3 * 8) % 1
    line = (np.minimum(across, 1 - across) * W / 8 / np.maximum(z, 1e-3) < 2.5) | (np.abs(zz % 1 - 0.5) > 0.45)
    fade = np.clip(1.5 / np.maximum(z, 1e-3), 0, 1)
    v = (line & below).astype(np.float32) * fade
    sky = np.clip(1 - (hz - yy) / hz, 0, 1) * (~below)
    base = _col(p.get("bg", "#0b0618"))
    glow = _col(p.get("color", "#ff2e88"))
    return np.clip(base + glow * v[..., None] + glow * 0.35 * (sky ** 4)[..., None], 0, 1)
