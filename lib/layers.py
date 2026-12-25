"""Things drawn over (or behind the subject of) the picture: type, shapes, images, particles.

Positions are fractions of the frame (0,0 top-left; 1,1 bottom-right). Text `size` is a
fraction of frame height; `fit` is a fraction of frame width. Other sizes are fractions
of frame width unless stated.
"""
import functools
import math
import os
import subprocess

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from . import emoji, layerfx, strokes
from . import graphics, typecraft, nested
from .ease import EASE, spring, val
from .fx import color

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SYS = "/System/Library/Fonts/Supplemental/"
FONTS = {
    "impact": SYS + "Impact.ttf", "din": SYS + "DIN Condensed Bold.ttf",
    "mono": SYS + "Courier New Bold.ttf", "hand": SYS + "Bradley Hand Bold.ttf",
    "didot": SYS + "Didot.ttc", "black": SYS + "Arial Black.ttf", "arial": SYS + "Arial Bold.ttf",
    "devanagari": SYS + "Kohinoor.ttc", "devanagari_serif": SYS + "ITFDevanagari.ttc",
    # Open Font License fonts shipped in fonts/ (licences next to them)
    "inter": os.path.join(HERE, "fonts", "Inter-Variable.ttf"),
    "space_grotesk": os.path.join(HERE, "fonts", "SpaceGrotesk-Variable.ttf"),
    "anton": os.path.join(HERE, "fonts", "Anton-Regular.ttf"),
    "bebas": os.path.join(HERE, "fonts", "BebasNeue-Regular.ttf"),
    "barlow": os.path.join(HERE, "fonts", "BarlowCondensed-Black.ttf"),
    "instrument": os.path.join(HERE, "fonts", "InstrumentSerif-Regular.ttf"),
    "instrument_italic": os.path.join(HERE, "fonts", "InstrumentSerif-Italic.ttf"),
    "plex_mono": os.path.join(HERE, "fonts", "IBMPlexMono-Bold.ttf"),
    "mukta": os.path.join(HERE, "fonts", "Mukta-ExtraBold.ttf"),
}
DRAW = {}
PARAMS = {}
COMMON = {"id", "type", "start", "end", "at", "prefer", "scale", "rotate", "opacity", "in", "out",
          "behind_subject", "blend", "read", "fx", "mask"}
OUT_ANIMS = {"fade", "pop", "slide", "shrink", "drop", "wipe"}
ANIMS = {"slam", "pop", "fade", "slide", "type", "spring", "anticipate", "squash", "scramble"}


def layer(name, *params):
    def reg(f):
        DRAW[name] = f
        PARAMS[name] = set(params)
        return f
    return reg


def font_path(name):
    if name in FONTS:
        return FONTS[name]
    for p in (name, os.path.join(HERE, "fonts", name)):
        if os.path.exists(p):
            return p
    return None


def _rgba(c, a=255):
    """RGBA for PIL. An 8-digit hex colour (#rrggbbaa) carries its own alpha."""
    r = (color(c) * 255).astype(int)
    if isinstance(c, str) and len(c.lstrip("#")) == 8:
        a = round(a * int(c.lstrip("#")[6:8], 16) / 255)
    return (int(r[0]), int(r[1]), int(r[2]), a)


AXIS_NAMES = {"wght": b"Weight", "wdth": b"Width", "opsz": b"Optical size", "slnt": b"Slant", "ital": b"Italic"}


def _font_obj(path, px, var=None):
    f = ImageFont.truetype(path, max(4, px), index=1 if path.endswith("Didot.ttc") else 0)
    if var:
        try:
            axes = f.get_variation_axes()
        except (OSError, AttributeError):
            return f
        want = dict(var)
        vals = []
        for ax in axes:
            name = ax["name"] if isinstance(ax["name"], bytes) else str(ax["name"]).encode()
            tag = next((t for t, n in AXIS_NAMES.items() if n.lower() == name.lower()), None)
            v = want.get(tag, ax["default"])
            vals.append(max(ax["minimum"], min(ax["maximum"], v)))
        f.set_variation_by_axes(vals)
    return f


