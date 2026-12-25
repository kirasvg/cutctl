"""Named looks for talking reels. A style turns a plain cut into a designed one and leaves an ordinary edit.json.

A style is data (styles/<name>.json): caption look, grade, camera rhythm, sounds and a title. Applying one never
changes which words are said or when. Everything it writes can be edited afterwards like any other edit.
"""
import copy
import json
from pathlib import Path

from . import runtime

KEYS = {"about", "captions", "fx", "post", "punch", "sfx", "sfx_vs_voice_db", "title", "transition", "best_for"}


def names():
    return sorted(p.stem for p in (runtime.ROOT / "styles").glob("*.json"))


def load(name):
    path = Path(name) if str(name).endswith(".json") else runtime.ROOT / "styles" / (name + ".json")
    if not path.is_file():
        raise ValueError("style: unknown style %r; choose %s, or give a .json file" % (name, ", ".join(names())))
    style = json.loads(path.read_text())
    if not isinstance(style, dict) or set(style) - KEYS:
        raise ValueError("style: %s takes %s" % (path.name, ", ".join(sorted(KEYS))))
    return style


def apply(doc, name, title=None, keep=()):
    """A styled copy of an edit whose shots keep their audio. `keep` names shots to leave as they are."""
    style, doc = load(name), copy.deepcopy(doc)
    fps = doc["canvas"]["fps"]
    talking = [s for s in doc["shots"] if s.get("keep_audio") and s.get("source") and s["name"] not in keep]
    if not talking:
        raise ValueError("style: no shot keeps its audio; a style is for talking footage")
    if any(s.get("layers") or any(e["type"] != "transform" for e in s.get("fx", [])) for s in talking) or doc.get("captions"):
        raise ValueError("style: this edit already has a look; apply a style to the plain cut (for example from talk-edit)")
    rhythm = style.get("punch", [0])
    cues, last_cue, clock = [], -10 ** 9, 0
    for s in doc["shots"]:
        if any(s is t for t in talking):
            k = next(i for i, t in enumerate(talking) if t is s)
            zoom = rhythm[k % len(rhythm)]
            fx = []
            if zoom:
                fx = [{"type": "transform",
                       "zoom": {"from": 1 + zoom[0], "to": 1 + zoom[1]} if isinstance(zoom, list) else 1 + zoom}]
            s["fx"] = fx + copy.deepcopy(style.get("fx", []))
            if style.get("post"):
                s["post"] = s.get("post", []) + copy.deepcopy(style["post"])
            T = style.get("transition")
            if T and k and k % T.get("every", 4) == 0 and s["frames"] > 3 * T["frames"]:
                s["transition"] = {key: v for key, v in T.items() if key != "every"}
            # A sound on some cuts, never on every one, and never two close together.
            wanted = style.get("sfx", {})
            if k and wanted.get("cuts") and clock - last_cue >= wanted.get("gap_s", 4) * fps:
                cues.append({"type": wanted["cuts"][len(cues) % len(wanted["cuts"])], "shot": s["name"], "frame": 0})
                last_cue = clock
        clock += s["frames"]
    if title:
        first = talking[0]
        look = copy.deepcopy(style["title"])
        hold = min(first["frames"], int(round(look.pop("seconds", 2.2) * fps)))
        text = {"upper": str.upper, "lower": str.lower}.get(look.pop("case", None), str)(title)
        backing, words = look.pop("backing", None), text.split()
        per = -(-len(words) // max(1, look.pop("lines", 2)))
        text = "\n".join(" ".join(words[i:i + per]) for i in range(0, len(words), per))
        layer = dict({"type": "text", "text": text, "start": 0, "end": hold, "align": "center"}, **look)
        from .layers import bounds
        W, H = doc["canvas"]["width"], doc["canvas"]["height"]
        x0, y0, x1, y1 = bounds(layer, W, H)
        shrink = min(1, .17 / (y1 - y0), .84 / (x1 - x0))          # a short title must not grow into the face
        key = "fit" if "fit" in layer else "size"
        layer[key] = round(layer[key] * shrink, 4)
        x0, y0, x1, y1 = bounds(layer, W, H)
        layer["at"] = [layer["at"][0], round(layer["at"][1] + max(0, .125 - y0), 4)]       # clear of the app's top bar
        layers = [layer]
        if backing:
            layers.insert(0, {"type": "rect", "size": [round(x1 - x0 + .07, 3), round(y1 - y0 + .028, 3)], "at": layer["at"],
                              "color": backing, "start": 0, "end": hold, "in": {"type": "fade", "frames": 4}, "out": {"type": "fade", "frames": 4}})
        first["layers"] = first.get("layers", []) + layers
        if style.get("sfx", {}).get("title"):
            cues.insert(0, {"type": style["sfx"]["title"], "shot": first["name"], "frame": 1})
    audio = doc.setdefault("audio", {})
    if cues:
        audio["sfx"] = audio.get("sfx", []) + cues
        audio["sfx_vs_voice_db"] = style.get("sfx_vs_voice_db", -9)
    audio.setdefault("target_lufs", -14)
    doc["captions"] = copy.deepcopy(style["captions"])
    return doc
