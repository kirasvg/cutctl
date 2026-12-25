"""How an edit moves, measured from edit.json before anything is rendered.

In a blind study of 896 AI-made edits, professional editors mostly rejected them for craft, not mistakes: shots
changed 0.72 times as often as in the human cut, the longest still shot was held 1.5 times as long, and footage was
repeated (Timeline-Bench, arXiv 2609.35143). Those three are countable, so they are counted here.
"""
LIMIT = {"hype": 2.5, "neutral": 4., "talk": 5.}      # seconds without a new picture before it starts to drag


def _speed(s):
    v = s.get("speed", 1)
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _spans(E):
    """Every full picture that is shown: (first frame, last frame, clip, from s, to s, shot name)."""
    fps, at = E["canvas"]["fps"], 0
    for s in E["shots"]:
        n, v = s["frames"], _speed(s)
        if s.get("source") and v and not s.get("hold") and not s.get("reverse") and "_source_frames" not in s and isinstance(s.get("in_s", 0), (int, float)):
            a = s.get("in_s", 0)
            yield at, at + n, s["source"], a, a + n / fps * v, s["name"]
        for L in s.get("layers") or []:
            if L.get("type") == "panel" and L.get("source") and not L.get("behind_subject") and _speed(L) and isinstance(L.get("in_s", 0), (int, float)):
                a, b = L.get("start", 0) or 0, L.get("end", n)
                b = n if b is None else min(n, b)
                yield at + a, at + b, L["source"], L.get("in_s", 0), L.get("in_s", 0) + (b - a) / fps * _speed(L), s["name"]
        at += n


def _steps(value):
    """Frames where a zoom jumps to a new size."""
    keys = value.get("curve", {}).get("keys", []) if isinstance(value, dict) else []
    return [b["frame"] for a, b in zip(keys, keys[1:]) if a.get("interp") == "hold" and abs(a["value"] - b["value"]) >= .05]


def covers(L):
    """A panel that fills the frame hides the shot under it, like a cut does."""
    box = L.get("box") or [0, 0, 1, 1]
    return L.get("type") == "panel" and not L.get("behind_subject") and all(isinstance(v, (int, float)) for v in box) and box[2] * box[3] >= .7


def changes(E):
    """Frames where the viewer gets a new picture. A cut that carries on the same clip at the same size isn't one."""
    out, at, last, fps = set(), 0, None, E["canvas"]["fps"]
    for s in E["shots"]:
        n, v = s["frames"], _speed(s)
        zooms = [e.get("zoom", 1) for e in s.get("fx") or [] if e.get("type") == "transform"]
        first = [z["curve"]["keys"][0]["value"] if isinstance(z, dict) and z.get("curve") else z.get("from", 1) if isinstance(z, dict) else z for z in zooms]
        carries = last and v and s.get("source") == last[0] and abs(s.get("in_s", 0) - last[1]) < .1 and first == last[2] and not s.get("transition")
        if at and not carries:
            out.add(at)
        for z in zooms:
            out |= {at + f for f in _steps(z) if 0 < f < n}
        for L in s.get("layers") or []:
            if covers(L):
                b = L.get("end", n)
                out |= {at + f for f in (L.get("start", 0) or 0, n if b is None else b) if 0 < f < n}
        end = [z["curve"]["keys"][-1]["value"] if isinstance(z, dict) and z.get("curve") else z.get("to", 1) if isinstance(z, dict) else z for z in zooms]
        last = (s.get("source"), s.get("in_s", 0) + n / fps * v, end) if v and s.get("source") else None
        at += n
    return sorted(out)


def moving(s):
    """A push, pan or other drawn camera move keeps a held shot alive."""
    for e in s.get("fx") or []:
        if e.get("type") == "transform" and any(isinstance(e.get(k), dict) and "curve" not in e[k] for k in ("zoom", "x", "y", "rotate")):
            return True
    return bool(s.get("follow"))


def holds(E, limit=None):
    """[(seconds, shot name, start frame)] for stretches without a new picture that are longer than the limit."""
    limit = limit or LIMIT.get(E.get("profile"), 4.)
    fps, total = E["canvas"]["fps"], sum(s["frames"] for s in E["shots"])
    marks, out, starts, at = [0, *changes(E), total], [], [], 0
    for s in E["shots"]:
        starts.append((at, s))
        at += s["frames"]
    for a, b in zip(marks, marks[1:]):
        s = [x for f, x in starts if f <= a][-1]
        if (b - a) / fps > limit * (1.6 if moving(s) else 1):
            out.append(((b - a) / fps, s["name"], a))
    return sorted(out, key=lambda r: -r[0])


def repeats(E, least=.6):
    """The same piece of footage shown twice: [(clip, from s, to s, shot, other shot)]."""
    rows, out = list(_spans(E)), []
    for i, a in enumerate(rows):
        for b in rows[i + 1:]:
            lo, hi = max(a[3], b[3]), min(a[4], b[4])
            if a[2] == b[2] and hi - lo > max(least, .5 * min(a[4] - a[3], b[4] - b[3])) and (a[0], a[1]) != (b[0], b[1]):
                out.append((a[2], lo, hi, a[5], b[5]))
    return out


def jumps(E):
    """Cuts inside one take at the same size, where the person seems to twitch: [shot names]."""
    out, last, fps = [], None, E["canvas"]["fps"]
    for s in E["shots"]:
        v = _speed(s)
        zoom = [e.get("zoom", 1) for e in s.get("fx") or [] if e.get("type") == "transform"]
        size = zoom[0] if zoom and isinstance(zoom[0], (int, float)) else (zoom[0].get("curve", {}).get("keys", [{}])[0].get("value", 1) if zoom and isinstance(zoom[0], dict) else 1)
        covered = any(covers(L) and (L.get("start", 0) or 0) <= 1 for L in s.get("layers") or [])
        if last and v and s.get("source") == last[0] and .1 <= abs(s.get("in_s", 0) - last[1]) and abs(size - last[2]) < .05 and s.get("keep_audio") and not s.get("transition") and not covered:
            out.append(s["name"])
        last = (s.get("source"), s.get("in_s", 0) + s["frames"] / fps * v, size) if v and s.get("source") else None
    return out


def summary(E):
    fps, total = E["canvas"]["fps"], sum(s["frames"] for s in E["shots"])
    marks = [0, *changes(E), total]
    return {"seconds": round(total / fps, 2), "pictures": len(marks) - 1, "per_10_s": round((len(marks) - 1) / max(.1, total / fps) * 10, 2),
            "longest_s": round(max(b - a for a, b in zip(marks, marks[1:])) / fps, 2), "repeats": len(repeats(E)), "jump_cuts": len(jumps(E))}
