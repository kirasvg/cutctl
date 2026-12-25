"""The project's own media: what the person dropped into the review page or linked from this Mac.

Dropped files are copied to <project>/media/. Big ones can stay where they are and be linked instead. Footage is
looked at once in the background (`perceive`), so an agent and the person both know what is in it.

Which outside files a project may read is the person's decision, so that list lives in ~/.studio, not in the project
where an agent could add to it.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
import unicodedata

from . import activity, conform, fsutil, media, runtime

KINDS = {"video": (".mp4", ".mov", ".m4v", ".mkv", ".webm"), "image": (".jpg", ".jpeg", ".png", ".webp", ".heic"),
         "audio": (".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".aif", ".aiff"), "text": (".txt", ".md", ".srt", ".vtt", ".csv")}
MAX_COPY = 4 << 30
MAX_TEXT = 2 << 20
KEEP_FREE = 3 << 30
LINKS = Path(os.environ.get("STUDIO_LINKS") or Path.home() / ".studio" / "links.json")


def kind(name):
    ext = Path(name).suffix.lower()
    return next((k for k, exts in KINDS.items() if ext in exts), None)


def safe_name(name):
    name = unicodedata.normalize("NFC", Path(str(name).replace("\\", "/")).name)
    name = re.sub(r"[^\w .()&+,'-]", "_", name).strip(" .")
    stem, ext = os.path.splitext(name)
    return (stem[:100] or "file") + ext.lower()


def _load(path, empty):
    try:
        data = json.loads(Path(path).read_text())
        return data if isinstance(data, type(empty)) else empty
    except (OSError, ValueError):
        return empty


class Shelf:
    """One per review server."""

    def __init__(self, links=None):
        self.links = Path(links or LINKS)
        self.lock = threading.RLock()
        self.queue = []
        self.worker = None
        self.child = None
        self.closed = False
        self.busy = lambda: False       # set by the server: True while a render has the machine

    # ---- files
    def home(self, edit):
        return Path(edit).resolve().parent / "media"

    def _index(self, edit):
        return self.home(edit) / "library.json"

    def rows(self, edit):
        """Everything on the shelf, with full paths and whether each file is still there."""
        with self.lock:
            data = _load(self._index(edit), {})
            links = _load(self.links, {}).get(str(self.home(edit).parent), {})
        out = []
        for r in data.get("items", []):
            if not isinstance(r, dict) or not re.fullmatch(r"[0-9a-f]{10}", str(r.get("id"))):
                continue
            path = links.get(r["id"]) if r.get("linked") else str(self.home(edit) / Path(str(r.get("name", ""))).name)
            out.append(dict(r, path=path, missing=not (path and os.path.isfile(path))))
        return out

    def _save(self, edit, items):
        home = self.home(edit)
        home.mkdir(exist_ok=True)
        fsutil.atomic_write(self._index(edit), (json.dumps({"schema": "studio.media/1", "items": items}, ensure_ascii=False, indent=1) + "\n").encode())

    def _update(self, edit, item, **fields):
        with self.lock:
            items = _load(self._index(edit), {}).get("items", [])
            for r in items:
                if r.get("id") == item:
                    r.update(fields)
            self._save(edit, items)

    def linked(self, edit):
        """Paths outside the project the person has allowed."""
        folder = str(self.home(edit).parent)
        data = _load(self.links, {})
        return sorted(set(data.get(folder, {}).values()) | set(data.get("sources:" + folder, [])))

    def trust_sources(self, edit, paths):
        """Sources the person's edit already used before any agent worked on it."""
        with self.lock:
            data = _load(self.links, {})
            key = "sources:" + str(self.home(edit).parent)
            data[key] = sorted(set(data.get(key, [])) | set(paths))
            self._links(data)

    def _links(self, data):
        self.links.parent.mkdir(parents=True, exist_ok=True)
        fsutil.atomic_write(self.links, json.dumps(data, ensure_ascii=False, indent=1).encode())

    def receive(self, edit, name, stream, length):
        """Copy an upload into the project. Returns the new row (or the one already there, for the same bytes)."""
        name = safe_name(name)
        what = kind(name)
        if not what:
            raise ValueError("%s can't be used here. Drop in video, pictures, sound or plain text" % name)
        if type(length) is not int or length <= 0:
            raise ValueError("%s is empty" % name)
        if length > (MAX_TEXT if what == "text" else MAX_COPY):
            raise ValueError("%s is too big to copy. Use Link a file on this Mac instead" % name if what != "text" else "%s is too long for a text file" % name)
        home = self.home(edit)
        home.mkdir(exist_ok=True)
        if shutil.disk_usage(home).free - length < KEEP_FREE:
            raise ValueError("There isn't enough free space to copy %s. Link it instead" % name)
        part = home / (".upload-%s.part" % os.urandom(6).hex())
        sha = hashlib.sha256()
        try:
            with open(part, "xb") as f:
                left = length
                while left:
                    chunk = stream.read(min(1 << 20, left))
                    if not chunk:
                        raise ValueError("%s stopped part way. Try again" % name)
                    f.write(chunk)
                    sha.update(chunk)
                    left -= len(chunk)
            facts = _facts(part, what, name)
            with self.lock:
                same = next((r for r in self.rows(edit) if r.get("sha256") == sha.hexdigest() and not r["missing"]), None)
                if same:
                    return same
                final, n = home / name, 2
                while final.exists():
                    final = home / ("%s (%d)%s" % (Path(name).stem, n, Path(name).suffix))
                    n += 1
                os.replace(part, final)
                return self._add(edit, dict(facts, name=final.name, kind=what, size=length, sha256=sha.hexdigest(), linked=False))
        finally:
            if part.exists():
                part.unlink()

    def link(self, edit, path):
        path = Path(path).expanduser().resolve()
        what = kind(path.name)
        if not what or not path.is_file():
            raise ValueError("%s can't be used here. Choose video, pictures, sound or plain text" % path.name)
        with self.lock:
            same = next((r for r in self.rows(edit) if r["path"] and Path(r["path"]) == path), None)
        if same:
            return same
        facts = _facts(path, what, path.name)
        with self.lock:
            row = self._add(edit, dict(facts, name=path.name, kind=what, size=path.stat().st_size, linked=True), start=False)
            data = _load(self.links, {})
            data.setdefault(str(self.home(edit).parent), {})[row["id"]] = str(path)
            self._links(data)
            self._look(edit, row)
        return next(r for r in self.rows(edit) if r["id"] == row["id"])

    def _add(self, edit, row, start=True):
        row = dict(row, id=os.urandom(5).hex(), added=round(time.time(), 1), state="waiting" if row["kind"] == "video" else "ready")
        self._save(edit, _load(self._index(edit), {}).get("items", []) + [row])
        activity.emit("media", folder=str(self.home(edit).parent), name=row["name"], what=row["kind"])
        if start:
            self._look(edit, row)
        return next((r for r in self.rows(edit) if r["id"] == row["id"]), row)

    def remove(self, edit, item):
        """Take something off the shelf. A copied file moves to media/removed; a linked one is only unlinked."""
        with self.lock:
            row = self.get(edit, item)
            try:
                doc = json.loads(Path(edit).read_text())
            except (OSError, ValueError):
                doc = {}
            text = json.dumps(doc, ensure_ascii=False)
            if row["path"] and (row["path"] in text or json.dumps("media/" + row["name"], ensure_ascii=False) in text):
                raise ValueError("%s is used in the edit. Take it out of the edit first" % row["name"])
            self._save(edit, [r for r in _load(self._index(edit), {}).get("items", []) if r.get("id") != item])
            if row.get("linked"):
                data = _load(self.links, {})
                data.get(str(self.home(edit).parent), {}).pop(item, None)
                self._links(data)
            elif not row["missing"]:
                away = self.home(edit) / "removed"
                away.mkdir(exist_ok=True)
                os.replace(row["path"], away / ("%s-%s" % (item, row["name"])))
        return row

    def get(self, edit, item):
        row = next((r for r in self.rows(edit) if r["id"] == item), None)
        if row is None:
            raise ValueError("That file is no longer in the project's media")
        return row

    # ---- looking at footage
    def looks(self, edit, item):
        return self.home(edit) / ".look" / item

    def thumb(self, edit, item):
        """A small picture of an image or clip, made once."""
        row = self.get(edit, item)
        if row["kind"] not in ("image", "video") or row["missing"]:
            raise ValueError("no picture for this file")
        out = self.looks(edit, item) / "thumb.jpg"
        if not out.is_file():
            out.parent.mkdir(parents=True, exist_ok=True)
            part = out.with_name("thumb-%s.jpg" % os.urandom(4).hex())
            seek = ["-ss", "%.2f" % min(1.0, row.get("duration", 0) / 3)] if row["kind"] == "video" else []
            size = "scale='if(gt(iw,ih),320,-2)':'if(gt(iw,ih),-2,320)'"
            try:
                chain = ",".join(conform.resize(row["path"], size)) if row["kind"] == "video" else size
                subprocess.run(["ffmpeg", "-v", "error", "-y", *seek, "-i", row["path"], "-frames:v", "1", "-vf", chain, str(part)], check=True, capture_output=True, timeout=60)
                os.replace(part, out)
            except (subprocess.SubprocessError, OSError):
                raise ValueError("no picture for this file")
        return out

    def _look(self, edit, row):
        if row["kind"] != "video":
            return
        with self.lock:
            self.queue.append((Path(edit), row["id"]))
            if not (self.worker and self.worker.is_alive()):
                self.worker = threading.Thread(target=self._work, daemon=True)
                self.worker.start()

    def resume(self, edit):
        """Pick up clips that were waiting when the page was last closed."""
        with self.lock:
            queued = {i for e, i in self.queue}
            for r in self.rows(edit):
                if r.get("state") in ("waiting", "looking") and r["id"] not in queued and not r["missing"] and not (self.worker and self.worker.is_alive()):
                    self._look(edit, r)

    def _work(self):
        while not self.closed:
            with self.lock:
                if not self.queue:
                    self.worker = None
                    return
                edit, item = self.queue[0]
            while self.busy() and not self.closed:
                time.sleep(1)
            try:
                row = self.get(edit, item)
                if not row["missing"] and not self.closed:
                    self._update(edit, item, state="looking")
                    self._update(edit, item, **self._perceive(edit, row))
            except (ValueError, OSError):
                pass
            with self.lock:
                self.queue = [q for q in self.queue if q != (edit, item)]

    def _perceive(self, edit, row):
        out = self.looks(edit, row["id"])
        out.mkdir(parents=True, exist_ok=True)
        with open(out / "log.txt", "wb") as log:
            self.child = subprocess.Popen(["nice", "-n", "10", *runtime.command(), "perceive", row["path"], "--out", str(out / "footage"), "--fps", "6"],
                                          stdout=log, stderr=subprocess.STDOUT, start_new_session=True, env=dict(os.environ, STUDIO_NO_ACTIVITY="1"))
            code = self.child.wait()
        self.child = None
        if self.closed:
            return {"state": "waiting"}
        if code:
            tail = (out / "log.txt").read_text(errors="replace").strip().splitlines()
            return {"state": "failed", "why": (tail or ["it could not be read"])[-1][:200]}
        found = _load(out / "footage" / "footage.json", {})
        clip = (found.get("clips") or [{}])[0]
        said = " ".join(str(s.get("text", "")).strip() for s in (clip.get("transcript") or {}).get("segments", []) if s.get("confidence", 1) >= .6)
        return {"state": "ready", "looked": str((out / "footage").relative_to(self.home(edit).parent)), "shots": len((clip.get("video") or {}).get("shots") or []) or None,
                "said": said[:240] or None, "notes": [str(n)[:160] for n in (clip.get("notes") or [])][:4]}

    def close(self):
        self.closed = True
        if self.child and self.child.poll() is None:
            from .desk import _stop
            _stop(self.child)


