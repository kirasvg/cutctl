"""Validation of layers, layer effects, masks, panels, typography and groups."""
import math
import os
import re

from . import grading, fx, layerfx, layers, matte, reactive, strokes
from .sdr_transform import EFFECT as SDR_EFFECT
from .ease import Ctx, EASE
from .spec_common import _check_footage, _check_subject, _number, _sample_values, _values


def _check_text_stroke(L,where,err):
    if L.get('type') in ('text','caption') and 'stroke' in L and not _number(L['stroke'],0):
        err("%s: stroke is a width (finite nonnegative fraction of font size); put the colour in stroke_color" % where)
        return False
    return True


def _check_panel(L, sources, n, fps, g, beat, where, err):
    where += " panel"
    if L.get("source") not in sources:
        err("%s: unknown source %r" % (where, L.get("source")))
    box = L.get("box")
    if (not isinstance(box, list) or len(box) != 4 or not all(_number(v, 0) for v in box)
            or box[2] <= 0 or box[3] <= 0 or box[0] + box[2] > 1.000001 or box[1] + box[3] > 1.000001):
        err("%s: box must be [x, y, width, height] inside the canvas" % where)
    if set(L) & {"at", "prefer", "in", "blend"}:
        err("%s: use box (plus offset, scale, rotate) for positioning and opacity for fades" % where)
    if L.get("out") and (not isinstance(L["out"], dict) or L["out"].get("type") not in layers.OUT_ANIMS):
        err("%s: invalid panel exit" % where)
    from .layers import FRAME_KEYS
    frame = L.get("frame")
    if frame is not None and (not isinstance(frame, dict) or set(frame) - FRAME_KEYS):
        err("%s: frame takes %s" % (where, sorted(FRAME_KEYS)))
    elif frame:
        if frame.get("font") and not layers.font_path(frame["font"]):
            err("%s: unknown frame font %r" % (where, frame["font"]))
        _values({k: frame[k] for k in ("width", "bottom", "size") if k in frame}, where, err)
    shadow = L.get("shadow")
    if shadow is not None and (not isinstance(shadow, dict) or set(shadow) - {"color", "blur", "opacity", "offset"}):
        err("%s: shadow takes color, blur, opacity and offset" % where)
    _values({k: L[k] for k in ("scale", "rotate", "offset", "scroll") if k in L}, where, err)
    start, end = L.get("start", 0), L.get("end", n)
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= n:
        err("%s: require whole frame numbers with 0 <= start < end <= shot length" % where)
    else:
        _check_footage(L, end - start, fps, g + start, beat, where, err)
    if "repair" in L:
        from . import conform, footage
        conform.validate(L["repair"], where, err)
        path = sources.get(L.get("source"), "")
        if not path or footage.is_photo(path) or footage.is_sequence(path):
            err("%s: repair needs a video source" % where)
    _values({"opacity": L.get("opacity")}, where, err)


def _check_layer_fx(L, where, err):
    effects = L.get("fx", [])
    if not isinstance(effects, list):
        err("%s: layer fx must be an array" % where)
        return
    allowed = fx.FX if L["type"] in {"panel","clone"} else layerfx.EFFECTS
    for p in effects:
        kind = p.get("type") if isinstance(p, dict) else None
        if not isinstance(kind, str) or kind == SDR_EFFECT or kind not in allowed or set(p) - fx.PARAMS[kind] - fx.COMMON:
            err("%s: invalid layer effect %r; available: %s" % (where, kind, ", ".join(sorted(allowed))))
            continue
        first, end = p.get("from_frame", 0), p.get("to_frame")
        if type(first) is not int or first < 0 or (end is not None and (type(end) is not int or end <= first)):
            err("%s: layer effect needs nonnegative from_frame and a later to_frame" % where)
        if p.get("within"):
            err("%s: `within` works in a shot's fx and post; here, use the layer's own mask" % where)
        if kind == "lut" and not os.path.isfile(p.get("file", "")):
            err("%s: layer LUT file is missing" % where)
        grading.check(p,where,err)
        _check_stylize(p, None, where, err)
        _check_mosh(p,Ctx(0,25,0,25,None,1080,1920,1),where,err)
        _values({k:v for k,v in p.items() if k not in {"mask","map","qualifier"} and not (kind == "hue_curves" and k != "width")}, where, err)


