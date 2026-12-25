"""Effects and canvas-aligned mattes for RGBA layers."""
from functools import lru_cache
import math

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from . import fx
from .ease import val

GEOMETRY = {"blur", "rgb_split", "glitch", "shake", "transform", "whip", "zoom_blur",
            "motion_blur", "chromatic", "echo", "pixelate", "kaleidoscope"}
EFFECTS = GEOMETRY | {"grade", "bw", "tint", "invert", "flash", "bloom", "halation", "lut"}
EFFECTS |= {"duotone", "posterize", "pixelate", "halftone", "sketch", "kaleidoscope"}

MASK_KEYS = {
    "rect": {"box", "radius", "rows"}, "ellipse": {"box", "rows"},
    "circle": {"at", "radius", "track", "frame", "size", "offset", "smooth"},
    "text": {"text", "font", "fit", "size", "at"},
    "subject": set(), "image": {"file"},
}


def sprite(image, effects, c, state):
    """Process spatial effects in premultiplied space, keeping colour-only effects out of alpha."""
    active = [(i, p, c.local(c.i - p.get("from_frame", 0),
               min(c.n, p.get("to_frame", c.n)) - p.get("from_frame", 0)))
              for i, p in enumerate(effects) if p.get("from_frame", 0) <= c.i < p.get("to_frame", c.n)]
    if not active:
        return image, 0
    pad = 0
    for _, p, lc in active:
        kind = p["type"]
        if kind in {"blur", "bloom", "halation"}:
            pad += 3 * abs(val(p.get("radius"), lc, .035)) * c.W + 4
        elif kind in {"rgb_split", "glitch", "motion_blur", "shake", "chromatic", "whip"}:
            pad += (2 * abs(val(p.get("amount"), lc, p.get("distance", .08))) +
                    abs(val(p.get("vertical"), lc, 0))) * c.W + 4
        elif kind in {"transform", "zoom_blur"}:
            pad += (max(0, val(p.get("zoom"), lc, 1) - 1) + abs(val(p.get("amount"), lc, .08))) * max(image.size)
            pad += abs(val(p.get("x"), lc, 0)) * c.W + abs(val(p.get("y"), lc, 0)) * c.H
            if val(p.get("rotate"), lc, 0):
                pad += max(image.size) / 2
    pad = min(max(c.W, c.H), math.ceil(pad))
    a = np.asarray(image, np.float32) / 255
    a = np.pad(a, ((pad, pad), (pad, pad), (0, 0))) if pad else a
    rgb = a[..., :3]
    coverage = np.repeat(a[..., 3:4], 3, axis=2)
    for idx, p, lc in active:
        kind = p["type"]
        if kind in GEOMETRY:
            premul = fx.FX[kind](rgb * coverage, p, lc, state.setdefault((idx, "rgb"), {}))
            coverage = np.clip(fx.FX[kind](coverage, p, lc, state.setdefault((idx, "alpha"), {})), 0, 1)
            rgb = np.divide(premul, coverage, out=np.zeros_like(premul), where=coverage > 1e-6)
        elif kind in {"bloom", "halation"}:
            premul = fx.FX[kind](rgb * coverage, p, lc, state.setdefault((idx, "rgb"), {}))
            coverage = np.maximum(coverage, np.max(premul, axis=2, keepdims=True))
            rgb = np.divide(premul, coverage, out=np.zeros_like(premul), where=coverage > 1e-6)
        else:
            rgb = fx.FX[kind](rgb, p, lc, state.setdefault((idx, "rgb"), {}))
    alpha = coverage.max(axis=2, keepdims=True)
    rgb = np.divide(rgb * coverage, alpha, out=np.zeros_like(rgb), where=alpha > 1e-6)
    return Image.fromarray(fx.to_u8(np.concatenate((rgb, alpha), axis=2)), "RGBA"), pad


@lru_cache(maxsize=12)
def _mask_file(path, w, h):
    with Image.open(path) as image:
        return image.convert("L").resize((w, h), Image.BILINEAR)


