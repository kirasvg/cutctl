"""Where to cut: cut points on action and on the beat, and match cuts between clips.

Scores the measurable parts of Walter Murch's criteria for a cut: rhythm (the beat grid),
eye trace (where the viewer is looking on both sides of the cut) and 2D continuity
(shape and layout similarity). Emotion and story (74% of his weighting) stay with the
editor; these are candidates to look at, not decisions.
"""
import os

import numpy as np

from . import look, media, sheets, vision

STEP = 0.25  # seconds between candidate frames


def _clip_data(path, step=STEP):
    info = media.probe(path)
    v = info["video"]
    afps = min(12.0, v["fps"])
    feat = vision.analyze(path, afps)
    motion = feat["d_pix"]
    win = max(1, int(afps * 0.25))
    sm = np.convolve(motion, np.ones(win) / win, "same")
    times = np.arange(0, info["duration"] - 0.05, step)
    idx = [int(round(t * v["fps"])) for t in times]
    from PIL import Image
    big = media.grab(path, v["fps_str"], idx, sheets.thumb_size(v, 240))
    keys = sorted(big)
    times = np.array([k / v["fps"] for k in keys])
    sw, sh = sheets.thumb_size(v, 72)
    frames = [np.asarray(Image.fromarray(big[k]).resize((sw, sh), Image.BILINEAR)) for k in keys]
    res = look.run([big[k] for k in keys]) if len(keys) <= 600 else [None] * len(keys)
    return {"path": path, "info": info, "times": times, "frames": frames, "look": res,
            "motion": np.interp(times, np.arange(len(sm)) / afps, sm), "afps": afps}


def _signature(rgb):
    """Layout signature: a small luminance-edge map plus a coarse colour layout, both normalised."""
    g = rgb.astype(np.float32).mean(2) / 255.0
    gx = np.abs(np.diff(g, axis=1))[:-1]
    gy = np.abs(np.diff(g, axis=0))[:, :-1]
    e = gx + gy
    h, w = e.shape
    e = e[:h - h % 4, :w - w % 4].reshape(h // 4, 4, w // 4, 4).mean((1, 3))
    e = (e - e.mean()) / (e.std() + 1e-6)
    col = rgb.astype(np.float32)[:rgb.shape[0] - rgb.shape[0] % 8, :rgb.shape[1] - rgb.shape[1] % 8]
    col = col.reshape(col.shape[0] // 8, 8, col.shape[1] // 8, 8, 3).mean((1, 3)) / 255.0
    return e.ravel(), col.ravel()


def action_points(d, grid=None, top=8):
    """Moments where movement starts or peaks: good places to cut on action."""
    m = d["motion"]
    if not len(m):
        return []
    dm = np.gradient(m)
    out = []
    for i in range(1, len(m) - 1):
        onset = dm[i] > 0 and dm[i] >= dm[i - 1] and dm[i] > dm[i + 1] and m[i + 1] > np.percentile(m, 60)
        if onset:
            t = float(d["times"][i])
            score = float(m[min(len(m) - 1, i + 2)] / (m.max() + 1e-9))
            item = {"t_s": round(t, 2), "kind": "action starts", "score": round(score, 2)}
            r = d["look"][i]
            if r:
                item["scale"] = look.shot_scale(r)
                item["attention"] = look.attention_peak(r)
            if grid:
                ph = ((t - grid["first_beat_s"]) / (grid["beat_s"] / 2)) % 1
                item["beat_offset_ms"] = round(((ph + 0.5) % 1 - 0.5) * grid["beat_s"] / 2 * 1000)
            out.append(item)
    out.sort(key=lambda x: -x["score"])
    return out[:top]


def match_cuts(a, b, top=6, min_gap=0.75):
    """Best (out point in a, in point in b) pairs: similar layout and the eye stays put."""
    sa = [_signature(f) for f in a["frames"]]
    sb = [_signature(f) for f in b["frames"]]
    pairs = []
    for i, (ea, ca) in enumerate(sa):
        for j, (eb, cb) in enumerate(sb):
            n = min(len(ea), len(eb))
            shape = float(np.dot(ea[:n], eb[:n]) / n)
            colour = 1 - float(np.abs(ca[:min(len(ca), len(cb))] - cb[:min(len(ca), len(cb))]).mean()) * 3
            eye = 0.0
            ra, rb = a["look"][i], b["look"][j]
            pa, pb = (look.attention_peak(ra) if ra else None), (look.attention_peak(rb) if rb else None)
            if pa and pb:
                eye = 1 - min(1.0, np.hypot(pa[0] - pb[0], pa[1] - pb[1]) / 0.35)
            score = 0.45 * shape + 0.2 * max(0, colour) + 0.35 * eye
            pairs.append((score, i, j, shape, eye))
    pairs.sort(reverse=True)
    out, used = [], []
    for score, i, j, shape, eye in pairs:
        ta, tb = float(a["times"][i]), float(b["times"][j])
        if any(abs(ta - u) < min_gap and abs(tb - v) < min_gap for u, v in used):
            continue
        used.append((ta, tb))
        out.append({"out_s": round(ta, 2), "in_s": round(tb, 2), "score": round(score, 3),
                    "shape_match": round(shape, 2), "eye_trace": round(eye, 2)})
        if len(out) >= top:
            break
    return out


def run(paths, out_dir, bpm=None, music=None):
    os.makedirs(out_dir, exist_ok=True)
    from . import audio as aud
    grid = None
    if music or bpm:
        src = music or paths[0]
        x = media.audio(src, 22050)
        env, _ = aud.onset_env(x, 22050)
        grid = aud.tempo(env, 22050, bpm)
    data = [_clip_data(p) for p in paths]
    rep = {"schema": "studio.suggest/1", "beat_grid": None if not grid else
           {k: grid[k] for k in ("bpm", "beat_s", "first_beat_s", "confidence")}, "clips": [], "match_cuts": []}
    for d in data:
        rep["clips"].append({"file": d["path"], "cut_on_action": action_points(d, grid)})
    tiles = []
    for ia, a in enumerate(data):
        for ib, b in enumerate(data):
            if ia == ib and len(data) > 1:
                continue
            for m in match_cuts(a, b)[:3]:
                m.update({"from": os.path.basename(a["path"]), "to": os.path.basename(b["path"])})
                rep["match_cuts"].append(m)
                fa = a["frames"][int(np.argmin(np.abs(a["times"] - m["out_s"])))]
                fb = b["frames"][int(np.argmin(np.abs(b["times"] - m["in_s"])))]
                h = min(fa.shape[0], fb.shape[0])
                tiles.append((np.concatenate([fa[:h], np.full((h, 2, 3), 255, np.uint8), fb[:h]], 1),
                              "%.2f>%.2f %.2f" % (m["out_s"], m["in_s"], m["score"])))
    rep["match_cuts"].sort(key=lambda m: -m["score"])
    if tiles:
        big = [(np.asarray(__import__("PIL.Image", fromlist=["Image"]).fromarray(t).resize(
            (t.shape[1] * 3, t.shape[0] * 3))), lab) for t, lab in tiles[:24]]
        sheets.write(big, os.path.join(out_dir, "match_cuts.jpg"), cols=4)
    import json
    with open(os.path.join(out_dir, "suggest.json"), "w") as f:
        json.dump(rep, f, indent=1)
    return rep
