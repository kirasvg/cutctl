"""Use every core for one frame, without changing a single pixel.

A 1080x1920 float frame is 24 MB, so each whole-frame step streams all of it through memory on one core.
`strips` runs a step on bands of rows that fit in the processor's cache, on several threads (numpy and Pillow
release Python's lock while they work). `ahead` runs one stage of the renderer a frame or two in front of the
next, so decoding, effects, compositing and encoding overlap. `Noise` prepares the next frames' grain early.
STUDIO_THREADS=1 turns all of it off; the pictures are the same either way (tests/test_tiles.py).
"""
import os
import queue
import threading
from concurrent.futures import ThreadPoolExecutor

import numpy as np

ROWS = 48
_pools, _lock = {}, threading.Lock()


def count():
    try:
        wanted = int(os.environ.get("STUDIO_THREADS") or 0)
    except ValueError:
        wanted = 0
    return max(1, wanted if wanted > 0 else min(4, os.cpu_count() or 1))


def pool(kind="strips"):
    # Keyed by process: a forked child must not inherit a pool whose threads don't exist there.
    key = (os.getpid(), kind, count())
    with _lock:
        if key not in _pools:
            _pools[key] = ThreadPoolExecutor(count() if kind == "strips" else 1, "cutctl-" + kind)
        return _pools[key]


def strips(height, work, rows=ROWS):
    """Call work(y0, y1) over every band of rows. The first error is raised here."""
    bands = [(y, min(height, y + rows)) for y in range(0, height, rows)]
    n = count()
    if n == 1 or len(bands) < 3:
        for a, b in bands:
            work(a, b)
        return
    turn, guard = iter(bands), threading.Lock()

    def take():
        while True:
            with guard:
                band = next(turn, None)
            if band is None:
                return
            work(*band)
    # The caller works too, so a busy pool can never leave a frame waiting.
    jobs = [pool().submit(take) for _ in range(n - 1)]
    try:
        take()
    finally:
        for job in jobs:
            if not job.cancel():
                job.result()


def to_float(frame):
    out = np.empty(frame.shape, np.float32)

    def work(a, b):
        np.divide(frame[a:b], np.float32(255), out=out[a:b], dtype=np.float32)
    strips(len(frame), work)
    return out


def to_u8(x):
    out = np.empty(x.shape, np.uint8)

    def work(a, b):
        y = np.clip(x[a:b], 0, 1)
        y *= 255
        y += 0.5
        out[a:b] = y.astype(np.uint8)
    strips(len(x), work)
    return out


def ahead(source, depth=2):
    """Run a generator on its own thread, `depth` items in front of whoever reads it.

    Errors surface at the item they belong to, and closing this closes the source on its own thread."""
    if count() == 1:
        yield from source
        return
    q, stop, end = queue.Queue(depth), threading.Event(), object()

    def put(item):
        while not stop.is_set():
            try:
                q.put(item, timeout=.1)
                return True
            except queue.Full:
                pass
        return False

    def pump():
        failure = None
        try:
            for item in source:
                if not put((item, None)):
                    break
        except BaseException as exc:
            failure = exc
        finally:
            source.close()
            put((end, failure))
    t = threading.Thread(target=pump, name="cutctl-stage", daemon=True)
    t.start()
    try:
        while True:
            item, failure = q.get()
            if item is end:
                if failure is not None:
                    raise failure
                return
            yield item
    finally:
        stop.set()
        t.join()


class Noise(object):
    """Seeded noise for frame g, with the next frames drawn early on another thread."""

    def __init__(self, make, early=2):
        self.make, self.early, self.jobs, self.lock = make, early, {}, threading.Lock()

    def get(self, g, *key):
        if count() == 1:
            return self.make(g, *key)
        with self.lock:
            mine = self.jobs.pop((g, key), None)
            # Forget what a finished shot left behind, so old frames don't hold memory.
            for old in [k for k in self.jobs if k[1] != key or not g < k[0] <= g + self.early]:
                self.jobs.pop(old).cancel()
            for k in range(g + 1, g + 1 + self.early):
                if (k, key) not in self.jobs:
                    self.jobs[(k, key)] = pool("noise").submit(self.make, k, *key)
        # A job still waiting in line is quicker to do here.
        return self.make(g, *key) if mine is None or mine.cancel() else mine.result()
