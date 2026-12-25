"""Keep something in frame, or cut it out: follow the mouse, a face or any object through a source.

`shot.follow` moves the crop. Its keys are [source seconds, x, y]: where the subject's centre is, as
fractions of the upright source picture. The crop glides between keys and stops at the picture's edge,
so the same keys work for any canvas shape.

  "follow": {"keys": [[0, 0.3, 0.5], [2.4, 0.7, 0.5]]}

`track` follows a box or point with Apple Vision (on the Mac, nothing to download) and can write a mask
per frame for `shot.matte`, so any object can be cut out, not only a person.
"""
import json
import math
import os
import shutil
import subprocess
import tempfile

import numpy as np
from PIL import Image

from . import conform, media

SCHEMA = "studio.follow/1"
WHAT = ("cursor", "face", "object")
MAX_KEYS = 600


# --- the moving crop (render side) -------------------------------------------------------------

def validate(follow, where, err):
    keys = follow.get("keys") if isinstance(follow, dict) else None
    if not isinstance(follow, dict) or set(follow) != {"keys"} or not isinstance(keys, list) or not 1 <= len(keys) <= MAX_KEYS:
        err("%s: follow needs keys: 1 to %d [source seconds, x, y] rows (`studio follow` writes them)" % (where, MAX_KEYS))
        return
    last = -1.
    for k in keys:
        if (not isinstance(k, list) or len(k) != 3 or not all(type(v) in (int, float) and math.isfinite(v) for v in k)
                or k[0] <= last or k[0] < 0 or not (0 <= k[1] <= 1 and 0 <= k[2] <= 1)):
            err("%s: follow keys must be [source seconds, x, y] in time order, with x and y within 0 to 1" % where)
            return
        last = k[0]


def centre(keys, t):
    k = np.asarray(keys, float)
    return float(np.interp(t, k[:, 0], k[:, 1])), float(np.interp(t, k[:, 0], k[:, 2]))


def cover(path, W, H, repair=None):
    """Size of the source scaled to cover a W x H canvas, before cropping."""
    f = conform.facts(path)
    w, h = f["width"], f["height"]
    if not w or not h:
        raise ValueError("follow: could not read the size of " + path)
    if "crop_bars" in (repair or {}):
        box = conform.bars(path) if repair["crop_bars"] == "auto" else repair["crop_bars"]
        if box:
            w, h = w * box[2], h * box[3]
    s = max(W / w, H / h)
    return max(W, int(math.ceil(w * s - 1e-6))), max(H, int(math.ceil(h * s - 1e-6)))


def crop(frame, keys, t, W, H):
    h, w = frame.shape[:2]
    cx, cy = centre(keys, t)
    x = int(round(min(max(cx * w - W / 2, 0), w - W)))
    y = int(round(min(max(cy * h - H / 2, 0), h - H)))
    return frame[y:y + H, x:x + W]


def focus_at(keys, t, sw, sh, W, H):
    """The same crop as a [0..1, 0..1] focus, for supplied source-aligned mattes."""
    cx, cy = centre(keys, t)
    fx = 0.5 if sw <= W else min(max(cx * sw - W / 2, 0), sw - W) / (sw - W)
    fy = 0.5 if sh <= H else min(max(cy * sh - H / 2, 0), sh - H) / (sh - H)
    return fx, fy


# --- a calm camera from a jumpy subject -----------------------------------------------------------

def _gauss(v, sigma):
    r = int(math.ceil(3 * sigma))
    if r < 1 or len(v) < 2:
        return v
    k = np.exp(-np.arange(-r, r + 1) ** 2 / (2 * sigma ** 2))
    padded = np.pad(v, ((r, r), (0, 0)), mode="edge")
    return np.stack([np.convolve(padded[:, i], k / k.sum(), "valid") for i in range(v.shape[1])], 1)


def camera(points, rate, rest=(.12, .12), smooth_s=.35):
    """Follow without twitching: stay still while the subject is within `rest` of the centre of attention,
    then move just far enough, and ease every move."""
    held = np.array(points[0], float)
    out = []
    for p in points:
        for a in (0, 1):
            d = p[a] - held[a]
            if abs(d) > rest[a]:
                held[a] = p[a] - math.copysign(rest[a], d)
        out.append(held.copy())
    return np.clip(_gauss(np.array(out), smooth_s * rate), 0, 1)


