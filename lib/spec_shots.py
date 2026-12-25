"""Validation of shot-level moves: map transitions, motion/plate shots, clones and subject cut edges."""
import math
import os

from . import footage
from .ease import val
from .spec_common import _check_subject, _number, _sample_values, _values
from .spec_layers import _check_layer_fx, _check_mosh


def _check_reveal(T, shot, previous, c, where, err):
    if T.get("type") not in {"luma","ink","burn","subject"}:
        return
    mp=T.get("map","a")
    valid=isinstance(mp,str) and mp in ("a","b")
    if isinstance(mp,dict) and len(mp) in (1,2):
        valid=(set(mp)<={"noise","seed"} and "noise" in mp or set(mp) in ({"radial"},{"linear"},{"file"}))
        if "file" in mp:
            valid=valid and isinstance(mp["file"],str) and os.path.isfile(mp["file"])
        _values({k:v for k,v in mp.items() if k!="file"},where,err)
        if "radial" in mp:
            try:
                valid=valid and all(isinstance(v,list) and len(v)==2 and all(_number(x,-math.inf) for x in v) for v in _sample_values(mp["radial"],c))
            except (TypeError,ValueError,KeyError):
                valid=False
    if not valid:
        err("%s: transition map must be a, b, radial [x,y], linear angle, noise with seed, or an existing file" % where)
    if "invert" in T and type(T["invert"]) is not bool:
        err("%s: transition invert must be true or false" % where)
    edge=T.get("edge",{})
    if not isinstance(edge,dict) or set(edge)-{"color","width","glow"}:
        err("%s: transition edge takes color, width and glow" % where)
    else:
        _values(edge,where,err)
    _values({k:T[k] for k in ("at","seed","softness","grow") if k in T},where,err)
    if T.get("type")=="subject":
        if T.get("from","a") not in ("a","b"):
            err("%s: subject transition from must be a or b" % where)
        selected=shot if T.get("from","a")=="b" else previous
        _check_subject(selected,where,err)
    try:
        fields={k:T[k] for k in ("softness","grow") if k in T}
        fields.update({k:v for k,v in edge.items() if k in ("width","glow")} if isinstance(edge,dict) else {})
        for key,value in fields.items():
            if not all(_number(v,0) and (key!="grow" or v>0) for v in _sample_values(value,c)):
                raise ValueError(key)
    except (TypeError,ValueError,KeyError,ArithmeticError) as exc:
        err("%s: invalid transition geometry (%s)" % (where,exc))


