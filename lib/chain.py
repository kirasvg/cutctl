"""Match cuts planned on the thirds: every shot names where the eye comes in and leaves.

A shot's `hook` says what the eye is on when the shot starts (`in`) and ends (`out`), where
on the frame (one of nine thirds points, an [x, y], or "full" for something filling the
frame), what shape it is (`glyph`), and how the shot is cut into (`cut`):

  graphic  the same shape in the same place across the cut      (needs matching glyphs)
  motion   movement carries on across the cut in the same place
  eye      only the point of attention carries over
  full     something fills the frame and hands over
  sound    the sound carries the cut; the picture may jump
  hard     a deliberate jump

`check` runs the plan checks before anything renders. `render` then measures where the
viewer is likely looking (Apple Vision attention) on the last frame before and the first
frame after each planned cut and writes the result to the sidecar; the critic reports it
and `<video>.chain.jpg` shows each pair with the thirds, the plan (cyan) and the
measurement (magenta).
"""
import math

import numpy as np
from PIL import Image, ImageDraw

T1, T2 = 1 / 3.0, 2 / 3.0
POINTS = {"TL": (T1, T1), "TC": (0.5, T1), "TR": (T2, T1),
          "ML": (T1, 0.5), "C": (0.5, 0.5), "MR": (T2, 0.5),
          "BL": (T1, T2), "BC": (0.5, T2), "BR": (T2, T2)}
CUTS = ("graphic", "motion", "eye", "full", "sound", "hard")
LINKED = ("graphic", "motion", "eye")  # cuts that promise the eye stays put
GLYPHS = ("circle", "rect", "hline", "vline", "diag", "blob", "dots", "streaks", "vanish", "face", "text")
KEYS = {"in", "out", "cut", "glyph", "in_glyph", "out_glyph", "carry"}
NEAR = 0.12      # plan: out and in points closer than this (fraction of frame) count as the same place
JUMP = 0.22      # render: measured attention moving further than this across a linked cut is a jump


def point(p):
    if p == "full":
        return "full"
    if isinstance(p, str):
        return POINTS.get(p.upper())
    if isinstance(p, (list, tuple)) and len(p) == 2 and all(isinstance(v, (int, float)) for v in p):
        return (float(p[0]), float(p[1]))
    return None


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def plan_check(E):
    """(errors, warnings) for the shots' hooks."""
    errs, warns = [], []
    shots = E.get("shots", [])
    hooked = [s for s in shots if s.get("hook")]
    if not hooked:
        return errs, warns
    for k, s in enumerate(shots):
        hk = s.get("hook")
        w = "shot %d '%s' hook" % (k + 1, s.get("name"))
        if hk is None:
            continue
        if not isinstance(hk, dict):
            errs.append("%s: must be an object" % w)
            continue
        for key in set(hk) - KEYS:
            errs.append("%s: unknown key '%s'; allowed: %s" % (w, key, sorted(KEYS)))
        for key in ("in", "out"):
            if key in hk and point(hk[key]) is None:
                errs.append("%s: '%s' must be one of %s, \"full\" or [x, y]" % (w, key, sorted(POINTS)))
        if hk.get("cut") and hk["cut"] not in CUTS:
            errs.append("%s: cut '%s' unknown; choose from %s" % (w, hk["cut"], list(CUTS)))
        for key in ("glyph", "in_glyph", "out_glyph"):
            if hk.get(key) and hk[key] not in GLYPHS:
                errs.append("%s: %s '%s' unknown; choose from %s" % (w, key, hk[key], list(GLYPHS)))
        if k == 0:
            continue
        prev = shots[k - 1].get("hook")
        cut = hk.get("cut", "eye")
        if prev is None:
            if cut in LINKED + ("full",):
                warns.append("%s: cut '%s' needs shot %d to say where it leaves the eye (hook.out)" % (w, cut, k))
            continue
        a, b = point(prev.get("out")), point(hk.get("in"))
        if cut in LINKED:
            if a is None or b is None:
                warns.append("%s: the %s cut needs the previous shot's out and this shot's in" % (w, cut))
            elif a == "full" or b == "full":
                warns.append("%s: %s cut from/to \"full\"; call it a full cut" % (w, cut))
            elif _dist(a, b) > NEAR:
                warns.append("%s: %s cut, but the eye leaves at %s and comes in at %s (%.2f of the frame apart)"
                             % (w, cut, prev.get("out"), hk.get("in"), _dist(a, b)))
            if cut == "graphic":
                g1 = prev.get("out_glyph") or prev.get("glyph")
                g2 = hk.get("in_glyph") or hk.get("glyph")
                if not g1 or not g2:
                    warns.append("%s: a graphic cut needs a glyph on both sides" % w)
                elif g1 != g2:
                    warns.append("%s: graphic cut from a %s to a %s; the shapes should match" % (w, g1, g2))
        elif cut == "full" and a != "full" and b != "full":
            warns.append("%s: a full cut needs something filling the frame on one side (\"full\")" % w)
    # A shot whose eye moves needs something to carry it.
    for k, s in enumerate(shots):
        hk = s.get("hook") or {}
        a, b = point(hk.get("in")), point(hk.get("out"))
        if isinstance(a, tuple) and isinstance(b, tuple) and _dist(a, b) > 0.3 and not hk.get("carry"):
            warns.append("shot %d '%s' hook: the eye travels from %s to %s; say what carries it (carry)"
                         % (k + 1, s.get("name"), hk.get("in"), hk.get("out")))
    linked = sum(1 for s in shots[1:] if (s.get("hook") or {}).get("cut", "eye" if s.get("hook") else "hard") in LINKED)
    hard = len(shots) - 1 - linked
    if len(shots) > 4 and hard > 0.7 * (len(shots) - 1):
        warns.append("chain: %d of %d cuts are unplanned or hard; the eye has to find its place after most cuts"
                     % (hard, len(shots) - 1))
    return errs, warns


