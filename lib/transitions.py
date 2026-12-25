"""Transitions between two shots: numpy built-ins plus 67 GLSL transitions on the GPU.

A shot's "transition" plays over its first `frames` frames, blending from the previous
shot's continuation (the renderer renders the previous shot a little longer) into this one.
Edit timing doesn't change.

  "transition": {"type": "dissolve", "frames": 8}
  "transition": {"type": "gl:CrossZoom", "frames": 10, "params": {"strength": 0.5}}
  "transition": {"type": "wipe", "frames": 6, "direction": "left", "ease": "inout_cubic"}
"""
import json
import math
import os

import numpy as np

from .ease import Ctx, EASE

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GL_JSON = os.path.join(HERE, "vendor", "gl-transitions", "gl-transitions.json")
KEYS = {"type", "frames", "params", "direction", "ease", "color", "softness", "map", "invert", "at", "seed", "edge", "from", "grow", "block"}

# ---------------------------------------------------------------- numpy built-ins


def _ramp(W, H, direction, p, soft):
    if direction in ("left", "right"):
        g = np.linspace(0, 1, W, dtype=np.float32)[None, :].repeat(H, 0)
        g = 1 - g if direction == "left" else g
    else:
        g = np.linspace(0, 1, H, dtype=np.float32)[:, None].repeat(W, 1)
        g = 1 - g if direction == "up" else g
    edge = p * (1 + soft) - soft
    return np.clip((edge - g) / max(soft, 1e-4) + 1, 0, 1)[..., None]


def _shift(x, dx, dy):
    out = np.zeros_like(x)
    H, W = x.shape[:2]
    dx, dy = int(round(dx)), int(round(dy))
    xs0, xs1, xd0 = max(0, -dx), min(W, W - dx), max(0, dx)
    ys0, ys1, yd0 = max(0, -dy), min(H, H - dy), max(0, dy)
    if xs1 > xs0 and ys1 > ys0:
        out[yd0:yd0 + ys1 - ys0, xd0:xd0 + xs1 - xs0] = x[ys0:ys1, xs0:xs1]
    return out


def _zoom(x, z):
    from .fx import affine
    return affine(x, z)


BUILTIN = {}


def builtin(name):
    def reg(f):
        BUILTIN[name] = f
        return f
    return reg


@builtin("dissolve")
def _dissolve(a, b, p, T):
    return a * (1 - p) + b * p


@builtin("dip")
def _dip(a, b, p, T):
    from .fx import color
    c = color(T.get("color", "#000000"))
    return a * (1 - p * 2) + c * p * 2 if p < 0.5 else c * (2 - p * 2) + b * (p * 2 - 1)


@builtin("flash")
def _flash(a, b, p, T):
    w = math.exp(-((p - 0.5) / 0.18) ** 2)
    base = a if p < 0.5 else b
    return np.clip(base * (1 - w) + w, 0, 1)


@builtin("wipe")
def _wipe(a, b, p, T):
    m = _ramp(a.shape[1], a.shape[0], T.get("direction", "left"), p, T.get("softness", 0.08))
    return a * (1 - m) + b * m


@builtin("push")
def _push(a, b, p, T):
    H, W = a.shape[:2]
    d = T.get("direction", "left")
    vx, vy = {"left": (-W, 0), "right": (W, 0), "up": (0, -H), "down": (0, H)}[d]
    return np.maximum(_shift(a, vx * p, vy * p), 0) + _shift(b, vx * (p - 1), vy * (p - 1))


@builtin("zoom")
def _zoomthrough(a, b, p, T):
    if p < 0.5:
        return _zoom(a, 1 + 1.6 * EASE["in_cubic"](p * 2)) * (1 - p) + b * p
    return a * (1 - p) + _zoom(b, 1 + 0.6 * (1 - EASE["out_cubic"]((p - 0.5) * 2))) * p


@builtin("whip")
def _whip(a, b, p, T):
    from .fx import smear
    H, W = a.shape[:2]
    d = -1 if T.get("direction", "left") == "left" else 1
    blur = math.sin(math.pi * p) * 0.25 * W
    m = a if p < 0.5 else b
    off = d * W * (p if p < 0.5 else p - 1) * 0.6
    return smear(np.roll(m, int(off), axis=1), blur)


@builtin("spin")
def _spin(a, b, p, T):
    """The outgoing shot spins away and the incoming one spins to rest, blurred along the turn. The picture
    repeats as a mirror past its edges, so no black corner ever shows."""
    from . import stylize
    turn = -1 if T.get("direction", "left") in ("left", "up") else 1
    degrees = 100.
    H, W = a.shape[:2]

    def angle(q):       # accelerates into the cut, then settles out of it
        return turn * math.radians(degrees) * (EASE["in_cubic"](q * 2) if q < .5 else EASE["out_cubic"](q * 2 - 1) - 1)
    m = a if p < .5 else b
    yy, xx = np.mgrid[:H, :W].astype(np.float32)
    ux, uy = xx - (W - 1) / 2, yy - (H - 1) / 2

    def turned(image, t, zoom=1.):
        ca, sa = math.cos(t) / zoom, math.sin(t) / zoom
        sx, sy = ca * ux + sa * uy + (W - 1) / 2, -sa * ux + ca * uy + (H - 1) / 2
        sx = (W - 1) - np.abs(sx % (2 * W - 2) - (W - 1))      # reflect about both edges
        sy = (H - 1) - np.abs(sy % (2 * H - 2) - (H - 1))
        return stylize.bilinear(image, sx, sy)
    # Blur along the turn: three averages of three, each a third as wide, make 27 even steps.
    span = .34 * 4 * (p * p if p < .5 else (1 - p) ** 2)
    if span > .01:
        for k in (3, 9, 27):
            m = (turned(m, -span / k) + m + turned(m, span / k)) / 3
    return turned(m, angle(p), 1 + .18 * math.sin(math.pi * p))


