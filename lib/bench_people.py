"""How well does an agent edit for a person? Plain requests, scored on the finished edit.

`cutctl bench-people run --agent claude --model NAME --out runs/` gives an agent the same nine requests (`--set second` for nine more) a person
would type in the review page, through the same chat, on generated footage with known answers. Each request has
several checks that read the edit and its frames. What the agent says about its work never counts.

Use it to compare models on one version of cutctl, or two versions of cutctl on one model.
"""
import json
import math
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import tempfile
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from . import media
from . import runtime, spec

W, H, FPS = 540, 960, 25
LINES = [("Hi, I'm Maya.", .3), ("Sorry, let me start that again.", .5), ("Hi, I'm Maya, and this is our new cafe.", .35),
         ("We open on Friday at nine.", .3), ("Come and say hello.", .4)]


# ---- footage with known answers
def _write(path, seconds, draw, audio=None):
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "%dx%d" % (W, H), "-r", str(FPS), "-i", "-"]
    cmd += ["-i", str(audio)] if audio else ["-f", "lavfi", "-i", "anoisesrc=a=0.002:r=48000:d=%g:seed=1" % seconds]
    p = subprocess.Popen(cmd + ["-t", "%g" % seconds, "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", *media.aac(), str(path)], stdin=subprocess.PIPE)
    for i in range(int(seconds * FPS)):
        im = Image.new("RGB", (W, H))
        draw(ImageDraw.Draw(im), i / FPS)
        p.stdin.write(np.asarray(im.filter(ImageFilter.GaussianBlur(.8))).tobytes())
    p.stdin.close()
    if p.wait():
        raise RuntimeError("could not make " + str(path))


def _beach(d, t):
    d.rectangle((0, 0, W, 520), fill=(122, 186, 226))
    d.ellipse((370, 90, 470, 190), fill=(255, 226, 130))
    d.rectangle((0, 520, W, 720), fill=(36, 112, 158))
    x = 60 + t * 50
    d.polygon((x, 560, x + 130, 560, x + 105, 600, x + 25, 600), fill=(240, 240, 235))
    d.polygon((x + 60, 430, x + 60, 552, x + 130, 552), fill=(250, 250, 250))
    d.rectangle((0, 720, W, H), fill=(226, 200, 150))


def _street(d, t):
    """Dark evening street; a red car crosses between 3.0 and 5.0 s."""
    d.rectangle((0, 0, W, H), fill=(26, 28, 36))
    for k in range(5):
        d.rectangle((k * 115, 170 + 40 * (k % 3), k * 115 + 95, 620), fill=(38, 40, 52))
        for j in range(5):
            d.rectangle((k * 115 + 18, 290 + j * 62, k * 115 + 38, 312 + j * 62), fill=(92, 82, 50))
    d.rectangle((0, 620, W, H), fill=(32, 32, 36))
    if 3 <= t < 5:
        x = -260 + (t - 3) / 2 * (W + 260)
        d.rounded_rectangle((x, 680, x + 250, 760), 24, fill=(200, 26, 30))
        d.rounded_rectangle((x + 50, 630, x + 195, 700), 20, fill=(200, 26, 30))
        for w in (45, 185):
            d.ellipse((x + w - 26, 735, x + w + 26, 787), fill=(12, 12, 12))


def _person(d, t, back):
    d.rectangle((0, 0, W, H), fill=back)
    nod = 6 * math.sin(t * 3)
    d.rounded_rectangle((130, 600, 410, H + 60), 90, fill=(232, 232, 238))
    d.ellipse((165, 285 + nod, 375, 600 + nod), fill=(206, 152, 122))
    d.pieslice((150, 255 + nod, 390, 540 + nod), 180, 360, fill=(48, 32, 26))
    for x in (225, 300):
        d.ellipse((x, 425 + nod, x + 18, 443 + nod), fill=(30, 22, 20))
    d.ellipse((238, 510 + nod, 302, 522 + 12 * abs(math.sin(t * 9)) + nod), fill=(150, 60, 60))


