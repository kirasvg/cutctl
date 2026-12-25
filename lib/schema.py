"""JSON Schema for edit.json, generated from the live registries (so it never drifts)."""
import json
from . import adjust, huecurves, keyer
from . import grading, tempo_profile, qualifier, curves, busfx, captions, chain, footage, fx, layerfx, layers, picture_tracks, platforms, recipes, sdr_transform, sound, spec, strokes, transitions
from .ease import EASE, VALUE_KEYS


REPAIR = {"type": "object", "additionalProperties": False, "minProperties": 1, "description":
          "fixes to the source: deinterlace, black bars, a tilted horizon, noise, flicker, lens bowing",
          "properties": {"deinterlace": {"type": "boolean"},
                         "crop_bars": {"oneOf": [{"const": "auto"}, {"type": "array", "minItems": 4, "maxItems": 4,
                                                                     "items": {"type": "number", "minimum": 0, "maximum": 1}}]},
                         "straighten": {"type": "number", "minimum": -15, "maximum": 15},
                         "denoise": {"type": "number", "exclusiveMinimum": 0, "maximum": 1},
                         "deflicker": {"type": "boolean"}, "lens": {"type": "number", "minimum": -.5, "maximum": .5}}}


def share(document, min_bytes=400):
    """Define each large repeated subtree once under $defs and point to it with $ref.

    Meaning is unchanged: a $ref to an identical copy validates exactly as the copy did.
    Sub-schemas with their own $id are left whole, because a "#/..." reference inside them
    resolves against that $id and not against this document. Names come from the content,
    so the output is stable from run to run.
    """
    import hashlib
    defs = document.setdefault("$defs", {})
    while True:
        counts, found = {}, {}
        def walk(node, top=False):
            if isinstance(node, dict):
                if not top and "$id" in node:
                    return
                if not top and not set(node) <= {"$ref", "description"}:
                    key = json.dumps(node, sort_keys=True)
                    if len(key) >= min_bytes:
                        counts[key] = counts.get(key, 0) + 1
                        found[key] = node
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)
        walk(document, top=True)
        repeated = [k for k, n in counts.items() if n > 1]
        if not repeated:
            return document
        key = max(repeated, key=lambda k: ((counts[k] - 1) * len(k), k))
        name = "shared_" + hashlib.sha1(key.encode()).hexdigest()[:10]
        ref = {"$ref": "#/$defs/" + name}
        def replace(node, top=False):
            if isinstance(node, dict):
                if not top and "$id" in node:
                    return
                for k, value in node.items():
                    if isinstance(value, (dict, list)):
                        if isinstance(value, dict) and json.dumps(value, sort_keys=True) == key:
                            node[k] = dict(ref)
                        else:
                            replace(value)
            elif isinstance(node, list):
                for i, value in enumerate(node):
                    if isinstance(value, dict) and json.dumps(value, sort_keys=True) == key:
                        node[i] = dict(ref)
                    else:
                        replace(value)
        defs[name] = json.loads(key)
        replace(document, top=True)
        defs[name] = json.loads(key)  # the definition itself must stay the full body


def build(shared=True):
    """The edit.json schema. shared=False keeps every repeated block inline, for code that
    walks the structure rather than validating against it."""
    return share(_build()) if shared else _build()


