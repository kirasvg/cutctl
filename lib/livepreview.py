"""The edit as it is right now, playable: a small preview that re-renders only the shots that changed.

`studio live EDIT` is run by the review page each time edit.json changes. Every shot is rendered to its own
small segment, named by everything that affects its picture, so an unchanged shot is never rendered again.
The segments are joined without re-encoding, with a quick mix of the sound. While a long edit is catching up,
shots that aren't ready stand in as plain footage, marked rough.

Results live in <edit folder>/.studio-cache/live/<edit name>/ and never become a revision: a preview is for
watching, not for judging final quality or delivering.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

import numpy as np

from . import media
from . import fsutil, reactive

VERSION = 1
LONG_SIDE = 640
KEEP_SEGMENTS = 400


def folder(edit):
    edit = Path(edit).resolve()
    return edit.parent / ".studio-cache" / "live" / edit.name


def _stamp(path):
    try:
        s = os.stat(path)
        return [s.st_mtime_ns, s.st_size]
    except OSError:
        return None


def _files(node):
    """Files a shot reads besides its sources (images, overlays, masks, fonts by path)."""
    out = []
    if isinstance(node, dict):
        for k, v in node.items():
            if k in ("file", "font") and isinstance(v, str) and os.path.isabs(v):
                out.append(v)
            else:
                out += _files(v)
    elif isinstance(node, list):
        for v in node:
            out += _files(v)
    return out


def _uses_beat(node):
    if isinstance(node, dict):
        return bool({"pulse", "words", "every"} & set(node)) or any(_uses_beat(v) for v in node.values())
    return isinstance(node, list) and any(_uses_beat(v) for v in node)


PIECE_S = 3
STATEFUL = {"echo", "datamosh"}         # these look at earlier frames


def pieces(E, k):
    """Frame windows of shot k that can be rendered by themselves. A long plain shot is cut into short ones, so
    changing a two-second title doesn't redo a minute of talking."""
    from . import render
    s, fps = E["shots"][k], E["canvas"]["fps"]
    n, step = s["frames"], int(PIECE_S * fps)
    layers = s.get("layers", [])
    whole = (n < 1.5 * step or not s.get("source") or not isinstance(s.get("speed", 1.), (int, float)) or render._tr_frames(s)
             or {"cutout", "matte", "stabilize", "motion_exposure", "reverse", "hold", "step", "_source_frames", "interpolation"} & set(s)
             or any(L.get("type") in ("panel", "clone", "outline", "sticker", "group", "handwrite") or L.get("behind_subject") or L.get("fx")
                    or L.get("at") == "auto" or L.get("color") == "auto" or (isinstance(L.get("at"), dict) and ("follow" in L["at"] or "track" in L["at"]))
                    for L in layers)
             or any(e.get("type") in STATEFUL for e in s.get("fx", []) + s.get("post", [])) or s["source"] not in E["sources"]
             or "%" in E["sources"][s["source"]])
    if whole:
        return [(0, n)]
    cuts = list(range(0, n - step // 2, step)) + [n]
    return list(zip(cuts, cuts[1:]))


def _within(L, a, b):
    """The part of a layer that shows in frames a to b, or None."""
    if L.get("start", 0) >= b or L.get("end", 10 ** 9) <= a:
        return None
    if L.get("type") == "caption":
        return dict(L, chunks=[c for c in L.get("chunks", []) if c["start"] < b and c["end"] > a])
    return L


def shot_key(E, k, starts, size, window=None):
    """Everything that decides how shot k looks. Its place in the edit counts only where it can show."""
    s = E["shots"][k]
    if window and window != (0, s["frames"]):
        s = dict(s, layers=[p for p in (_within(L, *window) for L in s.get("layers", [])) if p], _piece=list(window))
    incoming = E["shots"][k - 1] if k and s.get("transition") else None
    clean = lambda shot: {a: b for a, b in shot.items() if a not in ("name", "note", "id", "keep_audio", "audio_lead_s", "audio_tail_s")}
    names = {x.get("source") for x in [s, incoming or {}] + s.get("layers", []) + [s.get("background") or {}] if isinstance(x, dict)}
    parts = [VERSION, size, E["canvas"]["fps"], E["seed"], clean(s), clean(incoming) if incoming else None,
             {n: [E["sources"][n], _stamp(E["sources"][n].split("%")[0] if "%" in E["sources"][n] else E["sources"][n])]
              for n in names if n in E["sources"]},
             [[f, _stamp(f)] for f in _files([s, incoming])]]
    if E.get("_beat") and _uses_beat([s, incoming]):
        parts += [E["bpm"], round(starts[k] % (E["_beat"] * 8), 3)]
    if any(reactive.values([s] + ([incoming] if incoming else []))):
        parts += [starts[k], E.get("audio")]
    if E.get("tempo_map"):
        parts += [starts[k], E["tempo_map"]]
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:24]


def _encode(W, H, fps, out):
    gop = max(1, int(round(fps / 2)))
    return ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "%dx%d" % (W, H), "-r", "%g" % fps, "-i", "-",
            "-vf", "scale=in_range=full:out_range=tv:out_color_matrix=bt709,setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "24", "-g", str(gop), "-bf", "0", "-pix_fmt", "yuv420p", "-an", str(out)]


def _write(frames, W, H, fps, out, each=None):
    part = out.with_name(out.stem + ".%d.part.mp4" % os.getpid())
    enc = subprocess.Popen(_encode(W, H, fps, part), stdin=subprocess.PIPE)
    count = 0
    try:
        for fr in frames:
            enc.stdin.write(fr.tobytes())
            count += 1
            if each:
                each(count, fr)
        enc.stdin.close()
    except BaseException:
        enc.kill()
        enc.wait()
        if part.exists():
            part.unlink()
        raise
    if enc.wait() or not count:
        part.unlink()
        raise ValueError("the preview could not be encoded")
    os.replace(part, out)
    return count


def _exact(E, k, W, H, starts, tmp, window):
    from . import render
    s = E["shots"][k]
    if window != (0, s["frames"]):
        yield from render.shot_frames(dict(s, _window=window), E, W, H, starts[k], tmp, None, s["frames"])
        return
    ks = [k - 1, k] if k and render._tr_frames(E["shots"][k]) else [k]
    for kk, _, fr in render.stream(E, W, H, starts, ks, tmp, None):
        if kk == k:
            yield fr


def _rough(E, k, W, H, starts, window):
    """Footage only, straight from the decoder: right timing and framing, no effects or text."""
    from . import fx, render
    s = E["shots"][k]
    if s.get("source") and s["source"] in E["sources"]:
        keep = {a: s[a] for a in ("frames", "in_s", "speed", "hold", "reverse", "focus", "follow", "repair", "_source_frames", "step") if a in s}
        if window != (0, s["frames"]):
            keep.update(in_s=s.get("in_s", 0.) + window[0] * s.get("speed", 1.) / E["canvas"]["fps"], frames=window[1] - window[0])
        yield from render._decode(E["sources"][s["source"]], keep, W, H, E["canvas"]["fps"], starts[k], E["_beat"], None, E["seed"])
    else:
        bg = s.get("background") or {}
        color = bg.get("color") or (bg.get("gradient") or ["#000000"])[0]
        still = np.broadcast_to(fx.to_u8(fx.color(color if isinstance(color, str) else "#000000")), (H, W, 3)).copy()
        for _ in range(s["frames"]):
            yield still


def _sound(E, out):
    from . import sound
    buses = sound.build(E, E["shots"])
    mix = sum(buses.values())
    peak = float(np.abs(mix).max())
    sound.write_wav(str(out), mix * (min(4., .8 / peak) if peak > 1e-5 else 1))


def _join(parts, wav, out):
    listing = out.with_name("list.%d.txt" % os.getpid())
    listing.write_text("".join("file '%s'\n" % str(p).replace("'", "'\\''") for p in parts))
    part = out.with_name(out.stem + ".%d.part.mp4" % os.getpid())
    try:
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(listing), "-i", str(wav), "-c:v", "copy", *media.aac(),
                        "-b:a", "128k", "-shortest", "-movflags", "+faststart", str(part)], check=True, capture_output=True, timeout=120)
        os.replace(part, out)
    finally:
        listing.unlink()


