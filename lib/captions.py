"""Word-timed captions: transcribe the footage once, then lay words onto the edit timeline.

edit.json:
  "captions": {"style": "pop", "max_words": 3, "at": [0.5, 0.7], "font": "black",
               "size": 0.052, "color": "#ffffff", "highlight": "#ffe600", "stroke": 0.09,
               "case": "upper", "language": "auto", "shots": ["chii", ...], "fix": {"to": "two"}}

Styles: pop (the spoken word lights up and pops), karaoke (words light up as they're
spoken and stay lit), plain (a whole phrase, no highlight).
Captions are added to shots that play their source at speed 1 and keep its audio
(`keep_audio`), or to the shots named in "shots".
"""
import hashlib
import json
import os
import re

KEYS = {"style", "max_words", "at", "prefer", "font", "size", "color", "highlight", "stroke", "stroke_color",
        "emphasis", "case", "language", "shots", "fix", "gap_s", "refuse_ok"}
STYLES = ("pop", "karaoke", "plain")


def _cache_path(edit_dir, src, language):
    st = os.stat(src)
    key = hashlib.sha1(("%s|%d|%d|%s" % (src, st.st_size, int(st.st_mtime), language)).encode()).hexdigest()[:16]
    return os.path.join(edit_dir, ".studio-cache", "words_%s.json" % key)


def words_for(src, edit_dir, language="auto"):
    """Word timings for a source file, transcribed once and cached next to the edit."""
    from . import transcribe
    path = _cache_path(edit_dir, src, language)
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    r = transcribe.run(src, language, words=True)
    if "error" in r:
        raise RuntimeError(r["error"])
    out = [{"w": s["text"], "start": float(s["start_s"]), "end": float(s["end_s"]),
            "conf": s.get("confidence")} for s in r["segments"]]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(out, f, ensure_ascii=False)
    return out


def chunk(words, max_words=3, gap_s=0.45):
    """Group words into short phrases, breaking at pauses and sentence ends."""
    groups, cur = [], []
    for w in words:
        if cur and (len(cur) >= max_words or w["start"] - cur[-1]["end"] > gap_s
                    or re.search(r"[.!?]$", cur[-1]["w"])):
            groups.append(cur)
            cur = []
        cur.append(w)
    if cur:
        groups.append(cur)
    return groups


def expand(E, edit_dir, log=None):
    """Turn the top-level "captions" block into caption layers on the right shots."""
    C = E.get("captions")
    if not C:
        return []
    notes = []
    fps = E["canvas"]["fps"]
    fix = {k.lower(): v for k, v in (C.get("fix") or {}).items()}
    names = set(C.get("shots") or [])
    for s in E["shots"]:
        wanted = s["name"] in names if names else bool(s.get("keep_audio"))
        if not wanted or "source" not in s or s.get("hold") or s.get("speed", 1.0) != 1.0 \
                or s.get("reverse") or "_source_frames" in s:
            continue
        src = E["sources"].get(s["source"])
        if not src or not os.path.exists(src):
            continue
        try:
            ws = words_for(src, edit_dir, C.get("language", "auto"))
        except RuntimeError as ex:
            notes.append("captions: %s" % ex)
            continue
        t0, t1 = s.get("in_s", 0.0), s.get("in_s", 0.0) + s["frames"] / float(fps)
        inside = [dict(w, w=fix.get(re.sub(r"[^\w']", "", w["w"].lower()), w["w"])) for w in ws
                  if t0 <= w["start"] < t1]
        if not inside:
            notes.append("captions: no speech found in shot '%s'" % s["name"])
            continue
        chunks = []
        groups = chunk(inside, int(C.get("max_words", 3)), float(C.get("gap_s", 0.45)))
        for k, g in enumerate(groups):
            start = int(round((g[0]["start"] - t0) * fps))
            nxt = int(round((groups[k + 1][0]["start"] - t0) * fps)) if k + 1 < len(groups) else s["frames"]
            end = min(nxt, int(round((g[-1]["end"] - t0) * fps)) + int(0.35 * fps), s["frames"])
            chunks.append({"start": start, "end": max(end, start + 1),
                           "words": [{"w": w["w"], "s": int(round((w["start"] - t0) * fps)),
                                      "e": int(round((w["end"] - t0) * fps))} for w in g]})
        layer = {"type": "caption", "chunks": chunks}
        for k in ("style", "font", "size", "color", "highlight", "stroke", "stroke_color", "case", "at", "prefer", "emphasis"):
            if k in C:
                layer[k] = C[k]
        layer.setdefault("at", [0.5, 0.68])
        s.setdefault("layers", []).append(layer)
        notes.append("captions: %d phrase(s) in shot '%s'" % (len(chunks), s["name"]))
    return notes
