"""Colour maths in OKLCH: palettes from footage, harmonies, and text colours that read.

OKLab/OKLCH (Bjorn Ottosson, 2020) is perceptually even: equal steps in L look equal,
and rotating hue at fixed L and C gives colours of equal visual weight. Contrast uses
WCAG 2 relative luminance.
"""
import math

import numpy as np


def _lin(c):
    c = np.asarray(c, np.float64)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _gam(c):
    c = np.clip(c, 0, 1)
    return np.where(c <= 0.0031308, 12.92 * c, 1.055 * c ** (1 / 2.4) - 0.055)


def rgb_to_oklch(rgb):
    r, g, b = _lin(rgb)
    l = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b
    m = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b
    s = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b
    l, m, s = np.cbrt(l), np.cbrt(m), np.cbrt(s)
    L = 0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s
    a = 1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s
    bb = 0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s
    return float(L), float(math.hypot(a, bb)), float(math.degrees(math.atan2(bb, a)) % 360)


def oklch_to_rgb(L, C, h):
    a, b = C * math.cos(math.radians(h)), C * math.sin(math.radians(h))
    l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s = (L - 0.0894841775 * a - 1.2914855480 * b) ** 3
    r = 4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s
    g = -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s
    bl = -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s
    return _gam(np.array([r, g, bl]))


def in_gamut_rgb(L, C, h):
    """Reduce chroma until the colour fits sRGB (keeps lightness and hue)."""
    for _ in range(30):
        a, b = C * math.cos(math.radians(h)), C * math.sin(math.radians(h))
        l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3
        m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3
        s = (L - 0.0894841775 * a - 1.2914855480 * b) ** 3
        lin = np.array([4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
                        -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
                        -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s])
        if lin.min() >= -1e-4 and lin.max() <= 1 + 1e-4:
            return _gam(lin)
        C *= 0.9
    return oklch_to_rgb(L, 0, h)


def hexc(rgb):
    return "#%02x%02x%02x" % tuple(int(round(v * 255)) for v in np.clip(rgb, 0, 1))


def luminance(rgb):
    return float(_lin(rgb) @ np.array([0.2126, 0.7152, 0.0722]))


def contrast(a, b):
    la, lb = luminance(a), luminance(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def dominant(pixels, k=5):
    """Main colours of an image (N x 3 floats), by median cut. Returns [(rgb, share)]."""
    from PIL import Image
    px = np.asarray(pixels, np.float32).reshape(-1, 3)
    n = int(math.sqrt(len(px)))
    img = Image.fromarray((px[:n * n].reshape(n, n, 3) * 255).astype(np.uint8))
    q = img.quantize(colors=k, method=Image.Quantize.MEDIANCUT)
    pal = q.getpalette()
    counts = sorted(q.getcolors(), reverse=True)
    tot = float(sum(c for c, _ in counts))
    return [(np.array(pal[3 * i:3 * i + 3], np.float32) / 255.0, c / tot) for c, i in counts]


def accent_hue(pixels):
    """The hue the picture leans towards, weighted by chroma (None if it's grey)."""
    best, wsum, ax, ay = None, 0.0, 0.0, 0.0
    for rgb, share in dominant(pixels, 6):
        L, C, h = rgb_to_oklch(rgb)
        w = share * C
        ax += w * math.cos(math.radians(h))
        ay += w * math.sin(math.radians(h))
        wsum += w
    if wsum < 0.01:
        return None
    return math.degrees(math.atan2(ay, ax)) % 360


def harmonies(h, L=0.75, C=0.15):
    """Named hue relationships around hue h, as in-gamut hex colours."""
    out = {}
    for name, offs in (("complementary", [180]), ("analogous", [-30, 30]), ("triadic", [120, 240]),
                       ("split", [150, 210])):
        out[name] = [hexc(in_gamut_rgb(L, C, (h + o) % 360)) for o in offs]
    return out


def text_color(bg_rgb, picture_px=None, minimum=4.5):
    """A text colour for this background: a harmonious accent if it reads, else white or ink.

    The accent is the complement of the picture's dominant hue, at whichever lightness
    (very light or very dark) contrasts more with the background.
    """
    bg = np.asarray(bg_rgb, np.float32)
    cands = []
    h = accent_hue(picture_px) if picture_px is not None else None
    if h is not None:
        for L in (0.93, 0.88, 0.3, 0.22):
            cands.append(("accent", in_gamut_rgb(L, 0.14, (h + 180) % 360)))
    cands += [("white", np.array([1.0, 1.0, 1.0])), ("ink", np.array([0.07, 0.07, 0.09]))]
    scored = [(contrast(c, bg), kind, c) for kind, c in cands]
    accents = [x for x in scored if x[1] == "accent" and x[0] >= minimum]
    pick = max(accents) if accents else max(scored)
    return hexc(pick[2]), round(pick[0], 2), pick[1]
