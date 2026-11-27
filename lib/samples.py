"""Recorded sound samples: CC0 or otherwise cleared packs that live on disk.

A pack is a folder of audio files plus a licence. Packs are looked for in, in order:
studio's own `sounds/`, `~/.studio/sounds`, and every folder in `$STUDIO_SOUNDS`
(colon-separated). A cue names a sample as `pack/file` without the extension, and may end in
`*` to pick one of several takes: `"sample": "impacts/metal_heavy_*"`. The take is chosen
from the cue's seed, so a re-render picks the same file and different cues pick different
takes (no machine-gun repetition).

Each pack folder needs a `pack.json` (`{"license": "CC0-1.0", "source": "...", "author": "..."}`)
or a LICENSE / License.txt file. `check` warns about samples from packs with no licence.
"""
import fnmatch
import json
import os

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AUDIO = (".wav", ".flac", ".ogg", ".mp3", ".aif", ".aiff", ".m4a")


def roots():
    out = [os.path.join(HERE, "sounds"), os.path.expanduser("~/.studio/sounds")]
    out += [os.path.expanduser(p) for p in os.environ.get("STUDIO_SOUNDS", "").split(":") if p]
    return [r for r in out if os.path.isdir(r)]


def packs():
    """{pack name: {"dir", "license", "source", "author"}}; the first root wins on a name clash."""
    found = {}
    for root in roots():
        for name in sorted(os.listdir(root)):
            d = os.path.join(root, name)
            if not os.path.isdir(d) or name in found or name.startswith("."):
                continue
            meta = {"dir": d, "license": None, "source": None, "author": None}
            pj = os.path.join(d, "pack.json")
            if os.path.exists(pj):
                try:
                    with open(pj) as f:
                        meta.update({k: v for k, v in json.load(f).items() if k in ("license", "source", "author")})
                except ValueError:
                    pass
            if not meta["license"]:
                lic = [f for f in os.listdir(d) if f.lower().startswith("licen")]
                if lic:
                    with open(os.path.join(d, lic[0]), errors="replace") as f:
                        text = f.read(4000)
                    meta["license"] = "CC0-1.0" if ("CC0" in text or "Creative Commons Zero" in text
                                                    or "public domain" in text.lower()) else "see " + lic[0]
            found[name] = meta
    return found


def files(pack_dir):
    out = []
    for base, _, names in os.walk(pack_dir):
        for n in names:
            if n.lower().endswith(AUDIO) and not n.startswith("."):
                rel = os.path.relpath(os.path.join(base, n), pack_dir)
                out.append(os.path.splitext(rel)[0].replace(os.sep, "/"))
    return sorted(out)


def matches(name):
    """Every file a sample name refers to: [(path, pack)]."""
    if "/" not in name:
        return []
    pack, pattern = name.split("/", 1)
    meta = packs().get(pack)
    if not meta:
        return []
    out = []
    for rel in files(meta["dir"]):
        if fnmatch.fnmatchcase(rel, pattern) or rel == pattern:
            for ext in AUDIO:
                p = os.path.join(meta["dir"], rel + ext)
                if os.path.exists(p):
                    out.append((p, pack))
                    break
    return out


def find(name, seed=0):
    hits = matches(name)
    if not hits:
        raise ValueError("sample '%s' not found in %s" % (name, roots() or "any sound library"))
    return hits[int(seed) % len(hits)][0]


def listing(query=None):
    """All packs with their licence and files, optionally filtered by a substring."""
    out = []
    for pack, meta in packs().items():
        names = [f for f in files(meta["dir"]) if not query or query.lower() in (pack + "/" + f).lower()]
        if names:
            out.append(dict(pack=pack, license=meta["license"], source=meta["source"], author=meta["author"],
                            dir=meta["dir"], files=names))
    return out
