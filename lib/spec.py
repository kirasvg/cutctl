"""Load, normalise and check an edit.json before any frame is rendered."""
import json
import os

from . import adjust, grading, tempo_profile, captions, emoji, footage, fx, layerfx, layers, matte, media, recipes, sdr_transform
from .ease import Ctx, EASE
# The validators live in themed modules; they are re-exported here so `spec.<name>` keeps working.
from .spec_common import _sample_values, HERE, INTERPOLATIONS, SHOT, TOP, _check_footage, _check_subject, _number, _values
from .spec_layers import (_check_within, _check_group, _check_layer_fx, _check_mask, _check_mosh, _check_new_layer, _check_panel,
                          _check_stylize, _check_track, _check_typecraft, _check_text_stroke)
from .spec_shots import _check_clone, _check_reveal, _check_wave3_shot, _warn_cut_edge
from .spec_audio import check_audio
from .spec_catalog import catalog


def load(path, document=None, expand_captions=True):
    import copy
    from . import entities, nested
    if document is None:
        with open(path) as f:
            E = json.load(f)
    else:
        E = copy.deepcopy(document)
    base = os.path.dirname(os.path.abspath(path))
    from . import picture_tracks
    if "_picture_tracks" in E:
        raise ValueError("_picture_tracks is reserved for the compiled track plan")
    if E.get("schema") == picture_tracks.SCHEMA:
        from pathlib import Path
        E, report = picture_tracks.compile_edit(E, Path(base))
        E["_picture_tracks"] = {"profile": picture_tracks.SCHEMA, "spans": report["spans"]}

    def absolute(p):
        return p if os.path.isabs(p) else os.path.normpath(os.path.join(base, os.path.expanduser(p)))

    E["_edit_dir"]=base
    E.setdefault("canvas", {})
    for k, v in (("width", 1080), ("height", 1920), ("fps", 25)):
        E["canvas"].setdefault(k, v)
    E.setdefault("seed", 1)
    E["sources"] = {k: absolute(os.path.expanduser(v)) for k, v in E.get("sources", {}).items()}
    if "tempo_map" in E:
        tempo_profile.prepare(E)
    beat = E["canvas"]["fps"] * 60.0 / E["bpm"] if E.get("bpm") else None
    E["_beat"] = beat
    named = E.get("adjust")
    for k, s in enumerate(E.get("shots", [])):
        s.setdefault("name", "shot %d" % (k + 1))
        if isinstance(s.get("frames"), list):
            s["_source_frames"] = s["frames"]
            s["frames"] = len(s["frames"])
        if "frames" not in s and "beats" in s and beat:
            s["frames"] = int(round(s["beats"] * beat))
        if s.get("chroma_key"):
            s.setdefault("cutout", True)     # a keyed person stands over the shot's background
        authored = {id(L) for L in nested.descendants(s.get("layers", []))}
        try:
            recipes.expand(s, E["canvas"]["fps"], beat)
        except recipes.RecipeError as exc:
            raise recipes.RecipeError("shot %d %r: %s" % (k + 1, s["name"], exc)) from exc
        if s.get("id"):
            for j, L in enumerate(nested.descendants(s.get("layers", []))):
                if id(L) not in authored and "id" not in L:
                    L["id"] = entities.derived(s["id"], "recipe/%d" % j)
        if isinstance(s.get("matte"), dict) and isinstance(s["matte"].get("file"), str):
            s["matte"]["file"] = absolute(s["matte"]["file"])
        for L in s.get("layers", []):
            if L.get("type") in ("image", "video") and "file" in L:
                L["file"] = absolute(L["file"])
            for mask in layerfx.masks(L.get("mask")):
                if isinstance(mask, dict) and isinstance(mask.get("file"), str) and mask.get("shape") == "image":
                    mask["file"] = absolute(mask["file"])
            for effect in L["fx"] if isinstance(L.get("fx"), list) else []:
                if isinstance(effect, dict) and effect.get("type") == "lut" and isinstance(effect.get("file"), str):
                    effect["file"] = absolute(effect["file"])
    if named:
        adjust.expand(E)
    A = E.setdefault("audio", {})
    if A.get("music", {}).get("file"):
        A["music"]["file"] = absolute(A["music"]["file"])
    music_edit = (A.get("music") or {}).get("edit")
    if isinstance(music_edit, dict) and isinstance(music_edit.get("map"), str):
        music_edit["map"] = absolute(music_edit["map"])
    for e in A.get("sfx", []):
        if "file" in e:
            e["file"] = absolute(e["file"])
    E["_caption_notes"] = []
    C = E.get("captions")
    before_captions = {id(L) for s in E.get("shots", []) for L in nested.descendants(s.get("layers", []))}
    if expand_captions and isinstance(C, dict) and not set(C) - captions.KEYS and C.get("style", "pop") in captions.STYLES:
        E["_caption_notes"] = captions.expand(E, base)
    for s in E.get("shots", []):
        if s.get("id"):
            for j, L in enumerate(nested.descendants(s.get("layers", []))):
                if id(L) not in before_captions and "id" not in L:
                    L["id"] = entities.derived(s["id"], "captions/%d" % j)
    def resolve_files(node):
        if isinstance(node,dict):
            for key,value in node.items():
                if key=="file" and isinstance(value,str):
                    node[key]=absolute(value)
                else:
                    resolve_files(value)
        elif isinstance(node,list):
            for value in node:
                resolve_files(value)
    resolve_files(E)
    from . import planar_track
    planar_track.prepare(E, nested.descendants)
    return E