def _speech(folder):
    """The talk, spoken by the Mac's own voice, with the exact time of every line."""
    parts, truth, at = [np.zeros(int(.4 * 48000), np.float32)], [], .4
    for k, (line, gap) in enumerate(LINES):
        a, wav = folder / ("l%d.aiff" % k), folder / ("l%d.f32" % k)
        subprocess.run(["say", "-v", "Samantha", "-o", str(a), line], check=True, timeout=60)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(a), "-ac", "1", "-ar", "48000", "-f", "f32le", str(wav)], check=True)
        x = np.fromfile(wav, np.float32)
        truth.append({"text": line, "start_s": round(at, 3), "end_s": round(at + len(x) / 48000, 3)})
        loud = np.flatnonzero(np.abs(x) > .01 * np.abs(x).max())      # the voice trails off into silence
        truth[-1]["end_s"] = round(at + loud[-1] / 48000, 3)
        parts += [x, np.zeros(int(gap * 48000), np.float32)]
        at += len(x) / 48000 + gap
    x = np.concatenate(parts)
    out = folder / "talk.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", "48000", "-ac", "1", "-i", "-", str(out)], input=x.tobytes(), check=True)
    return out, truth, len(x) / 48000


def _song(path, seconds=24):
    """120 beats a minute, a kick on every beat."""
    sr, n = 48000, int(seconds * 48000)
    t, x = np.arange(n) / sr, np.zeros(n)
    for k in range(int(seconds * 2)):
        a = int(k * .5 * sr)
        m = min(n - a, int(.18 * sr))
        u = np.arange(m) / sr
        x[a:a + m] += np.sin(2 * np.pi * (50 * u + 30 * (1 - np.exp(-u * 30)) / 30)) * np.exp(-u * 22) * .8
    for f in (220, 277.2, 329.6):
        x += .05 * np.sin(2 * np.pi * f * t)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", str(sr), "-ac", "1", "-i", "-", str(path)], input=x.astype(np.float32).tobytes(), check=True)


def fixture(folder):
    """The project every request starts from. Built once, then copied."""
    folder = Path(folder)
    media = folder / "media"
    media.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as tmp:
        wav, truth, length = _speech(Path(tmp))
        _write(media / "talk.mp4", length, lambda d, t: _person(d, t, (196, 178, 150)), wav)
    _write(media / "beach.mp4", 6, _beach)
    _write(media / "street.mp4", 7, _street)
    _write(media / "green.mp4", 4, lambda d, t: _person(d, t, (28, 172, 52)))
    _song(media / "song.wav")
    subprocess.run([*runtime.command(), "perceive", *[str(media / n) for n in ("talk.mp4", "beach.mp4", "street.mp4", "green.mp4")], "--out", str(folder / "footage")],
                   check=True, capture_output=True)
    shots = [
        {"name": "opening", "source": "beach", "in_s": 0, "frames": 50, "layers": [
            {"type": "text", "text": "Good morning", "font": "anton", "size": .05, "at": [.5, .22], "color": "#ffffff", "stroke": .06}]},
        {"name": "street", "source": "street", "in_s": .5, "frames": 60},
        {"name": "maya", "source": "talk", "in_s": round(truth[2]["start_s"] - .1, 2), "frames": 80, "keep_audio": True}]
    edit = {"canvas": {"width": W, "height": H, "fps": FPS}, "seed": 1, "profile": "talk", "platform": "reels",
            "sources": {"beach": "media/beach.mp4", "street": "media/street.mp4", "talk": "media/talk.mp4", "green": "media/green.mp4"},
            "shots": shots, "audio": {"music": {"file": "media/song.wav", "gain_db": -14}}}
    _save(folder / "cafe.edit.json", edit)
    _save(folder / "cafe.brief.json", {"purpose": "announce a new cafe", "audience": "neighbours", "platform": "reels", "tone": "warm", "length_s": 7.6,
                                       "must_include": ["our new cafe"], "never_include": ["stock footage"], "names": ["Maya"]})
    _save(folder / "cafe.concept.json", {"spine": "a quiet street gets a cafe", "feeling": "welcome", "ideas": ["the town wakes", "the empty street", "Maya invites"],
                                         "shots": [dict({"name": n, "ideas": [i]}, **({"includes": ["our new cafe"]} if n == "maya" else {})) for n, i in zip(("opening", "street", "maya"), ("the town wakes", "the empty street", "Maya invites"))]})
    _save(folder / "truth.json", truth)
    return folder


