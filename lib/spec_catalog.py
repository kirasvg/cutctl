"""The catalog: every name an edit.json can use, generated from the live registries."""

from . import busfx, fx, layerfx, layers, reactive, recipes, sfxlib, sound, strokes
from .ease import EASE
from .spec_audio import SFX_CUE_KEYS
from .spec_common import INTERPOLATIONS, SHOT


def catalog():
    """Everything an edit.json can use, generated from the code."""
    from . import grading, picture_tracks, qualifier, shot_match, tempo, tempo_profile
    return {
        "picture track edit": {"schema": picture_tracks.SCHEMA, "order": ["lower", "upper"],
                               "items": ["clip", "gap"], "audio": "optional absolute PCM clips",
                               "guide": "picture-tracks"},
        "plane-following layer placement": {"types": ["rect", "text"], "at": {"plane": ["file", "sha256", "uv"]},
                                           "tracker": "studio track-plane", "guide": "planar-track"},
        "managed SDR grade": {"effect": "grade_sdr", "source": ["srgb", "display-p3"],
                              "output": "bt709", "placement": "first shot FX", "guide": "managed-sdr"},
        "effects (shot.fx applies to the footage, shot.post to the finished frame)":
            {k: sorted(v) for k, v in sorted(fx.PARAMS.items())},
        "effect keys shared by all": sorted(fx.COMMON - {"type"}),
        "layers": {k: sorted(v) for k, v in sorted(layers.PARAMS.items())},
        "layer keys shared by all": sorted(layers.COMMON - {"type"}),
        "layer in/out animations": sorted(layers.ANIMS),
        "layer entrance animations": sorted(layers.ANIMS),
        "layer exit animations": sorted(layers.OUT_ANIMS),
        "effects supported on sprites": sorted(layerfx.EFFECTS),
        "layer mask shapes": {k: sorted(v | {"feather", "invert"}) for k, v in layerfx.MASK_KEYS.items()},
        "scribble shapes": sorted(strokes.SHAPES),
        "audio-reactive buses and features": {"buses": list(reactive.BUSES), "features": list(reactive.FEATURES)},
        "audio bus DSP": {"buses":list(busfx.BUSES),"parameters":{kind:{name:{"default":d,"minimum":lo,"maximum":hi} for name,(d,lo,hi) in values.items()} for kind,values in busfx.SPECS.items()},"stage":"post-duck/pre-master","limit":"300 seconds, float32 stereo 48k"},
        "audio score effects": ["tape_stop", "stutter", "filter"],
        "fonts": sorted(layers.FONTS),
        "stroke fonts (handwrite.font)": ["sans","script","serif"],
        "eases": sorted(EASE),
        "animated value forms": ["number", "{from, to, ease, over, delay}", "{base, pulse, decay, every}",
                                 "{base, hit, decay}", "{base, wiggle, freq, octaves, seed}",
                                 "{audio, feature, base, gain, smooth, decay}"],
        "sfx": {name: dict(sound.SFX_INFO.get(name, {}),
                           options={k: list(v) for k, v in sfxlib.OPTIONS.get(name, {}).items()})
                for name in sorted(sound.SFX)},
        "sfx_cue_keys": sorted(SFX_CUE_KEYS),
        "drum patterns": sorted(sound.PATTERNS),
        "tempo map plain cuts": tempo_profile.CONTRACT,
        "tempo clock foundation (not an edit capability)": tempo.CONTRACT,
        "shot-match proposals": shot_match.CONTRACT,
        "HSL colour qualifier": qualifier.CONTRACT,
        "encoded tone curves": {"domain":grading.DOMAIN,"order":"master per RGB channel, then red/green/blue","knots":"2..32 static [input,output] pairs; x endpoints 0/1, spacing >=1e-6, nondecreasing y","interpolation":"piecewise linear; no temporal animation","precision":"float64 interpolation, output dtype retained; straight alpha unchanged"},
        "encoded LGG grading": dict(grading.CONTRACT,parameters={k:{"default":d,"minimum":lo,"maximum":hi} for k,(d,lo,hi) in grading.SPECS.items()}),
        "sparse curves": {"version":1,"clock":"local_frame","keys":"1..256 unique sorted nonnegative frame/value keys","interpolation":["linear","hold"],"operations":"registered grade keyframe subset; studio_operation_schema lists targets and conditions"},
        "shot interpolation modes": list(INTERPOLATIONS),
        "shot motion_exposure": {"backend":"translation-cpu","shutter":"(0,1] output-frame periods, centered","samples":[3,5,7],"scope":"experimental global translation; strict adjacent source handles"},
        "shot stabilization": {"smooth":"3–301 centered averaging frames","crop":["auto","none"]},
        "source background": {"source":"sources key","focus":"[x,y]","transform":["zoom","rotate","x","y"]},
        "plate command": "plate VIDEO --in SECONDS --out SECONDS --out-file PNG [--samples 2..64] [--matte PATTERN]",
        "motion recipes": recipes.catalog(),
        "shot keys": sorted(SHOT | {"recipe", "recipe_params"}),
        "transitions (shot.transition.type)": _transition_names(),
        "platforms (top-level platform: sets safe zones)": _platform_names(),
        "match-cut hook (shot.hook)": _hook_catalog(),
        "moves for notes (./studio guide MOVE)": _moves(),
    }


def _transition_names():
    from . import transitions
    return transitions.names()


def _platform_names():
    from . import platforms
    return platforms.names()


def _hook_catalog():
    from . import chain
    return {"points": sorted(chain.POINTS) + ["full", "[x, y]"], "cut": list(chain.CUTS),
            "glyph": list(chain.GLYPHS), "keys": sorted(chain.KEYS)}


def _moves():
    from . import guide
    return guide.moves()
