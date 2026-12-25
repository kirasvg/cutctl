"""What the review page can do besides watch: keep a live preview fresh, say in words what changed, take the
person's own edits (with undo), show what is said, and run a render, check or delivery.

Everything here acts on one edit.json and the folder it lives in. The page is the person's: these edits are
theirs, so they are validated and logged but never blocked by their own Keep notes, and the agent is told.
"""
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import threading
import time

from . import activity, fsutil, livepreview, runtime

HISTORY = 40


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


# --- what changed, in words -------------------------------------------------------------------------

NAMES = {"in_s": "start in the footage", "frames": "length", "speed": "speed", "keep_audio": "original sound", "focus": "crop", "follow": "moving crop",
         "note": "note", "source": "footage", "background": "background", "transition": "transition", "stabilize": "stabiliser", "repair": "repair",
         "cutout": "cutout", "color": "colour", "at": "position", "size": "size", "fit": "width", "start": "start", "end": "end", "font": "font",
         "gain_db": "volume", "frame": "time", "type": "kind", "target_lufs": "loudness", "duck_db": "music under voice", "max_words": "words at a time",
         "highlight": "spoken-word colour", "sfx_vs_voice_db": "effects against the voice"}


def _say(value, key=None, fps=25):
    if isinstance(value, bool):
        return "on" if value else "off"
    if key == "frames" and isinstance(value, (int, float)):
        return "%.2f s" % (value / fps)
    if key in ("start", "end", "frame") and isinstance(value, (int, float)):
        return "%.2f s in" % (value / fps)
    if isinstance(value, (int, float)):
        unit = {"in_s": " s", "gain_db": " dB", "keep_audio": " dB", "duck_db": " dB", "sfx_vs_voice_db": " dB", "target_lufs": " LUFS", "speed": "×"}.get(key, "")
        return "%g%s" % (round(value, 3), unit)
    if isinstance(value, str):
        text = " ".join(value.split())
        return '"%s"' % (text if len(text) <= 60 else text[:59] + "…")
    if isinstance(value, list) and len(value) <= 4 and all(isinstance(v, (int, float)) for v in value):
        return ", ".join("%g" % round(v, 3) for v in value)
    if isinstance(value, dict) and value.get("type"):
        return str(value["type"])
    if isinstance(value, dict) and "from" in value and "to" in value:
        return "%s to %s" % (_say(value["from"]), _say(value["to"]))
    return "changed"


def _label(L):
    text = L.get("text") or " ".join(L.get("words") or []) if isinstance(L.get("words", []), list) else L.get("text")
    kind = {"text": "text", "image": "image", "video": "overlay", "rect": "box", "caption": "captions"}.get(L.get("type"), L.get("type", "layer"))
    return "%s %s" % (kind, _say(text)) if text else kind


def _pairs(old, new):
    """Match list items by id, then by equal content, then by kind in order."""
    left, right, out = list(range(len(old))), list(range(len(new))), []
    for same in (lambda a, b: isinstance(a, dict) and a.get("id") and a.get("id") == b.get("id"), lambda a, b: a == b,
                 lambda a, b: isinstance(a, dict) and isinstance(b, dict) and a.get("type") == b.get("type")):
        for j in list(right):
            i = next((i for i in left if same(old[i], new[j])), None)
            if i is not None:
                out.append((i, j))
                left.remove(i)
                right.remove(j)
    return sorted(out, key=lambda p: p[1]), left, right


def _fields(a, b, skip, where, pointer, shot, fps, out):
    for key in sorted(set(a) | set(b)):
        if key in skip or a.get(key) == b.get(key):
            continue
        name = NAMES.get(key, key.replace("_", " "))
        if key not in a:
            text = "%s: %s set to %s" % (where, name, _say(b[key], key, fps))
        elif key not in b:
            text = "%s: %s removed" % (where, name)
        else:
            was, now = _say(a[key], key, fps), _say(b[key], key, fps)
            text = "%s: %s %s → %s" % (where, name, was, now) if was != now else "%s: %s changed" % (where, name)
        out.append({"text": text, "pointer": pointer + ("." + key if pointer else key), "shot": shot})