def _facts(path, what, name):
    """Prove the file is what its name says, and note its size and length."""
    if what == "text":
        try:
            Path(path).read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            raise ValueError("%s isn't plain text" % name)
        return {}
    try:
        info = media.probe(str(path))
    except (Exception, SystemExit):
        info = {}
    v, a = info.get("video"), info.get("audio")
    if (what == "audio" and not a) or (what != "audio" and not v):
        raise ValueError("%s could not be opened as %s" % (name, {"audio": "sound", "image": "a picture"}.get(what, what)))
    if what == "audio":
        return {"duration": round(info["duration"], 2)}
    out = {"width": v["width"], "height": v["height"]}
    return dict(out, duration=round(info["duration"], 2), sound=bool(a)) if what == "video" else out


def choose():
    """Ask with the Mac's own file window. Returns the chosen paths ([] if cancelled)."""
    if sys.platform != "darwin":
        raise ValueError("Linking from a file window needs a Mac. Drop the file in, or paste its full path")
    script = ('try\nset picked to choose file with prompt "Choose footage, pictures, sound or text to link" with multiple selections allowed\n'
              'set out to ""\nrepeat with f in picked\nset out to out & POSIX path of f & linefeed\nend repeat\nreturn out\non error number -128\nreturn ""\nend try')
    got = subprocess.run(["osascript", "-e", "tell me to activate", "-e", script], capture_output=True, text=True, timeout=600)
    if got.returncode:
        raise ValueError("The file window could not open. Drop the file in, or paste its full path")
    return [p for p in got.stdout.splitlines() if p.strip()]