def thin(times, points, tolerance=.002):
    """Fewest keys whose straight lines stay within `tolerance` of the path (Douglas-Peucker)."""
    t, p = np.asarray(times, float), np.asarray(points, float)
    keep, stack = {0, len(t) - 1}, [(0, len(t) - 1)]
    while stack:
        a, b = stack.pop()
        if b - a < 2:
            continue
        s = (t[a + 1:b] - t[a]) / (t[b] - t[a])
        gap = np.abs(p[a + 1:b] - (p[a] + (p[b] - p[a]) * s[:, None])).max(1)
        k = int(np.argmax(gap))
        if gap[k] > tolerance:
            keep.add(a + 1 + k)
            stack += [(a, a + 1 + k), (a + 1 + k, b)]
    return [[round(float(t[i]), 3), round(float(p[i, 0]), 4), round(float(p[i, 1]), 4)] for i in sorted(keep)]


def _keys(times, points):
    tolerance = .002
    keys = thin(times, points, tolerance)
    while len(keys) > MAX_KEYS:
        tolerance *= 1.6
        keys = thin(times, points, tolerance)
    return keys


def redaction(report, shot, canvas, path, mode="pixelate", grow=.2):
    """A `redact` effect that hides a tracked object in one shot, in that shot's own time and framing."""
    W, H, fps = canvas["width"], canvas["height"], canvas["fps"]
    if isinstance(shot.get("speed", 1), dict) or shot.get("reverse") or shot.get("repair") or shot.get("stabilize") \
            or shot.get("flip") or shot.get("mirror") or not isinstance(shot["frames"], int):
        raise ValueError("follow: --shot needs a plain shot (no speed curve, reverse, frame list, repair, stabilize, flip or mirror)")
    boxes = np.array(report["boxes"], float)
    DW, DH = cover(path, W, H)
    focus = shot.get("focus", [.5, .5])
    speed, start = float(shot.get("speed", 1)), shot.get("in_s", 0.)
    rows = []
    for i in range(shot["frames"]):
        t = start + (0 if shot.get("hold") else i * speed / fps)
        if not boxes[0, 0] - .5 / fps <= t <= boxes[-1, 0] + 1.5 / fps:
            continue
        x, y, w, h = (float(np.interp(t, boxes[:, 0], boxes[:, k])) for k in (1, 2, 3, 4))
        fx, fy = focus_at(shot["follow"]["keys"], t, DW, DH, W, H) if shot.get("follow") else focus
        x0, y0 = fx * (DW - W), fy * (DH - H)
        px, py = max(w * DW * grow / 2, .008 * W), max(h * DH * grow / 2, .008 * W)
        rows.append([i, round((x * DW - x0 - px) / W, 4), round((y * DH - y0 - py) / H, 4),
                     round((w * DW + 2 * px) / W, 4), round((h * DH + 2 * py) / H, 4)])
    if not rows:
        raise ValueError("follow: the tracked range does not reach this shot")
    return {"type": "redact", "mode": mode, "track": rows, "from_frame": rows[0][0], "to_frame": rows[-1][0] + 1}


# --- finding the subject --------------------------------------------------------------------------