def describe(old, new):
    """The difference between two versions of an edit, as short sentences with pointers into the new one."""
    fps = (new.get("canvas") or {}).get("fps", 25)
    out = []
    a, b = old.get("shots") or [], new.get("shots") or []
    ident = lambda s, k: s.get("id") or s.get("name") or "#%d" % k
    before = {ident(s, k): k for k, s in enumerate(a)}
    after = {ident(s, k): k for k, s in enumerate(b)}
    title = lambda s, k: 'Shot %d "%s"' % (k + 1, s.get("name", ""))
    for key, k in before.items():
        if key not in after:
            twin = next((j for i, j in after.items() if i not in before and a[k].get("source") == b[j].get("source") and a[k].get("in_s") == b[j].get("in_s")), None)
            if twin is None:
                out.append({"text": 'Removed shot "%s"' % a[k].get("name", key), "pointer": "shots", "shot": None})
            else:
                out.append({"text": 'Shot "%s" is now called "%s"' % (a[k].get("name", key), b[twin].get("name", "")), "pointer": "shots[%d].name" % twin, "shot": b[twin].get("name")})
                before[ident(b[twin], twin)] = k
    before = {key: k for key, k in before.items() if key in after}
    order = [key for key in after if key in before]
    was = sorted(order, key=before.get)
    moved = set()
    if order != was:
        import difflib
        for tag, i0, i1, j0, j1 in difflib.SequenceMatcher(None, was, order, autojunk=False).get_opcodes():
            if tag in ("insert", "replace"):
                moved |= set(order[j0:j1])
    for key, k in after.items():
        s = b[k]
        if key not in before:
            out.append({"text": "New shot %d %s (%.2f s)" % (k + 1, _say(s.get("name", key)), (s["frames"] if isinstance(s.get("frames"), int) else 0) / fps),
                        "pointer": "shots[%d]" % k, "shot": s.get("name")})
            continue
        o, where, pointer = a[before[key]], title(s, k), "shots[%d]" % k
        if key in moved:
            out.append({"text": "%s moved from place %d to %d" % (where, before[key] + 1, k + 1), "pointer": pointer, "shot": s.get("name")})
        _fields(o, s, {"layers", "fx", "post", "name"}, where, pointer, s.get("name"), fps, out)
        for part, word in (("layers", None), ("fx", "effect"), ("post", "finish")):
            old_items, new_items = o.get(part) or [], s.get(part) or []
            if old_items == new_items or not isinstance(old_items, list) or not isinstance(new_items, list):
                continue
            pairs, gone, fresh = _pairs(old_items, new_items)
            name = (lambda L: _label(L)) if part == "layers" else (lambda L, w=word: "%s %s" % (w, L.get("type")))
            for i in gone:
                out.append({"text": "%s: removed %s" % (where, name(old_items[i])), "pointer": pointer + "." + part, "shot": s.get("name")})
            for j in fresh:
                out.append({"text": "%s: added %s" % (where, name(new_items[j])), "pointer": "%s.%s[%d]" % (pointer, part, j), "shot": s.get("name")})
            for i, j in pairs:
                p, q = old_items[i], new_items[j]
                if p != q and isinstance(p, dict) and isinstance(q, dict):
                    if p.get("text") != q.get("text") and "text" in p and "text" in q:
                        out.append({"text": "%s: text %s → %s" % (where, _say(p["text"]), _say(q["text"])), "pointer": "%s.%s[%d].text" % (pointer, part, j), "shot": s.get("name")})
                    _fields(p, q, {"text", "id"}, "%s, %s" % (where, name(q)), "%s.%s[%d]" % (pointer, part, j), s.get("name"), fps, out)
    A, B = old.get("audio") or {}, new.get("audio") or {}
    if A.get("sfx") != B.get("sfx"):
        x, y = A.get("sfx") or [], B.get("sfx") or []
        called = lambda e: "sound %s" % (e.get("type") or e.get("sample") or os.path.basename(e.get("file", "")) or "effect")
        pairs, gone, fresh = _pairs(x, y)
        out += [{"text": "Removed %s" % called(x[i]), "pointer": "audio.sfx", "shot": x[i].get("shot")} for i in gone]
        out += [{"text": "Added %s%s" % (called(y[j]), ' on "%s"' % y[j]["shot"] if y[j].get("shot") else ""), "pointer": "audio.sfx[%d]" % j, "shot": y[j].get("shot")} for j in fresh]
        for i, j in pairs:
            if x[i] != y[j]:
                _fields(x[i], y[j], {"id"}, called(y[j]).capitalize(), "audio.sfx[%d]" % j, y[j].get("shot"), fps, out)
    for key, word in (("music", "Music"), ("captions", "Captions")):
        p, q = (A.get(key), B.get(key)) if key == "music" else (old.get(key), new.get(key))
        if p != q:
            spot = "audio.music" if key == "music" else "captions"
            if not p or not q:
                out.append({"text": "%s %s" % (word, "added" if q else "removed"), "pointer": spot, "shot": None})
            else:
                _fields(p, q, set(), word, spot, None, fps, out)
    _fields({k: v for k, v in A.items()}, {k: v for k, v in B.items()}, {"sfx", "music"}, "Sound", "audio", None, fps, out)
    _fields({k: v for k, v in old.items()}, {k: v for k, v in new.items()}, {"shots", "audio", "captions", "sources"}, "Edit", "", None, fps, out)
    if old.get("sources") != new.get("sources"):
        added = sorted(set(new.get("sources") or {}) - set(old.get("sources") or {}))
        out.append({"text": "Footage list changed" + (": added " + ", ".join(added) if added else ""), "pointer": "sources", "shot": None})
    return out


