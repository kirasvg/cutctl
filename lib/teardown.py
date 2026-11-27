"""Measure a finished video you admire: rhythm, sync, energy, colour, on-screen text, sound.

The numbers become a critic profile, so your own edit can be checked against the reference.
"""
import difflib
import json
import os
import re
import shutil
import subprocess
import tempfile

import numpy as np
from PIL import Image, ImageDraw

from . import audio, media, sheets, vision

SR = 22050
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUCKETS = [(0, 0.25), (0.25, 0.5), (0.5, 1.0), (1.0, 2.0), (2.0, 4.0), (4.0, 1e9)]


def _pct(a, q):
    return round(float(np.percentile(a, q)), 2) if len(a) else None


def _norm(t):
    return re.sub(r"[^a-z0-9ऀ-ॿ]+", "", t.lower())


def _tint(rgb):
    """Describe a colour's cast in plain words from its offset against grey."""
    r, g, b = rgb - rgb.mean()
    if max(abs(r), abs(g), abs(b)) < 0.015:
        return "neutral"
    parts = []
    if b - r > 0.02:
        parts.append("cool/teal" if g > r else "blue")
    elif r - b > 0.02:
        parts.append("warm" if g > b else "magenta")
    if g - (r + b) / 2 > 0.02:
        parts.append("green")
    return "/".join(parts) or "neutral"


def _ocr(path, info, step_s, width):
    """On-screen text sampled every step_s seconds. Returns [(t, [lines])]."""
    v = info["video"]
    fps = v["fps"]
    n = int(info["duration"] / step_s)
    idx = [int(round(k * step_s * fps)) for k in range(n + 1)]
    size = sheets.thumb_size(v, width)
    tmp = tempfile.mkdtemp(prefix="studio-ocr-")
    try:
        got = media.grab(path, v["fps_str"], idx, size)
        files = []
        for i in sorted(got):
            p = os.path.join(tmp, "%06d.jpg" % i)
            Image.fromarray(got[i]).save(p, quality=92)
            files.append((i, p))
        exe = media.swift_tool("ocr")
        out = {}
        for k in range(0, len(files), 200):
            chunk = files[k:k + 200]
            r = subprocess.run([exe] + [p for _, p in chunk], capture_output=True, text=True)
            for line in r.stdout.splitlines():
                j = json.loads(line)
                out[j["file"]] = [L for L in j["lines"] if L["conf"] >= 0.5 and len(_norm(L["text"])) >= 2]
        return [(i / fps, out.get(p, [])) for i, p in files]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _spans(samples, step_s):
    """Group per-sample text lines into on-screen spans."""
    spans = []
    for t, lines in samples:
        for L in lines:
            key = _norm(L["text"])
            hit = None
            for s in spans:
                if s["_last"] >= t - step_s * 1.6 and difflib.SequenceMatcher(None, s["_key"], key).ratio() > 0.7:
                    hit = s
                    break
            if hit:
                hit["_last"] = t
                hit["end_s"] = round(t + step_s, 2)
                hit["_h"].append(L["y1"] - L["y0"])
                if len(L["text"]) > len(hit["text"]):
                    hit["text"] = L["text"]
            else:
                spans.append({"text": L["text"], "start_s": round(t, 2), "end_s": round(t + step_s, 2),
                              "box": [round(L[k], 3) for k in ("x0", "y0", "x1", "y1")],
                              "_key": key, "_last": t, "_h": [L["y1"] - L["y0"]]})
    for s in spans:
        s["height"] = round(float(np.median(s.pop("_h"))), 3)
        s.pop("_key"), s.pop("_last")
        s["duration_s"] = round(s["end_s"] - s["start_s"], 2)
    return spans


