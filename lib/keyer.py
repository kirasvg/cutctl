"""Green and blue screen: take the screen out, keep soft edges, and clean its colour off the person.

  "chroma_key": true                                        green or blue, found by itself
  "chroma_key": {"screen": "green", "strength": 0.5, "spill": 1, "region": {"shape": "rect", "box": [...]}}

The screen is measured where it is, not assumed to be one flat colour: a small map of the screen around the
person is filled in behind them, so uneven light and soft shadows still come out clean. Each edge pixel is then
split into person and screen, which is what keeps hair and motion blur soft without a green rim.
"""
import math

import numpy as np
from PIL import Image, ImageFilter

KEYS = {"screen", "strength", "spill", "region"}
SCREENS = ("auto", "green", "blue")
CHANNEL = {"green": 1, "blue": 2}
MAP_SIDE = 96         # the screen map is this many pixels on its long side


class NoScreen(ValueError):
    pass


def normal(spec):
    """The settings with defaults filled in, or None when a shot has no key."""
    if not spec:
        return None
    spec = {} if spec is True else spec
    return {"screen": spec.get("screen", "auto"), "strength": float(spec.get("strength", .5)),
            "spill": float(spec.get("spill", 1)), "region": spec.get("region")}


def problem(spec):
    """Why a chroma_key is not usable, or None."""
    if spec is True or spec is False:
        return None
    if not isinstance(spec, dict) or set(spec) - KEYS:
        return "chroma_key is true, or takes " + ", ".join(sorted(KEYS))
    if spec.get("screen", "auto") not in SCREENS:
        return "chroma_key screen must be " + ", ".join(SCREENS)
    for name in ("strength", "spill"):
        v = spec.get(name, .5)
        if type(v) not in (int, float) or not math.isfinite(v) or not 0 <= v <= 1:
            return "chroma_key %s is a number from 0 to 1" % name
    return None


def _difference(x, k):
    others = [i for i in range(3) if i != k]
    return x[..., k] - np.maximum(x[..., others[0]], x[..., others[1]])


def detect(x):
    """'green' or 'blue' for a frame shot against a screen."""
    small = x[::max(1, x.shape[0] // 180), ::max(1, x.shape[1] // 180)]
    share = {}
    for name, k in CHANNEL.items():
        d = _difference(small, k)
        share[name] = float(((d > .1) & (d > .25 * small[..., k])).mean())
    best = max(share, key=share.get)
    if share[best] < .08:
        raise NoScreen("no green or blue screen found (at most %d%% of the frame is screen-coloured)"
                       % round(share[best] * 100))
    return best


def _shrink(a, size):
    return np.asarray(Image.fromarray(a.astype(np.float32), "F").resize(size, Image.BOX), np.float32)


def _screen_map(x, k):
    """The screen's own colour at every pixel, filled in behind the person from around them."""
    h, w = x.shape[:2]
    f = MAP_SIDE / float(max(w, h))
    size = max(4, round(w * f)), max(4, round(h * f))
    d = _difference(x, k)
    level = float(np.percentile(d, 95))
    sure = ((d > .55 * level) & (d > .3 * x[..., k])).astype(np.float32)
    weight = _shrink(sure, size)
    colour = np.stack([_shrink(x[..., c] * sure, size) for c in range(3)], -1)
    total, seen = np.zeros_like(colour), np.zeros_like(weight)
    # Near screen counts most; wider and wider blurs reach the middle of a large subject.
    for radius, share in ((1.5, 1.), (6, 1e-2), (20, 1e-4), (60, 1e-6)):
        def soft(a):
            return np.asarray(Image.fromarray(a, "F").filter(ImageFilter.GaussianBlur(radius)), np.float32)
        try:
            blurred = soft(weight), np.stack([soft(colour[..., c]) for c in range(3)], -1)
        except ValueError:      # Pillow without float blur: box means do the same job here
            n = max(1, int(radius))
            blurred = _box(weight, n), np.stack([_box(colour[..., c], n) for c in range(3)], -1)
        seen += share * blurred[0]
        total += share * blurred[1]
    filled = total / np.maximum(seen, 1e-12)[..., None]
    return np.stack([np.asarray(Image.fromarray(filled[..., c].astype(np.float32), "F").resize((w, h), Image.BILINEAR))
                     for c in range(3)], -1)


def _box(a, n):
    for axis in (0, 1):
        for _ in range(2):
            pad = [(0, 0), (0, 0)]
            pad[axis] = (n + 1, n)
            s = np.cumsum(np.pad(a, pad, "edge"), axis=axis, dtype=np.float64)
            hi = np.take(s, np.arange(2 * n + 1, s.shape[axis]), axis=axis)
            lo = np.take(s, np.arange(0, s.shape[axis] - 2 * n - 1), axis=axis)
            a = ((hi - lo) / (2 * n + 1)).astype(np.float32)
    return a


def pull(x, spec, state):
    """(the person with the screen's colour taken off, how solid they are) for one frame in 0..1."""
    screen = spec["screen"] if spec["screen"] != "auto" else state.setdefault("screen", None) or detect(x)
    state["screen"] = screen
    k = CHANNEL[screen]
    back = _screen_map(x, k)
    d, full = _difference(x, k), np.maximum(_difference(back, k), .04)
    a = 1 - d / full
    # Strength moves both ends in: more of the screen's grain and folds go, at the cost of the finest hair.
    low, high = .04 + .36 * spec["strength"], 1 - .02 - .16 * spec["strength"]
    solid = np.clip((a - low) / (high - low), 0, 1)
    solid = np.where(a >= high, 1, solid).astype(np.float32)
    part = np.clip(a, .12, 1)[..., None]
    person = np.where(part < .995, (x - (1 - part) * back) / part, x)
    person = np.clip(person, 0, 1)
    if spec["spill"]:
        others = [i for i in range(3) if i != k]
        limit = (person[..., others[0]] + person[..., others[1]]) / 2
        limit = np.maximum(limit, np.minimum(person[..., others[0]], person[..., others[1]]))
        over = np.clip(person[..., k] - limit, 0, None) * spec["spill"]
        person = person.copy()
        person[..., k] -= over
        person += (over * .3)[..., None]        # give the lost light back as grey, so skin doesn't darken
        person = np.clip(person, 0, 1)
    return person.astype(np.float32), solid
