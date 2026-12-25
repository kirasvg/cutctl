"""Picture effects. Each takes a float32 HxWx3 frame in 0..1 and returns one.

Sizes are fractions of the frame width, so an edit renders the same at any scale.
Every numeric parameter accepts an animated value (see ease.val).
"""
import functools
import math

import numpy as np
from PIL import Image, ImageFilter

from .ease import EASE, val
from . import grading, huecurves, qualifier, sdr_transform, tiles

LUMA = np.array([0.299, 0.587, 0.114], np.float32)
FX = {}       # name -> function(x, p, c, state)
PARAMS = {}   # name -> allowed parameter names


def fx(name, *params):
    def reg(f):
        FX[name] = f
        PARAMS[name] = set(params)
        return f
    return reg


ROWS = {}     # name -> function that returns rows(strip, y0, y1): effects that need to know where a pixel is


def by_rows(name, *params):
    """Register an effect that works out its settings once per frame, then finishes any band of rows alone."""
    def reg(f):
        @functools.wraps(f)
        def whole(x, p, c, st):
            return _run_rows([f(x, p, c, st)], x)
        ROWS[name] = (f, whole)
        return fx(name, *params)(whole)
    return reg


def _run_rows(work, x):
    out = np.empty_like(x)

    def band(a, b):
        s = x[a:b]
        for f in work:
            s = f(s, a, b)
        out[a:b] = s
    tiles.strips(len(x), band)
    return out


def color(c):
    if isinstance(c, str):
        c = c.lstrip("#")
        return np.array([int(c[i:i + 2], 16) for i in (0, 2, 4)], np.float32) / 255.0
    return np.array(c, np.float32)


def to_u8(x):
    x = np.asarray(x)
    if x.ndim == 3 and x.dtype == np.float32 and x.size > 300000:
        return tiles.to_u8(x)
    return (np.clip(x, 0, 1) * 255 + 0.5).astype(np.uint8)


def _pil(x):
    return Image.fromarray(to_u8(x))


def _np(img):
    a = np.asarray(img)
    if a.ndim == 3 and a.dtype == np.uint8 and a.size > 300000:
        return tiles.to_float(a)
    return a.astype(np.float32) / 255.0


def affine(x, zoom=1.0, rot=0.0, dx=0.0, dy=0.0):
    """Zoom and rotate about the centre, then shift by (dx, dy) pixels."""
    if zoom == 1.0 and rot == 0.0 and dx == 0.0 and dy == 0.0:
        return x
    h, w = x.shape[:2]
    a = math.radians(rot)
    ca, sa = math.cos(a) / zoom, math.sin(a) / zoom
    ox, oy = w / 2.0 + dx, h / 2.0 + dy
    co = (ca, sa, w / 2.0 - ca * ox - sa * oy, -sa, ca, h / 2.0 + sa * ox - ca * oy)
    return _np(_pil(x).transform((w, h), Image.AFFINE, co, resample=Image.BILINEAR))


def smear(x, px, vertical=False, n=9):
    px = int(round(px))
    if px < 2:
        return x
    acc = np.zeros_like(x)
    for k in range(n):
        acc += np.roll(x, int(round((k / (n - 1.0) - 0.5) * px)), axis=0 if vertical else 1)
    return acc / n


@fx("transform", "zoom", "rotate", "x", "y")
def _transform(x, p, c, st):
    return affine(x, val(p.get("zoom"), c, 1.0), val(p.get("rotate"), c, 0.0),
                  val(p.get("x"), c, 0.0) * c.W, val(p.get("y"), c, 0.0) * c.H)


@fx("shake", "amount", "decay")
def _shake(x, p, c, st):
    amt = val(p.get("amount"), c, 0.012)
    if p.get("decay"):
        amt *= math.exp(-c.i / val(p["decay"], c))
    if amt < 1e-4:
        return x
    r = c.rng(11).uniform(-1, 1, 2)
    return affine(x, 1.0 + 2.2 * amt, 0.0, r[0] * amt * c.W, r[1] * amt * c.W)


@fx("whip", "frames", "direction", "distance")
def _whip(x, p, c, st):
    n = float(p.get("frames", 6))
    if c.i >= n:
        return x
    k = 1 - EASE["out_cubic"](c.i / n)
    d = p.get("direction", 1) * p.get("distance", 0.7) * c.W * k
    return smear(np.roll(x, int(d), axis=1), abs(d) * 0.9 + 0.12 * c.W * k)


