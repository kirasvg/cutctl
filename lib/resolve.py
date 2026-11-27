"""Hand a rendered edit to DaVinci Resolve as an editable timeline.

Splits the render into one ProRes clip per shot (named after the shot), writes a CMX3600 EDL
that any NLE can import, and, when the Resolve AI Bridge is running, builds a new timeline
in the open project: shots on V1, score / sound design / location on separate audio tracks,
a marker per shot carrying its note. It never changes existing timelines and never renders.
"""
import os
import re
import subprocess
import sys
import time
import uuid

from . import media

BRIDGE = os.environ.get("STUDIO_RESOLVE_BRIDGE", os.path.expanduser("~/.resolve-ai-bridge"))
STEMS = [("score", "Score"), ("sfx", "Sound design"), ("location", "Location sound")]
COLORS = ["Pink", "Purple", "Teal", "Orange", "Yellow", "Navy", "Lime", "Tan"]


def _safe(name):
    return re.sub(r'[\\/:*?"<>|]+', "-", name).strip() or "shot"


def _tc(frame, fps):
    f = int(round(fps))
    h, rem = divmod(frame, 3600 * f)
    m, rem = divmod(rem, 60 * f)
    s, fr = divmod(rem, f)
    return "%02d:%02d:%02d:%02d" % (h, m, s, fr)


def split(E, video, out_dir):
    """One ProRes 422 HQ clip per shot, cut on exact frames. Returns [(shot, path, start, frames)]."""
    fps = E["canvas"]["fps"]
    shots = E["shots"]
    starts, g = [], 0
    for s in shots:
        starts.append(g)
        g += s["frames"]
    info = media.probe(video)
    have = info["video"]["frames"] or int(round(info["video"]["duration"] * fps))
    if have != g:
        sys.exit("studio: %s has %d frames but the edit has %d. Render the whole edit first." % (video, have, g))
    os.makedirs(out_dir, exist_ok=True)
    tmp = os.path.join(out_dir, "_seg%03d.mov")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-nostdin", "-i", video, "-an", "-map", "0:v:0",
                    "-vf", "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv",
                    "-c:v", "prores_ks", "-profile:v", "3", "-pix_fmt", "yuv422p10le", "-vendor", "apl0",
                    "-f", "segment", "-segment_frames", ",".join(str(s) for s in starts[1:]),
                    "-reset_timestamps", "1", tmp], check=True)
    out = []
    for k, s in enumerate(shots):
        src = tmp % k
        dst = os.path.join(out_dir, "%02d - %s.mov" % (k + 1, _safe(s["name"])))
        os.replace(src, dst)
        n = media.probe(dst)["video"]["frames"]
        if n != s["frames"]:
            sys.exit("studio: split error, '%s' has %s frames, expected %d" % (dst, n, s["frames"]))
        out.append((s, dst, starts[k], s["frames"]))
    return out


def edl(E, clips, path, title):
    fps = E["canvas"]["fps"]
    rec0 = 3600 * int(round(fps))  # timelines conventionally start at 01:00:00:00
    lines = ["TITLE: %s" % title, "FCM: NON-DROP FRAME", ""]
    for k, (s, p, start, n) in enumerate(clips, 1):
        lines.append("%03d  AX       V     C        %s %s %s %s" % (
            k, _tc(0, fps), _tc(n, fps), _tc(rec0 + start, fps), _tc(rec0 + start + n, fps)))
        lines.append("* FROM CLIP NAME: %s" % os.path.basename(p))
        if s.get("note"):
            lines.append("* COMMENT: %s" % s["note"])
        lines.append("")
    with open(path, "w") as f:
        f.write("\n".join(lines))
    return path


class _Bridge(object):
    """Connection to Resolve through the Resolve AI Bridge (Lua worker inside Resolve)."""

    def __enter__(self):
        if not os.path.isdir(os.path.join(BRIDGE, "bridge")):
            raise RuntimeError("Resolve AI Bridge not found at %s" % BRIDGE)
        sys.path.insert(0, BRIDGE)
        from bridge.lua_transport import LuaClient, _Proxy
        from bridge.lifecycle import WorkerLock
        self.conn = LuaClient(timeout=170)
        self.lock = WorkerLock(self.conn.home.with_name(self.conn.home.name + ".lua-operation"))
        if not self.lock.acquire():
            raise RuntimeError("the Resolve bridge is busy with another operation")
        try:
            self.conn.health()
        except Exception:
            self.lock.release()
            raise RuntimeError("Resolve is not answering. In Resolve choose Workspace > Scripts > "
                               "Resolve AI Bridge > Start AI Bridge (Lua), then run this again.")
        self.conn.transaction = uuid.uuid4().hex
        self.conn.request("begin_operation", {"deadline": self.conn.deadline})
        return _Proxy(self.conn, "resolve")

    def __exit__(self, *exc):
        try:
            self.conn.deadline = time.time() + 3
            self.conn.request("finish_operation")
        finally:
            self.lock.release()
        return False