# --- the person's own edits --------------------------------------------------------------------------

def _num(lo, hi, whole=False):
    return lambda v: type(v) in ((int,) if whole else (int, float)) and math.isfinite(v) and lo <= v <= hi


_color = lambda v: isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?", v) is not None
_text = lambda v: isinstance(v, str) and 0 < len(v) <= 500
_place = lambda v: isinstance(v, list) and len(v) == 2 and all(_num(-1, 2)(x) for x in v)
SETTABLE = [
    (r"shots\[(\d+)\]\.frames", _num(2, 20000, True)), (r"shots\[(\d+)\]\.in_s", _num(0, 1e5)), (r"shots\[(\d+)\]\.speed", _num(.1, 8)),
    (r"shots\[(\d+)\]\.keep_audio", lambda v: isinstance(v, bool) or _num(-60, 24)(v)), (r"shots\[(\d+)\]\.note", lambda v: isinstance(v, str) and len(v) <= 500),
    (r"shots\[(\d+)\]\.focus", lambda v: isinstance(v, list) and len(v) == 2 and all(_num(0, 1)(x) for x in v)),
    (r"shots\[(\d+)\]\.layers\[(\d+)\]\.text", _text), (r"shots\[(\d+)\]\.layers\[(\d+)\]\.(?:color|side_color|stroke_color)", _color),
    (r"shots\[(\d+)\]\.layers\[(\d+)\]\.(?:size|fit|width)", _num(.005, 3)), (r"shots\[(\d+)\]\.layers\[(\d+)\]\.at", _place),
    (r"shots\[(\d+)\]\.layers\[(\d+)\]\.(?:start|end)", _num(0, 20000, True)),
    (r"shots\[(\d+)\]\.(?:fx|post)\[(\d+)\]\.\w+", _num(-1000, 1000)),
    (r"audio\.sfx\[(\d+)\]\.gain_db", _num(-60, 24)), (r"audio\.sfx\[(\d+)\]\.frame", _num(0, 100000, True)),
    (r"audio\.music\.gain_db", _num(-60, 24)), (r"audio\.sfx_vs_voice_db", _num(-30, 6)), (r"audio\.duck_db", _num(-40, 0)),
    (r"captions\.(?:color|highlight|stroke_color)", _color), (r"captions\.size", _num(.01, .3)), (r"captions\.at", _place),
    (r"captions\.max_words", _num(1, 12, True)), (r"captions\.style", lambda v: v in ("pop", "karaoke", "plain")),
    (r"captions\.case", lambda v: v in ("upper", "lower", "none")),
]
DELETABLE = r"shots\[\d+\]\.layers\[\d+\]|audio\.sfx\[\d+\]|shots\[\d+\]"


class Conflict(ValueError):
    pass


def _walk(pointer):
    return [int(p[1:-1]) if p.startswith("[") else p for p in re.findall(r"\[\d+\]|[^.\[\]]+", pointer)]


