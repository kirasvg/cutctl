"""Shared pieces of edit.json validation: the key sets, number and animated-value checks,
and footage selection checks used by both shots and panels."""
import math
import os
import sys

from . import curves, cutout, footage, reactive
from .ease import Ctx, EASE, VALUE_KEYS, val


TOP = {"schema", "title", "canvas", "bpm", "tempo_map", "seed", "profile", "platform", "sources", "shots", "audio", "captions", "adjust"}
SHOT = {"id", "transition", "name", "note", "frames", "beats", "source", "in_s", "speed", "interpolation", "flow_backend", "motion_exposure", "hold", "focus", "keep_audio",
        "background", "chroma_key", "fx", "layers", "post", "hook", "reverse", "flip", "mirror", "cutout", "matte",
        "step", "stabilize", "repair", "follow", "subject", "audio_lead_s", "audio_tail_s"}
INTERPOLATIONS = ("nearest", "blend", "flow")
AUDIO = {"music", "drums", "sfx", "duck_db", "target_lufs", "chords", "fx", "key", "pump_db", "clips", "bus_fx", "sfx_vs_voice_db", "dialogue"}
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _number(value, low, strict=False):
    return (type(value) in (int, float) and low <= value < math.inf and value > -math.inf
            and (not strict or value > low))


def _values(d, where, err):
    for k, v in d.items():
        if isinstance(v,dict) and 'curve' in v:
            try:curves.validate(v)
            except curves.Invalid as exc:err('%s: %s: %s'%(where,k,exc))
            continue
        if isinstance(v, list) and (k in {"at", "size", "points", "dash", "box", "offset", "scroll", "to"} or k.isdigit()):
            _values({str(i): item for i, item in enumerate(v)}, where, err)
        if isinstance(v, dict) and "audio" in v and k not in ("in", "out"):
            if (set(v) - {"audio", "feature", "base", "gain", "smooth", "decay"} or v["audio"] not in reactive.BUSES
                    or v.get("feature") not in reactive.FEATURES
                    or not all(_number(v.get(q, 0), -math.inf) for q in ("base", "gain"))
                    or not _number(v.get("decay", 0), 0)
                    or type(v.get("smooth", 0)) is not int or v.get("smooth", 0) < 0):
                err("%s: audio value needs a bus, level/low/high/onset feature and valid base, gain, smooth or decay" % where)
        if isinstance(v, dict) and "wiggle" in v and k not in ("in", "out"):
            base, amplitude = v.get("base", 0), v["wiggle"]
            pair = lambda p, low: isinstance(p, list) and len(p) == 2 and all(_number(n, low) for n in p)
            if (set(v) - {"base", "wiggle", "freq", "octaves", "seed"}
                    or not (_number(base, -math.inf) or pair(base, -math.inf))
                    or not (_number(amplitude, 0) or isinstance(base, list) and pair(amplitude, 0))
                    or not _number(v.get("freq", 2), 0, strict=True)
                    or type(v.get("octaves", 1)) is not int or not 1 <= v.get("octaves", 1) <= 8
                    or type(v.get("seed", 0)) is not int):
                err("%s: wiggle takes finite base, nonnegative amplitude, positive freq, 1–8 octaves and an integer seed" % where)
        if k == "variation" and isinstance(v, dict):  # font axes: each value is animatable
            from .layers import AXIS_NAMES
            for ax, av in v.items():
                if ax not in AXIS_NAMES:
                    err("%s: unknown font axis '%s'; choose from %s" % (where, ax, sorted(AXIS_NAMES)))
                elif isinstance(av, dict):
                    _values({ax: av}, where, err)
            continue
        if isinstance(v, dict) and k not in ("in", "out"):
            bad = set(v) - VALUE_KEYS
            if bad:
                err("%s: '%s' has unknown animation key(s) %s; allowed: %s"
                    % (where, k, sorted(bad), sorted(VALUE_KEYS)))
            if v.get("ease") and v["ease"] not in EASE:
                err("%s: unknown ease '%s'; choose from %s" % (where, v["ease"], sorted(EASE)))


def _sample_values(value, c):
    for i in curves.sample_frames(value,c.n):
        yield val(value, c.local(i, c.n))


def _check_subject(s, where, err):
    if "source" not in s:
        err("%s: a subject matte needs a shot source" % where)
    pack = s.get("matte")
    if not s.get("chroma_key") and not (isinstance(pack, dict) and pack.get("file")):
        if isinstance(s.get("cutout"), dict):
            if sys.platform != "darwin":
                err("%s: cutting out any subject needs macOS; cutout: true cuts out people everywhere" % where)
        elif not cutout.available():
            err("%s: %s, or supply a matte sequence" % (where, cutout.HOW))
        return not isinstance(s.get("cutout"), dict) and "steady" not in (pack or {})


def _check_step(s,c,where,err):
    if "step" not in s:return
    _values({"step":s["step"]},where,err)
    try:
        if not all(_number(v,1) and v==int(v) for v in _sample_values(s["step"],c)):
            raise ValueError
    except (ValueError,TypeError,KeyError,ArithmeticError):
        err("%s: step must stay a positive whole number of output frames" % where)


def _check_footage(s, n, fps, g, beat, where, err):
    _check_step(s,Ctx(0,n,g,fps,beat,1080,1920,1),where,err)
    for key, options in (("flip", footage.FLIPS), ("mirror", footage.MIRRORS)):
        if key in s and s[key] not in options:
            err("%s: %s must be one of %s" % (where, key, ", ".join(options)))
    for key in ("hold", "reverse"):
        if key in s and type(s[key]) is not bool:
            err("%s: %s must be true or false" % (where, key))
    if not _number(s.get("in_s", 0), 0):
        err("%s: in_s must be finite and nonnegative" % where)
    focus = s.get("focus", [0.5, 0.5])
    if not isinstance(focus, list) or len(focus) != 2 or not all(_number(v, 0) and v <= 1 for v in focus):
        err("%s: focus must be [x, y] within [0, 1]" % where)
    indices = s.get("_source_frames")
    speed = s.get("speed", 1.0)
    def _sample(i):
        return type(i) is int and i >= 0
    if indices is not None and (not indices or not all(
            _sample(i) or (isinstance(i, list) and i and all(_sample(j) for j in i)) for i in indices)):
        err("%s: frame selection must list nonnegative whole source frames (or lists of them to average)" % where)
        return None
    if indices is not None and (s.get("reverse") or "speed" in s or s.get("hold")):
        err("%s: explicit frames cannot be combined with reverse, speed or hold" % where)
    if s.get("hold") and (s.get("reverse") or isinstance(speed, dict)):
        err("%s: hold cannot be combined with reverse or a speed curve" % where)
    if isinstance(speed, dict):
        _values({"speed": speed}, where, err)
    elif not _number(speed, 0, strict=True):
        err("%s: speed must be a finite positive number or an animation" % where)
        return None
    try:
        return footage.selection(dict(s, frames=n), fps, g, beat)
    except (ArithmeticError, KeyError, ValueError, TypeError) as exc:
        err("%s: invalid speed curve (%s)" % (where, exc))
        return None