def _ok(v, what):
    if not v:
        raise RuntimeError("Resolve refused: " + what)
    return v


def review_markers(edit, video):
    """Open review notes placed on this render: [(frame, color, name, text, duration)].

    Change notes are red, keep notes green; each sits at its shot's position in this render."""
    if not edit:
        return []
    from . import notes
    side = notes.sidecar(video)
    out = []
    for n in notes.load(edit):
        if n.get("status") != "open":
            continue
        frames, _ = notes.remap(n, side)
        if frames is None:
            continue
        keep = notes.is_keep(n)
        out.append((frames[0], "Green" if keep else "Red", ("Keep #%d" if keep else "Note #%d") % n["id"],
                    n["text"], max(1, frames[1] - frames[0] + 1)))
    return out


def build(E, clips, stems, name, log=print, markers=()):
    """Create a new timeline `name` in the open Resolve project. Returns a verification dict."""
    W, H, fps = E["canvas"]["width"], E["canvas"]["height"], E["canvas"]["fps"]
    total = sum(n for _, _, _, n in clips)
    with _Bridge() as r:
        pm = r.GetProjectManager()
        p = _ok(pm.GetCurrentProject(), "no project is open")
        names = {p.GetTimelineByIndex(i).GetName() for i in range(1, p.GetTimelineCount() + 1)}
        if name in names:
            raise RuntimeError("a timeline called '%s' already exists in project '%s'. Pass --name with a new "
                               "name; existing timelines are never changed." % (name, p.GetName()))
        pool = p.GetMediaPool()
        root = pool.GetRootFolder()
        folder = pool.AddSubFolder(root, name) or root
        pool.SetCurrentFolder(folder)
        files = [c[1] for c in clips] + [path for _, path, _ in stems]
        items = _ok(pool.ImportMedia(files), "importing media")
        by = {os.path.basename(i.GetClipProperty("File Path")): i for i in items}
        missing = [os.path.basename(f) for f in files if os.path.basename(f) not in by]
        if missing:
            raise RuntimeError("Resolve did not import: %s" % ", ".join(missing))
        t = _ok(pool.CreateEmptyTimeline(name), "creating the timeline")
        _ok(p.SetCurrentTimeline(t), "opening the timeline")
        t.SetSetting("useCustomSettings", "1")
        if H > W:
            t.SetSetting("timelineUseVerticalResolution", "1")
        t.SetSetting("timelineResolutionWidth", str(W))
        t.SetSetting("timelineResolutionHeight", str(H))
        t.SetSetting("timelineFrameRate", "%g" % fps)
        while t.GetTrackCount("audio") < len(stems):
            t.AddTrack("audio", "stereo")
        t.SetTrackName("video", 1, "Shots")
        for k, (label, _, _) in enumerate(stems, 1):
            t.SetTrackName("audio", k, label)
        t0 = t.GetStartFrame()
        req = [{"mediaPoolItem": by[os.path.basename(path)], "startFrame": 0, "endFrame": n, "mediaType": 1,
                "trackIndex": 1, "recordFrame": t0 + start} for _, path, start, n in clips]
        _ok(pool.AppendToTimeline(req), "placing the shots")
        # No start/end frames for audio: Resolve reads those in the clip's own frame rate (often 24),
        # which stretched an 8.4 s stem to 8.7 s on a 25 fps timeline. The stems are exactly edit length.
        areq = [{"mediaPoolItem": by[os.path.basename(path)], "mediaType": 2,
                 "trackIndex": k, "recordFrame": t0} for k, (_, path, _) in enumerate(stems, 1)]
        if areq:
            _ok(pool.AppendToTimeline(areq), "placing the audio stems")
        v = sorted(t.GetItemListInTrack("video", 1) or [], key=lambda x: x.GetStart())
        for k, (x, (s, _, start, _)) in enumerate(zip(v, clips)):
            x.SetClipColor(COLORS[k % len(COLORS)])
            t.AddMarker(start, "Blue", s["name"], s.get("note", ""), 1)
        used = {start for _, _, start, _ in clips}
        for frame, color, title, text, dur in markers:  # Resolve keeps one marker per frame
            while frame in used:
                frame += 1
            used.add(frame)
            t.AddMarker(frame, color, title, text, dur)
        _ok(pm.SaveProject(), "saving the project")
        got = [(x.GetStart() - t0, x.GetDuration()) for x in v]
        want = [(start, n) for _, _, start, n in clips]
        audio = {label: [(x.GetStart() - t0, x.GetDuration()) for x in (t.GetItemListInTrack("audio", k) or [])]
                 for k, (label, _, _) in enumerate(stems, 1)}
        settings = {k: t.GetSetting(k) for k in ("timelineResolutionWidth", "timelineResolutionHeight",
                                                 "timelineFrameRate")}
        try:
            fps_ok = abs(float(settings["timelineFrameRate"]) - fps) < 0.01
        except (TypeError, ValueError):
            fps_ok = False
        return {"project": p.GetName(), "timeline": name, "settings": settings,
                "shots_placed_match": got == want, "shots": got, "audio": audio,
                "frame_rate_ok": fps_ok,
                "length_frames": t.GetEndFrame() - t0}


