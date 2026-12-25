"""`studio review`: a local editor-style page to watch agents work and leave notes on frames.

Pure standard library (http.server, threads). Binds to 127.0.0.1 only. Video is served
with HTTP range requests so seeking is instant; waveforms and a filmstrip are computed once
per revision and cached beside it; one server-sent-event stream per page carries the
activity log and tells the page when revisions or notes change. Writes (notes) need a
custom request header, which a cross-site page cannot send without a preflight this server
never grants, and the Host header must be local, which stops DNS-rebinding.
"""
import json
import mimetypes
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import wave
import uuid
from . import verdicts
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

from . import activity, chat, desk, livepreview, notes, runtime, shelf, voice

HERE = Path(__file__).resolve().parent.parent
PAGE = HERE / "web" / "review.html"
SKIP = {".git", "node_modules", "__pycache__", ".studio-cache", "evals", "vendor", "fonts", "tools"}
PEAKS = 1600
FONTS = HERE / "fonts"
PAGE_FONTS = {
    "Anton-Regular.ttf", "BebasNeue-Regular.ttf", "SpaceGrotesk-Variable.ttf", "IBMPlexMono-Bold.ttf",
    "IBMPlexSans-Regular.ttf", "IBMPlexSans-Medium.ttf", "IBMPlexMono-Regular.ttf",
}
STEM_NAMES = ("score", "sfx", "location", "mix")


def find_edits(roots):
    found = []
    for root in roots:
        root = Path(root).resolve()
        if root.is_file():
            found.append(root)
            continue
        for base, dirs, files in os.walk(root):
            depth = len(Path(base).relative_to(root).parts)
            dirs[:] = sorted(d for d in dirs if d not in SKIP and not d.startswith(".")
                             and not d.endswith(".revisions") and not d.endswith(".notes") and depth < 4)
            for f in sorted(files):
                if f == "edit.json" or (f.endswith(".edit.json") and not f.startswith(".")):
                    found.append(Path(base) / f)
    out, seen = [], set()
    for p in found:
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


def _wav_peaks(path, n=PEAKS):
    with wave.open(str(path)) as w:
        frames, ch, width = w.getnframes(), w.getnchannels(), w.getsampwidth()
        if not frames or width != 2:
            return None
        x = np.frombuffer(w.readframes(frames), np.int16).reshape(-1, ch).astype(np.float32).mean(1) / 32768
    edges = np.linspace(0, len(x), n + 1).astype(int)
    peak = np.maximum.reduceat(np.abs(x), edges[:-1]) if len(x) >= n else np.abs(x)
    rms = np.sqrt(np.add.reduceat(x * x, edges[:-1]) / np.maximum(1, np.diff(edges))) if len(x) >= n else np.abs(x)
    return {"peak": [round(float(v), 3) for v in peak], "rms": [round(float(v), 3) for v in rms]}


def _names(edit):
    """Names spelled in the brief, so speech gets them right."""
    base = edit.name[:-len(".edit.json")] if edit.name.endswith(".edit.json") else edit.parent.name
    for p in (edit.with_name(base + ".brief.json"), edit.with_name("brief.json")):
        try:
            got = json.loads(p.read_text()).get("names")
            return [n for n in got if isinstance(n, str)][:40] if isinstance(got, list) else []
        except (OSError, ValueError, AttributeError):
            pass
    return []


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):      # a closed tab is not an error
            super().handle_error(request, client_address)