def _build():
    num_or_anim = {"oneOf": [
        {"type": "number"},
        {"type": "array", "items": {"$ref": "#/$defs/value"}},
        {"type": "object", "additionalProperties": False,
         "properties": {k: {} for k in sorted(VALUE_KEYS-{'curve'})},
         "description": "{from,to,ease,over,delay} | {base,pulse,decay,every} | {base,hit,decay} | "
                        "{spring:{from,to,stiffness,damping,mass,delay}} | {path:[[x,y],...],ease,over} | "
                        "{audio,feature,base,gain,smooth,decay} | {base,wiggle,freq,octaves,seed}"},curves.schema()]}
    effect_variants = []
    for name, params in sorted(fx.PARAMS.items()):
        props = {"type": {"const": name}, "id": {"type":"string","pattern":"^[A-Za-z][A-Za-z0-9_.:-]{0,127}$"}}
        props.update({p: {"$ref": "#/$defs/value"} for p in sorted(params)})
        props.update({"from_frame": {"type": "integer"}, "to_frame": {"type": "integer"}})
        if name == "lut":
            props["file"] = {"type": "string"}
        for key in ("stops","colors"):
            if key in params:props[key]={"type":"array","items":{"type":"string"}}
        for key in ("direction","mode","shape"):
            if key in params:props[key]={"type":"string"}
        for key in ("mask","map"):
            if key in params:props[key]={}
        if name == "hue_curves":
            point = {"type": "array", "items": {"type": "array", "minItems": 2, "maxItems": 2}, "minItems": 1, "maxItems": 24}
            props.update({k: point for k in huecurves.KEYS if k != "width"}, width={"type": "number", "minimum": 5, "maximum": 120})
        if name == "redact":
            props["mode"] = {"enum": list(fx.REDACT_MODES)}
            props["track"] = {"type": "array", "minItems": 1, "items": {"type": "array", "minItems": 5, "maxItems": 5, "items": {"type": "number"}}}
            props["color"] = {"type": "string"}
        if name == "grade_lgg":
            props["domain"]={"const":grading.DOMAIN}
            for field in grading.SPECS:props[field]=grading.parameter_schema(field)
        if name == "grade_curves":
            props["domain"]={"const":grading.DOMAIN}
            for field in grading.CURVE_CHANNELS:props[field]=grading.tone_schema()
        if name == "grade_hsl":
            props["domain"]={"const":grading.DOMAIN};props["qualifier"]=qualifier.schema();props["mode"]={"enum":["grade","matte"]}
            for field in grading.SPECS:props[field]=grading.parameter_schema(field)
        required = ["type","domain","qualifier"] if name=="grade_hsl" else ["type","domain"] if name in ("grade_lgg","grade_curves") else ["type"]
        if name == sdr_transform.EFFECT:
            props.update(sdr_transform.effect_properties())
            props.pop("from_frame")
            props.pop("to_frame")
            required += ["source_space", "working_space", "output_space", "gamut"]
        effect_variants.append({"type": "object", "required": required, "additionalProperties": False,
                                "properties": props})
    identity = {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_.:-]{0,127}$"}
    value = {"$ref": "#/$defs/value"}
    rows = {"type": "array", "minItems": 1, "description": "[shot frame, x, y, width, height] per row; `studio follow --shot` writes them",
            "items": {"type": "array", "minItems": 5, "maxItems": 5, "items": {"type": "number"}}}
    mask_variants = []
    for kind, keys in sorted(layerfx.MASK_KEYS.items()):
        props = {k: ({"type": "string"} if k in {"file", "text", "font"} else value) for k in sorted(keys)}
        props.update(shape={"const": kind}, feather=value, invert={"type": "boolean"})
        if "rows" in props:
            props["rows"] = rows
        extra = {"circle": ["radius"], "text": ["text"], "image": ["file"]}.get(kind, [])
        mask_variants.append({"type": "object", "properties": props, "required": ["shape", *extra],
                              "additionalProperties": False})
    mask = {"oneOf": mask_variants}
    # One definition, reached by every effect: apply it only inside a shape.
    for variant in effect_variants:
        if variant["properties"]["type"]["const"] != sdr_transform.EFFECT:
            variant["properties"]["within"] = {"$ref": "#/$defs/within"}
    from . import planar_track
    layer_variants = []
    common = {k: {} for k in sorted(layers.COMMON)}
    common.update({"id": identity, "type": {}, "start": {"type": "integer"}, "end": {"type": "integer"},
                   "at": {"oneOf": [{"$ref": "#/$defs/value"}, {"const": "auto"},
                                    {"type": "object", "required": ["follow"], "properties": {"follow": {"type": "string"}}}, {"type":"object","required":["track"],"properties":{k:{} for k in ("track","frame","size","offset","smooth")}}]},
                   "behind_subject": {"type": "boolean"}, "blend": {"enum": ["normal", "add", "screen"]},
                   "in": {"type": "object", "properties": {"type": {"enum": sorted(layers.ANIMS)}}},
                   "out": {"type": "object", "properties": {"type": {"enum": sorted(layers.OUT_ANIMS)},
                            "frames": value, "to": value, "direction": {"enum": ["left", "right", "up", "down"]}}},
                   "fx": {"type": "array", "items": {"oneOf": [v for v in effect_variants
                                 if v["properties"]["type"]["const"] in layerfx.EFFECTS]}},
                   "mask": {"oneOf": [mask, {"type": "array", "minItems": 1, "items": mask}]}})
    for name, params in sorted(layers.PARAMS.items()):
        props = dict(common)
        props["type"] = {"const": name}
        props.update({p: {} for p in sorted(params)})
        if name in ("rect", "text"):
            # Generic animated objects include extra keys, so make the explicit
            # plane form exclusive of all legacy branches.
            legacy_at = props["at"].get("oneOf", [props["at"]])
            plane = {"type": "object", "required": ["plane"]}
            props["at"] = {"if": plane, "then": planar_track.anchor_schema(), "else": {"oneOf": legacy_at}}
        if name in ("text","caption"):
            props["stroke"]={"type":"number","minimum":0,"description":"Width as a fraction of font size; use stroke_color for colour."}
        if name == "rect":
            props.update(size=value, radius=value, anchor={"enum": ["center", "left", "right", "top", "bottom"]})
        if name == "scribble":
            props.update(shape={"enum": sorted(strokes.SHAPES)}, size=value,
                         **{k: value for k in ("width", "draw", "jitter", "loops", "boil", "seed")})
        if name == "path":
            props.update(points=value, trim=value, trim_start=value, dash=value, width=value,
                         smooth={"type": "boolean"}, closed={"type": "boolean"}, cap={"enum": ["round", "butt"]},
                         arrow={"type": "object", "additionalProperties": False, "properties": {"size": value}})
        if name == "panel":
            props.update({"repair": REPAIR, "source": {"type": "string"}, "box": {"type": "array", "items": {"type": "number"},
                          "minItems": 4, "maxItems": 4}, "fx": {"type": "array", "items": {"oneOf": [
                              v for v in effect_variants if v["properties"]["type"]["const"] != sdr_transform.EFFECT]}}})
        if "shadow" in params:
            props["shadow"] = {"type": "object", "additionalProperties": False, "properties": {
                "color": {"type": "string"}, "opacity": {"type": "number", "minimum": 0, "maximum": 1},
                "blur": {"type": "number", "minimum": 0, "maximum": 0.1},
                "offset": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}}}
        if "font" in params:
            props["font"] = {"type": "string", "description": "built-in: " + ", ".join(sorted(layers.FONTS))}
        if name=="handwrite":props["font"]={"enum":["script","sans","serif"]}
        required = ["type"] + {"panel": ["source", "box"], "path": ["points"], "rect": ["size"]}.get(name, [])
        layer_variants.append({"type": "object", "required": required, "additionalProperties": False,
                               "properties": props})
    for v in layer_variants:
        if v["properties"]["type"]["const"]=="group":
            v["properties"]["layers"]={"type":"array","minItems":1,"items":{"$ref":"#/$defs/layer"}}
            v["required"].append("layers")
    shot = {"type": "object", "required": ["name"], "additionalProperties": False, "properties": {
        "id": identity, "name": {"type": "string"}, "note": {"type": "string"},
        "frames": {"oneOf": [{"type": "integer", "minimum": 1},
                             {"type": "array", "minItems": 1, "items": {"oneOf": [
                                 {"type": "integer", "minimum": 0},
                                 {"type": "array", "minItems": 1, "items": {"type": "integer", "minimum": 0}}]}}]}, "beats": {"type": "number", "exclusiveMinimum": 0},
        "source": {"type": "string"}, "in_s": {"type": "number", "minimum": 0},
        "speed": {"oneOf": [{"type": "number", "exclusiveMinimum": 0},
                             {"type": "object", "$ref": "#/$defs/value"}]}, "hold": {"type": "boolean"}, "reverse": {"type": "boolean"},
        "flip": {"enum": list(footage.FLIPS)}, "mirror": {"enum": list(footage.MIRRORS)},
        "cutout": {"oneOf":[{"type":"boolean"},{"type":"object","additionalProperties":False,"required":["subject"],"properties":{"subject":{"const":"any"}}}]},
        "subject": {"type": "object", "additionalProperties": False, "description":
                    "scale, rotate (degrees), offset and pivot of the matted person, frame fractions",
                    "properties": {k: {} for k in ("scale", "rotate", "offset", "pivot")}},
        "matte": {"type": "object", "additionalProperties": False, "properties": {
            "file": {"type": "string"}, "start": {"type": "integer"}, "cleanup": {"type": "boolean"}, "steady": {"type": "boolean"},
            "source_aligned": {"type": "boolean"}}},
        "chroma_key": {"oneOf": [{"type": "boolean"}, {"type": "object", "additionalProperties": False, "description":
                      "green or blue screen: the person is keyed over the shot's background", "properties": {
                          "screen": {"enum": list(keyer.SCREENS)}, "strength": {"type": "number", "minimum": 0, "maximum": 1},
                          "spill": {"type": "number", "minimum": 0, "maximum": 1}, "region": {"$ref": "#/$defs/within"}}}]},
        "focus": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
        "keep_audio": {"type": ["boolean", "number"]},
        "audio_lead_s": {"type": "number", "minimum": 0},
        "audio_tail_s": {"type": "number", "minimum": 0},
        "background": {"type": "object"},
        "fx": {"type": "array", "items": {"oneOf": effect_variants}},
        "post": {"type": "array", "items": {"oneOf": [
            v for v in effect_variants if v["properties"]["type"]["const"] != sdr_transform.EFFECT]}},
        "layers": {"type": "array", "items": {"oneOf": layer_variants}},
        "transition": {"type": "object", "required": ["type"], "additionalProperties":False, "properties": {
            "type": {"enum": transitions.names()}, "frames": {"type": "integer", "minimum": 1},
            "params": {"type": "object"}, "direction": {"enum": ["left", "right", "up", "down"]},
            "ease": {"enum": sorted(EASE)}, "color": {"type": "string"}, "softness": value, **{k:{} for k in ("map","invert","at","seed","edge","from","grow","block")}}},
        "recipe": {"enum": sorted(recipes.RECIPES)}, "recipe_params": {"type": "object"},
        "interpolation": {"enum":list(spec.INTERPOLATIONS)}, "flow_backend":{"enum":["ffmpeg","vt"]},
        "motion_exposure":{"type":"object","additionalProperties":False,"required":["backend","shutter"],"properties":{"backend":{"const":"translation-cpu"},"shutter":{"type":"number","exclusiveMinimum":0,"maximum":1},"samples":{"enum":[3,5,7]}},"description":"Experimental centered global-translation shutter, linear BT709; constant speed 1, strict adjacent source handles."},
        "stabilize":{"type":"object","additionalProperties":False,"properties":{"smooth":value,"crop":{"enum":["auto","none"]},"rotation":{"type":"boolean","description":"also correct the camera turning (OpenFilm's method)"}}},
        "repair":REPAIR,
        "follow":{"type":"object","additionalProperties":False,"required":["keys"],"description":"moves the crop to keep a subject in frame; `studio follow` writes the keys",
                  "properties":{"keys":{"type":"array","minItems":1,"maxItems":600,"items":{"type":"array","minItems":3,"maxItems":3,"items":{"type":"number"}}}}},
        "hook": {"type": "object", "additionalProperties": False, "description":
                 "match-cut plan: where the eye comes in and leaves, on the thirds",
                 "properties": {"in": {}, "out": {}, "cut": {"enum": list(chain.CUTS)},
                                "glyph": {"enum": list(chain.GLYPHS)}, "in_glyph": {"enum": list(chain.GLYPHS)},
                                "out_glyph": {"enum": list(chain.GLYPHS)}, "carry": {"type": "string"}}}}}
    for k in sorted(spec.SHOT):
        shot["properties"].setdefault(k, {})
    bar = {"type": "integer", "minimum": 0}
    splice = {"type": "object", "required": ["at_bar", "in_bar"],
              "properties": {k: bar for k in ("at_bar", "in_bar", "out_bar")}}
    music_edit = {"type": "object", "required": ["file"], "properties": {
        "file": {"type": "string"}, "edit": {"type": "object", "required": ["splices"], "properties": {
            "map": {"type": "string"}, "source_bpm": {"type": "number"}, "source_anchor_s": {"type": "number"},
            "beats_per_bar": {"type": "integer"}, "crossfade_s": {"type": "number"},
            "silence": {"type": "array"}, "ending_hit": {"type": "object"},
            "splices": {"type": "array", "items": splice}}},
        "pieces": {"type": "array", "minItems": 1, "maxItems": 64, "description": "written by `studio fit-music`", "items": {
            "type": "object", "additionalProperties": False, "required": ["at_s", "in_s", "out_s"],
            "properties": {k: {"type": "number", "minimum": 0} for k in ("at_s", "in_s", "out_s", "fade_out_s")}}}}}
    filter_props = {"type": {"const": "filter"}, "mode": {"enum": ["lowpass", "highpass"]},
                    "shot": {"type": "string"}, "frame": {"type": "integer"}, "ease": {"enum": sorted(EASE)}}
    filter_props["id"] = identity
    filter_props.update({k: {"type": "number", "exclusiveMinimum": 0}
                         for k in ("from_hz", "to_hz", "dur_s", "q")})
    score_effect = {"oneOf": [
        {"type": "object", "required": ["type"], "properties": {"id": identity, "type": {"enum": ["tape_stop", "stutter"]}}},
        {"type": "object", "required": ["type", "from_hz", "to_hz"], "additionalProperties": False,
         "properties": filter_props}]}
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "studio.edit/1",
        "title": "studio edit.json",
        "description": "One file describes a whole edit. Generated by `./studio schema` from the live "
                       "effect, layer, sound and transition registries. `./studio check` adds semantic checks.",
        "type": "object", "additionalProperties": False,
        "allOf": [{"if": {"required": ["tempo_map"]}, "then": tempo_profile.document_schema()},
                  {"if": {"required": ["schema"], "properties": {"schema": {"const": picture_tracks.SCHEMA}}},
                   "then": picture_tracks.document_schema(),
                   "else": {"required": ["shots"], "properties": {"frames": False, "tracks": False}}}],
        "$defs": {"value": num_or_anim, "within": {"oneOf": [mask, {"type": "array", "minItems": 1, "items": mask}]},"layer":{"oneOf":layer_variants}},
        "properties": {
            "schema": {"type": "string"}, "title": {"type": "string"},
            "canvas": {"type": "object", "properties": {"width": {"type": "integer"}, "height": {"type": "integer"},
                                                        "fps": {"type": "number"}}},
            "tempo_map": tempo_profile.map_schema(),
            "bpm": {"type": "number", "exclusiveMinimum": 0}, "seed": {"type": "integer"},
            "profile": {"type": "string"},
            "platform": {"enum": platforms.names(), "description": "sets the safe zones for check, auto placement and the critic"},
            "sources": {"type": "object", "additionalProperties": {"type": "string"}},
            "tracks": {"type": "array"}, "frames": {"type": "integer"},
            "shots": {"type": "array", "minItems": 1, "items": shot},
            "adjust": adjust.schema(shot["properties"]["fx"]),
            "captions": {"type": "object", "additionalProperties": False,
                         "properties": {k: {} for k in sorted(captions.KEYS)}},
            "audio": {"type": "object", "additionalProperties": False, "properties": {
                "music": music_edit, "drums": {"type": "array"}, "chords": {"type": "array"},
                "fx": {"type": "array", "items": score_effect}, "clips": {"type": "array", "items": {"type": "object", "required": ["source"], "properties": {
                    "id": identity, "source": {"type": "string"}, "shot": {"type": "string"}, "frame": {"type": "integer", "minimum": 0},
                    "in_s": {"type": "number", "minimum": 0}, "dur_s": {"type": "number", "exclusiveMinimum": 0},
                    "gain_db": {"type": "number"}, "fade_s": {"type": "number", "minimum": 0}}}},
                "dialogue": {"oneOf": [{"type": "boolean"}, {"type": "object", "additionalProperties": False, "description":
                    "even out original speech: remove mains hum, match clips, bring quiet words up", "properties": {
                        "hum": {"enum": ["auto", 50, 60, False]}, "match": {"type": "boolean"},
                        "level": {"type": "number", "minimum": 0, "maximum": 1}}}]},
                "key": {"type": "string"}, "pump_db": {"type": "number"},
                "duck_db": {"type": "number"}, "sfx_vs_voice_db": {"type": "number", "minimum": -30, "maximum": 6, "description": "set every effect this far below (or above) the measured voice"}, "target_lufs": {"type": "number"}, "bus_fx":busfx.schema(),
                "sfx": {"type": "array", "items": {"type": "object", "properties": {
                    "id": identity, "type": {"enum": sorted(sound.SFX)}, "shot": {"type": "string"}, "frame": {"type": "integer"},
                    "file": {"type": "string"}, "sample": {"type": "string"},
                    "gain_db": {"type": "number"}, "dur_s": {"type": "number", "exclusiveMinimum": 0},
                    "pan": {"type": "number", "minimum": -1, "maximum": 1}, "tune": {"type": "boolean"},
                    "variant": {"type": "integer"}, "align": {"enum": ["start", "peak", "end", "raw"]},
                    "pitch": {"type": "number", "minimum": -24, "maximum": 24}, "reverse": {"type": "boolean"},
                    "lowpass": {"type": "number", "minimum": 20}, "highpass": {"type": "number", "minimum": 20},
                    "reverb": {"type": "number", "minimum": 0, "maximum": 1},
                    "room": {"type": "number", "minimum": 0.1, "maximum": 6},
                    "width": {"type": "number", "minimum": 0, "maximum": 1},
                    "direction": {"enum": ["up", "down"]}, "chord": {"enum": ["minor", "major"]}}}}}}}}



def planning(kind):
    string = {"type": "string", "minLength": 1}
    array = {"type": "array", "items": string}
    head = {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": "studio." + kind + "/1",
            "title": "studio " + kind, "type": "object"}
    if kind == "brief":
        props = {k: string for k in ("purpose", "audience", "tone")}
        props.update(platform={"enum": platforms.names()}, length_s={"type": "number", "exclusiveMinimum": 0},
                     must_include=array, never_include=array, names=array)
    else:
        reference = {"oneOf": [string, {"type": "object", "required": ["idea", "callback"],
                     "properties": {"idea": string, "callback": {"const": True}}, "additionalProperties": False}]}
        props = {"spine": string, "feeling": string, "ideas": dict(array, minItems=1, uniqueItems=True),
                 "shots": {"type": "array", "minItems": 1, "items": {"type": "object", "required": ["name", "ideas"],
                    "properties": {"name": string, "ideas": {"type": "array", "minItems": 1, "items": reference},
                                   "includes": array}}}}
    return dict(head, required=list(props), properties=props)
