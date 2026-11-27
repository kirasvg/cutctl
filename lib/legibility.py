"""Is the text readable where it actually landed? Measured on the rendered pixels.

For a text layer we recover its exact coverage by drawing it on black and on white, then
compare luminance just inside its outline with luminance just outside it (WCAG 2 relative
luminance and contrast ratio). Low contrast along most of the outline means the words melt
into the picture. Faces come from Apple Vision.
"""
from copy import deepcopy

import numpy as np

from . import layers

LUM = np.array([0.2126, 0.7152, 0.0722], np.float32)


def rel_lum(rgb):
    c = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    return c @ LUM


def _box_mean(a, r):
    """Mean over a (2r+1)^2 window, via an integral image."""
    p = np.pad(a, r + 1, mode="edge").cumsum(0).cumsum(1)
    k = 2 * r + 1
    s = p[k:, k:] - p[:-k, k:] - p[k:, :-k] + p[:-k, :-k]
    return s[:a.shape[0], :a.shape[1]] / float(k * k)


def coverage(L, c, H, W, state=None, subject=None):
    """Alpha (0..1) of layer L at context c, recovered from black and white canvases."""
    blk = layers.draw(L, np.zeros((H, W, 3), np.float32), c, state=deepcopy(state), subject=subject)
    wht = layers.draw(L, np.ones((H, W, 3), np.float32), c, state=deepcopy(state), subject=subject)
    return np.clip(1.0 - (wht - blk).mean(2), 0, 1)


def edge_contrast(frame, alpha, r=1):
    """(share of outline with contrast ratio under 2:1, median ratio) or None if no text.

    Compares solid letter pixels with solid surrounding pixels a couple of pixels away,
    skipping the anti-aliased edge itself (blended pixels and 1 px offsets would otherwise
    understate contrast, especially at small sizes).
    """
    a = alpha > 0.5
    if a.sum() < 30:
        return None
    ys, xs = np.nonzero(a)
    pad = 8
    y0, y1 = max(0, ys.min() - pad), min(a.shape[0], ys.max() + pad + 1)
    x0, x1 = max(0, xs.min() - pad), min(a.shape[1], xs.max() + pad + 1)
    a = a[y0:y1, x0:x1].astype(np.float32)
    lum = rel_lum(np.clip(frame[y0:y1, x0:x1], 0, 1))
    m1, m3 = _box_mean(a, 1), _box_mean(a, 2)
    core = m1 > 0.999                         # solid letter pixels (3x3 fully inside)
    if core.sum() < 10:
        core = a > 0.5                        # very thin letters: use all of them
    outer = (m1 < 0.001) & (m3 > 0.001)       # solid surroundings ~2 px from the letters (an outline, if any)
    if outer.sum() < 10:
        return None
    k = 4
    inside_mean = _box_mean(np.where(core, lum, 0), k) / np.maximum(_box_mean(core.astype(np.float32), k), 1e-6)
    has_in = _box_mean(core.astype(np.float32), k) > 0
    sel = outer & has_in
    if sel.sum() < 10:
        return None
    lo = np.minimum(inside_mean[sel], lum[sel])
    hi = np.maximum(inside_mean[sel], lum[sel])
    ratio = (hi + 0.05) / (lo + 0.05)
    return float((ratio < 2.0).mean()), float(np.median(ratio))


def box(alpha):
    a = alpha > 0.5
    if not a.any():
        return None
    ys, xs = np.nonzero(a)
    H, W = a.shape
    return [xs.min() / W, ys.min() / H, (xs.max() + 1) / W, (ys.max() + 1) / H]


def overlay_fill(frame, alpha):
    """For a rendered overlay (a video layer), the pixels that are its fill, without its outline or shadow.

    An overlay's alpha covers its letters and any outline or shadow drawn with them. When the
    opaque pixels split into two clearly different luminance groups, the fill is the group that
    sits further inside the shape (an outline hugs the edge); its edge is then measured against
    whatever is next to it, outline included, as for a text layer with a stroke.
    """
    solid = alpha > 0.999
    if solid.sum() < 50:
        return alpha
    lum = rel_lum(np.clip(frame, 0, 1))
    v = lum[solid]
    # Otsu threshold on the solid pixels' luminance
    hist, edges = np.histogram(v, bins=64, range=(0.0, 1.0))
    cumulative = np.cumsum(hist)
    candidates = np.flatnonzero((cumulative > 0) & (cumulative < cumulative[-1]))
    if not candidates.size:
        return alpha
    p = hist / float(hist.sum())
    w0 = np.cumsum(p)[candidates]
    mu = np.cumsum(p * (edges[:-1] + edges[1:]) / 2)
    between = (mu[-1] * w0 - mu[candidates]) ** 2 / (w0 * (1 - w0))
    k = candidates[np.argmax(between)]
    t = edges[k + 1]
    hi, lo = solid & (lum > t), solid & (lum <= t)
    if min(hi.sum(), lo.sum()) < 0.1 * solid.sum() or abs(lum[hi].mean() - lum[lo].mean()) < 0.15:
        return alpha
    inner = _box_mean(solid.astype(np.float32), 3) > 0.999
    fill = hi if (inner & hi).sum() / float(hi.sum()) >= (inner & lo).sum() / float(lo.sum()) else lo
    return fill.astype(np.float32)