def wanted(E):
    """Indices k of cuts (between shot k-1 and k) the renderer should measure."""
    shots = E.get("shots", [])
    return {k for k in range(1, len(shots))
            if (shots[k].get("hook") or {}).get("cut", "eye" if shots[k].get("hook") else None) in LINKED}


def missing_attention(row):
    missing = [label for key, label in (("measured_out", "outgoing"), ("measured_in", "incoming"))
               if row.get(key) is None]
    return "no attention estimate for the %s frame(s)" % " and ".join(missing) if missing else None


def measure(E, pairs, sheet_path=None):
    """pairs: {k: (last frame of shot k-1, first frame of shot k)} as uint8 arrays."""
    from . import look
    if not pairs:
        return []
    ks = sorted(pairs)
    res = look.run([im for k in ks for im in pairs[k]])
    shots, out, tiles = E["shots"], [], []
    for n, k in enumerate(ks):
        r_out, r_in = res[2 * n], res[2 * n + 1]
        m_out, m_in = look.attention_peak(r_out), look.attention_peak(r_in)
        prev, hk = shots[k - 1].get("hook") or {}, shots[k].get("hook") or {}
        d_out, d_in = point(prev.get("out")), point(hk.get("in"))
        row = {"from": shots[k - 1]["name"], "to": shots[k]["name"], "cut": hk.get("cut", "eye"),
               "planned_out": prev.get("out"), "planned_in": hk.get("in"),
               "measured_out": m_out, "measured_in": m_in}
        why = []
        if m_out and m_in:
            row["eye_jump"] = round(_dist(m_out, m_in), 3)
            if row["eye_jump"] > JUMP:
                why.append("attention moves %.2f of the frame" % row["eye_jump"])
        for lab, d, m in (("out", d_out, m_out), ("in", d_in, m_in)):
            if isinstance(d, tuple) and m and _dist(d, m) > 0.25:
                why.append("%s is planned at %s but the eye is at [%.2f, %.2f]"
                           % (lab, prev.get("out") if lab == "out" else hk.get("in"), m[0], m[1]))
        missing = missing_attention(row)
        row["verdict"] = "WARN" if why else "UNMEASURED" if missing else "PASS"
        if missing:
            why.append(missing)
        row["why"] = "; ".join(why) or "ok"
        out.append(row)
        tiles.append((pairs[k][0], d_out, m_out, "%s out" % shots[k - 1]["name"][:14]))
        tiles.append((pairs[k][1], d_in, m_in, "%s in" % shots[k]["name"][:14]))
    if sheet_path:
        _sheet(tiles, sheet_path)
    return out


def _sheet(tiles, path, tw=200):
    th = int(tiles[0][0].shape[0] * tw / tiles[0][0].shape[1])
    cols = 2 * min(3, max(1, len(tiles) // 2))
    rows = (len(tiles) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * tw + (cols // 2 - 1) * 12, rows * th), (20, 20, 20))
    for n, (arr, d, m, label) in enumerate(tiles):
        im = Image.fromarray(arr).resize((tw, th), Image.BILINEAR)
        dr = ImageDraw.Draw(im)
        for f in (T1, T2):
            dr.line([(f * tw, 0), (f * tw, th)], fill=(255, 255, 255), width=1)
            dr.line([(0, f * th), (tw, f * th)], fill=(255, 255, 255), width=1)
        if isinstance(d, tuple):
            dr.ellipse([d[0] * tw - 9, d[1] * th - 9, d[0] * tw + 9, d[1] * th + 9], outline=(0, 229, 255), width=3)
        if m:
            dr.ellipse([m[0] * tw - 5, m[1] * th - 5, m[0] * tw + 5, m[1] * th + 5], fill=(255, 46, 200))
        dr.rectangle([0, 0, tw, 16], fill=(0, 0, 0))
        dr.text((4, 2), label, fill=(255, 235, 0))
        c = n % cols
        sheet.paste(im, (c * tw + (c // 2) * 12, (n // cols) * th))
    sheet.save(path, quality=88)
