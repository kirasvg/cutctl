"""Deterministic translation, bounded block motion, stabilization and P-frame-style feedback."""
import hashlib
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image
from .ease import Ctx, val
from . import stylize


def gray(frame, limit=320):
    im = Image.fromarray(frame) if not isinstance(frame, Image.Image) else frame
    scale = min(1, limit / max(im.size))
    size = tuple(max(8, round(v * scale)) for v in im.size)
    return np.asarray(im.convert('L').resize(size, Image.BILINEAR), np.float32) / 255


def translation(a, b, valid=None):
    """Return b's displacement relative to a, in pixels; confidence is peak prominence."""
    a = np.asarray(a, np.float32)
    b = np.asarray(b, np.float32)
    if a.ndim == 3:
        a = a.mean(2)
        b = b.mean(2)
    if valid is not None and not np.all(valid):
        # Do not correlate the artificial common edge of a person mask: it falsely votes for zero motion.
        candidates = []
        for ys in np.array_split(np.arange(a.shape[0]), 4):
            for xs in np.array_split(np.arange(a.shape[1]), 4):
                y0, y1 = int(ys[0]), int(ys[-1]) + 1
                x0, x1 = int(xs[0]), int(xs[-1]) + 1
                if min(y1 - y0, x1 - x0) >= 12 and np.mean(valid[y0:y1, x0:x1]) > .98:
                    delta, confidence = translation(a[y0:y1, x0:x1], b[y0:y1, x0:x1])
                    if confidence > .3:
                        candidates.append((delta, confidence))
        if len(candidates) >= 2:
            return np.median([x[0] for x in candidates], axis=0), float(np.median([x[1] for x in candidates]))
        return np.zeros(2), 0.
    if valid is None:
        valid = np.ones(a.shape, np.float32)
    window = np.outer(np.hanning(a.shape[0]), np.hanning(a.shape[1])) * valid
    aa = (a - a[valid > 0].mean() if np.any(valid) else a) * window
    bb = (b - b[valid > 0].mean() if np.any(valid) else b) * window
    fa, fb = np.fft.rfft2(aa), np.fft.rfft2(bb)
    cross = fb * np.conj(fa)
    cross /= np.maximum(abs(cross), 1e-9)
    corr = np.fft.irfft2(cross, s=a.shape).real
    iy, ix = np.unravel_index(np.argmax(corr), corr.shape)
    delta = []
    for axis, index in ((1, ix), (0, iy)):
        lo = [iy, ix]
        hi = [iy, ix]
        lo[axis] = (index - 1) % a.shape[axis]
        hi[axis] = (index + 1) % a.shape[axis]
        l, m, r = corr[tuple(lo)], corr[iy, ix], corr[tuple(hi)]
        shift = .5 * (l - r) / (l - 2 * m + r) if abs(l - 2 * m + r) > 1e-9 else 0
        d = index + float(np.clip(shift, -.5, .5))
        if d > a.shape[axis] / 2:
            d -= a.shape[axis]
        delta.append(d)
    confidence = float(np.clip((corr[iy, ix] - np.median(corr)) / (np.std(corr) + 1e-9) / 12, 0, 1))
    return np.array(delta), confidence


def block_vectors(a, b, block=8, search=6):
    """Backward vectors: where each block of b came from in a. Grey proxies only."""
    h, w = a.shape
    block = max(4, int(block))
    search = max(1, min(12, int(search)))
    rows, cols = math.ceil(h / block), math.ceil(w / block)
    vectors = np.zeros((rows, cols, 2), np.float32)
    global_motion, confidence = translation(a, b)
    for row in range(rows):
        for col in range(cols):
            y, x = row * block, col * block
            bh, bw = min(block, h - y), min(block, w - x)
            target = b[y:y + bh, x:x + bw]
            guess = np.round(np.array([x, y]) - global_motion).astype(int)
            x0 = max(0, guess[0] - search)
            x1 = min(w - bw, guess[0] + search)
            y0 = max(0, guess[1] - search)
            y1 = min(h - bh, guess[1] + search)
            if x1 < x0 or y1 < y0:
                continue
            region = a[y0:y1 + bh, x0:x1 + bw]
            windows = np.lib.stride_tricks.sliding_window_view(region, (bh, bw))
            error = np.square(windows - target).mean(axis=(-2, -1))
            # Flat/tied patches follow the global motion, avoiding arbitrary top-left drift.
            gy, gx = np.mgrid[y0:y1 + 1, x0:x1 + 1]
            error += 1e-7 * ((gx - guess[0]) ** 2 + (gy - guess[1]) ** 2)
            py, px = np.unravel_index(np.argmin(error), error.shape)
            vectors[row, col] = [px + x0 - x, py + y0 - y]
    return vectors


