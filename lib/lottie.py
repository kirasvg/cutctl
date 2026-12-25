"""Lottie animations (.json, .lottie) as transparent video layers, through the HyperFrames renderer.

The player is lottie-web's light SVG build (MIT). It is downloaded once with `studio gfx --setup-lottie`, checked,
and kept in ~/.cutctl/lottie. The light build runs no expressions, so a file can't execute code here.
"""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import zipfile

HOME = Path(os.environ.get("STUDIO_LOTTIE_HOME", "~/.cutctl/lottie")).expanduser()
URL = "https://registry.npmjs.org/lottie-web/-/lottie-web-5.13.0.tgz"
SHA512 = "+gfBXl6sxXMPe8tKQm7qzLnUy5DUPJPKIyRHwtpCpyUEYjHYRJC/5gjUvdkuO2c3JllrPtHXH5UJJK8LRYl5yQ=="
PLAYER = "lottie_light.min.js"
MAX_BYTES = 40_000_000


def setup():
    HOME.mkdir(parents=True, exist_ok=True)
    raw = subprocess.run(["curl", "-fLsS", URL], check=True, capture_output=True).stdout
    if base64.b64encode(hashlib.sha512(raw).digest()).decode() != SHA512:
        raise SystemExit("studio gfx: the Lottie player arrived damaged; try again")
    with tarfile.open(fileobj=io.BytesIO(raw)) as t:
        for member, name in (("package/build/player/" + PLAYER, PLAYER), ("package/LICENSE.md", "LICENSE.md")):
            (HOME / name).write_bytes(t.extractfile(member).read())
    return {"status": "ready", "player": str(HOME / PLAYER)}


def is_lottie(path):
    low = path.lower()
    if low.endswith(".lottie"):
        return True
    if not low.endswith(".json") or not os.path.isfile(path):
        return False
    try:
        d = _load(path)
    except (ValueError, OSError, SystemExit):
        return False
    return isinstance(d, dict) and "layers" in d and "op" in d and "fr" in d


def _inline_zip(path):
    """A .lottie file is a zip: the first animation, with its pictures folded in."""
    with zipfile.ZipFile(path) as z:
        if sum(i.file_size for i in z.infolist()) > MAX_BYTES:
            raise SystemExit("studio gfx: that .lottie file is too large")
        names = sorted(n for n in z.namelist() if re.match(r"(animations|a)/[^/]+\.json$", n))
        if not names:
            raise SystemExit("studio gfx: no animation inside " + path)
        d = json.loads(z.read(names[0]))
        have = {os.path.basename(n): n for n in z.namelist()}
        for a in d.get("assets", []):
            name = os.path.basename(str(a.get("p", "")))
            if name in have and not str(a.get("p", "")).startswith("data:"):
                kind = {"jpg": "jpeg", "svg": "svg+xml"}.get(name.rsplit(".", 1)[-1].lower(), name.rsplit(".", 1)[-1].lower())
                a.update(p="data:image/%s;base64,%s" % (kind, base64.b64encode(z.read(have[name])).decode()), u="", e=1)
        return d


def _load(path):
    if path.lower().endswith(".lottie"):
        return _inline_zip(path)
    if os.path.getsize(path) > MAX_BYTES:
        raise SystemExit("studio gfx: that Lottie file is too large")
    with open(path) as f:
        d = json.load(f)
    folder = os.path.dirname(os.path.abspath(path))
    for a in d.get("assets", []) if isinstance(d, dict) else []:
        p = str(a.get("p", ""))
        if p and not p.startswith("data:"):
            f = os.path.normpath(os.path.join(folder, str(a.get("u", "")), p))
            if p.startswith("http") or str(a.get("u", "")).startswith("http") or not f.startswith(folder + os.sep) or not os.path.isfile(f):
                raise SystemExit("studio gfx: the Lottie file needs a picture that isn't beside it: " + p)
            with open(f, "rb") as g:
                kind = f.rsplit(".", 1)[-1].lower().replace("jpg", "jpeg")
                a.update(p="data:image/%s;base64,%s" % (kind, base64.b64encode(g.read()).decode()), u="", e=1)
    return d


def _expressions(node):
    """True when the animation relies on expressions, which the light player leaves out."""
    if isinstance(node, dict):
        return isinstance(node.get("x"), str) and "k" in node or any(_expressions(v) for v in node.values())
    return isinstance(node, list) and any(_expressions(v) for v in node)


def project(path, folder, size=None, fps=None, frames=None):
    """Write a HyperFrames project that plays the animation; returns (entry, notes, natural length in seconds)."""
    player = HOME / PLAYER
    if not player.is_file():
        raise SystemExit("studio gfx: the Lottie player isn't set up. Run once: cutctl gfx --setup-lottie (a 5 MB download)")
    d = _load(path)
    rate, a, b = float(d["fr"]), float(d.get("ip", 0)), float(d["op"])
    if not 1 <= rate <= 240 or not 0 < b - a <= 120 * rate:
        raise SystemExit("studio gfx: the Lottie file's length or frame rate doesn't make sense")
    natural = (b - a) / rate
    length = frames / float(fps) if frames and fps else natural
    w, h = size or (int(d.get("w", 1080)), int(d.get("h", 1080)))
    notes = []
    if _expressions(d):
        notes.append("this file uses After Effects expressions, which are not run: check the moving parts")
    if any(l.get("ty") == 5 for l in d.get("layers", [])) and not d.get("chars"):
        notes.append("this file has live text without its letter shapes: the font may differ from the design")
    os.makedirs(folder, exist_ok=True)
    (Path(folder) / PLAYER).write_bytes(player.read_bytes())
    data = json.dumps(d).replace("</", "<\\/")
    with open(os.path.join(folder, "index.html"), "w") as f:
        f.write("""<!doctype html><html><head><meta charset="UTF-8"><script src="%s"></script>
<style>*{margin:0;padding:0}html,body{width:%dpx;height:%dpx;overflow:hidden;background:transparent}#a{position:absolute;inset:0}</style></head>
<body><div id="root" data-composition-id="main" data-start="0" data-duration="%.4f" data-width="%d" data-height="%d" data-fps="%g">
<div id="a" class="clip" data-start="0" data-duration="%.4f" data-track-index="0"></div></div>
<script>var anim=lottie.loadAnimation({container:document.getElementById("a"),renderer:"svg",loop:%s,autoplay:false,
animationData:%s,rendererSettings:{preserveAspectRatio:"xMidYMid meet"}});
window.__hfLottie=window.__hfLottie||[];window.__hfLottie.push(anim);</script></body></html>"""
                % (PLAYER, w, h, length, w, h, fps or rate, length, "true" if length > natural + 1e-6 else "false", data))
    return "index.html", notes, natural
