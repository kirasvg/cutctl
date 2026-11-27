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


def warp(frame, correction, zoom=1):
    # RGB and matte share this exact sampling transform.
    is_mask = frame.ndim == 2
    x = frame[..., None] if is_mask else frame
    h, w = x.shape[:2]
    yy, xx = np.mgrid[:h, :w].astype(np.float32)
    sx = (xx - (w - 1) / 2) / zoom + (w - 1) / 2 - correction[0]
    sy = (yy - (h - 1) / 2) / zoom + (h - 1) / 2 - correction[1]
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
    key_data = ["studio.stabilization/1", str(Path(source).resolve()), identity, analysis_shot, W, H,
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
    path = np.zeros(2)
    confidence = []
    shape = None
    for raw in render._decode(source, analysis_shot, W, H, E['canvas']['fps'], g0, E['_beat'],
                              E.get('_audio_features'), E['seed']):
        current = gray(raw)
        shape = current.shape
        if previous is not None:
            delta, cf = translation(previous, current)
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
    padded = np.pad(path, ((r, r), (0, 0)), mode='edge')
    avg = np.stack([padded[i + r - rad:i + r + rad + 1].mean(0) for i, rad in enumerate(radii)])
    correction = (avg - path) * [W / shape[1], H / shape[0]]
    if shot['stabilize'].get('crop', 'auto') == 'auto':
        maximum = np.max(abs(correction), axis=0)
        zoom = max(W / max(1, W - 2 * maximum[0]), H / max(1, H - 2 * maximum[1])) * 1.002
    else:
        zoom = 1.
    result = dict(schema='studio.stabilization/1', correction=correction.tolist(), zoom=float(zoom),
                  confidence=confidence)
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
