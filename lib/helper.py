"""Editing in plain steps, for any model.

An agent that writes edit.json by hand has to know the format, find exact times in the footage and notice its own
mistakes. Large models manage. Small ones don't. Here cutctl does those parts: it tells the model what is in the
footage and the edit in a page of plain text, takes changes in seconds and names instead of frames and JSON, puts cuts
on real word edges and beats, says what each change did, and doesn't accept "done" while something measurable is wrong.

`Desk` holds the steps. They are offered to any agent through MCP (`cutctl mcp --pack plain`), to the review page's
chat, and to `cutctl assist`, which runs a model behind any OpenAI-compatible address, such as one on this Mac.
"""
import copy
import difflib
import inspect
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile

import numpy as np

from . import fsutil, rhythm, runtime

SIZES = {"small": .036, "medium": .05, "large": .068, "huge": .095}
RESIZE = tuple(SIZES) + ("bigger", "much bigger", "smaller")
SHAPES = {"vertical": (9, 16), "square": (1, 1), "portrait": (4, 5), "wide": (16, 9)}
PLACES = {"top": .2, "middle": .46, "bottom": .68}
COLORS = {"white": "#ffffff", "black": "#111111", "red": "#ff3b30", "orange": "#ff8a1f", "yellow": "#ffd60a", "green": "#34c759", "teal": "#30b0a8",
          "blue": "#2f7bff", "purple": "#a259ff", "pink": "#ff4fa3", "brown": "#8a5a34", "gray": "#9a9a9a", "grey": "#9a9a9a", "cream": "#fff3d6", "gold": "#e8b93c"}
MISTAKE = re.compile(r"\b(sorry|let me (start|try|do|say) (that |this |it )?(again|over)|start (that |this )?(again|over)|(one|once) more time|take two|scratch that|oops)\b", re.I)
CREW = re.compile(r"^\W*(and |okay |ok |we're |are we )?(action|cut|rolling|recording|camera rolling|sound speed|speed|take (one|two|three|four|five|\d+))\W*$", re.I)
AUDIO, PHOTO = (".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".aif", ".aiff"), (".png", ".jpg", ".jpeg", ".webp", ".heic")


class Wrong(ValueError):
    """The model can fix this itself; the message says how."""


def _pick(given, names, what):
    """The name the model meant. Small models write "the Maya shot" for "maya"."""
    want = str(given or "").strip()
    low = {n.lower(): n for n in names}
    if want.lower() in low:
        return low[want.lower()]
    if "/" in want:
        want = want.rsplit("/", 1)[1]
    plain = re.sub(r"\b(the|shot|clip|scene|video|footage)\b|\.\w{2,4}$|[\"'“”]", " ", want.lower()).split()
    hits = [n for n in names if plain and " ".join(plain) == " ".join(re.sub(r"[_\-]", " ", n.lower()).split())]
    if not hits and want.isdigit() and what == "shot" and 1 <= int(want) <= len(names):
        hits = [names[int(want) - 1]]
    if not hits:
        hits = [low[n] for n in difflib.get_close_matches(want.lower(), low, 1, .8)]
    if not hits:
        raise Wrong("There is no %s called \"%s\". The %ss are: %s." % (what, want, what, ", ".join(names) or "none yet"))
    return hits[0]


def _num(v, what, lo, hi):
    if isinstance(v, str):
        m = re.search(r"-?\d+(\.\d+)?", v)
        v = float(m.group()) if m else None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise Wrong("%s must be a number from %g to %g." % (what, lo, hi))
    if not lo <= v <= hi:
        raise Wrong("%s is %g; it must be from %g to %g." % (what, v, lo, hi))
    return float(v)


def _yes(v):
    return v if isinstance(v, bool) else str(v).strip().lower() in ("true", "yes", "1", "on")


def _color(v):
    s = str(v).strip().lower()
    if re.fullmatch(r"#?[0-9a-f]{6}", s):
        return "#" + s.lstrip("#")
    for word in [s, *reversed(s.split())]:
        if word in COLORS:
            return COLORS[word]
    raise Wrong("Colour \"%s\" isn't known. Use one of %s, or a code like #ff4fa3." % (v, ", ".join(c for c in COLORS if c != "grey")))


def _cache(kind, path, make):
    """What was measured in a file, kept until the file changes."""
    import hashlib
    st = os.stat(path)
    with open(path, "rb") as f:         # by content, so a copied project keeps what was learned
        head = f.read(1 << 20)
        f.seek(max(0, st.st_size - (1 << 20)))
        sample = hashlib.sha256(head + f.read()).hexdigest()
    key = hashlib.sha256(json.dumps([kind, sample, st.st_size, 6]).encode()).hexdigest()[:32]
    store = runtime.cache_dir() / "plain" / (key + ".json")
    try:
        return json.loads(store.read_text())
    except (OSError, ValueError):
        data = make()
        if data is None:                # could not be measured this time: say nothing, and try again next time
            return []
        store.parent.mkdir(parents=True, exist_ok=True)
        fsutil.atomic_write(store, json.dumps(data).encode())
        return data


def _speech(path):
    """Every spoken line with edges that don't clip a word, and why a line may not be wanted."""
    from . import media, shorts, talk_edit, transcribe
    if not media.probe(path).get("audio"):
        return []
    voiced = shorts._voiced(path)
    if voiced.sum() * shorts.HOP < .4 or voiced.mean() > .985:
        return []
    said = transcribe.run(path, "auto", words=True, verbatim=True)
    if not said.get("segments"):
        return None if "error" in said else []
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp) / "words.json"
        said = dict(said, time_base="decoded_audio_local", source=dict(said.get("source") or {}, sha256=fsutil.sha256_file(path)))
        file.write_text(json.dumps(said))
        try:
            plan = talk_edit.propose([path], [str(file)])
        except (ValueError, OSError):
            return None
    words = [(s["start_s"], s["end_s"], s["text"]) for s in said["segments"]]
    lines, length = [], len(voiced) * shorts.HOP
    for ln in plan["lines"]:
        if (ln["confidence"] or 0) < .4:
            continue
        a, b = (words[i] for i in ln["words"])
        start, end = shorts._edge(voiced, a[0], False), shorts._edge(voiced, b[1], True)
        # A quiet last syllable falls under the voiced mask: carry on to where the next sound starts.
        why = "talk behind the camera" if CREW.match(ln["text"]) else "the speaker stumbles here and starts again" if MISTAKE.search(ln["text"]) else ln["why"] or ""
        lines.append({"text": ln["text"], "start": start, "end": max(end, start + .1), "why": re.sub(r"(: starts again in|: l)\b.*", "", why),
                      "words": [[w[0], w[1], w[2]] for w in words[ln["words"][0]:ln["words"][1] + 1]]})
    for i in range(len(lines) - 1):
        if MISTAKE.search(lines[i + 1]["text"]) and not lines[i]["why"]:
            later = " ".join(x["text"] for x in lines[i + 2:i + 4])
            if difflib.SequenceMatcher(None, lines[i]["text"].lower(), later.lower()[:len(lines[i]["text"])]).ratio() > .6:
                lines[i]["why"] = "said again, better, after the stumble"
    for one, two in zip(lines, lines[1:]):      # the real pause between two lines, which word times often miss
        a, b = int((one["words"][-1][0] + .04) / shorts.HOP), int(two["words"][0][1] / shorts.HOP) + 5
        gap, i = None, a
        while i < min(b, len(voiced)):
            j = i
            while j < len(voiced) and not voiced[j]:
                j += 1
            if j - i > (gap[1] - gap[0] if gap else 7):
                gap = i, j
            i = max(j, i + 1)
        if gap:
            one["end"], two["start"] = gap[0] * shorts.HOP, gap[1] * shorts.HOP
    for i, ln in enumerate(lines):      # room before and after, never into the neighbouring line
        before = lines[i - 1]["end"] if i else 0.
        after = lines[i + 1]["start"] if i + 1 < len(lines) else length
        ln["from"] = round(max(0., (before + ln["start"]) / 2 if i else 0., ln["start"] - .1), 2)
        ln["to"] = round(min(length, (ln["end"] + after) / 2 if i + 1 < len(lines) else length, ln["end"] + .22), 2)
        ln["start"], ln["end"] = round(ln["start"], 2), round(ln["end"], 2)
    return lines


def _beats(path):
    from . import audio, media
    x = media.audio(path, 22050)
    grid = audio.tempo(audio.onset_env(x, 22050)[0], 22050)
    if not grid or grid["confidence"] < 1.3:
        return None
    return {"bpm": round(float(grid["bpm"]), 2), "beat": float(grid["beat_s"]), "first": float(grid["first_beat_s"])}


