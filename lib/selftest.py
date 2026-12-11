"""Build videos with known cuts and a known beat, then check the tools recover them."""
import os
import subprocess
import tempfile
import wave
from unittest.mock import patch

import numpy as np

from . import scratch, audio, chain, critic, look, media, render, vision

FPS, W, H, SR = 24, 270, 480, 44100
BPM, SECONDS = 120.0, 10


def _make(path, cut_frames, seed):
    rng = np.random.RandomState(seed)
    n = FPS * SECONDS
    beat = 60.0 / BPM
    t = np.arange(SR * SECONDS) / float(SR)
    x = np.zeros(len(t), np.float32)
    for b in np.arange(0, SECONDS, beat):
        k = int(b * SR)
        m = min(len(x) - k, int(0.12 * SR))
        tt = np.arange(m) / float(SR)
        x[k:k + m] += (0.7 * np.sin(2 * np.pi * 90 * tt) * np.exp(-tt * 30)
                       + 0.25 * rng.uniform(-1, 1, m) * np.exp(-tt * 90)).astype(np.float32)
    x[-int(0.2 * SR):] *= np.linspace(1, 0, int(0.2 * SR))
    wav = path + ".wav"
    with wave.open(wav, "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(SR)
        wf.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
    p = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "%dx%d" % (W, H),
         "-r", str(FPS), "-i", "-", "-i", wav, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18",
         "-c:a", "aac", "-shortest", path], stdin=subprocess.PIPE)
    cuts = set(cut_frames)
    yy, xx = np.mgrid[0:H, 0:W]
    base = None
    for i in range(n):
        if i == 0 or i in cuts:
            c1, c2 = rng.randint(20, 235, 3), rng.randint(20, 235, 3)
            g = (yy / float(H))[..., None]
            base = (c1 * (1 - g) + c2 * g).astype(np.uint8)
        fr = base.copy()
        cx = int(W * (0.2 + 0.6 * (i % 48) / 48.0))
        fr[(yy - H // 2) ** 2 + (xx - cx) ** 2 < 30 ** 2] = 255 - base[0, 0]
        p.stdin.write(fr.tobytes())
    p.stdin.close()
    p.wait()
    os.remove(wav)


def _reading_verdict(tmp, gap):
    title = {"type": "text", "text": "HELLO", "size": 0.14, "color": "#ffffff"}
    shots = [{"name": "intro", "frames": 12, "layers": [title]},
             {"name": "outro", "frames": 12, "layers": [title]}]
    if gap:
        shots.insert(1, {"name": "gap", "frames": 12})
    edit = {"canvas": {"width": W, "height": H, "fps": FPS}, "_beat": None, "seed": 1, "shots": shots}
    result = render.run(edit, os.path.join(tmp, "reading"), stills=[k * 12 + 3 for k in range(len(shots))])
    checks = {}
    critic._reading_checks(result["checks"], {}, lambda key, status, *_: checks.update({key: status}), None, W, H)
    return checks["reading_time"]


def run():
    media.need("ffmpeg", "ffprobe")
    scratch.prune_stale()
    code=1
    with scratch.Scope() as scope:
        folder=scratch.TemporaryDirectory(prefix="studio-selftest-")
        print("SCRATCH active: "+folder.name,flush=True)
        previous=tempfile.tempdir
        tempfile.tempdir=folder.name  # contain renderer/tool intermediates as well
        try:
            code=_run(folder.name)
            # Group failures keep their own sibling evidence; do not retain
            # successful legacy/core media merely because another group failed.
            core_ok=False
            try:
                import json
                core_ok=json.loads((__import__('pathlib').Path(folder.name)/'selftest-summary.json').read_text())['core_ok']
            except (OSError,ValueError,KeyError):pass
            scope.mark(code==0 or core_ok)
        finally:tempfile.tempdir=previous
    if scope.errors:return 1
    if code==0:print("SCRATCH cleaned: "+folder.name)
    return code


def _run(tmp):
    per_beat = int(FPS * 60 / BPM)
    on = list(range(per_beat, FPS * SECONDS, per_beat))
    rng = np.random.RandomState(7)
    # off-beat cuts: 7-frame slots with jitter, so they cover every phase of the beat
    off = [6 + 7 * k + int(rng.randint(0, 4)) for k in range(32)]
    results, ok_all = [], True
    group_active=False;core_failed=False

    def check(name, ok, detail):
        nonlocal core_failed
        if not ok and not group_active:core_failed=True
        results.append("%s  %s  (%s)" % ("ok  " if ok else "FAIL", name, detail))
        return ok

    skipped = []
    def skip(name, reason):
        skipped.append(name)
        results.append("SKIP %s (%s)" % (name, reason))

    from . import oep_selftest, protocol_selftest, bench_selftest, round_e_selftest, round_f_selftest, round_g_selftest, disk_selftest, prune_selftest, prune_execution_selftest, scratch_selftest, j1_selftest, j4a_selftest, j2a_selftest, j2b1_selftest, j2b2_selftest, j2b3_selftest, j2b4_selftest, k2a_selftest, k2b_selftest, k2c_selftest, k2d_selftest, k5a_selftest, k5b1_selftest, k5b2a_selftest, k5b2b1_selftest, k5b2b2a_selftest, k5b2b2b1_selftest, l1_selftest, i0_selftest, c0_selftest, p1_selftest, i3_selftest, k6_selftest, verdict_selftest, sound_events_selftest, h2_selftest, scopes_selftest, busfx_selftest, colour_tags_selftest, h3_selftest, h4_selftest, i1_selftest, i2_selftest, j3a_selftest, j3b_selftest, j3c_selftest, j3d_selftest, text_validation_selftest, agent_surface_selftest
    def grouped(name,runner,*args):
        nonlocal group_active
        group_active=True
        try:return scratch.group(tmp,name,lambda directory:runner(directory,*args))
        finally:group_active=False
    ok_all &= grouped('oep_selftest',oep_selftest.run,check, skip)
    ok_all &= grouped('protocol_selftest',protocol_selftest.run,check)
    ok_all &= grouped('bench_selftest',bench_selftest.run,check)
    ok_all &= grouped('round_e_selftest',round_e_selftest.run,check)
    ok_all &= grouped('round_f_selftest',round_f_selftest.run,check, skip)
    ok_all &= grouped('round_g_selftest',round_g_selftest.run,check)
    ok_all &= grouped('disk_selftest',disk_selftest.run,check)
    ok_all &= grouped('prune_selftest',prune_selftest.run,check)
    ok_all &= grouped('prune_execution_selftest',prune_execution_selftest.run,check)
    ok_all &= grouped('scratch_selftest',scratch_selftest.run,check)
    ok_all &= grouped('j1_selftest',j1_selftest.run,check)
    ok_all &= grouped('j4a_selftest',j4a_selftest.run,check)
    ok_all &= grouped('j2a_selftest',j2a_selftest.run,check)
    from . import b1_selftest, b2_selftest, caption_pixel_audit_selftest, planar_track_selftest, sdr_transform_selftest
    ok_all &= grouped('b1_selftest',b1_selftest.run,check)
    ok_all &= grouped('b2_selftest',b2_selftest.run,check)
    ok_all &= grouped('planar_track_selftest',planar_track_selftest.run,check)
    ok_all &= grouped('sdr_transform_selftest',sdr_transform_selftest.run,check)
    ok_all &= grouped('caption_pixel_audit_selftest',caption_pixel_audit_selftest.run,check,skip)
    from . import bench_evidence_selftest, bench_horizon_selftest, motion_teardown_selftest, resolve_cut_handoff_selftest, speech_cleanup_audition_selftest
    ok_all &= grouped('speech_cleanup_audition_selftest',speech_cleanup_audition_selftest.run,check,skip)
    ok_all &= grouped('resolve_cut_handoff_selftest',resolve_cut_handoff_selftest.run,check)
    ok_all &= grouped('motion_teardown_selftest',motion_teardown_selftest.run,check)
    ok_all &= grouped('bench_evidence_selftest',bench_evidence_selftest.run,check)
    ok_all &= grouped('bench_horizon_selftest',bench_horizon_selftest.run,check)
    from . import multicam_selftest, observation_index_selftest, shorts_selftest, visual_gallery_selftest
    ok_all &= grouped('shorts_selftest',shorts_selftest.run,check)
    ok_all &= grouped('multicam_selftest',multicam_selftest.run,check)
    ok_all &= grouped('observation_index_selftest',observation_index_selftest.run,check)
    ok_all &= grouped('visual_gallery_selftest',visual_gallery_selftest.run,check)
    ok_all &= grouped('j2b1_selftest',j2b1_selftest.run,check)
    ok_all &= grouped('j2b2_selftest',j2b2_selftest.run,check)
    ok_all &= grouped('j2b3_selftest',j2b3_selftest.run,check)
    ok_all &= grouped('j2b4_selftest',j2b4_selftest.run,check)
    ok_all &= grouped('k2a_selftest',k2a_selftest.run,check)
    ok_all &= grouped('k2b_selftest',k2b_selftest.run,check)
    ok_all &= grouped('k2c_selftest',k2c_selftest.run,check)
    ok_all &= grouped('k2d_selftest',k2d_selftest.run,check)
    ok_all &= grouped('k5a_selftest',k5a_selftest.run,check)
    ok_all &= grouped('k5b1_selftest',k5b1_selftest.run,check)
    ok_all &= grouped('k5b2a_selftest',k5b2a_selftest.run,check)
    ok_all &= grouped('k5b2b1_selftest',k5b2b1_selftest.run,check)
    ok_all &= grouped('k5b2b2a_selftest',k5b2b2a_selftest.run,check)
    ok_all &= grouped('k5b2b2b1_selftest',k5b2b2b1_selftest.run,check)
    ok_all &= grouped('l1_selftest',l1_selftest.run,check,skip)
    ok_all &= grouped('i0_selftest',i0_selftest.run,check)
    ok_all &= grouped('c0_selftest',c0_selftest.run,check)
    from . import c1_selftest
    ok_all &= grouped('c1_selftest',c1_selftest.run,check)
    ok_all &= grouped('p1_selftest',p1_selftest.run,check,skip)
    ok_all &= grouped('i3_selftest',i3_selftest.run,check,skip)
    ok_all &= grouped('k6_selftest',k6_selftest.run,check,skip)
    ok_all &= grouped('verdict_selftest',verdict_selftest.run,check)
    ok_all &= grouped('sound_events_selftest',sound_events_selftest.run,check, skip)
    ok_all &= grouped('h2_selftest',h2_selftest.run,check, skip)
    ok_all &= grouped('h3_selftest',h3_selftest.run,check, skip)
    ok_all &= grouped('h4_selftest',h4_selftest.run,check, skip)
    ok_all &= grouped('i1_selftest',i1_selftest.run,check, skip)
    ok_all &= grouped('i2_selftest',i2_selftest.run,check)
    ok_all &= grouped('j3a_selftest',j3a_selftest.run,check)
    ok_all &= grouped('j3b_selftest',j3b_selftest.run,check)
    ok_all &= grouped('j3c_selftest',j3c_selftest.run,check)
    ok_all &= grouped('j3d_selftest',j3d_selftest.run,check)
    ok_all &= grouped('text_validation_selftest',text_validation_selftest.run,check)
    ok_all &= grouped('agent_surface_selftest',agent_surface_selftest.run,check)
    ok_all &= grouped('colour_tags_selftest',colour_tags_selftest.run,check)
    ok_all &= grouped('scopes_selftest',scopes_selftest.run,check)
    ok_all &= grouped('busfx_selftest',busfx_selftest.run,check)
    for label, cuts in (("on-beat", on), ("off-beat", off)):
        path = os.path.join(tmp, label + ".mp4")
        _make(path, cuts, 1)
        info = media.probe(path)
        feat = vision.analyze(path, info["video"]["fps_str"])
        found = [h["frame"] for h in vision.find_cuts(feat)]
        hit = len(set(found) & set(cuts))
        ok_all &= check("%s: cuts found on the exact frame" % label,
                        hit == len(cuts) and len(found) == len(cuts),
                        "%d of %d found, %d extra" % (hit, len(cuts), len(found) - hit))
        x = media.audio(path, 22050)
        env, _ = audio.onset_env(x, 22050)
        grid = audio.tempo(env, 22050)
        ok_all &= check("%s: tempo" % label, grid is not None and abs(grid["bpm"] - BPM) < 0.5,
                        "%.2f BPM, want %.0f" % (grid["bpm"] if grid else 0, BPM))
        beat = 60.0 / BPM
        ph = (grid["first_beat_s"] / beat + 0.5) % 1.0 - 0.5
        ok_all &= check("%s: beat phase" % label, abs(ph * beat) < 0.012,
                        "grid is %+.1f ms from the true beat" % (ph * beat * 1000))
        s = audio.sync([c / float(FPS) for c in found], grid, 2)
        if label == "on-beat":
            ok_all &= check("on-beat: sync lock is high", s["lock"] > 0.9,
                            "lock %.2f, offset %+.1f ms" % (s["lock"], s["offset_ms"]))
        else:
            ok_all &= check("off-beat: sync lock is low", s["lock"] < 0.35, "lock %.2f" % s["lock"])
        rep = critic.run(path, os.path.join(tmp, label), "neutral")
        ok_all &= check("%s: critic runs and writes sheets" % label,
                        len(rep["sheets"]) == 2 and all(os.path.exists(p) for p in rep["sheets"]),
                        "verdict %s" % rep["verdict"])
    # Photosensitive flashing: known strobes either side of WCAG's 3 flashes a second.
    from . import flash
    strobes = {"5 Hz full-frame strobe": ("geq=lum='if(lt(mod(N\\,5)\\,2.5)\\,235\\,16)':cb=128:cr=128", "FAIL"),
               "2 Hz full-frame strobe": ("geq=lum='if(lt(mod(N\\,12)\\,6)\\,235\\,16)':cb=128:cr=128", "PASS"),
               "8 Hz strobe on 3% of the frame":
                   ("drawbox=x=200:y=400:w=120:h=120:color=white:t=fill:enable='lt(mod(n\\,4)\\,2)'", "PASS"),
               "6 Hz saturated red flash":
                   ("drawbox=x=0:y=0:w=540:h=960:color=red:t=fill:enable='lt(mod(n\\,4)\\,2)'", "FAIL"),
               "5 Hz low-contrast flicker": ("geq=lum='if(lt(mod(N\\,5)\\,2.5)\\,150\\,135)':cb=128:cr=128", "PASS")}
    for k, (vf, want) in enumerate(strobes.items()):
        name, (filt, expect) = vf, want
        p = os.path.join(tmp, "flash%d.mp4" % k)
        base = "color=gray" if "drawbox=x=200" in filt else "color=black"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "%s:s=540x960:r=25:d=3,%s" % (base, filt),
                        "-pix_fmt", "yuv420p", p], check=True)
        i = media.probe(p)["video"]
        got = flash.verdict(flash.analyze(p, i["fps_str"], i["fps"], i["width"], i["height"]))
        ok_all &= check("flashing: %s" % name, got == expect, "%s, want %s" % (got, expect))
    # Match-cut plan: a graphic cut whose points and shapes don't match is flagged; a matching one isn't.
    good = {"shots": [{"name": "a", "hook": {"out": "BR", "glyph": "circle"}},
                      {"name": "b", "hook": {"in": "BR", "cut": "graphic", "glyph": "circle"}}]}
    bad = {"shots": [{"name": "a", "hook": {"out": "BR", "glyph": "rect"}},
                     {"name": "b", "hook": {"in": "TL", "cut": "graphic", "glyph": "circle"}}]}
    gw, bw = chain.plan_check(good)[1], chain.plan_check(bad)[1]
    ok_all &= check("match-cut plan: matching graphic cut passes, mismatched one is flagged",
                    not gw and len(bw) == 2, "%d / %d warnings" % (len(gw), len(bw)))
    measured, missing = np.zeros((16, 16)), np.zeros((16, 16))
    measured[11, 11] = 1
    frame = np.zeros((2, 2, 3), dtype=np.uint8)
    with patch.object(look, "run", return_value=[{"attention": measured}, {"attention": missing}]):
        row = chain.measure(good, {1: (frame, frame)})[0]
    ok_all &= check("match-cut measure: missing attention is unmeasured",
                    row["verdict"] == "UNMEASURED" and "incoming" in row["why"], row["why"])
    pos, _ = look.place((0.1, 0.1), [], prefer=[0.42, 0.65])
    ok_all &= check("auto placement: coordinate preference", np.allclose(pos, [0.42, 0.65], atol=0.01), str(pos))
    continuous, separated = _reading_verdict(tmp, False), _reading_verdict(tmp, True)
    ok_all &= check("reading time: join only titles that touch the cut",
                    continuous == "PASS" and separated == "WARN", "%s / %s" % (continuous, separated))
    from . import render_selftest, review_selftest, sound_selftest, wave_selftest, wave2_selftest, wave3_selftest, workflow_selftest
    ok_all &= grouped('render_selftest',render_selftest.run,check)
    ok_all &= grouped('wave_selftest',wave_selftest.run,check)
    ok_all &= grouped('wave2_selftest',wave2_selftest.run,check)
    ok_all &= grouped('wave3_selftest',wave3_selftest.run,check)
    ok_all &= grouped('sound_selftest',sound_selftest.run,check)
    def review_group(directory,check):
        try:return review_selftest.run(directory,check)
        except PermissionError as exc:
            import traceback
            if exc.errno == 1 and any(f.name == 'server_bind' and f.filename.endswith('socketserver.py') for f in traceback.extract_tb(exc.__traceback__)):
                skip('review server integration', 'sandbox denies loopback bind; remaining server checks not run')
                return True  # expected environmental skip; no failed evidence
            raise
    ok_all &= grouped('review_selftest',review_group,check)
    ok_all &= grouped('workflow_selftest',workflow_selftest.run,check)
    from . import agent_docs
    try:
        stale_docs = agent_docs.sync()
    except (OSError, ValueError) as exc:
        stale_docs = [str(exc)]
    ok_all &= check("agent docs: command, MCP tool, guide and count coverage", not stale_docs,
                    ", ".join(stale_docs) or "generated sections match live registries")

    import json
    from pathlib import Path
    from tools import check_public_tree
    gate = check_public_tree.check(Path(__file__).resolve().parents[1])
    ok_all &= check("public release tree: privacy and size gate", not gate["hits"],
                    f"{gate['checked']} files, {gate['hits']} hits" if not gate["hits"] else str(gate["findings"]))
    (Path(tmp)/"selftest-summary.json").write_text(json.dumps({"core_ok":not core_failed,"failed":[x for x in results if x.startswith("FAIL")]}))
    print("\n".join(results))
    print("selftest %s: %d checks, %d skipped integration group(s) (files in %s)" % ("passed with skips" if ok_all and skipped else "passed" if ok_all else "FAILED", len(results)-len(skipped), len(skipped), tmp))
    return 0 if ok_all else 1