def _check_mosh(p,c,where,err):
    if p.get("type")=="redact":
        problem=fx.check_redact(p,c)
        if problem:err("%s: %s" % (where,problem))
        return
    if p.get("type")!="datamosh":return
    if p.get("mode","bloom")!="bloom":err("%s: datamosh mode must be bloom" % where)
    try:
        for key,default,lo,hi in (("block",.04,.001,.5),("amount",1,0,1)):
            if not all(_number(v,lo) and v<=hi for v in _sample_values(p.get(key,default),c)):raise ValueError(key)
    except (ValueError,KeyError,TypeError,ArithmeticError) as exc:err("%s: invalid datamosh %s" % (where,exc))


def _check_within(e, stage, shot, c, where, err, warn):
    """An effect limited to a shape. Shapes are timed in shot frames, like the tracker's rows."""
    where = "%s: effect '%s' within" % (where, e["type"])
    if e["type"] == SDR_EFFECT:
        err("%s: a colour-space conversion must cover the whole frame" % where)
        return
    if stage != "post" and any(isinstance(m, dict) and m.get("shape") == "subject" for m in layerfx.masks(e["within"])):
        err('%s: {"shape": "subject"} works in the shot\'s "post" list, not in "%s": move this effect there' % (where, stage))
        return
    if any(isinstance(m, dict) and "track" in m for m in layerfx.masks(e["within"])):
        err('%s: use "rows" from `cutctl follow --shot`, not track' % where)
        return
    _check_mask({"type": "effect", "mask": e["within"]}, shot, c, where, err, warn)


