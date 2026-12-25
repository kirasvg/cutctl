"""Review notes on an edit: what the person wants changed, where, and everything an agent
needs to find it in edit.json.

Notes live beside the edit in `<name>.notes.json` (stills in `<name>.notes/`). Each note
points at a frame or a frame range of one rendered revision, optionally a box on the
picture (fractions of the frame, x, y, w, h), and is anchored to the shot it falls in, so it
can be found again on later revisions even when the edit is retimed. When a note is made,
studio records its context: the shot and its index in edit.json, the layers on screen and
which text boxes the region covers, sound cues nearby, and what the critic said there.
"""
import contextlib
import datetime
import json
import os
from pathlib import Path
import subprocess
import tempfile

SCHEMA = "studio.notes/1"
KINDS = ("picture", "sound", "text", "timing", "motion", "colour", "story", "other")
STATUSES = ("open", "resolved", "wontfix")
TOOLS = ("pen", "arrow")
KEEP_DIFF = 6.0  # mean 0-255 change in a kept range that counts as "changed" (encoding noise is ~1-2)


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def paths(edit):
    edit = Path(edit).resolve()
    stem = edit.name[:-5] if edit.name.endswith(".json") else edit.name
    return edit.with_name(stem + ".notes.json"), edit.with_name(stem + ".notes")


@contextlib.contextmanager
def _locked(edit):
    store, _ = paths(edit)
    with open(str(store) + ".lock", "a") as lock:
        from . import fsutil
        fsutil.lock(lock)
        data = json.loads(store.read_text()) if store.exists() else {"schema": SCHEMA, "notes": []}
        yield data
        from .fsutil import atomic_write
        atomic_write(store, json.dumps(data, indent=1).encode())


def load(edit):
    store, _ = paths(edit)
    if not store.exists():
        return []
    try:
        return json.loads(store.read_text()).get("notes", [])
    except (OSError, ValueError):
        return []


def revisions(edit, include_unavailable=False):
    """Completed renders of an edit, oldest first, with their sidecars' shot lists."""
    edit = Path(edit).resolve()
    index = edit.with_name("." + edit.name + ".revisions.json")
    try:
        rows = json.loads(index.read_text())
    except (OSError, ValueError):
        return []
    out = []
    for r in rows:
        available=r.get("media_state") not in ("pruning","pruned") and Path(r.get("file", "")).is_file()
        if r.get("status") != "complete" and r.get("media_state") not in ("pruning","pruned"):continue
        if not available and not include_unavailable:continue
        item=dict(r,media_available=available)
        if not available:item['media_state']=r.get('media_state','missing')
        out.append(item)
    return out


def sidecar(video):
    try:
        with open(str(video) + ".studio.json") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _revision(edit, version):
    revs = revisions(edit)
    if not revs:
        raise ValueError("no completed render of %s yet; render it before adding notes" % edit)
    if version is None:
        return revs[-1]
    for r in revs:
        if r["version"] == int(version):
            return r
    raise ValueError("no revision %s of %s" % (version, edit))


def _overlap(a0, a1, b0, b1):
    return a0 <= b1 and b0 <= a1


def _box_hit(box, region):
    if not box or not region:
        return False
    x, y, w, h = region
    return _overlap(box[0], box[2], x, x + w) and _overlap(box[1], box[3], y, y + h)


