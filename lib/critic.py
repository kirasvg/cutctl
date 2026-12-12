"""Measure a rendered export against a profile. Writes report.json, report.md and sheets."""
import json
import os
import sys

import numpy as np
from PIL import Image

from . import audio, media, sheets, vision

SR = 22050
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ORDER = {"FAIL": 0, "WARN": 1, "PASS": 2, "INFO": 3}


def load_profile(name):
    path = name if os.path.exists(name) else os.path.join(HERE, "profiles", name + ".json")
    with open(path) as f:
        return json.load(f)


def dynamics(loud, P, add):
    """How the mix moves, beyond its average level.

    Peak-to-loudness ratio (true peak minus integrated loudness) below about 6 dB means the
    mix is limited flat and tires the ear. Loudness range above about 12 LU means quiet
    passages fall under a phone speaker's noise floor and street noise. Both are EBU R128
    measures from the same pass as integrated loudness; limits are per profile.
    """
    I, tp, lra = loud.get("integrated_lufs"), loud.get("true_peak_db"), loud.get("range_lu")
    if I is None or tp is None or I <= -60:
        return
    plr = tp - I
    plr_min, lra_max = P.get("plr_min_db", 6.0), P.get("lra_max_lu", 12.0)
    problems, fixes = [], []
    if plr < plr_min:
        problems.append("peak-to-loudness ratio %.1f dB is under %g: the mix is squashed flat" % (plr, plr_min))
        fixes.append("ease the limiter or compressor so hits stand above the bed")
    if lra is not None and lra > lra_max:
        problems.append("loudness range %.1f LU is over %g: quiet passages will vanish on a phone" % (lra, lra_max))
        fixes.append("lift quiet passages or compress the music bus")
    value = {"plr_db": round(plr, 1), "lra_lu": lra}
    if problems:
        add("dynamics", "WARN", value, "Dynamics: " + "; ".join(problems) + ".", "To fix: " + "; ".join(fixes) + ".")
    else:
        add("dynamics", "PASS", value, "Dynamics: peak-to-loudness %.1f dB, loudness range %s LU."
            % (plr, "%.1f" % lra if lra is not None else "unmeasured"))