class State:
    def __init__(self, roots):
        self.roots = [Path(r).resolve() for r in roots]
        self.lock = threading.Lock()
        self.edits = {}
        self.allowed = set()
        self.review_session=uuid.uuid4().hex
        self.verdict_cache={}
        self.desk = desk.Desk()
        self.shelf = shelf.Shelf()
        self.shelf.busy = lambda: bool((self.desk.running() or {}).get("running"))
        self.chat = chat.Chat(shelf=self.shelf)
        self.chat.by_hand = lambda edit, since: any(c["t"] >= since and c.get("by") == "you" for c in self.desk._history(edit))
        self.rescan()

    def rescan(self):
        with self.lock:
            self.edits = {}
            for p in find_edits(self.roots):
                base = next((r for r in self.roots if r == p or r in p.parents), p.parent)
                key = str(p.relative_to(base)) if base != p else p.name
                self.edits[key] = p
        return sorted(self.edits)

    def edit(self, key):
        p = self.edits.get(key)
        if p is None:
            self.rescan()
            p = self.edits.get(key)
        if p is None:
            raise KeyError("unknown edit %r" % key)
        return p

    def summary(self, key):
        """Everything the page draws, for one edit."""
        path = self.edit(key)
        sha = None
        try:
            raw = path.read_bytes()
            E, sha = json.loads(raw), desk.digest(raw)
        except (OSError, ValueError):
            E = {}
        self.desk.observe(path)
        canvas = E.get("canvas", {})
        fps = canvas.get("fps", 25)
        bpm = E.get("bpm")
        layers = {}
        for k, s in enumerate(E.get("shots", [])):
            rows = []
            for j, L in enumerate(s.get("layers", [])):
                label = L.get("text") or (" ".join(L["words"]) if L.get("words") else None) or L.get("recipe") or L["type"]
                rows.append({"id": L.get("id"), "i": j, "type": L["type"], "label": str(label), "start": L.get("start", 0),
                             "end": L.get("end")})
            if s.get("recipe"):
                rows.insert(0, {"i": -1, "type": "recipe", "label": s["recipe"], "start": 0, "end": None})
            layers[s.get("name", str(k))] = {"id": s.get("id"), "index": k, "note": s.get("note"), "rows": rows,
                                             "fx": [e.get("type") for e in s.get("fx", [])],
                                             "post": [e.get("type") for e in s.get("post", [])],
                                             "source": s.get("source"), "in_s": s.get("in_s"),
                                             "transition": (s.get("transition") or {}).get("type")}
        revs = []
        for r in notes.revisions(path,include_unavailable=True):
            side = notes.sidecar(r["file"])
            stems = Path(r["file"]).with_name("render_stems")
            critic = None
            if r.get("critic_report") and Path(r["critic_report"]).is_file():
                try:
                    rep = json.loads(Path(r["critic_report"]).read_text())
                    critic = {"verdict": rep.get("verdict"),
                              "checks": [{"id": c["id"], "status": c["status"], "message": c["message"],
                                          "fix": c.get("fix")} for c in rep.get("checks", [])
                                         if c["status"] in ("WARN", "FAIL")],
                              "moments": (rep.get("detail") or {}).get("review_moments", [])}
                except (OSError, ValueError):
                    pass
            # Sidecars may contain a filtered cue list. Match against original edit
            # indices instead of assigning the filtered position as audio.sfx[index].
            cues = []
            used = set()
            starts = {sh["name"]: sh["start"] for sh in side.get("shots", [])}
            for cue in side.get("sfx_cues") or []:
                item = dict(cue)
                item.pop("pointer", None)
                for index, original in enumerate(E.get("audio", {}).get("sfx", [])):
                    if cue.get("id"):
                        if original.get("id") == cue["id"]:
                            item["pointer"] = "audio.sfx[%d]" % index
                            used.add(index)
                            break
                        continue
                    sound = original.get("type") or original.get("sample") or os.path.basename(original.get("file", ""))
                    start = starts.get(original.get("shot"), 0 if not original.get("shot") else None)
                    if index not in used and start is not None and sound == cue.get("sound") and abs(
                            (start + original.get("frame", 0)) / fps - cue.get("at_s", 0)) <= 0.0011:
                        item["pointer"] = "audio.sfx[%d]" % index
                        used.add(index)
                        break
                cues.append(item)
            revs.append({"media_available":r['media_available'],"media_state":r.get('media_state','available'),"version": r["version"], "note": r.get("notes"), "draft": r.get("draft"),
                         "updated_at": r.get("updated_at"), "verdict": r.get("critic_verdict"),
                         "shots": side.get("shots") or [], "sfx": cues,
                         "captions": side.get("captions") or [], "safe_zones": side.get("safe_zones"),
                         "text": [{"text": t.get("text"), "box": t.get("box"), "cut_in": t.get("cut_in"),
                                   "cut_out": t.get("cut_out")} for t in side.get("text_reading") or []],
                         "stems": sorted(p.stem for p in stems.glob("*.wav")) if stems.is_dir() else [],
                         "critic": critic})
        live = path.parent / activity.LIVE
        return {"key": key, "path": str(path), "name": path.name, "fps": fps, "bpm": bpm,
                "width": canvas.get("width"), "height": canvas.get("height"), "layers": layers,
                "by_id": {v["id"]: v for v in layers.values() if v.get("id")},
                "revisions": revs, "notes": notes.load(path), "asks": notes.asks(path),
                "live": live.is_file(), "sha": sha, "doc": E, "changes": self.desk._history(path),
                "undo": sum(1 for r in self.desk.hand_edits(path) if not r["undone"] and "before" in r),
                "now": self.desk.state(path), "job": self.desk.running()}

    def revision(self, key, version):
        for r in notes.revisions(self.edit(key),include_unavailable=True):
            if r["version"] == int(version):
                return r
        raise KeyError("no revision %s" % version)

    def review_verdicts(self,key,version=None):
        return verdicts.view(self.edit(key),version,self.verdict_cache)

    def save_verdict(self,key,payload):
        return verdicts._append_from_review(self.edit(key),payload,self.review_session)

    def now_revision(self, key):
        """The live preview, shaped like a revision so the same views can draw it."""
        home = livepreview.folder(self.edit(key))
        return {"file": str(home / "now.mp4"), "media_available": (home / "now.mp4").is_file(), "media_state": "not ready"}

    def peaks(self, key, version):
        if version == "now":
            wav = livepreview.folder(self.edit(key)) / "sound.wav"
            return {"mix": _wav_peaks(wav)} if wav.is_file() else {}
        r = self.revision(key, version)
        if not r['media_available']:raise KeyError('Revision media is '+r.get('media_state','unavailable'))
        cache = Path(r["file"]).with_name(".review-peaks.json")
        if cache.is_file() and cache.stat().st_mtime >= Path(r["file"]).stat().st_mtime:
            return json.loads(cache.read_text())
        out = {}
        stems = Path(r["file"]).with_name("render_stems")
        for name in ("score", "sfx", "location", "mix"):
            p = stems / (name + ".wav")
            if p.is_file():
                try:
                    out[name] = _wav_peaks(p)
                except (OSError, wave.Error, ValueError):
                    pass
        if not out:  # no stems: decode the export's audio once
            raw = subprocess.run(["ffmpeg", "-v", "error", "-i", r["file"], "-vn", "-ac", "1", "-ar", "8000",
                                  "-f", "s16le", "-"], capture_output=True).stdout
            x = np.frombuffer(raw, np.int16).astype(np.float32) / 32768
            if len(x) >= PEAKS:
                edges = np.linspace(0, len(x), PEAKS + 1).astype(int)[:-1]
                out["mix"] = {"peak": [round(float(v), 3) for v in np.maximum.reduceat(np.abs(x), edges)],
                              "rms": [round(float(v), 3) for v in np.maximum.reduceat(np.abs(x), edges)]}
        try:
            cache.write_text(json.dumps(out))
        except OSError:
            pass
        return out

    def filmstrip(self, key, version, count):
        r = self.now_revision(key) if version == "now" else self.revision(key, version)
        if not r["media_available"]:raise KeyError("Revision media is "+r.get("media_state","unavailable"))
        out = Path(r["file"]).with_name(".review-filmstrip-%d.jpg" % count)
        if out.is_file() and out.stat().st_mtime >= Path(r["file"]).stat().st_mtime:
            return out
        from . import media
        info = media.probe(r["file"])
        dur = max(0.04, info["duration"])
        tmp = out.with_suffix(".part.jpg")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", r["file"], "-vf",
                        "fps=%f,scale=-2:120,tile=%dx1" % (count / dur, count), "-frames:v", "1", "-q:v", "4",
                        str(tmp)], check=True)
        os.replace(tmp, out)
        return out


