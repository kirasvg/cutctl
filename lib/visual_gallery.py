"""Single-slot, local acceleration cache for source-bound visual search."""
import hashlib
import json
import os
import stat

import numpy as np

from . import fsutil, runtime

SCHEMA = 'studio.visual-gallery-cache/1'
MAX_BYTES = 1024 * 1024


def cache_path():
    return runtime.cache_dir() / 'visual-gallery.json'


def encode(key, rows):
    data = json.dumps([key, [(frame, pts, vector.tolist(), hist.tolist())
                             for frame, pts, vector, hist in rows]], separators=(',', ':'), allow_nan=False)
    return json.dumps([hashlib.sha256(data.encode()).hexdigest(), data]).encode()


def decode(raw, expected):
    digest, data = json.loads(raw)
    if hashlib.sha256(data.encode()).hexdigest() != digest:
        raise ValueError('Gallery cache checksum mismatch')
    key, rows = json.loads(data)
    if key != expected or not 1 <= len(rows) <= 32:
        raise ValueError('Gallery cache key or count mismatch')
    result = []
    for i, (frame, pts, vector, hist) in enumerate(rows):
        if (type(frame) is not int or frame != i * key['stride'] or
                type(pts) not in (int, float) or not np.isfinite(pts)):
            raise ValueError('Invalid cached gallery timing')
        embedding = np.asarray(vector, dtype=np.float32)
        baseline = np.asarray(hist, dtype=np.float64)
        if (embedding.shape != (768,) or baseline.shape != (48,) or
                not np.isclose(np.linalg.norm(embedding), 1, atol=1e-5) or
                not np.isclose(np.linalg.norm(baseline), 1, atol=1e-5) or np.any(baseline < 0)):
            raise ValueError('Invalid cached gallery vectors')
        result.append((frame, pts, embedding, baseline))
    return result


def load(key):
    try:
        fd = os.open(cache_path(), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
                return None
            raw = stream.read(MAX_BYTES + 1)
        return decode(raw, key) if len(raw) <= MAX_BYTES else None
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        return None


def store(key, rows):
    raw = encode(key, rows)
    if len(raw) > MAX_BYTES:
        return False
    try:
        path = cache_path()
        if path.is_symlink() or (path.exists() and not path.is_file()):
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        fsutil.atomic_write(path, raw, mode=0o600)
        return True
    except OSError:
        return False


def health():
    key = {'schema': SCHEMA, 'stride': 1}
    embedding, baseline = np.eye(1, 768, dtype=np.float32)[0], np.eye(1, 48)[0]
    raw = encode(key, [(0, 0.0, embedding, baseline)])
    restored = decode(raw, key)[0]
    return {'status': 'fixture-pass' if np.array_equal(restored[2], embedding) and
            np.array_equal(restored[3], baseline) else 'fixture-fail', 'slots': 1, 'max_bytes': MAX_BYTES}
