"""Render an edit.json to video, frame by frame, with a synthesised and mixed soundtrack."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

import numpy as np
from PIL import Image, ImageOps

from . import tiles, keyer, activity, conform, follow, nested, tracking, motion, clones, footage, fx, layerfx, layers, legibility, matte, media, reactive, sound
from .ease import Ctx, val
from .proxy import picture_sources


def _decode(path, s, W, H, fps, start=0, beat=None, audio=None, seed=0, evidence=None, exposure_evidence=None):
    if 'motion_exposure' in s:
        from . import motion_exposure
        cached,metadata=motion_exposure.prepare(path,s,W,H,fps)
        if exposure_evidence is not None:exposure_evidence.append(dict(metadata,shot=s.get('name'),shot_id=s.get('id')))
        yield from motion_exposure.frames(cached,W,H,s['frames'])
        return
    if s.get('flow_backend')=='vt':
        from . import vt_flow
        cached,metadata=vt_flow.prepare(path,s,W,H,fps)
        if evidence is not None:evidence.append(dict(metadata,shot=s.get("name"),shot_id=s.get("id")))
        yield from _decode_linear(cached,dict(s,in_s=0,speed=1,interpolation='nearest'),W,H,fps)
        return
    if s.get("interpolation")=="flow" and isinstance(s.get("speed"),dict):
        positions=[];position=0.;nominal=s.get("_nominal_frames",s["frames"])
        for i in range(s["frames"]):
            positions.append(round(position*4))
            position+=val(s["speed"],Ctx(i,nominal,start+i,fps,beat,W,H,seed,audio))
        raw=_decode_linear(path,dict(s,frames=max(positions)+1,speed=1),W,H,fps*4)
        try:yield from footage.select(raw,positions,(H,W,3))
        finally:raw.close()
        return
    grouped = footage.groups(s,fps,start,beat,audio,seed)
    if grouped:
        # Average several source samples into one output frame (motion blur, ghosted trails).
        flat = [i for g in grouped for i in g]
        samples = _decode(path, dict({k:v for k,v in s.items() if k!="step"}, frames=len(flat), _source_frames=flat), W, H, fps, start, beat, audio, seed)
        try:
            for g in grouped:
                acc = np.zeros((H, W, 3), np.float32)
                for _ in g:
                    acc += next(samples)
                yield np.clip(np.round(acc / len(g)), 0, 255).astype(np.uint8)
        finally:
            samples.close()
        return
    if footage.is_sequence(path):
        previous, frame = None, None
        for index in footage.sequence_numbers(path, s, fps, start, beat, audio, seed):
            if index != previous:
                frame = footage.photo(path % index, W, H, s.get("focus", [0.5, 0.5]))
                previous = index
            yield frame
        return
    if footage.is_photo(path):
        frame = footage.photo(path, W, H, s.get("focus", [0.5, 0.5]))
        for _ in range(s["frames"]):
            yield frame
        return
    positions = footage.selection(s, fps, start, beat, audio, seed)
    if positions is None:
        yield from _decode_linear(path, s, W, H, fps)
        return
    linear = dict(s, frames=max(positions) + 1, speed=1.0, hold=False, interpolation="nearest")
    decoded = _decode_linear(path, linear, W, H, fps)
    try:
        yield from footage.select(decoded, positions, (H, W, 3))
    finally:
        decoded.close()


def _read_ahead(pipe, size, n, depth=3):
    """Yield up to n frames of `size` bytes from a decoder pipe, read on a thread.

    An OS pipe holds 64 KB, so without this ffmpeg stops after each frame until the renderer
    asks for the next one, and decoding never overlaps the effects. A few frames of read-ahead
    (bounded, to keep memory small) let both run at once."""
    import queue
    import threading
    q = queue.Queue(depth)
    stop = threading.Event()

    def pump():
        try:
            for _ in range(n):
                buf = pipe.read(size)
                if len(buf) < size or stop.is_set():
                    break
                while not stop.is_set():
                    try:
                        q.put(buf, timeout=0.1)
                        break
                    except queue.Full:
                        continue
        except (ValueError, OSError):
            pass
        finally:
            while not stop.is_set():
                try:
                    q.put(None, timeout=0.1)
                    break
                except queue.Full:
                    continue

    t = threading.Thread(target=pump, daemon=True)
    t.start()
    try:
        while True:
            buf = q.get()
            if buf is None:
                return
            yield buf
    finally:
        stop.set()
        t.join(timeout=5)


def _decode_linear(path, s, W, H, fps):
    """Yield exactly s['frames'] RGB frames of the source, cropped to fill the canvas."""
    n = s["frames"]
    focus = s.get("focus", [0.5, 0.5])
    vf = conform.filters(path, s.get("repair"))
    blend = s.get("interpolation") == "blend"
    flow = s.get("interpolation") == "flow"
    if s.get("speed", 1.0) != 1.0:
        if blend or flow:
            vf.append("settb=AVTB")
        vf.append("setpts=PTS/%g" % s["speed"])
    if not (blend or flow):
        vf.append("fps=%g" % fps)
    keys = (s.get("follow") or {}).get("keys")
    DW, DH = follow.cover(path, W, H, s.get("repair")) if keys else (W, H)
    crop = "crop=%d:%d:(iw-ow)*%g:(ih-oh)*%g%s" % (W, H, focus[0], focus[1], ":exact=1" if W % 2 or H % 2 else "")
    vf += conform.resize(path, "scale=%d:%d:flags=bicubic" % (DW, DH)) if keys else conform.resize(
        path, "scale=%d:%d:force_original_aspect_ratio=increase:flags=bicubic" % (W, H), crop)
    vf += conform.finish(s.get("repair"))
    if blend:
        # Interpolate after downscaling. Keep scene-change detection enabled so
        # adjacent frames around a hard source cut aren't intentionally mixed.
        vf.append("framerate=fps=%g" % fps)
    if flow:
        vf.append("minterpolate=fps=%g:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1:scd=fdiff:scd_threshold=5"%fps)
    cmd = ["ffmpeg", "-v", "error", "-nostdin"] + media.HW + ["-ss", "%g" % s.get("in_s", 0.0), "-i", path, "-an", "-sn",
           "-vf", ",".join(vf), "-frames:v", "1" if s.get("hold") else str(n),
           "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    flow_errors=tempfile.TemporaryFile() if flow else None
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=flow_errors if flow else subprocess.DEVNULL)
    size, last, got = DW * DH * 3, None, 0
    cancelled=False
    frames = _read_ahead(p.stdout, size, n)
    try:
        for buf in frames:
            last = np.frombuffer(buf, np.uint8).reshape(DH, DW, 3)
            if keys:
                last = follow.crop(last, keys, s.get("in_s", 0.) + got * s.get("speed", 1.) / fps, W, H)
            got += 1
            yield last
    except GeneratorExit:
        cancelled=True
        raise
    finally:
        frames.close()
        p.stdout.close()
        p.wait()
        if flow_errors is not None:
            flow_errors.seek(0);message=flow_errors.read().decode(errors="replace")[-1000:];flow_errors.close()
            if not cancelled and (p.returncode or got==0):raise ValueError("flow decode failed: "+(message or "no progressive frames decoded"))
    if last is None:
        last = np.zeros((H, W, 3), np.uint8)
    for _ in range(n - got):
        yield last


def _background(s, W, H, fps=25, g0=0, seed=1):
    bg = s.get("background", {})
    if bg.get("source"):
        source=s["_background_sources"][bg["source"]]
        state={}
        for i,raw in enumerate(_decode(source,dict(frames=s["frames"],in_s=bg.get("in_s",0),focus=bg.get("focus",[.5,.5])),W,H,fps,g0,None,None,seed)):
            c=Ctx(i,s["frames"],g0+i,fps,s.get("_background_beat"),W,H,seed,s.get("_background_audio"))
            cfg=dict(bg.get("transform") or {},type="transform")
            effects=bg.get("fx",[])+([cfg] if bg.get("transform") else [])
            yield fx.to_u8(fx.apply(effects,raw.astype(np.float32)/255,c,state)) if effects else raw
        return
    from . import procedural
    if any(k in bg for k in procedural.KINDS):
        for i in range(s["frames"]):
            yield fx.to_u8(procedural.frame(bg, W, H, (g0 + i) / float(fps), seed))
        return
    if "gradient" in bg:
        a, b = fx.color(bg["gradient"][0]), fx.color(bg["gradient"][1])
        t = np.linspace(0, 1, H, dtype=np.float32)[:, None, None]
        img = np.broadcast_to(a * (1 - t) + b * t, (H, W, 3))
    else:
        img = np.broadcast_to(fx.color(bg.get("color", "#000000")), (H, W, 3))
    img = fx.to_u8(np.array(img))
    for _ in range(s["frames"]):
        yield img


def _footage(s, E, W, H, g0):
    """Footage frames with shot.fx applied, as float arrays, with their contexts."""
    fps = E["canvas"]["fps"]
    if 'tempo_map' in E:
        from .tempo import TempoMap
        tempo_clock = TempoMap(E['tempo_map'])
    else:
        tempo_clock = None
    first = 0
    if s.get("_window"):        # the live preview asks for part of a long, simple shot
        first, end = s["_window"]
        s = dict(s, in_s=s.get("in_s", 0.) + first * s.get("speed", 1.) / fps, _whole=s["frames"], frames=end - first)
    src = _decode(picture_sources(E)[s["source"]], s, W, H, fps, g0, E["_beat"], E.get("_audio_features"), E["seed"], evidence=E.get("_vt_flow_evidence"),exposure_evidence=E.get("_motion_exposure_evidence")) if "source" in s else _background(s, W, H, fps, g0, E["seed"])
    st = {}
    for i, fr in enumerate(src, first):
        c = Ctx(i, s.get("_whole", s["frames"]), g0 + i, fps, E["_beat"], W, H, E["seed"], E.get("_audio_features"), tempo_clock)
        fr = footage.layout(fr, s.get("flip"), s.get("mirror"))
        if s.get("_stabilization"):
            analysis=s["_stabilization"]
            fr=np.uint8(np.clip(np.round(motion.steady(fr,analysis,i)),0,255))
        if E.get("_ci_session") is not None:
            yield c, E["_ci_session"].apply(s.get("fx",[]),fr.astype(np.float32)/255.0,c,st)
        elif E.get("_graph_enabled"):
            from . import graph
            yield c, graph.apply(s.get("fx"),fr.astype(np.float32)/255.0,c,st)
        else:
            yield c, fx.apply(s.get("fx"), tiles.to_float(fr), c, st)


def _mattes(s, E, W, H, g0, tmp):
    from . import matte_cache
    if matte.any_subject(s):
        from . import native
        if s['frames']>300 or (W//2)*(H//2)>2_073_600:raise matte.MatteError('Generated foreground profile: <=300 frames / <=2,073,600 mask-input pixels; split/reduce or supply masks')
        space=os.statvfs(tmp)
        if space.f_bavail*(space.f_frsize or space.f_bsize)<100_000_000+s['frames']*(W//2)*(H//2)*2:raise matte.MatteError('Insufficient foreground mask/JPEG scratch reserve')
        tool=str(native.build('foreground')[0])
    else:tool = media.seg_exe()
    return matte_cache.cached(s,E,W,H,g0,tmp,tool,lambda: _mattes_legacy(s,E,W,H,g0,tmp,tool))


def _mattes_legacy(s, E, W, H, g0, tmp, tool=None):
    """Person mattes for every frame of the shot (Apple Vision), as a folder of PNGs."""
    src_dir, out_dir = os.path.join(tmp, "in"), os.path.join(tmp, "matte")
    for d in (src_dir, out_dir):
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d)
    names = []
    for c, x in _footage(s, E, W, H, g0):
        p = os.path.join(src_dir, "%05d.jpg" % c.i)
        Image.fromarray(fx.to_u8(x)).resize((W // 2, H // 2), Image.BILINEAR).save(p, quality=92)
        names.append(p)
    # Vision is deterministic for the same input, so cache mattes by the exact frames sent to it:
    # a re-render or a preview of an unchanged shot skips segmentation entirely.
    import hashlib
    tool = tool or media.seg_exe()
    from . import fsutil
    tool_identity = fsutil.sha256_file(tool)
    digest = hashlib.sha1(("%s|%d" % (tool, os.path.getmtime(tool))).encode())
    if matte.any_subject(s):
        import platform
        digest.update(json.dumps({'profile':matte.profile(s),'helper':tool_identity,'runtime':platform.platform()},sort_keys=True).encode())
    for p in names:
        with open(p, "rb") as f:
            digest.update(f.read())
    cache = os.path.join(E.get("_edit_dir") or tmp, ".studio-cache", "matte_" + digest.hexdigest()[:20])
    wanted = [os.path.basename(p).replace(".jpg", ".png") for p in names]
    from . import fsutil
    os.makedirs(os.path.dirname(cache), exist_ok=True)
    with open(cache + ".lock", "a") as lock:
        fsutil.lock(lock)
        hit = False
        if os.path.isdir(cache):
            try:
                matte.validate(cache, wanted, (W // 2, H // 2))
                provenance = Path(cache) / "tool.sha256"
                if provenance.exists() and provenance.read_text().strip() != tool_identity:
                    raise matte.MatteError("cached helper identity changed")
                if matte.any_subject(s) and not (Path(cache)/'foreground.json').is_file():raise matte.MatteError('foreground provenance missing')
                # Initial legacy import preserves the old path/mtime trust boundary;
                # bind it once so subsequent preserved-stat helper edits cannot reuse it.
                if not provenance.exists():fsutil.atomic_write(provenance,(tool_identity+"\n").encode())
                hit = True
            except (matte.MatteError,UnicodeError):
                shutil.rmtree(cache)
        if hit:
            for name in wanted:
                shutil.copyfile(os.path.join(cache, name), os.path.join(out_dir, name))
            if matte.any_subject(s):shutil.copyfile(Path(cache)/'foreground.json',Path(out_dir)/'foreground.json')
            return _steadied(s, names, out_dir)
        if matte.any_subject(s):matte.generate_foreground(tool, out_dir, names, (W // 2, H // 2))
        else:matte.generate(tool, out_dir, names, (W // 2, H // 2))
        if E.get("_edit_dir"):
            with tempfile.TemporaryDirectory(prefix=".matte-publish-", dir=os.path.dirname(cache)) as stage:
                part = os.path.join(stage, "complete")
                shutil.copytree(out_dir, part)
                fsutil.atomic_write(Path(part)/"tool.sha256",(tool_identity+"\n").encode())
                os.replace(part, cache)
    return _steadied(s, names, out_dir)


def _steadied(s, names, folder):
    """`"matte": {"steady": true}`. The cache above keeps what the segmenter said; this runs on the copy."""
    if not matte.any_subject(s) and (s.get("matte") or {}).get("steady"):
        matte.steady(names, folder)
    return folder



TEXT_TYPES = ("text", "type3d", "kinetic_text", "caption", "counter", "handwrite", "group")


def _needs_look(L):
    at = L.get("at")
    return at == "auto" or (isinstance(at, dict) and "follow" in at)


def prepare(s, E, W, H, g0, report=None):
    """Resolve "at": "auto" and "at": {"follow": joint} using Apple Vision on the shot.

    Returns a copy of the shot with concrete positions (per-frame tracks for follow).
    """
    import copy
    from . import look
    from .spec import profile_for
    todo = [L for L in s.get("layers", []) if _needs_look(L)]
    colour = [L for L in s.get("layers", []) if L.get("color") == "auto"]
    if not todo and not colour:
        return s
    s = copy.deepcopy(s)
    todo = [L for L in s["layers"] if _needs_look(L)]
    colour = [L for L in s["layers"] if L.get("color") == "auto"]
    n = s["frames"]
    follow = any(isinstance(L["at"], dict) for L in todo)
    want = set(range(n)) if follow else {0, 2, n // 4, n // 2, 3 * n // 4, n - 1}
    results, mid = {}, None
    frames = [(c.i, x) for c, x in _footage(s, E, W, H, g0) if c.i in want or c.i == n // 2]
    mid = dict(frames).get(n // 2)
    if todo and "source" in s:
        got = look.run([fx.to_u8(x) for i, x in frames if i in want])
        results = {i: r for (i, _), r in zip([f for f in frames if f[0] in want], got)}
    safe = profile_for(E).get("safe_zones")
    for L in todo:
        if L["at"] == "auto":
            b = layers.bounds(dict(L, at=[0.5, 0.5]), W, H) or (0.4, 0.45, 0.6, 0.55)
            sample = [results[i] for i in sorted(results)]
            pos, cost = look.place((b[2] - b[0], b[3] - b[1]), sample, safe, L.get("prefer"))
            L["at"] = pos
            if report is not None:
                report.append({"shot": s["name"], "layer": (L.get("text") or L["type"])[:30],
                               "placed_at": pos, "cost": cost})
        else:
            spec_ = L["at"]
            tr = look.track([results.get(i, {"faces": [], "people": [], "attention": np.zeros((16, 16))})
                             for i in range(n)], spec_["follow"], int(spec_.get("smooth", 3)))
            off = spec_.get("offset", [0.0, 0.0])
            if tr is None:
                L["at"] = spec_.get("fallback", [0.5, 0.5])
                if report is not None:
                    report.append({"shot": s["name"], "layer": L["type"], "follow": spec_["follow"],
                                   "found": False})
            else:
                L["_track"] = [[p[0] + off[0], p[1] + off[1]] for p in tr]
                L["at"] = L["_track"][0]
                if report is not None:
                    report.append({"shot": s["name"], "layer": L["type"], "follow": spec_["follow"],
                                   "found": True, "start": [round(v, 3) for v in L["_track"][0]]})
    if colour and mid is not None:
        from . import palette
        px = mid[::8, ::8].reshape(-1, 3)
        for L in colour:
            b = layers.bounds(dict(L, color="#ffffff"), W, H) if not isinstance(L.get("at"), dict) else None
            if b:
                x0, y0, x1, y1 = [max(0.0, min(1.0, v)) for v in b]
                region = mid[int(y0 * H):max(int(y0 * H) + 1, int(y1 * H)), int(x0 * W):max(int(x0 * W) + 1, int(x1 * W))]
            else:
                region = mid
            bg = np.median(region.reshape(-1, 3), axis=0)
            hexc, ratio, kind = palette.text_color(bg, px)
            L["color"] = hexc
            if report is not None:
                report.append({"shot": s["name"], "layer": (L.get("text") or L["type"])[:30], "color": hexc,
                               "contrast": ratio, "kind": kind})
    return s


def _panel_frames(L, E, n, W, H, start):
    x0, y0, x1, y1 = footage.panel_box(L["box"], W, H)
    if x1 <= x0 or y1 <= y0:
        return
    count = min(n, L.get("end", n)) - L.get("start", 0)
    if count <= 0:
        return
    st, fps = {}, E["canvas"]["fps"]
    shot = dict(L, frames=count)
    for i, raw in enumerate(_decode(picture_sources(E)[L["source"]], shot, x1 - x0, y1 - y0, fps, start, E["_beat"], E.get("_audio_features"), E["seed"])):
        ctx = Ctx(i, count, start + i, fps, E["_beat"], x1 - x0, y1 - y0, E["seed"], E.get("_audio_features"))
        raw = footage.layout(raw, L.get("flip"), L.get("mirror"))
        rgb = fx.apply(L.get("fx"), raw.astype(np.float32) / 255.0, ctx, st)
        yield x0, y0, x1, y1, rgb


def _draw_layer(L, x, c, panels, report=None, shot=None, state=None, subject=None):
    if L["type"] != "panel":
        bounds = None
        if report is not None and L["type"] in TEXT_TYPES and L.get("read", True):
            def bounds(bb):
                if bb and (bb[0] < 0 or bb[1] < 0 or bb[2] > c.W or bb[3] > c.H):
                    key = (shot, id(L))
                    findings = report.setdefault("_text_crop", {})
                    overflow = max(-bb[0], -bb[1], bb[2] - c.W, bb[3] - c.H)
                    if overflow > findings.get(key, {}).get("overflow_px", 0):
                        findings[key] = {"shot": shot, "frame": c.g, "box_px": list(bb), "overflow_px": overflow,
                                         "layer": (L.get("text") or L["type"])[:30]}
        return layers.draw(L, x, c, bounds=bounds, state=state, subject=subject)
    start = L.get("start", 0)
    if start <= c.i < L.get("end", c.n):
        panel = next(panels[id(L)], None)
        if panel is not None:
            x0, y0, x1, y1, rgb = panel
            lc = c.local(c.i - start, L.get("end", c.n) - start)
            opacity = val(L.get("opacity"), lc, 1.0)
            if L.get("scroll"):
                # Shift the picture inside its box, wrapping around (a reel sliding past).
                sx, sy = val(L["scroll"], lc, [0, 0])
                rgb = np.roll(rgb, (round(sy * c.H), round(sx * c.W)), axis=(0, 1))
            if L.get("out") or any(L.get(k) is not None for k in layers.PANEL_MOVES):
                spr, cx, cy = layers.panel_sprite(L, rgb, lc)
                scale, fade, dx, dy, _ = layers._anim(L, lc)
                if scale <= 0 or fade <= 0:
                    return x
                if scale != 1:
                    spr = spr.resize((max(1, round(spr.width*scale)), max(1, round(spr.height*scale))), Image.BILINEAR)
                cx, cy = cx+dx, cy+dy
                mask = layerfx.masks(L.get("mask"))
                wipe = layerfx.exit_mask(L, lc, round(cx-spr.width/2), round(cy-spr.height/2), spr.width, spr.height)
                if wipe:
                    mask = [*mask, wipe]
                return layers.composite_sprite(spr, cx, cy, x, lc, opacity*fade, L.get("shadow"), mask, subject)
            region = x[y0:y1, x0:x1]
            if L.get("mask"):
                opacity *= layerfx.alpha(L["mask"], lc, (x0, y0, x1-x0, y1-y0), subject)[..., None]
            region[:] = region * (1 - opacity) + rgb * opacity
    return x


def shot_frames(s, E, W, H, g0, tmp, report=None, nominal_frames=None, blended_in=False):
    """Yield the finished uint8 frames of one shot."""
    if s.get("background",{}).get("source"):
        s=dict(s,_background_sources=picture_sources(E),_background_beat=E["_beat"],_background_audio=E.get("_audio_features"))
    if s.get("stabilize"):
        analysis=motion.analyze_stabilization(picture_sources(E)[s["source"]],s,E,W,H,g0)
        s=dict(s,_stabilization=analysis)
        if report is not None:report.setdefault("stabilization",[]).append(dict(shot=s["name"],zoom=analysis["zoom"],confidence=analysis["confidence"]))
    matte_sink=s.get("_matte_sink")
    if any(L.get("type") in {"group","handwrite"} or (L.get("in") or {}).get("type")=="scramble" for L in nested.descendants(s.get("layers",[]))):
        import copy
        s=copy.deepcopy(s)
        for index,L in enumerate(nested.descendants(s.get("layers",[]))):L["_instance"]=[s["name"],index]
    s = _prepare_objects(s,E,W,H,g0,report)
    s = prepare(s, E, W, H, g0, report.setdefault("placements", []) if report is not None else None)
    if matte_sink is not None:s["_matte_sink"]=matte_sink
    treatments = [L for L in s.get("layers", []) if L["type"] in matte.TREATMENTS]
    clone_layers=[L for L in s.get("layers",[]) if L["type"]=="clone"]
    clone_states={id(L):{} for L in clone_layers}
    clone_streams={id(L):clones.frames(L,s,E,W,H,g0+L.get("start",0),tmp) for L in clone_layers}
    regular = [L for L in s.get("layers", []) if L["type"] not in matte.TREATMENTS and L["type"]!="clone"]
    behind = [L for L in regular if L.get("behind_subject")]
    front = [L for L in regular if not L.get("behind_subject")]
    key = keyer.normal(s.get("chroma_key"))
    in_post = any(m.get("shape") == "subject" for e in s.get("post", []) for m in layerfx.masks(e.get("within")))
    needs_matte = in_post or clone_layers or behind or treatments or s.get("cutout") or any(layerfx.uses_subject(L) for L in nested.descendants(regular)) or s.get("_transition_matte")
    if needs_matte and not key and report is not None and matte.any_subject(s):
        report.setdefault('matte_requests',[]).append({'shot':s['name'],'profile':matte.profile(s),'origin':'supplied' if (s.get('matte') or {}).get('file') else 'Apple Vision',
                                                      'unverified':'semantic mask IoU/temporal stability not measured; per-frame instance IDs are not tracks'})
    matte_dir = _mattes(s, E, W, H, g0, tmp) if needs_matte and not key and not (s.get("matte") or {}).get("file") else None
    pack = s.get("matte") or {}
    if report is not None and matte.any_subject(s) and matte_dir:
        report['matte_requests'][-1]['native_provenance']=json.loads((Path(matte_dir)/'foreground.json').read_text())
    numbers = None
    if pack.get("source_aligned"):
        numbers = footage.aligned_numbers(picture_sources(E)[s["source"]], pack, s, E["canvas"]["fps"], g0, E["_beat"],
                                           E.get("_audio_features"), E["seed"])
    bg = _background(s, W, H, E["canvas"]["fps"], g0, E["seed"]) if s.get("cutout") else None
    panels = {id(L): _panel_frames(L, E, s["frames"], W, H, g0 + L.get("start", 0))
              for L in s.get("layers", []) if L["type"] == "panel"}
    for group in nested.descendants(s.get("layers",[])):
        if group.get("type")=="group":
            group["_env"]=({k:E[k] for k in ("sources","canvas","seed","_beat","_audio_features") if k in E},g0)
    st = {}
    # Video overlays (raea, Blender, HyperFrames renders) are usually type too: measure their contrast.
    # Decorative type and overlays marked "read": false are exempt from legibility measurement.
    textual = [L for L in front if L["type"] in TEXT_TYPES + ("video",) and L.get("read", True)]
    n = s["frames"] if nominal_frames is None else nominal_frames
    probe_frame, probe_boxes = None, []
    layer_states = {id(L): {} for L in s.get("layers", []) if L.get("fx")}
    key_state, keyed_fx = {}, {}
    # Key the picture as it was shot: a grade first would change the screen's colour too.
    def composed():
        """Footage, subject and layers; finishing happens in the next stage while this one starts the next frame."""
        nonlocal probe_frame, probe_boxes
        for c, x in tiles.ahead(_footage(dict(s, fx=[]) if key else s, E, W, H, g0)):
            boundaries = []
            mask = None
            if textual and report is not None and "source" in s and \
                    c.i in (min(2, s["frames"] - 1), s["frames"] // 2, max(0, s["frames"] - 3)):
                probe_frame = (probe_frame or []) + [fx.to_u8(x)]
            if needs_matte:
                subject = x
                x = next(bg).astype(np.float32) / 255 if bg is not None else x.copy()
                index = numbers[c.i] if numbers is not None else pack.get("start", 1) + c.i
                if key:
                    try:
                        subject, solid = keyer.pull(subject, key, key_state)
                    except keyer.NoScreen as exc:
                        raise ValueError("shot %r: %s. Set chroma_key.screen, or use cutout without a key" % (s["name"], exc))
                    if key["region"]:
                        solid = solid * layerfx.alpha(key["region"], c, (0, 0, W, H))
                    subject = fx.apply(s.get("fx"), subject, c, keyed_fx)
                    mask = Image.fromarray(fx.to_u8(solid))
                path = None if key else pack["file"] % index if pack.get("file") else os.path.join(matte_dir, "%05d.png" % c.i)
                if path:
                    mask = matte.read(path)
                if numbers is not None:
                    mask = ImageOps.fit(mask, (max(1, W // 2), max(1, H // 2)), Image.BILINEAR,
                                        centering=tuple(s.get("focus", [0.5, 0.5])) if not s.get("follow") else follow.focus_at(
                                            s["follow"]["keys"], (index - pack.get("start", 1)) / E["canvas"]["fps"],
                                            *follow.cover(picture_sources(E)[s["source"]], W, H, s.get("repair")), W, H))
                    mask = Image.fromarray(footage.layout(np.asarray(mask), s.get("flip"), s.get("mirror")))
                if key:
                    pass
                elif pack.get("cleanup", True):
                    mask, raw = matte.clean(mask,True) if matte.any_subject(s) else matte.clean(mask)
                else:
                    raw = matte.inspect(mask,True) if matte.any_subject(s) else matte.inspect(mask)
                if not key and report is not None and c.i in (0, n // 2, n - 1):
                    final = matte.inspect(mask,matte.any_subject(s)) if pack.get("cleanup", True) else raw
                    if raw["halo"] > 0.002 or raw["blobs"] > 0.001 or final["empty"] or final["halo"] > 0.002 or final["blobs"] > 0.001:
                        report.setdefault("matte_checks", []).append({
                            "shot": s["name"], "frame": g0 + c.i, "raw": raw, "final": final})
                mask = mask.resize((W, H), Image.BILINEAR)
                if s.get("_stabilization") and numbers is not None:
                    analysis=s["_stabilization"]
                    mask=Image.fromarray(np.uint8(np.clip(np.round(motion.steady(np.asarray(mask),analysis,c.i)),0,255)))
                if s.get("subject"):
                    subject, mask = matte.move(subject, mask, s["subject"], c)
                for L in behind:
                    x = _draw_layer(L, x, c, panels, report if c.i < n else None,
                                    s["name"], layer_states.get(id(L)), mask)
                for L in clone_layers:
                    if L.get("start",0)<=c.i<L.get("end",c.n):
                        person,clone_mask=next(clone_streams[id(L)])
                        x=clones.draw(L,x,person,clone_mask,c,treatments,clone_states[id(L)])
                for L in treatments:
                    if L.get("start", 0) <= c.i < L.get("end", c.n):
                        if L.get("fx") or L.get("mask"):
                            black = np.zeros_like(x)
                            rgb = matte.composite(L, black, mask, c)
                            white = matte.composite(L, np.ones_like(x), mask, c)
                            a = np.clip(1-(white-rgb).mean(axis=2, keepdims=True), 0, 1)
                            rgba = np.concatenate((np.divide(rgb, a, out=np.zeros_like(rgb), where=a>1e-6), a), axis=2)
                            spr = Image.fromarray(fx.to_u8(rgba), "RGBA")
                            lc = c.local(c.i-L.get("start", 0), L.get("end", c.n)-L.get("start", 0))
                            spr, pad = layerfx.sprite(spr, L.get("fx", []), lc, layer_states.get(id(L), {}))
                            x = layers.composite_region(spr, -pad, -pad, x, c, mask=L.get("mask"), subject=mask, lc=lc)
                        else:
                            x = matte.composite(L, x, mask, c)
                if behind or treatments or s.get("cutout"):
                    m = (np.asarray(mask, np.float32) / 255)[..., None]
                    x = x * (1 - m) + subject * m
            elif front:
                x = x.copy()
            for group in nested.descendants(regular):
                if group.get("type")=="group":group["_subject"]=mask
            for L in front:
                tracked = report is not None and c.i < n and L in textual
                mapped_words = tracked and c.tempo_clock is not None and bool(L.get('words'))
                measure = tracked and ((L.get('start',0)<=c.i<L.get('end',n)) if mapped_words else c.i % 6 == 3)
                boundary = (tracked and L.get("read", True) and L.get("text") and not L.get("words")
                            and ((c.i == 0 and not blended_in) or c.i == n - 1))
                # Measure the fill's edge: with an outline, the outline is what the fill reads against.
                state = layer_states.get(id(L))
                alpha = legibility.coverage(dict(L, shadow=None, _only_text=True) if L["type"]=="group" else dict(L, shadow=None, _fill_only=True) if L["type"]=="caption" and L.get("emphasis") else dict(L, stroke=0, shadow=None), c, H, W,
                                             state=state, subject=mask) if measure or boundary else None
                x = _draw_layer(L, x, c, panels, report if c.i < n else None, s["name"], state, mask)
                if measure or boundary:
                    records = report.setdefault("_text", {})
                    about = (s["name"], id(L))
                    if about not in records:
                        records[about] = _text_record(s, L, W, H, E, n, g0)
                    rec = records[about]
                    word = None
                    if mapped_words:
                        from .tempo_words import index
                        k,_ = index(L,c.local(c.i-L.get('start',0),L.get('end',n)-L.get('start',0)))
                        word = rec['word_intervals'][k]
                if boundary:
                    boundaries.append((rec, alpha))
                if measure:
                    rec["sampled"] += 1
                    if mapped_words:word['measured_frames'] += 1
                if measure and alpha.max() > 0.5:
                    r = legibility.edge_contrast(x, legibility.overlay_fill(x, alpha) if L["type"] == "video" else alpha)
                    if r:
                        rec["samples"].append(r[0])
                        if r[0] <= 0.3:
                            rec["readable"] += 1
                            if mapped_words:
                                word['readable_frames'] += 1
                                if c.g == word['start_frame']:word['readable_start'] = True
                                if c.g == word['end_frame']-1:word['readable_end'] = True
                    bx = legibility.box(alpha)
                    if bx:
                        rec.setdefault("boxes", []).append([round(v_, 3) for v_ in bx])
                        u = rec["box"]
                        rec["box"] = bx if u is None else [min(u[0], bx[0]), min(u[1], bx[1]),
                                                           max(u[2], bx[2]), max(u[3], bx[3])]
                    label = (L.get("text") or L["type"])[:30]
                    if c.i >= s["frames"] // 2 or label not in dict(probe_boxes):
                        probe_boxes = [pb for pb in probe_boxes if pb[0] != label] + [(label, legibility.box(alpha))]
            yield c, x, mask, boundaries

    for c, x, mask, boundaries in tiles.ahead(composed(), 1):
        if s.get("_matte_sink") is not None:
            s["_matte_sink"][0]=mask
        if E.get("_graph_enabled"):
            from . import graph
            x = graph.apply(s.get("post"),x,c,st)
        else:
            x = fx.apply(s.get("post"), x, c, st, subject=mask)
        for rec, alpha in boundaries:
            r = legibility.edge_contrast(x, alpha)
            if r and r[0] <= 0.3:
                if c.i == 0 and not blended_in:
                    rec["cut_in"] = g0
                if c.i == n - 1:
                    rec["cut_out"] = g0 + n
        yield fx.to_u8(x)
    if probe_frame is not None and probe_boxes:
        from . import look
        # Several frames: face detection is intermittent in extreme close-ups.
        faces = [f for r in look.run(probe_frame) for f in r["faces"]]
        for label, b in probe_boxes:
            if b is None:
                continue
            for f in faces:
                # Either the text hides a real part of the face, or the text sits mostly on a face
                # (in an extreme close-up the face is huge, so the first test alone misses it).
                share = max(look.overlap(b, f), look.overlap(f, b))
                if share > 0.15 and (look.overlap(b, f) > 0.15 or look.overlap(f, b) > 0.5):
                    report.setdefault("faces", []).append({"shot": s["name"], "layer": label,
                                                           "face_covered": round(share, 2)})


def _text_record(s, L, W, H, E, n, g0=0):
    """What the critic needs about one text layer: words, time on screen, size, and (filled in
    while rendering) how many sampled frames it could be read in and where it sat."""
    fps = float(E["canvas"]["fps"])
    a, b = max(0, L.get("start", 0)), min(n, L.get("end", n))
    label = (L.get("text") or " ".join(L.get("words", [])) or L["type"])[:30]
    if L["type"]=="group":
        nodes=nested.text_nodes(L)
        text=" ".join(x.get("text",x.get("type","")) for x in nodes)
        L=dict(L,text=text)
        label=text[:30] or "group"
        px=min((layers.text_px(dict(x,font=x.get("font","anton") if x.get("type")!="handwrite" else "anton"),W,H) for x in nodes),default=0)
        chunks=None
    elif L["type"]=="handwrite":
        px=round(L.get("size",.08)*H);chunks=None
    elif L["type"] == "caption":
        px = int(L.get("size", 0.052) * H)
        chunks = [{"text": " ".join(str(w.get("w", "")) for w in ch.get("words", [])),
                   "s": round((ch["end"] - ch["start"]) / fps, 2), "words": max(1, len(ch.get("words", [])))}
                  for ch in L.get("chunks", [])]
        label = " / ".join(c_["text"] for c_ in chunks)[:30] or "caption"
    elif L["type"] == "video":
        px, chunks = None, None
        label = "overlay " + os.path.basename(str(L.get("file", "")))[:22]
    else:
        px = layers.text_px(L, W, H)
        chunks = None
    rec = {"layer_id": L.get("id"), "shot_id": s.get("id"), "shot": s["name"], "layer": label, "type": L["type"], "text": L.get("text") or "",
           "words": len(str(L.get("text", "")).split()) if L.get("text") else (1 if L.get("words") else 0),
           "on_s": round((b - a) / fps, 2), "font_px_1080": round(px * 1080.0 / W, 1) if px else None,
           "read": L.get("read", True) and L["type"] != "video", "sampled": 0, "readable": 0, "samples": [], "box": None}
    if (L.get("in") or {}).get("type")=="scramble":
        rec["on_s"]=round(max(0,b-a-(L["in"].get("frames",12)-1))/fps,2)
    if L.get("words"):
        if 'tempo_map' in E:
            from .tempo import TempoMap
            from .tempo_words import intervals
            rec['word_intervals'] = intervals(L,TempoMap(E['tempo_map']),E['canvas']['fps'],g0,n)
            rec['word_measurement_fps'] = E['canvas']['fps']
        else:
            beat = 60.0 / E["bpm"] if E.get("bpm") else 0.5
            rec["per_word_s"] = round(beat * L.get("every", 1), 2)
    if chunks is not None:
        rec["chunks"] = chunks
    return rec


def summarize(report):
    """Placement, text-contrast, reading, size and face-overlap findings for the critic."""
    text, reading = [], []
    for v in report.get("_text", {}).values():
        if v["samples"]:
            bad = float(np.mean(v["samples"]))
            text.append({"shot": v["shot"], "layer": v["layer"], "low_contrast_outline": round(bad, 2),
                         "verdict": "FAIL" if bad > 0.6 else "WARN" if bad > 0.3 else "PASS"})
        share = v["readable"] / float(v["sampled"]) if v["sampled"] else 0.0
        r = {k: v[k] for k in ("shot", "layer", "type", "text", "words", "on_s", "font_px_1080", "read")}
        r.update({"readable_s": round(share * v["on_s"], 2), "box": [round(x, 3) for x in v["box"]] if v["box"] else None})
        for k in ("per_word_s", "chunks", "boxes", "cut_in", "cut_out", "layer_id", "shot_id"):
            if k in v:
                r[k] = v[k]
        if 'word_intervals' in v:
            r['word_intervals'] = [dict(ch,readable_s=ch['readable_frames']/float(v['word_measurement_fps'])) for ch in v['word_intervals']]
        reading.append(r)
    summary = {"schema": "studio.render-checks/2", "placements": report.get("placements", []),
            "text_contrast": text, "text_over_faces": report.get("faces", []), "text_reading": reading,
            "match_cuts": report.get("match_cuts", []), "matte_checks": report.get("matte_checks", []),
            "text_crop": list(report.get("_text_crop", {}).values()), "tracking":report.get("tracking",[]), "stabilization":report.get("stabilization",[]), "morph":report.get("morph",[])}
    if report.get("matte_requests"):summary["matte_requests"]=report["matte_requests"]
    if report.get("vt_flow"):summary["vt_flow"]=report["vt_flow"]
    if report.get("motion_exposure"):summary["motion_exposure"]=report["motion_exposure"]
    if "ci_preview" in report:summary["ci_preview"]=report["ci_preview"]
    return summary


def _tr_frames(s):
    T = s.get("transition")
    return min(int(T.get("frames", 8)), s["frames"]) if T else 0


def stream(E, W, H, starts, ks, tmp, report):
    """Yield (shot index, frame in shot, uint8 frame) for shots ks (ascending), with transitions.

    When shot k+1 has a transition of n frames, shot k is rendered n frames longer; those
    extra frames sit under shot k+1's first n frames and blend into it.
    """
    if "_audio_features" not in E:
        E = _with_audio_features(E)
    from . import transitions
    shots = E["shots"]
    want = set(ks)
    tail, tail_masks, prev = [], [], None
    last=None
    for k in ks:
        s = shots[k]
        n_next = _tr_frames(shots[k + 1]) if k + 1 < len(shots) and (k + 1) in want else 0
        special=(s.get("transition") or {}).get("type") in {"morph","mosh"}
        if k+1<len(shots) and (shots[k+1].get("transition") or {}).get("type") in {"morph","mosh"}:n_next=0
        n_cur = _tr_frames(s) if prev == k-1 and (last is not None if special else tail) else 0
        morph=None;mosh_state={};current_last=None
        render_s = dict(s, frames=s["frames"] + n_next, _nominal_frames=s["frames"]) if n_next else dict(s)
        incoming=s.get("transition") or {}
        outgoing=shots[k+1].get("transition") or {} if k+1<len(shots) else {}
        need_in=bool(n_cur) and incoming.get("type")=="subject" and incoming.get("from","a")=="b"
        need_out=bool(n_next) and outgoing.get("type")=="subject" and outgoing.get("from","a")=="a"
        sink=[None]
        if need_in or need_out:
            render_s.update(_transition_matte=True,_matte_sink=sink)
        new_tail,new_masks = [],[]
        for i, fr in enumerate(shot_frames(render_s, E, W, H, starts[k], tmp, report, s["frames"], bool(n_cur))):
            if i >= s["frames"]:
                new_tail.append(fr)
                new_masks.append(sink[0])
                continue
            if special and i<n_cur:
                if incoming["type"]=="morph":
                    if morph is None:
                        delta,confidence=motion.translation(motion.gray(last),motion.gray(fr))
                        mismatch=float(np.linalg.norm(delta)/max(motion.gray(last).shape))
                        if report is not None:report.setdefault("morph",[]).append(dict(shot=s["name"],framing_offset=mismatch,warning="Framings differ; inspect for warping" if mismatch>.08 else None))
                        morph=motion.morph_frames(last,fr,n_cur)
                    fr=morph[i]
                else:
                    if not mosh_state:mosh_state.update(frozen=last.copy(),previous=motion.gray(fr,160))
                    context=Ctx(i,n_cur,starts[k]+i,E["canvas"]["fps"],E["_beat"],W,H,E["seed"],E.get("_audio_features"))
                    fr=fx.to_u8(motion.datamosh(fr.astype(np.float32)/255,dict(amount=1-((i+1)/n_cur)**2,block=incoming.get("block",.04)),context,mosh_state))
            elif i < min(n_cur, len(tail)):
                selected=sink[0] if incoming.get("from","a")=="b" else tail_masks[i]
                context=Ctx(i,n_cur,starts[k]+i,E["canvas"]["fps"],E["_beat"],W,H,E["seed"],E.get("_audio_features"))
                config=dict(incoming,_instance=s["name"])
                fr = fx.to_u8(transitions.apply(config,tail[i],fr,(i+1)/float(n_cur+1),context,selected))
            if report is not None and "_chain_want" in report:
                cw = report["_chain_want"]
                if k + 1 in cw and i == s["frames"] - 1:
                    report.setdefault("_chain", {}).setdefault(k + 1, [None, None])[0] = fr
                if k in cw and i == min(n_cur, s["frames"] - 1):
                    report.setdefault("_chain", {}).setdefault(k, [None, None])[1] = fr
            current_last=fr
            yield k, i, fr
        last=current_last
        tail,tail_masks,prev = new_tail,new_masks,k


def _with_audio_features(E, buses=None):
    requests = list(reactive.values(E["shots"]))
    if not requests:
        return E
    if buses is None:
        buses = sound.build(E, E["shots"])
    fps = E["canvas"]["fps"]
    count = sum(s["frames"] for s in E["shots"])
    return dict(E, _audio_features=reactive.collect(buses, fps, sound.SR, count, requests))


def run(E, out, scale=1.0, shots=None, stills=None, log=sys.stderr, workers=None, _prints=None):
    """Render. `shots` = (first, last) 1-based to render part; `stills` = list of edit frames to save.

    `workers` renders runs of shots in parallel processes (split only at hard cuts) and joins
    their encodes without re-encoding; None picks a number that fits in memory, 1 renders in
    this process. The frames are the same either way. `_prints` (a list) collects a hash of
    every frame, for tests."""
    if E.get("_preview_sources") and not (stills or E.get("_draft_preview")):
        raise ValueError("Preview proxies require a draft or stills; finals/eval use originals")
    fps = E["canvas"]["fps"]
    W = int(round(E["canvas"]["width"] * scale / 2)) * 2
    H = int(round(E["canvas"]["height"] * scale / 2)) * 2
    all_shots = E["shots"]
    starts, g = [], 0
    for s in all_shots:
        starts.append(g)
        g += s["frames"]
    total = g
    lo, hi = (shots[0] - 1, shots[1]) if shots else (0, len(all_shots))
    if E.get("_graph_enabled"):
        from . import graph
        graph_evidence = graph.check(E, None if stills else range(lo,hi))
    tmp = tempfile.mkdtemp(prefix="studio-render-")
    report = {}
    E=dict(E,_vt_flow_evidence=report.setdefault("vt_flow",[]),_motion_exposure_evidence=report.setdefault("motion_exposure",[]))
    t0 = time.time()
    ci_session=None
    try:
        if E.get("_ci_preview"):
            from . import ci_preview
            ci_indices=[k for k,s in enumerate(all_shots) if any(starts[k]<=f<starts[k]+s["frames"] for f in stills)] if stills else range(lo,hi)
            report["ci_preview"]=ci_preview.policy(E,W,H,workers,ci_indices)
            ci_session=ci_preview.Session(report["ci_preview"]);ci_session.__enter__()
            E=dict(E,_ci_session=ci_session);workers=1
        if stills:
            os.makedirs(out, exist_ok=True)
            want, made = set(stills), []
            ks = set()
            for k, s in enumerate(all_shots):
                hit = [f - starts[k] for f in want if starts[k] <= f < starts[k] + s["frames"]]
                if hit:
                    ks.add(k)
                    if k > 0 and min(hit) < _tr_frames(s):
                        ks.add(k - 1)  # the transition needs the previous shot underneath
            for k, i, fr in stream(E, W, H, starts, sorted(ks), tmp, report):
                if starts[k] + i in want:
                    p = os.path.join(out, "frame_%05d.jpg" % (starts[k] + i))
                    Image.fromarray(fr).save(p, quality=92)
                    made.append(p)
                    activity.emit("still", frame=starts[k] + i, path=os.path.abspath(p))
            return {"stills": made, "checks": summarize(report), "preview": E.get("_preview_evidence", []), "graph": graph_evidence if E.get("_graph_enabled") else None}

        out_dir = os.path.dirname(os.path.abspath(out))
        os.makedirs(out_dir, exist_ok=True)
        stem_dir = os.path.splitext(out)[0] + "_stems"
        buses = sound.build(E, all_shots)
        spoken = E.pop("_dialogue", None)
        E = _with_audio_features(E, buses)
        a0 = int(round(starts[lo] / float(fps) * sound.SR))
        a1 = int(round((starts[hi - 1] + all_shots[hi - 1]["frames"]) / float(fps) * sound.SR))
        if getattr(buses,"dsp_report",None):
            buses = buses.window(a0,a1)
        else:
            buses = {k: b[a0:a1] for k, b in buses.items()}
        from . import policy
        profile_name, _, target_lufs = policy.resolve(E)
        mix, _ = sound.master(buses, stem_dir, target_lufs)

        from . import chain
        report["_chain_want"] = chain.wanted(E)
        n_out = sum(s["frames"] for s in all_shots[lo:hi])
        chunks = _chunks(all_shots, lo, hi, _worker_count(workers, all_shots[lo:hi], W, H))
        if len(chunks) == 1:
            cmd = _encoder(W, H, fps, scale, out, mix)
            enc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
            done = 0
            try:
                for k, i, fr in tiles.ahead(stream(E, W, H, starts, list(range(lo, hi)), tmp, report)):
                    enc.stdin.write(memoryview(np.ascontiguousarray(fr)))
                    if _prints is not None:
                        _prints.append(_hash(fr))
                    done += 1
                    activity.progress(done, n_out, done / max(1e-6, time.time() - t0), fr)
                    if done % 50 == 0 and log:
                        log.write("  %d/%d frames, %.1f fps\n" % (done, n_out, done / (time.time() - t0)))
                        log.flush()
                enc.stdin.close()
            except BaseException:
                enc.kill()
                enc.wait()
                raise
            if enc.wait():
                raise SystemExit("studio: ffmpeg encode failed")
        else:
            done = _parallel(E, W, H, starts, chunks, tmp, report, fps, scale, out, mix, log, t0, n_out, _prints)
        pairs = {k: v for k, v in report.get("_chain", {}).items() if v[0] is not None and v[1] is not None}
        if pairs:
            report["match_cuts"] = chain.measure(E, pairs, os.path.splitext(out)[0] + ".chain.jpg")
        res = {"file": out, "frames": done, "of_total": total, "size": [W, H], "stems": stem_dir,
               "seconds": round(time.time() - t0, 1), "workers": len(chunks), "checks": summarize(report)}
        from .spec import profile_for
        res["checks"]["shots"] = [
            {"id": all_shots[k].get("id"), "name": all_shots[k]["name"], "start": starts[k] - starts[lo], "frames": all_shots[k]["frames"],
             "cutout": bool(all_shots[k].get("cutout") or any(
                 l.get("behind_subject") or l["type"] in matte.TREATMENTS for l in all_shots[k].get("layers", []))),
             "words": sum(len(l.get("text", "").split()) + len(l.get("words", []))
                          for l in all_shots[k].get("layers", []) if l["type"] in TEXT_TYPES)}
            for k in range(lo, hi)]
        if spoken:
            res["checks"]["dialogue"] = spoken
        res["checks"]["captions"] = [
            {"start_s": (starts[k] - starts[lo] + l.get("start", 0) + ch["start"]) / fps,
             "end_s": (starts[k] - starts[lo] + min(all_shots[k]["frames"], l.get("start", 0) + ch["end"])) / fps,
             "text": " ".join(word["w"] for word in ch["words"])}
            for k in range(lo, hi) for l in all_shots[k].get("layers", []) if l["type"] == "caption"
            for ch in l.get("chunks", [])]
        names_at = {sh["name"]: starts[k] for k, sh in enumerate(all_shots)}
        res["checks"]["sfx_cues"] = [
            {"id": e.get("id"), "pointer": "audio.sfx[%d]" % index, "sound": e.get("type") or e.get("sample") or os.path.basename(e.get("file", "")),
             "at_s": round((names_at.get(e.get("shot"), 0) + e.get("frame", 0) - starts[lo]) / fps, 3)}
            for index, e in enumerate(E.get("audio", {}).get("sfx", []))
            if (not e.get("shot") or e["shot"] in {all_shots[k]["name"] for k in range(lo, hi)}) and 0 <= names_at.get(e.get("shot"), 0) + e.get("frame", 0) - starts[lo] < n_out]
        from . import soundfind
        owed = [line for line, needed in soundfind.credits(E, E.get("_edit_dir") or ".") if needed]
        if owed:
            res["checks"]["credits"] = owed
        from . import entities
        res["checks"]["entities"] = [{"id": x.get("id"), "kind": kind, "pointer": entities.text_pointer(pointer)}
                                        for kind, pointer, x in entities.walk(E) if x.get("id")]
        res["checks"].update(effective_profile=profile_name, target_lufs=target_lufs)
        if '_tempo' in E:
            res['checks']['tempo_timing'] = E['_tempo']
        if '_picture_tracks' in E:
            res['checks']['picture_tracks'] = {"profile": E["_picture_tracks"]["profile"],
                                                "spans": E["_picture_tracks"]["spans"][lo:hi]}
        if E.get("_graph_enabled"):
            res["checks"]["render_graph"] = graph_evidence
        if E.get("_preview_evidence"):
            res["checks"]["preview_proxies"] = E["_preview_evidence"]
            res["preview"] = E["_preview_evidence"]
        res["checks"]["platform"] = E.get("platform")
        res["checks"]["safe_zones"] = profile_for(E).get("safe_zones")
        with open(out + ".studio.json", "w") as f:
            json.dump(res["checks"], f, indent=1)
        return res
    finally:
        if ci_session is not None:ci_session.__exit__(None,None,None)
        shutil.rmtree(tmp, ignore_errors=True)


def _hash(fr):
    import hashlib
    return hashlib.sha1(np.ascontiguousarray(fr).tobytes()).hexdigest()


def _encoder(W, H, fps, scale, out, mix=None):
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "%dx%d" % (W, H),
           "-r", "%g" % fps, "-i", "-"] + (["-i", mix] if mix else []) + [
           "-vf", "scale=in_range=full:out_range=tv:out_color_matrix=bt709,setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv",
           # Measured on 1080x1920 frames: veryfast at 12 beats medium at 15 (SSIM .9910 against .9898)
           # for a third of the processor time; the file is about a third larger.
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "12" if scale >= 1 else "15",
           "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]
    cmd += ["-c:a", "aac", "-b:a", "256k"] if mix else ["-an"]
    return cmd + ["-movflags", "+faststart", out]


def _shot_cost(s):
    """Rough relative render cost of a shot: matting and stacked effects dominate."""
    heavy = s.get("cutout") or s.get("matte") or any(
        l.get("behind_subject") or l.get("type") in matte.TREATMENTS or l.get("type") == "clone"
        for l in s.get("layers", []))
    return s["frames"] * (3.0 if heavy else 1.0) * (1 + 0.15 * len(s.get("fx", []) + s.get("post", [])))


def _worker_count(workers, shots, W, H):
    if workers is not None:
        return max(1, int(workers))
    env = os.environ.get("STUDIO_WORKERS")
    if env:
        return max(1, int(env))
    if sum(s["frames"] for s in shots) < 60:
        return 1                       # process start-up costs more than it saves
    try:
        mem = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError, AttributeError):
        mem = 8 << 30
    if mem < 15e9:
        # Measured on an 8 GB M3: two workers matched one process and three were 40% slower
        # (memory pressure and a shared hardware decoder), so small machines render serially.
        return 1
    # Budget about 1.2 GB per full-HD worker (frames, mattes, effect histories) and keep half
    # the machine's memory free; never more than half the cores.
    per = 1.2e9 * (W * H) / (1080 * 1920.0) + 0.35e9
    return int(max(1, min((os.cpu_count() or 2) // 2, (mem * 0.5) // per, 4)))


def _chunks(shots, lo, hi, n):
    """Split shots lo..hi-1 into at most n runs, cutting only where the next shot has no
    transition (a transition needs the previous shot rendered underneath it)."""
    if n <= 1 or hi - lo < 2:
        return [list(range(lo, hi))]
    cuts = [k for k in range(lo + 1, hi) if not shots[k].get("transition")]
    if not cuts:
        return [list(range(lo, hi))]
    cost = np.cumsum([0] + [_shot_cost(shots[k]) for k in range(lo, hi)])
    chosen = []
    for j in range(1, n):
        target = cost[-1] * j / n
        best = min(cuts, key=lambda k: abs(cost[k - lo] - target))
        if best not in chosen:
            chosen.append(best)
    edges = [lo] + sorted(chosen) + [hi]
    return [list(range(a, b)) for a, b in zip(edges, edges[1:]) if b > a]


def _chunk_worker(job):
    """Runs in a separate process: render one run of shots to a video-only file."""
    E, W, H, starts, ks, path, fps, scale, want_prints, runs = job
    t_start = time.time()
    os.environ.setdefault("STUDIO_THREADS", str(max(1, (os.cpu_count() or 2) // max(1, runs))))
    tmp = tempfile.mkdtemp(prefix="studio-chunk-")
    report = {"_chain_want": E.pop("_chain_want_", set())}
    E=dict(E,_vt_flow_evidence=report.setdefault("vt_flow",[]),_motion_exposure_evidence=report.setdefault("motion_exposure",[]))
    prints = []
    enc = subprocess.Popen(_encoder(W, H, fps, scale, path), stdin=subprocess.PIPE)
    count = 0
    try:
        for k, i, fr in tiles.ahead(stream(E, W, H, starts, ks, tmp, report)):
            enc.stdin.write(memoryview(np.ascontiguousarray(fr)))
            if want_prints:
                prints.append(_hash(fr))
            count += 1
        enc.stdin.close()
    except BaseException:
        enc.kill()
        enc.wait()
        raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if enc.wait():
        raise RuntimeError("ffmpeg encode failed for shots %s" % ks)
    report["_chunk_seconds"] = [[ks[0] + 1, ks[-1] + 1, count, round(time.time() - t_start, 1)]]
    return count, report, prints


def _merge(report, part):
    for key, value in part.items():
        if key == "_chain_want":
            continue
        if key == "_chain":
            mine = report.setdefault("_chain", {})
            for k, pair in value.items():
                cur = mine.setdefault(k, [None, None])
                mine[k] = [cur[0] if cur[0] is not None else pair[0], cur[1] if cur[1] is not None else pair[1]]
        elif isinstance(value, list):
            report.setdefault(key, []).extend(value)
        elif isinstance(value, dict):
            report.setdefault(key, {}).update(value)
        else:
            report[key] = value


def _parallel(E, W, H, starts, chunks, tmp, report, fps, scale, out, mix, log, t0, n_out, prints):
    import concurrent.futures as cf
    import multiprocessing as mp
    paths = [os.path.join(tmp, "chunk_%03d.mp4" % j) for j in range(len(chunks))]
    jobs = [(dict(E, _chain_want_=report["_chain_want"]), W, H, starts, ks, p, fps, scale, prints is not None, len(chunks))
            for ks, p in zip(chunks, paths)]
    if log:
        log.write("  rendering %d runs of shots in parallel: %s\n"
                  % (len(chunks), ", ".join("%d-%d" % (ks[0] + 1, ks[-1] + 1) for ks in chunks)))
        log.flush()
    done = 0
    with cf.ProcessPoolExecutor(len(chunks), mp_context=mp.get_context("spawn")) as pool:
        futures = [pool.submit(_chunk_worker, job) for job in jobs]
        results = []
        for j, fut in enumerate(futures):
            count, part, chunk_prints = fut.result()
            results.append(part)
            done += count
            if prints is not None:
                prints.extend(chunk_prints)
            activity.progress(done, n_out, done / max(1e-6, time.time() - t0))
            if log:
                log.write("  %d/%d frames, %.1f fps\n" % (done, n_out, done / (time.time() - t0)))
                log.flush()
    for part in results:
        _merge(report, part)
    listing = os.path.join(tmp, "chunks.txt")
    with open(listing, "w") as f:
        f.writelines("file '%s'\n" % p.replace("'", "'\\''") for p in paths)
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", listing, "-i", mix,
           "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", out]
    if subprocess.run(cmd).returncode:
        raise SystemExit("studio: joining the parallel encodes failed")
    return done


def _prepare_objects(s,E,W,H,g0,report=None):
    import copy
    candidates=[]
    for L in nested.descendants(s.get("layers",[])):
        if isinstance(L.get("at"),dict) and "track" in L["at"]:candidates.append(L["at"])
        for m in layerfx.masks(L.get("mask")):
            if isinstance(m,dict) and "track" in m:candidates.append(m)
    if not candidates:return s
    s=copy.deepcopy(s)
    decoded=_decode(picture_sources(E)[s["source"]],s,W,H,E["canvas"]["fps"],g0,E["_beat"],E.get("_audio_features"),E["seed"])
    first=tracking.gray(next(decoded))
    spool=tempfile.TemporaryFile()
    frames=np.memmap(spool,mode="w+",dtype=np.float32,shape=(s["frames"],*first.shape))
    frames[0]=first
    try:
        for i,frame in enumerate(decoded,1):frames[i]=tracking.gray(frame)
    except BaseException:
        frames._mmap.close();spool.close();raise
    finally:
        decoded.close()
    try:
        def timed(nodes,base=0):
            for L in nodes:
                yield L,base
                if L.get("type")=="group":
                    for k,child in enumerate(L.get("layers",[])):
                        yield from timed([child],base+L.get("start",0)+k*L.get("stagger",0))
        for L,base in timed(s.get("layers",[])):
            if isinstance(L.get("at"),dict) and "track" in L["at"]:
                track,confidence=tracking.follow(frames,L["at"])
                L["_track"]=track[min(base,len(track)-1):]
                if report is not None:report.setdefault("tracking",[]).append({"shot":s["name"],"layer":L.get("text",L["type"]),"confidence":confidence,"lost_frames":[i for i,v in enumerate(confidence) if v<.55]})
                L["at"]=L["_track"][0]
            for m in layerfx.masks(L.get("mask")):
                if isinstance(m,dict) and "track" in m:
                    track,confidence=tracking.follow(frames,m)
                    m["_track"]=track[min(base+L.get("start",0),len(track)-1):]
                    if report is not None:report.setdefault("tracking",[]).append({"shot":s["name"],"mask":m["shape"],"confidence":confidence,"lost_frames":[i for i,v in enumerate(confidence) if v<.55]})
    finally:
        frames._mmap.close()
        spool.close()
    return s