def measure(path, out_dir, ocr_step=0.5, bpm_hint=None, safe=None):
    os.makedirs(out_dir, exist_ok=True)
    info = media.probe(path)
    v = info["video"]
    if not v:
        raise SystemExit("studio: no video stream in " + path)
    fps, dur = v["fps"], info["duration"]
    feat = vision.analyze(path, v["fps_str"])
    n = len(feat["luma"])
    hits = vision.find_cuts(feat)
    shots = vision.shots(hits, n, fps)
    d = np.array([s["duration_s"] for s in shots])
    cut_t = [h["frame"] / fps for h in hits]

    # ---- picture per shot
    mids = [(s["start_frame"] + s["end_frame"]) // 2 for s in shots]
    small = media.grab(path, v["fps_str"], mids, sheets.thumb_size(v, 96))
    for s, m in zip(shots, mids):
        a, b = s["start_frame"], s["end_frame"]
        s["motion"] = round(float(feat["d_pix"][a + 1:b].mean()) if b - a > 1 else 0.0, 4)
        s["brightness"] = round(float(feat["luma"][a:b].mean()), 3)
        s["saturation"] = round(float(feat["sat"][a:b].mean()), 3)
        if m in small:
            f = small[m].astype(np.float32).reshape(-1, 3) / 255.0
            s["color"] = "#%02x%02x%02x" % tuple(int(c * 255) for c in f.mean(0))
    big = [small[m] for m in mids if m in small]
    pal = []
    if big:
        mosaic = Image.fromarray(np.concatenate([b[:, :, :] for b in big], axis=1))
        q = mosaic.quantize(colors=8, method=Image.Quantize.MEDIANCUT)
        counts = sorted(q.getcolors(), reverse=True)
        p = q.getpalette()
        tot = float(sum(c for c, _ in counts))
        pal = [{"color": "#%02x%02x%02x" % tuple(p[3 * i:3 * i + 3]), "share": round(c / tot, 3)}
               for c, i in counts]
    allpx = np.concatenate([b.reshape(-1, 3) for b in big]).astype(np.float32) / 255.0 if big else np.zeros((1, 3))
    lum = allpx @ vision_luma()
    lo, hi = np.percentile(lum, 20), np.percentile(lum, 80)
    shadow, high = allpx[lum <= lo].mean(0), allpx[lum >= hi].mean(0)

    # ---- sound
    snd = {"present": bool(info["audio"])}
    grid = sync = None
    onset_t = []
    lev = []
    if info["audio"]:
        x = media.audio(path, SR)
        env, _ = audio.onset_env(x, SR)
        onset_t = audio.onsets(env, SR)
        grid = audio.tempo(env, SR, bpm_hint)
        lev = audio.level_curve(x, SR, 1.0)
        snd.update({"loudness": media.loudness(path), "onsets_per_s": round(len(onset_t) / max(dur, 1e-6), 2),
                    "level_curve_db_1s": lev})
        try:
            from . import music
            snd["key"] = music.detect_key_full(media.audio(path, music.SR), music.SR)
        except Exception:
            pass
        if grid:
            snd["tempo"] = {k: grid[k] for k in ("bpm", "beat_s", "first_beat_s", "confidence")}
            if bpm_hint or grid["confidence"] >= 1.5:
                sync = audio.sync(cut_t, grid, 2)
                snd["cut_sync"] = sync
                if grid:
                    fb = audio.sync(cut_t, grid, 1)
                    snd["cut_sync_full_beats"] = fb

    # ---- energy curve per second: cut density + motion + level, each scaled 0..1
    secs = int(np.ceil(dur))
    cuts_s = np.zeros(secs)
    for t in cut_t:
        cuts_s[min(secs - 1, int(t))] += 1
    mot = np.array([feat["d_pix"][int(k * fps):int((k + 1) * fps)].mean() if int(k * fps) < n else 0
                    for k in range(secs)])
    lv = np.array((lev + [lev[-1]] * secs)[:secs]) if lev else np.zeros(secs)

    def unit(a):
        a = np.convolve(a, np.ones(3) / 3, "same") if len(a) > 2 else a
        rng = a.max() - a.min()
        return (a - a.min()) / rng if rng > 1e-9 else np.zeros_like(a)

    energy = (unit(cuts_s) + unit(mot) + unit(lv)) / 3.0 if secs else np.zeros(0)
    sections, k = [], 0
    # Levels are relative to this video: flat videos are all "steady"; otherwise mean +/- half a std.
    if secs and energy.std() >= 0.08:
        labels = np.digitize(energy, [energy.mean() - 0.5 * energy.std(), energy.mean() + 0.5 * energy.std()])
        names = ["low", "mid", "high"]
    else:
        labels, names = np.zeros(secs, int), ["steady"]
    while k < secs:
        j = k
        while j < secs and labels[j] == labels[k]:
            j += 1
        sections.append({"start_s": k, "end_s": j, "level": names[labels[k]]})
        k = j
    merged = []
    for s in sections:  # fold 1-second blips into their neighbour
        if merged and (s["end_s"] - s["start_s"] < 2 or merged[-1]["level"] == s["level"]):
            merged[-1]["end_s"] = s["end_s"]
        else:
            merged.append(s)

    # ---- on-screen text
    text = {"available": True}
    try:
        samples = _ocr(path, info, ocr_step, 720)
    except Exception as ex:  # no Vision framework, compile failure
        samples, text = [], {"available": False, "error": str(ex)}
    if text["available"]:
        spans = _spans(samples, ocr_step)
        with_text = sum(1 for _, L in samples if L)
        hs = [s["height"] for s in spans]
        zones = {"top": 0, "middle": 0, "bottom": 0}
        for s in spans:
            cy = (s["box"][1] + s["box"][3]) / 2
            zones["top" if cy < 1 / 3. else "middle" if cy < 2 / 3. else "bottom"] += 1
        words = [len(s["text"].split()) / max(s["duration_s"], ocr_step) for s in spans if s["duration_s"] >= 1]
        unsafe = []
        if safe:
            for s in spans:
                x0, y0, x1, y1 = s["box"]
                if y0 < safe["top"] or y1 > 1 - safe["bottom"] or x0 < safe["left"] or x1 > 1 - safe["right"]:
                    unsafe.append(s["text"])
        text.update({"sample_step_s": ocr_step, "coverage": round(with_text / max(1, len(samples)), 2),
                     "spans": spans, "count": len(spans),
                     "median_on_screen_s": _pct([s["duration_s"] for s in spans], 50),
                     "median_height": _pct(hs, 50), "largest_height": round(max(hs), 3) if hs else None,
                     "zones": zones, "reading_words_per_s": _pct(words, 50),
                     "outside_safe_zone": unsafe,
                     "first_text_s": spans[0]["start_s"] if spans else None})

    def first_events(w):
        return sum(1 for t in cut_t if t <= w) + sum(1 for t in onset_t if t <= w)

    T = {"schema": "studio.teardown/1", "file": os.path.abspath(path), "probe": info,
         "rhythm": {"shots": len(shots), "cuts_per_10s": round(len(hits) / max(dur, 1e-6) * 10, 1),
                    "shot_s": {"median": _pct(d, 50), "mean": round(float(d.mean()), 2), "p10": _pct(d, 10),
                               "p90": _pct(d, 90), "min": round(float(d.min()), 2), "max": round(float(d.max()), 2)},
                    "shot_length_buckets": {"%g-%gs" % (a, b) if b < 1e8 else ">%gs" % a:
                                            int(((d >= a) & (d < b)).sum()) for a, b in BUCKETS},
                    "bursts": sum(1 for h in hits if h["kind"] == "burst"),
                    "flashes": sum(1 for h in hits if h["kind"] == "flash")},
         "hook": {"first_cut_s": round(cut_t[0], 2) if cut_t else None,
                  "events_first_1_5s": first_events(1.5), "events_first_3s": first_events(3.0)},
         "ending": {"last_shot_s": shots[-1]["duration_s"] if shots else None},
         "energy": {"curve_1s": [round(float(e), 2) for e in energy], "sections": merged},
         "look": {"brightness": round(float(feat["luma"].mean()), 3),
                  "contrast": round(float(lum.std()), 3), "saturation": round(float(feat["sat"].mean()), 3),
                  "shadows": _tint(shadow), "highlights": _tint(high), "palette": pal},
         "sound": snd, "text": text, "shots": shots,
         "cuts": [dict(h, t_s=round(h["frame"] / fps, 3)) for h in hits]}

    _sheet(path, info, shots, mids, os.path.join(out_dir, "shots.jpg"))
    _strip(T, os.path.join(out_dir, "rhythm.png"), grid)
    with open(os.path.join(out_dir, "teardown.json"), "w") as f:
        json.dump(T, f, indent=1, ensure_ascii=False)
    with open(os.path.join(out_dir, "teardown.md"), "w") as f:
        f.write(report(T))
    return T


def vision_luma():
    return np.array([0.299, 0.587, 0.114], np.float32)


def _sheet(path, info, shots, mids, out):
    v = info["video"]
    picks = list(zip(shots, mids))
    if len(picks) > 80:
        picks = [picks[int(k)] for k in np.linspace(0, len(picks) - 1, 80)]
    got = media.grab(path, v["fps_str"], [m for _, m in picks], sheets.thumb_size(v, 200))
    sheets.write([(got[m], "#%d %.2fs %.2fs" % (s["index"], s["start_s"], s["duration_s"]))
                  for s, m in picks if m in got], out, cols=8)


def _strip(T, out, grid):
    """One image of the whole video's rhythm: shots, cuts, beats, energy, text, level."""
    dur = T["probe"]["duration"]
    W, pad = 1600, 60
    rows = [("shots", 50), ("cuts", 30), ("beats", 22), ("energy", 70), ("text", 30), ("level", 50)]
    H = sum(h for _, h in rows) + 10 * len(rows) + 40
    im = Image.new("RGB", (W, H), (18, 18, 22))
    d = ImageDraw.Draw(im)
    font = sheets._font(13)

    def X(t):
        return pad + (W - pad - 10) * t / max(dur, 1e-6)

    y = 10
    for name, h in rows:
        d.text((6, y + h / 2 - 7), name, fill=(170, 170, 180), font=font)
        if name == "shots":
            for s in T["shots"]:
                d.rectangle((X(s["start_s"]), y, X(s["start_s"] + s["duration_s"]), y + h),
                            fill=s.get("color", "#444444"), outline=(18, 18, 22))
        elif name == "cuts":
            for c in T["cuts"]:
                col = {"cut": (255, 255, 255), "flash": (255, 230, 0), "burst": (255, 46, 136)}[c["kind"]]
                d.line((X(c["t_s"]), y, X(c["t_s"]), y + h), fill=col, width=2)
        elif name == "beats" and grid:
            for k, b in enumerate(grid["beats"]):
                d.line((X(b), y + (0 if k % 4 == 0 else 8), X(b), y + h), fill=(0, 229, 255) if k % 4 == 0 else (60, 120, 140))
        elif name == "energy":
            e = T["energy"]["curve_1s"]
            pts = [(X(k + 0.5), y + h - v * h) for k, v in enumerate(e)]
            if len(pts) > 1:
                d.line(pts, fill=(255, 120, 60), width=3)
            for s in T["energy"]["sections"]:
                d.text((X(s["start_s"]) + 3, y + 2), s["level"], fill=(120, 120, 130), font=font)
        elif name == "text":
            for s in T["text"].get("spans", []):
                d.rectangle((X(s["start_s"]), y + 4, X(s["end_s"]), y + h - 4), fill=(140, 90, 255))
        elif name == "level":
            lev = T["sound"].get("level_curve_db_1s", [])
            for k, v in enumerate(lev):
                hh = max(0, min(1, (v + 60) / 60.0)) * h
                d.rectangle((X(k), y + h - hh, X(k + 1) - 1, y + h), fill=(90, 200, 120))
        y += h + 10
    for t in range(0, int(dur) + 1, 5 if dur > 20 else 1):
        d.text((X(t) - 4, y + 4), "%ds" % t, fill=(150, 150, 160), font=font)
    im.save(out)


def report(T, ref=None):
    r, s, t, L = T["rhythm"], T["sound"], T["text"], T["look"]
    sync = s.get("cut_sync")
    lines = ["# Teardown: %s" % os.path.basename(T["file"]), "",
             "%.1f s, %dx%d at %g fps. Look at `rhythm.png` and `shots.jpg` next to this file."
             % (T["probe"]["duration"], T["probe"]["video"]["width"], T["probe"]["video"]["height"],
                T["probe"]["video"]["fps"]), "", "## What it does, in numbers", ""]
    lines.append("- **Pace:** %d hard visual changes (cuts, flashes, strobes), %.1f per 10 s, so %d segments. "
                 "Median segment %.2f s (middle 80%%: %.2f-%.2f s), longest %.2f s. "
                 "%d of the changes are strobe/glitch bursts, %d are white flashes."
                 % (len(T["cuts"]), r["cuts_per_10s"], r["shots"], r["shot_s"]["median"], r["shot_s"]["p10"], r["shot_s"]["p90"],
                    r["shot_s"]["max"], r["bursts"], r["flashes"]))
    lines.append("- **Segment lengths:** " + ", ".join("%s: %d" % kv for kv in r["shot_length_buckets"].items()) + ".")
    if s.get("tempo"):
        tm = s["tempo"]
        if sync:
            lines.append("- **Music and cuts:** %.1f BPM (confidence %.1f). Cut-to-half-beat lock %.2f; random "
                         "cuts would score about %.2f. Typical miss %.0f ms."
                         % (tm["bpm"], tm["confidence"], sync["lock"], sync["chance_lock"], sync["median_error_ms"]))
        else:
            lines.append("- **Music:** no steady beat found (confidence %.1f), so cut sync wasn't scored."
                         % tm["confidence"])
    if s.get("key"):
        lines.append("- **Key:** %s%s (use it to tune risers, bass and hits)." % (
            s["key"]["key"], " or %s" % s["key"]["or"] if s["key"].get("or") else ""))
    if s.get("loudness"):
        lo = s["loudness"]
        lines.append("- **Loudness:** %s LUFS integrated, true peak %s dBTP, %.1f audio hits per second."
                     % (lo["integrated_lufs"], lo["true_peak_db"], s["onsets_per_s"]))
    h = T["hook"]
    lines.append("- **Hook:** first cut at %s s; %d picture/sound events in the first 1.5 s, %d in the first 3 s."
                 % (h["first_cut_s"], h["events_first_1_5s"], h["events_first_3s"]))
    lines.append("- **Energy:** " + " → ".join("%s %d-%ds" % (x["level"], x["start_s"], x["end_s"])
                                               for x in T["energy"]["sections"]) + ".")
    lines.append("- **Look:** brightness %.2f, contrast %.2f, saturation %.2f; shadows %s, highlights %s. "
                 "Main colours: %s." % (L["brightness"], L["contrast"], L["saturation"], L["shadows"],
                                        L["highlights"], ", ".join(p["color"] for p in L["palette"][:5])))
    if t.get("available"):
        if t["count"]:
            lines.append("- **Text on screen:** %d pieces, on screen %d%% of the time, each for a median %.1f s. "
                         "Typical text height %.1f%% of the frame (largest %.1f%%). Placement: %s."
                         % (t["count"], 100 * t["coverage"], t["median_on_screen_s"], 100 * t["median_height"],
                            100 * t["largest_height"], ", ".join("%s %d" % kv for kv in t["zones"].items())))
            if t["outside_safe_zone"]:
                lines.append("- **Text in platform UI zones:** %s." % ", ".join(repr(x) for x in t["outside_safe_zone"][:8]))
            lines += ["", "### Text timeline", ""] + ["- %.2f-%.2f s: %s" % (x["start_s"], x["end_s"], x["text"])
                                                       for x in t["spans"][:60]]
        else:
            lines.append("- **Text on screen:** none detected.")
    lines += ["", "## Not measured", "",
              "Why it works: the idea, jokes, performance and story. Transitions are counted as cuts, flashes "
              "and bursts but not named. Text is read every %.1f s, so very short flashes of text can be missed."
              % t.get("sample_step_s", 0.5), ""]
    return "\n".join(lines)


# ---------------------------------------------------------------- profiles and comparison

def to_profile(teardowns, name, base="hype"):
    """A critic profile whose thresholds come from one or more references."""
    with open(os.path.join(HERE, "profiles", base + ".json")) as f:
        P = json.load(f)
    med = lambda xs: float(np.median([x for x in xs if x is not None])) if any(x is not None for x in xs) else None
    vs = [T["probe"]["video"] for T in teardowns]
    w, h = vs[0]["width"], vs[0]["height"]
    from math import gcd
    g = gcd(w, h)
    P["aspect"] = "%d:%d" % (w // g, h // g) if all((v["width"], v["height"]) == (w, h) for v in vs) else P.get("aspect")
    if not P["aspect"]:
        P.pop("aspect")
    # Loose enough that every reference passes its own profile.
    P["max_shot_s"] = round(max(max(T["rhythm"]["shot_s"]["p90"] * 1.5, T["rhythm"]["shot_s"]["max"] * 1.1)
                                for T in teardowns), 1)
    P["median_shot_max_s"] = round(med([T["rhythm"]["shot_s"]["median"] for T in teardowns]) * 1.5, 2)
    lufs = med([T["sound"].get("loudness", {}).get("integrated_lufs") for T in teardowns])
    if lufs is not None:
        P["lufs"] = [round(lufs - 2.5, 1), round(lufs + 2.5, 1)]
    locks = [T["sound"]["cut_sync"]["lock"] for T in teardowns if T["sound"].get("cut_sync")]
    if locks and min(locks) >= 0.5:
        P["sync_lock_pass"] = round(0.85 * med(locks), 2)
        P["sync_lock_warn"] = round(0.55 * med(locks), 2)
    else:  # the references don't cut on the beat, so don't demand it
        P.pop("sync_lock_pass", None)
        P.pop("sync_lock_warn", None)
    P["hook_min_events"] = max(1, int(0.7 * min(T["hook"]["events_first_1_5s"] for T in teardowns)))
    P["median_shot_max_s"] = max(P["median_shot_max_s"],
                                 max(T["rhythm"]["shot_s"]["median"] for T in teardowns))
    P["description"] = "Derived from %d reference(s): %s" % (
        len(teardowns), ", ".join(os.path.basename(T["file"]) for T in teardowns))
    P["reference"] = {
        "cuts_per_10s": round(med([T["rhythm"]["cuts_per_10s"] for T in teardowns]), 1),
        "median_shot_s": round(med([T["rhythm"]["shot_s"]["median"] for T in teardowns]), 2),
        "text_coverage": med([T["text"].get("coverage") for T in teardowns]),
        "text_median_height": med([T["text"].get("median_height") for T in teardowns]),
        "saturation": round(med([T["look"]["saturation"] for T in teardowns]), 3),
        "brightness": round(med([T["look"]["brightness"] for T in teardowns]), 3),
    }
    path = os.path.join(HERE, "profiles", name + ".json")
    with open(path, "w") as f:
        json.dump(P, f, indent=1)
    return path, P


ROWS = [("Cuts per 10 s", lambda T: T["rhythm"]["cuts_per_10s"]),
        ("Median shot (s)", lambda T: T["rhythm"]["shot_s"]["median"]),
        ("Longest shot (s)", lambda T: T["rhythm"]["shot_s"]["max"]),
        ("Bursts / flashes", lambda T: "%d / %d" % (T["rhythm"]["bursts"], T["rhythm"]["flashes"])),
        ("Cut-to-beat lock", lambda T: (T["sound"].get("cut_sync") or {}).get("lock")),
        ("BPM", lambda T: (T["sound"].get("tempo") or {}).get("bpm")),
        ("Loudness (LUFS)", lambda T: (T["sound"].get("loudness") or {}).get("integrated_lufs")),
        ("Events in first 1.5 s", lambda T: T["hook"]["events_first_1_5s"]),
        ("Text on screen (share)", lambda T: T["text"].get("coverage")),
        ("Text height (share of frame)", lambda T: T["text"].get("median_height")),
        ("Brightness", lambda T: T["look"]["brightness"]),
        ("Saturation", lambda T: T["look"]["saturation"]),
        ("Shadows / highlights", lambda T: "%s / %s" % (T["look"]["shadows"], T["look"]["highlights"]))]


def compare(mine, refs):
    head = "| | Yours | " + " | ".join("Ref: " + os.path.basename(T["file"]) for T in refs) + " |"
    out = [head, "|" + "---|" * (2 + len(refs))]
    for label, fn in ROWS:
        vals = []
        for T in [mine] + refs:
            try:
                vals.append(fn(T))
            except (KeyError, TypeError):
                vals.append(None)
        out.append("| %s | %s |" % (label, " | ".join("–" if v is None else str(v) for v in vals)))
    return "\n".join(out) + "\n"
