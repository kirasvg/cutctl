"""Where are the people and where will the viewer look? Apple Vision, on-device.

Faces, an attention (saliency) grid, and body joints for still frames. Used by perceive
(people data, shot scale), render (auto text placement, graphics that follow a joint) and
the critic (text over faces).
"""
import json
import os
import shutil
import subprocess
import tempfile

import numpy as np
from PIL import Image

from . import media

# Friendly joint names -> Vision's names.
JOINTS = {"head": "head_joint", "neck": "neck_1_joint", "root": "root",
          "left_hand": "left_hand_joint", "right_hand": "right_hand_joint",
          "left_shoulder": "left_shoulder_1_joint", "right_shoulder": "right_shoulder_1_joint",
          "left_elbow": "left_forearm_joint", "right_elbow": "right_forearm_joint",
          "left_hip": "left_upLeg_joint", "right_hip": "right_upLeg_joint",
          "left_knee": "left_leg_joint", "right_knee": "right_leg_joint",
          "left_foot": "left_foot_joint", "right_foot": "right_foot_joint",
          "left_eye": "left_eye_joint", "right_eye": "right_eye_joint"}
PLACEMENT_PREFERENCES = {"top": [0.5, 0.25], "bottom": [0.5, 0.72], "center": [0.5, 0.5]}


def run(images):
    """Analyse image files (or RGB arrays). Returns one dict per image, in order."""
    tmp = None
    paths = []
    try:
        for k, im in enumerate(images):
            if isinstance(im, str):
                paths.append(im)
                continue
            if tmp is None:
                tmp = tempfile.mkdtemp(prefix="studio-look-")
            p = os.path.join(tmp, "%05d.jpg" % k)
            arr = np.asarray(im)
            img = Image.fromarray(arr)
            if img.width > 480:
                img = img.resize((480, max(2, int(img.height * 480 / img.width))), Image.BILINEAR)
            img.save(p, quality=90)
            paths.append(p)
        exe = media.swift_tool("look")
        out = {}
        for k in range(0, len(paths), 150):
            r = subprocess.run([exe] + paths[k:k + 150], capture_output=True, text=True)
            for line in r.stdout.splitlines():
                j = json.loads(line)
                out[j["file"]] = j
        return [_clean(out.get(p, {})) for p in paths]
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


def _clean(j):
    att = j.get("attention") or {}
    g = np.array(att.get("grid") or [0.0] * 256, np.float32).reshape(att.get("h", 16), att.get("w", 16))
    faces = [[max(0.0, f["x0"]), max(0.0, f["y0"]), min(1.0, f["x1"]), min(1.0, f["y1"])]
             for f in j.get("faces", []) if f.get("conf", 1) >= 0.5]
    people = []
    for p in j.get("people", []):
        joints = {}
        for name, vision_name in JOINTS.items():
            v = p.get("joints", {}).get(vision_name)
            if v and v[2] >= 0.3:
                joints[name] = [v[0], v[1]]
        people.append(joints)
    return {"faces": faces, "attention": g, "people": people}


def shot_scale(res):
    """wide / medium / close / extreme_close, from which body parts are in frame.

    Knees or feet visible: wide (full body). Hips visible: medium (waist up). Otherwise the
    face size decides close vs extreme_close. Joints make this work in any aspect ratio.
    """
    person = max(res["people"], key=len) if res["people"] else {}
    if any(k in person for k in ("left_knee", "right_knee", "left_foot", "right_foot")):
        return "wide"
    if any(k in person for k in ("left_hip", "right_hip")):
        return "medium"
    if res["faces"]:
        h = max(f[3] - f[1] for f in res["faces"])
        return "extreme_close" if h > 0.4 else "close"
    return "wide" if person else None


def attention_peak(res):
    g = res["attention"]
    if g.max() <= 0:
        return None
    yy, xx = np.mgrid[0:g.shape[0], 0:g.shape[1]]
    w = g ** 2
    return [round(float((xx * w).sum() / w.sum() + 0.5) / g.shape[1], 3),
            round(float((yy * w).sum() / w.sum() + 0.5) / g.shape[0], 3)]


def _cover(g, box):
    """Mean of grid g over a box in frame fractions."""
    H, W = g.shape
    x0, y0, x1, y1 = box
    a, b = int(max(0, np.floor(y0 * H))), int(min(H, np.ceil(y1 * H)))
    c, d = int(max(0, np.floor(x0 * W))), int(min(W, np.ceil(x1 * W)))
    if b <= a or d <= c:
        return 0.0
    return float(g[a:b, c:d].mean())


def overlap(box, other):
    """Share of `other` covered by `box`."""
    ix = max(0.0, min(box[2], other[2]) - max(box[0], other[0]))
    iy = max(0.0, min(box[3], other[3]) - max(box[1], other[1]))
    area = max(1e-9, (other[2] - other[0]) * (other[3] - other[1]))
    return ix * iy / area


def place(size, results, safe=None, prefer=None, step=0.02):
    """Best centre [x, y] for a box of `size` (w, h fractions) over these frames.

    Cost: how much viewer attention the box covers, plus a heavy penalty for covering
    any face, plus a light pull towards `prefer` ("top", "bottom" or [x, y]).
    """
    w, h = size
    safe = safe or {}
    x_lo, x_hi = safe.get("left", 0.03) + w / 2, 1 - safe.get("right", 0.03) - w / 2
    y_lo, y_hi = safe.get("top", 0.03) + h / 2, 1 - safe.get("bottom", 0.03) - h / 2
    if x_lo > x_hi:
        x_lo = x_hi = 0.5
    if y_lo > y_hi:
        y_lo = y_hi = 0.5
    target = PLACEMENT_PREFERENCES[prefer] if isinstance(prefer, str) else prefer
    best = None
    for y in np.arange(y_lo, y_hi + 1e-9, step):
        for x in np.arange(x_lo, x_hi + 1e-9, step):
            box = (x - w / 2, y - h / 2, x + w / 2, y + h / 2)
            cost = 0.0
            for r in results:
                cost += _cover(r["attention"], box)
                # penalise hiding part of a face, and text sitting on a face (huge in close-ups)
                cost += 4.0 * sum(max(overlap(box, f), overlap(f, box)) for f in r["faces"])
            cost /= max(1, len(results))
            if target:
                cost += 0.15 * ((x - target[0]) ** 2 + (y - target[1]) ** 2) ** 0.5
            if best is None or cost < best[0]:
                best = (cost, [round(float(x), 3), round(float(y), 3)])
    return best[1], round(best[0], 3)


def track(results, joint, smooth=3):
    """Per-frame [x, y] of a joint of the most prominent person, gaps filled, smoothed."""
    pts = []
    for r in results:
        p = None
        if r["people"]:
            person = max(r["people"], key=len)
            p = person.get(joint)
            if p is None and joint == "head" and r["faces"]:
                f = max(r["faces"], key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
                p = [(f[0] + f[2]) / 2, (f[1] + f[3]) / 2]
        pts.append(p)
    known = [i for i, p in enumerate(pts) if p is not None]
    if not known:
        return None
    arr = np.zeros((len(pts), 2))
    for d in range(2):
        arr[:, d] = np.interp(np.arange(len(pts)), known, [pts[i][d] for i in known])
    if smooth > 1 and len(pts) > smooth:
        k = np.ones(smooth) / smooth
        pad = np.pad(arr, ((smooth // 2, smooth // 2), (0, 0)), mode="edge")
        arr = np.stack([np.convolve(pad[:, d], k, "valid") for d in range(2)], 1)[:len(pts)]
    return arr.tolist()