@fx("grade_lgg", "domain", "lift", "gamma", "gain")
def _grade_lgg(x,p,c,st):
    grading.validate(p)
    return grading.lgg(x,**{name:val(p.get(name),c,values[0]) for name,values in grading.SPECS.items()})


@fx("grade_curves", "domain", "master", "red", "green", "blue")
def _grade_curves(x,p,c,st):
    grading.validate_tone(p)
    return grading.tone(x,**{name:p.get(name,grading.IDENTITY) for name in grading.CURVE_CHANNELS})


@fx("grade_hsl", "domain", "qualifier", "mode", "lift", "gamma", "gain")
def _grade_hsl(x,p,c,st):
    qualifier.validate(p)
    return qualifier.apply(x,p['qualifier'],mode=p.get('mode','grade'),**{name:val(p.get(name),c,values[0]) for name,values in grading.SPECS.items()})


@fx("grade", "exposure", "contrast", "saturation", "gamma", "warm", "teal", "temperature")
def _grade(x, p, c, st):
    # In-place float32 arithmetic on one working copy: same maths, a fraction of the allocations.
    x = x * np.float32(val(p.get("exposure"), c, 1.0))
    g = val(p.get("gamma"), c, 1.0)
    if g != 1.0:
        np.clip(x, 0, None, out=x)
        np.power(x, np.float32(g), out=x)
    k = val(p.get("contrast"), c, 1.0)
    if k != 1.0:
        x -= np.float32(0.5)
        x *= np.float32(k)
        x += np.float32(0.5)
    l = x @ LUMA
    sat = val(p.get("saturation"), c, 1.0)
    if sat != 1.0:
        x -= l[..., None]
        x *= np.float32(sat)
        x += l[..., None]
    warm, teal = val(p.get("warm"), c, 0.0), val(p.get("teal"), c, 0.0)
    if warm or teal:
        lc = np.clip(l, 0, 1)
        shadow = (1 - lc) ** 2
        light = lc * lc
        for ch, (a, b) in enumerate(zip((-teal, teal * 0.25, teal), (warm, warm * 0.35, -warm))):
            if a or b:
                x[..., ch] += shadow * np.float32(a) + light * np.float32(b)
    heat = val(p.get("temperature"), c, 0.0)
    if heat:        # white balance: every tone moves, brightness doesn't, so it works on dark shots where `warm` can't
        gain = np.array([1 + .22 * heat, 1 + .02 * heat, 1 - .3 * heat], np.float32)
        x *= gain / (gain @ LUMA)
    return np.clip(x, 0, 1, out=x)


@fx(sdr_transform.EFFECT, *sdr_transform.effect_properties())
def _grade_sdr(x, p, c, st):
    return sdr_transform.render(x, p)


@fx("bw", "contrast")
def _bw(x, p, c, st):
    l = np.clip(0.5 + ((x @ LUMA) - 0.5) * val(p.get("contrast"), c, 1.2), 0, 1)
    return np.repeat(l[..., None], 3, axis=2)


@fx("tint", "color", "amount")
def _tint(x, p, c, st):
    a = val(p.get("amount"), c, 0.5)
    return x * (1 - a) + x * color(p.get("color", "#ff2e88")) * a


@fx("invert", "amount")
def _invert(x, p, c, st):
    a = val(p.get("amount"), c, 1.0)
    return x * (1 - a) + (1 - x) * a


@fx("flash", "amount", "color")
def _flash(x, p, c, st):
    a = val(p.get("amount"), c)
    if a is None:  # default: a white pop that dies away in a few frames
        a = 0.9 * math.exp(-c.i / 1.6)
    a = min(1.0, max(0.0, a))
    return x if a <= 0.003 else x * (1 - a) + color(p.get("color", "#ffffff")) * a


@fx("rgb_split", "amount", "vertical")
def _rgb_split(x, p, c, st):
    px = int(round(val(p.get("amount"), c, 0.006) * c.W))
    vy = int(round(val(p.get("vertical"), c, 0.0) * c.W))
    if px == 0 and vy == 0:
        return x
    out = x.copy()
    out[..., 0] = np.roll(x[..., 0], (-vy, -px), axis=(0, 1))
    out[..., 2] = np.roll(x[..., 2], (vy, px), axis=(0, 1))
    return out