@functools.lru_cache(maxsize=256)
def _text_sprite(text, path, px, fill, stroke_px, stroke_fill, tracking_px, align, var=None):
    f = _font_obj(path, px, var)
    if emoji.contains(text):
        return emoji.rich(text, f, px, fill, stroke_px, stroke_fill, tracking_px, align)
    d = ImageDraw.Draw(Image.new("L", (8, 8)))
    if "\n" in text or not tracking_px:
        bb = [int(math.ceil(v)) for v in
              d.multiline_textbbox((0, 0), text, font=f, stroke_width=stroke_px, align=align, spacing=px * 0.12)]
        img = Image.new("RGBA", (bb[2] - bb[0] + 4, bb[3] - bb[1] + 4), (0, 0, 0, 0))
        ImageDraw.Draw(img).multiline_text((2 - bb[0], 2 - bb[1]), text, font=f, fill=fill, align=align,
                                           spacing=px * 0.12, stroke_width=stroke_px, stroke_fill=stroke_fill)
        return img
    widths = [d.textlength(ch, font=f) for ch in text]
    bb = [int(math.ceil(v)) for v in d.textbbox((0, 0), text, font=f, stroke_width=stroke_px)]
    w = int(sum(widths) + tracking_px * (len(text) - 1)) + 2 * stroke_px + 4
    img = Image.new("RGBA", (w, bb[3] - bb[1] + 4), (0, 0, 0, 0))
    dd, x = ImageDraw.Draw(img), 2 + stroke_px
    for ch, cw in zip(text, widths):
        dd.text((x, 2 - bb[1]), ch, font=f, fill=fill, stroke_width=stroke_px, stroke_fill=stroke_fill)
        x += cw + tracking_px
    return img


def text_px(L, W, H):
    """Font size in pixels for a text layer."""
    path = font_path(L.get("font", "impact"))
    words = L.get("words") or [L.get("text", "")]
    if "fit" in L:
        f = ImageFont.truetype(path, 200, index=1 if path.endswith("Didot.ttc") else 0)
        d = ImageDraw.Draw(Image.new("L", (8, 8)))
        widest = max(emoji.rich(w, f, 200, (255, 255, 255), 0, None, 0, "center").width
                     if emoji.contains(w) else d.multiline_textbbox((0, 0), w, font=f)[2] for w in words) or 1
        return int(200 * L["fit"] * W / widest)
    return int(L.get("size", 0.06) * H)


@layer("text", "text", "words", "every", "font", "size", "fit", "color", "colors", "stroke",
       "stroke_color", "tracking", "align", "variation", "shadow", "path")