def _apply(doc, op):
    kind = op.get("op")
    if kind == "set":
        pointer, value = op.get("pointer", ""), op.get("value")
        rule = next((ok for pattern, ok in SETTABLE if re.fullmatch(pattern, pointer)), None)
        if rule is None:
            raise ValueError("%s can't be changed here; leave a note for the agent instead" % (pointer or "That"))
        if not rule(value):
            raise ValueError("That value is out of range for %s" % NAMES.get(_walk(pointer)[-1], str(_walk(pointer)[-1]).replace("_", " ")))
        path = _walk(pointer)
        node = doc
        for p in path[:-1]:
            node = node[p]
        if re.search(r"\.(?:fx|post)\[\d+\]\.\w+$", pointer) and type(node.get(path[-1])) not in (int, float):
            raise ValueError("Only an effect's plain numbers can be changed here")
        if re.search(r"\.(?:size|fit|width|at|color|frames|speed)$", pointer) and isinstance(node.get(path[-1]), dict):
            raise ValueError("That value is animated; leave a note for the agent instead")
        if pointer == "captions.case" and value == "none":
            node.pop("case", None)
        else:
            if path[-1] == "frames" and isinstance(node.get("frames"), list):
                raise ValueError("This shot lists exact frames; leave a note for the agent instead")
            if path[-1] == "frames":
                node.pop("beats", None)
            node[path[-1]] = value
    elif kind == "delete":
        pointer = op.get("pointer", "")
        if not re.fullmatch(DELETABLE, pointer):
            raise ValueError("That can't be deleted here")
        path = _walk(pointer)
        node = doc
        for p in path[:-1]:
            node = node[p]
        gone = node.pop(path[-1])
        if re.fullmatch(r"shots\[\d+\]", pointer):
            if not node:
                raise ValueError("An edit needs at least one shot")
            node[0].pop("transition", None)
            audio = doc.get("audio") or {}
            for key in ("sfx", "clips", "fx"):
                if audio.get(key):
                    audio[key] = [e for e in audio[key] if e.get("shot") != gone.get("name")]
    elif kind == "move":
        a, b, shots = op.get("from"), op.get("to"), doc["shots"]
        if not (type(a) is int and type(b) is int and 0 <= a < len(shots) and 0 <= b < len(shots)):
            raise ValueError("There is no such place")
        shots.insert(b, shots.pop(a))
        shots[0].pop("transition", None)
    elif kind == "split":
        k, at, shots = op.get("shot"), op.get("frame"), doc["shots"]
        s = shots[k] if type(k) is int and 0 <= k < len(shots) else None
        if s is None or not isinstance(s.get("frames"), int) or type(at) is not int or not 2 <= at <= s["frames"] - 2:
            raise ValueError("Put the playhead inside a shot, at least two frames from its ends")
        if not isinstance(s.get("speed", 1), (int, float)) or s.get("reverse") or s.get("layers") or s.get("hold"):
            raise ValueError("Only a plain shot (no text or layers) can be split here; leave a note for the agent instead")
        right = copy.deepcopy(s)
        right.pop("transition", None)
        right.pop("id", None)
        names = {x.get("name") for x in shots}
        n = 2
        while "%s (%d)" % (s.get("name", "shot"), n) in names:
            n += 1
        right.update(name="%s (%d)" % (s.get("name", "shot"), n), frames=s["frames"] - at)
        if s.get("source"):
            right["in_s"] = round(s.get("in_s", 0) + at * s.get("speed", 1) / doc["canvas"].get("fps", 25), 6)
        s["frames"] = at
        shots.insert(k + 1, right)
    else:
        raise ValueError("Unknown change")


def _encode(doc, raw):
    m = re.search(rb"\n( +)\S", raw)
    return (json.dumps(doc, ensure_ascii=False, indent=len(m.group(1)) if m else 1) + "\n").encode()


