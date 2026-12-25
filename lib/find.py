"""Find moments by describing them: "someone laughing", "wide shot of the sea", "hands on a keyboard".

Every half second of the footage is compared with the words by a small local model (SigLIP 2, Apache-2.0), and
what people say is searched in the transcript when there is one. The result is a short list of times with a
contact sheet: scores only rank, so look at the sheet before cutting.

`./studio find --setup` downloads the model once (about 410 MB, into ~/.cutctl/search). Searches never download.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import numpy as np

from . import conform, media, runtime

HOME = Path(os.environ.get("STUDIO_SEARCH_HOME", "~/.cutctl/search")).expanduser()
_BASE = "https://huggingface.co/onnx-community/siglip2-base-patch16-224-ONNX/resolve/dedd1e35000301332db9d8d769b3c0f9d5af72ad/"
FILES = {
    "vision.onnx": (_BASE + "onnx/vision_model_quantized.onnx", 94553333,
                    "5f2b401c1a4fc095702a5d45348e17ad46c4f87064085365b43c6e8eaa5c0070"),
    "text.onnx": (_BASE + "onnx/text_model_quantized.onnx", 283438275,
                  "3a0603d3a00c05a80a6ded4743c16aaac7b1e62cdcc7e362e7ce418659b96400"),
    "tokenizer.json": (_BASE + "tokenizer.json", 34363039,
                       "cb9140fae3ac5122c972d37adf83e1248471a38147ad76f8215c8872c6fd8322"),
}
PACKAGES = ("onnxruntime==1.22.1", "tokenizers==0.22.1", "numpy>=1.26,<3")
SIZE = 224
MAX_FRAMES = 4000
VIDEO = conform.VIDEO
COMMON_WORDS = set("a an the of in on at to and or with is are was were be by for from it its this that someone "
                   "somebody person people shot video clip moment when where who says saying talking about".split())


class Missing(RuntimeError):
    pass


def python():
    return HOME / "venv" / "bin" / "python"


def ready():
    """What is missing, as a sentence, or None when search can run."""
    lost = [n for n, (_, size, _) in FILES.items() if not (HOME / n).is_file() or (HOME / n).stat().st_size != size]
    if not python().exists():
        lost.append("its Python packages")
    return "The search model isn't set up yet (%s). Run: cutctl find --setup (about 410 MB, once)" % ", ".join(lost) if lost else None


def setup(say=print):
    HOME.mkdir(parents=True, exist_ok=True)
    for name, (url, size, digest) in FILES.items():
        path = HOME / name
        if path.is_file() and path.stat().st_size == size and _sha(path) == digest:
            continue
        say("downloading %s (%d MB)" % (name, size // 1000000))
        part = path.with_name(name + ".part")
        subprocess.run(["curl", "-fLsS", "-C", "-", url, "-o", str(part)], check=True)
        if part.stat().st_size != size or _sha(part) != digest:
            raise Missing("%s arrived damaged; run the setup again" % name)
        part.replace(path)
    if not python().exists():
        base = next((p for p in map(shutil.which, ("python3.12", "python3.13", "python3.11", "python3.10")) if p), None)
        if not base:
            raise Missing("Search needs Python 3.10 to 3.13 beside this one (brew install python@3.12)")
        say("installing onnxruntime and tokenizers for " + os.path.basename(base))
        subprocess.run([base, "-m", "venv", str(HOME / "venv")], check=True)
        subprocess.run([str(python()), "-m", "pip", "--disable-pip-version-check", "-q", "install", "--only-binary", ":all:",
                        *PACKAGES], check=True)
    return {"status": "ready", "folder": str(HOME)}


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


WORKER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools", "find_worker.py")


def _frames(path, step, seconds):
    n = min(MAX_FRAMES, max(1, int(seconds / step)))
    vf = ["fps=%g:start_time=0" % (1 / step)] + conform.resize(path, "scale=%d:%d:flags=area" % (SIZE, SIZE))
    raw = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", *media.HW, "-i", path, "-an", "-sn", "-vf", ",".join(vf),
                          "-frames:v", str(n), "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, SIZE, SIZE, 3)


def _run(images, texts, tmp):
    job = {"home": str(HOME), "images": images, "texts": texts, "text_out": os.path.join(tmp, "text.npy")}
    with open(os.path.join(tmp, "job.json"), "w") as f:
        json.dump(job, f)
    r = subprocess.run([str(python()), "-I", WORKER, os.path.join(tmp, "job.json")],
                       capture_output=True, text=True, timeout=1800)
    if r.returncode:
        raise Missing("The search model failed: " + r.stderr.strip()[-400:])
    return np.load(job["text_out"]) if texts else None


def _collect(paths):
    """(videos, {video: transcript segments}) from video files, folders and footage.json files."""
    videos, spoken = [], {}
    for p in paths:
        p = os.path.abspath(os.path.expanduser(p))
        if os.path.isdir(p):
            index = os.path.join(p, "footage.json")
            if os.path.isfile(index):
                p = index
            else:
                videos += sorted(os.path.join(p, n) for n in os.listdir(p)
                                 if n.lower().endswith(VIDEO) and not n.startswith("."))
                continue
        if p.lower().endswith(".json"):
            with open(p) as f:
                doc = json.load(f)
            for c in doc.get("clips", []) if isinstance(doc, dict) else []:
                where = c.get("path", "")
                if os.path.isfile(where) and (c.get("probe") or {}).get("video"):
                    videos.append(where)
                    spoken[where] = (c.get("transcript") or {}).get("segments") or []
        elif os.path.isfile(p) and p.lower().endswith(VIDEO):
            videos.append(p)
        else:
            raise ValueError("Nothing to search at %s: give videos, a folder, or a footage.json" % p)
    videos = list(dict.fromkeys(videos))
    if not videos:
        raise ValueError("No videos found there")
    return videos, spoken


def _said(words, segments):
    want = [w for w in re.findall(r"\w+", words.lower()) if w not in COMMON_WORDS]
    out = []
    for s in segments:
        text = str(s.get("text", ""))
        have = set(re.findall(r"\w+", text.lower()))
        hit = [w for w in want if w in have or (len(w) > 4 and any(h.startswith(w[:-1]) for h in have))]
        if want and len(hit) / len(want) >= .5:
            a, b = s.get("start_s", s.get("start", 0)), s.get("end_s", s.get("end", 0))
            out.append({"start_s": round(float(a), 2), "end_s": round(float(b), 2), "words": text.strip(),
                        "confidence": s.get("confidence"), "_share": len(hit) / len(want)})
    return out


def _moments(score, step, top):
    """Neighbouring good frames joined into moments, best first."""
    if len(score) == 1:
        return [(0, 0, 0)]
    out, used = [], np.zeros(len(score), bool)
    spread = float(score.std())
    for i in np.argsort(-score, kind="stable"):
        if len(out) >= top:
            break
        if used[i]:
            continue
        floor, reach = score[i] - max(.006, .4 * spread), max(1, int(round(2 / step)))    # at most 2 s to each side
        a = b = int(i)
        while a > max(0, i - reach) and not used[a - 1] and score[a - 1] >= floor:
            a -= 1
        while b < min(len(score) - 1, i + reach) and not used[b + 1] and score[b + 1] >= floor:
            b += 1
        used[max(0, a - 1):b + 2] = True
        out.append((int(i), a, b))
    return out


def run(words, paths, top=8, step=.5, sheet=None):
    words = " ".join(str(words).split())
    if not 2 <= len(words) <= 200:
        raise ValueError("Describe the moment in 2 to 200 characters")
    if not 1 <= top <= 30 or not .1 <= step <= 10:
        raise ValueError("find: top is 1 to 30 and step is 0.1 to 10 seconds")
    videos, spoken = _collect(paths)
    lost = ready()
    result = {"schema": "studio.find/1", "query": words, "clips": len(videos)}
    said = [dict(r, clip=v) for v in videos for r in _said(words, spoken.get(v, []))]
    said.sort(key=lambda r: (-r.pop("_share"), r["clip"], r["start_s"]))
    result["said"] = said[:top]
    if lost:
        if not said:
            raise Missing(lost)
        result.update(seen=[], note=lost)
        return result
    store = runtime.cache_dir() / "find"
    store.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="studio-find-") as tmp:
        todo, vectors = [], {}
        for k, v in enumerate(videos):
            st = os.stat(v)
            key = hashlib.sha256(json.dumps([v, st.st_size, st.st_mtime_ns, step, FILES["vision.onnx"][2]]).encode()).hexdigest()[:32]
            vectors[v] = store / (key + ".npy")
            if not vectors[v].exists():
                x = _frames(v, step, media.probe(v)["duration"])
                if not len(x):
                    raise ValueError("Could not read frames from " + os.path.basename(v))
                np.save(os.path.join(tmp, "in%d.npy" % k), x)
                todo.append({"in": os.path.join(tmp, "in%d.npy" % k), "out": os.path.join(tmp, "out%d.npy" % k), "to": str(vectors[v])})
        # A plain "a photo" is taken off, so a clip that matches everything a little doesn't win on that alone.
        text = _run(todo, ["a photo of " + words if len(words.split()) < 3 else words, "a photo"], tmp)
        for row in todo:
            shutil.move(row["out"], row["to"])
    rows = []
    for v in videos:
        e = np.load(vectors[v])
        score = e @ text[0] - .5 * (e @ text[1])
        if len(score) > 2:
            score = np.convolve(np.pad(score, 1, "edge"), [.2, .6, .2], "valid")
        for i, a, b in _moments(score, step, top):
            rows.append({"clip": v, "at_s": round(i * step, 2), "start_s": round(a * step, 2),
                         "end_s": round((b + 1) * step, 2), "score": round(float(score[i]), 3)})
    rows.sort(key=lambda r: -r["score"])
    result["seen"] = rows[:top]
    if sheet and rows:
        result["sheet"] = _sheet(result["seen"], sheet)
    result["note"] = "Scores only rank these moments against each other. Look at the sheet before cutting."
    return result


def _sheet(rows, path):
    from PIL import Image, ImageDraw, ImageFont
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    font = ImageFont.truetype(os.path.join(here, "fonts", "IBMPlexMono-Regular.ttf"), 15)
    tw, th, cols = 300, 200, min(4, len(rows))
    out = Image.new("RGB", (cols * tw, -(-len(rows) // cols) * (th + 26)), "#17181a")
    draw = ImageDraw.Draw(out)
    for k, r in enumerate(rows):
        x, y = k % cols * tw, k // cols * (th + 26)
        vf = ",".join(conform.resize(r["clip"], "scale=%d:%d:force_original_aspect_ratio=decrease" % (tw - 8, th - 8)))
        raw = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-ss", "%g" % r["at_s"], "-i", r["clip"], "-an", "-vf", vf,
                              "-frames:v", "1", "-c:v", "png", "-f", "image2pipe", "-"], capture_output=True).stdout
        if raw:
            import io
            im = Image.open(io.BytesIO(raw)).convert("RGB")
            out.paste(im, (x + (tw - im.width) // 2, y + (th - im.height) // 2))
        name = os.path.splitext(os.path.basename(r["clip"]))[0]
        draw.text((x + 6, y + th + 2), "%d  %.1fs  %s" % (k + 1, r["at_s"], name[:16]), font=font, fill="#e8e6e1")
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    out.save(path, quality=88)
    return os.path.abspath(path)