@fx("motion_blur", "amount", "vertical")
def _motion_blur(x, p, c, st):
    return smear(x, val(p.get("amount"), c, 0.05) * c.W, bool(p.get("vertical")))


@fx("hue_curves", *huecurves.KEYS)
def _hue_curves(x, p, c, st):
    return huecurves.apply(x, p)


@fx("blur", "radius")
def _blur(x, p, c, st):
    r = val(p.get("radius"), c, 0.01) * c.W
    if r < 0.5:
        return x
    img = _pil(x)
    small = img.resize((max(1, img.width // 4), max(1, img.height // 4)), Image.BILINEAR)
    return _np(small.filter(ImageFilter.GaussianBlur(r / 4.0)).resize(img.size, Image.BILINEAR))


REDACT_MODES = ("pixelate", "blur", "solid")


@fx("redact", "box", "track", "mode", "size", "color")
def _redact(x, p, c, st):
    """Hide a rectangle: a face, a number plate, a name. Animate `box`, or give `track`: one
    [shot frame, x, y, width, height] row per frame (`studio follow --shot` writes it)."""
    h, w = x.shape[:2]
    if "track" in p:
        rows = p["track"]
        frame = c.i + p.get("from_frame", 0)
        bx, by, bw, bh = min(rows, key=lambda r: abs(r[0] - frame))[1:]
    else:
        bx, by, bw, bh = val(p.get("box"), c)
    x0, y0 = max(0, int(math.floor(bx * w))), max(0, int(math.floor(by * h)))
    x1, y1 = min(w, int(math.ceil((bx + bw) * w))), min(h, int(math.ceil((by + bh) * h)))
    if x1 <= x0 or y1 <= y0:
        return x
    out = x.copy()
    part = x[y0:y1, x0:x1]
    mode = p.get("mode", "pixelate")
    if mode == "solid":
        out[y0:y1, x0:x1] = color(p.get("color", "#000000"))
        return out
    # Average into cells first in both modes: detail that is averaged away can't be sharpened back.
    cell = max(2, int(round(val(p.get("size"), c, .035) * w)))
    small = _pil(part).resize((max(1, round((x1 - x0) / cell)), max(1, round((y1 - y0) / cell))), Image.BOX)
    out[y0:y1, x0:x1] = _np(small.resize((x1 - x0, y1 - y0), Image.NEAREST if mode == "pixelate" else Image.BICUBIC))
    return out


def check_redact(p, c):
    """Why a redact effect is not usable, or None."""
    if p.get("mode", "pixelate") not in REDACT_MODES:
        return "redact mode must be " + ", ".join(REDACT_MODES)
    if "track" in p:
        rows = p["track"]
        if "box" in p or not isinstance(rows, list) or not rows or not all(
                isinstance(r, list) and len(r) == 5 and all(type(v) in (int, float) and math.isfinite(v) for v in r)
                and r[3] > 0 and r[4] > 0 for r in rows) or any(b[0] <= a[0] for a, b in zip(rows, rows[1:])):
            return "redact track must be [shot frame, x, y, width, height] rows in frame order, without a box"
        return None if val(p.get("size"), c, .035) >= .01 else "redact size below 0.01 leaves the content readable"
    try:
        for i in sorted({0, c.n // 2, max(0, c.n - 1)}):
            box = val(p.get("box"), c.local(i, c.n))
            if len(box) != 4 or not all(math.isfinite(float(v)) for v in box) or box[2] <= 0 or box[3] <= 0:
                return "redact needs a box [x, y, width, height] in frame fractions"
            if box[0] >= 1 or box[1] >= 1 or box[0] + box[2] <= 0 or box[1] + box[3] <= 0:
                return "redact box is outside the frame, so it hides nothing"
        if float(val(p.get("size"), c, .035)) < .01:
            return "redact size below 0.01 leaves the content readable"
    except (TypeError, ValueError, KeyError):
        return "redact needs a box [x, y, width, height] in frame fractions"
    return None


@fx("zoom_blur", "amount")
def _zoom_blur(x, p, c, st):
    amt = val(p.get("amount"), c, 0.08)
    if amt <= 0.002:
        return x
    img, acc = _pil(x), np.zeros_like(x)
    w, h = img.size
    for k in range(8):
        s = 1 + amt * k / 7.0
        co = (1 / s, 0, w / 2.0 - w / 2.0 / s, 0, 1 / s, h / 2.0 - h / 2.0 / s)
        acc += _np(img.transform(img.size, Image.AFFINE, co, resample=Image.BILINEAR))
    return acc / 8


@fx("glitch", "amount", "count", "chance")
def _glitch(x, p, c, st):
    r = c.rng(23)
    if r.uniform() > val(p.get("chance"), c, 1.0):
        return x
    h = x.shape[0]
    shift = max(1, int(val(p.get("amount"), c, 0.07) * c.W))
    out = x.copy()
    for _ in range(int(val(p.get("count"), c, 7))):
        y0, hh = r.randint(0, max(1, h - 8)), r.randint(max(2, h // 160), max(3, h // 14))
        out[y0:y0 + hh] = np.roll(x[y0:y0 + hh], int(r.randint(-shift, shift + 1)), axis=1)
    return out


@fx("vhs", "strength")
def _vhs(x, p, c, st):
    s = val(p.get("strength"), c, 1.0)
    h, w = x.shape[:2]
    r = c.rng(31)
    t = c.g / float(c.fps)
    l = (x @ LUMA)[..., None]
    ch = np.roll(smear(x - l, 0.017 * w * s, n=5), int(0.006 * w * s), axis=1)
    y = l + ch * 1.15
    y = y * (1 - 0.12 * s * (np.arange(h) % 4 < 2))[:, None, None]
    jit = (np.sin(np.arange(h) / 37.0 + t * 3.1) * 0.0023 * w * s).astype(int)
    for band in range(3):
        y0 = int((t * 211 + band * h / 3.0 + r.randint(0, 200)) % h)
        jit[y0:y0 + int(r.randint(h // 96, h // 27))] += int(r.randint(-30, 30) * w / 1080.0 * s)
    idx = (np.arange(w)[None, :] - jit[:, None]) % w
    y = np.take_along_axis(y, np.repeat(idx[..., None], 3, axis=2), axis=1)
    noise = r.standard_normal((h // 3 + 1, w // 3 + 1)).astype(np.float32)
    y = y + np.repeat(np.repeat(noise, 3, 0), 3, 1)[:h, :w, None] * 0.05 * s
    l2 = (y @ LUMA)[..., None]
    return np.clip((l2 + (y - l2) * 0.85) * 1.03 + 0.02, 0, 1)


@fx("echo", "decay")
def _echo(x, p, c, st):
    prev = st.get("echo")
    out = x if prev is None or prev.shape != x.shape else np.maximum(x, prev * min(0.55, val(p.get("decay"), c, 0.5)))
    st["echo"] = out
    return out


_GRAIN, _VIG = {}, {}


@by_rows("grain", "amount")
def _grain(x, p, c, st):
    h, w = x.shape[:2]
    key = (h, w, c.seed)
    if key not in _GRAIN:
        r = np.random.RandomState(c.seed + 3)
        _GRAIN[key] = [r.standard_normal((h // 2 + 1, w // 2 + 1)).astype(np.float32) for _ in range(8)]
    g, amount = _GRAIN[key][c.g % 8], val(p.get("amount"), c, 0.035)

    def rows(s, y0, y1):
        n = np.repeat(np.repeat(g[y0 // 2:(y1 + 1) // 2], 2, 0), 2, 1)[y0 % 2:y0 % 2 + y1 - y0, :w, None]
        return np.clip(s + n * amount, 0, 1)
    return rows


@by_rows("vignette", "amount")
def _vignette(x, p, c, st):
    h, w = x.shape[:2]
    if (h, w) not in _VIG:
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        r = np.sqrt(((xx - w / 2.0) / (w / 2.0)) ** 2 * 0.8 + ((yy - h / 2.0) / (h / 2.0)) ** 2)
        _VIG[(h, w)] = (np.clip(r, 0, 1.6) ** 2.2)[..., None]
    shade, amount = _VIG[(h, w)], val(p.get("amount"), c, 0.35)
    return lambda s, y0, y1: s * (1 - amount * shade[y0:y1])


# ---------------------------------------------------------------- film and lens finishing

def _gauss(x, radius_px):
    """Fast wide Gaussian blur: blur a quarter-size copy, scale it back up."""
    if radius_px < 0.5:
        return x
    img = _pil(x)
    k = 4 if radius_px > 8 else 2
    small = img.resize((max(1, img.width // k), max(1, img.height // k)), Image.BILINEAR)
    return _np(small.filter(ImageFilter.GaussianBlur(radius_px / k)).resize(img.size, Image.BILINEAR))


@fx("halation", "amount", "threshold", "radius", "color")
def _halation(x, p, c, st):
    """Film halation: bright areas bleed a red-orange glow (light scattering off the film base)."""
    thr = val(p.get("threshold"), c, 0.72)
    l = (x @ LUMA)[..., None]
    hi = np.clip((l - thr) / max(1e-3, 1 - thr), 0, 1)
    glow = _gauss(np.repeat(hi, 3, axis=2), val(p.get("radius"), c, 0.02) * c.W)
    tint = color(p.get("color", "#ff4a1c"))
    return np.clip(x + glow * tint * val(p.get("amount"), c, 0.6), 0, 1)


@fx("bloom", "amount", "threshold", "radius")
def _bloom(x, p, c, st):
    """Soft glow around highlights in their own colour (a diffusion filter / lens bloom)."""
    thr = val(p.get("threshold"), c, 0.65)
    l = (x @ LUMA)[..., None]
    hi = x * np.clip((l - thr) / max(1e-3, 1 - thr), 0, 1)
    glow = _gauss(hi, val(p.get("radius"), c, 0.03) * c.W)
    return 1 - (1 - x) * (1 - np.clip(glow * val(p.get("amount"), c, 0.8), 0, 1))  # screen


@fx("chromatic", "amount")
def _chromatic(x, p, c, st):
    """Lens chromatic aberration: red and blue scale slightly apart towards the frame edges."""
    amt = val(p.get("amount"), c, 0.004)
    if amt <= 1e-5:
        return x
    # Scale outwards only (red most, blue least) so no channel leaves a black edge.
    out = affine(x, 1 + amt)
    out[..., 0] = affine(x, 1 + 2 * amt)[..., 0]
    out[..., 2] = x[..., 2]
    return out


@fx("gate_weave", "amount", "film_fps")
def _gate_weave(x, p, c, st):
    """Projector gate weave: a small random offset that changes once per film frame."""
    amt = val(p.get("amount"), c, 0.0025) * c.W
    ffps = float(p.get("film_fps", 24))
    k = int(c.g / float(c.fps) * ffps)
    r = np.random.RandomState((c.seed * 7919 + k * 104729) % (2 ** 32))
    dx, dy = r.normal(0, 1, 2) * amt
    return affine(x, 1.0 + 2.5 * amt / c.W, 0.0, dx, dy * 0.6)


def _film_noise(g, seed, h, w):
    r = np.random.RandomState((seed * 31 + g * 977) % (2 ** 32))
    return r.standard_normal((h, w, 3)).astype(np.float32)


_NOISE = tiles.Noise(_film_noise)


@by_rows("film_grain", "amount", "size")
def _film_grain(x, p, c, st):
    """Per-channel grain that is strongest in the midtones, like a negative (not flat digital noise)."""
    h, w = x.shape[:2]
    sz = max(1, int(val(p.get("size"), c, 0.0015) * w))
    noise, amount = _NOISE.get(c.g, c.seed, h // sz + 1, w // sz + 1), val(p.get("amount"), c, 0.05)

    def rows(s, y0, y1):
        a = y0 // sz
        n = noise[a:(y1 - 1) // sz + 1]
        if sz > 1:
            n = np.repeat(np.repeat(n, sz, 0), sz, 1)[y0 - a * sz:y1 - a * sz]
        l = (s @ LUMA)[..., None]
        mid = 4 * l * (1 - l)  # 0 at black and white, 1 at mid grey
        return np.clip(s + n[:, :w] * (0.35 + 0.65 * mid) * amount, 0, 1)
    return rows


@fx("lens", "distortion", "vignette")
def _lens(x, p, c, st):
    """Barrel (+) or pincushion (-) distortion with natural cos^4 falloff."""
    k = val(p.get("distortion"), c, 0.06)
    h, w = x.shape[:2]
    key = ("lens", h, w, round(k, 4))
    if key not in _VIG:
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        nx, ny = (xx - w / 2) / (w / 2), (yy - h / 2) / (w / 2)
        r2 = nx * nx + ny * ny
        f = 1 + k * r2
        if k > 0:  # barrel: zoom in just enough that the corners stay inside the picture
            f = f / (1 + k * float(r2.max()))
        _VIG[key] = (np.clip(nx * f * (w / 2) + w / 2, 0, w - 1).astype(np.int32),
                     np.clip(ny * f * (w / 2) + h / 2, 0, h - 1).astype(np.int32),
                     (1 / (1 + r2 * 0.6)) ** 2)
    sx, sy, fall = _VIG[key]
    v = val(p.get("vignette"), c, 0.5)
    out = np.empty_like(x)

    def rows(a, b):
        out[a:b] = x[sy[a:b], sx[a:b]] * (1 - v + v * fall[a:b, :, None])
    tiles.strips(h, rows)
    return out


@fx("light_leak", "amount", "speed", "color")
def _light_leak(x, p, c, st):
    """Drifting warm light leaks from the frame edge (procedural, seeded), added on top."""
    h, w = x.shape[:2]
    t = c.g / float(c.fps) * val(p.get("speed"), c, 0.25)
    r = np.random.RandomState(c.seed + 11)
    yy, xx = np.mgrid[0:h // 8 + 1, 0:w // 8 + 1].astype(np.float32)
    xx, yy = xx / (w / 8.0), yy / (w / 8.0)
    acc = np.zeros_like(xx)
    for k in range(3):
        cx = 1.1 + 0.25 * math.sin(t * (0.7 + 0.3 * k) + r.uniform(0, 6)) - 1.25 * (k == 1)
        cy = (h / float(w)) * (0.2 + 0.6 * (0.5 + 0.5 * math.sin(t * (0.5 + 0.2 * k) + r.uniform(0, 6))))
        acc += np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (0.08 + 0.05 * k))
    leak = _np(Image.fromarray((np.clip(acc, 0, 1) * 255).astype(np.uint8)).resize((w, h), Image.BILINEAR))
    leak = leak[..., None] if leak.ndim == 2 else leak[..., :1]
    col = color(p.get("color", "#ff8a3d"))
    return 1 - (1 - x) * (1 - np.clip(leak * col * val(p.get("amount"), c, 0.5), 0, 1))


# ---------------------------------------------------------------- LUTs

_LUTS = {}


def read_cube(path):
    """Parse a .cube 3D LUT. Returns (size, table[r][g][b] -> rgb as an array of shape (n,n,n,3))."""
    if path in _LUTS:
        return _LUTS[path]
    n, rows, lo, hi = None, [], [0.0, 0.0, 0.0], [1.0, 1.0, 1.0]
    with open(path) as f:
        for line in f:
            t = line.strip().split()
            if not t or t[0].startswith("#") or t[0] == "TITLE":
                continue
            if t[0] == "LUT_3D_SIZE":
                n = int(t[1])
            elif t[0] == "DOMAIN_MIN":
                lo = [float(v) for v in t[1:4]]
            elif t[0] == "DOMAIN_MAX":
                hi = [float(v) for v in t[1:4]]
            elif len(t) == 3:
                try:
                    rows.append([float(v) for v in t])
                except ValueError:
                    pass
    if not n or len(rows) != n ** 3:
        raise ValueError("not a 3D .cube LUT: %s" % path)
    # .cube order: red changes fastest, then green, then blue
    tab = np.array(rows, np.float32).reshape(n, n, n, 3).transpose(2, 1, 0, 3)
    _LUTS[path] = (n, tab, np.array(lo, np.float32), np.array(hi, np.float32))
    return _LUTS[path]


def apply_cube(x, path):
    n, tab, lo, hi = read_cube(path)
    q = np.clip((x - lo) / (hi - lo), 0, 1) * (n - 1)
    i0 = np.floor(q).astype(np.int32)
    i0 = np.minimum(i0, n - 2)
    f = q - i0
    r0, g0, b0 = i0[..., 0], i0[..., 1], i0[..., 2]
    fr, fg, fb = f[..., 0:1], f[..., 1:2], f[..., 2:3]
    out = 0
    for dr in (0, 1):
        for dg in (0, 1):
            for db in (0, 1):
                wgt = (fr if dr else 1 - fr) * (fg if dg else 1 - fg) * (fb if db else 1 - fb)
                out = out + wgt * tab[r0 + dr, g0 + dg, b0 + db]
    return out


@fx("lut", "file", "amount")
def _lut(x, p, c, st):
    """Apply a .cube 3D LUT (trilinear), mixed by amount."""
    a = val(p.get("amount"), c, 1.0)
    y = apply_cube(np.clip(x, 0, 1), p["file"])
    return x * (1 - a) + y * a


def write_cube(path, effects, size=33, title="studio grade"):
    """Bake a chain of colour-only effects (grade, bw, tint, invert, lut) into a .cube LUT."""
    from .ease import Ctx
    g = np.linspace(0, 1, size, dtype=np.float32)
    b, gg, r = np.meshgrid(g, g, g, indexing="ij")  # red fastest in the file
    lattice = np.stack([r, gg, b], -1).reshape(1, -1, 3)
    c = Ctx(0, 1, 0, 25, None, lattice.shape[1], 1, 1)
    out = lattice.copy()
    for e in effects:
        if e["type"] not in COLOR_ONLY:
            continue
        if e.get('within'):raise ValueError('an effect inside a shape (within) cannot become a LUT: a LUT changes the whole frame')
        if e['type']=='grade_hsl':raise ValueError('grade_hsl LUT export is unsupported; inspect/render its colour-domain mask instead of silently omitting it')
        if e['type']=='grade_lgg':
            grading.validate(e)
            if set(e)&{'from_frame','to_frame'} or any(isinstance(v,dict) or isinstance(v,list) and any(isinstance(item,dict) for item in v) for k,v in e.items() if k in grading.SPECS):
                raise ValueError('grade_lgg LUT export requires static unwindowed parameters')
        if e['type']=='grade_curves':
            grading.validate_tone(e)
            if set(e)&{'from_frame','to_frame'}:raise ValueError('grade_curves LUT export requires an unwindowed effect')
        out = FX[e["type"]](out, e, c, {})
    with open(path, "w") as f:
        f.write('TITLE "%s"\nLUT_3D_SIZE %d\n' % (title, size))
        for v in out.reshape(-1, 3):
            f.write("%.6f %.6f %.6f\n" % tuple(np.clip(v, 0, 1)))
    return path


COLOR_ONLY = {"grade", "hue_curves", "grade_lgg", "grade_curves", "grade_hsl", "bw", "tint", "invert", "lut"}


COMMON = {"id", "type", "from_frame", "to_frame", "within"}


# Effects whose own function gives the same pixels on a band of rows as on the whole frame.
PIXEL = {name: FX[name] for name in ("grade", "grade_lgg", "grade_curves", "grade_hsl", "hue_curves", "bw", "tint", "invert", "flash", "lut")}


def _rows(p, x, lc, state):
    """This effect as rows(strip, y0, y1), or None when it needs the whole frame (or was replaced)."""
    name = p["type"]
    if name in ROWS and FX[name] is ROWS[name][1]:
        return ROWS[name][0](x, p, lc, state)
    if name in PIXEL and FX[name] is PIXEL[name]:
        return lambda s, y0, y1: PIXEL[name](s, p, lc, state)


def apply(effects, x, c, st, subject=None):
    """Neighbouring effects that work row by row share one trip through the frame."""
    waiting = []
    split = x.dtype == np.float32 and x.shape[0] >= 3 * tiles.ROWS
    for k, p in enumerate(effects or []):
        if c.i < p.get("from_frame", 0) or c.i >= p.get("to_frame", 10 ** 9):
            continue
        lc = c.local(c.i - p.get("from_frame", 0), min(c.n, p.get("to_frame", c.n)) - p.get("from_frame", 0))
        rows = _rows(p, x, lc, st.setdefault(k, {})) if split and not p.get("within") else None
        if rows:
            waiting.append(rows)
            continue
        if waiting:
            x, waiting = _run_rows(waiting, x), []
        if p.get("within"):
            # Only inside a shape (which may follow a face or an object): the rest of the frame stays as it was.
            from . import layerfx
            a = layerfx.alpha(p["within"], lc, (0, 0, x.shape[1], x.shape[0]), subject)[..., None]
            if a.max() > 0:
                done = FX[p["type"]](x.copy(), {q: v for q, v in p.items() if q != "within"}, lc, st.setdefault(k, {}))
                x = x + (done - x) * a
            continue
        x = FX[p["type"]](x, p, lc, st.setdefault(k, {}))
    return _run_rows(waiting, x) if waiting else x


# Registered here so all consumers see the same effect registry.
from . import stylize
for _name, (_function, _params) in stylize.FUNCTIONS.items():
    fx(_name, *_params)(_function)


from . import motion
fx("datamosh","block","amount","mode")(motion.datamosh)