class Desk:
    """One per review server: live previews, change history, hand edits and runs."""

    def __init__(self):
        self.lock = threading.RLock()
        self.live = {}        # edit path -> {"process", "sha", "near", "seen"}
        self.known = {}       # edit path -> (sha, document)
        self.changes = {}     # edit path -> [{t, by, items, sha}]
        self.mine = {}        # edit path -> {sha: "you"}
        self.job = None

    # ---- changes
    def _log(self, edit):
        return livepreview.folder(edit) / "changes.json"

    def _history(self, edit):
        """Changes from earlier sessions of the page; agents and people both want yesterday's."""
        if str(edit) not in self.changes:
            try:
                saved = json.loads(self._log(edit).read_text())
                self.changes[str(edit)] = saved["changes"][-HISTORY:]
                self.known[str(edit)] = (saved["sha"], saved["document"])
            except (OSError, ValueError, KeyError):
                self.changes[str(edit)] = []
        return self.changes[str(edit)]

    def observe(self, edit):
        """Notice a saved edit and describe it. Returns the new change, or None."""
        edit = Path(edit)
        with self.lock:
            rows = self._history(edit)
            try:
                raw = edit.read_bytes()
                sha = digest(raw)
                if self.known.get(str(edit), (None,))[0] == sha:
                    return None
                doc = json.loads(raw)
                if not isinstance(doc, dict) or not isinstance(doc.get("shots"), list):
                    return None
            except (OSError, ValueError):
                return None         # being written
            old = self.known.get(str(edit))
            self.known[str(edit)] = (sha, doc)
            row = None
            if old:
                items = describe(old[1], doc)
                if items:
                    row = {"t": round(time.time(), 2), "by": self.mine.get(str(edit), {}).get(sha, "agent"), "items": items[:60], "more": max(0, len(items) - 60), "sha": sha}
                    rows.append(row)
                    del rows[:-HISTORY]
            try:
                self._log(edit).parent.mkdir(parents=True, exist_ok=True)
                fsutil.atomic_write(self._log(edit), json.dumps({"sha": sha, "document": doc, "changes": rows}, ensure_ascii=False).encode())
            except OSError:
                pass
            return row

    # ---- hand edits
    def _store(self, edit):
        return Path(edit).with_name("." + Path(edit).name + ".hand-edits.json")

    def hand_edits(self, edit):
        try:
            return json.loads(self._store(edit).read_text())["edits"]
        except (OSError, ValueError, KeyError):
            return []

    def edit(self, edit, base, ops):
        from . import ops as guarded, spec
        edit = Path(edit)
        if not isinstance(ops, list) or not 1 <= len(ops) <= 20 or not all(isinstance(o, dict) for o in ops):
            raise ValueError("Nothing to change")
        with self.lock, guarded._locks(edit):
            raw = edit.read_bytes()
            if digest(raw) != base:
                raise Conflict("The edit changed while you were working. It has been refreshed; make your change again")
            doc = json.loads(raw)
            for op in ops:
                try:
                    _apply(doc, op)
                except (KeyError, IndexError, TypeError):
                    raise ValueError("That part of the edit is no longer there")
            after = _encode(doc, raw)
            try:
                before_errors = set(spec.check(spec.load(str(edit), json.loads(raw)))[0])
                errors = [e for e in spec.check(spec.load(str(edit), json.loads(after)))[0] if e not in before_errors]
            except Exception as exc:
                errors = [str(exc)]
            if errors:
                raise ValueError(errors[0][:300])
            items = describe(json.loads(raw), json.loads(after))
            if not items:
                return {"sha": base, "items": []}
            self._write(edit, raw, after, {"t": round(time.time(), 2), "items": items, "before": raw.decode(), "after_sha": digest(after), "undone": False})
        activity.emit("hand_edit", folder=str(edit.parent), edit=edit.name, text="; ".join(i["text"] for i in items[:4]), count=len(items))
        return {"sha": digest(after), "items": items}

    def _write(self, edit, raw, after, row=None):
        self.mine.setdefault(str(edit), {})[digest(after)] = "you"
        if row is not None:
            rows = (self.hand_edits(edit) + [row])[-HISTORY:]
            for r in rows[:-15]:
                r.pop("before", None)       # recent ones can be undone; older ones are only a record
            fsutil.atomic_write(self._store(edit), json.dumps({"schema": "studio.hand-edits/1", "edits": rows}, ensure_ascii=False).encode())
        fsutil.atomic_write(edit, after, edit.stat().st_mode & 0o777)

    def undo(self, edit):
        from . import ops as guarded
        edit = Path(edit)
        with self.lock, guarded._locks(edit):
            rows = self.hand_edits(edit)
            last = next((r for r in reversed(rows) if not r["undone"]), None)
            if last is None:
                raise ValueError("There is nothing of yours to undo")
            raw = edit.read_bytes()
            if digest(raw) != last["after_sha"] or "before" not in last:
                raise Conflict("The agent has changed the edit since, so undoing yours would undo its work too. Leave a note instead")
            last["undone"] = True
            before = last["before"].encode()
            self.mine.setdefault(str(edit), {})[digest(before)] = "you"
            fsutil.atomic_write(self._store(edit), json.dumps({"schema": "studio.hand-edits/1", "edits": rows}, ensure_ascii=False).encode())
            fsutil.atomic_write(edit, before, edit.stat().st_mode & 0o777)
        activity.emit("hand_edit", folder=str(edit.parent), edit=edit.name, text="Undid: " + "; ".join(i["text"] for i in last["items"][:3]), undo=True)
        return {"sha": digest(before), "items": last["items"]}

    # ---- live preview
    def watch(self, edit, near=None):
        """Keep the preview fresh. Called while a page shows it; stops by itself when none has asked for 20 s."""
        edit = str(edit)
        with self.lock:
            w = self.live.setdefault(edit, {"process": None, "sha": None, "near": 0, "seen": 0, "changed": 0})
            w["seen"] = time.time()
            if near is not None:
                w["near"] = int(near)
        self.tend()
        return self.state(edit)

    def state(self, edit):
        st = livepreview.status(edit)
        w = self.live.get(str(edit))
        if st and st.get("state") == "working" and not (w and w["process"] and w["process"].poll() is None):
            st["state"] = "stopped"
        return st

    def tend(self):
        with self.lock:
            for edit, w in list(self.live.items()):
                p = w["process"]
                running = p is not None and p.poll() is None
                if time.time() - w["seen"] > 20:
                    if running:
                        _stop(p)
                    del self.live[edit]
                    continue
                if self.job and self.job["process"].poll() is None and self.job["heavy"]:
                    if running:
                        _stop(p)            # one heavy job at a time: the real render wins
                        w["sha"] = None
                    continue
                try:
                    sha = digest(Path(edit).read_bytes())
                except OSError:
                    continue
                if sha != w["sha"]:
                    if w.get("wanted") != sha:
                        w["wanted"], w["changed"] = sha, time.time()
                    if time.time() - w["changed"] < .35:
                        continue            # let a burst of saves settle
                    if running:
                        _stop(p)
                    w["sha"] = sha
                    w["process"] = subprocess.Popen(["nice", "-n", "5", *runtime.command(), "live", edit, "--near", str(w["near"])],
                                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)

    # ---- render, check, deliver
    ACTIONS = {
        "draft": ("Draft render", True), "render": ("Full render", True), "critic": ("Checking the latest render", True),
        "deliver": ("Exporting", True), "words": ("Transcribing the speech", True)}

    def start(self, edit, action, options=None):
        from . import notes
        edit, options = Path(edit), options or {}
        if action not in self.ACTIONS:
            raise ValueError("Unknown action")
        with self.lock:
            if self.job and self.job["process"].poll() is None:
                raise ValueError("%s is still running" % self.job["label"])
            base = edit.name[:-len(".edit.json")] if edit.name.endswith(".edit.json") else edit.parent.name
            latest = next((r for r in reversed(notes.revisions(edit)) if not r.get("draft")), None)
            if action == "render":
                missing = [n for n in (base + ".brief.json", base + ".concept.json") if not edit.with_name(n).is_file()]
                if missing and not all(edit.with_name(n).is_file() for n in ("brief.json", "concept.json")):
                    raise ValueError("A full render needs its plan first: %s. Ask your agent to write %s, or make a draft" % (" and ".join(missing), "it" if len(missing) == 1 else "them"))
            if action in ("draft", "render"):
                argv = ["render", str(edit), "--out", str(edit.with_name(base + (".draft" if action == "draft" else "") + ".mp4"))]
                argv += ["--draft", "--scale", "0.5"] if action == "draft" else []
                if options.get("note"):
                    argv += ["--note=" + str(options["note"])[:200]]
            elif action == "critic":
                if not latest:
                    raise ValueError("There is no full render to check yet")
                argv = ["critic", latest["file"], "--out", str(edit.with_name(base + ".critic"))]
                doc = json.loads(edit.read_bytes())
                if type(doc.get("bpm")) in (int, float):
                    argv += ["--bpm", "%g" % doc["bpm"]]
            elif action == "deliver":
                if not latest:
                    raise ValueError("There is no full render to export yet")
                known = ("reels", "tiktok", "shorts", "youtube", "whatsapp", "master")
                chosen = [p for p in options.get("presets", []) if p in known] or ["reels"]
                argv = ["deliver", latest["file"], "--out", str(edit.with_name("delivery"))] + [a for p in chosen for a in ("--preset", p)]
            else:
                argv = ["live", str(edit), "--words"]
            log = livepreview.folder(edit) / "run.log"
            log.parent.mkdir(parents=True, exist_ok=True)
            handle = open(log, "wb")
            process = subprocess.Popen([*runtime.command(), *argv], stdout=handle, stderr=subprocess.STDOUT, start_new_session=True, cwd=str(edit.parent))
            handle.close()
            self.job = {"process": process, "label": self.ACTIONS[action][0], "heavy": self.ACTIONS[action][1], "action": action, "edit": str(edit),
                        "t": time.time(), "log": log, "cancelled": False}
            return self.running()

    def running(self):
        j = self.job
        if not j:
            return None
        code = j["process"].poll()
        out = {"label": j["label"], "action": j["action"], "edit": Path(j["edit"]).name, "t": j["t"], "running": code is None, "code": code, "cancelled": j["cancelled"]}
        if code not in (None, 0) and not j["cancelled"]:
            text = j["log"].read_text(errors="replace").strip().splitlines()
            lines = [ln for ln in text if ln.startswith(("ERROR", "studio")) or "Error" in ln] or text
            out["message"] = " ".join(lines[-3:])[-400:] if lines else "It stopped without saying why"
            if j["action"] == "critic" and "report" in " ".join(text).lower():
                out.update(code=0, message=None)            # a FAIL verdict is a result, not a crash
        return out

    def cancel(self):
        with self.lock:
            if self.job and self.job["process"].poll() is None:
                self.job["cancelled"] = True
                _stop(self.job["process"])
        return self.running()

    def close(self):
        with self.lock:
            for w in self.live.values():
                if w["process"] and w["process"].poll() is None:
                    _stop(w["process"])
            self.live = {}
            self.cancel()