def _check_mask(L, shot, c, where, err, warn):
    if "mask" not in L:
        return
    masks = layerfx.masks(L["mask"])
    if not masks or not all(isinstance(m, dict) for m in masks):
        err("%s: mask needs a shape or a nonempty list of shapes" % where)
        return
    for m in masks:
        shape = m.get("shape") if isinstance(m, dict) else None
        if not isinstance(shape, str) or shape not in layerfx.MASK_KEYS:
            err("%s: mask shape must be rect, ellipse, circle, text, subject or image" % where)
            continue
        if set(m) - layerfx.MASK_KEYS[shape] - {"shape", "feather", "invert"}:
            err("%s: unknown %s mask keys" % (where, shape))
        if "invert" in m and type(m["invert"]) is not bool:
            err("%s: mask invert must be true or false" % where)
        if "track" in m:
            _check_track(m,shot,c,where,err,mask=True)
        if shape == "subject":
            _check_subject(shot, where, err)
        if shape == "image" and (not isinstance(m.get("file"), str) or not os.path.isfile(m["file"])):
            err("%s: mask image file is missing" % where)
        if shape == "text" and (not isinstance(m.get("text"), str) or not m["text"].strip()
                or not isinstance(m.get("font", "impact"), str) or not layers.font_path(m.get("font", "impact"))):
            err("%s: text mask needs text and a known font" % where)
        fields = {k: m[k] for k in ("box", "at", "radius", "feather", "fit", "size") if k in m}
        _values(fields, where, err)
        rows = m.get("rows")
        if rows is not None:
            if (not isinstance(rows, list) or not 1 <= len(rows) <= 3000 or not all(
                    isinstance(r, list) and len(r) == 5 and all(_number(v, -math.inf) for v in r) and min(r[3:]) >= 0 for r in rows)
                    or any(b[0] <= a[0] for a, b in zip(rows, rows[1:]))):
                err("%s: mask rows are [shot frame, x, y, width, height] in frame order" % where)
            elif "box" in m:
                err("%s: a mask takes box or rows, not both" % where)
            continue
        if (shape in ("rect", "ellipse") and "box" not in fields) or (shape == "circle" and "radius" not in fields):
            err("%s: rect and ellipse masks need box, circle masks need radius" % where)
        try:
            for key, value in fields.items():
                for item in _sample_values(value, c):
                    if key in ("box", "at"):
                        length = 4 if key == "box" else 2
                        if not isinstance(item, list) or len(item) != length or not all(_number(v, -math.inf) for v in item):
                            raise ValueError(key)
                        if key == "box" and min(item[2:]) < 0:
                            raise ValueError("box width and height")
                    elif not _number(item, 0) or (key in {"fit", "size"} and item <= 0):
                        raise ValueError(key)
        except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
            err("%s: invalid mask geometry (%s)" % (where, exc))
    if (L["type"] == "text" and L.get("read", True) and not isinstance(L.get("at"), dict)
            and L.get("at") != "auto" and not any(isinstance(m, dict) and m.get("shape") == "subject" for m in masks)
            and not list(reactive.values(L))):
        from .legibility import coverage
        small = Ctx(0, c.n, c.g, c.fps, c.beat, 180, max(1, round(180*c.H/c.W)), c.seed)
        try:
            shares = []
            for i in sorted({0, c.n//4, c.n//2, c.n*3//4, c.n-1}):
                frame = small.local(i, small.n)
                base = coverage(dict(L, mask=None), frame, small.H, small.W).sum()
                if base > 1:
                    shares.append(coverage(L, frame, small.H, small.W).sum()/base)
            if shares and max(shares) < .42:
                warn("%s: text mask covers most of %r at every sampled frame" % (where, L.get("text", "")))
        except (ValueError, TypeError, KeyError, AttributeError, OSError, ArithmeticError):
            pass  # Existing field validation reports invalid text and masks.


def _check_track(t,shot,c,where,err,mask=False):
    fields={"track","frame","size","offset","smooth"}
    if mask:fields|={"shape","at","radius","feather","invert"}
    pair=lambda p:isinstance(p,list) and len(p)==2 and all(_number(v,-math.inf) for v in p)
    if (set(t)-fields or not pair(t.get("track")) or not all(0<=v<=1 for v in t.get("track",[]))
            or type(t.get("frame",0)) is not int or not 0<=t.get("frame",0)<c.n
            or not _number(t.get("size",.08),0,strict=True) or t.get("size",.08)>1
            or not pair(t.get("offset",[0,0])) or type(t.get("smooth",3)) is not int or t.get("smooth",3)<1):
        err("%s: tracking needs track [x,y] within the image, frame within the shot, size (0,1], offset pair and positive whole smooth" % where)
    if not shot.get("source"):err("%s: object tracking needs a shot source" % where)


def _check_new_layer(L, c, where, err):
    kind = L["type"]
    if L.get("anchor") is not None and L["anchor"] not in ("center", "left", "right", "top", "bottom"):
        err("%s: rect anchor must be center, left, right, top or bottom" % where)
    out = L.get("out")
    if isinstance(out, dict) and out.get("type") in {"slide", "shrink", "drop", "wipe"}:
        if out.get("direction", "right") not in ("right", "left", "up", "down"):
            err("%s: wipe direction must be left, right, up or down" % where)
        try:
            if not all(_number(v, 0, strict=True) for v in _sample_values(out.get("frames", 4), c)):
                raise ValueError
            if not all(isinstance(pair, list) and len(pair) == 2 and all(_number(v, -math.inf) for v in pair)
                       for pair in _sample_values(out.get("to", [0, .25]), c)):
                raise ValueError
        except (TypeError, KeyError, ValueError, ArithmeticError):
            err("%s: exit needs positive frames and a valid [x, y] offset" % where)
    if kind not in {"path", "scribble", "rect"}:
        return
    if kind == "scribble" and (not isinstance(L.get("shape", "circle"), str) or L.get("shape", "circle") not in strokes.SHAPES):
        err("%s: unknown scribble shape; use %s" % (where, ", ".join(sorted(strokes.SHAPES))))
    if kind == "path" and L.get("cap", "round") not in ("round", "butt"):
        err("%s: path cap must be round or butt" % where)
    for key in ("smooth", "closed"):
        if key in L and type(L[key]) is not bool:
            err("%s: %s must be true or false" % (where, key))
    arrow = L.get("arrow")
    if arrow is not None and (not isinstance(arrow, dict) or set(arrow) - {"size"}):
        err("%s: path arrow takes a size" % where)
    try:
        pair = lambda v, low: isinstance(v, list) and len(v) == 2 and all(_number(x, low) for x in v)
        if kind == "path":
            for p in _sample_values(L.get("points"), c):
                if not isinstance(p, list) or len(p) < 2 or not all(pair(q, -math.inf) for q in p):
                    raise ValueError("points")
        for key in ("size", "dash"):
            if key in L and not all(pair(v, 0) for v in _sample_values(L[key], c)):
                raise ValueError(key)
        for key in ("radius", "width", "trim", "trim_start", "boil", "jitter", "loops", "draw", "seed"):
            if key in L and not all(_number(v, 0) for v in _sample_values(L[key], c)):
                raise ValueError(key)
        if isinstance(arrow, dict) and "size" in arrow and not all(_number(v, 0) for v in _sample_values(arrow["size"], c)):
            raise ValueError("arrow size")
    except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
        err("%s: invalid %s geometry (%s)" % (where, kind, exc))


def _check_stylize(p, c, where, err):
    from . import stylize
    kind=p.get("type")
    if kind not in stylize.FUNCTIONS:
        return
    c=c or Ctx(0,25,0,25,None,1080,1920,1)
    def colors(v, lo, hi):
        return isinstance(v,list) and lo<=len(v)<=hi and all(
            isinstance(k,str) and len(k) in (7,9) and k.startswith("#") and
            all(ch in "0123456789abcdefABCDEF" for ch in k[1:]) for k in v)
    if kind=="duotone" and not colors(p.get("stops",["#000000","#ffffff"]),2,5):
        err("%s: duotone needs 2–5 hexadecimal colour stops" % where)
    if kind=="halftone" and (p.get("shape","dot") not in ("dot","line","square") or
            p.get("mode","mono") not in ("mono","cmyk") or not colors(p.get("colors",["#000000","#ffffff"]),2,2)):
        err("%s: halftone needs dot/line/square, mono/cmyk and two colours" % where)
    if kind=="posterize" and p.get("mode","rgb") not in ("rgb","luma"):
        err("%s: posterize mode must be rgb or luma" % where)
    if kind in ("pixel_sort","slit_scan") and p.get("direction","vertical" if kind=="slit_scan" else "horizontal") not in ("horizontal","vertical"):
        err("%s: direction must be horizontal or vertical" % where)
    if kind=="slit_scan" and "map" in p:
        mp=p["map"]
        if not (mp in ("vertical","horizontal") if isinstance(mp,str) else
                isinstance(mp,dict) and set(mp)=={"file"} and os.path.isfile(mp.get("file",""))):
            err("%s: slit_scan map must be vertical, horizontal or an existing grayscale file" % where)
    if kind=="pixel_sort" and p.get("mask"):
        _check_mask(dict(type="pixel_sort",mask=p["mask"]), {},c,where,err,lambda _:None)
        if any(m.get("shape")=="subject" for m in layerfx.masks(p["mask"]) if isinstance(m,dict)):
            err("%s: pixel_sort mask uses canvas shapes or an image; a subject mask belongs on a layer" % where)
    bounds={"levels":(2,16),"segments":(2,16),"depth":(0,48),"size":(0,2),
            "cell":(.0001,2),"width":(0,1),"zoom":(.001,100),"ink":(0,8),"amount":(0,1)}
    if kind=="sketch":bounds["threshold"]=(0,1)
    try:
        for key,(lo,hi) in bounds.items():
            if key in p:
                for value in _sample_values(p[key],c):
                    if not _number(value,lo) or value>hi:
                        raise ValueError("%s must stay between %s and %s" % (key,lo,hi))
        if kind=="pixel_sort":
            for v in _sample_values(p.get("threshold",[.1,.9]),c):
                if not isinstance(v,list) or len(v)!=2 or not all(_number(q,0) and q<=1 for q in v) or v[0]>v[1]:
                    raise ValueError("pixel_sort threshold must be [lo, hi] within [0, 1]")
    except (ValueError,KeyError,TypeError,ArithmeticError) as exc:
        err("%s: %s" % (where,exc))


def _check_typecraft(L,shot,c,where,err):
    kind=L["type"]
    if kind=="handwrite":
        if L.get("font","script") not in ("script","sans","serif"):
            err("%s: handwrite font must be script, sans or serif (bundled Hershey strokes)" % where)
        if not isinstance(L.get("text"),str) or not L["text"] or any(not 32<=ord(ch)<=126 for ch in L.get("text","")):
            err("%s: handwrite needs printable ASCII text" % where)
        try:
            for key,default,low,high in (("size",.08,.0001,1),("width",.003,0,1),("trim",1,0,1),("jitter",0,0,.2),("boil",2,1,10000)):
                if not all(_number(v,low) and v<=high for v in _sample_values(L.get(key,default),c)):raise ValueError(key)
        except (KeyError,TypeError,ValueError,ArithmeticError) as exc:err("%s: invalid handwriting geometry (%s)" % (where,exc))
    if kind=="counter":
        try:
            for key in ("from","to"):
                if not all(_number(v,-math.inf) for v in _sample_values(L.get(key,0),c)):raise ValueError(key)
            if not all(_number(v,0,strict=True) for v in _sample_values(L.get("over",20),c)) or L.get("ease","linear") not in EASE:raise ValueError("over or ease")
            if not isinstance(L.get("format","{:,.0f}"),str) or not re.fullmatch(r"\{(?::[,_]?(?:\.[0-6])?[dfeg%])?\}",L.get("format","{:,.0f}")):raise ValueError("format: use {}, {:,.0f}, {:.2f} or another numeric format with precision 0–6; use prefix/suffix separately")
            for v in [*list(_sample_values(L.get("from",0),c)),*list(_sample_values(L.get("to",100),c))]:
                if len(L.get("format","{:,.0f}").format(v))>100:raise ValueError("format length")
            if not layers.font_path(L.get("font","impact")):raise ValueError("font")
        except (TypeError,KeyError,ValueError,OverflowError) as exc:err("%s: invalid counter (%s)" % (where,exc))
    cfg=L.get("in") or {}
    if cfg.get("type")=="scramble":
        if kind!="text" or type(cfg.get("frames",12)) is not int or cfg.get("frames",12)<1 or not isinstance(cfg.get("charset","upper"),str) or not cfg.get("charset","upper") or type(cfg.get("seed",0)) is not int:
            err("%s: scramble is a text entrance with positive whole frames, a charset and an integer seed" % where)
    if "path" in L:
        p=L["path"]
        if kind!="text" or not isinstance(p,dict) or set(p)-{"points","smooth","offset"}:
            err("%s: text path takes points, smooth and offset" % where)
        else:
            _check_new_layer(dict(p,type="path"),c,where,err)
            _values({"offset":p.get("offset",0)},where,err)
            if L.get("words") or cfg.get("type") in {"scramble","type"}:err("%s: curved text uses a fixed text line; animate path.offset to reveal it" % where)
    if "emphasis" in L:
        e=L["emphasis"]
        if kind!="caption" or not isinstance(e,dict) or set(e)-{"scale","color"}:
            err("%s: caption emphasis takes scale (0,3] and color" % where)
        else:
            try:
                if not all(_number(v,0,strict=True) and v<=3 for v in _sample_values(e.get("scale",1.4),c)):raise ValueError
            except (TypeError,ValueError,KeyError,ArithmeticError):err("%s: caption emphasis scale must stay within (0,3]" % where)


def _check_group(L,shot,E,c,where,err,warn,depth=1):
    from .spec_shots import _check_wave3_shot  # late: spec_shots imports this module
    if depth>4:
        err("%s: groups may nest at most four levels on this memory budget" % where);return
    children=L.get("layers")
    if not isinstance(children,list) or not children:
        err("%s: group needs a nonempty layers array" % where);return
    if type(L.get("stagger",0)) is not int or L.get("stagger",0)<0:
        err("%s: group stagger must be a nonnegative whole frame count" % where)
    if isinstance(L.get("at"),dict) and "track" in L["at"]:_check_track(L["at"],shot,c,where,err)
    _values({k:v for k,v in L.items() if k in {"at","scale","rotate","opacity"} and not (k=="at" and isinstance(v,dict) and "track" in v)},where,err)
    for i,child in enumerate(children):
        w="%s group child %d" % (where,i+1)
        if not isinstance(child,dict) or child.get("type") not in layers.DRAW:
            err("%s: choose a registered layer type" % w);continue
        t=child["type"]
        if type(child.get("start",0)) is not int or type(child.get("end",c.n)) is not int or not 0<=child.get("start",0)<child.get("end",c.n)<=c.n:
            err("%s: child start/end must be whole frames within the group" % w)
        for name,allowed in (("in",layers.ANIMS),("out",layers.OUT_ANIMS)):
            if child.get(name) is not None and (not isinstance(child[name],dict) or child[name].get("type") not in allowed):err("%s: unknown %s animation" % (w,name))
        if t in {"image","video"} and not layers._first_file(child.get("file","")):err("%s: media file is missing" % w)
        if child.get("at")=="auto" or isinstance(child.get("at"),dict) and "follow" in child["at"]:
            err("%s: auto/person-follow placement belongs on the parent group; nested children can use point tracking" % w)
        if "at" in child and not (isinstance(child["at"],dict) and "track" in child["at"]):
            _values({"at":child["at"]},w,err)
        bad=set(child)-layers.COMMON-layers.PARAMS[t]
        if bad:err("%s: unknown %s keys %s" % (w,t,sorted(bad)))
        if t=="clone":err("%s: clones belong at shot level, behind the main subject" % w)
        if t in matte.TREATMENTS or child.get("behind_subject"):
            err("%s: subject compositing belongs on the group or shot, not a nested child" % w)
        if not _check_text_stroke(child,w,err):continue
        _check_mask(child,shot,c,w,err,warn);_check_layer_fx(child,w,err);_check_new_layer(child,c,w,err);_check_typecraft(child,shot,c,w,err)
        if isinstance(child.get("at"),dict) and "track" in child["at"]:_check_track(child["at"],shot,c,w,err)
        if t=="group":_check_group(child,shot,E,c,w,err,warn,depth+1)
        elif t=="panel":
            _check_wave3_shot(child,E,c,w,err,warn)
            _check_panel(child,E["sources"],c.n,c.fps,c.g,c.beat,w,err)
        else:
            _values({k:v for k,v in child.items() if k not in {"mask","fx","shadow","path","emphasis","at"}},w,err)
            if t in {"text","counter","caption","kinetic_text"} and not layers.font_path(child.get("font","impact")):err("%s: unknown font" % w)
            if t in {"text","kinetic_text"} and not child.get("text") and not child.get("words"):err("%s: text is required" % w)