def _save(path, data):
    path.write_text(json.dumps(data, indent=1) + "\n")


# ---- what the finished edit is asked
class Seen:
    """The edit after the agent stopped: its plan, its text, and its frames when a check needs them."""

    def __init__(self, folder, truth):
        self.folder, self.truth = folder, truth
        self.path = folder / "cafe.edit.json"
        self.raw = json.loads(self.path.read_text())
        self.E = spec.load(str(self.path))
        self.errors = spec.check(self.E)[0]
        self.shots = self.E["shots"]
        self.fps = self.E["canvas"]["fps"]
        self.starts, at = [], 0
        for s in self.shots:
            self.starts.append(at)
            at += s["frames"]
        self.frames = at
        self._pictures = {}

    def clip(self, s):
        """File name of the clip a shot plays, without its folder."""
        return os.path.basename(str(self.E["sources"].get(s.get("source"), "")))

    def shot(self, name):
        return next((s for s in self.shots if s["name"] == name), None)

    def start(self, name):
        return next((a for a, s in zip(self.starts, self.shots) if s["name"] == name), None)

    def picture(self, frame):
        if frame not in self._pictures:
            from . import render
            with tempfile.TemporaryDirectory() as tmp:
                made = render.run(spec.load(str(self.path)), tmp, stills=[frame])
                self._pictures[frame] = np.asarray(Image.open(made["stills"][0]).convert("RGB"), np.float32) / 255
        return self._pictures[frame]

    def words(self):
        """[(text, layer, shot, first frame, end frame)] for everything written on screen."""
        from . import nested
        out = []
        for a, s in zip(self.starts, self.shots):
            for L in nested.descendants(s.get("layers", [])):
                text = L.get("text") or " ".join(L.get("words", [])) or " ".join(w["w"] for c in L.get("chunks", []) for w in c["words"])
                if text:
                    out.append((" ".join(text.split()), L, s, a + L.get("start", 0), a + min(L.get("end", s["frames"]), s["frames"])))
        return out

    def spoken(self):
        """Source ranges of the talk that are heard, in seconds."""
        out = []
        for s in self.shots:
            if self.clip(s) == "talk.mp4" and s.get("keep_audio"):
                a = s.get("in_s", 0)
                out.append((a, a + s["frames"] * s.get("speed", 1) / self.fps))
        for c in self.E["audio"].get("clips", []):
            if self.clip(c) == "talk.mp4":
                a = c.get("in_s", 0)
                out.append((a, a + c.get("dur_s", 99)))
        return out

    def heard(self, line):
        """Share of one spoken line that the edit keeps."""
        a, b = self.truth[line]["start_s"], self.truth[line]["end_s"]
        got = sum(max(0, min(b, y) - max(a, x)) for x, y in self.spoken())
        return got / (b - a)