def _grey(path, start, end, fps, width):
    """Grey frames of [start, end) at fps, `width` wide."""
    v = media.probe(path)["video"]
    w = min(width, v["width"]) // 2 * 2
    h = max(2, int(round(v["height"] * w / v["width"] / 2)) * 2)
    cmd = ["ffmpeg", "-v", "error", "-nostdin"] + media.HW + ["-ss", "%.4f" % start, "-t", "%.4f" % (end - start), "-i", path,
           "-an", "-sn", "-vf", ",".join(["fps=%g" % fps] + conform.resize(path, "scale=%d:%d:flags=area" % (w, h)) + ["format=gray"]),
           "-f", "rawvideo", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        while True:
            buf = p.stdout.read(w * h)
            if len(buf) < w * h:
                return
            yield np.frombuffer(buf, np.uint8).reshape(h, w)
    finally:
        p.stdout.close()
        p.wait()


def _blobs(mask, cell=6):
    """Connected groups of changed cells: (centre x, centre y, width, height, changed pixels) in pixels."""
    h, w = mask.shape
    H, W = h // cell, w // cell
    grid = mask[:H * cell, :W * cell].reshape(H, cell, W, cell).sum((1, 3))
    todo = {(int(y), int(x)) for y, x in np.argwhere(grid >= 2)}
    out = []
    while todo:
        stack, group = [todo.pop()], []
        while stack:
            y, x = stack.pop()
            group.append((y, x))
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    q = (y + dy, x + dx)
                    if q in todo:
                        todo.remove(q)
                        stack.append(q)
        g = np.array(group)
        y0, x0 = g.min(0) * cell
        y1, x1 = (g.max(0) + 1) * cell
        ys, xs = np.nonzero(mask[y0:y1, x0:x1])
        out.append((x0 + xs.mean(), y0 + ys.mean(), x1 - x0, y1 - y0, len(xs)))
    return out


def cursor(path, start, end, fps=12, width=960):
    """Where the mouse (or the text being typed) is, per frame, in a screen recording.

    A pixel that differs from both the frame before and the frame after belongs to something that is here
    only now, which is what a moving pointer is. Large changes (a scroll, a new window) are ignored: the
    pointer keeps its last place until it moves again."""
    frames = _grey(path, start, end, fps, width)
    before = next(frames, None)
    now = next(frames, None)
    if now is None:
        raise ValueError("follow: the range is too short")
    h, w = now.shape
    places = [None]
    last = None
    for after in frames:
        a = np.abs(now.astype(np.int16) - before) > 22
        b = np.abs(now.astype(np.int16) - after) > 22
        spot = None
        if (a & b).mean() < .03:
            small = [k for k in _blobs(a & b) if k[2] <= w * .09 and k[3] <= h * .14 and k[4] >= 6]
            if small and len(small) <= 6:
                spot = min(small, key=lambda k: math.hypot(k[0] - last[0], k[1] - last[1]) - .3 * k[4] ** .5) if last \
                    else max(small, key=lambda k: k[4])
        if spot:
            last = spot[:2]
        places.append(last)
        before, now = now, after
    places.append(last)
    seen = [p for p in places if p]
    if not seen:
        return None, 0.
    filled = [p or seen[0] for p in places]
    moving = sum(1 for p, q in zip(places, places[1:]) if q and p != q) / max(1, len(places))
    return [(p[0] / w, p[1] / h) for p in filled], moving


def face(path, start, end, step=.25):
    """The main face, every `step` seconds; stays with the same person between samples."""
    from . import look
    v = media.probe(path)["video"]
    n = max(1, int((end - start) / step))
    rate = 1 / step
    size = (480, max(2, int(round(480 * v["height"] / v["width"] / 2)) * 2)) if v["width"] >= v["height"] else \
        (max(2, int(round(480 * v["width"] / v["height"] / 2)) * 2), 480)
    first = int(math.floor(start * rate))
    got = media.grab(path, rate, range(first, first + n + 1), size)
    keys = sorted(got)
    places, last = [], None
    for r in look.run([got[k] for k in keys]):
        boxes = r["faces"]
        if boxes:
            area = lambda b: (b[2] - b[0]) * (b[3] - b[1])
            mid = lambda b: ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)
            best = max(boxes, key=lambda b: area(b) ** .5 - (1.5 * math.dist(mid(b), last) if last else 0))
            last = mid(best)
        places.append(last)
    seen = [p for p in places if p]
    if not seen:
        return None, [], 0.
    share = len(seen) / len(places)
    return [p or seen[0] for p in places], [k / rate for k in keys], share


def track(path, at_s, box=None, point=None, start=None, end=None, fps=25, masks=None, side=960):
    """Follow one object both ways from a moment. Returns times, [x, y, w, h] boxes and confidences.

    masks: a folder for one PNG per frame, numbered by source frame at `fps`, ready for shot.matte
    {"file": folder/%05d.png, "start": 0, "source_aligned": true}."""
    if (box is None) == (point is None):
        raise ValueError("track: give a box or a point")
    info = media.probe(path)
    v, duration = info["video"], info["duration"]
    start, end = max(0., start or 0.), min(duration, end if end is not None else duration)
    if not start <= at_s < end:
        raise ValueError("track: the moment must be inside the range (%.2f to %.2f s)" % (start, end))
    a, b = int(math.floor(start * fps + 1e-6)), int(math.ceil(end * fps - 1e-6))
    at = min(b - 1, max(a, int(round(at_s * fps))))
    if b - a > 3000:
        raise ValueError("track: at most 3000 frames in one go; shorten the range")
    scale = min(1., side / max(v["width"], v["height"]))
    w, h = (max(2, int(round(k * scale / 2)) * 2) for k in (v["width"], v["height"]))
    exe = media.swift_tool("track")
    with tempfile.TemporaryDirectory(prefix="studio-track-") as tmp:
        cmd = ["ffmpeg", "-v", "error", "-nostdin"] + media.HW + ["-i", path, "-an", "-sn", "-vf", ",".join(
            ["fps=%g" % fps, "trim=start_frame=%d:end_frame=%d" % (a, b), "setpts=PTS-STARTPTS"] + conform.resize(path, "scale=%d:%d:flags=area" % (w, h))),
            "-start_number", str(a), "-q:v", "2", os.path.join(tmp, "%05d.jpg")]
        subprocess.run(cmd, check=True, capture_output=True)
        have = sorted(int(n[:5]) for n in os.listdir(tmp) if n.endswith(".jpg"))
        if not have:
            raise ValueError("track: could not read frames from " + path)
        at = min(at, have[-1])
        if masks:
            os.makedirs(masks, exist_ok=True)
        rows = {}
        first = box

        def sweep(numbers):
            nonlocal first
            args = [exe] + (["--box", ",".join("%.6f" % k for k in first)] if first else ["--point", "%.6f,%.6f" % tuple(point)])
            if masks:
                args += ["--masks", masks]
            r = subprocess.run(args + [os.path.join(tmp, "%05d.jpg" % n) for n in numbers], capture_output=True, text=True)
            out = [json.loads(line) for line in r.stdout.splitlines() if line.startswith("{")]
            if r.returncode or not out or "error" in out[-1]:
                raise ValueError("track: " + (out[-1].get("error") if out else r.stderr[-300:] or "helper failed"))
            if first is None:
                first = out[0]["box"]
            for n, row in zip(numbers, out):
                rows[n] = row
            return out[0]["start"]
        how = sweep([n for n in have if n >= at])
        back = [n for n in reversed(have) if n <= at]
        if len(back) > 1:
            sweep(back)
    numbers = sorted(rows)
    return {"times": [n / fps for n in numbers], "boxes": [rows[n]["box"] for n in numbers],
            "confidence": [round(rows[n]["confidence"], 3) for n in numbers],
            "unmasked": sum(1 for n in numbers if masks and not rows[n]["masked"]), "started_from": how, "first_frame": numbers[0]}