def profile_for(E):
    """The profile dict an edit uses ({} if it can't be read)."""
    from .policy import resolve
    return _with_platform(resolve(E)[1], E)


def _with_platform(prof, E):
    """A top-level "platform" (tiktok, reels, shorts, any, or a feed shape) sets the safe zones."""
    if E.get("platform"):
        from . import platforms
        try:
            prof = dict(prof, safe_zones=platforms.zones(E["platform"]))
        except ValueError:
            pass
    return prof


def check(E):
    """Return (errors, warnings, timeline). Errors stop a render; warnings are craft notes."""
    errors, warns, rows = [], [], []
    err, warn = errors.append, warns.append
    if "tempo_map" in E:
        tempo_profile.check(E, err)
    C = E.get("captions")
    if C is not None:
        if not isinstance(C, dict):
            err("captions must be an object")
        else:
            for k in set(C) - captions.KEYS:
                err("captions: unknown key '%s'; allowed: %s" % (k, sorted(captions.KEYS)))
            if C.get("style", "pop") not in captions.STYLES:
                err("captions: style must be one of %s" % ", ".join(captions.STYLES))
            for note in E.get("_caption_notes", []):
                if "phrase(s)" not in note:
                    warn(note)
            if not any(L.get("type") == "caption" for s in E.get("shots", []) for L in s.get("layers", [])):
                warn("captions: no shot got captions. Captions go on shots that keep their audio at speed 1 "
                     "(keep_audio), or list shot names in captions.shots.")
    for k in set(E) - TOP - ({"_beat", "_caption_notes", "_edit_dir", "_picture_tracks", "_dialogue"} | ({"_tempo"} if "tempo_map" in E else set())):
        err("unknown top-level key '%s'; allowed: %s" % (k, sorted(TOP)))
    adjust.check(E, err)
    W, H, fps = E["canvas"]["width"], E["canvas"]["height"], E["canvas"]["fps"]
    beat = E["_beat"]
    if W % 2 or H % 2:
        err("canvas width and height must be even")
    if not E.get("profile") and "target_lufs" not in (E.get("audio") or {}) and W >= H:
        warn("No profile: this edit uses the neutral profile, which masters at -14 LUFS. Renders before "
             "2026-11-19 mastered every edit at -11 LUFS. Set \"profile\" or audio.target_lufs to choose the level.")
    if beat and abs(beat - round(beat)) > 1e-6:
        warn("At %g fps, %g BPM is %.3f frames per beat. Pick a tempo with a whole number of frames "
             "per beat (e.g. %g BPM) so cuts can land exactly."
             % (fps, E["bpm"], beat, fps * 60.0 / round(beat)))
    if not E.get("shots"):
        err("no shots")
    # Audio-only media is valid in the source pool, including after its final
    # audio clip is removed. Picture shots/panels still require video streams.
    def picture_sources(node):
        if isinstance(node, dict):
            return ({node['source']} if isinstance(node.get('source'), str) else set()).union(*(picture_sources(v) for v in node.values()))
        if isinstance(node, list):
            return set().union(*(picture_sources(v) for v in node))
        return set()
    picture = picture_sources(E.get('shots', []))
    probes = {}
    for k, p in E["sources"].items():
        if footage.is_sequence(p):
            try:
                footage.sequence_bounds(p)
            except ValueError as exc:
                err("source %r: %s" % (k, exc))
            continue
        if not os.path.exists(p):
            err("source '%s' not found: %s" % (k, p))
        else:
            probes[k] = media.probe(p)
            if not probes[k]["video"] and not (k not in picture and probes[k].get('audio')):
                err("source '%s' has no video stream" % k)

    if "tempo_map" in E:
        tempo_profile.handles(E, probes, err)

    from . import policy
    try:
        prof = policy.resolve(E)[1]
    except ValueError as exc:
        prof = {}
        err(str(exc))
    if E.get("platform"):
        from . import platforms
        if E["platform"] not in platforms.names():
            err("unknown platform '%s'; choose from %s" % (E["platform"], platforms.names()))
    prof = _with_platform(prof, E)
    safe = prof.get("safe_zones")

    g, names, prev_sig = 0, set(), None
    for idx, s in enumerate(E.get("shots", [])):
        w = "shot %d '%s'" % (idx + 1, s["name"])
        for k in set(s) - SHOT - {"_recipe", "_source_frames"}:
            err("%s: unknown key '%s'; allowed: %s" % (w, k, sorted(SHOT)))
        if s["name"] in names:
            err("%s: duplicate shot name" % w)
        names.add(s["name"])
        n = s.get("frames")
        if not isinstance(n, int) or n <= 0:
            err("%s: needs 'frames' (whole number > 0)%s" % (w, " or 'beats' with a top-level bpm" if not beat else ""))
            n = s["frames"] = 1
        speed = s.get("speed", 1.0)
        selection = _check_footage(s, n, fps, g, beat, w, err)
        interpolation = s.get("interpolation", "nearest")
        if interpolation not in INTERPOLATIONS:
            err("%s: interpolation must be nearest, blend or flow" % w)
        elif interpolation == "blend" and ("source" not in s or s.get("hold") or s.get("reverse")
                                           or "_source_frames" in s or not _number(speed, 0, strict=True)
                                           or speed >= 1):
            err("%s: blend interpolation needs a video source, constant speed below 1, and no hold or frame selection" % w)
        _check_wave3_shot(s,E,Ctx(0,n,g,fps,beat,W,H,E["seed"]),w,err,warn)
        if s.get("transition") is not None:
            from . import transitions
            T = s["transition"]
            if not isinstance(T, dict):
                err("%s: transition must be an object like {\"type\": \"dissolve\", \"frames\": 8}" % w)
            else:
                _check_reveal(T, s, E["shots"][idx-1] if idx else {}, Ctx(0,n,g,fps,beat,W,H,E["seed"]), w, err)
                why = transitions.check_type(T)
                if why:
                    err("%s: %s" % (w, why))
                for k in set(T) - transitions.KEYS:
                    err("%s: transition has unknown key '%s'; allowed: %s" % (w, k, sorted(transitions.KEYS)))
                if idx == 0:
                    err("%s: the first shot has nothing to transition from" % w)
                if T.get("ease") and T["ease"] not in EASE:
                    err("%s: unknown transition ease '%s'" % (w, T["ease"]))
                if T.get("type", "").startswith("gl:") and not transitions.gl_available():
                    warn("%s: no GPU (pip install --user moderngl); %s will render as a dissolve" % (w, T["type"]))
        if "source" in s:
            if s["source"] not in E["sources"]:
                err("%s: source '%s' is not in sources" % (w, s["source"]))
            elif not footage.is_photo(E["sources"][s["source"]]) and s["source"] in probes and probes[s["source"]]["video"]:
                span = (max(selection) + 1) / fps if selection else (n * speed / fps if _number(speed, 0) else 0)
                need = (s.get("in_s", 0.0) if _number(s.get("in_s", 0.0), 0) else 0) + (0 if s.get("hold") else span)
                dur = probes[s["source"]]["duration"]
                if need > dur + 0.05:
                    warn("%s: needs source up to %.2f s but the clip ends at %.2f s; the last frame will freeze."
                         % (w, need, dur))
            if _number(speed, 0) and speed < 1.0 and not s.get("hold") and interpolation == "nearest" and footage.repeats(E["sources"].get(s["source"]), speed, fps):
                warn("%s: this slow motion repeats frames; interpolation 'flow' draws the frames in between ('blend' leaves double images)." % w)
            if s.get("keep_audio") and (speed != 1.0 or s.get("reverse") or "_source_frames" in s):
                warn("%s: keep_audio is ignored for retimed shots. Place original sound with audio.clips." % w)
        elif "background" not in s:
            err("%s: needs a 'source' or a 'background'" % w)
        if "source" not in s and (s.get("reverse") or "_source_frames" in s or "speed" in s):
            err("%s: retiming needs a source" % w)
        pack = s.get("matte")
        if pack is not None:
            if not isinstance(pack, dict) or set(pack) - {"file", "start", "cleanup", "source_aligned", "steady"}:
                err("%s: matte expects file, start, cleanup, steady and source_aligned" % w)
            else:
                if "source_aligned" in pack and (type(pack["source_aligned"]) is not bool or
                        (pack["source_aligned"] and (not pack.get("file") or not s.get("source") or
                         (footage.is_photo(E["sources"].get(s["source"], "")) and
                          not footage.is_sequence(E["sources"].get(s["source"], "")))))):
                    err("%s: source-aligned mattes need a mask sequence and a video or image-sequence source" % w)
                for k in ("cleanup", "steady"):
                    if k in pack and type(pack[k]) is not bool:
                        err("%s: matte.%s must be true or false" % (w, k))
                if "file" in pack:
                    try:
                        if type(pack.get("start", 1)) is not int or not isinstance(pack["file"], str):
                            raise TypeError
                        need = [pack.get("start", 1)]
                        if pack.get("source_aligned") and not footage.is_sequence(E["sources"].get(s.get("source"), "")):
                            need = footage.aligned_numbers("", pack, s, fps, g, beat, None, E["seed"])
                            need = [min(need), max(need)]
                        for number in need:
                            if not os.path.isfile(pack["file"] % number):
                                err("%s: matte sequence missing frame %s" % (w, pack["file"] % number))
                                break
                    except (TypeError, ValueError):
                        err("%s: matte.file needs a sequence pattern such as mask/%%04d.png" % w)
        if "subject" in s:
            sub = s["subject"]
            if not isinstance(sub, dict) or set(sub) - matte.SUBJECT_KEYS:
                err("%s: subject takes %s" % (w, sorted(matte.SUBJECT_KEYS)))
            elif not (s.get("cutout") or s.get("matte") or any(
                    L.get("behind_subject") or L.get("type") in matte.TREATMENTS for L in s.get("layers", []))):
                err("%s: subject moves the matted person: use it with cutout, a matte, a sticker/outline "
                    "or a behind_subject layer" % w)
            else:
                _values(sub, w, err)
                _warn_cut_edge(sub, Ctx(0, n, g, fps, beat, W, H, E["seed"]), w + " subject", warn)
        if "cutout" in s and type(s["cutout"]) is not bool and not matte.any_subject(s):
            err('%s: cutout must be true, false or {"subject":"any"}' % w)
        if matte.any_subject(s) and not (s.get('matte') or {}).get('file'):
            if n>300 or (W//2)*(H//2)>2_073_600:err('%s: generated foreground profile requires <=300 frames and <=2,073,600 mask-input pixels; supply masks or split/reduce' % w)
        if s.get("cutout"):
            if _check_subject(s, w, err) and n > 2 and not s.get("hold"):
                warn('%s: cutout edges can flicker, since each frame is cut out alone; "matte": {"steady": true} steadies them.' % w)
        for key in ("audio_lead_s", "audio_tail_s"):
            if key in s:
                if not _number(s[key], 0):
                    err("%s: %s must be finite nonnegative seconds" % (w, key))
                if (not s.get("keep_audio") or s.get("speed", 1) != 1 or not s.get("source")
                        or s.get("hold") or s.get("reverse") or "_source_frames" in s):
                    err("%s: %s needs original audio at speed 1 with keep_audio" % (w, key))
                elif s.get("source") not in probes or not probes[s["source"]].get("audio"):
                    err("%s: %s needs a source with audio" % (w, key))
        for stage in ("fx", "post"):
            for effect_index, e in enumerate(s.get(stage, [])):
                t = e.get("type")
                if t not in fx.FX:
                    err("%s: unknown effect '%s'; choose from %s" % (w, t, sorted(fx.FX)))
                    continue
                bad = set(e) - fx.PARAMS[t] - fx.COMMON
                if bad:
                    err("%s: effect '%s' has unknown key(s) %s; allowed: %s"
                        % (w, t, sorted(bad), sorted(fx.PARAMS[t] | fx.COMMON - {"type"})))
                for key in ("from_frame", "to_frame"):
                    if key in e and type(e[key]) is not int:
                        err("%s: effect '%s' %s must be a whole number of frames" % (w, t, key))
                grading.check(e,w,err)
                if e.get("within"):
                    _check_within(e, stage, s, Ctx(0, n, g, fps, beat, W, H, E["seed"]), w, err, warn)
                if t == sdr_transform.EFFECT:
                    sdr_transform.check_shot(e, s, stage, effect_index, E["sources"], w, err)
                _check_stylize(e, Ctx(0,n,g,fps,beat,W,H,E["seed"]), w, err)
                _check_mosh(e,Ctx(0,n,g,fps,beat,W,H,E["seed"]),w,err)
                _values({k:v for k,v in e.items() if k not in {"mask","map","qualifier","within"} and not (t == "hue_curves" and k != "width")}, "%s effect '%s'" % (w, t), err)
        for L in s.get("layers", []):
            t = L.get("type")
            if t not in layers.DRAW:
                err("%s: unknown layer '%s'; choose from %s" % (w, t, sorted(layers.DRAW)))
                continue
            bad = set(L) - layers.PARAMS[t] - layers.COMMON - {"_plane_positions"}
            if bad:
                err("%s: layer '%s' has unknown key(s) %s; allowed: %s"
                    % (w, t, sorted(bad), sorted(layers.PARAMS[t] | layers.COMMON - {"type"})))
            lc = Ctx(0, n, g, fps, beat, W, H, E["seed"])
            _check_mask(L, s, lc, w, err, warn)
            _check_layer_fx(L, w, err)
            _check_new_layer(L, lc, w, err)
            _check_typecraft(L,s,lc,w,err)
            if t=="group":
                _check_group(L,s,E,lc,w,err,warn)
                continue
            if L.get("color") == "auto":
                L = dict(L, color="#ffffff")  # resolved at render time from the picture behind it
            if L.get("behind_subject") or t in matte.TREATMENTS:
                _check_subject(s, w, err)
            if t in matte.TREATMENTS:
                if set(L) & {"at", "prefer", "scale", "rotate", "in", "out", "blend", "behind_subject"}:
                    err("%s: %s follows the source matte; use width and opacity to animate it" % (w, t))
                _values({k: v for k, v in L.items() if k not in {"mask", "fx"}}, w + " " + t, err)
                continue
            if t=="clone":
                _check_clone(L,s,E,lc,w,err)
                _warn_cut_edge(L, lc, w + " clone", warn)
                continue
            if t == "panel":
                _check_wave3_shot(L,E,lc,w,err,warn)
                _check_panel(L, E["sources"], n, fps, g, beat, w, err)
                continue
            at = L.get("at")
            if isinstance(at,dict) and "track" in at:
                _check_track(at,s,lc,w,err)
                L=dict(L,at=[.5,.5],_auto=True)
                at=L["at"]
            if at == "auto" or isinstance(at, dict) and "follow" in at:
                from .look import JOINTS, PLACEMENT_PREFERENCES
                prefer = L.get("prefer")
                if at == "auto" and prefer is not None:
                    if isinstance(prefer, str):
                        valid = prefer in PLACEMENT_PREFERENCES
                    else:
                        valid = isinstance(prefer, list) and len(prefer) == 2 and all(
                            type(v) in (int, float) and 0 <= v <= 1 for v in prefer)
                    if not valid:
                        err('%s: prefer must be "top", "center", "bottom", or [x, y] within [0, 1]' % w)
                if isinstance(at, dict):
                    if at["follow"] not in JOINTS:
                        err("%s: follow joint '%s' unknown; choose from %s" % (w, at["follow"], sorted(JOINTS)))
                    bad_ = set(at) - {"follow", "offset", "smooth", "fallback"}
                    if bad_:
                        err("%s: 'at' follow has unknown key(s) %s; allowed: fallback, follow, offset, smooth"
                            % (w, sorted(bad_)))
                if "source" not in s and isinstance(at, dict):
                    err("%s: follow needs footage with a person in it" % w)
                L = dict(L, at=[0.5, 0.5], _auto=True)
            elif L.get("prefer") is not None:
                warn("%s: 'prefer' only applies with \"at\": \"auto\"" % w)
            if "shadow" in L:
                sh = L["shadow"]
                offset = sh.get("offset", [0.008, 0.012]) if isinstance(sh, dict) else None
                if (not isinstance(sh, dict) or set(sh) - {"color", "offset", "blur", "opacity"}
                        or not _number(sh.get("blur", 0.008), 0) or sh.get("blur", 0.008) > 0.1
                        or not _number(sh.get("opacity", 0.65), 0) or sh.get("opacity", 0.65) > 1
                        or not isinstance(offset, list) or len(offset) != 2
                        or not all(_number(v, -1) and v <= 1 for v in offset)):
                    err("%s: text shadow needs color, blur (0 to 0.1), opacity (0 to 1) and a numeric [x, y] offset" % w)
            _values({k: v for k, v in L.items() if k not in {"shadow", "mask", "fx", "arrow", "path", "emphasis", "_auto", "_plane_positions"}}, "%s layer '%s'" % (w, t), err)
            for a in ("in", "out"):
                allowed = layers.OUT_ANIMS if a == "out" else layers.ANIMS
                if L.get(a) and (not isinstance(L[a], dict) or L[a].get("type") not in allowed):
                    err("%s: layer '%s' %s animation '%s' unknown; choose from %s"
                        % (w, t, a, L[a], sorted(allowed)))
            label = repr((L.get("text") or " ".join(L.get("words", [])) or t)[:24])
            if t in ("text", "kinetic_text"):
                if not layers.font_path(L.get("font", "impact")):
                    err("%s: font '%s' not found; built-in names: %s, or give a path to a .ttf/.otf"
                        % (w, L.get("font"), sorted(layers.FONTS)))
                    continue
                if not (L.get("text") or L.get("words")):
                    err("%s: text layer needs 'text' or 'words'" % w)
                    continue
            if t == "kinetic_text":
                if not isinstance(L.get("text"), str) or not L["text"].strip() or not L["text"].isascii() or any(not ch.isprintable() for ch in L["text"]):
                    err("%s: kinetic_text needs one printable ASCII line; use text for other scripts" % w)
                    continue
                if (type(L.get("stagger", 2)) is not int or L.get("stagger", 2) < 0
                        or type(L.get("settle", 8)) is not int or L.get("settle", 8) < 1):
                    err("%s: kinetic_text needs stagger >= 0 and settle >= 1, in whole frames" % w)
                    continue
            if t == "type3d":
                from . import type3d
                try:
                    angles = [v for k, d in (("yaw", -22), ("pitch", 8)) for v in _sample_values(L.get(k, d), Ctx(0, n, g, fps, beat, W, H, E["seed"]))]
                    depths = _sample_values(L.get("depth", .22), Ctx(0, n, g, fps, beat, W, H, E["seed"]))
                    fine = all(_number(v, -80) and v <= 80 for v in angles) and all(_number(v, 0) and v <= 1.5 for v in depths)
                except (TypeError, ValueError, KeyError, ArithmeticError):
                    fine = False
                if not isinstance(L.get("text"), str) or not L["text"].strip() or "\n" in L["text"] or not layers.font_path(L.get("font", "impact")):
                    err("%s: type3d needs one line of text and a known font" % w)
                    continue
                if L.get("material", "flat") not in type3d.MATERIALS or not fine:
                    err("%s: type3d takes material %s, yaw and pitch within 80 degrees, and depth 0 to 1.5 (of the letter height)"
                        % (w, "/".join(type3d.MATERIALS)))
                    continue
            if t == "mesh3d" and L.get("shape", "gem") not in ("gem", "cube", "torus"):
                err("%s: mesh3d shape must be gem, cube, or torus" % w)
                continue
            txt_ = L.get("text") or " ".join(L.get("words", []) or [])
            if t == "text" and emoji.contains(txt_):
                if not emoji.available():
                    err("%s: colour emoji needs macOS Apple Color Emoji" % w)
                    continue
                warn("%s: colour emoji uses the macOS system font" % w)
            if t in ("text", "kinetic_text", "caption") and (layers.font_path(L.get("font", "impact")) or "").startswith("/System/Library/Fonts/"):
                warn("%s: font %s is Mac-specific; use a bundled font for portability." % (w, L.get("font", "impact")))
            if any("\u0900" <= ch <= "\u0DFF" for ch in txt_):
                from PIL import features as _feat
                if not _feat.check("raqm"):
                    err("%s: Indic text needs complex shaping; run through ./studio (it finds Homebrew's FriBiDi) "
                        "or brew install fribidi" % w)
                fp = (layers.font_path(L.get("font", "impact")) or "").lower()
                if not any(k in fp for k in ("devanagari", "kohinoor", "sangam", "mukta", "noto", "hind", "tiro")):
                    warn("%s: %r is Indic text but font '%s' probably has no such letters; use \"devanagari\" or "
                         "\"devanagari_serif\"" % (w, txt_[:20], L.get("font", "impact")))
            if t == "image" and not os.path.exists(L.get("file", "")):
                err("%s: image not found: %s" % (w, L.get("file")))
                continue
            if t == "video":
                if not layers._first_file(L.get("file", "")):
                    err("%s: overlay video not found: %s" % (w, L.get("file")))
                    continue
                try:
                    layers.video_size(L["file"])
                except SystemExit:
                    err("%s: overlay video can't be read: %s" % (w, L["file"]))
                    continue
            if t == "caption":
                chunks = L.get("chunks")
                if not isinstance(chunks, list) or any(
                        not isinstance(chunk, dict) or type(chunk.get("start")) is not int or
                        type(chunk.get("end")) is not int or not 0 <= chunk["start"] < chunk["end"] or
                        not isinstance(chunk.get("words"), list) or any(
                            not isinstance(word, dict) or not isinstance(word.get("w"), str) or
                            type(word.get("s")) is not int or type(word.get("e")) is not int
                            for word in chunk.get("words", []))
                        for chunk in chunks):
                    err("%s: caption chunks need start, end and word entries with w, s and e" % w)
                    continue
            if t == "rect" and "size" not in L:
                err("%s: rect needs 'size' [width, height]" % w)
                continue
            if not _check_text_stroke(L,"%s layer %s" % (w,label),err):continue
            try:
                b = layers.bounds(L, W, H)
            except Exception as ex:  # a bad parameter value; report it rather than crash
                err("%s: layer %s could not be laid out: %s" % (w, label, ex))
                continue
            if t in ("text", "kinetic_text"):
                start, end = L.get("start", 0), L.get("end", n)
                entrance, exit_anim = L.get("in") or {}, L.get("out") or {}
                enter = entrance.get("frames", 12 if entrance.get("type") == "type" else 5) if entrance else 0
                if t == "kinetic_text":
                    enter = max(enter, (len(L["text"]) - 1) * L.get("stagger", 2) + L.get("settle", 8))
                exit_frames = exit_anim.get("frames", 4) if exit_anim else 0
                if all(type(v) in (int, float) for v in (start, end, enter, exit_frames)):
                    if enter and min(end, n) - max(0, start) - enter - exit_frames <= 0:
                        warn("%s: %s has no settled reading time; shorten the animation or hold the text longer."
                             % (w, label))
            # Decorative type (read: false) may bleed off the frame on purpose, like a scrolling pattern.
            bleed = L.get("read") is False
            if t in ("text", "kinetic_text") and not L.get("_auto") and not bleed and all(type(v) is int for v in (start, end, enter)):
                # Spring motion can overshoot after its nominal duration. Check the whole active window for it.
                stop = min(end, n) if entrance.get("type") == "spring" or isinstance(L.get("scale"), dict) else min(end, n, start + int(enter) + 1)
                try:
                    for frame in range(max(0, start), stop):
                        bb = layers.animated_text_bounds(L, Ctx(frame, n, g + frame, fps, beat, W, H, E["seed"]))
                        if bb and (bb[0] < 0 or bb[1] < 0 or bb[2] > W or bb[3] > H):
                            warn("%s: %s runs off the frame during entrance at frame %d (box %s px)."
                                 % (w, label, frame, bb))
                            break
                except (ValueError, TypeError, ArithmeticError, KeyError) as ex:
                    err("%s: could not measure %s in motion: %s" % (w, label, ex))
            if b and t in ("text", "kinetic_text", "image") and not L.get("_auto") and not bleed:
                if b[0] < -0.01 or b[1] < -0.01 or b[2] > 1.01 or b[3] > 1.01:
                    warn("%s: %s runs off the frame (box x %.2f-%.2f, y %.2f-%.2f)." % (w, label, b[0], b[2], b[1], b[3]))
                elif safe and t in ("text", "kinetic_text") and not L.get("behind_subject") and (
                        b[1] < safe.get("top", 0) or b[3] > 1 - safe.get("bottom", 0)
                        or b[0] < safe.get("left", 0) or b[2] > 1 - safe.get("right", 0)):
                    warn("%s: text %s sits in a platform safe zone (box x %.2f-%.2f, y %.2f-%.2f; keep inside "
                         "x %.2f-%.2f, y %.2f-%.2f)."
                         % (w, label, b[0], b[2], b[1], b[3], safe.get("left", 0), 1 - safe.get("right", 0),
                            safe.get("top", 0), 1 - safe.get("bottom", 0)))
        if beat and abs(beat - round(beat)) < 1e-6:
            half = beat / 2.0
            if abs(g / half - round(g / half)) > 1e-6:
                warn("%s: starts on frame %d, which is off the half-beat grid (every %g frames)." % (w, g, half))
        sig = (tuple(e.get("type") for e in s.get("fx", []) + s.get("post", [])),
               tuple(L.get("type") for L in s.get("layers", [])), s.get("_recipe"))
        wave3_moves=(s.get("interpolation")=="flow",(s.get("transition") or {}).get("type") if (s.get("transition") or {}).get("type") in {"morph","mosh"} else None,bool(s.get("stabilize")))
        sig=(*sig,wave3_moves)
        if prof.get("taste", {}).get("repeated_treatment") and sig == prev_sig and (sig[0] or sig[1]):
            warn("%s: same effects and layers as the previous shot. Give each shot its own idea." % w)
        prev_sig = sig
        limit = prof.get("max_shot_s")
        inner = any(e.get("from_frame") for e in s.get("fx", []) + s.get("post", [])) \
            or any(L.get("start") for L in s.get("layers", []))
        if limit and n / float(fps) > limit and not inner:
            warn("%s: %.1f s with nothing new starting inside it (profile limit %.1f s)." % (w, n / float(fps), limit))
        rows.append({"index": idx + 1, "name": s["name"], "start_frame": g, "frames": n,
                     "start_s": round(g / float(fps), 3), "beats": round(n / beat, 2) if beat else None})
        g += n

    from . import entities
    errors += entities.errors(E)
    check_audio(E, fps, beat, g, names, probes, err, warn)
    from . import chain, craft
    ce, cw = chain.plan_check(E)
    errors += ce
    warns += cw
    if prof.get("taste", {}).get("craft"):
        warns += craft.check(E)
    return errors, warns, rows
