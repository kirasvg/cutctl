"""Curves that pick colours by hue, saturation or brightness, as colourists do.

  {"type": "hue_curves",
   "hue_vs_sat": [[120, 0.4]],          greens at 40% of their saturation, other colours untouched
   "hue_vs_hue": [[30, 8]],             oranges turned 8 degrees towards yellow
   "hue_vs_lum": [[220, -0.1]],         blues a little darker
   "lum_vs_sat": [[0, 0.3], [0.3, 1]],  colour drained from the shadows
   "sat_vs_sat": [[0.8, 0.7], [0.4, 1]]}  only the loudest colours pulled back

Hues are degrees: red 0, orange 30, yellow 60, green 120, cyan 180, blue 240, magenta 300. A hue point reaches
`width` degrees to each side (30) and fades out; the brightness and saturation curves pass through their points
and stay level beyond them. Greys never move.
"""
import math

import numpy as np

LUMA = np.array([.299, .587, .114], np.float32)
HUE = {"hue_vs_hue": (0., -180, 180), "hue_vs_sat": (1., 0, 4), "hue_vs_lum": (0., -.5, .5)}
FLAT = {"lum_vs_sat": (1., 0, 4), "sat_vs_sat": (1., 0, 4)}
KEYS = tuple(HUE) + tuple(FLAT) + ("width",)
NAMES = {"red": 0, "orange": 30, "yellow": 60, "green": 120, "cyan": 180, "blue": 240, "purple": 275, "magenta": 300,
         "pink": 330, "skin": 22}
STEPS = 720


def problem(p):
    """Why the curves are not usable, or None."""
    width = p.get("width", 30)
    if type(width) not in (int, float) or not 5 <= width <= 120:
        return "hue_curves width is degrees, 5 to 120"
    given = [k for k in KEYS if k != "width" and k in p]
    if not given:
        return "hue_curves needs at least one of " + ", ".join(k for k in KEYS if k != "width")
    for key in given:
        _, lo, hi = (HUE.get(key) or FLAT[key])
        rows = p[key]
        top = 360 if key in HUE else 1
        unit = "[hue, amount] points; a hue is 0 to 360 or a name (%s)" % ", ".join(NAMES) if key in HUE \
            else "[position 0 to 1, amount] points"
        if not isinstance(rows, list) or not 1 <= len(rows) <= 24:
            return "%s takes 1 to 24 %s" % (key, unit)
        for r in rows:
            if not isinstance(r, list) or len(r) != 2:
                return "%s takes %s" % (key, unit)
            at = NAMES.get(r[0]) if key in HUE and isinstance(r[0], str) else r[0]
            if type(at) not in (int, float) or not 0 <= at <= top or type(r[1]) not in (int, float) \
                    or not math.isfinite(r[1]):
                return "%s takes %s" % (key, unit)
            if not lo <= r[1] <= hi:
                return "%s amount %g is outside %g to %g" % (key, r[1], lo, hi)
    return None


def _hue_table(rows, rest, width):
    """One value per half degree. Each point is a smooth bump; where bumps meet they share by nearness."""
    at = np.arange(STEPS) * 360. / STEPS
    total, weight = np.zeros(STEPS), np.zeros(STEPS)
    for where, amount in rows:
        where = NAMES[where] if isinstance(where, str) else where
        gap = np.abs((at - where + 180) % 360 - 180) / width
        bump = np.where(gap < 1, .5 + .5 * np.cos(np.pi * gap), 0)
        total += bump * (amount - rest)
        weight += bump
    return (rest + total / np.maximum(weight, 1)).astype(np.float32)


def _flat_table(rows):
    pts = sorted((float(a), float(b)) for a, b in rows)
    x, y = [a for a, _ in pts], [b for _, b in pts]
    at = np.linspace(0, 1, STEPS)
    if len(x) < 3:
        return np.interp(at, x, y).astype(np.float32)
    out = np.interp(at, x, y)
    n = STEPS // 24           # round the corners a little: a sharp bend shows as an edge in a gradient
    kernel = np.hanning(2 * n + 1)
    return np.convolve(np.pad(out, n, "edge"), kernel / kernel.sum(), "valid").astype(np.float32)


def apply(x, p):
    width = float(p.get("width", 30))
    rgb = np.clip(x, 0, 1).astype(np.float32)
    high, low = rgb.max(-1), rgb.min(-1)
    chroma = high - low
    luma = rgb @ LUMA
    shift = scale = lift = None
    if any(k in p for k in HUE):
        r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
        safe = np.where(chroma > 1e-5, chroma, 1)
        hue = np.where(high == r, ((g - b) / safe) % 6, np.where(high == g, (b - r) / safe + 2, (r - g) / safe + 4)) * 60
        pos = hue * (STEPS / 360.)
        i = pos.astype(np.int32) % STEPS
        f = pos - np.floor(pos)
        # Hue means little in near-greys: fade the curves in, or sensor noise turns into colour speckle.
        t = np.clip((chroma - .015) / .06, 0, 1)
        trust = t * t * (3 - 2 * t)

        def look(name):
            rest = HUE[name][0]
            table = _hue_table(p[name], rest, width)
            return rest + (table[i] * (1 - f) + table[(i + 1) % STEPS] * f - rest) * trust
        if "hue_vs_hue" in p:
            shift = np.radians(look("hue_vs_hue"))
        if "hue_vs_sat" in p:
            scale = look("hue_vs_sat")
        if "hue_vs_lum" in p:
            lift = look("hue_vs_lum")
    for name, axis in (("lum_vs_sat", luma), ("sat_vs_sat", chroma / np.maximum(high, 1e-5))):
        if name in p:
            k = _flat_table(p[name])[np.clip(axis * (STEPS - 1), 0, STEPS - 1).astype(np.int32)]
            scale = k if scale is None else scale * k
    out = rgb
    if shift is not None:
        # Turn colour about the grey axis; brightness stays where it was.
        c, s = np.cos(shift), np.sin(shift)
        third, root = (1 - c) / 3, s / math.sqrt(3)
        r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
        out = np.stack([(c + third) * r + (third - root) * g + (third + root) * b,
                        (third + root) * r + (c + third) * g + (third - root) * b,
                        (third - root) * r + (third + root) * g + (c + third) * b], -1)
        out += (luma - out @ LUMA)[..., None]
    if scale is not None:
        out = luma[..., None] + (out - luma[..., None]) * scale[..., None]
    if lift is not None:
        out = out + lift[..., None]
    return np.clip(out, 0, 1).astype(np.float32)