def _rt(v, fps):
    return {"OTIO_SCHEMA": "RationalTime.1", "rate": float(fps), "value": float(v)}


def otio(E, clips, stems, path, title, markers=()):
    """OpenTimelineIO (.otio) timeline: shots on a video track, stems on audio tracks.

    Plain JSON in the OTIO schema, no library needed; opens in Resolve, Premiere (via plugin),
    Avid, Nuke Studio, Kdenlive and anything else OTIO supports.
    """
    fps = E["canvas"]["fps"]
    total = sum(n for _, _, _, n in clips)

    def clip(name, url, n, meta=None, markers=None):
        return {"OTIO_SCHEMA": "Clip.1", "name": name, "enabled": True, "effects": [],
                "markers": markers or [], "metadata": meta or {},
                "source_range": {"OTIO_SCHEMA": "TimeRange.1", "start_time": _rt(0, fps), "duration": _rt(n, fps)},
                "media_reference": {"OTIO_SCHEMA": "ExternalReference.1", "metadata": {},
                                    "target_url": "file://" + os.path.abspath(url),
                                    "available_range": {"OTIO_SCHEMA": "TimeRange.1", "start_time": _rt(0, fps),
                                                        "duration": _rt(n, fps)}}}

    def track(name, kind, children):
        return {"OTIO_SCHEMA": "Track.1", "name": name, "kind": kind, "enabled": True, "effects": [],
                "markers": [], "metadata": {}, "source_range": None, "children": children}

    video = []
    for s, p, start, n in clips:
        mk = [{"OTIO_SCHEMA": "Marker.2", "name": s["name"], "color": "BLUE", "metadata": {},
               "comment": s.get("note", ""),
               "marked_range": {"OTIO_SCHEMA": "TimeRange.1", "start_time": _rt(0, fps), "duration": _rt(1, fps)}}]
        video.append(clip(os.path.basename(p), p, n, {"studio": {"id": s.get("id"), "note": s.get("note", "")}}, mk))
    tracks = [track("Shots", "Video", video)]
    tracks[0]["markers"] = [{"OTIO_SCHEMA": "Marker.2", "name": title_, "color": color.upper(), "metadata": {},
                             "comment": text, "marked_range": {"OTIO_SCHEMA": "TimeRange.1",
                                                               "start_time": _rt(frame, fps), "duration": _rt(dur, fps)}}
                            for frame, color, title_, text, dur in markers]
    for label, sp, _ in stems:
        tracks.append(track(label, "Audio", [clip(os.path.basename(sp), sp, total)]))
    doc = {"OTIO_SCHEMA": "Timeline.1", "name": title, "metadata": {"studio": {"fps": fps}},
           "global_start_time": _rt(3600 * fps, fps),
           "tracks": {"OTIO_SCHEMA": "Stack.1", "name": "tracks", "enabled": True, "effects": [], "markers": [],
                      "metadata": {}, "source_range": None, "children": tracks}}
    import json
    with open(path, "w") as f:
        json.dump(doc, f, indent=1)
    return path


def run(E, video, name=None, use_bridge=True, edit=None):
    base = os.path.splitext(os.path.abspath(video))[0]
    out_dir = base + "_resolve"
    name = name or E.get("title") or os.path.basename(base)
    clips = split(E, video, out_dir)
    edl_path = edl(E, clips, os.path.join(out_dir, _safe(name) + ".edl"), name)
    stem_dir = base + "_stems"
    stems = [(label, os.path.join(stem_dir, key + ".wav"), key) for key, label in STEMS
             if os.path.exists(os.path.join(stem_dir, key + ".wav"))]
    markers = review_markers(edit, video)
    otio_path = otio(E, clips, stems, os.path.join(out_dir, _safe(name) + ".otio"), name, markers)
    res = {"clips": out_dir, "edl": edl_path, "otio": otio_path, "stems": [s[1] for s in stems],
           "review_markers": len(markers)}
    if use_bridge:
        try:
            res["resolve"] = build(E, clips, stems, name, markers=markers)
        except Exception as ex:
            res["resolve_error"] = str(ex)
            res["fallback"] = ("In Resolve: import the clips folder and the stems into the media pool, then "
                               "File > Import > Timeline and choose the .edl.")
    return res
