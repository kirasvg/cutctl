"""Refuse-list checks: habits that make an edit look cheap, caught before rendering.

Each rule is a WARN, not an error: a brief can ask for any of these by name, and then the
shot's note should say why. Rules adapted from raea's craft floor (shinyobjectz/raea,
sdk/guides/craft/floor.md) and written for studio's edit.json.
"""
import colorsys

# Finishing effects that soften or haze the picture when stacked.
SOFTENERS = {"bloom", "halation", "blur", "zoom_blur", "motion_blur", "light_leak", "chromatic", "echo",
             "vhs", "grain", "film_grain", "gate_weave", "lens"}
GLOWS = {"bloom", "halation", "light_leak"}
MAX_SOFTENERS = 3  # more than this in one shot


def _hex(c):
    try:
        c = c.lstrip("#")
        return tuple(int(c[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    except (AttributeError, ValueError, IndexError):
        return None


def _is_white(c):
    rgb = _hex(c)
    return rgb is not None and min(rgb) > 0.9


def _is_yellow(c):
    rgb = _hex(c)
    if rgb is None:
        return False
    h, l, s = colorsys.rgb_to_hls(*rgb)
    return 40 / 360.0 <= h <= 65 / 360.0 and s > 0.6 and 0.4 < l < 0.75


def check(E):
    warns = []
    shots = E.get("shots", [])
    excused = lambda s: "refuse-ok" in (s.get("note") or "").lower()

    # 1. Effects stacked until the picture blurs.
    for k, s in enumerate(shots):
        names = [e.get("type") for e in (s.get("fx") or []) + (s.get("post") or [])]
        soft = [n for n in names if n in SOFTENERS]
        if len(soft) > MAX_SOFTENERS and not excused(s):
            warns.append("refuse: shot %d '%s' stacks %d softening effects (%s); keep the one that means "
                         "something" % (k + 1, s["name"], len(soft), ", ".join(soft)))

    # 2. Glow on everything.
    glow = [s for s in shots if not excused(s) and any(e.get("type") in GLOWS for e in (s.get("post") or []) + (s.get("fx") or []))]
    if len(shots) >= 4 and len(glow) > len(shots) / 2.0:
        warns.append("refuse: glow (bloom, halation or light leak) on %d of %d shots; light is a cue, so put it "
                     "where the eye should go" % (len(glow), len(shots)))

    # 3. The same entrance on every text layer.
    ins = [L["in"].get("type") for s in shots for L in s.get("layers", [])
           if L.get("type") in ("text", "kinetic_text") and isinstance(L.get("in"), dict)]
    if len(ins) >= 4:
        top = max(set(ins), key=ins.count)
        if ins.count(top) >= 0.75 * len(ins):
            warns.append("refuse: %d of %d text entrances are '%s'; the same move everywhere weakens every beat"
                         % (ins.count(top), len(ins), top))

    # 4. The same transition on every cut.
    tr = [s["transition"].get("type") for s in shots[1:] if isinstance(s.get("transition"), dict)]
    if len(tr) >= 4 and len(set(tr)) == 1 and len(tr) >= 0.75 * (len(shots) - 1):
        warns.append("refuse: every transition is '%s'; motivate each one by the cut" % tr[0])

    # 5. The same sound on every entrance.
    sfx = E.get("audio", {}).get("sfx", [])
    by_type = {}
    for e in sfx:
        if e.get("shot") and e.get("frame", 0) <= 2 and e.get("type"):
            by_type.setdefault(e["type"], set()).add(e["shot"])
    for t, on in by_type.items():
        if len(shots) >= 4 and len(on) >= 0.75 * len(shots) and t in ("whoosh", "impact", "pop", "riser"):
            warns.append("refuse: a '%s' opens %d of %d shots; a sound on every cut stops meaning anything"
                         % (t, len(on), len(shots)))

    # 6. Template captions: white bold words with one yellow word popping.
    C = E.get("captions")
    if isinstance(C, dict) and not C.get("refuse_ok"):
        if C.get("style", "pop") == "pop" and _is_white(C.get("color", "#ffffff")) and \
                _is_yellow(C.get("highlight", "#ffe600")):
            warns.append("refuse: captions are the template look (white, one yellow word popping); give them "
                         "the piece's own type, colour and motion")

    # Footage shown twice reads as running out of material (Timeline-Bench, arXiv 2609.35143).
    from . import rhythm
    named = {s.get("name"): s for s in shots}
    twice = [r for r in rhythm.repeats(E) if not excused(named[r[3]]) and not excused(named[r[4]])]
    if twice:
        clip, a, b, one, two = twice[0]
        warns.append("repeat: %s %.1f-%.1f s is shown in '%s' and again in '%s'%s; use another part, or put refuse-ok and the reason in a shot's note"
                     % (clip, a, b, one, two, " (and %d more)" % (len(twice) - 1) if len(twice) > 1 else ""))
    return warns