def _picture(path):
    """How bright a clip is, when something moves, and whether it was filmed on a green or blue screen."""
    from . import keyer, media
    length = media.probe(path)["duration"]
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vf", "fps=6,scale=72:72", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True).stdout
    x = np.frombuffer(raw, np.uint8).reshape(-1, 72, 72, 3).astype(np.float32) / 255
    if not len(x):
        return {"length": length, "light": None, "moves": [], "screen": None}
    step = np.abs(np.diff(x, axis=0)).mean((1, 2, 3)) if len(x) > 1 else np.zeros(1)
    level = float(np.median(step))
    busy = step > max(level * 2.5, level + .0025)
    moves, i = [], 0
    while i < len(busy):
        j = i
        while j < len(busy) and (busy[j] or (j + 1 < len(busy) and busy[j + 1])):
            j += 1
        if j > i:
            moves.append([round(i / 6, 1), round((j + 1) / 6, 1)])
        i = max(j, i + 1)
    screen = None
    r, g, b = x[len(x) // 2].reshape(-1, 3).T
    if ((g > r + .18) & (g > b + .15)).mean() > .3:
        screen = "green"
    elif ((b > r + .3) & (b > g + .25)).mean() > .3:
        screen = "blue"
    return {"length": length, "light": round(float((x @ np.array([.299, .587, .114], np.float32)).mean()), 3), "moves": moves[:6], "screen": screen}


def _s(x):
    return ("%.2f" % x).rstrip("0").rstrip(".")


STEPS = {}


NEW = re.compile(r"\b(make|cut|create|build|edit|produce|put together|give me|i (?:want|need))\b(?: me| us)? (?:a|an|another|some)\b[^.,!?]{0,40}?\b(?:videos?|reels?|teasers?|intro|trailers?|promos?|ad|advert|film|"
                 r"shorts?(?= (?:from|out|of|with|where|about|for|that)\b|[.,!?]|$))\b|\b(?:start (?:it )?over|from scratch|new video)\b", re.I)


MORE = re.compile(r"\b(captions?|subtitles?|sounds?|effects?|whoosh|music|song|beat|slow(?:er|ly)?|slow motion|speed|fast(?:er)?|bright(?:er)?|dark(?:er)?|warm(?:er)?|cold(?:er)?|colou?rs?|black and white|"
                  r"zooms?|louder|quieter|volume|background|green screen|fade)\b", re.I)       # wishes new_video doesn't cover
NOTEXT = re.compile(r"\b(?:no|without(?: any)?|don't (?:want|put|add)(?: any)?) (?:on-?screen )?(?:text|titles?|words|writing)\b", re.I)
_MANY = r"(\d+(?:\.\d+)?|half a|an?|one|two|three|four|five|ten)[ -]?(?:s|secs?|seconds?)"
BY = re.compile(r"\b%s\s+(shorter|longer)\b|\b(shorter|longer|shorten|lengthen|trim|extend)\b(?: \w+){0,4}? by\s+%s\b" % (_MANY, _MANY), re.I)
SAME = re.compile(r"\b(?:as long as (?:it is|it was|now|before)|same length|same duration|(?:keep|don't change|without changing) (?:the|its) (?:length|duration))\b", re.I)
COUNT = {"half a": .5, "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "ten": 10}
UNDER = re.compile(r"\b(?:under|below|less than|shorter than|no (?:more|longer) than|at most|max(?:imum)?(?: of)?|up to|within)\s+(\d+(?:\.\d+)?)[ -]?(?:s|secs?|seconds?)\b", re.I)


def step(**about):
    """Register one plain step. `about` describes each argument: (type, sentence[, choices])."""
    def wrap(f):
        STEPS[f.__name__] = {"about": inspect.cleandoc(f.__doc__), "args": about,
                             "needs": [k for k, p in inspect.signature(f).parameters.items() if k != "self" and p.default is inspect.Parameter.empty]}
        return f
    return wrap


def schema(name):
    t = STEPS[name]
    props = {}
    for k, a in t["args"].items():
        props[k] = {"type": a[0], "description": a[1]}
        if len(a) > 2:
            props[k]["enum"] = list(a[2])
        if a[0] == "array":
            props[k]["items"] = {"type": "integer" if "number" in a[1].lower() else "string"}
    return {"type": "object", "properties": props, "required": t["needs"]}


class Desk:
    """One edit being worked on by one model."""

    def __init__(self, edit, asked=""):
        self.path = Path(edit).resolve()
        self.asked = asked
        self.first = self._read()
        self.undo_stack = []
        self.failed = {}        # the same call failing again and again is stopped, not repeated
        self.asked_twice = False
        self.advised = False
        self.titled = ""
        self.draft = None       # the shots as new_video left them
        self.done = None

    # ---- the file
    def _read(self):
        if not self.path.exists():
            raise Wrong("There is no edit at %s." % self.path.name)
        return json.loads(self.path.read_text())

    def _file(self, name, E=None):
        p = (E or self.E)["sources"][name]
        p = os.path.expanduser(p if isinstance(p, str) else p.get("file", ""))
        return p if os.path.isabs(p) else str(self.path.parent / p)

    def _load(self):
        self.E = self._read()
        self.fps = self.E["canvas"]["fps"]
        self.E.setdefault("sources", {})
        self.E.setdefault("audio", {})
        beat = self.fps * 60. / self.E["bpm"] if self.E.get("bpm") else None
        for s in self.E["shots"]:
            if "frames" not in s and beat and "beats" in s:
                s["frames"] = int(round(s.pop("beats") * beat))
        # Files beside the edit that it doesn't use yet are clips too.
        used = {os.path.realpath(self._file(n)) for n in self.E["sources"]}
        music = (self.E["audio"].get("music") or {}).get("file")
        if music:
            used.add(os.path.realpath(self.path.parent / os.path.expanduser(music)))
        self.extra = {}
        folder = self.path.parent / "media"
        for f in sorted(folder.iterdir()) if folder.is_dir() else []:
            if os.path.realpath(f) not in used and f.suffix.lower() in (".mp4", ".mov", ".m4v", ".mkv", ".webm", *AUDIO, *PHOTO):
                name = f.stem if f.stem not in self.E["sources"] else f.name
                self.extra[name] = "media/" + f.name
        self.was = copy.deepcopy(self.E)

    def _kept(self):
        """Shots the person marked Keep in the review page."""
        from . import notes
        rows = [n for n in notes.load(self.path) if n.get("status") == "open" and notes.is_keep(n)]
        if not rows:
            return set()
        renders, names = {r["version"]: r for r in notes.revisions(self.path)}, set()
        for n in rows:
            anchor, ends, shots = n.get("anchor") or {}, n.get("frames") or [0, 0], []
            if n.get("revision") in renders:
                shots = notes.sidecar(renders[n["revision"]]["file"]).get("shots") or []
            ids = {anchor.get("shot_id")} | {x.get("id") for x in shots if x["start"] <= ends[1] and ends[0] < x["start"] + x["frames"]}
            called = {anchor.get("shot")} | {x["name"] for x in shots if x["start"] <= ends[1] and ends[0] < x["start"] + x["frames"]}
            names |= {x["name"] for x in self.was["shots"] if x["name"] in called or x.get("id") and x["id"] in ids}
        return names

    def _respect(self):
        """Refuse a step that would change what the person marked Keep."""
        kept = self._kept()
        old, new = ({x["name"]: x for x in E["shots"]} for E in (self.was, self.E))
        for name in kept:
            if old[name] != new.get(name):
                raise Wrong("The person marked %s to be kept exactly as it is. Leave it alone; if the request needs it changed, say so in finish." % name)
        said = [set((E.get("captions") or {}).get("shots") or (new if E.get("captions") else [])) & kept for E in (self.was, self.E)]
        if kept and (self.was.get("audio") or {}) != (self.E.get("audio") or {}) or said[0] != said[1]:
            raise Wrong("The person marked %s to be kept exactly as it is, and this would change it too. Leave it; if the request needs it, say so in finish." % ", ".join(sorted(kept)))

    def _write(self):
        from . import spec
        self._respect()
        self.E = {k: v for k, v in self.E.items() if v != {} or k == "sources"}
        checked = spec.load(str(self.path), document=copy.deepcopy(self.E))
        errors = spec.check(checked)[0]
        if errors:
            raise Wrong("That can't be done: " + "; ".join(errors[:2]))
        old = self.path.read_bytes()
        new = (json.dumps(self.E, indent=1, ensure_ascii=False) + "\n").encode()
        if json.loads(old) != self.E:
            self.undo_stack.append(old)
            fsutil.atomic_write(self.path, new)
        self._plan(json.loads(old))

    def _too_late(self, s, start):
        """Why a start doesn't fit the shot, with the answer when a time in the whole edit was meant."""
        shots = self.E["shots"]
        opens, length = sum(x["frames"] for x in shots[:shots.index(s)]) / self.fps, s["frames"] / self.fps
        why = "%s is only %s s long, and start counts from the beginning of the shot, so it must be less than that." % (s["name"], _s(length))
        if opens < start < opens + length:
            why += " %s s into the edit is start %s." % (_s(start), _s(start - opens))
        return why + " To show words at the very end, use start %s." % _s(max(0, length - 1.5))

    def _plan(self, before=None):
        """The plan beside the edit names its shots and length; keep both true, or the full render refuses."""
        from . import project
        try:
            file = project.paths(self.path)["brief"]
            doc, total = json.loads(file.read_text()), lambda E: sum(s["frames"] for s in E["shots"]) / self.fps
            if before and abs(doc["length_s"] - total(before)) < .05 and total(before) != total(self.E):
                doc["length_s"] = round(total(self.E), 2)       # it was the edit's length, not a limit of its own
                fsutil.atomic_write(file, (json.dumps(doc, indent=1, ensure_ascii=False) + "\n").encode())
        except (OSError, ValueError, KeyError, TypeError):
            pass
        file = project.paths(self.path)["concept"]
        try:
            doc = json.loads(file.read_text())
            planned = {s["name"]: s for s in doc["shots"]}
            names = [s["name"] for s in self.E["shots"]]
            if [s["name"] for s in doc["shots"]] == names:
                return
            for n in names:
                planned.setdefault(n, {"name": n, "ideas": [n]})
            doc["shots"] = [planned[n] for n in names]
            used, ideas = set(), []
            for s in doc["shots"]:
                for i in s["ideas"]:
                    i = i if isinstance(i, str) else i.get("idea")
                    if i not in used:
                        used.add(i)
                        ideas.append(i)
            doc["ideas"] = ideas
            fsutil.atomic_write(file, (json.dumps(doc, indent=1, ensure_ascii=False) + "\n").encode())
        except (OSError, ValueError, KeyError, TypeError):
            pass        # no plan, or one written by hand in another shape: leave it alone

    # ---- what the model is told
    def clips(self):
        return {**{n: self._file(n) for n in self.E["sources"]}, **{n: str(self.path.parent / p) for n, p in self.extra.items()}}

    def _facts(self, name):
        path = self.clips()[name]
        ext = Path(path).suffix.lower()
        if not os.path.exists(path):
            return {"kind": "missing", "lines": []}
        if ext in PHOTO:
            return {"kind": "photo", "length": 60., "lines": []}
        if ext in AUDIO:
            from . import media
            return {"kind": "sound", "length": media.probe(path)["duration"], "lines": []}
        return dict(_cache("picture", path, lambda: _picture(path)), kind="video", lines=_cache("speech", path, lambda: _speech(path)))

    def _clip(self, given):
        name = _pick(given, list(self.clips()), "clip")
        if name in self.extra:
            self.E["sources"][name] = self.extra.pop(name)
        return name

    def _shot(self, given):
        return next(s for s in self.E["shots"] if s["name"] == _pick(given, [s["name"] for s in self.E["shots"]], "shot"))

    def _music(self):
        music = (self.E.get("audio") or {}).get("music")
        if not music:
            return None
        path = str(self.path.parent / os.path.expanduser(music["file"]))
        grid = _cache("beats", path, lambda: _beats(path)) if os.path.exists(path) else None
        return dict(grid, at=music.get("start_s", 0) - music.get("in_s", 0)) if grid else None

    def _off(self, frame, grid):
        """Frames from the nearest beat."""
        beat = grid["beat"] * self.fps
        return (frame - (grid["first"] + grid["at"]) * self.fps + beat / 2) % beat - beat / 2

    def timeline(self):
        rows, at, kept = [], 0, self._kept()
        for k, s in enumerate(self.E["shots"], 1):
            n, speed = s["frames"], s.get("speed", 1)
            row = "%d. %s: %s-%s s (%s s long)" % (k, s["name"], _s(at / self.fps), _s((at + n) / self.fps), _s(n / self.fps))
            if s.get("source"):
                a = s.get("in_s", 0)
                row += ", clip %s" % s["source"]
                if isinstance(speed, (int, float)):
                    row += " from %s to %s s" % (_s(a), _s(a + n / self.fps * speed))
                    if speed != 1:
                        row += " at %gx speed" % speed
                if s.get("chroma_key"):
                    back = s.get("background") or {}
                    behind = next((L["source"] for L in s.get("layers", []) if self._behind(L)), None) or back.get("color") or "a plain colour"
                    row += ", green screen replaced with %s" % behind
                row += ", its sound is on" if s.get("keep_audio") not in (None, False) else ""
            if s["name"] in kept:
                row += ", KEEP: the person wants this shot exactly as it is"
            grade = next((e for e in s.get("fx", []) if e.get("type") == "grade"), None)
            if grade:
                row += ", look adjusted"
            if any(e.get("type") == "transform" for e in s.get("fx", [])):
                row += ", camera zooms"
            for L in s.get("layers", []):
                if rhythm.covers(L):
                    row += ", shows %s instead from %s to %s s" % (L["source"], _s((at + (L.get("start") or 0)) / self.fps), _s((at + min(n, L.get("end") or n)) / self.fps))
                if L.get("type") == "text":
                    row += ', text "%s" (%s, %s) from %s to %s s' % (L.get("text", "").replace("\n", " "), self._size(L), self._name(L.get("color", "#ffffff")),
                                                                      _s((at + L.get("start", 0)) / self.fps), _s((at + min(n, L.get("end", n))) / self.fps))
            if s["name"] in self._captioned():
                row += ", captions of what is said"
            heard = ["%s at %s s" % (e.get("id") or e.get("type") or "a sound", _s((at + e.get("frame", 0)) / self.fps)) for e in (self.E.get("audio") or {}).get("sfx", []) if e.get("shot") == s["name"]]
            if heard:
                row += ", sound effects: " + ", ".join(heard)
            rows.append(row)
            at += n
        return "The edit now (%s s):\n%s" % (_s(at / self.fps), "\n".join(rows) or "No shots yet.")

    def _captioned(self):
        C = self.E.get("captions")
        if not C:
            return []
        return C.get("shots") or [s["name"] for s in self.E["shots"] if s.get("keep_audio")]

    @staticmethod
    def _behind(L):
        return L.get("type") == "panel" and L.get("behind_subject") and L.get("box") == [0, 0, 1, 1]

    def _size(self, L):
        size = self._px(L)
        return min(SIZES, key=lambda k: abs(SIZES[k] - size)) if isinstance(size, (int, float)) else "medium"

    @staticmethod
    def _name(color):
        return next((n for n, c in COLORS.items() if c == str(color).lower()), str(color))

    def brief(self):
        """Everything the model needs to know, in one page."""
        self._load()
        out = [self.timeline(), "", "The clips:"]
        for n in self.clips():
            f = self._facts(n)
            if f["kind"] == "missing":
                out.append("- %s: the file is missing" % n)
                continue
            if f["kind"] != "video":
                out.append("- %s: a %s%s" % (n, f["kind"], ", %s s" % _s(f["length"]) if f["kind"] == "sound" else ""))
                continue
            row = "- %s: video, %s s" % (n, _s(f["length"]))
            if f["screen"]:
                row += ", filmed on a %s screen" % f["screen"]
            if f["light"] is not None and f["light"] < .2:
                row += ", dark"
            if f["moves"]:
                row += ". Something moves at %s" % ", ".join("%s-%s s" % (_s(a), _s(b)) for a, b in f["moves"])
            out.append(row)
            for k, ln in enumerate(f["lines"], 1):
                out.append('   line %d (%s-%s s): "%s"%s' % (k, _s(ln["from"]), _s(ln["to"]), ln["text"], " <- %s; leave it out" % ln["why"] if ln["why"] else ""))
        grid = self._music()
        music = self.E["audio"].get("music")
        if music:
            on = "" if not grid else ", a beat every %s s" % _s(grid["beat"])
            out.append("\nMusic: %s%s" % (Path(music["file"]).name, on))
            if grid:
                late = self._late(grid)
                out.append("All cuts are on the beat." if not late else "Cuts that miss the beat: into %s." % ", ".join(late))
        else:
            out.append("\nMusic: none")
        if NEW.search(self.asked):          # small models start rebuilding by hand, one shot at a time
            out.append("\nThe request is for a whole new video. Call new_video first, with the lines, clips, title and seconds that fit it. Then check it against the request and change what is different.")
        return "\n".join(out)

    def _late(self, grid):
        at, out = 0, []
        for k, s in enumerate(self.E["shots"]):
            if k and abs(self._off(at, grid)) > 1.01:
                out.append(s["name"])
            at += s["frames"]
        return out

    # ---- shared parts
    def _free(self, wanted):
        base = re.sub(r"\s+", " ", str(wanted).strip())[:40] or "shot"
        names, k, name = {s["name"] for s in self.E["shots"]}, 2, base
        while name in names:
            name, k = "%s %d" % (base, k), k + 1
        return name

    def _where(self, after):
        shots = self.E["shots"]
        word = str(after if after is not None else "end").strip().lower()
        if word in ("end", "last", "the end", "", "none"):
            return len(shots)
        if word in ("start", "beginning", "first", "the start", "0"):
            return 0
        return shots.index(self._shot(after)) + 1

    def _fit(self, s, fixed=False):
        """Keep a shot inside its clip."""
        f = self._facts(s["source"])
        if f["kind"] == "photo":
            return ""
        speed = s.get("speed", 1) if isinstance(s.get("speed", 1), (int, float)) else 1
        room = f["length"] - s.get("in_s", 0)
        if s.get("in_s", 0) >= f["length"] - .1:
            raise Wrong("Clip %s is only %s s long, so it can't start at %s s." % (s["source"], _s(f["length"]), _s(s["in_s"])))
        most = int(room / speed * self.fps + .02)
        if s["frames"] > most:
            s["frames"] = most
            return " The clip ends there, so the shot is %s s long." % _s(most / self.fps)
        return ""

    def _spoken(self, s):
        """The lines a shot plays with its sound on: [(line, share heard)]."""
        if not s.get("source") or s.get("keep_audio") in (None, False) or s.get("speed", 1) != 1:
            return []
        a = s.get("in_s", 0)
        b = a + s["frames"] / self.fps
        return [(ln, max(0, min(b, ln["end"]) - max(a, ln["start"])) / max(.05, ln["end"] - ln["start"])) for ln in self._facts(s["source"])["lines"]]

    # ---- the steps
    @step(clip=("string", "Name of the clip to show."), start=("number", "Second in the clip to start from. Default 0."),
          seconds=("number", "How long the shot lasts, in seconds."), after=("string", "Name of the shot it comes after, or \"start\" or \"end\". Default end."),
          name=("string", "Short name for the new shot."), sound=("boolean", "Play the clip's own sound. Default false."))
    def add_shot(self, clip, seconds, start=0, after="end", name=None, sound=False):
        """Add a piece of a clip to the edit. To use what somebody says, use add_speech instead."""
        c = self._clip(clip)
        s = {"name": self._free(name or c), "source": c, "in_s": round(_num(start, "start", 0, 36000), 3),
             "frames": max(2, int(round(_num(seconds, "seconds", .1, 600) * self.fps)))}
        if _yes(sound):
            s["keep_audio"] = True
        note = self._fit(s)
        self.E["shots"].insert(self._where(after), s)
        lines, a = self._facts(c)["lines"], s["in_s"]
        b = a + s["frames"] / self.fps
        if any(ln["start"] < b and ln["end"] > a for ln in lines) and not (s.get("keep_audio") and all(ln["start"] >= b or ln["end"] <= a or (ln["start"] >= a and ln["end"] <= b) for ln in lines)):
            note += " %s If they should be heard, use add_speech with replace=\"%s\" and pick the lines: %s" % (
                "This cuts into a sentence." if s.get("keep_audio") else "Somebody speaks here, but this shot is silent.", s["name"],
                "; ".join('%d "%s"' % (k, ln["text"]) for k, ln in enumerate(lines, 1) if not ln["why"]))
        if self._facts(c).get("screen"):
            note += " It was filmed on a %s screen: use replace_background on %s to put something behind the person." % (self._facts(c)["screen"], s["name"])
        return "Added %s.%s" % (s["name"], note)

    @step(clip=("string", "Clip in which somebody speaks."), lines=("array", "Line numbers to use, in order, from the list of lines."),
          after=("string", "Name of the shot it comes after, or \"start\" or \"end\". Default end."),
          replace=("string", "Name of the shot to put it in place of. Use this when a shot of the same person speaking is already there."))
    def add_speech(self, clip, lines, after="end", replace=None):
        """Use what somebody says. Give the clip and its line numbers; cuts land between words by themselves. Leave out the lines marked as mistakes."""
        c = self._clip(clip)
        have = self._facts(c)["lines"]
        if not have:
            from . import transcribe
            off = transcribe.available()
            raise Wrong("What is said in %s can't be read here: %s. Use add_shot with sound." % (c, off) if off else "Nobody speaks in %s." % c)
        if isinstance(lines, (int, float, str)):
            lines = re.findall(r"\d+", str(lines))
        picks = [int(_num(x, "line", 1, len(have))) - 1 for x in lines]
        if not picks:
            raise Wrong("Give at least one line number from 1 to %d." % len(have))
        old = self._shot(replace) if replace else None
        at = self.E["shots"].index(old) if old else self._where(after)
        if old:
            self.E["shots"].remove(old)
        runs = []
        for i in picks:
            if runs and i == runs[-1][-1] + 1:
                runs[-1].append(i)
            else:
                runs.append([i])
        names = []
        for k, run in enumerate(runs):
            a, b = have[run[0]]["from"], have[run[-1]]["to"]
            s = copy.deepcopy(old) if old and not k else {}
            if old and k:
                s = {x: copy.deepcopy(old[x]) for x in ("fx", "post", "focus") if x in old}
            s.update(name=old["name"] if old and not k else self._free(old["name"] if old else c), source=c, in_s=a,
                     frames=int(math.ceil((b - a) * self.fps)), keep_audio=(old or {}).get("keep_audio") or True)
            s.pop("speed", None)
            self._fit(s)
            self.E["shots"].insert(at + k, s)
            names.append(s["name"])
        C = self.E.get("captions")
        if C and C.get("shots") and old and old["name"] in C["shots"]:
            C["shots"] += [n for n in names if n not in C["shots"]]
        odd = [have[i]["text"] for i in picks if have[i]["why"]]
        return "Added %s, saying: %s%s" % (" and ".join(names), " ".join(have[i]["text"] for i in picks),
                                          ' Careful: "%s" is marked as a mistake.' % odd[0] if odd else "")

    @step(shot=("string", "Name of the shot."), start=("number", "New start second in its clip."), seconds=("number", "The whole new length in seconds, not the difference."),
          speed=("number", "Playback speed: 1 is normal, 0.5 is half speed, 2 is double."), sound=("boolean", "Play the clip's own sound."),
          after=("string", "Move it after this shot, or to \"start\" or \"end\"."), name=("string", "New name."))
    def change_shot(self, shot, start=None, seconds=None, speed=None, sound=None, after=None, name=None):
        """Change a shot's length, start, speed, sound or position. Give only what changes."""
        s = self._shot(shot)
        was, said, note = s["name"], [x[0]["text"] for x in self._spoken(s) if x[1] > .9], ""
        by, long = BY.search(self.asked), s["frames"] / self.fps
        if by and seconds is not None and speed is None:        # "one second shorter" is not "one second long"
            many, way = (by.group(1), by.group(2)) if by.group(1) else (by.group(4), by.group(3))
            many = COUNT.get(many.lower()) or float(many)
            new = long - many if way.lower() in ("shorter", "shorten", "trim") else long + many
            if abs(_num(seconds, "seconds", .1, 600) - many) < .01 < abs(new - many) and new >= .1:
                raise Wrong("They want %s changed by %s s, not to %s s. It is %s s long now, so give seconds=%s." % (was, _s(many), _s(many), _s(long), _s(new)))
        if (start is not None or speed is not None) and not s.get("source"):
            raise Wrong("%s has no clip, only a background." % was)
        for k in ("_source_frames",):
            s.pop(k, None)
        if start is not None:
            s["in_s"] = round(_num(start, "start", 0, 36000), 3)
        if speed is not None:
            v, old = _num(speed, "speed", .1, 8), s.get("speed", 1)
            s["speed"] = v
            s.pop("interpolation", None)
            if v < 1 and self._smooth(s, v):
                s["interpolation"] = "flow"
            if seconds is None and SAME.search(self.asked):
                note += " It stays as long as it was, as they asked."
            elif seconds is None and isinstance(old, (int, float)):
                s["frames"] = max(2, int(round(s["frames"] * old / v)))
            if v == 1:
                s.pop("speed")
            elif s.get("keep_audio"):
                s.pop("keep_audio")
                note += " Its own sound is off, because sound only plays at normal speed."
        if seconds is not None:
            s["frames"] = max(2, int(round(_num(seconds, "seconds", .1, 600) * self.fps)))
        if sound is not None and not (speed not in (None, 1) and _yes(sound)):
            s["keep_audio"] = True
            if not _yes(sound):
                s.pop("keep_audio")
        if name:
            s["name"] = self._free(name) if str(name).strip() != was else was
            if self.E.get("captions", {}).get("shots"):
                self.E["captions"]["shots"] = [s["name"] if n == was else n for n in self.E["captions"]["shots"]]
        if after is not None:
            if str(after).lower() not in ("start", "end") and self._shot(after) is s:
                raise Wrong("A shot can't come after itself.")
            self.E["shots"].remove(s)
            self.E["shots"].insert(self._where(after), s)
        if s.get("source"):
            note += self._fit(s)
        for L in list(s.get("layers", [])):
            if L.get("start", 0) >= s["frames"] - 2:
                s["layers"].remove(L)
                note += ' Text "%s" no longer fits in the shot and was taken out.' % L.get("text", "")
            elif L.get("end", 0) > s["frames"]:
                L["end"] = s["frames"]
        lost = [t for t in said if t not in [x[0]["text"] for x in self._spoken(s) if x[1] > .9]]
        if lost and s.get("keep_audio"):
            note += ' Now "%s" is cut off.' % lost[0]
        return "Changed %s%s.%s" % (s["name"], ": it was %s s long and is now %s s" % (_s(long), _s(s["frames"] / self.fps)) if abs(s["frames"] / self.fps - long) > .01 else "", note)

    @step(shot=("string", "Name of the shot."))
    def remove_shot(self, shot):
        """Take a shot out of the edit."""
        s = self._shot(shot)
        if len(self.E["shots"]) == 1:
            raise Wrong("%s is the only shot left, and an edit needs one. Add the new shot first, then remove %s; or put speech in its place with add_speech and replace=\"%s\"." % ((s["name"],) * 3))
        self.E["shots"].remove(s)
        if s["name"] in (self.E.get("captions") or {}).get("shots", []):
            self.E["captions"]["shots"].remove(s["name"])
            if not self.E["captions"]["shots"]:
                self.E.pop("captions")
        for cue in list(self.E["audio"].get("sfx", [])):
            if cue.get("shot") == s["name"]:
                self.E["audio"]["sfx"].remove(cue)
        return "Removed %s." % s["name"]

    @step(shots=("array", "Names of the shots to change, or [\"all\"]."), except_shots=("array", "Names of shots to leave alone when using all."),
          brightness=("number", "-100 darker to 100 brighter. 30 is a clear change."), warmth=("number", "-100 cooler to 100 warmer. 30 is a clear change."),
          contrast=("number", "-100 to 100."), color=("number", "-100 is black and white, 0 is as filmed, 100 is very colourful."))
    def set_look(self, shots, except_shots=(), brightness=None, warmth=None, contrast=None, color=None):
        """Make shots brighter, darker, warmer, cooler, stronger or paler. 0 means as filmed. Give only what changes."""
        names = [s["name"] for s in self.E["shots"]]
        shots = [shots] if isinstance(shots, str) else list(shots)
        skip = {_pick(n, names, "shot") for n in ([except_shots] if isinstance(except_shots, str) else except_shots or []) if str(n).strip()}
        picks = names if any(str(n).lower() in ("all", "everything") for n in shots) else [_pick(n, names, "shot") for n in shots]
        picks = [n for n in picks if n not in skip]
        given = {k: _num(v, k, -100, 100) for k, v in (("brightness", brightness), ("warmth", warmth), ("contrast", contrast), ("color", color)) if v is not None}
        if not given or not picks:
            raise Wrong("Give at least one of brightness, warmth, contrast or color, and at least one shot.")
        out = []
        for n in picks:
            s = self._shot(n)
            before = self._light(s)
            fx = s.setdefault("fx", [])
            grade = next((e for e in fx if e.get("type") == "grade" and not e.get("within")), None)
            if grade is None:
                grade = {"type": "grade"}
                fx.append(grade)
            for k, v in given.items():
                key, value = {"brightness": ("exposure", round(2 ** (v / 60), 3)), "warmth": ("temperature", round(v / 100, 3)), "contrast": ("contrast", round(1 + v / 200, 3)),
                              "color": ("saturation", round(1 + v / 100, 3))}[k]
                grade[key] = value
            after = self._light(s)
            if "brightness" in given and before and after:
                out.append("%s went from %d%% to %d%% bright%s" % (n, round(before[0] * 100), round(after[0] * 100), ", with parts burnt out to white" if after[1] > before[1] + .04 else ""))
        return "Changed the look of %s.%s" % (", ".join(picks), " " + "; ".join(out) + "." if out else "")

    def _light(self, s):
        """Average brightness and share of pure white in the middle of a shot, after its colour effects."""
        from . import fx
        from .ease import Ctx
        if not s.get("source"):
            return None
        try:
            t = s.get("in_s", 0) + s["frames"] / 2 / self.fps
            raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", "%g" % t, "-i", self._file(s["source"]), "-frames:v", "1", "-vf", "scale=96:96", "-f", "rawvideo",
                                  "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
            x = np.frombuffer(raw, np.uint8).reshape(96, 96, 3).astype(np.float32) / 255
            x = fx.apply([e for e in s.get("fx", []) if e.get("type") == "grade"], x, Ctx(0, 1, 0, self.fps, None, 96, 96, 1), {})
            return float((x @ np.array([.299, .587, .114], np.float32)).mean()), float((x > .97).all(-1).mean())
        except (ValueError, KeyError, OSError):
            return None

    @step(shot=("string", "Name of the shot filmed on a green or blue screen."), behind=("string", "Name of the clip to put behind the person, or a colour."),
          start=("number", "Second in the background clip to start from. Default 0."))
    def replace_background(self, shot, behind, start=0):
        """Take out a green or blue screen and put another clip or a colour behind the person."""
        s = self._shot(shot)
        if not s.get("source") or not self._facts(s["source"]).get("screen"):
            ready = [n for n in self.clips() if self._facts(n).get("screen")]
            raise Wrong("%s was not filmed on a green screen.%s" % (s["name"], " This clip was: %s. Add it as a shot first." % ", ".join(ready) if ready else ""))
        s["chroma_key"] = True
        s["layers"] = [L for L in s.get("layers", []) if not self._behind(L)]
        s.pop("background", None)
        try:
            c = self._clip(behind)
        except Wrong as no_clip:
            try:
                s["background"] = {"color": _color(behind)}
            except Wrong:
                raise no_clip from None
            return "Put %s behind the person in %s." % (behind, s["name"])
        s["background"] = {"color": "#101010"}
        s["layers"].insert(0, {"type": "panel", "source": c, "box": [0, 0, 1, 1], "in_s": _num(start, "start", 0, 36000), "behind_subject": True})
        return "Put %s behind the person in %s." % (c, s["name"])

    def _wrap(self, words, size, font):
        """Break words into lines that fit the frame, and shrink only if one word alone is too wide."""
        from PIL import ImageFont
        from . import layers
        W, H = self.E["canvas"]["width"], self.E["canvas"]["height"]
        path = layers.FONTS.get(font) or font
        while True:
            f = ImageFont.truetype(path, max(8, int(size * H)))
            lines = []
            for part in str(words).split("\n"):
                line = ""
                for w in part.split():
                    if line and f.getlength(line + " " + w) > .84 * W:
                        lines.append(line)
                        line = w
                    else:
                        line = (line + " " + w).strip()
                lines.append(line)
            if max(f.getlength(x) for x in lines) <= .88 * W or size <= .033:
                return "\n".join(lines), round(size, 4)
            size *= .93

    def _px(self, L):
        """How tall the letters are now, as a fraction of the frame height, also for text that was sized by its width."""
        size = L.get("size", .05)
        if L.get("fit") and isinstance(L["fit"], (int, float)):
            from PIL import ImageFont
            from . import layers
            font = L.get("font", "anton")
            wide = max(ImageFont.truetype(layers.FONTS.get(font) or font, 200).getlength(x) for x in str(L.get("text", "")).split("\n"))
            if wide:
                return 200. * L["fit"] * self.E["canvas"]["width"] / wide / self.E["canvas"]["height"]
        return size if isinstance(size, (int, float)) else .05

    def _inside(self, L):
        """Move a text sideways when its new size would run off the frame."""
        from PIL import ImageFont
        from . import layers
        at, font = L.get("at"), L.get("font", "anton")
        if not (isinstance(at, list) and len(at) == 2 and isinstance(at[0], (int, float))) or L.get("align") in ("left", "right"):
            return
        H, W = self.E["canvas"]["height"], self.E["canvas"]["width"]
        f = ImageFont.truetype(layers.FONTS.get(font) or font, max(8, int(self._px(L) * H)))
        half = max(f.getlength(x) for x in str(L.get("text", "")).split("\n")) / W / 2
        lo, hi = .06 + half, .94 - half
        x = .5 if lo > hi else round(min(hi, max(lo, at[0])), 3)
        if x != at[0]:
            L["at"] = [x, at[1]]

    def _find_text(self, words):
        rows = [(s, L) for s in self.E["shots"] for L in s.get("layers", []) if L.get("type") == "text"]
        said = [L["text"].replace("\n", " ") for _, L in rows]
        want = str(words).replace("\n", " ").strip().lower()
        hits = [k for k, t in enumerate(said) if t.lower() == want] or [k for k, t in enumerate(said) if want and (want in t.lower() or t.lower() in want)]
        if not hits:
            hits = [said.index(t) for t in difflib.get_close_matches(want, said, 1, .6)] or ([0] if len(rows) == 1 and want in ("title", "the title", "text") else [])
        if not hits:
            raise Wrong("No text says \"%s\". The texts are: %s." % (words, ", ".join('"%s"' % t for t in said) or "none"))
        return rows[hits[0]]

    @step(words=("string", "The words to show."), shot=("string", "Shot to show them in."), start=("number", "Seconds after the shot begins. Default 0."),
          seconds=("number", "How long they stay. Default until the shot ends."), size=("string", "How big. Default medium.", SIZES),
          place=("string", "Where. Default top.", PLACES), color=("string", "Colour name or code. Default white."),
          when_seen=("string", "Instead of start: show the words when this is seen, such as: a red car. The shot is moved to the right part of its clip if needed."))
    def add_text(self, words, shot=None, start=0, seconds=None, size="medium", place="top", color="white", when_seen=None):
        """Show words on screen, such as a title. For words that belong to something that happens in the picture, use when_seen. For subtitles of speech, use add_captions."""
        moved = ""
        if when_seen:
            s, start, moved = self._meet(when_seen, shot)
        elif not shot:
            raise Wrong("add_text needs the name of a shot, or when_seen.")
        else:
            s = self._shot(shot)
        words = str(words).strip().strip('"')
        if not words:
            raise Wrong("Give the words to show.")
        length = s["frames"] / self.fps
        a = _num(start, "start", 0, 36000)
        if a >= length - .2:
            raise Wrong(self._too_late(s, start))
        need = max(1., .3 * len(words.split()))
        if when_seen and seconds is None:
            seconds = max(need, 1.5)
        b = length if seconds is None else a + max(need, _num(seconds, "seconds", .1, 600))
        note = ""
        if b > length:
            b = length
        if b - a < need - .02:
            a = max(0, b - need)
            note = " It starts at %s s so there is time to read it." % _s(a)
        font = next((L["font"] for q in self.E["shots"] for L in q.get("layers", []) if L.get("type") == "text" and L.get("font")), "anton")
        text, px = self._wrap(words, SIZES[self._choice(size, SIZES, "size")], font)
        y = PLACES[self._choice(place, PLACES, "place")]
        L = {"type": "text", "text": text, "font": font, "size": px, "at": [.5, y], "color": _color(color), "stroke": .06}
        if L["color"] == COLORS["black"]:
            L["stroke_color"] = "#ffffff"
        if a > 0:
            L["start"] = int(round(a * self.fps))
        if b < length - .01:
            L["end"] = int(round(b * self.fps))
        s.setdefault("layers", []).append(L)
        return 'Added "%s" to %s, from %s to %s s in the shot.%s%s' % (words, s["name"], _s(a), _s(b), note, moved)

    def _asked_bigger(self):
        return bool(re.search(r"\b(bigger|larger|enlarge|increase the size)\b", self.asked, re.I)) and not re.search(r"\b(smaller|shrink|reduce)\b", self.asked, re.I)

    @step(shape=("string", "vertical for Reels, TikTok and Shorts; square; portrait for a 4:5 feed post; wide for YouTube.", tuple(SHAPES)))
    def set_shape(self, shape):
        """Change the shape of the whole video, such as vertical for Reels. Every shot, cut and sound stays; the picture is cropped around its middle and the texts are kept in the frame."""
        shape = {"tall": "vertical", "9:16": "vertical", "reels": "vertical", "tiktok": "vertical", "shorts": "vertical", "1:1": "square", "4:5": "portrait", "16:9": "wide", "landscape": "wide",
                 "horizontal": "wide", "youtube": "wide"}.get(str(shape).strip().lower(), shape)
        shape = self._choice(shape, SHAPES, "shape")
        C, (a, b) = self.E["canvas"], SHAPES[shape]
        W, H = C["width"], C["height"]
        if abs(W / H - a / b) < .01:
            raise Wrong("The video is already %s (%d x %d)." % (shape, W, H))
        if self._kept():
            raise Wrong("Some shots are marked Keep, and a new shape would change them. Ask the person first.")
        unit = min(W, H) / min(a, b)
        w, h = (int(round(unit * k / 2)) * 2 for k in (a, b))
        texts = [L for s in self.E["shots"] for L in s.get("layers", []) if L.get("type") == "text"]
        tall = [self._px(L) * H for L in texts]                 # letters keep their height in pixels
        C["width"], C["height"] = w, h
        for L, px in zip(texts, tall):
            L.pop("fit", None)
            at = L.get("at")
            L["text"], L["size"] = self._wrap(L["text"].replace("\n", " "), px / h, L.get("font", "anton"))
            if isinstance(at, list) and len(at) == 2 and all(isinstance(v, (int, float)) for v in at):
                L["at"] = [.5 if h > w else at[0], min(.72, max(.18, at[1]))]
                self._inside(L)
        if isinstance((self.E.get("captions") or {}).get("size"), (int, float)):
            self.E["captions"]["size"] = round(self.E["captions"]["size"] * H / h, 4)
        said = re.search(r"\b(reels|tiktok|shorts)\b", self.asked, re.I)
        self.E["platform"] = {"vertical": said.group(1).lower() if said else "any", "square": "1:1", "portrait": "4:5", "wide": "16:9"}[shape]
        return "The video is now %s, %d x %d. Every shot kept its place and length. Only the middle of a %s picture fits, so tell the person to check that nothing important is cut off." % (shape, w, h, "wide" if w / h < W / H else "tall")

    def _brief_follows(self, done=False):
        """The brief names the platform and the length too, and a render refuses when they disagree with the edit."""
        from . import project
        p = project.paths(self.path)["brief"]
        try:
            B = json.loads(p.read_text())
        except (OSError, ValueError):
            return
        was = json.dumps(B)
        if self.E.get("platform") and "platform" in B:
            B["platform"] = self.E["platform"]
        long = lambda E: sum(s["frames"] for s in E["shots"]) / self.fps
        if done and isinstance(B.get("length_s"), (int, float)) and abs(B["length_s"] - long(self.first)) < 1.01 / self.fps:     # it matched before this request
            B["length_s"] = round(long(self.E), 3)
        if json.dumps(B) != was:
            fsutil.atomic_write(p, (json.dumps(B, indent=1, ensure_ascii=False) + "\n").encode())

    @staticmethod
    def _choice(v, allowed, what):
        v = str(v).strip().lower()
        v = {"big": "large", "bigger": "large", "extra large": "huge", "center": "middle", "centre": "middle", "lower": "bottom", "upper": "top"}.get(v, v)
        if v not in allowed:
            raise Wrong("%s must be one of: %s." % (what, ", ".join(allowed)))
        return v

    @step(words=("string", "The words it shows now."), new_words=("string", "Different words."), size=("string", "How big. bigger and smaller are measured from the size it has now.", RESIZE), place=("string", "Where.", PLACES),
          color=("string", "Colour name or code."), start=("number", "Seconds after the shot begins."), seconds=("number", "How long it stays."),
          remove=("boolean", "true takes the text away."))
    def change_text(self, words, new_words=None, size=None, place=None, color=None, start=None, seconds=None, remove=False):
        """Change or remove words that are already on screen. Give only what changes."""
        s, L = self._find_text(words)
        if _yes(remove):
            s["layers"].remove(L)
            return 'Removed "%s".' % L["text"].replace("\n", " ")
        px = self._px(L)
        if size is not None:
            size = " ".join(str(size).strip().lower().split())
            grow = {"bigger": 1.4, "larger": 1.4, "much bigger": 2., "much larger": 2., "smaller": .7}.get(size)
            want = max(.032, px * grow) if grow else SIZES[self._choice(size, SIZES, "size")]
            if not grow and want <= px * 1.05 and self._asked_bigger():       # "bigger" can't end up smaller, whatever size was named
                want = px * 1.4
            px = want
        if new_words or size is not None:
            L.pop("fit", None)
        text = str(new_words).strip().strip('"') if new_words else L["text"].replace("\n", " ") if size is not None else L["text"]
        if new_words or size is not None:
            L["text"], L["size"] = self._wrap(text, px, L.get("font", "anton"))
            self._inside(L)
        if place is not None:
            L["at"] = [.5, PLACES[self._choice(place, PLACES, "place")]]
        if color is not None:
            L["color"] = _color(color)
        n = s["frames"]
        if start is not None:
            a = _num(start, "start", 0, 36000)
            if a * self.fps > n - 5:
                raise Wrong(self._too_late(s, a))
            L["start"] = int(round(a * self.fps))
            if L.get("end", n) <= L["start"]:
                L.pop("end", None)
        if seconds is not None:
            L["end"] = min(n, L.get("start", 0) + int(round(_num(seconds, "seconds", .1, 600) * self.fps)))
        return 'Changed "%s": now %s, %s.' % (L["text"].replace("\n", " "), self._size(L), self._name(L.get("color", "#ffffff")))

    @step(shots=("array", "Names of shots in which somebody speaks. Default every one."), color=("string", "Colour name or code. Default white."),
          remove=("boolean", "true takes the captions away."))
    def add_captions(self, shots=(), color="white", remove=False):
        """Show what people say as captions, timed to their words."""
        if _yes(remove):
            self.E.pop("captions", None)
            return "Captions removed."
        names = [s["name"] for s in self.E["shots"]]
        shots = [shots] if isinstance(shots, str) else list(shots or [])
        able = [s["name"] for s in self.E["shots"] if any(x[1] > .3 for x in self._spoken(s))]
        picks = able if not shots or any(str(n).lower() == "all" for n in shots) else [_pick(n, names, "shot") for n in shots]
        mute = [n for n in picks if n not in able]
        if mute or not picks:
            raise Wrong("Nobody is heard speaking in %s. People speak in: %s." % (", ".join(mute) or "this edit", ", ".join(able) or "no shot"))
        fix = {}
        from . import project
        try:        # names spelled the way the brief spells them
            for n in json.loads(project.paths(self.path)["brief"].read_text()).get("names", []):
                for q in self.E["shots"]:
                    for ln, share in self._spoken(q):
                        for w in ln["words"]:
                            bare = re.sub(r"\W", "", w[2])
                            if bare and bare != n and difflib.SequenceMatcher(None, bare.lower(), n.lower()).ratio() > .74:
                                fix[bare.lower()] = n
        except (OSError, ValueError, AttributeError):
            pass
        self.E["captions"] = dict({"style": "plain", "max_words": 4, "at": [.5, PLACES["bottom"]], "font": "inter", "size": .036, "color": _color(color), "stroke": .09, "shots": picks},
                                  **({"fix": fix} if fix else {}))
        return "Added captions to %s." % ", ".join(picks)

    @step()
    def cut_to_beat(self):
        """Move every cut onto the beat of the music. Words that are spoken stay whole."""
        grid = self._music()
        if not grid:
            raise Wrong("There is no music with a clear beat. Use set_music first.")
        beat, zero = grid["beat"] * self.fps, (grid["first"] + grid["at"]) * self.fps
        at, moved, stuck = 0, [], []
        shots = self.E["shots"]
        for k, s in enumerate(shots[:-1]):
            n = s["frames"]
            speed = s.get("speed", 1) if isinstance(s.get("speed", 1), (int, float)) else 1
            f = self._facts(s["source"]) if s.get("source") else {"kind": "photo", "lines": []}
            lines = [ln for ln, share in self._spoken(s) if share > .6]
            least = (max(ln["end"] for ln in lines) - s["in_s"]) * self.fps if lines else beat * .6
            first = math.ceil((at + least - zero) / beat - .02)
            nearest = max(first, round((at + n - zero) / beat))
            tries = [nearest] + [x for d in range(1, 9) for x in (nearest - d, nearest + d) if x >= first]
            for b in tries:
                want = int(round(zero + b * beat)) - at
                if want < 2:
                    continue
                a = s.get("in_s", 0)
                if f["kind"] != "photo":
                    over = a + want * speed / self.fps - f["length"]
                    if over > 0:
                        if lines or over > a:       # nothing more to show at the end, and the start can't move
                            continue
                        a = max(0, a - over - .01)
                s["frames"], moved = want, moved + ([s["name"]] if want != n else [])
                if a != s.get("in_s", 0):
                    s["in_s"] = round(a, 3)
                for L in s.get("layers", []):
                    if L.get("end", 0) > want:
                        L["end"] = want
                break
            else:
                stuck.append(s["name"])
            at += s["frames"]
        return "Every cut is on the beat now." + (" Except the end of %s: its clip is too short." % ", ".join(stuck) if stuck else "") + \
            (" Changed the length of %s." % ", ".join(moved) if moved else "")

    @step(clip=("string", "Name or file of the song. Leave out to keep the current one."), volume=("string", "How loud.", ("quiet", "normal", "loud", "off")), only_under_speech=("boolean", "true changes the volume only while somebody speaks. Default false."))
    def set_music(self, clip=None, volume=None, only_under_speech=False):
        """Choose the music, or make it quieter, louder or off. It already dips a little when somebody speaks."""
        A = self.E["audio"]
        if clip:
            sounds = {n: p for n, p in self.clips().items() if Path(p).suffix.lower() in AUDIO}
            now = (A.get("music") or {}).get("file")
            if now:
                sounds[Path(now).stem] = str(self.path.parent / now)
            path = sounds[_pick(clip, list(sounds), "song")]
            root = str(self.path.parent) + os.sep
            A["music"] = dict(A.get("music") or {}, file=path[len(root):] if path.startswith(root) else path)
        if not A.get("music"):
            raise Wrong("There is no music yet. Name a song.")
        if volume is not None:
            if _yes(only_under_speech):
                dip = {"quiet": -16, "normal": -6, "loud": -2, "off": -60}.get(str(volume).lower())
                if dip is None:
                    raise Wrong("volume must be quiet, normal, loud or off.")
                A["duck_db"] = dip
                return "The music is now %s while somebody speaks, and as before elsewhere." % str(volume).lower()
            level = {"quiet": -20, "normal": -13, "loud": -7, "off": None}.get(str(volume).lower(), "?")
            if level == "?":
                raise Wrong("volume must be quiet, normal, loud or off.")
            if level is None:
                A.pop("music")
                return "The music is off."
            A["music"]["gain_db"] = level
        return "Music: %s." % Path(A["music"]["file"]).name

    @step(sound=("string", "What it is, in a few words, such as: a wooden door closing, whoosh, crowd cheering."), shot=("string", "Shot it belongs to."),
          start=("number", "Seconds after the shot begins at which the sound should hit. Default 0."), volume=("string", "How loud. off takes this sound out again.", ("quiet", "normal", "loud", "off")),
          when_seen=("string", "Instead of start: play it when this is seen, such as: the door closes."))
    def add_sound(self, sound, shot=None, start=0, volume="normal", when_seen=None):
        """Add a sound effect at a moment. For a song, use set_music."""
        from . import soundfind
        words, moved, cues = str(sound).strip(), "", self.E.setdefault("audio", {}).setdefault("sfx", [])
        level = {"quiet": -8., "normal": 0., "loud": 5., "off": None}.get(str(volume).lower(), "?")
        if level == "?":
            raise Wrong("volume must be quiet, normal, loud or off.")
        named = lambda e: str(e.get("id") or e.get("type") or e.get("sample") or Path(str(e.get("file"))).stem)
        mine = lambda e: named(e).lower().replace("-", " ").startswith(words.lower().replace("-", " ")) and (not shot or e.get("shot") == s["name"])
        s = self._shot(shot) if shot else None
        if level is None:
            gone = [e for e in cues if mine(e)]
            if not gone:
                raise Wrong("There is no sound called %s%s. The sounds are: %s." % (words, " in " + s["name"] if s else "", ", ".join(map(named, cues)) or "none"))
            cues[:] = [e for e in cues if e not in gone]
            return "Took out %s." % words
        if when_seen:
            s, start, moved = self._meet(when_seen, shot)
        elif not s:
            raise Wrong("add_sound needs the name of a shot, or when_seen.")
        at = _num(start, "start", 0, 36000)
        if at >= s["frames"] / self.fps:
            raise Wrong(self._too_late(s, start))
        try:
            found = soundfind.best(words, self.path.parent / "sounds")
        except ValueError as exc:
            raise Wrong(str(exc))
        frame = int(round(at * self.fps))
        cue = dict(found["use"], id=self._sound_id(soundfind.slug(words), cues, s, frame), shot=s["name"], frame=frame, align="start" if found.get("seconds", 0) > 3 else "peak")
        if "file" in cue:
            cue["file"] = str(Path(cue["file"]).relative_to(self.path.parent))
        cue["gain_db"] = level + (0 if "sfx_vs_voice_db" in self.E["audio"] else -4)
        same = [e for e in cues if e.get("shot") == s["name"] and abs(e.get("frame", 0) - frame) <= .1 * self.fps]
        cues[:] = [e for e in cues if e not in same] + [cue]        # one moment, one sound: two at once turn to mush
        return "Added %s to %s: it hits %s s after the shot begins.%s%s%s" % (words, s["name"], _s(at), " It replaces the sound that was there." if same else "",
                                                                          " Nothing here is exactly that, so this is the nearest: %s." % found["nearest"] if found.get("nearest") else "", moved)

    def _smooth(self, s, speed):
        """Slow motion this shot can draw in-between frames for, and needs to."""
        from . import footage
        return not (s.get("hold") or s.get("reverse") or "step" in s) and footage.repeats(self._file(s["source"]), speed, self.fps)

    @staticmethod
    def _sound_id(name, cues, s, frame):
        taken = {e.get("id") for e in cues if not (e.get("shot") == s["name"] and abs(e.get("frame", 0) - frame) <= 2)}
        return next(x for x in [name] + ["%s-%d" % (name, k) for k in range(2, 999)] if x not in taken)

    def _seen(self, what, names, top=4):
        """[(clip, start, end, best second)], best first; None when pictures can't be searched here."""
        from . import find
        paths = {self.clips()[n]: n for n in names}
        what = re.sub(r"^(when|where|the moment( when)?)\s+", "", str(what).strip())
        try:
            rows = find.run(what, list(paths), top=top)["seen"]
        except (ValueError, OSError):
            return None
        real = {os.path.realpath(p): n for p, n in paths.items()}
        return [(real[os.path.realpath(r["clip"])], r["start_s"], r["end_s"], r["at_s"]) for r in rows] or None

    def _meet(self, what, shot):
        """The shot and second where something is seen; the shot slides along its clip when it would miss it."""
        if shot:
            s = self._shot(shot)
            if not s.get("source"):
                raise Wrong("%s has no clip to look in." % s["name"])
            names = [s["source"]]
        else:
            names = list(dict.fromkeys(q["source"] for q in self.E["shots"] if q.get("source")))
        rows = self._seen(what, names, 1)
        if not rows:
            raise Wrong("Pictures can't be searched here. Use find_moment to see when things move, then give start.")
        clip, a, b, best = rows[0]
        using = [s] if shot else [q for q in self.E["shots"] if q.get("source") == clip]
        speed = lambda q: q.get("speed", 1) if isinstance(q.get("speed", 1), (int, float)) else 1
        for q in using:
            first, last = q.get("in_s", 0), q.get("in_s", 0) + q["frames"] / self.fps * speed(q)
            if first <= a and best + .4 <= last:
                return q, (a - first) / speed(q), ""
        q = using[0]
        if any(x[1] > .5 for x in self._spoken(q)):
            raise Wrong("%s is seen at %s-%s s of clip %s, but %s is playing what somebody says there. Add another shot of %s first." % (what, _s(a), _s(b), clip, q["name"], clip))
        span = q["frames"] / self.fps * speed(q)
        q["in_s"] = round(max(0, min(a - .3, self._facts(clip)["length"] - span)), 3)
        return q, max(0, (a - q["in_s"]) / speed(q)), " %s now plays its clip from %s s, so that %s is in it." % (q["name"], _s(q["in_s"]), what)

    @step(what=("string", "What the picture shows, in a few words, such as: a red car."), clip=("string", "Look only in this clip."))
    def find_moment(self, what, clip=None):
        """Find when something is seen in the clips. Gives the clip and the seconds."""
        names = [_pick(clip, list(self.clips()), "clip")] if clip else [n for n in self.clips() if self._facts(n)["kind"] == "video"]
        rows = []
        for n, first, last, best in (self._seen(what, names) or [])[:3]:
            rows.append("%s, %s-%s s%s" % (n, _s(first), _s(last), " (best match)" if not rows else ""))
            for s in self.E["shots"]:
                a = s.get("in_s", 0)
                if s.get("source") == n and a <= best < a + s["frames"] / self.fps * (s.get("speed", 1) if isinstance(s.get("speed", 1), (int, float)) else 1):
                    rows[-1] += ": in the edit this is shot %s, %s s after the shot begins" % (s["name"], _s(max(0, first - a)))
            if not any(s.get("source") == n and s.get("in_s", 0) <= best < s.get("in_s", 0) + s["frames"] / self.fps for s in self.E["shots"]):
                rows[-1] += ": not in the edit. To show it, let a shot of %s start near %s s" % (n, _s(max(0, first - .3)))
        if not rows:
            moves = ["%s: %s" % (n, ", ".join("%s-%s s" % (_s(a), _s(b)) for a, b in self._facts(n)["moves"])) for n in names if self._facts(n).get("moves")]
            return "Pictures can't be searched here. Something moves at: %s." % ("; ".join(moves) or "no particular time")
        return "Seen at:\n" + "\n".join(rows) + "\nTo show words at that moment, call add_text with when_seen=\"%s\"; it finds the place by itself." % str(what).strip()

    @step(clip=("string", "Clip to show."), shot=("string", "Name of the shot in which somebody speaks."), words=("string", "Words from what they say at that moment, such as: our new cafe. Default a good place."),
          start=("number", "Second in the clip to show from. Default the first part that isn't used yet."), seconds=("number", "How long to show it. Default 2.5. Give the length of the shot to cover all of it. Calling this again with the same clip changes what is there."))
    def cover_speech(self, clip, shot, words=None, start=None, seconds=None):
        """Show other footage while somebody keeps talking. Their voice goes on; only the picture changes. Use this instead of add_shot when the talking should not be interrupted."""
        s, c = self._shot(shot), self._clip(clip)
        lines = [ln for ln, share in self._spoken(s) if share > .3]
        if not lines:
            raise Wrong("Nobody speaks in %s. Use add_shot to add %s as a shot of its own." % (s["name"], c))
        if c == s["source"]:
            raise Wrong("%s is the clip they are already speaking in. Choose another one: %s." % (c, ", ".join(n for n in self.clips() if n != c and self._facts(n)["kind"] == "video") or "there is none"))
        f = self._facts(c)
        if f["kind"] not in ("video", "photo") or f.get("screen"):
            raise Wrong("%s can't be shown over speech%s." % (c, ": it was filmed on a %s screen" % f["screen"] if f.get("screen") else ""))
        n, span = s["frames"], lambda L: (L.get("start") or 0, L.get("end") or s["frames"])
        mine = [L for L in s.get("layers", []) if rhythm.covers(L) and L["source"] == c]
        taken = [span(L) for L in s.get("layers", []) if rhythm.covers(L) and L["source"] != c]
        whole = seconds is not None and _num(seconds, "seconds", .3, 60) * self.fps >= .8 * n
        said = [(max(0, int(round((a - s.get("in_s", 0)) * self.fps))), t) for ln in lines for a, _, t in ln["words"]]
        long = max(int(self.fps), int(round(_num(2.5 if seconds is None else seconds, "seconds", .3, 60) * self.fps)))
        if whole:
            at, long = 0, n
        elif words:
            plain = lambda t: re.sub(r"\W+", "", t.lower())
            want, best = [plain(x) for x in str(words).split() if plain(x)], (0, None)
            for i in range(len(said)):
                near = difflib.SequenceMatcher(None, "".join(want), "".join(plain(t) for _, t in said[i:i + len(want)])).ratio()
                best = max(best, (near, said[i][0]), key=lambda r: r[0])
            if best[0] < .6:
                raise Wrong('"%s" is not said in %s. They say: %s' % (words, s["name"], " ".join(ln["text"] for ln in lines)))
            at = best[1]
        else:           # let the viewer meet the speaker first, and come back to them at the end
            free = [a for a, _ in said if a >= 1.2 * self.fps and a + long <= n - .8 * self.fps and all(a >= y + self.fps or a + long <= x - self.fps for x, y in taken)]
            opens = {max(0, int(round((ln["words"][0][0] - s.get("in_s", 0)) * self.fps))) for ln in lines}
            if not free and n > 3 * self.fps and not taken:
                at = int(1.2 * self.fps)
                long = max(int(self.fps), min(long, n - at - int(.8 * self.fps)))
            elif not free:
                raise Wrong("There is no free place for it in %s. Give the words it should be shown over, or fewer seconds." % s["name"])
            else:
                at = next((a for a in free if a in opens), free[0])
        if at < .5 * self.fps:              # and so does one just after it
            at, long = 0, long + at
        end = min(n, at + long)
        if n - end < .5 * self.fps:         # a flash of the speaker just before the cut looks like a mistake
            end = n
        mine = [L for L in mine if not words or at < span(L)[1] and end > span(L)[0]]      # the same clip again, elsewhere, is a second one
        clash = next(((x, y) for x, y in taken if at < y and end > x), None)
        if clash:
            raise Wrong("Something else is already shown over %s from %s to %s s. Choose other words." % (s["name"], _s(clash[0] / self.fps), _s(clash[1] / self.fps)))
        length = f.get("length") or 1e9
        if start is None:
            used, start, need = sorted((r[3], r[4]) for r in rhythm._spans(dict(self.E, shots=[dict(x, layers=[L for L in x.get("layers", []) if not any(L is m for m in mine)]) for x in self.E["shots"]])) if r[2] == c), 0., (end - at) / self.fps
            for a, b in used:
                if start + need > a and start < b:
                    start = b
            if start + need > length:
                start = 0.
        start = min(_num(start, "start", 0, 36000), max(0., length - .2))
        end = min(end, at + max(2, int((length - start) * self.fps)))
        s["layers"] = [L for L in s.get("layers", []) if not any(L is m for m in mine)]
        k = sum(1 for L in s["layers"] if self._behind(L) or L.get("type") == "panel")
        s["layers"].insert(k, {"type": "panel", "source": c, "box": [0, 0, 1, 1], "in_s": round(start, 3), "start": at, "end": end})
        heard = " ".join(t for a, t in said if at - 1 <= a < end)
        return 'While they say "%s", %s is shown for %s s.' % (heard, c, _s((end - at) / self.fps))

    @step(lines=("array", "Line numbers to use, in order, from the list of lines. Default every good line. An empty list makes a video without talking."), clip=("string", "Clip in which they are said. Default the one with most to say."),
          show=("array", "Names of the other clips to show before, over and after the talking; the first one opens the video. Default all that fit."), title=("string", "Words to write on screen, such as a name."),
          seconds=("number", "How long the whole video should be. Default as long as it needs."), talking=("string", "Where the talking comes. Default early.", ("early", "end")))
    def new_video(self, lines=None, clip=None, show=None, title=None, seconds=None, talking="early"):
        """Make a whole new video from the footage in one go: what somebody says, other clips before, over and after it, a title, zooms and an ending. It replaces every shot there is now. Use it when they ask for a new video, reel, intro or teaser, then change what they want different."""
        limit = rhythm.LIMIT.get(self.E.get("profile"), 4.)
        good = lambda n: [i for i, ln in enumerate(self._facts(n)["lines"]) if not ln["why"]]
        names = self.clips()
        who = self._clip(clip) if clip else None
        opener = None
        if not who or lines and not self._facts(who)["lines"]:      # they named a clip where nobody speaks, but want these lines
            opener, who = who, max(names, key=lambda n: len(good(n)), default=None)
        silent = lines is not None and not lines or not who or not self._facts(who)["lines"]
        have = [] if silent else self._facts(who)["lines"]
        who = None if silent else who       # then every clip is a picture, also the one they named
        picks = [int(_num(x, "line", 1, len(have))) - 1 for x in (re.findall(r"\d+", lines) if isinstance(lines, str) else lines if isinstance(lines, (list, tuple)) else [lines])] if lines and have else good(who) if have else []
        slips = [i for i in picks if have[i]["why"]]
        picks = [i for i in dict.fromkeys(picks) if i not in slips]
        if have and not picks:
            raise Wrong("Every line you gave is a mistake or cut short. The good ones are: %s." % ", ".join("%d" % (i + 1) for i in good(who)))
        usable = [n for n in names if n != who and self._facts(n)["kind"] in ("video", "photo") and not self._facts(n).get("screen")]
        if show:
            show = [self._clip(x) for x in (re.split(r"\s*,\s*", show) if isinstance(show, str) else show)]
            bad = [n for n in show if n not in usable and n != who]
            if bad:
                raise Wrong("%s can't be shown there. These can: %s." % (bad[0], ", ".join(usable) or "none"))
            show = [n for n in dict.fromkeys(([opener] if opener in usable else []) + show) if n != who]
        else:
            show = usable
        if silent and not show:
            raise Wrong("There are no clips to make it from.")
        want = _num(seconds, "seconds", 1, 600) if seconds else None
        most = UNDER.search(self.asked)
        if want and most and want >= float(most.group(1)):
            want = max(1., float(most.group(1)) - .2)       # "under 9 seconds" is not 9
        span = lambda rows: sum(have[i]["to"] - have[i]["from"] for i in rows)
        left = []
        while want and len(picks) > 1 and span(picks) > want + .3:
            left.insert(0, picks.pop())

        old = [s["name"] for s in self.E["shots"]]
        self.E["shots"] = []
        self.E.get("audio", {}).pop("sfx", None)
        if (self.E.get("captions") or {}).get("shots"):
            self.E["captions"].pop("shots")
        if picks:
            self.add_speech(who, [i + 1 for i in picks])
        spoken = [s["name"] for s in self.E["shots"]]
        used, extra = {}, []
        if want and show:                   # rather another clip than a video that ends too soon
            has = lambda rows: sum(9e9 if self._facts(n)["kind"] == "photo" else self._facts(n)["length"] - .5 for n in rows)
            lack = want - sum(s["frames"] for s in self.E["shots"]) / self.fps
            for n in usable:
                if n not in show and has(show) < lack:
                    extra.append(n)
                    show = show + [n]

        def around(n, long, after):         # a part of the clip that hasn't been seen yet
            f, a = self._facts(n), used.get(n, 0.)
            if f["kind"] != "photo":
                long = min(long, f["length"] - a)
            if long < .8:
                return 0.
            self.add_shot(n, long, a, after)
            used[n] = a + long
            return long
        spare = want - sum(s["frames"] for s in self.E["shots"]) / self.fps if want else 2. if picks and show else 2.5 * len(show)
        turn = [n for n in show for _ in (0, 1)] if len(show) == 1 else show + show
        if silent:
            each = min(limit - .5, max(1.2, spare / max(len(show), round(spare / 2.5))))
            for n in show * 4:
                if spare > .1:
                    spare -= around(n, spare if spare < each + .8 else each, "end")
            turn = []
        if spare >= .8 and turn:
            late = str(talking).lower() == "end"
            opening = around(turn[0], min(limit - .5, spare if spare < 2 else max(1.5, spare / (len(show) if late and len(show) > 1 else 2))), "start")
            spare -= opening
            for n in turn[1:]:
                if spare < .8:
                    break
                spare -= around(n, min(limit - .5, spare), next(s["name"] for s in reversed(self.E["shots"]) if s["name"] not in spoken) if late else "end")
        if self._music():       # or the last check finds these cuts off the beat, and the model moves them by hand
            loose = copy.deepcopy(self.E["shots"])
            self.cut_to_beat()
            if rhythm.repeats(self.E):
                self.E["shots"] = loose
            end = self.E["shots"][-1]
            room = int(round((want or 0) * self.fps)) - sum(s["frames"] for s in self.E["shots"][:-1])
            if want and end["name"] not in spoken and room < .8 * self.fps and len(self.E["shots"]) > 1:
                self.E["shots"].pop()           # a scrap at the end would only make it too long
            elif want and end["name"] not in spoken:
                end["frames"] = room
                self._fit(end)
        for n in used:          # the beat may have made a shot longer, so look again at what has been shown
            used[n] = max([s.get("in_s", 0) + s["frames"] / self.fps for s in self.E["shots"] if s.get("source") == n] or [0.])
        for n in [n for n in show if n not in used] + [n for n in show if n in used]:      # what hasn't been seen goes over the talking
            slow = [x for _, x, _ in rhythm.holds(self.E, limit) if x in spoken]
            if n in used and (not slow or self._facts(n)["kind"] != "photo" and self._facts(n)["length"] - used[n] < 2.2):
                continue
            for name in slow + [x for x in spoken if x not in slow]:
                try:
                    self.cover_speech(n, name, seconds=2.2)
                    used[n] = used.get(n, 0.) + 2.2
                    break
                except Wrong:
                    continue
        if title and NOTEXT.search(self.asked):
            title = None
        if title:
            self.titled = str(title).strip()
            first = self.E["shots"][-1 if silent else 0]
            self.add_text(title, first["name"], 0, None if first["name"] not in spoken else min(3., first["frames"] / self.fps), "large", "top")
        self.polish()
        self.draft = copy.deepcopy(self.E["shots"])
        total = sum(s["frames"] for s in self.E["shots"]) / self.fps
        return "Made a new video of %s s in place of %s. %s%s%s%s%s%s%s" % (
            _s(total), ", ".join(old) or "nothing", "%s says: %s" % (who, " ".join(have[i]["text"] for i in picks)) if picks else "Nobody talks in it.",
            " Also shown: %s." % ", ".join(used) if used else "", " It is titled %s." % title if title else "",
            " Left out to fit the time: %s." % " ".join('%d "%s"' % (i + 1, have[i]["text"]) for i in left) if left else "",
            " Left out as mistakes: %s." % " ".join('"%s"' % have[i]["text"] for i in slips) if slips else "",
            " %s was needed to reach %s s." % (" and ".join(extra), _s(want)) if extra else "",
            " This is all the footage there is without showing anything twice, so leave it at this length and tell the person." if want and total < want - max(.5, .05 * want) and not left else "")

    @step()
    def polish(self):
        """Finish the edit as an editor would, in one go: small zooms on talking so it doesn't sit still or jump, slow pushes on still pictures, and music that fades at the end. What is said and shown stays the same. Only for a whole video, not for one small change."""
        kept, done, size, last = self._kept(), [], 0, None
        for s in self.E["shots"]:
            if s["name"] in kept or not s.get("source") or any(e.get("type") == "transform" for e in s.get("fx", [])) or s.get("follow"):
                last = None
                continue
            n, spoken = s["frames"], [ln for ln, share in self._spoken(s) if share > .3]
            if spoken:
                offs = lambda t: int(round((t - s.get("in_s", 0)) * self.fps))
                size = 1 - size if last == s["source"] else 0
                marks, keys = [offs(ln["start"]) - 2 for ln in spoken], [(0, size)]
                for ln in spoken:       # inside a long sentence, the breath after a word will do
                    marks += [offs(b[0]) - 1 for a, b in zip(ln["words"], ln["words"][1:]) if b[0] - a[1] > .12 or a[2].strip()[-1:] in ",.;:?!"]
                hidden = [(L.get("start") or 0, L.get("end") or n) for L in s.get("layers", []) if rhythm.covers(L)]
                for m in sorted(set(marks)):
                    if m - keys[-1][0] >= 2.2 * self.fps and n - m >= 1.2 * self.fps and not any(a <= m <= b for a, b in hidden):
                        size = 1 - size
                        keys.append((m, size))
                if len(keys) > 1:
                    zoom = {"curve": {"version": 1, "clock": "local_frame", "keys": [dict({"frame": f, "value": 1.12 if z else 1.}, **({"interp": "hold"} if i < len(keys) - 1 else {}))
                                                                                       for i, (f, z) in enumerate(keys)]}}
                    done.append("%s: %d zoom%s where a new thought starts" % (s["name"], len(keys) - 1, "s" if len(keys) > 2 else ""))
                elif n > 3 * self.fps:
                    zoom = {"from": 1.12, "to": 1.04} if size else {"from": 1., "to": 1.08}
                    done.append("%s: a slow push" % s["name"])
                else:
                    zoom = 1.12 if size else None
                    if zoom:
                        done.append("%s: a closer view, so the cut doesn't jump" % s["name"])
                last = s["source"]
            else:
                last, zoom = None, None
                if n > 1.6 * self.fps and not self._facts(s["source"]).get("moves") and not s.get("chroma_key"):
                    zoom = {"from": 1., "to": round(1 + min(.08, .025 * n / self.fps), 3)}
                    done.append("%s: a slow push" % s["name"])
            if zoom:
                s.setdefault("fx", []).insert(0, {"type": "transform", "zoom": zoom})
        music = self.E["audio"].get("music")
        if music and "fade_out_s" not in music and not kept:
            music["fade_out_s"] = round(min(1.5, .12 * sum(s["frames"] for s in self.E["shots"]) / self.fps), 2)
            done.append("the music fades at the end")
        return "Polished. " + "; ".join(done) + "." if done else "There was nothing left to polish."

    def _editor(self):
        """What an editor would still change in a video that was mostly made in this request. Advice, never a demand."""
        old = {s["name"]: s for s in self.first["shots"]}
        total = sum(s["frames"] for s in self.E["shots"])
        fresh = sum(s["frames"] for s in self.E["shots"] if s["name"] not in old or any(old[s["name"]].get(k) != s.get(k) for k in ("source", "in_s", "frames")))
        if fresh < .5 * total and not re.search(r"\b(boring|lively|livelier|polish|professional|engaging|dynamic|energy|make (me )?a|create|build)\b", self.asked, re.I):
            return ""
        out, limit = [], rhythm.LIMIT.get(self.E.get("profile"), 4.)
        spare = [n for n in self.clips() if self._facts(n)["kind"] == "video" and not self._facts(n).get("screen") and not any(r[2] == n for r in rhythm._spans(self.E))]
        for long, name, _ in rhythm.holds(self.E, limit)[:2]:
            s = self._shot(name)
            talk = [ln for ln, share in self._spoken(s) if share > .3]
            out.append("%s shows the same picture for %s s, which feels slow. Use %s." % (name, _s(long), "cover_speech to show %s while they talk, or polish" % (" or ".join(spare[:2]) or "another clip")
                                                                                           if talk else "polish, or make it shorter"))
        for clip, a, b, one, two in rhythm.repeats(self.E)[:2]:
            out.append("The same part of %s (%s-%s s) is shown twice, in %s and %s. Use another part." % (clip, _s(a), _s(b), one, two))
        if rhythm.jumps(self.E):
            out.append("The person seems to jump at the cut into %s. Use polish." % " and ".join(rhythm.jumps(self.E)[:3]))
        music = self.E["audio"].get("music")
        if music and "fade_out_s" not in music and not out:
            out.append("The music stops dead at the end. Use polish.")
        return "An editor would still change this, unless they asked for it:\n- " + "\n- ".join(out) + "\n" if out else ""

    @step()
    def undo_change(self):
        """Take back your last change."""
        if not self.undo_stack:
            raise Wrong("There is nothing of yours to undo.")
        now = self.E
        fsutil.atomic_write(self.path, self.undo_stack.pop())
        self._load()
        self._plan(now)
        self._brief_follows()
        return "Took back the last change."

    # ---- is it good enough to hand over?
    def problems(self):
        """What a viewer would notice, each with the step that fixes it. Things that were already so before are left alone."""
        now = self._problems(self.E)
        mine, self.E = self.E, copy.deepcopy(self.first)
        try:
            before = self._problems(self.E)
        except (KeyError, ValueError, OSError, TypeError):
            before = {}
        finally:
            self.E = mine
        return [v for k, v in now.items() if k not in before or k == "length"]        # a length they asked for counts whatever it was before

    def _problems(self, E):
        out, at, heard = {}, 0, {}
        grid = self._music()
        shots = E["shots"]
        if not shots:
            return {"empty": "The edit has no shots. Use add_shot or add_speech."}
        for s in shots:
            n = s["frames"]
            for ln, share in self._spoken(s):
                if share > .8:
                    if ln["start"] in heard.get(s["source"], {}):
                        out["twice", ln["text"]] = '"%s" is heard twice, in %s and in %s. Use remove_shot on the one that isn\'t needed.' % (ln["text"], heard[s["source"]][ln["start"]], s["name"])
                    heard.setdefault(s["source"], {}).setdefault(ln["start"], s["name"])
                if .06 < share < .94:
                    out["cut", s["name"], ln["text"]] = '%s cuts off in the middle of "%s". Use add_speech with replace="%s", or change its length.' % (s["name"], ln["text"], s["name"])
                elif share >= .94 and ln["why"]:
                    out["slip", ln["text"]] = '"%s" is still in %s and sounds like a mistake. Use add_speech without that line, unless they want it.' % (ln["text"], s["name"])
            if s.get("source") and self._facts(s["source"]).get("screen") and not s.get("chroma_key"):
                out["screen", s["name"]] = "The %s screen is still visible in %s. Use replace_background." % (self._facts(s["source"])["screen"], s["name"])
            for L in s.get("layers", []):
                if L.get("type") == "text" and L.get("read", True):
                    a, b = L.get("start", 0), min(n, L.get("end", n))
                    need = max(1., .3 * len(L.get("text", "").split()))
                    if (b - a) / self.fps < need - .1:
                        out["read", L.get("text")] = 'There is no time to read "%s": it shows for %s s and needs %s s.' % (L.get("text", ""), _s((b - a) / self.fps), _s(need))
                    if isinstance(L.get("size"), (int, float)) and L["size"] < .031:
                        out["size", L.get("text")] = '"%s" is too small to read on a phone. Use change_text with size medium.' % L.get("text", "")
            at += n
        if grid:
            late = self._late(grid)
            if late and len(late) < len(shots) - 1 or late and re.search(r"\b(beat|song|music|rhythm)\b", self.asked, re.I):
                out["beat"] = "These cuts miss the beat: into %s. Use cut_to_beat." % ", ".join(late)
        want = re.search(r"\b(\d+(?:\.\d+)?)[ -]?(?:s|sec|secs|second|seconds)\b[ -]?(?:long )?(?:video|reel|edit|clip|film|teaser|ad|story|short|version|cut)\b", self.asked, re.I)
        if want and abs(at / self.fps - float(want.group(1))) > max(.5, .05 * float(want.group(1))):
            out["length"] = "They asked for %s s and the edit is %s s long. Add, remove or resize shots." % (want.group(1), _s(at / self.fps))
        most = UNDER.search(self.asked)
        if most and at / self.fps > float(most.group(1)) and re.search(r"\b(video|reel|edit|clip|film|teaser|ad|intro|whole|start over|from scratch)\b", self.asked, re.I):
            out["length"] = "They asked for no more than %s s and the edit is %s s long. Shorten or remove a shot, but keep every line whole." % (most.group(1), _s(at / self.fps))
        if NOTEXT.search(self.asked):
            seen = [L.get("text", "") for s in shots for L in s.get("layers", []) if L.get("type") == "text"]
            if seen:
                out["notext"] = 'They want no text, and "%s" is on screen. Use change_text with remove.' % seen[0]
        elif self.titled and self.titled.lower() in self.asked.lower() and not any(self.titled.lower() in str(L.get("text", "")).lower() for s in shots for L in s.get("layers", [])):
            out["title"] = 'The words "%s" were asked for and are no longer on screen. Use add_text.' % self.titled
        return out

    def _changes(self):
        """The difference from the edit they had, in words, for checking against what they asked."""
        old, new = {s["name"]: s for s in self.first["shots"]}, {s["name"]: s for s in self.E["shots"]}
        size = lambda E: "%d x %d" % (E["canvas"]["width"], E["canvas"]["height"])
        out = ["the video went from %s to %s" % (size(self.first), size(self.E))] if size(self.first) != size(self.E) else []
        out += ["added shot %s" % n for n in new if n not in old] + ["removed shot %s" % n for n in old if n not in new]
        for n in new:
            if n in old and old[n] != new[n]:
                a, b = old[n], new[n]
                if a.get("frames") != b["frames"] and a.get("frames"):
                    out.append("%s went from %s to %s s" % (n, _s(a["frames"] / self.fps), _s(b["frames"] / self.fps)))
                part = lambda s, key, test: [x for x in s.get(key) or [] if test(x)]
                zoom, over = (lambda e: e.get("type") == "transform"), rhythm.covers
                sides = [dict(s, fx=part(s, "fx", lambda e: not zoom(e)), zoom=part(s, "fx", zoom), layers=part(s, "layers", lambda L: not over(L)), over=part(s, "layers", over)) for s in (a, b)]
                a, b = sides
                rest = [w for k, w in (("fx", "its look"), ("zoom", "its camera"), ("over", "the other footage shown over it"), ("layers", "its text"), ("in_s", "where it starts in the clip"), ("speed", "its speed"), ("keep_audio", "its sound"),
                                       ("chroma_key", "its background")) if a.get(k) != b.get(k)]
                if rest:
                    out.append("%s: %s changed" % (n, " and ".join(rest)))
        if [n for n in old if n in new] != [n for n in new if n in old]:
            out.append("the order is now " + ", ".join(new))
        part = lambda E, sfx: E.get("captions") if sfx is None else [v for k, v in sorted((E.get("audio") or {}).items()) if (k == "sfx") == sfx and v]
        for k, w in ((None, "the captions"), (False, "the music"), (True, "the sound effects")):
            if part(self.first, k) != part(self.E, k) and (part(self.first, k) or part(self.E, k)):
                out.append(w + " changed")
        return out

    @step(message=("string", "What to tell the person: one or two plain sentences on what you changed."))
    def finish(self, message):
        """Call this when the whole request is done. It checks the edit first and tells you if something is still wrong."""
        bad = self.problems()
        if bad and self.asked_twice != "problems":
            self.asked_twice = "problems"
            return "Not finished yet:\n- " + "\n- ".join(bad[:5]) + "\nFix these, or call finish again if they are what the person asked for."
        also = self._editor()
        if also and not self.advised:
            self.advised = True
            return "Not finished yet. " + also + "Do this now, then call finish again. Don't leave it for the person to do."
        changed = self._changes()
        # A clean first cut that covers the request: asking for a second look made small models take it apart again.
        if self.draft and self.draft == self.E["shots"] and not bad and not also and not MORE.search(self.asked):
            self.asked_twice = True
        if not self.asked_twice and self.asked:
            self.asked_twice = True
            return "Check before you hand it over. They asked: \"%s\"\nWhat changed: %s.\n%s\nIf a part of the request is missing or something changed that they didn't ask for, fix it now. If all of it is done, call finish again." % (
                self.asked, "; ".join(changed) or "nothing", self.timeline())
        self.done = str(message).strip()
        self._brief_follows(done=True)
        return "Finished."

    def call(self, name, given):
        """Run one step. Always answers in words the model can act on."""
        if name not in STEPS:
            near = difflib.get_close_matches(str(name), STEPS, 1)
            return "There is no step called %s.%s The steps are: %s." % (name, " Did you mean %s?" % near[0] if near else "", ", ".join(STEPS)), True
        given = {k: v for k, v in (given or {}).items() if v is not None and v != ""} if isinstance(given, dict) else {}
        allowed = STEPS[name]["args"]
        odd, missing = [k for k in given if k not in allowed], [k for k in STEPS[name]["needs"] if k not in given]
        key = json.dumps([name, given], sort_keys=True, default=str)
        saved = self.path.read_bytes()
        try:
            if self.failed.get(key):
                raise Wrong("You already tried exactly this and it didn't work: %s Do something different." % self.failed[key])
            if odd:
                raise Wrong("%s doesn't take %s. It takes: %s." % (name, ", ".join(odd), ", ".join(allowed) or "nothing"))
            if missing:
                raise Wrong("%s needs %s." % (name, " and ".join(missing)))
            self._load()
            text = getattr(self, name)(**given)
            if name == "undo_change":
                self.failed.clear()
            if name in ("find_moment", "finish", "undo_change"):
                return text if name != "undo_change" else text + "\n" + self.timeline(), False
            before = json.loads(saved)
            self._write()
            if name == "set_shape":
                self._brief_follows()
            if json.loads(self.path.read_bytes()) == before:
                self.failed.setdefault(key, "it changes nothing, the edit is already like that.")
                return text + " Nothing is different from before.\n" + self.timeline(), False
            self.failed.clear()         # the edit is different now, so a step that was refused may work
            if self.asked_twice is True:
                self.asked_twice = False if name else True
            return text + "\n" + self.timeline(), False
        except Wrong as exc:
            if self.path.read_bytes() != saved:
                fsutil.atomic_write(self.path, saved)
            self.failed.setdefault(key, str(exc))
            return str(exc), True


def tools():
    """The steps as function-calling tools."""
    return [{"type": "function", "function": {"name": n, "description": STEPS[n]["about"], "parameters": schema(n)}} for n in STEPS]
