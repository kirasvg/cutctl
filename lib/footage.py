"""Frame selection and layout shared by shots and panels."""
from functools import lru_cache
import glob
import math
import os
import re
import tempfile

from PIL import Image, ImageOps
import numpy as np

from .ease import Ctx, val

PHOTO_EXTENSIONS = {".jpg", ".jpeg", ".png"}
FLIPS = ("horizontal", "vertical", "both")
MIRRORS = ("left", "right", "top", "bottom")


def is_sequence(path):
    return bool(re.search(r"%0?\d*d", os.path.basename(path)))


@lru_cache(maxsize=64)
def sequence_bounds(pattern):
    wildcard = re.sub(r"%0?\d*d", "*", pattern)
    regex = re.sub(r"%0?\d*d", r"(\\d+)", re.escape(pattern))
    numbers = [int(m.group(1)) for path in glob.glob(wildcard) if (m := re.fullmatch(regex, path))]
    if not numbers:
        raise ValueError("no images match " + pattern)
    return min(numbers), max(numbers)


def sequence_numbers(pattern, shot, fps, start, beat, audio=None, seed=0):
    first, last = sequence_bounds(pattern)
    base = first + round(shot.get("in_s", 0) * fps)
    indices = selection(shot, fps, start, beat, audio, seed)
    if indices is None:
        speed = 0 if shot.get("hold") else shot.get("speed", 1)
        indices = [math.floor(i * speed + 1e-9) for i in range(shot["frames"])]
    return [min(last, base + i) for i in indices]


def aligned_numbers(path, pack, shot, fps, start, beat, audio=None, seed=0):
    """Mask numbers for a source-aligned matte: the source's own numbers for an image sequence; for a
    video, `matte.start` plus the source frame counted at the edit's rate (what `studio track` writes)."""
    if is_sequence(path):
        return sequence_numbers(path, shot, fps, start, beat, audio, seed)
    picks = selection(shot, fps, start, beat, audio, seed)
    if picks is None:
        speed = 0 if shot.get("hold") else shot.get("speed", 1)
        picks = [math.floor(i * speed + 1e-9) for i in range(shot["frames"])]
    base = pack.get("start", 1) + round(shot.get("in_s", 0) * fps)
    return [base + i for i in picks]


def is_photo(path):
    return os.path.splitext(path)[1].lower() in PHOTO_EXTENSIONS


def repeats(path, speed, fps):
    """True when this constant slow motion has fewer source frames than the edit needs. 60 fps at half speed in a
    25 fps edit has enough real ones, and those always beat invented frames."""
    if not isinstance(speed, (int, float)) or not 0 < speed < 1 or not path or is_sequence(path) or is_photo(path):
        return False
    import subprocess
    from . import media
    try:
        have = ((media.probe(path) or {}).get("video") or {}).get("fps") or 0
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return True
    return have * speed < fps * .95


def selection(shot, fps, start, beat, audio=None, seed=0):
    """Output indices on a source sampled at the edit rate, relative to in_s."""
    if "step" in shot and shot.get("hold"):
        return [0]*shot["frames"]
    explicit = shot.get("_source_frames")
    speed = shot.get("speed", 1.0)
    if explicit is not None:
        # A list item that is itself a list averages those samples; its middle sample stands for it here.
        explicit = [i[len(i) // 2] if isinstance(i, list) else i for i in explicit]
        raw=explicit + [explicit[-1]] * (shot["frames"] - len(explicit))
        return [raw[k] for k in hold_indices(shot,fps,start,beat,audio,seed)] if "step" in shot else raw
    if not shot.get("reverse") and not isinstance(speed, dict) and "step" not in shot:
        return None
    count = shot.get("_nominal_frames", shot["frames"])
    positions, pos = [], 0.0
    for i in range(count):
        positions.append(math.floor(pos + 1e-9))
        step = val(speed, Ctx(i, count, start + i, fps, beat, 1, 1, seed, audio))
        if not isinstance(step, (float, int)) or not math.isfinite(step) or step <= 0:
            raise ValueError("speed must stay finite and greater than zero on every frame")
        pos += step
    if shot.get("reverse"):
        positions.reverse()
    positions=positions + [positions[-1]] * (shot["frames"] - count)
    return [positions[k] for k in hold_indices(shot,fps,start,beat,audio,seed)] if "step" in shot else positions


def groups(shot, fps=25, start=0, beat=None, audio=None, seed=0):
    """Sample groups to average per output frame, or None when every frame is one sample."""
    explicit = shot.get("_source_frames")
    if not explicit or not any(isinstance(i, list) for i in explicit):
        return None
    raw=[i if isinstance(i, list) else [i] for i in explicit]
    if "step" in shot:
        return [raw[min(k,len(raw)-1)] for k in hold_indices(shot,fps,start,beat,audio,seed)]
    return raw


def select(decoded, positions, shape):
    """Stream forward selections and spool random access to disk to bound memory."""
    if all(a <= b for a, b in zip(positions, positions[1:])):
        current, frame = -1, None
        for target in positions:
            while current < target:
                frame = next(decoded)
                current += 1
            yield frame
        return
    # Store each requested frame once. Skipped frames cost video decode time only.
    offsets = {}
    targets = set(positions)
    with tempfile.TemporaryFile() as spool:
        for index, frame in enumerate(decoded):
            if index in targets:
                offsets[index] = spool.tell()
                spool.write(frame.tobytes())
        for target in positions:
            spool.seek(offsets[target])
            yield np.frombuffer(spool.read(math.prod(shape)), dtype=np.uint8).reshape(shape)


def photo(path, width, height, focus):
    with Image.open(path) as source:
        source.draft("RGB", (width, height))
        im = ImageOps.exif_transpose(source).convert("RGB")
        return np.asarray(ImageOps.fit(im, (width, height), Image.BICUBIC, centering=tuple(focus)))


def layout(frame, flip=None, mirror=None):
    if flip in ("horizontal", "both"):
        frame = frame[:, ::-1]
    if flip in ("vertical", "both"):
        frame = frame[::-1]
    if mirror in ("left", "right"):
        w = frame.shape[1]
        x = np.arange(w)
        frame = frame[:, (np.minimum if mirror == "left" else np.maximum)(x, w - 1 - x)]
    if mirror in ("top", "bottom"):
        h = frame.shape[0]
        y = np.arange(h)
        frame = frame[(np.minimum if mirror == "top" else np.maximum)(y, h - 1 - y)]
    return frame


def panel_box(box, width, height):
    x, y, w, h = box
    return round(x * width), round(y * height), round((x + w) * width), round((y + h) * height)


def hold_indices(shot,fps,start,beat,audio=None,seed=0):
    count=shot["frames"];last=0;old=None;next_frame=0;out=[]
    for i in range(count):
        n=max(1,round(val(shot.get("step"),Ctx(i,count,start+i,fps,beat,1,1,seed,audio),1)))
        if i>=next_frame or n!=old:
            last=i;next_frame=i+n;old=n
        out.append(last)
    return out