def plan(path, what, start=0., end=None, box=None, point=None, at_s=None, fps=25, masks=None, rest=None, smooth_s=None):
    """What `studio follow` writes: keys for shot.follow, and how sure it is."""
    path = os.path.abspath(path)
    info = media.probe(path)
    if not info["video"]:
        raise ValueError("follow: %s has no picture" % path)
    end = min(info["duration"], end if end is not None else info["duration"])
    if what not in WHAT:
        raise ValueError("follow: choose " + ", ".join(WHAT))
    if end - start < .3:
        raise ValueError("follow: the range must last at least 0.3 s")
    report = {"schema": SCHEMA, "source": path, "what": what, "range_s": [round(start, 3), round(end, 3)]}
    warnings = []
    if what == "cursor":
        points, moving = cursor(path, start, end)
        if points is None:
            raise ValueError("follow: no moving pointer found; is this a screen recording?")
        times, rate = [start + i / 12 for i in range(len(points))], 12
        report["moving_share"] = round(moving, 2)
        path_ = camera(points, rate, rest or (.10, .10), smooth_s or .35)
    elif what == "face":
        points, times, share = face(path, start, end)
        if points is None:
            raise ValueError("follow: no face found")
        rate = 4
        report["face_share"] = round(share, 2)
        if share < .8:
            warnings.append("a face was found in only %d%% of samples" % round(100 * share))
        path_ = camera(points, rate, rest or (.05, .05), smooth_s or .5)
    else:
        got = track(path, start if at_s is None else at_s, box, point, start, end, fps, masks)
        times, rate = got["times"], fps
        points = [(b[0] + b[2] / 2, b[1] + b[3] / 2) for b in got["boxes"]]
        lost = [t for t, c in zip(times, got["confidence"]) if c < .3]
        report.update(started_from=got["started_from"], lowest_confidence=min(got["confidence"]),
                      boxes=[[round(t, 3)] + [round(k, 4) for k in b] for t, b in zip(times, got["boxes"])])
        if lost:
            warnings.append("lost the object from about %.2f s (%d frames); track again from there" % (lost[0], len(lost)))
        x, y, bw, bh = got["boxes"][len(got["boxes"]) // 2]
        if point is not None and bw * bh > .3:
            warnings.append("the point picked something that fills %d%% of the frame. To follow a part of it (or a thing "
                            "being held), use --box around that part" % round(100 * bw * bh))
        if got["unmasked"]:
            warnings.append("%d of %d frames have an empty mask: the object is not separate from what surrounds it (a held "
                            "thing counts as part of the person). Following still works; cutting it out does not"
                            % (got["unmasked"], len(times)))
        if masks:
            report["matte"] = {"file": os.path.join(os.path.abspath(masks), "%05d.png"), "start": 0, "source_aligned": True}
            report["matte_fps"] = fps
        path_ = camera(points, rate, rest or (.04, .04), smooth_s or .3)
    report["follow"] = {"keys": _keys(times, path_)}
    report["warnings"] = warnings
    return report