def _check_wave3_shot(s,E,c,where,err,warn):
    if 'motion_exposure' in s:
        from . import motion_exposure
        try:
            motion_exposure.validate(s,c.W,c.H,c.fps)
            path=E['sources'].get(s.get('source'),'')
            if not path or footage.is_photo(path) or footage.is_sequence(path):raise ValueError('motion_exposure requires a video source')
        except ValueError as exc:err('%s: %s'%(where,exc))
        warn('%s: motion_exposure is an experimental global-translation shutter; local motion, occlusions and small cuts may pass its heuristic guards; inspect the result'%where)
    interpolation=s.get("interpolation","nearest")
    if 'flow_backend' in s:
        if s['flow_backend'] not in ('ffmpeg','vt') or interpolation!='flow':err('%s: flow_backend requires interpolation:flow and ffmpeg|vt' % where)
        elif s['flow_backend']=='vt':
            from . import vt_flow
            try:vt_flow.validate(s,c.W,c.H,c.fps)
            except ValueError as exc:err('%s: %s'%(where,exc))
    if interpolation=="blend" and s.get("type")=="panel":
        speed=s.get("speed",1)
        if not _number(speed,0,strict=True) or speed>=1 or s.get('hold') or s.get('reverse') or '_source_frames' in s:err("%s: panel blend needs constant forward speed below 1" % where)
    if s.get('_recipe')=='parallax' and footage.is_photo(E['sources'].get(s.get('source'),'')) and not footage.is_sequence(E['sources'].get(s.get('source'),'')):
        err("%s: parallax requires video/sequence footage and an observed plate; single-photo fill is out of scope" % where)
    if interpolation=="flow":
        source=E["sources"].get(s.get("source"),"")
        if not s.get("source") or footage.is_photo(source) or footage.is_sequence(source) or s.get("hold") or s.get("reverse") or "_source_frames" in s or "step" in s:
            err("%s: flow requires progressive video and forward speed; hold, reverse, exact frames, sequences and step use nearest/blend" % where)
        try:
            if not all(_number(v,0,strict=True) and v<=1 for v in _sample_values(s.get("speed",1),c)):raise ValueError
        except (ValueError,TypeError,KeyError,ArithmeticError):err("%s: flow speed must stay within (0,1]" % where)
        warn("%s: flow requires progressive footage; occlusions and fast limbs may warp; review the rendered motion" % where)
    if "repair" in s:
        from . import conform
        conform.validate(s["repair"],where,err)
        path=E['sources'].get(s.get('source'),'')
        if not path or footage.is_photo(path) or footage.is_sequence(path):err("%s: repair needs a video source" % where)
        if s.get('flow_backend')=='vt' or 'motion_exposure' in s:err("%s: repair does not run with flow_backend vt or motion_exposure" % where)
    if "chroma_key" in s:
        from . import keyer
        problem=keyer.problem(s["chroma_key"])
        if problem:err("%s: %s" % (where,problem))
        elif s["chroma_key"]:
            if not s.get("source"):err("%s: chroma_key needs a shot source" % where)
            if "matte" in s or isinstance(s.get("cutout"),dict):err("%s: chroma_key makes its own matte: take out matte and the cutout subject setting" % where)
            if s.get("cutout") is False:err("%s: chroma_key puts the person over the shot's background, so cutout can't be false" % where)
            if any(L.get("type")=="clone" for L in s.get("layers",[]) if isinstance(L,dict)):err("%s: clone layers need a person matte, not chroma_key" % where)
            region=isinstance(s["chroma_key"],dict) and s["chroma_key"].get("region")
            if region:
                from .spec_layers import _check_mask
                _check_mask({"type":"effect","mask":region},s,c,where+" chroma_key region",err,warn)
            if not s.get("background"):warn("%s: chroma_key has no background, so the screen becomes black" % where)
    if "follow" in s:
        from . import follow
        follow.validate(s["follow"],where,err)
        path=E['sources'].get(s.get('source'),'')
        if not path or footage.is_photo(path) or footage.is_sequence(path):err("%s: follow needs a video source" % where)
        if 'focus' in s:err("%s: use focus or follow, not both" % where)
        if s.get('flow_backend')=='vt' or 'motion_exposure' in s:err("%s: follow does not run with flow_backend vt or motion_exposure" % where)
        if (s.get('repair') or {}).get('straighten') or (s.get('repair') or {}).get('crop_bars'):warn("%s: follow keys refer to the picture after repair; check the framing" % where)
    if "stabilize" in s:
        t=s["stabilize"]
        if not s.get("source") or not isinstance(t,dict) or set(t)-{"smooth","crop","rotation"} or type(t.get("rotation",False)) is not bool or t.get("crop","auto") not in ("auto","none"):
            err("%s: stabilize needs a source, smooth 3–301 whole frames, crop auto/none and rotation true/false" % where)
        else:
            _values({'smooth':t.get('smooth',15)},where,err)
            try:
                if not all(_number(v,3) and v<=301 for v in _sample_values(t.get('smooth',15),c)) or not isinstance(t.get('smooth',15),dict) and type(t.get('smooth',15)) is not int:raise ValueError
            except (ValueError,KeyError,TypeError,ArithmeticError):err("%s: stabilize smooth must stay within 3–301 whole frames" % where)
    bg=s.get("background",{})
    if bg.get("source"):
        if bg["source"] not in E['sources']:err("%s: unknown background source" % where)
        focus=bg.get('focus',[.5,.5])
        if not isinstance(focus,list) or len(focus)!=2 or not all(_number(v,0) and v<=1 for v in focus):err("%s: background focus must be [x,y] within [0,1]" % where)
        if not _number(bg.get('in_s',0),0):err("%s: background in_s must be nonnegative seconds" % where)
        if set(bg)-{"source","focus","transform","in_s","fx"}:err("%s: source background takes source, focus, transform, fx and in_s" % where)
        _check_layer_fx(dict(type="panel",fx=bg.get("fx",[])),where+" background",err)
        transform=bg.get("transform",{})
        if not isinstance(transform,dict) or set(transform)-{"zoom","rotate","x","y"}:err("%s: invalid background transform keys" % where)
        elif transform:
            _values(transform,where,err)
            try:
                for key,value in transform.items():
                    if not all(_number(v,0,strict=True) if key=='zoom' else _number(v,-math.inf) for v in _sample_values(value,c)):raise ValueError(key)
            except (TypeError,KeyError,ValueError,ArithmeticError) as exc:err("%s: invalid background transform (%s)" % (where,exc))
    T=s.get("transition") or {}
    if isinstance(T,dict) and T.get("type") in {"morph","mosh"}:
        if type(T.get("frames",6)) is not int or not 1<=T.get("frames",6)<=48:err("%s: morph/mosh frames must be 1–48" % where)
        if T["type"]=="morph":warn("%s: morph needs near-matching framing; review face/hand warping and render-check offset" % where)
        else:
            _check_mosh(dict(type="datamosh",block=T.get("block",.04)),c,where,err)
            warn("%s: mosh is high-contrast motion; run the export flashing check" % where)