def _text(L, c):
    if L.get("path"):
        return typecraft.path_text(L,c)
    px = text_px(L, c.W, c.H)
    txt, col = L.get("text", ""), L.get("color", "#ffffff")
    if L.get("words"):  # one word per beat
        if getattr(c,'tempo_clock',None) is not None:
            from .tempo_words import index
            k, age = index(L,c)
        else:
            step = (c.beat or c.fps / 2.0) * L.get("every", 1)
            k = int(c.i // step)
            age = int(c.i - k * step)
        txt = L["words"][k % len(L["words"])]
        if L.get("colors"):
            col = L["colors"][k % len(L["colors"])]
        c = c.local(age, c.n)
    full = txt
    a_in = L.get("in") or {}
    if a_in.get("type") == "type":
        txt = txt[:max(0, int(math.ceil(len(txt) * min(1.0, (c.i + 1) / float(a_in.get("frames", 12))))))]
    var = None
    if L.get("variation"):  # variable-font axes, each animatable: {"wght": {"from": 100, "to": 900}}
        var = tuple(sorted((k, round(val(v, c), 1)) for k, v in L["variation"].items()))
    args = (L_font(L), px, _rgba(col), int(L.get("stroke", 0) * px), _rgba(L.get("stroke_color", "#000000")),
            int(L.get("tracking", 0) * px), L.get("align", "center"), var)
    if a_in.get("type")=="scramble":
        return typecraft.decode_sprite(L,c,full,args)
    if not txt:
        return None, c
    spr = _text_sprite(txt, *args)
    if txt != full:  # keep typed text anchored where the finished line will sit
        fw = _text_sprite(full, *args).width
        pad = Image.new("RGBA", (fw, spr.height), (0, 0, 0, 0))
        pad.paste(spr, (0, 0))
        spr = pad
    return spr, c


def L_font(L):
    return font_path(L.get("font", "impact"))


@layer("mesh3d", "shape", "width", "yaw", "pitch", "color", "edge")
def _mesh3d(L, c):
    px = max(4, round(val(L.get("width"), c, 0.58) * c.W))
    angles = (val(L.get("yaw"), c, 25), val(L.get("pitch"), c, 24))
    edge = _rgba(L["edge"]) if L.get("edge") else None
    return graphics.mesh_sprite(L.get("shape", "gem"), px, angles,
                                _rgba(L.get("color", "#92edf0")), edge), c


@layer("type3d", "text", "font", "size", "fit", "tracking", "color", "side_color", "material", "depth",
       "yaw", "pitch", "variation", "shadow")
def _type3d(L, c):
    from . import type3d
    px = max(8, text_px(L, c.W, c.H))
    var = tuple(sorted((k, round(val(v, c), 1)) for k, v in L["variation"].items())) if L.get("variation") else None
    word = _text_sprite(L["text"], L_font(L), px, (255, 255, 255, 255), 0, None, int(L.get("tracking", 0) * px), "center", var)
    pad = max(3, px // 24)
    mask = Image.new("L", (word.width + 2 * pad, word.height + 2 * pad))
    mask.paste(word.getchannel("A"), (pad, pad))
    material = L.get("material", "flat")
    tint = _rgba(L.get("color", "#ffffff"))
    side = _rgba(L["side_color"]) if L.get("side_color") else {"chrome": (70, 78, 96, 255), "gold": (150, 92, 20, 255)}.get(
        material, tuple(int(v * .55) for v in tint[:3]) + (255,))
    return type3d.sprite(mask, tint, side, material, float(val(L.get("yaw"), c, -22)), float(val(L.get("pitch"), c, 8)),
                         max(0., float(val(L.get("depth"), c, .22))) * px), c


@layer("kinetic_text", "text", "font", "size", "fit", "tracking", "color",
       "stagger", "travel", "settle", "shadow")
def _kinetic_text(L, c):
    px = max(4, text_px(L, c.W, c.H))
    layout, width, height = graphics.type_layout(L["text"], L_font(L), px,
                                                 round(px * L.get("tracking", 0)),
                                                 _rgba(L.get("color", "#ffffff")))
    travel = round(px * L.get("travel", 0.65))
    pad = abs(travel) + max(4, px // 6)
    canvas = Image.new("RGBA", (max(1, width + 2 * pad), height + 2 * pad))
    if c.i >= 10 ** 6:  # bounds() measures the visible artwork, not travel padding
        pad = max(4, px // 6)
        canvas = Image.new("RGBA", (max(1, width + 2 * pad), height + 2 * pad))
    for glyph, x, y, index in layout:
        elapsed = c.i - index * L.get("stagger", 2)
        if elapsed >= 0:
            progress = min(1., (elapsed + 1) / L.get("settle", 8))
            shift = round((1 - EASE["out_back"](progress)) * travel)
            if progress < 0.5:
                glyph = glyph.copy()
                glyph.putalpha(glyph.getchannel("A").point(lambda a: round(a * progress * 2)))
            canvas.alpha_composite(glyph, (x + pad, y + pad + shift))
    if c.i >= 10 ** 6 and canvas.getbbox():
        canvas = canvas.crop(canvas.getbbox())
    return canvas, c


@layer("rect", "size", "color", "radius", "anchor")
def _rect(L, c):
    # Hairlines stay at least one pixel at draft scales.
    size = val(L["size"], c)
    w, h = int(size[0] * c.W), int(size[1] * c.H)
    if ("anchor" in L or isinstance(L["size"], dict) or any(isinstance(v, dict) for v in L["size"])) and min(w, h) <= 0:
        return None, c
    w, h = max(1, w), max(1, h)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(img).rounded_rectangle((0, 0, w - 1, h - 1), radius=max(0, int(val(L.get("radius"), c, 0) * c.W)),
                                          fill=_rgba(L.get("color", "#000000")))
    return img, c


@layer("star", "radius", "color", "filled")
def _star(L, c):
    radius = max(2, round(val(L.get("radius"), c, 0.02) * c.W))
    im = Image.new("RGBA", (2 * radius + 2, 2 * radius + 2))
    points = []
    for k in range(10):
        angle = (k / 5 - 0.5) * math.pi
        r = radius * (0.46 if k % 2 else 1)
        points.append((radius + 1 + r * math.cos(angle), radius + 1 + r * math.sin(angle)))
    color = _rgba(L.get("color", "#ffd45b"))
    d = ImageDraw.Draw(im)
    if L.get("filled", True):
        d.polygon(points, fill=color)
    else:
        d.line([*points, points[0]], fill=color, width=max(1, radius // 6), joint="curve")
    return im, c


@layer("circle", "radius", "color", "ring")
def _circle(L, c):
    r = max(1, int(val(L.get("radius"), c, 0.1) * c.W))
    img = Image.new("RGBA", (2 * r + 2, 2 * r + 2), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if L.get("ring"):
        d.ellipse((1, 1, 2 * r, 2 * r), outline=_rgba(L.get("color", "#ffffff")), width=max(1, int(L["ring"] * c.W)))
    else:
        d.ellipse((1, 1, 2 * r, 2 * r), fill=_rgba(L.get("color", "#ffffff")))
    return img, c


@functools.lru_cache(maxsize=32)
def _image(path, w):
    img = Image.open(path).convert("RGBA")
    return img.resize((w, max(1, int(img.height * w / float(img.width)))), Image.LANCZOS)


@layer("image", "file", "width")
def _img(L, c):
    return _image(L["file"], max(1, int(L.get("width", 0.5) * c.W))), c


@functools.lru_cache(maxsize=512)
def _foot(word, path, px, stroke):
    """Pixels from the top of a word's sprite down to its baseline."""
    f = _font_obj(path, px)
    top = ImageDraw.Draw(Image.new("L", (8, 8))).multiline_textbbox((0, 0), word, font=f, stroke_width=stroke)[1]
    return f.getmetrics()[0] + 2 - int(math.ceil(top))


@functools.lru_cache(maxsize=64)
def _cap(path, px):
    box = _font_obj(path, px).getbbox("H")
    return box[3] - box[1]


@layer("caption", "chunks", "style", "font", "size", "color", "highlight", "stroke", "stroke_color", "case", "shadow", "emphasis")
def _caption(L, c):
    """Word-timed caption phrase (see lib/captions.py). Draws the phrase active at this frame."""
    cur = None
    for ch in L.get("chunks", []):
        if ch["start"] <= c.i < ch["end"]:
            cur = ch
            break
    if cur is None:
        return None, c
    style = L.get("style", "pop")
    px = int(L.get("size", 0.052) * c.H)
    path = font_path(L.get("font", "black"))
    stroke = int(L.get("stroke", 0.09) * px)
    words = [w["w"].upper() if L.get("case") == "upper" else w["w"].lower() if L.get("case") == "lower" else w["w"]
             for w in cur["words"]]
    base, hi = L.get("color", "#ffffff"), L.get("highlight", "#ffe600")
    sprites = []
    for w, info in zip(words, cur["words"]):
        lit = style != "plain" and (info["s"] <= c.i < max(info["e"], info["s"] + 1) if style == "pop"
                                    else c.i >= info["s"])
        emph=L.get("emphasis") or {}
        word_px=round(px*val(emph.get("scale"),c,1.4)) if lit and emph else px
        word_color=emph.get("color",hi) if lit else base
        fill=_rgba("#ffffff") if L.get("_fill_only") else _rgba(word_color if emph else hi if lit else base)
        outline=(0,0,0,0) if L.get("_fill_only") else _rgba(L.get("stroke_color", "#000000"))
        spr = _text_sprite(w, path, word_px, fill, stroke, outline, 0, "center")
        foot = None if emoji.contains(w) else _foot(w, path, word_px, stroke)
        if style == "pop" and lit:
            k = max(0.0, 1.0 - (c.i - info["s"]) / 4.0)
            sc = 1.0 + 0.14 * k
            foot = None if foot is None else foot * sc
            spr = spr.resize((max(1, int(spr.width * sc)), max(1, int(spr.height * sc))), Image.BILINEAR)
        spr.info["foot"] = foot
        sprites.append(spr)
    gap = int(px * 0.28)
    max_w = int(c.W * 0.86)
    lines, line, width = [], [], 0
    for spr in sprites:  # wrap to the frame
        if line and width + gap + spr.width > max_w:
            lines.append(line)
            line, width = [], 0
        width += (gap if line else 0) + spr.width
        line.append(spr)
    lines.append(line)
    cap = _cap(path, px)
    lh = max(int(px * 1.25), max(sp.height for sp in sprites)+int(px*.2)) if L.get("emphasis") else int(px * 1.25)
    tw = max(sum(sp.width for sp in ln) + gap * (len(ln) - 1) for ln in lines)
    img = Image.new("RGBA", (max(1, tw), lh * len(lines) + int(px * 0.4)), (0, 0, 0, 0))
    for r, ln in enumerate(lines):
        x = (tw - (sum(sp.width for sp in ln) + gap * (len(ln) - 1))) // 2
        for sp in ln:
            # Words share a baseline: centring each one would lift every word with a "y" or a "g".
            foot = sp.info.get("foot")
            y = r * lh + int(px * 0.2) + ((lh - sp.height) // 2 if foot is None else int(round((lh + cap) / 2 - foot)))
            img.alpha_composite(sp, (max(0, x), max(0, y)))
            x += sp.width + gap
    if img.width > max_w:  # a single very long word: shrink to fit
        img = img.resize((max_w, max(1, int(img.height * max_w / img.width))), Image.BILINEAR)
    return img, c


class _Clip(object):
    """Sequential RGBA reader for an overlay video; reopens (seeking) when access jumps."""

    def __init__(self, path, in_s, w, h, fps, loop):
        self.path, self.in_s, self.w, self.h, self.fps, self.loop = path, in_s, w, h, fps, loop
        self.p, self.next, self.last = None, 0, None

    def close(self):
        if self.p:
            self.p.stdout.close()
            self.p.kill()
            self.p.wait()
            self.p = None

    def _open(self, i):
        self.close()
        from . import conform
        pre = []
        if "%" in self.path:
            pre = ["-framerate", "%g" % self.fps, "-start_number", str(_seq_start(self.path))]
        elif self.path.lower().endswith(".webm"):
            pre = ["-c:v", "libvpx-vp9"]  # the native VP9 decoder drops the alpha channel
        cmd = ["ffmpeg", "-v", "error", "-nostdin"] + pre + ["-ss", "%g" % (self.in_s + i / float(self.fps)),
               "-i", self.path, "-an", "-sn", "-vf", ",".join(
                   ["fps=%g" % self.fps] + conform.resize(self.path, "scale=%d:%d:flags=bicubic" % (self.w, self.h)) + ["format=rgba"]), "-f", "rawvideo", "-"]
        self.p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.next = i

    def frame(self, i):
        if self.p is None or i != self.next:
            self._open(i)
        buf = self.p.stdout.read(self.w * self.h * 4)
        if len(buf) < self.w * self.h * 4:
            if self.loop and i > 0:
                self._open(0)
                self.next = i  # keep counting frames; the stream restarts from in_s
                buf = self.p.stdout.read(self.w * self.h * 4)
            if len(buf) < self.w * self.h * 4:
                self.next = i + 1
                return self.last
        self.next = i + 1
        self.last = Image.frombuffer("RGBA", (self.w, self.h), buf, "raw", "RGBA", 0, 1)
        return self.last


def _seq_start(pattern):
    import glob
    import re
    head, tail = pattern.split("%", 1)
    m = re.match(r"0?(\d*)d(.*)", tail)
    files = sorted(glob.glob(head + "*" + (m.group(2) if m else "")))
    for f in files:
        num = f[len(head):len(f) - len(m.group(2))] if m and m.group(2) else f[len(head):]
        if num.isdigit():
            return int(num)
    return 0


def _first_file(pattern):
    if "%" not in pattern:
        return pattern if os.path.exists(pattern) else None
    import glob
    head, tail = pattern.split("%", 1)
    rest = tail.split("d", 1)[1] if "d" in tail else ""
    files = sorted(glob.glob(head + "*" + rest))
    return files[0] if files else None


@functools.lru_cache(maxsize=64)
def video_size(path):
    """Width and height of an overlay video (or the first frame of an image sequence)."""
    first = _first_file(path)
    if first and os.path.splitext(first)[1].lower() in (".png", ".tif", ".tiff", ".exr", ".webp", ".jpg"):
        with Image.open(first) as im:
            return im.size
    from . import media
    v = media.probe(first or path)["video"]
    return v["width"], v["height"]


_CLIPS = {}


@layer("video", "file", "in_s", "width", "loop")
def _video(L, c):
    """Overlay footage with its own alpha: a HyperFrames, Remotion, Motion Canvas or Blender
    render (ProRes 4444 .mov, VP9 .webm with alpha, or a PNG sequence like 'frames/%04d.png').
    Frame i of the layer shows the overlay at in_s + i / fps."""
    sw, sh = video_size(L["file"])
    w = max(2, int(round(L.get("width", 1.0) * c.W / 2)) * 2)
    h = max(2, int(round(w * sh / float(sw) / 2)) * 2)
    key = (L["file"], L.get("in_s", 0.0), w, h, c.fps, bool(L.get("loop")), L.get("start", 0), c.g - c.i)
    clip = _CLIPS.get(key)
    if clip is None:
        if len(_CLIPS) > 6:  # keep a few open (several overlays can share a shot); close the rest
            for k in list(_CLIPS)[:-6]:
                _CLIPS.pop(k).close()
        clip = _CLIPS[key] = _Clip(L["file"], L.get("in_s", 0.0), w, h, c.fps, bool(L.get("loop")))
    return clip.frame(c.i), c


@layer("particles","count", "colors", "speed", "gravity", "size", "spread", "life")
def _particles(L, c):
    """A burst from `at`. Positions are closed-form (p = v*t + g*t^2/2), so any frame renders alone."""
    n = int(L.get("count", 80))
    r = np.random.RandomState((c.seed * 7919 + n * 31 + int(L.get("start", 0))) % (2 ** 32))
    ang = r.uniform(0, 2 * math.pi, n) if L.get("spread", 360) >= 360 else \
        math.radians(-90) + np.radians(r.uniform(-0.5, 0.5, n) * L.get("spread", 360))
    spd = r.uniform(0.35, 1.0, n) * L.get("speed", 1.2) * c.W
    cols = [_rgba(k) for k in L.get("colors", ["#ff2e88", "#ffe600", "#00e5ff", "#ffffff"])]
    pick, size = r.randint(0, len(cols), n), r.uniform(0.5, 1.0, n) * L.get("size", 0.014) * c.W
    spin = r.uniform(-9, 9, n)
    t = c.i / float(c.fps)
    life = L.get("life", 1.6)
    if t > life:
        return None, c
    img = Image.new("RGBA", (c.W, c.H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    ox, oy = L.get("at", [0.5, 0.5])
    drag = (1 - math.exp(-3.0 * t)) / 3.0
    xs = ox * c.W + np.cos(ang) * spd * drag
    ys = oy * c.H + np.sin(ang) * spd * drag + 0.5 * L.get("gravity", 1.4) * c.W * t * t
    fade = int(255 * min(1.0, 2.5 * (1 - t / life)))
    for k in range(n):
        w = size[k] * (0.35 + 0.65 * abs(math.cos(spin[k] * t)))
        col = cols[pick[k]][:3] + (fade,)
        d.rectangle((xs[k] - w, ys[k] - size[k] * 0.6, xs[k] + w, ys[k] + size[k] * 0.6), fill=col)
    return img, "full"


def _anim(L, c):
    """Scale, opacity and offset (px) contributed by the layer's in/out animation.

    Returns (scale, opacity, dx, dy, stretch): stretch > 1 is taller-and-thinner, < 1 is
    squashed (squash and stretch keeps the area: x scale = 1/sqrt(stretch), y = sqrt).
    """
    s, o, dx, dy, st = 1.0, 1.0, 0.0, 0.0, 1.0
    a = L.get("in")
    if a and a["type"] != "type":
        n = float(a.get("frames", 5))
        p = min(1.0, c.i / n) if n else 1.0
        if a["type"] == "spring":
            # Scale up from `from` on a spring: overshoot and settle (follow-through).
            k = spring(c.i / float(c.fps), a)
            s *= a.get("from_scale", 0.3) + (1 - a.get("from_scale", 0.3)) * k
            o *= min(1.0, (c.i + 1) / 2.0)
        elif a["type"] == "anticipate":
            # Wind up (pull back a little) before travelling in fast: anticipation.
            d = a.get("from", [0, 0.12])
            wind = a.get("wind", 0.25)
            q = EASE["inout_cubic"](p)
            k = (1 - q) + wind * math.sin(math.pi * min(1.0, p / 0.35)) * (p < 0.35)
            dx, dy = d[0] * c.W * k, d[1] * c.H * k
            o *= min(1.0, p * 3)
        elif a["type"] == "squash":
            # Drop in, squash on landing, stretch back: classic squash and stretch.
            drop = a.get("from", -0.15)
            land = 0.6
            if p < land:
                dy = drop * c.H * (1 - EASE["in_quad"](p / land))
                st = 1.0 + 0.25 * EASE["in_quad"](p / land)
            else:
                q = (p - land) / (1 - land)
                st = 1.0 - 0.3 * math.exp(-5 * q) * math.cos(9 * q)
            o *= min(1.0, (c.i + 1) / 2.0)
        elif a["type"] == "slam":
            s *= 2.4 + (1.0 - 2.4) * EASE["out_back"](p)
            o *= min(1.0, (c.i + 1) / 2.0)
        elif a["type"] == "pop":
            s *= 0.5 + 0.5 * EASE["out_back"](p)
            o *= min(1.0, (c.i + 1) / 2.0)
        elif a["type"] == "fade":
            o *= p
        elif a["type"] == "slide":
            k = 1 - EASE["out_cubic"](p)
            d = a.get("from", [0, 0.1])
            dx, dy = d[0] * c.W * k, d[1] * c.H * k
            o *= min(1.0, p * 2)
    a = L.get("out")
    if a:
        n = val(a.get("frames"), c, 4)
        left = c.n - 1 - c.i
        if left < n and n > 0:
            p = min(1, max(0, left / n))
            kind = a["type"]
            if kind in {"fade", "pop", "drop"}:
                o *= p
            if kind == "pop":
                s *= 0.6 + 0.4 * p
            elif kind == "shrink":
                s *= p
            elif kind in {"slide", "drop"}:
                ox, oy = val(a.get("to"), c, [0, 0.25])
                q = (1 - p) ** (2 if kind == "drop" else 1)
                dx, dy = dx + ox * c.W * q, dy + oy * c.H * q
    return s, o, dx, dy, st


layer("path", "points", "smooth", "width", "color", "cap", "closed", "trim",
      "trim_start", "arrow", "dash")(strokes.draw)
layer("scribble", "shape", "size", "width", "color", "boil", "jitter",
      "loops", "draw", "seed")(strokes.draw)


@layer("panel", "source", "box", "focus", "in_s", "speed", "hold", "reverse", "flip", "mirror", "fx",
       "offset", "scroll", "frame", "shadow", "step", "interpolation", "repair")
def _panel(L, c):
    # The renderer streams the panel's source at the size of its destination box.
    return None, c


PANEL_MOVES = ("rotate", "scale", "offset", "frame", "shadow")
FRAME_KEYS = {"color", "width", "bottom", "text", "font", "text_color", "size"}


def panel_sprite(L, rgb, c):
    """A panel as a print: optional border and caption chin, then scale and rotation about its centre.
    Returns (RGBA sprite, centre x, centre y) in canvas pixels."""
    h, w = rgb.shape[:2]
    spr = Image.fromarray(np.clip(rgb * 255 + 0.5, 0, 255).astype(np.uint8)).convert("RGBA")
    fr = L.get("frame")
    shift = 0
    if fr:
        b = round(val(fr.get("width"), c, 0.02) * c.W)
        chin = round(val(fr.get("bottom"), c, fr.get("width", 0.02)) * c.W)
        card = Image.new("RGBA", (w + 2 * b, h + b + chin), _rgba(fr.get("color", "#faf8f0")))
        card.paste(spr, (b, b))
        if fr.get("text"):
            px = round(val(fr.get("size"), c, 0.032) * c.H)
            f = _font_obj(font_path(fr.get("font", "instrument_italic")) or FONTS["inter"], px)
            ImageDraw.Draw(card).text((card.width / 2, h + b + chin / 2), fr["text"], font=f,
                                      fill=_rgba(fr.get("text_color", "#1e1e28")), anchor="mm")
        spr, shift = card, (chin - b) / 2.0
    s = val(L.get("scale"), c, 1.0)
    if s != 1.0:
        spr = spr.resize((max(1, round(spr.width * s)), max(1, round(spr.height * s))), Image.BILINEAR)
    rot = val(L.get("rotate"), c, 0.0)
    # The box is the picture; a frame grows around it, so the print's centre sits below the box centre.
    x, y, bw, bh = L["box"]
    ox, oy = val(L.get("offset"), c, [0, 0])
    cx = (x + bw / 2 + ox) * c.W
    cy = (y + bh / 2 + oy) * c.H + shift * s
    if rot:
        spr = spr.rotate(rot, resample=Image.BICUBIC, expand=True)
    return spr, cx, cy


def composite_sprite(spr, cx, cy, x, c, opacity=1.0, shadow=None, mask=None, subject=None):
    """Alpha-composite an RGBA sprite centred at (cx, cy) pixels onto a float frame, clipped to it."""
    x0, y0 = round(cx - spr.width / 2), round(cy - spr.height / 2)
    if shadow:
        spr, dx, dy = _shadow(spr, shadow, c)
        x0, y0 = x0 - dx, y0 - dy
    return composite_region(spr, x0, y0, x, c, opacity, mask=mask, subject=subject)


@layer("outline", "color", "width", "offset")
@layer("sticker", "color", "width", "shadow_color", "shadow_opacity", "blur", "offset")
def _person_treatment(L, c):
    return None, c


def bounds(L, W, H):
    """Approximate resting box of a layer as fractions (x0, y0, x1, y1), or None."""
    from .ease import Ctx
    if L["type"] == "panel":
        x, y, w, h = L["box"]
        return x, y, x + w, y + h
    if L["type"] == "particles":
        return None
    if L["type"] == "video":
        sw, sh = video_size(L["file"])
        w = L.get("width", 1.0)
        h = w * W * sh / float(sw) / H
        at = L.get("at", [0.5, 0.5])
        at = at if all(isinstance(v, (int, float)) for v in at) else [0.5, 0.5]
        return (at[0] - w / 2, at[1] - h / 2, at[0] + w / 2, at[1] + h / 2)
    c = Ctx(10 ** 6, 10 ** 6 + 1, 0, 25.0, None, W, H, 0)
    spr, _ = DRAW[L["type"]](dict(L, **{"in": None, "out": None}), c)
    if spr is None:
        return None
    if L["type"]=="text" and L.get("path"):
        bb=spr.getbbox()
        return tuple(v/d for v,d in zip(bb,(W,H,W,H))) if bb else None
    at = L.get("at", [0.5, 0.5])
    at = at if all(isinstance(v, (int, float)) for v in at) else [0.5, 0.5]
    sc = L.get("scale", 1.0) if isinstance(L.get("scale", 1.0), (int, float)) else 1.0
    w, h = spr.width * sc / W, spr.height * sc / H
    return (at[0] - w / 2, at[1] - h / 2, at[0] + w / 2, at[1] + h / 2)


def _placement(L, c):
    """Resolve the sprite and uncut canvas placement used by both draw and checks."""
    start = L.get("start", 0)
    end = L.get("end", c.n)
    if c.i < start or c.i >= end:
        return None
    plane = L.get("_plane_positions")
    if plane is not None and plane[c.i] is None:
        return None
    lc = c.local(c.i - start, end - start)
    spr, lc2 = DRAW[L["type"]](L, lc)
    if spr is None:
        return None
    opacity = val(L.get("opacity"), lc, 1.0)
    if lc2 == "full":
        if (L.get("out") or {}).get("type") not in {"slide", "shrink", "drop"}:
            return spr, 0, 0, opacity, True
        lc2 = lc
    s, o, dx, dy, st = _anim(L, lc2)
    s *= val(L.get("scale"), lc, 1.0)
    opacity *= o
    rot = val(L.get("rotate"), lc, 0.0)
    if opacity <= 0.003 or s <= 0.01:
        return None
    if abs(s - 1.0) > 1e-3 or abs(st - 1.0) > 1e-3:
        sx, sy = s / math.sqrt(st), s * math.sqrt(st)
        h0 = spr.height
        spr = spr.resize((max(1, int(spr.width * sx)), max(1, int(spr.height * sy))), Image.BILINEAR)
        if st < 1.0:  # squash about the baseline, like a landing
            dy += (h0 * s - spr.height) / 2.0
    anchor = L.get("anchor")
    ax = {"left": .5, "right": -.5}.get(anchor, 0) * spr.width
    ay = {"top": .5, "bottom": -.5}.get(anchor, 0) * spr.height
    if rot:
        angle = math.radians(rot)
        ax, ay = ax * math.cos(angle) + ay * math.sin(angle), ay * math.cos(angle) - ax * math.sin(angle)
        spr = spr.rotate(rot, resample=Image.BICUBIC, expand=True)
    dx, dy = dx + ax, dy + ay
    if plane is not None:
        at = plane[c.i]
    else:
        at = val(L.get("at", [0.5, 0.5]), lc) if "_track" not in L else L["_track"][min(c.i, len(L["_track"]) - 1)]
    if L["type"] == "path" and "at" not in L:
        at = strokes.centre(strokes.geometry(L, lc)) / [c.W, c.H]
    x0 = int(round(at[0] * c.W + dx - spr.width / 2.0))
    y0 = int(round(at[1] * c.H + dy - spr.height / 2.0))
    return spr, x0, y0, opacity, False


def _visible_box(placement):
    spr, x0, y0, opacity, _ = placement
    bounds = spr.getchannel("A").point(lambda a: 255 if a * opacity >= 13 else 0).getbbox()
    return (x0 + bounds[0], y0 + bounds[1], x0 + bounds[2], y0 + bounds[3]) if bounds else None


def animated_text_bounds(L, c):
    placed = _placement(L, c)
    return _visible_box(placed) if placed else None


def _shadow(image, settings, c):
    x, y = [round(a * c.W) for a in settings.get("offset", [0.008, 0.012])]
    radius = settings.get("blur", 0.008) * c.W
    p = math.ceil(3 * radius)
    left, top = max(0, -x) + p, max(0, -y) + p
    size = (image.width + abs(x) + 2 * p, image.height + abs(y) + 2 * p)
    alpha = Image.new("L", size)
    alpha.paste(image.getchannel("A"), (left + x, top + y))
    alpha = alpha.filter(ImageFilter.GaussianBlur(radius)).point(lambda v: round(v * settings.get("opacity", 0.65)))
    shadow = Image.new("RGBA", size, _rgba(settings.get("color", "#000000")))
    shadow.putalpha(alpha)
    shadow.alpha_composite(image, (left, top))
    return shadow, left, top


def draw(L, x, c, bounds=None, state=None, subject=None):
    """Composite one layer and optionally record its unclipped glyph bounds."""
    placed = _placement(L, c)
    if placed is None:
        return x
    spr, x0, y0, opacity, full = placed
    start, end = L.get("start", 0), L.get("end", c.n)
    lc = c.local(c.i - start, end - start)
    if L.get("fx"):
        spr, pad = layerfx.sprite(spr, L["fx"], lc, {} if state is None else state)
        x0, y0 = x0 - pad, y0 - pad
    mask = layerfx.masks(L.get("mask"))
    wipe = layerfx.exit_mask(L, lc, x0, y0, spr.width, spr.height)
    if wipe:
        mask = [*mask, wipe]
    if bounds is not None and not mask:
        bounds(_visible_box((spr, x0, y0, opacity, full)))
    if full and not (mask or L.get("fx")):
        a = np.asarray(spr, np.float32) / 255.0
        al = a[..., 3:4] * opacity
        return x * (1 - al) + a[..., :3] * al
    if L.get("shadow"):
        spr, dx, dy = _shadow(spr, L["shadow"], c)
        x0, y0 = x0 - dx, y0 - dy
    return composite_region(spr, x0, y0, x, c, opacity, L.get("blend", "normal"), mask, subject, lc)


def composite_region(spr, x0, y0, x, c, opacity=1.0, blend="normal", mask=None, subject=None, lc=None):
    sx0, sy0 = max(0, -x0), max(0, -y0)
    sx1, sy1 = min(spr.width, c.W - x0), min(spr.height, c.H - y0)
    if sx1 <= sx0 or sy1 <= sy0:
        return x
    a = np.asarray(spr.crop((sx0, sy0, sx1, sy1)), np.float32) / 255.0
    al = a[..., 3:4] * opacity
    reg = x[y0 + sy0:y0 + sy1, x0 + sx0:x0 + sx1]
    if mask:
        coverage = layerfx.alpha(mask, lc or c, (x0 + sx0, y0 + sy0, sx1 - sx0, sy1 - sy0), subject)
        al *= coverage[..., None]
    if blend == "add":
        reg[:] = np.clip(reg + a[..., :3] * al, 0, 1)
    elif blend == "screen":
        reg[:] = 1 - (1 - reg) * (1 - a[..., :3] * al)
    else:
        reg[:] = reg * (1 - al) + a[..., :3] * al
    return x


layer("counter","from","to","ease","over","format","prefix","suffix","font","size","fit","color","roll","shadow")(typecraft.counter)
layer("handwrite","text","font","size","width","color","trim","jitter","boil","seed")(typecraft.handwrite)

layer("group","layers","stagger")(nested.group)


@layer("clone","source","in_s","moving","offset","pivot","flip","treat","matte")
def _clone(L,c):
    return None,c
