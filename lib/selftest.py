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


def run(part=None):
    """`part` (k, n) runs every n-th group from the k-th, so one long check can be split; the core checks run in every part."""
    media.need("ffmpeg", "ffprobe")
    scratch.prune_stale()
    code=1
    with scratch.Scope() as scope:
        folder=scratch.TemporaryDirectory(prefix="studio-selftest-")
        print("SCRATCH active: "+folder.name,flush=True)
        previous=tempfile.tempdir
        tempfile.tempdir=folder.name  # contain renderer/tool intermediates as well
        try:
            code=_run(folder.name, part) if part else _run(folder.name)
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


def _run(tmp, part=None):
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

    from .tests import test_oep_protocol, test_protocol, test_bench, test_render_cache, test_agent_boundaries, test_fake_agents, test_disk, test_prune, test_prune_execution, test_scratch, test_visual_operations, test_operation_conformance, test_plain_cuts, test_roll_edits, test_slide_edits, test_speed_edits, test_speed_curves, test_grade_lgg, test_tone_curves, test_hsl_qualifier, test_shot_match, test_tempo_clock, test_tempo_cuts, test_tempo_exposure, test_tempo_words, test_tempo_drums, test_tempo_pads, test_core_image_preview, test_talk_cleanup, test_otio_import, test_compound_benchmark, test_vt_readiness, test_translation_probe, test_verdict, test_sound_events, test_speech_routing, test_scopes, test_busfx, test_colour_tags, test_foreground_masks, test_visual_advisory, test_vt_flow, test_motion_exposure, test_sparse_curves, test_grade_keyframes, test_semantic_edits, test_dissolve_edits, test_text_validation, test_agent_surface, test_keep_scope, test_dynamics, test_retime_interchange
    count = 0
    def grouped(name,runner,*args):
        nonlocal group_active, count
        count += 1
        if part and count % part[1] != part[0] % part[1]:
            return True
        group_active=True;before=len(results)
        try:
            passed=scratch.group(tmp,name,lambda directory:runner(directory,*args))
            if not passed and not any(r.startswith("FAIL") for r in results[before:]):
                check(name,False,'the group failed without saying which check')
            return passed
        finally:group_active=False
    ok_all &= grouped('test_oep_protocol',test_oep_protocol.run,check, skip)
    ok_all &= grouped('test_protocol',test_protocol.run,check)
    ok_all &= grouped('test_bench',test_bench.run,check)
    ok_all &= grouped('test_render_cache',test_render_cache.run,check)
    ok_all &= grouped('test_agent_boundaries',test_agent_boundaries.run,check, skip)
    ok_all &= grouped('test_fake_agents',test_fake_agents.run,check)
    ok_all &= grouped('test_disk',test_disk.run,check)
    ok_all &= grouped('test_prune',test_prune.run,check)
    ok_all &= grouped('test_prune_execution',test_prune_execution.run,check)
    ok_all &= grouped('test_scratch',test_scratch.run,check)
    ok_all &= grouped('test_visual_operations',test_visual_operations.run,check)
    ok_all &= grouped('test_operation_conformance',test_operation_conformance.run,check)
    ok_all &= grouped('test_plain_cuts',test_plain_cuts.run,check)
    from .tests import test_audio_clip_edits, test_picture_tracks, test_caption_pixel_audit, test_planar_track, test_sdr_transform
    ok_all &= grouped('test_audio_clip_edits',test_audio_clip_edits.run,check)
    ok_all &= grouped('test_picture_tracks',test_picture_tracks.run,check)
    ok_all &= grouped('test_planar_track',test_planar_track.run,check)
    ok_all &= grouped('test_sdr_transform',test_sdr_transform.run,check)
    ok_all &= grouped('test_caption_pixel_audit',test_caption_pixel_audit.run,check,skip)
    from .tests import test_bench_evidence, test_bench_horizon, test_motion_teardown, test_resolve_cut_handoff, test_speech_cleanup_audition
    ok_all &= grouped('test_speech_cleanup_audition',test_speech_cleanup_audition.run,check,skip)
    ok_all &= grouped('test_resolve_cut_handoff',test_resolve_cut_handoff.run,check)
    ok_all &= grouped('test_motion_teardown',test_motion_teardown.run,check)
    ok_all &= grouped('test_bench_evidence',test_bench_evidence.run,check)
    ok_all &= grouped('test_bench_horizon',test_bench_horizon.run,check)
    from .tests import test_multicam, test_observation_index, test_shorts, test_visual_gallery
    ok_all &= grouped('test_shorts',test_shorts.run,check)
    ok_all &= grouped('test_multicam',test_multicam.run,check)
    ok_all &= grouped('test_observation_index',test_observation_index.run,check)
    ok_all &= grouped('test_visual_gallery',test_visual_gallery.run,check)
    ok_all &= grouped('test_roll_edits',test_roll_edits.run,check)
    ok_all &= grouped('test_slide_edits',test_slide_edits.run,check)
    ok_all &= grouped('test_speed_edits',test_speed_edits.run,check)
    ok_all &= grouped('test_speed_curves',test_speed_curves.run,check)
    ok_all &= grouped('test_grade_lgg',test_grade_lgg.run,check)
    ok_all &= grouped('test_tone_curves',test_tone_curves.run,check)
    ok_all &= grouped('test_hsl_qualifier',test_hsl_qualifier.run,check)
    ok_all &= grouped('test_shot_match',test_shot_match.run,check)
    ok_all &= grouped('test_tempo_clock',test_tempo_clock.run,check)
    ok_all &= grouped('test_tempo_cuts',test_tempo_cuts.run,check)
    ok_all &= grouped('test_tempo_exposure',test_tempo_exposure.run,check)
    ok_all &= grouped('test_tempo_words',test_tempo_words.run,check)
    ok_all &= grouped('test_tempo_drums',test_tempo_drums.run,check)
    ok_all &= grouped('test_tempo_pads',test_tempo_pads.run,check)
    ok_all &= grouped('test_core_image_preview',test_core_image_preview.run,check,skip)
    ok_all &= grouped('test_talk_cleanup',test_talk_cleanup.run,check)
    ok_all &= grouped('test_otio_import',test_otio_import.run,check)
    from .tests import test_otio_dissolve
    ok_all &= grouped('test_otio_dissolve',test_otio_dissolve.run,check)
    ok_all &= grouped('test_compound_benchmark',test_compound_benchmark.run,check,skip)
    ok_all &= grouped('test_vt_readiness',test_vt_readiness.run,check,skip)
    ok_all &= grouped('test_translation_probe',test_translation_probe.run,check,skip)
    ok_all &= grouped('test_verdict',test_verdict.run,check)
    ok_all &= grouped('test_sound_events',test_sound_events.run,check, skip)
    ok_all &= grouped('test_speech_routing',test_speech_routing.run,check, skip)
    ok_all &= grouped('test_foreground_masks',test_foreground_masks.run,check, skip)
    ok_all &= grouped('test_visual_advisory',test_visual_advisory.run,check, skip)
    ok_all &= grouped('test_vt_flow',test_vt_flow.run,check, skip)
    ok_all &= grouped('test_motion_exposure',test_motion_exposure.run,check)
    ok_all &= grouped('test_sparse_curves',test_sparse_curves.run,check)
    ok_all &= grouped('test_grade_keyframes',test_grade_keyframes.run,check)
    ok_all &= grouped('test_semantic_edits',test_semantic_edits.run,check)
    ok_all &= grouped('test_dissolve_edits',test_dissolve_edits.run,check)
    ok_all &= grouped('test_text_validation',test_text_validation.run,check)
    ok_all &= grouped('test_agent_surface',test_agent_surface.run,check)
    ok_all &= grouped('test_keep_scope',test_keep_scope.run,check)
    ok_all &= grouped('test_dynamics',test_dynamics.run,check)
    ok_all &= grouped('test_retime_interchange',test_retime_interchange.run,check)
    ok_all &= grouped('test_colour_tags',test_colour_tags.run,check)
    ok_all &= grouped('test_scopes',test_scopes.run,check)
    ok_all &= grouped('test_busfx',test_busfx.run,check)
    from .tests import test_gfx_hyperframes
    from .tests import test_shorts_scored
    ok_all &= grouped('test_shorts_scored',test_shorts_scored.run,check)
    ok_all &= grouped('test_gfx_hyperframes',test_gfx_hyperframes.run,check)
    from .tests import test_arrange, test_conform, test_desk, test_follow, test_motion_design, test_reference, test_talk_edit, test_upscale, test_page_tools, test_footage_fixes, test_plain_steps
    ok_all &= grouped('test_page_tools',test_page_tools.run,check)
    ok_all &= grouped('test_footage_fixes',test_footage_fixes.run,check)
    ok_all &= grouped('test_plain_steps',test_plain_steps.run,check)
    ok_all &= grouped('test_arrange',test_arrange.run,check)
    ok_all &= grouped('test_conform',test_conform.run,check)
    ok_all &= grouped('test_desk',test_desk.run,check)
    ok_all &= grouped('test_follow',test_follow.run,check)
    ok_all &= grouped('test_motion_design',test_motion_design.run,check)
    ok_all &= grouped('test_reference',test_reference.run,check)
    ok_all &= grouped('test_talk_edit',test_talk_edit.run,check)
    ok_all &= grouped('test_upscale',test_upscale.run,check)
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
    from .tests import test_render, test_review, test_sound, test_move_canon_1, test_move_canon_2, test_move_canon_3, test_workflow
    ok_all &= grouped('test_render',test_render.run,check)
    ok_all &= grouped('test_move_canon_1',test_move_canon_1.run,check)
    ok_all &= grouped('test_move_canon_2',test_move_canon_2.run,check)
    ok_all &= grouped('test_move_canon_3',test_move_canon_3.run,check)
    ok_all &= grouped('test_sound',test_sound.run,check)
    def review_group(directory,check):
        try:return test_review.run(directory,check)
        except PermissionError as exc:
            import traceback
            if exc.errno == 1 and any(f.name == 'server_bind' and f.filename.endswith('socketserver.py') for f in traceback.extract_tb(exc.__traceback__)):
                skip('review server integration', 'sandbox denies loopback bind; remaining server checks not run')
                return True  # expected environmental skip; no failed evidence
            raise
    ok_all &= grouped('test_review',review_group,check)
    ok_all &= grouped('test_workflow',test_workflow.run,check)
    from . import agent_docs
    try:
        stale_docs = agent_docs.sync()
    except (OSError, ValueError) as exc:
        stale_docs = [str(exc)]
    ok_all &= check("agent docs: command, MCP tool, guide and count coverage", not stale_docs,
                    ", ".join(stale_docs) or "generated sections match live registries")

    from pathlib import Path
    from tools import check_public_tree
    gate = check_public_tree.check(Path(__file__).resolve().parents[1])
    ok_all &= check("public release tree: privacy and size gate", not gate["hits"],
                    f"{gate['checked']} files, {gate['hits']} hits" if not gate["hits"] else str(gate["findings"]))
    import json
    (Path(tmp)/"selftest-summary.json").write_text(json.dumps({"core_ok":not core_failed,"failed":[x for x in results if x.startswith("FAIL")]}))
    print("\n".join(results))
    if part:
        print("part %d of %d: the other groups were not run" % part)
    print("selftest %s: %d checks, %d skipped integration group(s) (files in %s)" % ("passed with skips" if ok_all and skipped else "passed" if ok_all else "FAILED", len(results)-len(skipped), len(skipped), tmp))
    return 0 if ok_all else 1
