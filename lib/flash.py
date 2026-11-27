"""Photosensitive flash check (WCAG 2.3.1 "three flashes or below threshold").

A flash is a pair of opposing changes in relative luminance of 0.1 or more where the darker
state is below 0.8 (general flash), or a pair of changes into and out of saturated red (red
flash). Content fails when more than three flashes happen in any one second over a large
enough part of the screen. Broadcast practice (Ofcom, the Harding test) treats a quarter of
the screen as large enough; on a phone held close a smaller area already fills the central
visual field, so studio warns from a tenth.

Measured per tile of a small grid, frame by frame, so a strobe over a small graphic doesn't
count as a full-frame flash.
"""
import numpy as np

from . import media

GRID = (36, 64)  # tiles across, down (vertical frames); landscape swaps them
FAIL_AREA, WARN_AREA = 0.25, 0.10
MAX_TRANSITIONS = 6  # three flashes = six opposing changes


def _lin(u8):
    c = u8.astype(np.float32) / 255.0
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _transitions(series, step, dark_limit=None):
    """series: (frames, tiles). Count a transition each time the value moves `step` away
    from its last extreme in the opposite direction (the darker side below dark_limit)."""
    n, k = series.shape
    out = np.zeros((n, k), bool)
    ext = series[0].copy()
    lo, hi = series[0].copy(), series[0].copy()
    d = np.zeros(k, np.int8)
    for t in range(1, n):
        y = series[t]
        lo, hi = np.minimum(lo, y), np.maximum(hi, y)
        ok_dark = (lambda a, b: np.minimum(a, b) < dark_limit) if dark_limit is not None else (lambda a, b: True)
        # undecided tiles: first move either way
        up0 = (d == 0) & (y - lo >= step) & ok_dark(y, lo)
        dn0 = (d == 0) & (hi - y >= step) & ok_dark(y, hi) & ~up0
        # rising: extend the peak, or turn down
        r = d == 1
        ext = np.where(r & (y > ext), y, ext)
        dn = r & (ext - y >= step) & ok_dark(y, ext)
        f = d == -1
        ext = np.where(f & (y < ext), y, ext)
        up = f & (y - ext >= step) & ok_dark(y, ext)
        go_up, go_dn = up0 | up, dn0 | dn
        out[t] = go_up | go_dn
        d = np.where(go_up, 1, np.where(go_dn, -1, d)).astype(np.int8)
        ext = np.where(go_up | go_dn, y, ext)
    return out


def analyze(path, fps_str, fps, width, height):
    gx, gy = GRID if height >= width else GRID[::-1]
    fr = np.stack(list(media.frames(path, fps_str, (gx, gy))))  # (n, gy, gx, 3) uint8
    n = len(fr)
    flat = fr.reshape(n, -1, 3)
    lin = _lin(flat)
    lum = 0.2126 * lin[..., 0] + 0.7152 * lin[..., 1] + 0.0722 * lin[..., 2]
    gen = _transitions(lum, 0.1, 0.8)
    # Red: WCAG's saturated-red rule on sRGB values: R / (R+G+B) >= 0.8, change of (R-G-B)*320 > 20.
    s = flat.astype(np.float32) / 255.0
    tot = s.sum(-1) + 1e-6
    redness = np.where(s[..., 0] / tot >= 0.8, np.maximum(0, s[..., 0] - s[..., 1] - s[..., 2]) * 320, 0.0)
    red = _transitions(redness.astype(np.float32), 20.0)
    win = max(1, int(round(fps)))
    res = {}
    for name, tr in (("general", gen), ("red", red)):
        c = np.cumsum(np.vstack([np.zeros((1, tr.shape[1]), np.int32), tr.astype(np.int32)]), 0)
        counts = c[win:] - c[:-win] if n > win else c[-1:] - c[:1]
        over = (counts > MAX_TRANSITIONS).mean(1)  # share of the frame flashing too fast, per window
        worst = int(np.argmax(over)) if len(over) else 0
        bad = np.where(over > WARN_AREA)[0]
        spans, start = [], None
        for i in range(len(over)):
            hit = over[i] > WARN_AREA
            if hit and start is None:
                start = i
            if (not hit or i == len(over) - 1) and start is not None:
                end = i if not hit else i + 1
                spans.append([round(start / fps, 2), round((end - 1 + win) / fps, 2)])
                start = None
        res[name] = {"worst_area": round(float(over.max()) if len(over) else 0.0, 3),
                     "worst_at_s": round(worst / fps, 2),
                     "max_flashes_per_s": round(float(counts.max()) / 2 if counts.size else 0, 1),
                     "spans_s": spans, "windows_over": int(len(bad))}
    return res


def verdict(res):
    worst = max(res["general"]["worst_area"], res["red"]["worst_area"])
    return "FAIL" if worst > FAIL_AREA else "WARN" if worst > WARN_AREA else "PASS"