def _stop(process):
    try:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(3)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait(3)
    except (ProcessLookupError, PermissionError):
        pass


# --- what is said -------------------------------------------------------------------------------------

def transcript(edit, make=False):
    """Words of the edit in edit time, from the transcripts captions already use. With make, transcribe what's missing."""
    from . import captions, spec
    edit = Path(edit)
    try:
        E = spec.load(str(edit), expand_captions=False)
    except Exception as exc:
        return {"words": [], "missing": [], "error": str(exc)[:200]}
    fps, clock, words, missing = E["canvas"]["fps"], 0, [], []
    C = E.get("captions") or {}
    language = C.get("language", "auto")
    fix = {k.lower(): v for k, v in (C.get("fix") or {}).items()}
    for k, s in enumerate(E["shots"]):
        path = E["sources"].get(s.get("source"), "")
        if s.get("keep_audio") and path and os.path.exists(path) and s.get("speed", 1) == 1 and not s.get("reverse") and not s.get("hold") and "_source_frames" not in s:
            cache = captions._cache_path(str(edit.parent), path, language)
            if os.path.exists(cache) or make:
                try:
                    said = captions.words_for(path, str(edit.parent), language)
                except RuntimeError as exc:
                    return {"words": [], "missing": [], "error": str(exc)[:200]}
                t0 = s.get("in_s", 0)
                for w in said:
                    if t0 <= w["start"] < t0 + s["frames"] / fps:
                        shown = fix.get(re.sub(r"[^\w']", "", w["w"].lower()), w["w"])
                        words.append({"w": shown, "a": clock + int(round((w["start"] - t0) * fps)),
                                      "b": min(clock + s["frames"], clock + int(round((w["end"] - t0) * fps))), "shot": k, "conf": w.get("conf")})
            elif path not in missing:
                missing.append(path)
        clock += s["frames"]
    return {"words": words, "missing": [os.path.basename(p) for p in missing]}