def context(edit, rev, f0, f1, region=None, side=None):
    """What is on screen and in the mix between frames f0 and f1 of a revision."""
    from . import spec, entities
    raw_pointers = {}
    try:
        raw_pointers = {e["id"]: entities.text_pointer(p) for _, p, e in entities.walk(json.loads(Path(edit).read_text())) if e.get("id")}
    except (OSError, ValueError): pass
    side = sidecar(rev["file"]) if side is None else side
    fps = None
    try:
        E = spec.load(str(edit))
        fps = E["canvas"]["fps"]
    except (OSError, ValueError, KeyError):
        E = {"shots": [], "audio": {}}
    fps = fps or 25
    shots_side = side.get("shots") or []
    by_name = {s.get("name"): k for k, s in enumerate(E.get("shots", []))}
    by_id = {s["id"]: k for k, s in enumerate(E.get("shots", [])) if s.get("id")}
    shots = []
    for s in shots_side:
        a, b = s["start"], s["start"] + s["frames"] - 1
        if not _overlap(a, b, f0, f1):
            continue
        k = by_id.get(s["id"]) if s.get("id") else by_name.get(s["name"])
        shot = E["shots"][k] if k is not None else {}
        lo, hi = max(f0, a) - a, min(f1, b) - a
        layers = []
        for j, L in enumerate(shot.get("layers", [])):
            ls, le = L.get("start", 0), L.get("end", s["frames"])
            if not _overlap(ls, le - 1, lo, hi):
                continue
            label = L.get("text") or (" ".join(L["words"]) if L.get("words") else None) or L.get("recipe") or L["type"]
            layers.append({"id": L.get("id"), "id_pointer": "id:" + L["id"] if L.get("id") else None, "pointer": raw_pointers.get(L["id"]) if L.get("id") else "shots[%d].layers[%d]" % (k, j), "type": L["type"], "label": str(label)[:60],
                           "frames": [ls, min(le, s["frames"])]})
        if shot.get("recipe"):
            layers.insert(0, {"pointer": "shots[%d].recipe" % k, "type": "recipe", "label": shot["recipe"]})
        shots.append({"id": shot.get("id"), "id_pointer": "id:" + shot["id"] if shot.get("id") else None, "pointer": "shots[%d]" % k if k is not None else None, "name": s["name"],
                      "note": shot.get("note"), "edit_frames": [a, b], "shot_frames": [lo, hi],
                      "source": shot.get("source"), "in_s": shot.get("in_s"),
                      "fx": [e.get("type") for e in shot.get("fx", [])],
                      "post": [e.get("type") for e in shot.get("post", [])],
                      "transition": (shot.get("transition") or {}).get("type"), "layers": layers})
    text_hits = []
    for t in side.get("text_reading") or []:
        if t.get("cut_in") is not None and t.get("cut_out") is not None and not _overlap(t["cut_in"], t["cut_out"], f0, f1):
            continue
        if region and _box_hit(t.get("box"), region):
            text_hits.append({"shot": t["shot"], "text": t["text"], "box": t["box"], "font_px_1080": t.get("font_px_1080"),
                              "readable_s": t.get("readable_s")})
    t0, t1 = f0 / fps, (f1 + 1) / fps
    starts = {s["name"]: s["start"] for s in shots_side if not s.get("id")}
    starts.update({E["shots"][by_id[s["id"]]]["name"]: s["start"] for s in shots_side if s.get("id") in by_id})
    cues = []
    for k, e in enumerate((E.get("audio") or {}).get("sfx", [])):
        shot = e.get("shot")
        if shot is not None and shot not in starts:
            continue  # A partial revision contains only its selected shots.
        at = (starts.get(shot, 0) + e.get("frame", 0)) / fps
        if t0 - 0.5 <= at <= t1 + 0.5:
            cues.append({"id": e.get("id"), "id_pointer": "id:" + e["id"] if e.get("id") else None, "pointer": "audio.sfx[%d]" % k, "sound": e.get("type") or e.get("sample") or e.get("file"),
                         "at_s": round(at, 3), "gain_db": e.get("gain_db")})
    critic = []
    report = rev.get("critic_report")
    if report and Path(report).is_file():
        try:
            rep = json.loads(Path(report).read_text())
            for m in (rep.get("detail") or {}).get("review_moments", []):
                if f0 - fps <= m.get("frame", -10 ** 9) <= f1 + fps:
                    critic.append({"moment": m.get("reason"), "frame": m.get("frame")})
            for c in rep.get("checks", []):
                if c["status"] in ("WARN", "FAIL") and _mentions(c, t0, t1):
                    critic.append({"check": c["id"], "status": c["status"], "message": c["message"][:240]})
        except (OSError, ValueError, KeyError):
            pass
    return {"fps": fps, "time_s": [round(t0, 3), round(t1, 3)], "shots": shots, "text_under_region": text_hits,
            "sfx_near": cues, "critic": critic}


def _mentions(check, t0, t1):
    """Does a critic message name a time inside the window (e.g. 'at 3.60s')?"""
    import re
    for m in re.finditer(r"(\d+\.\d+)\s?s\b", check.get("message", "")):
        if t0 - 0.25 <= float(m.group(1)) <= t1 + 0.25:
            return True
    return False