def advect(image, vectors, block):
    h, w = image.shape[:2]
    yy, xx = np.mgrid[:h, :w].astype(np.float32)
    indices_y = np.minimum((yy / block).astype(int), len(vectors) - 1)
    indices_x = np.minimum((xx / block).astype(int), vectors.shape[1] - 1)
    v = vectors[indices_y, indices_x]
    return stylize.bilinear(image, xx + v[..., 0], yy + v[..., 1])


def datamosh(x, p, c, state):
    small = gray(np.uint8(np.clip(x, 0, 1) * 255), 160)
    block = max(4, round(val(p.get('block'), c, .04) * small.shape[1]))
    if 'frozen' not in state or state['frozen'].shape != x.shape:
        state['frozen'] = np.uint8(np.clip(np.round(x * 255), 0, 255))
        state['previous'] = small
    else:
        vectors = block_vectors(state['previous'], small, block, max(2, block // 2))
        scale = np.array([x.shape[1] / small.shape[1], x.shape[0] / small.shape[0]])
        state['frozen'] = np.uint8(np.clip(np.round(
            advect(state['frozen'].astype(np.float32) / 255, vectors * scale, max(1, block * scale[0])) * 255), 0, 255))
        state['previous'] = small
    amount = val(p.get('amount'), c, 1)
    return x * (1 - amount) + state['frozen'].astype(np.float32) / 255 * amount


def stabilize_path(frames, smooth=15):
    n = len(frames)
    path = np.zeros((n, 2), np.float64)
    confidence = [1.]
    for i in range(1, n):
        step, cf = translation(frames[i - 1], frames[i])
        path[i] = path[i - 1] + step
        confidence.append(cf)
    r = max(1, int(smooth) // 2)
    padded = np.pad(path, ((r, r), (0, 0)), mode='edge')
    average = np.stack([padded[i:i + 2 * r + 1].mean(0) for i in range(n)])
    return average - path, confidence


def steady(frame, analysis, i):
    """Frame i of a stabilised shot (or its matte): the same sampling for both."""
    i = min(i, len(analysis["correction"]) - 1)
    turn = analysis["rotation"][i] if "rotation" in analysis else 0.
    return warp(frame, analysis["correction"][i], analysis["zoom"], turn)


REACH, MAX_ZOOM = 8, 1.25


def camera_move(a, b):
    """How the camera moved from grey frame a to b: (dx, dy, turn in radians, clockwise), confidence.

    The move is found over the whole frame at half size, then again in twelve parts of it. A move and
    a turn are fitted to the parts that agree, so one thing crossing the picture is not the camera.
    Ported from OpenFilm's stabilize.mjs (MIT, vendor/openfilm/LICENSE)."""
    h, w = a.shape
    halve = lambda f: (f[:h // 2 * 2:2, :w // 2 * 2:2] + f[1:h // 2 * 2:2, :w // 2 * 2:2]
                       + f[:h // 2 * 2:2, 1:w // 2 * 2:2] + f[1:h // 2 * 2:2, 1:w // 2 * 2:2]) / 4

    def unlike(p, q, y0, y1, x0, x1, dx, dy):
        return float(np.abs(p[y0:y1, x0:x1] - q[y0 + dy:y1 + dy, x0 + dx:x1 + dx]).mean())

    ha, hb = halve(a), halve(b)
    hh, hw = ha.shape
    best, gx, gy = math.inf, 0, 0
    for dy in range(-REACH, REACH + 1):
        for dx in range(-REACH, REACH + 1):
            d = unlike(ha, hb, REACH, hh - REACH, REACH, hw - REACH, dx, dy)
            if d < best:
                best, gx, gy = d, dx, dy
    if best > 40 / 255:  # another picture (a cut, a flash)
        return (0., 0., 0.), 0.
    cx, cy, edge = 2 * gx, 2 * gy, 2 * REACH + 4
    cols, rows = (4, 3) if w >= h else (3, 4)
    bw, bh = (w - 2 * edge) // cols, (h - 2 * edge) // rows
    parts = []
    peak = lambda l, m, r: float(np.clip((l - r) / (2 * (l - 2 * m + r)), -.5, .5)) if l - 2 * m + r > 1e-9 else 0.
    for row in range(rows):
        for col in range(cols):
            x0, y0 = edge + col * bw, edge + row * bh
            seen = np.array([[unlike(a, b, y0, y0 + bh, x0, x0 + bw, cx + dx, cy + dy)
                              for dx in range(-3, 4)] for dy in range(-3, 4)])
            iy, ix = np.unravel_index(np.argmin(seen), seen.shape)
            if ix in (0, 6) or iy in (0, 6):
                continue
            low = seen[iy, ix]
            curve = min(seen[iy, ix - 1] + seen[iy, ix + 1], seen[iy - 1, ix] + seen[iy + 1, ix]) - 2 * low
            if curve < .5 / 255:  # flat (a sky, a wall): it says nothing of the camera
                continue
            parts.append((x0 + bw / 2 - w / 2, y0 + bh / 2 - h / 2,
                          cx + ix - 3 + peak(seen[iy, ix - 1], low, seen[iy, ix + 1]),
                          cy + iy - 3 + peak(seen[iy - 1, ix], low, seen[iy + 1, ix]), curve))
    if len(parts) < 3:
        return (2. * gx, 2. * gy, 0.), .2

    def fit(ps):
        x, y, u, v, weight = np.array(ps).T
        mx, my, mu, mv = (np.average(k, weights=weight) for k in (x, y, u, v))
        x, y, u, v = x - mx, y - my, u - mu, v - mv
        spread = np.sum(weight * (x * x + y * y))
        turn = float(np.sum(weight * (x * v - y * u)) / spread) if spread > 0 else 0.
        return float(mu + turn * my), float(mv - turn * mx), turn

    m = fit(parts)
    near = [p for p in parts if math.hypot(p[2] - (m[0] - m[2] * p[1]), p[3] - (m[1] + m[2] * p[0])) < 1.5]
    if 3 <= len(near) < len(parts):
        m = fit(near)
    return m, len(near) / (rows * cols)


def _fits(w, h, zoom, dx, dy, turn):
    """Whether the enlarged window, moved and turned, stays inside the picture."""
    ca, sa = math.cos(turn), math.sin(turn)
    for cx, cy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
        x, y = cx * w / (2 * zoom) - dx, cy * h / (2 * zoom) - dy
        if abs(ca * x - sa * y) > w / 2 + 1e-6 or abs(sa * x + ca * y) > h / 2 + 1e-6:
            return False
    return True


def _least(test, lo, hi, steps=30):
    for _ in range(steps):
        mid = (lo + hi) / 2
        lo, hi = (lo, mid) if test(mid) else (mid, hi)
    return hi


def steady_plan(correction, turn, w, h, crop=True):
    """Ease corrections that would need more than MAX_ZOOM, then find the zoom that hides every edge."""
    correction, turn = np.array(correction, float), np.array(turn, float)
    if not crop:
        return correction, turn, 1.
    zoom = 1.
    for i in range(len(turn)):
        dx, dy = correction[i]
        if not _fits(w, h, MAX_ZOOM, dx, dy, turn[i]):
            keep = 1 - _least(lambda cut: _fits(w, h, MAX_ZOOM, dx * (1 - cut), dy * (1 - cut), turn[i] * (1 - cut)), 0, 1)
            correction[i] *= keep
            turn[i] *= keep
            dx, dy = correction[i]
        if not _fits(w, h, zoom, dx, dy, turn[i]):
            zoom = _least(lambda z: _fits(w, h, z, dx, dy, turn[i]), zoom, MAX_ZOOM)
    return correction, turn, float(min(MAX_ZOOM, zoom * 1.002))


def warp(frame, correction, zoom=1, turn=0.):
    # RGB and matte share this exact sampling transform.
    is_mask = frame.ndim == 2
    x = frame[..., None] if is_mask else frame
    h, w = x.shape[:2]
    yy, xx = np.mgrid[:h, :w].astype(np.float32)
    sx = (xx - (w - 1) / 2) / zoom + (w - 1) / 2 - correction[0]
    sy = (yy - (h - 1) / 2) / zoom + (h - 1) / 2 - correction[1]
    if turn:
        ca, sa = np.float32(math.cos(turn)), np.float32(math.sin(turn))
        ux, uy = sx - (w - 1) / 2, sy - (h - 1) / 2
        sx, sy = ca * ux - sa * uy + (w - 1) / 2, sa * ux + ca * uy + (h - 1) / 2
    out = stylize.bilinear(x.astype(np.float32), sx, sy)
    return out[..., 0] if is_mask else out


def analyze_stabilization(source, shot, E, W, H, g0):
    from . import render
    from . import footage
    analysis_shot = {k: v for k, v in shot.items() if not k.startswith('_')}
    analysis_shot['frames'] = shot.get('_nominal_frames', shot['frames'])
    if footage.is_sequence(source):
        numbers = footage.sequence_numbers(source, analysis_shot, E['canvas']['fps'], g0, E['_beat'])
        identity = [(i, Path(source % i).stat().st_mtime_ns) for i in sorted(set(numbers))]
    else:
        identity = Path(source).stat().st_mtime_ns
    turning = bool(shot['stabilize'].get('rotation'))
    key_data = ["studio.stabilization/2-rotation" if turning else "studio.stabilization/1", str(Path(source).resolve()), identity, analysis_shot, W, H,
                E['canvas']['fps'], g0, E.get('seed'), E.get('_audio_features')]
    key = hashlib.sha256(json.dumps(
        key_data, sort_keys=True,
        default=lambda v: {"shape": v.shape, "dtype": str(v.dtype), "sha256": hashlib.sha256(v.tobytes()).hexdigest()}
        if isinstance(v, np.ndarray) else str(v)).encode()).hexdigest()
    root = Path(E.get('_edit_dir', Path(source).parent)) / '.studio-cache'
    root.mkdir(parents=True, exist_ok=True)
    cache = root / ('stabilize-' + key + '.json')
    if cache.exists():
        return json.loads(cache.read_text())
    # Only two tiny grey frames are needed to estimate each camera step.
    small_path = []
    previous = None
    path = np.zeros(3 if turning else 2)
    confidence = []
    shape = None
    for raw in render._decode(source, analysis_shot, W, H, E['canvas']['fps'], g0, E['_beat'],
                              E.get('_audio_features'), E['seed']):
        current = gray(raw, 192) if turning else gray(raw)
        shape = current.shape
        if previous is not None:
            delta, cf = camera_move(previous, current) if turning else translation(previous, current)
            path += delta
        else:
            cf = 1.
        small_path.append(path.copy())
        confidence.append(cf)
        previous = current
    path = np.asarray(small_path)
    radii = [max(1, min(150, round(val(shot['stabilize'].get('smooth'),
                                          Ctx(i, len(path), g0 + i, E['canvas']['fps'], E['_beat'], W, H, E['seed'],
                                              E.get('_audio_features')), 15)) // 2))
             for i in range(len(path))]
    r = max(radii)
    # Turning mode mirrors the path about its ends, so a pan keeps its speed there.
    padded = np.pad(path, ((r, r), (0, 0)), **(dict(mode='reflect', reflect_type='odd') if turning and len(path) > 1
                                               else dict(mode='edge')))
    avg = np.stack([padded[i + r - rad:i + r + rad + 1].mean(0) for i, rad in enumerate(radii)])
    correction = (avg - path)[:, :2] * [W / shape[1], H / shape[0]]
    turn = None
    if turning:
        correction, turn, zoom = steady_plan(correction, (path - avg)[:, 2], W, H,
                                             shot['stabilize'].get('crop', 'auto') == 'auto')
    elif shot['stabilize'].get('crop', 'auto') == 'auto':
        maximum = np.max(abs(correction), axis=0)
        zoom = max(W / max(1, W - 2 * maximum[0]), H / max(1, H - 2 * maximum[1])) * 1.002
    else:
        zoom = 1.
    result = dict(schema='studio.stabilization/1', correction=correction.tolist(), zoom=float(zoom),
                  confidence=confidence)
    if turning:
        result.update(schema='studio.stabilization/2-rotation', rotation=turn.tolist())
    import tempfile
    with tempfile.NamedTemporaryFile(mode="w", dir=root, prefix=".stabilize-", delete=False) as temporary:
        json.dump(result, temporary)
        name = temporary.name
    Path(name).replace(cache)
    return result


def morph_frames(a, b, count):
    """Six held endpoint frames give minterpolate its temporal context. No moving tail."""
    import subprocess
    h, w = a.shape[:2]
    fps = 2 * (count + 1)
    delta, confidence = translation(gray(a), gray(b))
    delta *= np.array([w / gray(a).shape[1], h / gray(a).shape[0]])
    aligned = np.uint8(np.clip(warp(b, -delta), 0, 255))
    raw = np.stack([a, a, a, aligned, aligned, aligned]).astype(np.uint8)
    vf = ('minterpolate=fps=%d:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1:scd=none,'
          'trim=start_frame=%d:end_frame=%d' % (fps, 2 * (count + 1) + 1, 3 * (count + 1)))
    result = subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-threads', '1', '-f', 'rawvideo',
                             '-pixel_format', 'rgb24', '-video_size', '%dx%d' % (w, h), '-framerate', '2', '-i', '-',
                             '-vf', vf, '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-'],
                            input=raw.tobytes(), capture_output=True)
    if result.returncode or len(result.stdout) != count * h * w * 3:
        raise ValueError('morph: minterpolate failed: ' + result.stderr.decode(errors='replace')[-600:])
    local = np.frombuffer(result.stdout, np.uint8).reshape(count, h, w, 3)
    return np.stack([np.uint8(np.clip(np.round(warp(frame, delta * (i + 1) / (count + 1))), 0, 255))
                     for i, frame in enumerate(local)])