def _row(rows, i):
    """The tracked box at a frame: between two rows it moves in a straight line."""
    if i <= rows[0][0]:
        return rows[0][1:]
    for a, b in zip(rows, rows[1:]):
        if i <= b[0]:
            t = (i - a[0]) / float(b[0] - a[0])
            return [p + (q - p) * t for p, q in zip(a[1:], b[1:])]
    return rows[-1][1:]


def masks(spec):
    return spec if isinstance(spec, list) else [spec] if spec else []


def uses_subject(L):
    return any(m.get("shape") == "subject" for m in masks(L.get("mask")))


def alpha(spec, c, region, subject=None):
    """Return coverage for a canvas rectangle, evaluating mask timing in c."""
    from . import layers
    x, y, w, h = region
    combined = None
    for m in masks(spec):
        kind = m["shape"]
        r = max(0, val(m.get("feather"), c, 0) * c.W)
        pad = math.ceil(r * 3)
        left, top = x - pad, y - pad
        size = w + 2 * pad, h + 2 * pad
        if kind in {"image", "subject"}:
            src = _mask_file(m["file"], c.W, c.H) if kind == "image" else subject
            im = src.crop((left, top, left + size[0], top + size[1])) if src is not None else Image.new("L", size)
        else:
            im = Image.new("L", size)
            d = ImageDraw.Draw(im)
            if kind in {"rect", "ellipse"}:
                mx, my, mw, mh = _row(m["rows"], c.i) if m.get("rows") else val(m["box"], c)
                box = (round(mx*c.W)-left, round(my*c.H)-top,
                       round((mx+mw)*c.W)-left-1, round((my+mh)*c.H)-top-1)
                if box[0] <= box[2] and box[1] <= box[3] and kind == "ellipse":
                    d.ellipse(box, fill=255)
                elif box[0] <= box[2] and box[1] <= box[3]:
                    d.rounded_rectangle(box, radius=max(0, val(m.get("radius"), c, 0)*c.W), fill=255)
            elif kind == "circle":
                mx, my = m["_track"][min(c.i,len(m["_track"])-1)] if "_track" in m else val(m.get("at"), c, [.5, .5])
                rad = max(0, val(m["radius"], c) * c.W)
                if rad:
                    cx, cy = mx*c.W-left, my*c.H-top
                    d.ellipse((cx-rad, cy-rad, cx+rad, cy+rad), fill=255)
            elif kind == "text":
                L = {k: val(v, c) if k in {"fit", "size", "at"} else v
                     for k, v in m.items() if k in MASK_KEYS["text"]}
                placed = layers._placement(dict(L, type="text"), c)
                if placed:
                    glyph, gx, gy, _, _ = placed
                    im.paste(glyph.getchannel("A"), (gx-left, gy-top))
        if r:
            im = im.filter(ImageFilter.GaussianBlur(r)).crop((pad, pad, pad+w, pad+h))
        coverage = np.asarray(im, np.float32) / 255
        if m.get("invert"):
            coverage = 1 - coverage
        combined = coverage if combined is None else combined * coverage
    return combined


def exit_mask(L, c, x, y, w, h):
    out = L.get("out") or {}
    if out.get("type") != "wipe":
        return None
    frames = val(out.get("frames"), c, 4)
    left = c.n - 1 - c.i
    if frames <= 0 or left >= frames:
        return None
    keep = max(0, left / frames)
    direction = out.get("direction", "right")
    if direction == "right":
        box = [(x+w*(1-keep))/c.W, y/c.H, w*keep/c.W, h/c.H]
    elif direction == "left":
        box = [x/c.W, y/c.H, w*keep/c.W, h/c.H]
    elif direction == "down":
        box = [x/c.W, (y+h*(1-keep))/c.H, w/c.W, h*keep/c.H]
    else:
        box = [x/c.W, y/c.H, w/c.W, h*keep/c.H]
    return {"shape": "rect", "box": box}