class Handler(BaseHTTPRequestHandler):
    server_version = runtime.NAME + "-review"
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    # ---- helpers
    def _host_ok(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost", "[::1]")

    def _send(self, code, body, ctype="application/json", extra=None):
        data = body if isinstance(body, bytes) else (json.dumps(body) if ctype == "application/json" else body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _file(self, path, immutable=False):
        path = Path(path)
        if not path.is_file():
            return self._send(404, {"error": "not found"})
        size = path.stat().st_size
        ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        rng = self.headers.get("Range")
        start, end = 0, size - 1
        code = 200
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)$", rng.strip())
            if not m or (not m.group(1) and not m.group(2)):
                return self._send(416, b"", "text/plain", {"Content-Range": "bytes */%d" % size})
            if m.group(1):
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else size - 1
            else:
                start = max(0, size - int(m.group(2)))
            end = min(end, size - 1)
            if start > end:
                return self._send(416, b"", "text/plain", {"Content-Range": "bytes */%d" % size})
            code = 206
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if code == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.send_header("Cache-Control", "private, max-age=31536000, immutable" if immutable else "no-cache")
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(path, "rb") as f:
            f.seek(start)
            left = end - start + 1
            try:
                while left > 0:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _query(self):
        u = urllib.parse.urlparse(self.path)
        return u.path, {k: v[-1] for k, v in urllib.parse.parse_qs(u.query).items()}

    # ---- routes
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {"error": "host"})
        path, q = self._query()
        st = self.server.state
        try:
            if path in ("/", "/index.html"):
                return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            if path == "/api/edits":
                return self._send(200, {"edits": st.rescan(), "roots": [str(r) for r in st.roots]})
            if path == "/api/state":
                return self._send(200, st.summary(q["edit"]))
            if path == "/api/verdicts":
                return self._send(200,st.review_verdicts(q["edit"],q.get("v")))
            if path == "/api/media":
                edit = st.edit(q["edit"])
                st.shelf.resume(edit)
                return self._send(200, {"items": st.shelf.rows(edit)})
            if path == "/media/thumb":
                return self._file(st.shelf.thumb(st.edit(q["edit"]), q["id"]))
            if path == "/media/item":
                row = st.shelf.get(st.edit(q["edit"]), q["id"])
                if row["missing"] or row["kind"] == "text":
                    return self._send(404, {"error": "not found"})
                return self._file(row["path"])
            if path == "/api/chat":
                return self._send(200, st.chat.view(st.edit(q["edit"])))
            if path == "/api/peaks":
                return self._send(200, st.peaks(q["edit"], q["v"]))
            if path.startswith("/fonts/"):
                name = path[len("/fonts/"):]
                if name not in PAGE_FONTS:
                    return self._send(404, {"error": "not found"})
                return self._file(FONTS / name, immutable=True)
            if path == "/api/keep":
                p = st.edit(q["edit"])
                rev = st.revision(q["edit"], q["v"])
                out = {}
                for n in notes.load(p):
                    if notes.is_keep(n) and n["status"] == "open":
                        out[n["id"]] = notes.keep_check(str(p), n, rev)
                return self._send(200, out)
            if path == "/media/stem":
                if q.get("name") not in STEM_NAMES:
                    return self._send(404, {"error": "no such stem"})
                rev=st.revision(q["edit"],q["v"])
                if not rev["media_available"]:return self._send(410,{"error":"Revision media is "+rev.get("media_state","unavailable")})
                stem = Path(rev["file"]).with_name("render_stems") / (q["name"] + ".wav")
                return self._file(stem, immutable=True)
            if path == "/api/notes.md":
                return self._send(200, notes.markdown(str(st.edit(q["edit"])), notes.load(st.edit(q["edit"]))),
                                  "text/markdown; charset=utf-8")
            if path == "/media/video":
                rev=st.revision(q["edit"],q["v"])
                if not rev['media_available']:return self._send(410,{'error':'Revision media is '+rev.get('media_state','unavailable')})
                return self._file(rev['file'], immutable=True)
            if path == "/media/filmstrip":
                return self._file(st.filmstrip(q["edit"], q["v"], max(4, min(240, int(q.get("n", 120))))), q["v"] != "now")
            if path == "/api/now":
                return self._send(200, {"now": st.desk.watch(st.edit(q["edit"]), int(q.get("near", 0))), "job": st.desk.running()})
            if path == "/api/transcript":
                return self._send(200, desk.transcript(st.edit(q["edit"])))
            if path == "/media/now":
                return self._file(livepreview.folder(st.edit(q["edit"])) / "now.mp4")
            if path == "/media/nowframe":
                return self._file(livepreview.folder(st.edit(q["edit"])) / "frame.jpg")
            if path == "/media/live":
                return self._file(st.edit(q["edit"]).parent / activity.LIVE)
            if path == "/media/file":
                p = Path(q["path"]).resolve()
                edit_dir = st.edit(q["edit"]).parent
                if not (edit_dir in p.parents or str(p) in st.allowed) or p.suffix.lower() not in (".jpg", ".jpeg", ".png"):
                    return self._send(403, {"error": "not allowed"})
                return self._file(p)
            if path == "/api/events":
                return self._events(q["edit"])
            return self._send(404, {"error": "not found"})
        except KeyError as exc:
            return self._send(404, {"error": str(exc)})
        except (ValueError, OSError, subprocess.CalledProcessError) as exc:
            return self._send(400, {"error": str(exc)})

    def _raw_post(self, path, q):
        """Files and recordings: the bytes are the body. The custom header keeps other websites out, as for JSON."""
        st = self.server.state
        self.close_connection = True            # a refused upload may leave unread bytes behind
        try:
            edit = st.edit(q["edit"])
            size = int(self.headers.get("Content-Length") or 0)
            if path == "/api/upload":
                self.connection.settimeout(60)
                return self._send(200, st.shelf.receive(edit, q.get("name") or "file", self.rfile, size))
            if size > voice.MAX_BYTES:
                raise ValueError("That recording is too long")
            return self._send(200, voice.hear(self.rfile.read(size), self.headers.get("Content-Type"), _names(edit)))
        except KeyError as exc:
            return self._send(400, {"error": "missing %s" % exc})
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            return self._send(400, {"error": str(exc)})

    def do_POST(self):
        where, given = self._query()
        if where in ("/api/upload", "/api/voice") and self._host_ok() and self.headers.get("X-Studio") == "1":
            return self._raw_post(where, given)
        if not self._host_ok() or self.headers.get("X-Studio") != "1" \
                or not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return self._send(403, {"error": "forbidden"})
        path, _ = self._query()
        st = self.server.state
        try:
            body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 1 << 20)) or b"{}")
            edit = st.edit(body["edit"])
            if path == "/api/verdicts":
                row=st.save_verdict(body["edit"],{k:v for k,v in body.items() if k!="edit"})
                activity.emit("verdict",folder=str(edit.parent),id=row["id"],decision=row["decision"],scope=row["scope"],revision=row["revision"])
                return self._send(200,row)
            if path == "/api/edit":
                return self._send(200, st.desk.edit(edit, body.get("base"), body.get("ops")))
            if path == "/api/undo":
                return self._send(200, st.desk.undo(edit))
            if path == "/api/run":
                return self._send(200, st.desk.start(edit, body.get("action"), body.get("options")))
            if path == "/api/media/link":
                picked = [body["path"]] if body.get("path") else shelf.choose()
                added, refused = [], []
                for p in picked[:50]:
                    try:
                        added.append(st.shelf.link(edit, p))
                    except ValueError as exc:
                        refused.append(str(exc))
                if refused and not added:
                    raise ValueError(refused[0])
                return self._send(200, {"items": added, "refused": refused})
            if path == "/api/media/remove":
                return self._send(200, st.shelf.remove(edit, body["id"]))
            if path == "/api/chat":
                return self._send(200, st.chat.send(edit, body.get("text"), body.get("looking"), body.get("agent")))
            if path == "/api/chat/stop":
                return self._send(200, st.chat.stop(edit))
            if path == "/api/chat/undo":
                return self._send(200, st.chat.undo(edit, body["id"]))
            if path == "/api/chat/new":
                return self._send(200, st.chat.fresh(edit))
            if path == "/api/cancel":
                return self._send(200, st.desk.cancel() or {})
            if path == "/api/notes":
                live = None
                if body.get("now"):
                    seen = st.desk.state(edit) or {}
                    if not (livepreview.folder(edit) / "now.mp4").is_file():
                        raise ValueError("The live preview isn't ready yet")
                    live = {"file": str(livepreview.folder(edit) / "now.mp4"), "shots": seen.get("shots", [])}
                frames = body.get("frames") or [body["frame"], body["frame"]]
                note = notes.add(edit, body.get("text", ""), frames[0], frames[1], body.get("region"),
                                 body.get("kind") or None, body.get("version"), author=body.get("author") or "you",
                                 drawing=body.get("drawing"), keep=bool(body.get("keep")), now=live)
                activity.emit("note", folder=str(edit.parent), id=note["id"], text=note["text"], frames=note["frames"],
                              author=note["author"], intent=note["intent"])
                return self._send(200, note)
            if path == "/api/notes/update":
                note = notes.update(edit, body["id"], body.get("status"), body.get("reply"), body.get("text"),
                                    author=body.get("author") or "you", kind=body.get("kind"))
                activity.emit("note_update", folder=str(edit.parent), id=note["id"], status=note["status"],
                              reply=body.get("reply"), author=body.get("author") or "you")
                return self._send(200, note)
            if path == "/api/asks/answer":
                q = notes.answer(edit, body["id"], body.get("text", ""), author=body.get("author") or "you")
                activity.emit("answer", folder=str(edit.parent), id=q["id"], text=q["answer"], question=q["text"])
                return self._send(200, q)
            return self._send(404, {"error": "not found"})
        except desk.Conflict as exc:
            return self._send(409, {"error": str(exc)})
        except KeyError as exc:
            return self._send(400, {"error": "missing %s" % exc})
        except (ValueError, OSError) as exc:
            return self._send(400, {"error": str(exc)})

    def _events(self, key):
        st = self.server.state
        folder = st.edit(key).parent
        edit = st.edit(key)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

        def stamp():
            out = []
            for p in (edit.with_name("." + edit.name + ".revisions.json"), notes.paths(edit)[0], edit,
                      folder / activity.LIVE):
                try:
                    out.append(p.stat().st_mtime_ns)
                except OSError:
                    out.append(0)
            return out

        rows, offset = activity.tail(str(folder))
        room = st.desk
        room.observe(edit)
        told = time.time()
        shown = job = None
        talk, shelved = st.chat.stamp, None
        try:
            self._sse("backlog", rows[-300:])
            for r in rows:
                if r.get("path"):
                    st.allowed.add(r["path"])
            last, beat = stamp(), time.time()
            while True:
                time.sleep(0.25)
                rows, offset = activity.tail(str(folder), offset)
                for r in rows:
                    if r.get("path"):
                        st.allowed.add(r["path"])
                    self._sse("activity", r)
                room.observe(edit)
                for change in room._history(edit):
                    if change["t"] > told:
                        told = change["t"]
                        self._sse("change", change)
                if str(edit) in room.live:
                    room.tend()
                    view = room.state(edit)
                    if view and view != shown:
                        shown = view
                        self._sse("now", view)
                running = room.running()
                if running != job:
                    job = running
                    self._sse("job", running)
                if st.chat.stamp != talk:
                    talk = st.chat.stamp
                    self._sse("chat", st.chat.view(edit))
                try:
                    seen = st.shelf._index(edit).stat().st_mtime_ns
                except OSError:
                    seen = None
                if seen != shelved:
                    shelved = seen
                    self._sse("media", st.shelf.rows(edit))
                now = stamp()
                if now != last:
                    changed = [name for name, a, b in zip(("revisions", "notes", "edit", "live"), last, now) if a != b]
                    last = now
                    self._sse("changed", changed)
                if time.time() - beat > 15:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    beat = time.time()
        except (BrokenPipeError, ConnectionResetError, OSError):
            return

    def _sse(self, event, data):
        self.wfile.write(("event: %s\ndata: %s\n\n" % (event, json.dumps(data, default=str))).encode())
        self.wfile.flush()


def serve(roots, port=7317, open_browser=False):
    state = State(roots)
    server = Server(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    server.state = state
    url = "http://127.0.0.1:%d/" % server.server_address[1]
    print("%s review at %s (%d edits under %s). Ctrl-C to stop." % (runtime.PRODUCT, url, len(state.edits),
                                                                       ", ".join(map(str, state.roots))), flush=True)
    if open_browser:
        subprocess.Popen(["open", url])
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        state.chat.close()
        state.shelf.close()
        state.desk.close()
        server.server_close()
