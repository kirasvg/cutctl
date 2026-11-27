"""Per-frame picture measurements and cut detection, on tiny frames."""
import numpy as np

from . import media


def analyze(path, fps):
    """One pass over the video. Returns arrays with one value per frame.

    luma    mean brightness 0..1
    sat     mean saturation 0..1
    sharp   variance of the Laplacian (relative, only comparable within a clip)
    d_hist  colour-histogram change from the previous frame 0..1
    d_pix   mean absolute pixel change from the previous frame 0..1 (motion energy)
    """
    out = {k: [] for k in ("luma", "sat", "sharp", "d_hist", "d_pix")}
    prev_h = prev_g = None
    for fr in media.frames(path, fps):
        f = fr.astype(np.float32)
        g = (f @ np.array([0.299, 0.587, 0.114], np.float32)) / 255.0
        mx, mn = f.max(2), f.min(2)
        lap = 4 * g[1:-1, 1:-1] - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]
        q = (fr >> 5).astype(np.int32)
        h = np.bincount((q[..., 0] * 64 + q[..., 1] * 8 + q[..., 2]).ravel(), minlength=512) / g.size
        out["luma"].append(float(g.mean()))
        out["sat"].append(float(np.mean((mx - mn) / (mx + 1e-6))))
        out["sharp"].append(float(lap.var()))
        out["d_hist"].append(0.0 if prev_h is None else float(0.5 * np.abs(h - prev_h).sum()))
        out["d_pix"].append(0.0 if prev_g is None else float(np.abs(g - prev_g).mean()))
        prev_h, prev_g = h, g
    return {k: np.array(v, np.float32) for k, v in out.items()}


def find_cuts(feat, hard=0.5, soft=0.28, ratio=3.0, radius=6, burst_gap=2):
    """Frames where the picture changes abruptly: cuts, flashes, hard effect hits.

    A frame is a hit when its histogram change is very large, or large and well above
    what its neighbours are doing (so fast motion and shake don't count).
    Returns a list of {"frame", "strength", "kind", "frames"}. kind is "cut", "flash"
    (jump to near white) or "burst" (the picture changes on every frame for `frames`
    frames: strobe, glitch, shake).
    """
    d, luma = feat["d_hist"], feat["luma"]
    n = len(d)
    hits = []
    for i in range(1, n):
        if d[i] < soft:
            continue
        lo, hi = max(1, i - radius), min(n, i + radius + 1)
        around = np.concatenate([d[lo:i], d[i + 1:hi]])
        base = float(np.median(around)) if len(around) else 0.0
        if d[i] >= hard or d[i] >= ratio * max(base, 0.03):
            flash = luma[i] > 0.8 and luma[i] - luma[i - 1] > 0.3
            hits.append({"frame": i, "strength": round(float(d[i]), 3),
                         "kind": "flash" if flash else "cut", "frames": 1})
    # A strobe, glitch or shake changes the picture on every frame. That is one event
    # (starting on its first frame), not a string of one-frame shots.
    merged = []
    for h in hits:
        if merged and h["frame"] - (merged[-1]["frame"] + merged[-1]["frames"] - 1) <= burst_gap:
            m = merged[-1]
            m["frames"] = h["frame"] - m["frame"] + 1
            m["strength"] = max(m["strength"], h["strength"])
            m["kind"] = "burst"
        else:
            merged.append(h)
    return merged


def shots(hits, n_frames, fps):
    """Split the frame range into shots at every hit."""
    edges = [0] + [h["frame"] for h in hits] + [n_frames]
    return [{"index": k, "start_frame": a, "end_frame": b,
             "start_s": round(a / fps, 3), "duration_s": round((b - a) / fps, 3)}
            for k, (a, b) in enumerate(zip(edges[:-1], edges[1:])) if b > a]