def _clean_drawing(drawing):
    """Strokes drawn on the picture: [{"tool": "pen"|"arrow", "points": [[x, y], ...]}] in frame fractions."""
    if not drawing:
        return None
    if not isinstance(drawing, list) or len(drawing) > 60:
        raise ValueError("drawing is a list of at most 60 strokes")
    out = []
    for st in drawing:
        tool = st.get("tool", "pen") if isinstance(st, dict) else None
        pts = st.get("points") if isinstance(st, dict) else None
        if tool not in TOOLS or not isinstance(pts, list) or len(pts) < 2 or len(pts) > 2000:
            raise ValueError("each stroke needs a tool (%s) and 2-2000 points" % "/".join(TOOLS))
        pts = [[round(min(1, max(0, float(x))), 4), round(min(1, max(0, float(y))), 4)] for x, y in pts]
        if tool == "arrow":
            pts = [pts[0], pts[-1]]
        out.append({"tool": tool, "points": pts})
    return out


def _bbox(drawing, pad=0.03):
    xs = [p[0] for st in drawing for p in st["points"]]
    ys = [p[1] for st in drawing for p in st["points"]]
    x0, y0 = max(0, min(xs) - pad), max(0, min(ys) - pad)
    x1, y1 = min(1, max(xs) + pad), min(1, max(ys) + pad)
    return [round(x0, 4), round(y0, 4), round(max(0.04, x1 - x0), 4), round(max(0.04, y1 - y0), 4)]


def _draw_strokes(d, drawing, size, color=(255, 92, 40)):
    import math
    w = max(4, int(size[0] / 90))
    for st in drawing or []:
        pts = [(x * size[0], y * size[1]) for x, y in st["points"]]
        d.line(pts, fill=color, width=w, joint="curve")
        if st["tool"] == "arrow":
            (x0, y0), (x1, y1) = pts[0], pts[-1]
            a = math.atan2(y1 - y0, x1 - x0)
            L = w * 5
            for s in (2.6, -2.6):
                d.line([(x1, y1), (x1 + L * math.cos(a + s), y1 + L * math.sin(a + s))], fill=color, width=w)


