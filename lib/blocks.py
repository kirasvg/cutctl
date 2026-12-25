"""Ready-made HyperFrames overlays, vetted for cutctl: offline, repeatable, transparent (gfx/blocks.json).

`add` fetches one block's files from a pinned commit, checks each against its recorded hash, and points it at
the local GSAP. What lands in your project is an ordinary page: rewrite it, or keep small changes in
index.overrides.json.
"""
import hashlib
import json
import os
from pathlib import Path
import urllib.parse
import urllib.request

from . import gfx, runtime

RAW = "https://raw.githubusercontent.com/%s/%s/registry/blocks/%s/%s"


def catalog():
    return json.loads((runtime.ROOT / "gfx" / "blocks.json").read_text())


def listing(query=None):
    words = (query or "").lower().split()
    return [{"name": n, "about": b["title"] + ": " + b["about"], "size": b["size"], "duration_s": b["duration_s"], "variables": b["variables"]}
            for n, b in catalog()["blocks"].items() if all(w in (n + b["title"] + b["about"]).lower() for w in words)]


def _fetch(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "cutctl"}), timeout=30) as r:
        return r.read(4 * 1024 ** 2)


def add(name, out, fetch=_fetch):
    data = catalog()
    if name not in data["blocks"]:
        raise ValueError("blocks: unknown block %r; `studio blocks` lists them" % name)
    block, out = data["blocks"][name], Path(out)
    if out.exists() and any(out.iterdir()):
        raise ValueError("blocks: %s is not empty; choose a new folder" % out)
    files = {}
    for path, digest in block["files"].items():
        body = fetch(RAW % (data["project"], data["commit"], name, urllib.parse.quote(path)))
        if hashlib.sha256(body).hexdigest() != digest:
            raise ValueError("blocks: %s/%s does not match its recorded hash; nothing was written" % (name, path))
        files[path] = body
    for path, body in files.items():
        target = out / ("index.html" if path == block["page"] else path)
        target.parent.mkdir(parents=True, exist_ok=True)
        if path.endswith((".html", ".css", ".js")):
            depth = "../" * (len(Path(path).parts) - 1)
            body = gfx.localise(body.decode(), depth).encode()
        target.write_bytes(body)
    (out / "ORIGIN.json").write_text(json.dumps({"block": name, "project": data["project"], "commit": data["commit"],
                                                 "licence": data["licence"]}, indent=1) + "\n")
    w, h = block["size"]
    return {"name": name, "folder": str(out), "page": str(out / "index.html"), "size": block["size"], "duration_s": block["duration_s"],
            "variables": block["variables"], "licence": data["licence"],
            "next": "Change the words in index.html (or in index.overrides.json), then: studio gfx %s --out %s.mov --size %dx%d --fps 25"
                    % (os.path.relpath(out), os.path.relpath(out), w, h),
            "note": "Made for %dx%d. In a vertical edit give the video layer \"width\": 1.8 and move `at`, so its text stays readable." % (w, h)}
