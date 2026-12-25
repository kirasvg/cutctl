"""Turn raw clips into footage.json plus contact sheets an agent can read."""
import json
import os
import re

import numpy as np

from . import audio, conform, media, sheets, vision

SR = 22050


def _curve(a, fps, step_s=0.5, fn=np.mean, nd=4):
    n = max(1, int(round(fps * step_s)))
    return [round(float(fn(a[i:i + n])), nd) for i in range(0, len(a), n)]


def _slug(path):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.splitext(os.path.basename(path))[0])


def clip(path, out_dir, fps=12.0, bpm_hint=None, transcript=True, people=True, asr=None, language="auto"):
    info = media.probe(path)
    rec = {"path": os.path.abspath(path), "probe": info, "notes": []}
    v = info["video"]
    if v:
        afps = min(fps, v["fps"]) if fps else v["fps"]
        feat = vision.analyze(path, afps)
        n = len(feat["luma"])
        hits = vision.find_cuts(feat)
        shot_list = vision.shots(hits, n, afps)
        for s in shot_list:
            a, b = s["start_frame"], s["end_frame"]
            s["motion"] = round(float(feat["d_pix"][a + 1:b].mean()) if b - a > 1 else 0.0, 4)
            s["brightness"] = round(float(feat["luma"][a:b].mean()), 3)
            s["sharpest_s"] = round((a + int(np.argmax(feat["sharp"][a:b]))) / afps, 3)
        motion = feat["d_pix"].copy()
        for h in hits:
            motion[h["frame"]] = 0
        win = max(1, int(afps * 0.5))
        smooth = np.convolve(motion, np.ones(win) / win, "same")
        peaks, taken = [], np.zeros(n, bool)
        for i in np.argsort(-smooth):
            if len(peaks) >= 8 or smooth[i] <= 0:
                break
            if not taken[max(0, i - int(afps)):i + int(afps)].any():
                peaks.append({"t_s": round(i / afps, 2), "motion": round(float(smooth[i]), 4)})
                taken[i] = True
        rec["video"] = {
            "analysis_fps": afps, "frames_analyzed": n,
            "cuts": [dict(h, t_s=round(h["frame"] / afps, 3)) for h in hits],
            "shots": shot_list,
            "motion_peaks": sorted(peaks, key=lambda p: p["t_s"]),
            "curves_step_s": 0.5,
            "motion_curve": _curve(feat["d_pix"], afps),
            "brightness_curve": _curve(feat["luma"], afps, nd=3),
            "sharpness_curve": _curve(feat["sharp"], afps, fn=np.max, nd=5),
            "brightness_mean": round(float(feat["luma"].mean()), 3),
            "saturation_mean": round(float(feat["sat"].mean()), 3),
        }
        if rec["video"]["brightness_mean"] < 0.25:
            rec["notes"].append("Dark footage (mean brightness %.2f): plan an exposure lift and expect noise."
                                % rec["video"]["brightness_mean"])
        if v["variable_frame_rate"]:
            rec["notes"].append("Variable frame rate: conform to a constant rate before frame-accurate work.")
        rec["notes"] += conform.notes(path)
        sheet = os.path.join(out_dir, "sheets", _slug(path) + ".jpg")
        rec["sheet"] = sheets.from_video(path, info, sheet)
    if info["audio"]:
        x = media.audio(path, SR)
        env, _ = audio.onset_env(x, SR)
        grid = audio.tempo(env, SR, bpm_hint)
        rec["audio"] = {
            "loudness": media.loudness(path),
            "level_curve_db": audio.level_curve(x, SR), "level_curve_step_s": 0.5,
            "onsets_s": audio.onsets(env, SR),
            "tempo": grid,
        }
        if grid and grid["confidence"] < 1.5:
            rec["notes"].append("No steady beat found (confidence %.2f): treat tempo as unreliable; "
                                "this is normal for speech or location sound." % grid["confidence"])
    else:
        rec["notes"].append("No audio stream.")
    if v and people:
        rec["people"] = _people(path, info)
        for sh in rec["video"]["shots"]:
            got = [x["scale"] for x in rec["people"]["samples"]
                   if sh["start_s"] <= x["t"] < sh["start_s"] + sh["duration_s"] and x["scale"]]
            sh["scale"] = max(set(got), key=got.count) if got else None
    rec["transcript"] = None
    if transcript and info["audio"]:
        from . import transcribe
        t = transcribe.run(path,language,asr=asr)
        if "error" in t:
            rec["notes"].append("No transcript: " + t["error"])
        else:
            rec["transcript"] = t
    return rec


def _people(path, info, step_s=0.5):
    """Faces, viewer attention, body joints and shot scale every step_s seconds (Apple Vision)."""
    from . import look
    v = info["video"]
    idx = [int(round(k * step_s * v["fps"])) for k in range(int(info["duration"] / step_s) + 1)]
    got = media.grab(path, v["fps_str"], idx, sheets.thumb_size(v, 360))
    keys = sorted(got)
    res = look.run([got[i] for i in keys])
    samples = []
    for i, r in zip(keys, res):
        samples.append({"t": round(i / v["fps"], 2), "faces": [[round(x, 3) for x in f] for f in r["faces"]],
                        "attention_peak": look.attention_peak(r), "scale": look.shot_scale(r),
                        "people": len(r["people"]),
                        "joints": {k: [round(x, 3) for x in p] for k, p in (max(r["people"], key=len).items()
                                                                           if r["people"] else [])}})
    return {"step_s": step_s, "samples": samples,
            "note": "Boxes and points are fractions of the frame, (0,0) top-left. attention_peak is where a "
                    "viewer is most likely looking. scale comes from the largest face."}


def run(paths, out_dir, fps=12.0, bpm_hint=None, transcript=True, people=True, asr=None, language="auto", visual_observations=False, search=None, pin_source=False):
    if pin_source:
        from .observation_index import source_hash
        if len(paths)!=1:
            raise ValueError("--pin-source requires one input")
        before, _ = source_hash(paths[0])
    os.makedirs(os.path.join(out_dir, "sheets"), exist_ok=True)
    clips = [clip(p, out_dir, fps, bpm_hint, transcript, people, asr, language) for p in paths]
    if pin_source:
        if source_hash(paths[0])[0] != before:
            raise ValueError("Source changed during perception")
        clips[0]['source_sha256'] = before
    doc = {"schema": "studio.footage/1", "clips": clips,
           "not_measured": ["who or what is in frame: read the contact sheets",
                            "transcripts are machine-made: check names and mixed-language speech"]}
    if search is not None:
        from . import visual_search
        doc['visual_search'] = visual_search.response(paths[0], *search)
    if visual_observations:
        from . import visual_observations as V
        import uuid
        target=os.path.join(out_dir,'visual-observations',uuid.uuid4().hex)
        try:doc['visual_observations']=V.summary(V.analyze(paths,target),target)
        except (OSError,ValueError,TypeError,KeyError) as exc:doc['visual_observations']={'status':'unavailable','reason':str(exc),'advisory':True}
        doc['not_measured'].append('Visual observations are advisory; unavailable samples, semantic quality and native regeneration remain unverified.')
    out = os.path.join(out_dir, "footage.json")
    with open(out, "w") as f:
        json.dump(doc, f, indent=1)
    return out, doc
