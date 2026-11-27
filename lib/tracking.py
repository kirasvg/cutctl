"""Bounded local normalized cross-correlation; no learned models or new dependencies."""
import numpy as np
from PIL import Image


def follow(frames, spec):
    h, w = frames[0].shape
    n = len(frames)
    anchor = min(n - 1, max(0, int(spec.get('frame', 0))))
    x, y = np.asarray(spec['track']) * [w, h]
    radius = max(2, round(spec.get('size', .08) * w / 2))
    radius = min(radius, 24, max(2, min(w, h) // 4))
    x, y = np.clip([x, y], [radius, radius], [w - radius - 1, h - radius - 1])
    x, y = round(x), round(y)
    reference = frames[anchor][y - radius:y + radius + 1, x - radius:x + radius + 1].copy()
    search = max(6, min(24, round(w * .07)))
    positions = [None] * n
    confidence = [0.] * n
    positions[anchor] = [float(x), float(y)]
    confidence[anchor] = 1.
    threshold = .55
    for direction in (1, -1):
        last = np.array([x, y], float)
        template = reference.copy()
        for i in range(anchor + direction, n if direction == 1 else -1, direction):
            frame = frames[i]
            cx, cy = np.round(last).astype(int)
            x0 = max(radius, cx - search)
            x1 = min(w - radius - 1, cx + search)
            y0 = max(radius, cy - search)
            y1 = min(h - radius - 1, cy + search)
            area = frame[y0 - radius:y1 + radius + 1, x0 - radius:x1 + radius + 1]
            windows = np.lib.stride_tricks.sliding_window_view(area, template.shape)
            centered = windows - windows.mean(axis=(-2, -1), keepdims=True)
            norm = np.sqrt(np.square(centered).sum(axis=(-2, -1)))
            t = template - template.mean()
            tn = np.linalg.norm(t)
            scores = np.einsum('ijmn,mn->ij', centered, t, optimize=True) / np.maximum(norm * tn, 1e-7)
            peak = np.unravel_index(np.argmax(scores), scores.shape)
            score = float(scores[peak]) if tn > 1e-5 else 0.
            point = np.array([x0 + peak[1], y0 + peak[0]], float)
            # Subpixel parabolic peak on each axis.
            for axis in (0, 1):
                idx = peak[axis]
                if 0 < idx < scores.shape[axis] - 1:
                    lo = list(peak)
                    hi = list(peak)
                    lo[axis] -= 1
                    hi[axis] += 1
                    a, b, d = float(scores[tuple(lo)]), float(scores[peak]), float(scores[tuple(hi)])
                    denom = a - 2 * b + d
                    if denom < -1e-6:
                        point[1 - axis] += np.clip(.5 * (a - d) / denom, -.5, .5)
            if score >= threshold:
                last = point
                # Refresh only on high confidence; the immutable reference guards against drift.
                xx, yy = np.round(last).astype(int)
                candidate = frame[yy - radius:yy + radius + 1, xx - radius:xx + radius + 1]
                ca = candidate - candidate.mean()
                ref = reference - reference.mean()
                guard = float((ca * ref).sum() / max(np.linalg.norm(ca) * np.linalg.norm(ref), 1e-7))
                if i % 5 == 0 and score > .85 and guard > .7:
                    template = candidate.copy()
            positions[i] = last.tolist()
            confidence[i] = max(0, min(1, score))
    # Symmetric smoothing has no constant-velocity lag; never smooth across a lost sample.
    a = np.asarray(positions)
    smoothed = a.copy()
    r = max(0, int(spec.get('smooth', 3)) // 2)
    for i in range(n):
        rr = min(r, i, n - 1 - i)
        if rr and all(v >= threshold for v in confidence[i - rr:i + rr + 1]):
            smoothed[i] = a[i - rr:i + rr + 1].mean(axis=0)
    off = np.asarray(spec.get('offset', [0, 0]))
    return (smoothed / [w, h] + off).tolist(), confidence


def gray(frame, width=320):
    h, w = frame.shape[:2]
    scale = min(1, width / w, 400 / h)
    return np.asarray(Image.fromarray(frame).convert('L').resize(
        (max(8, round(w * scale)), max(8, round(h * scale))), Image.BILINEAR), np.float32) / 255