def _warn_cut_edge(pose, c, where, warn):
    """A person is usually cut off by the bottom of the frame. Shrinking or lifting them about a
    pivot above that edge brings the cut into view as a straight line across the legs."""
    try:
        scales = [val(pose.get("scale"), c.local(i, c.n), 1.0) for i in range(0, max(1, c.n), max(1, c.n // 6))]
        offsets = [val(pose.get("offset"), c.local(i, c.n), [0, 0]) for i in range(0, max(1, c.n), max(1, c.n // 6))]
        pivot = val(pose.get("pivot"), c, [0.5, 0.5])
    except (TypeError, ValueError, KeyError):
        return
    if (min(scales) < 0.98 and pivot[1] < 0.97) or min(o[1] for o in offsets) < -0.01:
        warn("%s: shrinking or raising the person shows the frame edge that cuts them off "
             "(usually the bottom) as a straight line. Pivot at the bottom (pivot [x, 1]) and "
             "don't lift them, unless the whole body is in frame." % where)


def _check_clone(L,s,E,c,where,err):
    source=L.get("source",s.get("source"))
    if source not in E['sources']:err("%s: clone needs a valid shot/source" % where)
    if not s.get('cutout'):err("%s: clone belongs behind the main person; use cutout with a background" % where)
    if type(L.get('moving',False)) is not bool or type(L.get('treat',False)) is not bool:err("%s: clone moving/treat must be true or false" % where)
    if not _number(L.get('in_s',0),0):err("%s: clone in_s must be nonnegative seconds" % where)
    if L.get('flip') is not None and L['flip'] not in footage.FLIPS:err("%s: clone flip must be horizontal, vertical or both" % where)
    _values({k:L[k] for k in ('offset','pivot','scale','rotate','opacity') if k in L},where,err)
    start,end=L.get('start',0),L.get('end',c.n)
    if type(start) is not int or type(end) is not int or not 0<=start<end<=c.n:err("%s: clone start/end must lie within the shot" % where)
    if L.get('mask') or L.get('in') or L.get('out') or L.get('at') or L.get('blend'):
        err("%s: clone placement uses offset/scale/rotate/opacity, not at, masks, blend or sprite entrances" % where)
    pack=L.get('matte')
    if pack is not None:
        if not isinstance(pack,dict) or set(pack)-{'file','start','source_aligned','cleanup'} or not isinstance(pack.get('file'),str):err("%s: clone matte needs file, optional start/source_aligned/cleanup" % where)
        else:
            if type(pack.get('start',1)) is not int or pack.get('start',1)<0 or any(k in pack and type(pack[k]) is not bool for k in ('cleanup','source_aligned')):err("%s: clone matte start is a nonnegative integer; cleanup/source_aligned are booleans" % where)
            try:
                first=pack.get('start',1)+round(L.get('in_s',0)*c.fps) if pack.get('source_aligned') else pack.get('start',1)
                if not os.path.isfile(pack['file']%first):err("%s: first clone matte file is missing" % where)
            except (TypeError,ValueError):err("%s: clone matte.file needs a numbered PNG pattern" % where)