def run(edit, near=0):
    """Bring the preview up to date. `near` is the frame being watched: its shot is refreshed first."""
    from . import render, spec
    edit = Path(edit).resolve()
    home = folder(edit)
    (home / "shots").mkdir(parents=True, exist_ok=True)
    raw = edit.read_bytes()
    state = {"schema": "studio.live/1", "edit_sha256": hashlib.sha256(raw).hexdigest(), "started": time.time(), "state": "working", "shots": []}
    last = status(edit) or {}

    def publish(**extra):
        state.update(extra, t=time.time())
        fsutil.atomic_write(home / "status.json", json.dumps(state).encode())
    try:
        doc = json.loads(raw)
        E = spec.load(str(edit), doc)
        problems = spec.check(E)[0]
    except Exception as exc:      # an edit saved half-way is normal while someone is writing it
        problems = ["%s" % exc]
    if problems:
        publish(state="invalid", problems=[p[:300] for p in problems[:8]])
        return state
    shots, fps = E["shots"], E["canvas"]["fps"]
    scale = LONG_SIDE / max(E["canvas"]["width"], E["canvas"]["height"])
    W, H = (max(2, int(round(E["canvas"][a] * min(1, scale) / 2)) * 2) for a in ("width", "height"))
    starts, total = [], 0
    for s in shots:
        starts.append(total)
        total += s["frames"]
    if any(reactive.values(shots)):
        E = render._with_audio_features(E)
    bits = [dict(k=k, window=w, key=shot_key(E, k, starts, [W, H], w)) for k in range(len(shots)) for w in pieces(E, k)]
    ready = lambda b: home / "shots" / (b["key"] + ".mp4")
    rough = lambda b: home / "shots" / (b["key"] + ".rough.mp4")
    first = lambda b: starts[b["k"]] + b["window"][0]
    size = lambda b: b["window"][1] - b["window"][0]
    missing = [b for b in bits if not ready(b).exists()]
    missing.sort(key=lambda b: (first(b) + size(b) <= near, abs(first(b) + size(b) / 2 - near)))
    touched = {b["k"] for b in missing}
    work = sum(map(size, missing))
    publish(shots=[{"name": s["name"], "start": starts[k], "frames": s["frames"], "id": s.get("id"), "state": "waiting" if k in touched else "ready"}
                   for k, s in enumerate(shots)], size=[W, H], fps=fps, frames=total, changed=[shots[k]["name"] for k in sorted(touched)],
            spans=[[first(b), first(b) + size(b)] for b in missing], of=work, done=0,
            # The last film still plays while this one is made, if every frame is still in its place.
            **({"film": last["film"]} if last.get("film") and (last.get("frames"), last.get("size")) == (total, [W, H]) and (home / "now.mp4").is_file() else {}))
    wav = home / "sound.wav"
    _sound(E, wav)
    serial = int(time.time() * 1000)

    def film():
        nonlocal serial
        parts = [ready(b) if ready(b).exists() else rough(b) for b in bits]
        if all(p.exists() for p in parts):
            serial += 1
            _join(parts, wav, home / "now.mp4")
            state.update(film=serial, spans=[[first(b), first(b) + size(b)] for b in bits if not ready(b).exists()])
    if work > 4 * fps:
        for b in missing:       # something watchable first
            if not rough(b).exists():
                _write(_rough(E, b["k"], W, H, starts, b["window"]), W, H, fps, rough(b))
            state["shots"][b["k"]]["state"] = "rough"
            publish()
        film()
        publish()
    done, last_film = 0, time.time()
    frame_path = home / "frame.jpg"
    for n, b in enumerate(missing):
        k = b["k"]
        state["shots"][k]["state"] = "rendering"
        publish(rendering=shots[k]["name"])
        tmp = tempfile.mkdtemp(prefix="studio-live-")
        seen = [0.]

        def each(count, fr):
            if time.time() - seen[0] > .5:
                seen[0] = time.time()
                from PIL import Image
                part = frame_path.with_suffix(".part.jpg")
                Image.fromarray(fr).save(part, quality=85)
                os.replace(part, frame_path)
                publish(done=done + count, showing=first(b) + count - 1)
        try:
            _write(_exact(E, k, W, H, starts, tmp, b["window"]), W, H, fps, ready(b), each)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        if rough(b).exists():
            rough(b).unlink()
        done += size(b)
        left = any(m["k"] == k for m in missing[n + 1:])
        state["shots"][k]["state"] = "rough" if left and work > 4 * fps else "waiting" if left else "ready"
        # Rejoin when it's worth interrupting the player for: the watched moment, every few seconds, and the end.
        if n == 0 or time.time() - last_film > 5:
            film()
            last_film = time.time()
        publish(done=done)
    film()
    publish(state="ready", rendering=None, done=work, seconds=round(time.time() - state["started"], 1))
    _prune(home / "shots", {ready(b).name for b in bits})
    return state


def _prune(shots, current):
    """Old segments make undo instant, but not for ever."""
    files = sorted((p for p in shots.glob("*.mp4") if p.name not in current), key=lambda p: p.stat().st_mtime, reverse=True)
    for p in files[KEEP_SEGMENTS:]:
        p.unlink()


def status(edit):
    try:
        return json.loads((folder(edit) / "status.json").read_text())
    except (OSError, ValueError):
        return None