def _still(rev, frame, region, out, drawing=None):
    """Full frame (with the region boxed and any drawing) and, for a region, a crop of it."""
    from PIL import Image, ImageDraw
    from . import media
    info = media.probe(rev["file"])["video"]
    w, h = info["width"], info["height"]
    scale = min(1.0, 720.0 / h)
    size = (int(w * scale) // 2 * 2, int(h * scale) // 2 * 2)
    got = media.grab(rev["file"], info["fps_str"], [frame], size)
    if frame not in got:
        return None, None
    im = Image.fromarray(got[frame])
    crop_path = None
    if region:
        x, y, rw, rh = region
        box = [x * size[0], y * size[1], (x + rw) * size[0], (y + rh) * size[1]]
        crop = Image.fromarray(media.grab(rev["file"], info["fps_str"], [frame], (w, h))[frame]).crop(
            [int(x * w), int(y * h), int((x + rw) * w), int((y + rh) * h)])
        crop_path = out.with_name(out.stem + "-crop.jpg")
        crop.save(crop_path, quality=90)
        if drawing:  # the crop carries the drawing too, at full resolution
            _draw_strokes(ImageDraw.Draw(crop), [{"tool": st["tool"], "points": [[(px - x) / rw, (py - y) / rh]
                          for px, py in st["points"]]} for st in drawing], crop.size)
            crop.save(crop_path, quality=90)
        d = ImageDraw.Draw(im)
        if not drawing:
            for k in range(3):
                d.rectangle([box[0] - k, box[1] - k, box[2] + k, box[3] + k], outline=(255, 64, 160))
    if drawing:
        _draw_strokes(ImageDraw.Draw(im), drawing, size)
    im.save(out, quality=88)
    return str(out), str(crop_path) if crop_path else None


def add(edit, text, start_frame, end_frame=None, region=None, kind=None, version=None, author="you",
        drawing=None, keep=False, now=None):
    """A note asking for a change, or with keep=True one asking that this range stays as it is.

    now: {"file", "shots"} of the live preview, for a note on the edit as it stands rather than on a render."""
    if not str(text).strip():
        raise ValueError("a note needs text")
    drawing = _clean_drawing(drawing)
    if now is not None:
        if keep:
            raise ValueError("Keep needs a rendered version, so there is something to compare later renders with")
        rev, side = {"version": 0, "file": now["file"]}, {"shots": now["shots"]}
    else:
        rev = _revision(edit, version)
        side = sidecar(rev["file"])
    total = sum(s["frames"] for s in side.get("shots", [])) or None
    f0 = int(start_frame)
    f1 = int(end_frame if end_frame is not None else start_frame)
    f0, f1 = min(f0, f1), max(f0, f1)
    if f0 < 0 or (total and f1 >= total):
        raise ValueError("frames must be inside the render (0-%s)" % ((total or 1) - 1))
    if region is not None:
        region = [round(min(1, max(0, float(v))), 4) for v in region]
        if len(region) != 4 or region[2] <= 0 or region[3] <= 0:
            raise ValueError("region is [x, y, w, h] as fractions of the frame")
    elif drawing:
        region = _bbox(drawing)
    if kind is not None and kind not in KINDS:
        raise ValueError("kind must be one of %s" % (KINDS,))
    ctx = context(edit, rev, f0, f1, region, side)
    anchor, best = None, 0
    for s in side.get("shots", []):  # the shot holding most of the range carries the note
        cover = min(f1, s["start"] + s["frames"] - 1) - max(f0, s["start"]) + 1
        if cover > best:
            best = cover
            anchor = {"shot_id": s.get("id"), "shot": s["name"], "shot_frames": [f0 - s["start"], f1 - s["start"]]}
    with _locked(edit) as data:
        nid = max([n["id"] for n in data["notes"]] + [0]) + 1
        _, still_dir = paths(edit)
        still_dir.mkdir(exist_ok=True)
        still, crop = _still(rev, (f0 + f1) // 2, region, still_dir / ("%03d.jpg" % nid), drawing)
        note = {"id": nid, "created_at": _now(), "author": author, "status": "open", "kind": kind,
                "intent": "keep" if keep else "change",
                "text": str(text).strip(), "revision": rev["version"], "video": rev["file"],
                "frames": [f0, f1], "region": region, "drawing": drawing, "anchor": anchor, "context": ctx,
                "still": still, "crop": crop, "thread": []}
        data["notes"].append(note)
    return note


def update(edit, nid, status=None, reply=None, text=None, author="agent", kind=None):
    with _locked(edit) as data:
        note = next((n for n in data["notes"] if n["id"] == int(nid)), None)
        if note is None:
            raise ValueError("no note %s" % nid)
        revs = revisions(edit)
        latest = revs[-1]["version"] if revs else None
        if status is not None:
            if status not in STATUSES + ("deleted",):
                raise ValueError("status must be one of %s" % (STATUSES,))
            note["status"] = status
            if status == "resolved":
                note["resolved_in"] = latest
        if text is not None:
            note["text"] = str(text).strip()
        if kind is not None:
            note["kind"] = kind if kind in KINDS else None
        if reply:
            note["thread"].append({"author": author, "at": _now(), "text": str(reply).strip(), "revision": latest})
        data["notes"] = [n for n in data["notes"] if n["status"] != "deleted"]
        return note


def remap(note, side):
    """Where a note's frames fall in another revision, by its shot anchor."""
    anchor = note.get("anchor")
    if not anchor:
        return note["frames"], "same frames (no shot anchor)"
    for s in side.get("shots", []):
        if (s.get("id") == anchor["shot_id"]) if anchor.get("shot_id") else (s["name"] == anchor["shot"]):
            a, b = anchor["shot_frames"]
            total = sum(x["frames"] for x in side.get("shots", []))
            return [max(0, s["start"] + a), min(total - 1, s["start"] + b)], None
    return None, "shot '%s' is no longer in this revision" % anchor["shot"]


def is_keep(note):
    return note.get("intent") == "keep"


def open_changes(notes_):
    return [n for n in notes_ if n.get("status") == "open" and not is_keep(n)]


_KEEP_CACHE = {}


def keep_check(edit, note, rev=None):
    """Did a later revision change a range the person asked to keep? Compares the middle frame of
    the kept range (inside its region, if any) between the note's revision and `rev` (default: the
    latest), found by the note's shot anchor."""
    import numpy as np
    from . import media
    revs = revisions(edit)
    if not revs:
        return None
    rev = rev or revs[-1]
    base = next((r for r in revs if r["version"] == note["revision"]), None)
    if base is None or rev["version"] == note["revision"]:
        return {"version": rev["version"], "status": "same revision"}
    key = (str(rev["file"]), os.path.getmtime(rev["file"]), note["id"], tuple(note["frames"]))
    if key in _KEEP_CACHE:
        return _KEEP_CACHE[key]
    now, why = remap(note, sidecar(rev["file"]))
    if now is None:
        out = {"version": rev["version"], "status": "gone", "message": why}
    else:
        def frame(r, f):
            info = media.probe(r["file"])["video"]
            size = (160, int(160 * info["height"] / info["width"]) // 2 * 2)
            got = media.grab(r["file"], info["fps_str"], [f], size)
            return got.get(f)
        a = frame(base, sum(note["frames"]) // 2)
        b = frame(rev, sum(now) // 2)
        if a is None or b is None:
            out = {"version": rev["version"], "status": "unknown", "message": "could not read the frames"}
        else:
            if note.get("region"):
                x, y, w, h = note["region"]
                H, W = a.shape[:2]
                sl = (slice(int(y * H), max(int(y * H) + 1, int((y + h) * H))),
                      slice(int(x * W), max(int(x * W) + 1, int((x + w) * W))))
                a, b = a[sl], b[sl]
            diff = float(np.abs(a.astype(np.float32) - b.astype(np.float32)).mean())
            out = {"version": rev["version"], "status": "changed" if diff > KEEP_DIFF else "kept",
                   "diff": round(diff, 2), "frames": now}
    _KEEP_CACHE[key] = out
    return out


def asks(edit):
    store, _ = paths(edit)
    try:
        return json.loads(store.read_text()).get("asks", [])
    except (OSError, ValueError):
        return []


def ask(edit, text, author="agent", note=None):
    """A question for the person; the review page shows it until they answer."""
    if not str(text).strip():
        raise ValueError("a question needs text")
    with _locked(edit) as data:
        rows = data.setdefault("asks", [])
        aid = max([q["id"] for q in rows] + [0]) + 1
        q = {"id": aid, "text": str(text).strip(), "author": author, "at": _now(), "note": note,
             "answer": None, "answered_at": None}
        rows.append(q)
        return q


def answer(edit, aid, text, author="you"):
    if not str(text).strip():
        raise ValueError("an answer needs text")
    with _locked(edit) as data:
        q = next((q for q in data.get("asks", []) if q["id"] == int(aid)), None)
        if q is None:
            raise ValueError("no question %s" % aid)
        q.update(answer=str(text).strip(), answered_at=_now(), answered_by=author)
        return q


def markdown(edit, notes):
    """Notes as instructions an agent can act on."""
    from . import verdicts
    judgments=verdicts.view(edit,bind=False)["verdicts"]
    unavailable=[r for r in revisions(edit,True) if not r["media_available"]]
    try:
        from . import desk
        mine = [r for r in desk.Desk().hand_edits(edit) if not r.get("undone")][-6:]
    except (OSError, ValueError):
        mine = []
    if not notes and not asks(edit) and not unavailable and not judgments and not mine:
        return "No notes for %s." % edit
    revs = revisions(edit)
    latest = revs[-1] if revs else None
    side = sidecar(latest["file"]) if latest else {}
    lines = ["# Review notes for %s" % Path(edit).name, ""]
    if judgments:
        lines += ["## Person verdicts (scoped; critic failures still apply)", ""]
        for v in judgments:
            lines.append("- v%04d %s / %s / %s: %s (%s)"%(v["revision"],v["target"]["shot_id"] or "revision",v["scope"],v["decision"],v["state"],v["reason"]))
        lines.append("")
    if unavailable:
        lines += ["Unavailable revision media: "+", ".join("v%04d (%s)"%(r["version"],r["media_state"]) for r in unavailable), ""]
    if latest:
        lines += ["Latest render: v%04d (%s)" % (latest["version"], latest["file"]), ""]
    if mine:
        lines += ["## Changed by the person, by hand", "",
                  "These are already in the edit file. Read it again before changing it, and don't undo them.", ""]
        lines += ["- %s" % i["text"] for r in mine for i in r["items"][:6]] + [""]
    qs = asks(edit)
    if qs:
        lines.append("## Your questions")
        for q in qs:
            lines.append("- Q%d: %s -> %s" % (q["id"], q["text"], "answer: " + q["answer"] if q.get("answer")
                                              else "not answered yet (ask again later, don't guess)"))
        lines.append("")
    keeps = [n for n in notes if is_keep(n) and n["status"] == "open"]
    if keeps:
        lines += ["## Keep: the person asked for these to stay as they are", "",
                  "Don't change these ranges unless a change note asks you to. Each is checked against the "
                  "latest render.", ""]
    notes = keeps + [n for n in notes if n not in keeps]
    for n in notes:
        ctx = n.get("context") or {}
        fps = ctx.get("fps", 25)
        f0, f1 = n["frames"]
        where = "frame %d (%.2f s)" % (f0, f0 / fps) if f0 == f1 else \
            "frames %d-%d (%.2f-%.2f s)" % (f0, f1, f0 / fps, (f1 + 1) / fps)
        label = "KEEP" if is_keep(n) else n["status"]
        lines.append("## Note %d [%s]%s: %s" % (n["id"], label, " (%s)" % n["kind"] if n.get("kind") else "", n["text"]))
        lines.append("- Where: %s of %s%s" % (where, "v%04d" % n["revision"] if n["revision"] else "the edit as it stood (live preview)", ", region x=%.2f y=%.2f w=%.2f h=%.2f of the frame"
                                                % tuple(n["region"]) if n.get("region") else ""))
        if latest and latest["version"] != n["revision"]:
            now, why = remap(n, side)
            lines.append("- In v%04d: %s" % (latest["version"], why or "frames %d-%d" % tuple(now)))
            if is_keep(n) and n["status"] == "open":
                kc = keep_check(edit, n, latest) or {}
                if kc.get("status") == "changed":
                    lines.append("- Keep check: CHANGED in v%04d (mean difference %.1f). Put it back unless a "
                                 "change note asked for this." % (latest["version"], kc["diff"]))
                elif kc.get("status") == "kept":
                    lines.append("- Keep check: unchanged in v%04d (mean difference %.1f)" % (latest["version"], kc["diff"]))
                elif kc.get("message"):
                    lines.append("- Keep check: %s" % kc["message"])
        if n.get("drawing"):
            lines.append("- The person drew on the frame (%s); look at the still." %
                         ", ".join(sorted({"%d %s stroke(s)" % (sum(1 for x in n["drawing"] if x["tool"] == t), t)
                                           for t in TOOLS if any(x["tool"] == t for x in n["drawing"])})))
        for s in ctx.get("shots", []):
            lines.append("- Shot `%s` (%s), its frames %d-%d%s" % (s["name"], s["pointer"], s["shot_frames"][0],
                         s["shot_frames"][1], ': "%s"' % s["note"] if s.get("note") else ""))
            for L in s.get("layers", []):
                lines.append("  - layer %s: %s `%s`" % (L["pointer"], L["type"], L["label"]))
        for t in ctx.get("text_under_region", []):
            lines.append("- Text under the region: `%s` (%.0f px at 1080 wide)" % (t["text"], t.get("font_px_1080") or 0))
        for c in ctx.get("sfx_near", []):
            lines.append("- Sound %s: %s at %.2f s" % (c["pointer"], c["sound"], c["at_s"]))
        for c in ctx.get("critic", []):
            lines.append("- Critic: %s" % (c.get("message") and "%s %s: %s" % (c["status"], c["check"], c["message"])
                                           or "review moment, %s" % c.get("moment")))
        if n.get("still"):
            lines.append("- Still: %s%s" % (n["still"], " (crop: %s)" % n["crop"] if n.get("crop") else ""))
        for r in n.get("thread", []):
            lines.append("- %s: %s" % (r["author"], r["text"]))
        lines.append("")
    lines.append("Fix each open note, render a new revision, then mark it: "
                 "`./studio notes %s --resolve ID --reply \"what changed\"`." % edit)
    return "\n".join(lines)


AGENT_SCHEMA = "studio.notes.agent/1"


def _command(stage, args, when="After inspecting the note and protecting KEEP ranges"):
    import shlex
    args = [str(a) for a in args]
    return {"stage": stage, "argv": args, "command": shlex.join(args), "when": when}


def agent_view(edit, rows=None):
    """Add actionable context without changing saved notes or the legacy JSON array.

    Pointers are candidates in the current edit, never instructions to change every
    nearby item. Missing anchors and unanswered questions explicitly block action.
    """
    import copy
    from . import guide, spec, policy, verdicts
    edit = str(Path(edit).resolve())
    rows = copy.deepcopy(rows if rows is not None else [n for n in load(edit) if n["status"] == "open"])
    revs = revisions(edit)
    latest = revs[-1] if revs else None
    side = sidecar(latest["file"]) if latest else {}
    try:
        E = spec.load(edit)
    except (OSError, ValueError, KeyError):
        E = {}
    questions = asks(edit)
    waiting = any(not q.get("answer") for q in questions)
    for n in rows:
        keep = is_keep(n)
        frames, why = remap(n, side) if latest else (None, "No completed render")
        # Without an anchor, a changed revision cannot locate the note reliably.
        if latest and latest["version"] != n["revision"] and not n.get("anchor"):
            frames, why = None, "No shot anchor for this older revision"
        if frames and (frames[0] > frames[1] or frames[0] < 0):
            frames, why = None, "Anchored range no longer fits the shot"
        ctx = context(edit, latest, *frames, n.get("region")) if latest and frames and E else {}
        pointers = []
        for sh in ctx.get("shots", []):
            if sh.get("pointer"):
                pointers.append(sh.get("id_pointer") or sh["pointer"])
            pointers.extend(L.get("id_pointer") or L["pointer"] for L in sh.get("layers", []) if L.get("pointer"))
        pointers.extend(c.get("id_pointer") or c["pointer"] for c in ctx.get("sfx_near", []) if c.get("pointer"))
        mapped = bool(frames and ctx.get("shots") and all(sh.get("pointer") for sh in ctx["shots"]))
        actionable = n.get("status") == "open" and not keep and mapped and not waiting
        todo = {"actionable": actionable, "pointers": list(dict.fromkeys(pointers)) if not keep and mapped else [],
                "pointer_policy": "Candidates only: inspect context before choosing what to change.",
                "mapping": "current" if mapped and latest["version"] == n["revision"] else "remapped" if mapped else "unmapped",
                "mapping_message": why or ("Matched by shot name; inspect current edit indices before changing." if mapped else "Shot is missing from the current edit or render."),
                "frames": frames, "context": ctx,
                "suggested_moves": guide.suggest(n["text"]) if not keep and mapped else [],
                "verify": [], "resolve": None,
                "needs_human_review": "Text context cannot verify appearance, pacing or the sound of the mix. Inspect stills and ask the person to check the export by eye and ear."}
        if keep:
            todo["mapping_message"] = "KEEP: protect this range; only the person releases it. " + todo["mapping_message"]
        elif waiting:
            todo["mapping_message"] = "Wait for unanswered questions; do not guess. " + todo["mapping_message"]
        if actionable:
            root = Path(edit).parent / "out" / ("review-note-%s" % n["id"])
            video = str(root.with_suffix(".mp4"))
            caption = "Review note %s: %s" % (n["id"], " ".join(n["text"].split()))
            frame_list = ",".join(str(f) for f in sorted(set(frames + [sum(frames) // 2])))
            todo["verify"] = [
                _command("check", ["./studio", "check", edit]),
                _command("stills", ["./studio", "render", edit, "--out", str(root) + "-stills", "--scale", "0.5", "--stills", frame_list], "Before and after the change, inspect these matched stills."),
                _command("render", ["./studio", "render", edit, "--out", video, "--note", caption], "After check and still review pass; planning files are required."),
                _command("critic", ["./studio", "critic", video, "--out", str(root) + "-critic", "--profile", policy.resolve(E)[0]]
                         + (["--bpm", E["bpm"]] if E.get("bpm") else [])
                         + (["--platform", E["platform"]] if E.get("platform") else []), "After render; fix FAILs and unjustified WARNs, open both critic sheets.")]
            todo["resolve"] = _command("resolve", ["./studio", "notes", edit, "--resolve", n["id"], "--reply", "REPLACE_WITH_CHANGE_AND_MEASURED_RESULTS"],
                                        "Only after verification passes and required visual/audio review; replace the reply placeholder with actual changes and measurements. Never run automatically.")
            todo["resolve"]["requires_reply"] = True
        n["todo"] = todo
    actionable = [n for n in rows if n["todo"]["actionable"]]
    next_command = None
    if waiting:
        next_command = _command("wait", ["./studio", "notes", edit, "--agent-json"], "Read again after the person answers; do not change the edit while waiting.")["command"]
    elif actionable:
        moves = actionable[0]["todo"]["suggested_moves"]
        next_command = _command("guide", ["./studio", "guide", moves[0]["move"]])["command"] if moves else _command("check", ["./studio", "check", edit])["command"]
    elif any(n.get("status") == "open" and not is_keep(n) for n in rows):
        next_command = _command("inspect", ["./studio", "notes", edit], "Inspect unmapped anchors before editing.")["command"]
    return {"schema": AGENT_SCHEMA, "edit": edit, "latest_revision": latest["version"] if latest else None,
            "human_verdicts":verdicts.view(edit,bind=False)["verdicts"],
            "unavailable_revisions":[{'version':r['version'],'media_state':r['media_state']} for r in revisions(edit,True) if not r['media_available']],
            "notes": rows, "questions": questions, "next_command": next_command,
            "visual_review": "Inspect stills and both critic sheets. Text describes available context, not visual or audio correctness."}


def brief(edit, rows=None):
    """Bounded text with explicit omissions; never hides the existence of protections."""
    import shlex
    data = agent_view(edit, rows)
    notes_ = data["notes"]
    keeps = [n for n in notes_ if is_keep(n) and n["status"] == "open"]
    changes = [n for n in notes_ if n not in keeps]
    pending = [q for q in data["questions"] if not q.get("answer")]
    def short(text, limit=200):
        text = " ".join(str(text).split())
        return text if len(text) <= limit else text[:limit - 1] + "…"
    lines = ["Review: " + short(data["edit"]),
             "%d KEEP protections; %d unanswered questions; %d notes total." % (len(keeps), len(pending), len(notes_)),
             "Full context/commands: " + shlex.join(["./studio", "notes", data["edit"], "--agent-json", "--all"]),
             "Protect KEEP ranges. Wait for unanswered questions. Inspect stills; human eyes/ears verify the export."]
    if data["human_verdicts"]:
        lines.append("%d scoped person verdicts; see --agent-json for current/stale status. Critic failures still apply."%len(data["human_verdicts"]))
    omitted_q = 0
    for q in data["questions"]:
        if len(lines) >= 12:
            omitted_q += 1
            continue
        lines.append("Q%s: %s -> %s" % (q["id"], short(q["text"]), short(q.get("answer") or "WAIT: unanswered")))
    omitted_keep = omitted_notes = 0
    for n in keeps + changes:
        t = n["todo"]
        block = ["Note %s [%s] %s" % (n["id"], "KEEP" if is_keep(n) else n["status"], short(n["text"])),
                 "  %s; frames %s; pointers: %s" % (t["mapping"], t["frames"], short(", ".join(t["pointers"]) or "none")),
                 "  " + short(t["mapping_message"])]
        if t["actionable"]:
            block.append("  Moves (advisory): %s. Verify check → matched stills → render --note → critic; resolve only after passing review with measured reply." %
                         (", ".join(m["move"] for m in t["suggested_moves"]) or "none"))
        if len(lines) + len(block) > 38:
            if is_keep(n):
                omitted_keep += 1
            else:
                omitted_notes += 1
        else:
            lines.extend(block)
    if omitted_keep or omitted_notes or omitted_q:
        lines.append("OMITTED: %d KEEP, %d other notes, %d questions. Read full context above before acting." % (omitted_keep, omitted_notes, omitted_q))
    lines.append("Next: " + (data["next_command"] or "No actionable notes."))
    return "\n".join(lines)