def run(path, out_dir, profile=None, bpm_hint=None, platform=None, caption_sidecar=None):
    os.makedirs(out_dir, exist_ok=True)
    from . import policy
    side_ = path + ".studio.json"
    evidence = {}
    if os.path.exists(side_):
        with open(side_) as f:
            evidence = json.load(f)
    # Legacy MP4s without evidence retain the critic CLI hype fallback.
    profile, P, _ = policy.resolve(override=profile or evidence.get("effective_profile") or "hype")
    if not platform:
        platform = evidence.get("platform")
    if platform:
        from . import platforms
        P["safe_zones"] = platforms.zones(platform)
    info = media.probe(path)
    v, a = info["video"], info["audio"]
    checks = []

    def add(cid, status, value, message, fix=None):
        checks.append({"id": cid, "status": status, "value": value, "message": message, "fix": fix})

    if not v:
        add("video", "FAIL", None, "No video stream.", "Re-export with video.")
        return _finish(path, out_dir, profile, info, checks, {}, [])

    # ---- format
    w, h, fps = v["width"], v["height"], v["fps"]
    want = P.get("aspect")
    if want:
        aw, ah = [float(x) for x in want.split(":")]
        ok = abs(w / float(h) - aw / ah) < 0.01
        add("aspect", "PASS" if ok else "FAIL", "%dx%d" % (w, h),
            "Frame is %dx%d; profile wants %s." % (w, h, want),
            None if ok else "Render at a %s canvas." % want)
    short = min(w, h)
    ok = short >= P.get("min_short_side", 0)
    add("resolution", "PASS" if ok else "WARN", short,
        "Short side is %d px (minimum %d)." % (short, P.get("min_short_side", 0)),
        None if ok else "Render at a larger canvas; do not upscale a finished export.")
    lo, hi = P.get("fps", [0, 1000])
    ok = lo <= fps <= hi and not v["variable_frame_rate"]
    add("frame_rate", "PASS" if ok else "WARN", fps,
        "%.3f fps%s." % (fps, ", variable" if v["variable_frame_rate"] else ", constant"),
        None if ok else "Export at a constant %g-%g fps." % (lo, hi))

    # ---- picture
    feat = vision.analyze(path, v["fps_str"])
    n = len(feat["luma"])
    hits = vision.find_cuts(feat)
    shot_list = vision.shots(hits, n, fps)
    durs = np.array([s["duration_s"] for s in shot_list]) if shot_list else np.zeros(1)
    longest = max(shot_list, key=lambda s: s["duration_s"]) if shot_list else None
    stats = {"shots": len(shot_list), "median_shot_s": round(float(np.median(durs)), 2),
             "longest_shot_s": round(float(durs.max()), 2),
             "cuts_per_10s": round(len(hits) / max(info["duration"], 1e-6) * 10, 1)}

    if "max_shot_s" in P and longest:
        ok = longest["duration_s"] <= P["max_shot_s"]
        add("longest_shot", "PASS" if ok else "WARN", longest["duration_s"],
            "Longest stretch without a hard visual change: %.2f s at %.2f s (limit %.1f s)."
            % (longest["duration_s"], longest["start_s"], P["max_shot_s"]),
            None if ok else "Add a cut, punch-in, title or effect hit inside that stretch, or shorten it.")
    if "median_shot_max_s" in P:
        ok = stats["median_shot_s"] <= P["median_shot_max_s"]
        add("pace", "PASS" if ok else "WARN", stats["median_shot_s"],
            "Median shot length %.2f s (limit %.1f s)." % (stats["median_shot_s"], P["median_shot_max_s"]),
            None if ok else "Tighten shots; the profile expects a new idea more often.")

    dark = feat["luma"] < 0.03
    runs, i = [], 0
    while i < n:
        if dark[i]:
            j = i
            while j < n and dark[j]:
                j += 1
            runs.append((i, j))
            i = j
        else:
            i += 1
    mid = [(a0, b0) for a0, b0 in runs if a0 > 0 and b0 < n and (b0 - a0) / fps > P.get("max_black_s", 0.25)]
    add("black_frames", "WARN" if mid else "PASS", [[round(a0 / fps, 2), round(b0 / fps, 2)] for a0, b0 in mid],
        ("Black stretch mid-video at %s s." % ", ".join("%.2f" % (a0 / fps) for a0, _ in mid)) if mid
        else "No unintended black stretches.",
        "Check for a missing clip or a gap in the timeline." if mid else None)
    if n and dark[0]:
        add("first_frame", "WARN", round(float(feat["luma"][0]), 3),
            "The first frame is black: weak thumbnail and a slow start.",
            "Open on picture, or set a cover frame when posting.")

    still = feat["d_pix"] < 0.0015
    best, i = (0, 0), 1
    while i < n:
        if still[i]:
            j = i
            while j < n and still[j]:
                j += 1
            if j - i > best[1] - best[0]:
                best = (i, j)
            i = j
        else:
            i += 1
    frozen = (best[1] - best[0]) / fps
    if "max_freeze_s" in P:
        ok = frozen <= P["max_freeze_s"]
        add("frozen_picture", "PASS" if ok else "WARN", round(frozen, 2),
            "Longest fully frozen picture: %.2f s%s (limit %.1f s)."
            % (frozen, " at %.2f s" % (best[0] / fps) if frozen else "", P["max_freeze_s"]),
            None if ok else "If the freeze is deliberate, add grain, drift or a slow push so it stays alive.")

    # ---- photosensitive flashing (WCAG 2.3.1)
    from . import flash
    fl = flash.analyze(path, v["fps_str"], fps, w, h)
    st_ = flash.verdict(fl)
    g_, r_ = fl["general"], fl["red"]
    kind = "red" if r_["worst_area"] > g_["worst_area"] else "general"
    wf = fl[kind]
    add("flashing", st_, fl,
        ("More than 3 %s flashes a second over %d%% of the frame at %.2f s (up to %.1f a second; spans %s). "
         "That can trigger seizures." % (kind, 100 * wf["worst_area"], wf["worst_at_s"], wf["max_flashes_per_s"],
                                        wf["spans_s"][:4])) if st_ != "PASS"
        else "No more than 3 flashes a second over any large area (worst %d%% of the frame)."
        % (100 * max(g_["worst_area"], r_["worst_area"])),
        "Slow the strobe or flash to 3 a second or fewer, shrink it to under a tenth of the frame, "
        "or cut its contrast (keep the swing under 10% luminance, or the darker state above 0.8)."
        if st_ != "PASS" else None)

    # ---- sound
    grid = sync = None
    onset_times = []
    max_onset = None
    if not a:
        add("audio", "FAIL" if P.get("require_audio", True) else "INFO", None, "No audio stream.",
            "Mux the mix into the export.")
    else:
        loud = media.loudness(path)
        stats["loudness"] = loud
        I, tp = loud["integrated_lufs"], loud["true_peak_db"]
        llo, lhi = P.get("lufs", [-70, 0])
        if I is None:
            add("loudness", "WARN", None, "Could not measure loudness (silent track?).", "Check the mix.")
        else:
            ok = llo <= I <= lhi
            add("loudness", "PASS" if ok else "WARN", I,
                "Integrated loudness %.1f LUFS (target %g to %g)." % (I, llo, lhi),
                None if ok else "Normalise the mix, e.g. ffmpeg loudnorm=I=%g:TP=%g."
                % ((llo + lhi) / 2.0, P.get("true_peak_max_db", -1.0)))
        if tp is not None:
            lim = P.get("true_peak_max_db", -1.0)
            st = "PASS" if tp <= lim else ("WARN" if tp <= lim + 0.5 else "FAIL")
            add("true_peak", st, tp, "True peak %.1f dBTP (limit %.1f)." % (tp, lim),
                None if st == "PASS" else "Lower the limiter ceiling; peaks this hot distort after platform encoding.")
        dynamics(loud, P, add)

        from . import mixcheck
        stems = os.path.splitext(path)[0] + "_stems"
        cues = evidence.get("sfx_cues") if evidence else None
        mix = mixcheck.measure(path, stems if os.path.isdir(stems) else None, cues)
        stats["mix"] = mix
        mixcheck.checks(mix, P, add)

        x = media.audio(path, SR)
        env, _ = audio.onset_env(x, SR)
        onset_times = audio.onsets(env, SR)
        if len(env) and np.max(env) > 0:
            max_onset = audio.env_time(int(np.argmax(env)), SR)
        grid = audio.tempo(env, SR, bpm_hint)
        levels = np.array(audio.level_curve(x, SR, 0.25))
        if len(levels) > 8:
            quiet = levels < -50
            gaps, i = [], 1
            while i < len(quiet) - 1:
                if quiet[i]:
                    j = i
                    while j < len(quiet) and quiet[j]:
                        j += 1
                    if j < len(quiet) and (j - i) * 0.25 >= P.get("max_silence_s", 1.0):
                        gaps.append([round(i * 0.25, 2), round(j * 0.25, 2)])
                    i = j
                else:
                    i += 1
            add("silence", "WARN" if gaps else "PASS", gaps,
                ("Silent gap(s) at %s s." % ", ".join(str(g[0]) for g in gaps)) if gaps else "No silent gaps.",
                "Fill the gap with room tone, a tail, or sound design unless the silence is the joke." if gaps else None)
        tail = x[-int(SR * 0.05):]
        if len(tail):
            tail_db = float(20 * np.log10(np.sqrt((tail ** 2).mean()) + 1e-9))
            ok = tail_db < P.get("max_tail_db", -30.0)
            add("ending", "PASS" if ok else "WARN", round(tail_db, 1),
                "Audio level in the last 50 ms: %.1f dBFS." % tail_db,
                None if ok else "The sound is cut off mid-note. Add a fade or let the tail ring out.")
        if abs(a["duration"] - v["duration"]) > 0.15:
            add("av_length", "WARN", round(a["duration"] - v["duration"], 2),
                "Audio and video lengths differ by %.2f s." % (a["duration"] - v["duration"]),
                "Trim or pad so both streams end together.")

        # ---- cut-to-beat sync
        cut_times = [h_["frame"] / fps for h_ in hits]
        trusted = grid is not None and (bpm_hint or grid["confidence"] >= P.get("min_tempo_confidence", 1.5))
        if grid:
            stats["tempo"] = {k: grid[k] for k in ("bpm", "beat_s", "first_beat_s", "confidence")}
        if "sync_lock_pass" in P:
            if not trusted:
                add("beat_sync", "INFO", None,
                    "No steady beat detected%s, so cut-to-beat sync was not scored."
                    % (" (confidence %.2f)" % grid["confidence"] if grid else ""),
                    "If the edit has a known tempo, re-run with --bpm.")
            else:
                sync = audio.sync(cut_times, grid, 2)
                if sync is None:
                    add("beat_sync", "INFO", None, "Too few cuts to score sync.")
                else:
                    stats["sync"] = sync
                    L = sync["lock"]
                    st = "PASS" if L >= P["sync_lock_pass"] else ("WARN" if L >= P["sync_lock_warn"] else "FAIL")
                    add("beat_sync", st, L,
                        "Cut-to-beat lock %.2f at %.1f BPM (1 = every cut on a half-beat; random cuts score about %.2f). "
                        "Typical miss %.0f ms; cuts sit %+.0f ms against the audio."
                        % (L, grid["bpm"], sync["chance_lock"], sync["median_error_ms"], sync["offset_ms"]),
                        None if st == "PASS" else
                        "Move cuts onto the half-beat grid (step %.0f ms, first beat %.3f s). A steady offset "
                        "means the whole audio track should slide by that amount."
                        % (sync["grid_step_ms"], grid["first_beat_s"]))

    # ---- shot grammar: size variety, jump cuts, pacing arc
    real = [s_ for s_ in shot_list if s_["duration_s"] >= 0.3]
    if len(real) >= 3 and sys.platform == "darwin":
        from . import look
        from .suggest import _signature
        mids_ = [(s_["start_frame"] + s_["end_frame"]) // 2 for s_ in real[:80]]
        g_ = media.grab(path, v["fps_str"], mids_, sheets.thumb_size(v, 240))
        keys_ = [m for m in mids_ if m in g_]
        res_ = look.run([g_[m] for m in keys_])
        scales = [look.shot_scale(r) for r in res_]
        stats["shot_scales"] = scales
        run_, best_, who_ = 1, 1, None
        for k in range(1, len(scales)):
            run_ = run_ + 1 if scales[k] and scales[k] == scales[k - 1] else 1
            if run_ > best_:
                best_, who_ = run_, scales[k]
        lim = P.get("max_same_scale_run", 4)
        known = [x for x in scales if x]
        if known:
            add("shot_variety", "PASS" if best_ <= lim else "WARN", best_,
                "Shot sizes: %s. Longest run of the same size: %d (%s)." % (
                    ", ".join("%s %d" % (k, known.count(k)) for k in ("wide", "medium", "close", "extreme_close")
                              if known.count(k)), best_, who_ or "-"),
                None if best_ <= lim else "Break the run with a different shot size (wide for context, close for "
                                          "emotion) so the eye gets a new view.")
        jumps = []
        for k in range(1, len(keys_)):
            a_, b_ = res_[k - 1], res_[k]
            if not (scales[k] and scales[k] == scales[k - 1]):
                continue
            pa, pb = look.attention_peak(a_), look.attention_peak(b_)
            ea, _ = _signature(g_[keys_[k - 1]])
            eb, _ = _signature(g_[keys_[k]])
            sim = float(np.dot(ea, eb) / len(ea))
            if pa and pb and np.hypot(pa[0] - pb[0], pa[1] - pb[1]) < 0.08 and sim > 0.55:
                jumps.append(round(real[k]["start_s"], 2))
        add("jump_cuts", "WARN" if jumps else "PASS", jumps,
            ("Possible jump cut(s) at %s s: same framing and size either side, so the cut reads as a skip."
             % ", ".join(str(j) for j in jumps[:8])) if jumps else "No accidental jump cuts found.",
            "If it isn't a deliberate jump-cut style, change size or angle, punch in 15-20%, or cover it with "
            "a cutaway." if jumps else None)
    if len(shot_list) >= 6:
        d_ = np.array([s_["duration_s"] for s_ in shot_list])
        thirds = [float(np.mean(x)) for x in np.array_split(d_, 3)]
        f = np.fft.rfft(d_ - d_.mean())
        pw = np.abs(f[1:]) ** 2
        fr = np.arange(1, len(pw) + 1)
        slope = float(np.polyfit(np.log(fr), np.log(pw + 1e-12), 1)[0]) if len(pw) >= 4 else None
        stats["pacing"] = {"mean_shot_s_by_third": [round(x, 2) for x in thirds], "spectral_slope": slope}
        trend = "builds (shots get shorter)" if thirds[2] < thirds[0] * 0.8 else \
            "slows down (shots get longer)" if thirds[2] > thirds[0] * 1.25 else "holds a steady pace"
        add("pacing_arc", "INFO", stats["pacing"],
            "Mean shot length by third: %.2f / %.2f / %.2f s, so the edit %s. Shot-length spectrum slope %s "
            "(about -1 is the '1/f' pattern films trend towards; it describes rhythm, it doesn't predict quality)."
            % (thirds[0], thirds[1], thirds[2], trend, "%.2f" % slope if slope is not None else "n/a"))

    # ---- hook
    if "hook_window_s" in P:
        win = P["hook_window_s"]
        ev = sum(1 for h_ in hits if h_["frame"] / fps <= win) + sum(1 for t in onset_times if t <= win)
        ok = ev >= P.get("hook_min_events", 2)
        add("hook", "PASS" if ok else "WARN", ev,
            "%d picture/sound events in the first %.1f s (want at least %d)."
            % (ev, win, P.get("hook_min_events", 2)),
            None if ok else "Open with the strongest moment, a sound hit, or a title in the first second.")

    # ---- text legibility and faces, from the renderer's sidecar (studio renders only)
    rc = evidence
    side = side_
    if evidence:
        weak = [t for t in rc.get("text_contrast", []) if t["verdict"] != "PASS"]
        worst = "FAIL" if any(t["verdict"] == "FAIL" for t in weak) else "WARN" if weak else "PASS"
        add("text_contrast", worst, [[t["shot"], t["layer"], t["low_contrast_outline"]] for t in weak],
            ("Text melts into the picture: " + "; ".join("'%s' in '%s' (%d%% of its outline under 2:1 contrast)"
             % (t["layer"], t["shot"], 100 * t["low_contrast_outline"]) for t in weak[:6])) if weak
            else "All %d measured text layers stand out from the picture." % len(rc.get("text_contrast", [])),
            "Add a dark outline (stroke ~0.03), a backing rect, a darker grade behind the text, or move it."
            if weak else None)
        faces = rc.get("text_over_faces", [])
        add("text_over_faces", "WARN" if faces else "PASS", faces,
            ("Text covers a face: " + "; ".join("'%s' in '%s' (%d%% of the face)" % (x["layer"], x["shot"],
             100 * x["face_covered"]) for x in faces[:6])) if faces else "No text covers a face.",
            'Move it, or use "at": "auto" to place it away from faces.' if faces else None)
        _reading_checks(rc, P, add, platform, w, h)
        cropped = rc.get("text_crop") or []
        if cropped:
            add("text_crop", "WARN", cropped, "%d text layer(s) leave the frame during motion." % len(cropped),
                "Review the listed frames and reduce the scale or travel.")
        _chain_check(rc, add)
        matte_rows = rc.get("matte_checks") or []
        if matte_rows:
            bad = [r for r in matte_rows if r["final"]["empty"]
                   or r["final"]["halo"] > 0.002 or r["final"]["blobs"] > 0.001]
            add("matte_quality", "WARN" if bad else "INFO", matte_rows,
                "%d sampled matte(s) have a remaining halo, stray blob or missing subject." % len(bad) if bad
                else "Mattes with detected halo or stray pixels were cleaned.",
                "Review these frames over a contrasting background or supply a corrected matte." if bad else None)
    else:
        add("text_checks", "INFO", None, "Not a studio render (no .studio.json), so text contrast and "
            "text-over-face weren't measured.")

    # ---- sheets for the agent's eyes
    made = []
    size = sheets.thumb_size(v, 216)
    picks = shot_list
    if len(picks) > 80:
        picks = [picks[int(k)] for k in np.linspace(0, len(picks) - 1, 80)]
    mids = [(s["start_frame"] + s["end_frame"]) // 2 for s in picks]
    k = min(18, max(6, n // max(1, int(fps))))
    spread = [int(x_) for x_ in np.linspace(0, n - 1, k + 2)[1:-1]]
    review = _review_points(n, fps, hits, shot_list, max_onset, rc)
    got = media.grab(path, v["fps_str"], mids + spread + [r["frame"] for r in review], size)
    review_dir = os.path.join(out_dir, "moments")
    os.makedirs(review_dir, exist_ok=True)
    for r in review:
        frame = r["frame"]
        if frame in got:
            r["still"] = os.path.join(review_dir, "%05d.jpg" % frame)
            Image.fromarray(got[frame]).save(r["still"], quality=92)
    tiles = [(got[m], "#%d %.2fs" % (s["index"], m / fps)) for s, m in zip(picks, mids) if m in got]
    p1 = sheets.write(tiles, os.path.join(out_dir, "shots.jpg"), cols=8)
    tiles = [(got[m], "%.2fs" % (m / fps)) for m in spread if m in got]
    p2 = sheets.write(tiles, os.path.join(out_dir, "safe_zones.jpg"), cols=6, safe=P.get("safe_zones"))
    made = [p for p in (p1, p2) if p]

    detail = {"stats": stats, "shots": shot_list, "review_moments": review,
              "cuts": [dict(h_, t_s=round(h_["frame"] / fps, 3)) for h_ in hits]}
    if caption_sidecar is not None:
        from . import caption_pixel_audit
        detail["caption_pixel_audit"] = caption_pixel_audit.response(path, caption_sidecar)
    rep = _finish(path, out_dir, profile, info, checks, detail, made)
    if rc.get("revision"):
        from .revisions import record_status
        record_status(rc["revision"], path, critic_report=os.path.abspath(os.path.join(out_dir, "report.json")),
                      critic_verdict=rep["verdict"])
    return rep


def _review_points(n, fps, cuts, shots, strongest_onset, rc):
    if not n:
        return []
    points = {}
    def add(frame, reason):
        frame = min(n - 1, max(0, int(frame)))
        points.setdefault(frame, []).append(reason)
    add(min(4, n - 1), "Opening image")
    add(n - 1 - min(4, n // 8), "Ending and final hold")
    if strongest_onset is not None:
        add(round(strongest_onset * fps), "Strongest measured audio transient")
    if shots and cuts:
        short = min(shots, key=lambda s: s["end_frame"] - s["start_frame"])
        add((short["start_frame"] + short["end_frame"]) // 2, "Shortest detected shot")
    planned = rc.get("shots", [])
    dense = max(planned, key=lambda s: s["words"], default=None)
    if dense and dense["words"]:
        add(dense["start"] + dense["frames"] // 2, "Densest scripted text")
    cutout = next((s for s in planned if s["cutout"]), None)
    if cutout:
        add(cutout["start"] + cutout["frames"] // 2, "Subject cutout and matte edge")
    for frac in (0.33, 0.67, 0.17, 0.83, 0.5):
        if len(points) < min(6, n):
            frame = round((n - 1) * frac)
            if frame not in points:
                add(frame, "Pacing and image continuity")
    return [{"frame": f, "time_s": round(f / fps, 3), "reason": ", ".join(reasons)}
            for f, reasons in sorted(points.items())]


def _reading_checks(rc, P, add, platform, w, h):
    """Reading time, text size and safe zones for every text layer the renderer measured."""
    per_word, min_s = P.get("read_s_per_word", 0.3), P.get("read_min_s", 1.0)
    min_px = P.get("text_min_px", 60)
    rows = [r for r in rc.get("text_reading", []) if r.get("read", True)]
    if not rows:
        return
    # Join matching text only where readable appearances touch the same cut.
    groups, ending = [], {}
    for r in rows:
        if r["type"] == "caption" or r.get("per_word_s") or 'word_intervals' in r:
            continue
        matches = ending.get((r["text"], r.get("cut_in")))
        if matches:
            g = matches.pop(0)
            g["readable_s"] += r["readable_s"]
            g["shots"].append(r["shot"])
        else:
            g = {"layer": r["layer"], "words": r["words"], "readable_s": r["readable_s"], "shots": [r["shot"]]}
            groups.append(g)
        if "cut_out" in r:
            ending.setdefault((r["text"], r["cut_out"]), []).append(g)
    short = []
    for g in groups:
        need = max(min_s, per_word * max(1, g["words"]))
        if g["readable_s"] + 1e-6 < need:
            short.append("'%s' in %s: readable %.2f s, needs %.2f s" % (g["layer"], "/".join(g["shots"]),
                                                                     g["readable_s"], need))
    word_groups, word_ends = [], {}
    word_spans=sorted(((interval,r['shot']) for r in rows for interval in r.get('word_intervals',[])),
                      key=lambda pair:(pair[0]['start_frame'],pair[0]['end_frame']))
    for interval,shot in word_spans:
        prior=word_ends.get((interval['text'],interval['start_frame']))
        if prior and prior['readable_end'] and interval.get('readable_start',False):
            group=prior;group['readable_s']+=interval.get('readable_s',0)
            if shot not in group['shots']:group['shots'].append(shot)
        else:
            group={'text':interval['text'],'readable_s':interval.get('readable_s',0),'shots':[shot]}
            word_groups.append(group)
        group['readable_end']=interval.get('readable_end',False)
        word_ends[(interval['text'],interval['end_frame'])]=group
    for group in word_groups:
        need=max(min_s,per_word*max(1,len(group['text'].split())))
        if group['readable_s']+1e-6 < need:
            short.append("word '%s' in '%s': readable %.2f s, needs %.2f s" %
                         (group['text'],'/'.join(group['shots']),group['readable_s'],need))
    for r in rows:
        if r.get("per_word_s") is not None and r["per_word_s"] < per_word:
            short.append("'%s' in '%s': %.2f s per word, needs %.2f s" % (r["layer"], r["shot"], r["per_word_s"],
                                                                         per_word))
        for ch in r.get("chunks") or []:
            if ch["s"] < per_word * ch["words"]:
                short.append("caption '%s' in '%s': %.2f s for %d word(s)" % (ch["text"], r["shot"], ch["s"],
                                                                             ch["words"]))
    add("reading_time", "WARN" if short else "PASS", short,
        ("Text gone before it can be read (counted only while it is visible and stands out): "
         + "; ".join(short[:6]) + ("; ..." if len(short) > 6 else "")) if short
        else "Every text layer stays readable for at least %.1f s, or %.1f s a word." % (min_s, per_word),
        "Hold it longer (more beats, or carry it across the cut), cut words, or mark decorative text "
        '"read": false.' if short else None)
    small = sorted({(r["layer"], r["shot"], r["font_px_1080"]) for r in rows if r["font_px_1080"] is not None and r["font_px_1080"] < min_px},
                   key=lambda t: t[2])
    add("text_size", "WARN" if small else "PASS", [list(t) for t in small],
        ("Text smaller than %d px at 1080 wide: " % min_px + "; ".join("'%s' in '%s' (%.0f px)" % t
                                                                      for t in small[:6])) if small
        else "All text is at least %d px at 1080 wide." % min_px,
        "Make it bigger, or mark it \"read\": false if nobody needs to read it." if small else None)
    safe = P.get("safe_zones")
    if safe and h > w:
        out = []
        def inside(b):
            return not (b[1] < safe["top"] - 0.005 or b[3] > 1 - safe["bottom"] + 0.005
                        or b[0] < safe["left"] - 0.005 or b[2] > 1 - safe["right"] + 0.005)
        for r in rows:
            boxes = r.get("boxes") or ([r["box"]] if r.get("box") else [])
            if not boxes:
                continue
            # Judge where text rests, not its entrance: flag it when most measured frames are in a zone.
            bad = sum(1 for b in boxes if not inside(b)) / float(len(boxes))
            if bad > 0.5:
                out.append("'%s' in '%s' (%d%% of its time)" % (r["layer"], r["shot"], 100 * bad))
        add("text_safe_zone", "WARN" if out else "PASS", out,
            ("Text runs under %s's buttons or captions: " % (platform or "the platform") + "; ".join(out[:6]))
            if out else "All measured text stays clear of %s's buttons and captions." % (platform or "the platform"),
            'Move it inward, or use "at": "auto".' if out else None)


def _chain_check(rc, add):
    """Planned match cuts: where the viewer looks across each cut, measured on the frames."""
    from .chain import missing_attention

    mc = []
    for row in rc.get("match_cuts") or []:
        missing = missing_attention(row)
        mc.append(dict(row, verdict="UNMEASURED", why=missing) if missing and row.get("verdict") == "PASS" else row)
    if not mc:
        return
    bad = [m for m in mc if m.get("verdict") != "PASS"]
    add("match_chain", "WARN" if bad else "PASS", mc,
        ("Match cuts to review: " + "; ".join("%s -> %s (%s)" % (m["from"], m["to"], m["why"]) for m in bad[:6]))
        if bad else "All %d planned match cuts hand the eye over where the plan says." % len(mc),
        "Inspect the match-cut sheet. If the eye jumps, reframe one side or mark the cut hard."
        if bad else None)


def _finish(path, out_dir, profile, info, checks, detail, made):
    checks.sort(key=lambda c: ORDER[c["status"]])
    worst = checks[0]["status"] if checks else "PASS"
    verdict = worst if worst in ("FAIL", "WARN") else "PASS"
    rep = {"schema": "studio.critic/1", "file": os.path.abspath(path), "profile": profile,
           "verdict": verdict, "checks": checks, "sheets": made, "probe": info,
           "not_measured": ["whether the idea is good, funny or clear",
                            "text legibility and overlap: look at safe_zones.jpg and shots.jpg",
                            "how the mix sounds: only levels and timing are measured"]}
    rep.update(detail)
    with open(os.path.join(out_dir, "report.json"), "w") as f:
        json.dump(rep, f, indent=1)
    lines = ["# Critic report: %s" % verdict, "", "`%s` against profile `%s`" % (os.path.basename(path), profile), ""]
    for c in checks:
        lines.append("- **%s** `%s`: %s%s" % (c["status"], c["id"], c["message"],
                                               " Fix: " + c["fix"] if c["fix"] else ""))
    st = detail.get("stats", {})
    if st:
        lines += ["", "Shots: %s, median %s s, longest %s s, %s cuts per 10 s."
                  % (st.get("shots"), st.get("median_shot_s"), st.get("longest_shot_s"), st.get("cuts_per_10s"))]
    if detail.get("review_moments"):
        lines += ["", "## Review moments", ""]
        for row in detail["review_moments"]:
            link = "[still](moments/%s)" % os.path.basename(row["still"]) if row.get("still") else ""
            lines.append("- %.3f s · %s %s" % (row["time_s"], row["reason"], link))
    if "caption_pixel_audit" in detail:
        audit = detail["caption_pixel_audit"]
        counts = ", ".join(f"{kind} {count}" for kind, count in sorted(audit.get("counts", {}).items()))
        lines += ["", "## Caption pixel audit (advisory)", "",
                  f"{audit['status']} · {counts or audit.get('reason', 'No sample counts')}."]
    lines += ["", "Now look at: " + ", ".join(os.path.basename(m) for m in made) if made else "",
              "", "Not measured: " + "; ".join(rep["not_measured"]) + "."]
    with open(os.path.join(out_dir, "report.md"), "w") as f:
        f.write("\n".join(lines) + "\n")
    return rep
