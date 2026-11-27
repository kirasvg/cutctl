"""Antialiased path drawing and seeded hand-drawn shapes."""
import json
import math
import zlib

import numpy as np
from PIL import Image, ImageDraw

from .ease import Ctx, val

SHAPES = {
    "underline": [(-1, .1), (-.45, -.08), (.2, .08), (1, 0)],
    "arrow": [(-1, .55), (0, .4), (.95, -.6), (.35, -.55), (.95, -.6), (.85, .05)],
    "zigzag": [(-1, .6), (-.5, -.6), (0, .6), (.5, -.6), (1, .6)],
    "cross": [(-.7, -.7), (.7, .7), (0, 0), (-.7, .7), (.7, -.7)],
    "sparkle": [(0, -1), (.16, -.16), (1, 0), (.16, .16), (0, 1), (-.16, .16), (-1, 0), (-.16, -.16), (0, -1)],
    "star": None, "circle": None, "spiral": None, "heart": None,
}


def _smooth(p):
    points = []
    for i, (a, b) in enumerate(zip(p, p[1:])):
        prev, after = p[max(0, i-1)], p[min(len(p)-1, i+2)]
        for t in np.linspace(0, 1, 12, endpoint=False):
            points.append(.5 * (2*a + (b-prev)*t + (2*prev-5*a+4*b-after)*t*t +
                               (3*a-prev-3*b+after)*t*t*t))
    return np.asarray([*points, p[-1]])


def geometry(L, c):
    if L["type"] == "path":
        p = np.asarray(val(L["points"], c), dtype=float) * [c.W, c.H]
        if L.get("closed"):
            p = np.vstack((p, p[0]))
        return _smooth(p) if L.get("smooth") else p
    shape = L.get("shape", "circle")
    turns = val(L.get("loops"), c, 1.12 if shape == "circle" else 2)
    t = np.linspace(0, 2 * math.pi * (turns if shape in {"circle", "spiral"} else 1), 80)
    if shape == "heart":
        xy = np.column_stack((np.sin(t)**3, -(13*np.cos(t)-5*np.cos(2*t)-2*np.cos(3*t)-np.cos(4*t))/17))
    elif shape in {"circle", "spiral", "star"}:
        if shape == "star":
            t = np.linspace(-math.pi/2, 3*math.pi/2, 11)
            r = np.where(np.arange(len(t)) % 2, .43, 1)
        else:
            r = np.linspace(.03, 1, len(t)) if shape == "spiral" else 1
        xy = np.column_stack((r*np.cos(t), r*np.sin(t)))
    else:
        xy = _smooth(np.asarray(SHAPES[shape]))
    p = xy * np.asarray(val(L.get("size"), c, [.35, .25])) * [c.W/2, c.H/2]
    boil = max(1, round(val(L.get("boil"), c, 2)))
    rand = Ctx(0, 1, (c.g-c.i) + c.i//boil*boil, c.fps, c.beat, c.W, c.H, c.seed)
    if "seed" in L:
        salt = round(val(L["seed"], c, 0))
    else:
        # No seed given: derive one from what the scribble is, so two scribbles don't wobble in unison.
        salt = zlib.crc32(json.dumps([shape, L.get("at"), L.get("size")], sort_keys=True).encode()) % 100003
    jitter = rand.rng(salt).uniform(-1, 1, (len(p), 2))
    # Smooth adjacent offsets so jitter reads as redrawn ink rather than a sawtooth.
    jitter = (np.roll(jitter, 1, axis=0) + 2*jitter + np.roll(jitter, -1, axis=0))/4
    return p + jitter * val(L.get("jitter"), c, .006) * c.W


def centre(p):
    return (p.min(axis=0) + p.max(axis=0)) / 2


def draw(L, c):
    from .layers import _rgba
    p = geometry(L, c)
    center = centre(p)
    width = max(0, val(L.get("width"), c, .008) * c.W)
    arrow = max(0, val((L.get("arrow") or {}).get("size"), c, .035) * c.W) if L.get("arrow") else 0
    distance = np.r_[0, np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))]
    length = distance[-1]
    trim = val(L.get("trim"), c, 1)
    if L["type"] == "scribble":
        duration = val(L.get("draw"), c, 0)
        trim = min(1, (c.i+1)/duration) if duration else 1
    a = np.clip(val(L.get("trim_start"), c, 0), 0, 1)*length
    b = np.clip(trim, 0, 1)*length
    if b <= a or not width:
        return None, c
    margin = math.ceil(width + arrow + 3)
    half = np.ceil(np.ptp(p, axis=0)/2).astype(int) + margin
    ss = 2
    image = Image.new("RGBA", tuple((2*half*ss).tolist()))
    d = ImageDraw.Draw(image)
    origin = center - half
    fill = _rgba(L.get("color", "#ffffff"))
    line_width = max(1, round(width*ss))

    def point(t):
        return np.array([np.interp(t, distance, p[:, k]) for k in (0, 1)])

    def mark(start, end):
        q = np.vstack((point(start), p[(distance > start) & (distance < end)], point(end)))
        coords = [tuple(v) for v in (q-origin)*ss]
        d.line(coords, fill=fill, width=line_width, joint="curve")
        if L.get("cap", "round") == "round":
            r = line_width/2
            for x, y in (coords[0], coords[-1]):
                d.ellipse((x-r, y-r, x+r, y+r), fill=fill)

    dash = val(L.get("dash"), c)
    if dash:
        on, off = np.asarray(dash)*c.W
        step = max(1., on+off)
        for begin in np.arange(math.floor(a/step)*step, b, step):
            end = min(b, begin+on)
            if end > max(begin, a):
                mark(max(begin, a), end)
    else:
        mark(a, b)
    if arrow:
        tip = point(b)
        tangent = tip - point(max(a, b-min(arrow, (b-a)/2)))
        norm = np.linalg.norm(tangent)
        if norm:
            direction = tangent/norm
            n = np.array([-direction[1], direction[0]])
            head = [tip, tip-arrow*direction+arrow*.45*n, tip-arrow*direction-arrow*.45*n]
            d.polygon([tuple((v-origin)*ss) for v in head], fill=fill)
    return image.resize(tuple((2*half).tolist()), Image.LANCZOS), c