from . import reveal
for _kind in ("luma","ink","burn","subject"):
    builtin(_kind)(reveal.apply)


# These names are rendered by stream, which owns the fixed endpoint and incoming motion.
def _stream_only(a,b,p,T):
    if p<=0:return a
    if p>=1:return b
    raise ValueError(T['type']+" needs fixed endpoints and frame history; render it through studio render/stream")
builtin("morph")(_stream_only)
builtin("mosh")(_stream_only)

# ---------------------------------------------------------------- GLSL on the GPU

_GL = {"ctx": None, "progs": {}, "list": None, "failed": {}}
VERT = """#version 330
in vec2 in_pos; out vec2 v_uv;
void main(){ v_uv = in_pos * 0.5 + 0.5; gl_Position = vec4(in_pos, 0.0, 1.0); }"""
FRAG = """#version 330
uniform sampler2D from_tex; uniform sampler2D to_tex;
uniform float progress; uniform float ratio;
in vec2 v_uv; out vec4 frag;
vec4 getFromColor(vec2 uv){ return texture(from_tex, uv); }
vec4 getToColor(vec2 uv){ return texture(to_tex, uv); }
%s
void main(){ frag = transition(v_uv); }"""


def gl_list():
    if _GL["list"] is None:
        try:
            with open(GL_JSON) as f:
                # Skip the two that need an extra image (a luma or displacement map).
                _GL["list"] = {t["name"]: t for t in json.load(f)
                               if "sampler2D" not in (t.get("paramsTypes") or {}).values()}
        except OSError:
            _GL["list"] = {}
    return _GL["list"]


def gl_available():
    if _GL["ctx"] is False:
        return False
    if _GL["ctx"] is None:
        try:
            import moderngl
            _GL["ctx"] = moderngl.create_standalone_context()
        except Exception:
            _GL["ctx"] = False
            return False
    return True


def _program(name):
    if name in _GL["progs"]:
        return _GL["progs"][name]
    ctx = _GL["ctx"]
    src = gl_list()[name]["glsl"]
    prog = ctx.program(vertex_shader=VERT, fragment_shader=FRAG % src)
    vbo = ctx.buffer(np.array([-1, -1, 1, -1, -1, 1, 1, 1], np.float32).tobytes())
    vao = ctx.vertex_array(prog, [(vbo, "2f", "in_pos")])
    _GL["progs"][name] = (prog, vao)
    return prog, vao


def _gl(name, a, b, p, T):
    import moderngl
    ctx = _GL["ctx"]
    prog, vao = _program(name)
    H, W = a.shape[:2]
    up = lambda x: ctx.texture((W, H), 3, np.ascontiguousarray(np.flipud(np.clip(x, 0, 1) * 255).astype(np.uint8)).tobytes())
    ta, tb = up(a), up(b)
    for t in (ta, tb):
        t.repeat_x = t.repeat_y = False
        t.filter = (moderngl.LINEAR, moderngl.LINEAR)
    fbo = ctx.simple_framebuffer((W, H), components=3)
    fbo.use()
    ta.use(0)
    tb.use(1)
    meta = gl_list()[name]
    params = dict(meta.get("defaultParams") or {})
    params.update(T.get("params") or {})
    vals = {"from_tex": 0, "to_tex": 1, "progress": float(p), "ratio": W / float(H)}
    for k, v in params.items():
        typ = (meta.get("paramsTypes") or {}).get(k, "")
        vals[k] = tuple(v) if isinstance(v, list) else (int(v) if typ in ("int", "bool") else v)
    for k, v in vals.items():
        if k in prog:
            try:
                prog[k].value = v
            except Exception:
                pass
    ctx.clear(0, 0, 0)
    vao.render(moderngl.TRIANGLE_STRIP)
    out = np.frombuffer(fbo.read(components=3), np.uint8).reshape(H, W, 3)
    for o in (ta, tb, fbo):
        o.release()
    return np.flipud(out).astype(np.float32) / 255.0


def names():
    return sorted(BUILTIN) + ["gl:" + n for n in sorted(gl_list())]


def check_type(T):
    t = T.get("type")
    if t in BUILTIN:
        return None
    if isinstance(t, str) and t.startswith("gl:"):
        if t[3:] not in gl_list():
            return "unknown GL transition '%s'; see ./studio catalog" % t
        return None
    return "unknown transition '%s'; choose a built-in (%s) or gl:<name>" % (t, ", ".join(sorted(BUILTIN)))


def apply(T, a, b, p, context=None, matte=None):
    """Blend frame a (outgoing) into b (incoming) at progress p in 0..1 (uint8 or float)."""
    a = a.astype(np.float32) / 255.0 if a.dtype == np.uint8 else a
    b = b.astype(np.float32) / 255.0 if b.dtype == np.uint8 else b
    p = EASE[T.get("ease", "linear")](p)
    if T["type"] in ("luma","ink","burn","subject"):
        context=context or Ctx(0,1,0,25,None,a.shape[1],a.shape[0],1)
        T=dict(T,_context=context,_matte=matte)
    t = T["type"]
    if t.startswith("gl:"):
        name = t[3:]
        if gl_available() and name not in _GL["failed"]:
            try:
                return _gl(name, a, b, p, T)
            except Exception as ex:
                _GL["failed"][name] = str(ex)
        return _dissolve(a, b, p, T)  # no GPU or the shader failed: degrade to a dissolve
    return np.clip(BUILTIN[t](a, b, p, T), 0, 1)