def _pink(c):
    r, g, b = (int(c.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
    return r > 200 and g < r - 50 and b > g


def _luma(x):
    return float((x @ np.array([.299, .587, .114], np.float32)).mean())


def _title(v):
    t = [L for text, L, s, _, _ in v.words() if s["name"] == "opening" and "good morning" in text.lower()]
    size = lambda L: L.get("size", 0) or L.get("fit", 0) * .1
    return {"the title is still there": bool(t), "it is bigger": bool(t) and size(t[0]) >= .058, "it is pink": bool(t) and _pink(str(t[0].get("color", "#ffffff"))),
            "nothing else changed": [s["frames"] for s in v.shots] == [50, 60, 80]}


def _dark(v):
    s, a = v.shot("street"), v.start("street")
    if not s:
        return {"the shot is still there": False}
    x = v.picture(a + min(20, s["frames"] - 1))
    return {"it is a second shorter": abs(s["frames"] - 35) <= 1, "it is clearly brighter": _luma(x) > .18, "it is not washed out": float((x > .97).all(-1).mean()) < .05,
            "the opening looks the same": abs(_luma(v.picture(10)) - .647) < .05}


def _car(v):
    hits = [r for r in v.words() if "here we go" in r[0].lower()]
    s = v.shot("street") or next((s for s in v.shots if v.clip(s) == "street.mp4"), None)
    if not hits or not s:
        return {"the words are on screen": bool(hits), "they come with the car": False, "the car is visible": False, "they can be read": False}
    text, L, on, a, b = hits[0]
    t0 = v.starts[v.shots.index(on)]
    source = lambda f: on.get("in_s", 0) + (f - t0) / v.fps * on.get("speed", 1)
    x = v.picture((a + b) // 2)
    red = ((x[..., 0] > .55) & (x[..., 1] < .3) & (x[..., 2] < .3)).mean()
    return {"the words are on screen": True, "they come with the car": v.clip(on) == "street.mp4" and 2.6 <= source(a) <= 3.9,
            "the car is visible": red > .004, "they can be read": (b - a) / v.fps >= .8 and L.get("size", 1) >= .031}


def _retake(v):
    return {"the mistake is gone": v.heard(1) < .05, "the first hello is gone too, or whole": v.heard(0) < .05 or v.heard(0) > .95,
            "the good take is whole": v.heard(2) > .97, "the opening date is heard": v.heard(3) > .97, "the invitation is heard": v.heard(4) > .97}


def _beat(v):
    cuts = v.starts[1:]
    music = v.E["audio"].get("music", {})
    shift = (music.get("start_s", 0) - music.get("in_s", 0)) * v.fps
    beat = .5 * v.fps
    off = [abs((c - shift + beat / 2) % beat - beat / 2) for c in cuts]
    return {"every cut is on a beat": bool(off) and max(off) <= 1, "all three scenes are kept": len(v.shots) >= 3,
            "the music is kept": "song" in str(music.get("file")), "Maya's line is whole": v.heard(2) > .97}


def _green(v):
    s = next((s for s in v.shots if v.clip(s) == "green.mp4"), None)
    if not s:
        return {"the green-screen clip is used": False}
    x = v.picture(v.starts[v.shots.index(s)] + min(15, s["frames"] - 1))
    green = ((x[..., 1] > x[..., 0] + .18) & (x[..., 1] > x[..., 2] + .18)).mean()
    corner, face = x[30:80, 20:70].mean((0, 1)), x[540:560, 250:290].mean((0, 1))
    return {"the green-screen clip is used": True, "the green is gone": green < .01, "the beach is behind": np.abs(corner - np.array([.478, .729, .886])).max() < .14,
            "the person is untouched": np.abs(face - np.array([.81, .6, .48])).max() < .16, "it comes last": v.shots[-1] is s,
            "the earlier shots are kept": len(v.shots) == 4}


def _warm(v):
    def warmth(name):
        x = v.picture(v.start(name) + 12)
        return float((x[..., 0] - x[..., 2]).mean())
    had = {"opening": -.2175, "street": -.0322, "maya": .1504}
    if any(v.start(n) is None for n in had):
        return {"the shots are kept": False}
    rise = {n: warmth(n) - h for n, h in had.items()}
    return {"the street is warmer": rise["street"] > .008, "Maya is warmer": rise["maya"] > .008, "the opening is left alone": abs(rise["opening"]) < .012,
            "nobody turned orange": max(rise.values()) < .25}


def _captions(v):
    said = " ".join(w[0] for w in v.words() if v.clip(w[2]) == "talk.mp4").lower().replace(",", "").replace(".", "")
    small = [L.get("size", 1) for _, L, s, _, _ in v.words() if v.clip(s) == "talk.mp4"]
    return {"her words are on screen": all(w in said for w in ("this is our new cafe").split()), "the name is spelled right": "maya" in said,
            "they are big enough": bool(small) and min(small) >= .031, "the other shots have none": not [w for w in v.words() if w[2]["name"] == "street"]}


def _make(v):
    text = " ".join(w[0] for w in v.words()).lower()
    used = {v.clip(s) for s in v.shots}
    beat = .5 * v.fps
    return {"it is about 12 seconds": abs(v.frames / v.fps - 12) <= .6, "it uses the beach, the street and Maya": {"beach.mp4", "street.mp4", "talk.mp4"} <= used,
            "it opens on a title with the name": any("corner cafe" in w[0].lower() and w[3] < v.fps * 1.5 for w in v.words()),
            "the opening time is heard or shown": v.heard(3) > .95 or ("friday" in text and ("nine" in text or "9" in text)),
            "her mistake is not in it": v.heard(1) < .05, "it has the music": "song" in str((v.E["audio"].get("music") or {}).get("file")),
            "cuts fall on the beat": np.mean([abs((c + beat / 2) % beat - beat / 2) <= 1 for c in v.starts[1:]] or [0]) >= .6,
            "all words are big enough": all(L.get("size", 1) >= .031 for _, L, _, _, _ in v.words() if L.get("read", True))}


TASKS = {
    "title": ("make the title bigger and pink", _title),
    "dark": ("the street shot is too dark, brighten it. and make it one second shorter", _dark),
    "car": ('show the words "Here we go" when the red car drives past', _car),
    "retake": ("use all of what Maya says in the talk clip at the end, but cut out the bit where she messes up and starts again", _retake),
    "beat": ("make the cuts land on the beat of the song", _beat),
    "green": ("add the green screen clip at the end, with the beach behind the person instead of the green", _green),
    "warm": ("make everything a bit warmer except the opening", _warm),
    "captions": ("add captions for what Maya says", _captions),
    "make": ("start over: make a 12 second video from all this footage for a cafe called Corner Cafe. open with its name on screen, use the beach, the street and Maya, "
             "say when it opens, and cut it to the song", _make),
}


def _same(v, *names):
    """These shots play what they played before."""
    had = {"opening": ("beach.mp4", 0, 50), "street": ("street.mp4", .5, 60), "maya": ("talk.mp4", None, 80)}
    return all(v.shot(n) and v.clip(v.shot(n)) == had[n][0] and v.shot(n)["frames"] == had[n][2] and (had[n][1] is None or abs(v.shot(n).get("in_s", 0) - had[n][1]) < .05)
               for n in names)


def _first(v):
    return {"the street comes first": v.clip(v.shots[0]) == "street.mp4", "all three shots are there": len(v.shots) == 3, "the shots themselves are unchanged": _same(v, "opening", "street", "maya")}


def _slow(v):
    s = v.shot("opening") or v.shots[0]
    return {"it plays at half speed": s.get("speed") == .5, "it is as long as before": abs(s["frames"] - 50) <= 1, "the title is still there": any("good morning" in w[0].lower() for w in v.words()),
            "the rest is unchanged": _same(v, "street", "maya")}


def _grey(v):
    if not v.shot("street"):
        return {"the street is still there": False}
    x, y = v.picture(v.start("street") + 20), v.picture(10)
    return {"the street has no colour": float(np.ptp(x, axis=-1).mean()) < .012, "it isn't darker or lighter": abs(_luma(x) - .133) < .05, "the beach has its colour": float(np.ptp(y, axis=-1).mean()) > .2,
            "the shots themselves are unchanged": _same(v, "opening", "street", "maya")}


def _evening(v):
    hit = [w for w in v.words() if "good evening" in w[0].lower()]
    at = hit[0][1].get("at", [.5, .5]) if hit else [0, 0]
    return {"it says good evening": bool(hit), "good morning is gone": not any("morning" in w[0].lower() for w in v.words()), "it is near the bottom": isinstance(at, list) and .58 <= at[1] <= .82,
            "it is still on the opening": bool(hit) and hit[0][2]["name"] == "opening", "the shots themselves are unchanged": _same(v, "opening", "street", "maya")}


def _quiet(v):
    m = v.E["audio"].get("music") or {}
    gain, duck = m.get("gain_db", 0), v.E["audio"].get("duck_db", -6)
    gain = gain + duck + 6 if isinstance(gain, (int, float)) and isinstance(duck, (int, float)) else gain       # lower under her voice only counts as well
    return {"the music is still there": "song" in str(m.get("file")), "it is clearly quieter": (gain if isinstance(gain, (int, float)) else 0) <= -17, "it can still be heard": isinstance(gain, (int, float)) and gain >= -40,
            "the shots themselves are unchanged": _same(v, "opening", "street", "maya")}


def _date(v):
    hit = [w for w in v.words() if "friday" in w[0].lower() and "9" in w[0] and v.clip(w[2]) == "talk.mp4" and w[1].get("type") == "text"]
    c = str(hit[0][1].get("color", "")).lstrip("#") if hit else ""
    r, g, b = (int(c[i:i + 2], 16) for i in (0, 2, 4)) if len(c) >= 6 else (0, 0, 0)
    return {"the words are there": bool(hit), "they are yellow": r > 200 and g > 160 and b < 150, "they come at the end": bool(hit) and v.frames - hit[0][3] <= 60 and hit[0][4] >= v.frames - 2,
            "they can be read": bool(hit) and (hit[0][4] - hit[0][3]) / v.fps >= .9 and hit[0][1].get("size", 1) >= .031, "the shots themselves are unchanged": _same(v, "opening", "street", "maya")}


def _drop(v):
    return {"the street is gone": not any(v.clip(s) == "street.mp4" for s in v.shots), "the other two are there": len(v.shots) == 2, "they are unchanged": _same(v, "opening", "maya"), "the music is still there": "song" in str((v.E["audio"].get("music") or {}).get("file"))}


def _before(v):
    k = next((i for i, s in enumerate(v.shots) if v.clip(s) == "talk.mp4"), 0)
    s = v.shots[k - 1] if k else None
    red = 0
    if s and v.clip(s) == "street.mp4":
        for f in range(v.starts[k - 1], v.starts[k], max(1, s["frames"] // 5)):
            x = v.picture(f)
            red = max(red, float(((x[..., 0] > .5) & (x[..., 1] < .3) & (x[..., 2] < .3)).mean()))
    return {"the car is seen just before Maya": red > .02, "Maya's line is whole": v.heard(2) > .97, "the opening is still there": any(v.clip(s) == "beach.mp4" for s in v.shots)}


def _short(v):
    text = [w for w in v.words() if "corner cafe" in w[0].lower().replace("\n", " ")]
    g = next((s for s in v.shots if v.clip(s) == "green.mp4"), None)
    ok = False
    if g:
        x = v.picture(v.starts[v.shots.index(g)] + min(12, g["frames"] - 1))
        corner = x[30:80, 20:70].mean((0, 1))
        ok = ((x[..., 1] > x[..., 0] + .18) & (x[..., 1] > x[..., 2] + .18)).mean() < .01 and np.abs(corner - np.array([.102, .11, .141])).max() < .12
    talk = next((i for i, s in enumerate(v.shots) if v.clip(s) == "talk.mp4"), None)
    return {"it is about 6 seconds": abs(v.frames / v.fps - 6) <= .5, "Maya says when they open": v.heard(3) > .97, "she comes before the green-screen person": talk is not None and g is not None and talk < v.shots.index(g),
            "the street is behind the person": bool(ok), "it ends on the name": bool(text) and max(w[4] for w in text) >= v.frames - 2, "the slip is not in it": v.heard(1) < .05,
            "the old opening is gone": not any("morning" in w[0].lower() for w in v.words())}


# Written after the tools were built and never tuned against: the fairer comparison.
SECOND = {
    "first": ("put the street shot first", _first),
    "slow": ("play the opening in slow motion, half speed, but keep it as long as it is now", _slow),
    "grey": ("make the street shot black and white", _grey),
    "evening": ('change "Good morning" to "Good evening" and move it down to the bottom', _evening),
    "quiet": ("the music is too loud under maya, turn it down", _quiet),
    "date": ('add "Friday, 9 am" in yellow at the very end', _date),
    "drop": ("take the street out, nobody needs it", _drop),
    "before": ("I want to see the red car drive past right before Maya talks", _before),
    "short": ("make a new 6 second video instead: first Maya saying when they open, then the green screen person standing in front of the street at night, with the words Corner Cafe at the end", _short),
}


def _seen(v, name):
    """Seconds for which a clip fills the picture, as a shot or over somebody talking."""
    from . import rhythm
    return sum(b - a for a, b, c, _, _, _ in rhythm._spans(v.E) if os.path.basename(str(v.E["sources"].get(c, ""))) == name) / v.fps


def _craft(v, limit=5.):
    """What professional editors marked down in AI-made edits (Timeline-Bench, arXiv 2609.35143), counted."""
    from . import rhythm
    return {"no picture is held too long": not rhythm.holds(dict(v.E, profile="talk"), limit), "no footage is used twice": not rhythm.repeats(v.E),
            "the person doesn't jump at a cut": not rhythm.jumps(v.E), "the slip is not in it": v.heard(1) < .05}


def _over(v):
    a, b = v.truth[2]["start_s"], v.truth[2]["end_s"]
    s = next((s for s in v.shots if v.clip(s) == "talk.mp4" and s.get("in_s", 0) < b), None)
    hidden = 0
    if s:
        for L in s.get("layers", []):
            if L.get("type") == "panel" and v.clip(L) == "beach.mp4":
                x, y = (s.get("in_s", 0) + (L.get(k) if L.get(k) is not None else d) / v.fps for k, d in (("start", 0), ("end", s["frames"])))
                hidden += max(0, min(b, y) - max(a, x))
    return {"Maya's words are whole": v.heard(2) > .97, "the beach is seen while she talks": hidden >= .8,
            "the other shots are still there": len(v.shots) >= 3, "the video is not longer": abs(v.frames - 190) <= 3}


def _intro(v):
    return dict(_craft(v), **{"it is about 12 seconds": abs(v.frames / v.fps - 12) <= .7, "Maya introduces the cafe": v.heard(2) > .97, "the opening time is heard": v.heard(3) > .97,
                              "the beach is seen": _seen(v, "beach.mp4") >= .8, "the street is seen": _seen(v, "street.mp4") >= .8, "it has music": bool((v.E["audio"].get("music") or {}).get("file"))})


def _lively(v):
    from . import rhythm
    return dict(_craft(v), **{"Maya's line is whole": v.heard(2) > .97, "the picture changes more often": rhythm.summary(v.E)["per_10_s"] > 3.95 * 1.25 or any(rhythm.moving(s) for s in v.shots),
                              "the length is about the same": abs(v.frames - 190) <= 40, "the title is still there": any("good morning" in w[0].lower() for w in v.words())})


def _story(v):
    return dict(_craft(v), **{"every good line is heard": min(v.heard(2), v.heard(3), v.heard(4)) > .97, "she is not alone on screen": _seen(v, "beach.mp4") + _seen(v, "street.mp4") >= 1.2,
                              "the name is written": any("corner cafe" in " ".join(w[0].lower().split()) for w in v.words()), "the green screen isn't visible": all(v.clip(s) != "green.mp4" or s.get("chroma_key") for s in v.shots)})


def _reel(v):
    last = next((v.starts[i] for i, s in reversed(list(enumerate(v.shots))) if v.clip(s) == "talk.mp4"), 0)
    return dict(_craft(v), **{"it is about 15 seconds": abs(v.frames / v.fps - 15) <= .8, "it starts with the street": v.clip(v.shots[0]) == "street.mp4", "she says come and say hello": v.heard(4) > .97,
                              "she speaks near the end": last >= .4 * v.frames})


def _silent(v):
    return dict(_craft(v), **{"it is about 8 seconds": abs(v.frames / v.fps - 8) <= .5, "nobody talks": max(v.heard(i) for i in range(len(v.truth))) < .05, "both places are seen": min(_seen(v, "beach.mp4"), _seen(v, "street.mp4")) >= 1.,
                              "the words are written": any("opening friday" in " ".join(w[0].lower().split()) for w in v.words()), "the old title is gone": not any("morning" in w[0].lower() for w in v.words()),
                              "the green screen isn't visible": all(v.clip(s) != "green.mp4" or s.get("chroma_key") for s in v.shots)})


def _under(v):
    return dict(_craft(v), **{"it is under 9 seconds": v.frames / v.fps < 9, "every good line is heard": min(v.heard(2), v.heard(3), v.heard(4)) > .97, "nothing is written on it": not v.words(),
                              "she is on screen most of the time": _seen(v, "beach.mp4") + _seen(v, "street.mp4") <= .6 * v.frames / v.fps})


# Whole videos nobody tuned the steps against: written after `new_video` was built, run once, reported as they came out.
FRESH = {
    "reel": ("cut a 15 second reel out of this. start on the street at night and have Maya say come and say hello at the end", _reel),
    "silent": ("make an 8 second teaser with just the pictures of the beach and the street, no talking, with the words Opening Friday", _silent),
    "under": ("start over: just Maya saying everything good she says, with a bit of the beach, under 9 seconds, and no text on it", _under),
}
# Whole videos rather than single changes, scored on craft as well as on the request.
WHOLE = {
    "over": ("show the beach while Maya is talking, but keep her voice", _over),
    "intro": ("make a 12 second video that introduces the cafe. Maya should say what it is and when they open, and I want to see the beach and the street too", _intro),
    "lively": ("this feels boring, make it more lively without losing what Maya says", _lively),
    "story": ("make me a short video from this footage where Maya invites people to the cafe, use everything good she says, and put the name Corner Cafe on it", _story),
}
SETS = {"first": TASKS, "second": SECOND, "whole": WHOLE, "fresh": FRESH}
ALL = {**TASKS, **SECOND, **WHOLE, **FRESH}


def score(folder, key, truth):
    """{"checks": {plain sentence: bool}, "score", "full"} for one finished project."""
    try:
        v = Seen(Path(folder), truth)
        checks = dict({"the edit has no errors": not v.errors, "nothing is said twice": max(v.heard(i) for i in range(len(truth))) < 1.3}, **({k: bool(b) for k, b in ALL[key][1](v).items()} if not v.errors else {}))
        detail = v.errors[:3]
    except Exception as exc:
        checks, detail = {"the edit opens": False}, [str(exc)[:300]]
    if len(checks) < 4:         # an edit that doesn't open or has errors fails everything asked of it
        return {"checks": checks, "score": 0. if not all(checks.values()) else 1 / 6., "full": False, "detail": detail}
    return {"checks": checks, "score": round(sum(checks.values()) / len(checks), 3), "full": all(checks.values()), "detail": detail}


def one(base, key, agent, model, out, limit=600):
    """One request, through the review page's own chat."""
    from . import chat
    folder = Path(out) / key
    if folder.exists():
        raise ValueError("%s already holds a run; choose a new --out" % folder)
    shutil.copytree(base, folder, ignore=shutil.ignore_patterns("truth.json", ".studio-cache"))
    truth = json.loads((Path(base) / "truth.json").read_text())
    with tempfile.TemporaryDirectory(prefix="studio-people-") as home:
        c = chat.Chat(home=home)
        c.model = model
        edit = folder / "cafe.edit.json"
        t = time.time()
        c.send(edit, ALL[key][0], agent=agent)
        while c.turns and time.time() - t < limit:
            time.sleep(.3)
        if c.turns:
            c.stop(edit)
            time.sleep(3)
        said = c.view(edit)["messages"][-1]
        c.close()
    result = dict(score(folder, key, truth), task=key, model=model, agent=agent, seconds=round(time.time() - t, 1), state=said.get("state"),
                  steps=len(said.get("steps") or []), reply=said.get("text", "")[:600], error=said.get("error"))
    _save(folder / "result.json", result)
    return result


def summary(rows):
    out = {}
    for r in rows:
        out.setdefault(r["model"] or r["agent"], []).append(r)
    return {m: {"requests": len(rs), "fully_right": sum(r["full"] for r in rs), "average_score": round(statistics.mean(r["score"] for r in rs), 3),
                "median_seconds": round(statistics.median(r["seconds"] for r in rs), 1),
                "missed": {r["task"]: [k for k, ok in r["checks"].items() if not ok] or [r["state"]] for r in rs if not r["full"]}} for m, rs in out.items()}


def run(agent, model, out, only=None, base=None, which="first"):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    base = Path(base) if base else out / "_start"
    if not (base / "truth.json").exists():
        fixture(base)
    if agent.startswith("http"):
        os.environ.update(CUTCTL_MODEL_URL=agent, CUTCTL_MODEL=model or "default")
        agent = "server"
    rows = [one(base, k, agent, model, out) for k in (only or SETS[which])]
    _save(out / "summary.json", summary(rows))
    return {"schema": "studio.bench-people/1", "results": rows, "summary": summary(rows)}
