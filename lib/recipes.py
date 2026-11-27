"""Versioned motion recipes expanded into ordinary Studio shot settings."""
import math

from . import cards

RECIPES = {
    "title_slam": ("Title hit with a short shake", ("text",), "impact"),
    "pop_in": ("Compact title with a quick overshoot", ("text",), "pop"),
    "whip_transition": ("Horizontal whip into the incoming shot", (), "whoosh"),
    "kinetic_words": ("One fitted word per beat", ("words",), None),
    "lower_third": ("Readable label with a backing and a short reveal", ("text",), None),
}

# Optional look settings. Leaving them out renders exactly as before.
STYLE = ("at", "color", "fit", "font", "stroke_color")
EXTRA = {"kinetic_words": ("colors",), "lower_third": ("backing",)}
RECIPES.update(cards.CARDS)
RECIPES.update(dolly_zoom=("Background perspective change while the person holds size",("plate",),None),parallax=("Independent background and subject drift",("plate",),None))

DEFAULT_FIT = {"title_slam": 0.73, "pop_in": 0.58, "kinetic_words": 0.72, "lower_third": 0.65}
DEFAULT_FONT = {"title_slam": "impact", "pop_in": "arial", "kinetic_words": "impact", "lower_third": "arial"}


def _optional(name):
    if name=="dolly_zoom":return ("amount","frames","direction")
    if name=="parallax":return ("travel","depth")
    if name in cards.CARDS:
        return cards.OPTIONS
    keys = RECIPES[name][1]
    return (STYLE + EXTRA.get(name, ())) if keys else ()


def _hex(v):
    import re
    return isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v) is not None


class RecipeError(ValueError):
    pass


def catalog():
    return {
        name: {"description": description, "params": list(params), "optional_params": list(_optional(name)),
               "suggested_sfx": sound}
        for name, (description, params, sound) in RECIPES.items()
    }


def _frames(fps, seconds):
    return max(1, round(fps * seconds))


def _label(text, at, fit, style=None):
    style = style or {}
    label = {"type": "text", "text": text, "at": at, "fit": style.get("fit", fit),
             "color": style.get("color", "#ffffff"), "stroke": 0.025}
    if "stroke_color" in style:
        label["stroke_color"] = style["stroke_color"]
    return label


def expand(shot, fps, beat):
    """Prepend the recipe layers/effects, leaving custom layers above them."""
    if "recipe" not in shot:
        if "recipe_params" in shot:
            raise RecipeError("recipe_params needs a recipe")
        return
    name = shot.pop("recipe")
    options = shot.pop("recipe_params", {})
    shot["_recipe"] = name  # lets check tell two different recipes apart
    if not isinstance(name, str) or name not in RECIPES:
        raise RecipeError("unknown recipe %r; choose %s" % (name, ", ".join(RECIPES)))
    _, keys, _ = RECIPES[name]
    allowed = set(keys) | set(_optional(name))
    if not isinstance(options, dict):
        raise RecipeError("recipe_params must be an object")
    missing, unknown = set(keys) - set(options), set(options) - allowed
    if missing:
        raise RecipeError("%s recipe_params needs %s" % (name, ", ".join(sorted(missing))))
    if unknown:
        raise RecipeError("%s recipe_params doesn't take %s; allowed: %s"
                          % (name, ", ".join(sorted(unknown)), ", ".join(sorted(allowed)) or "(none)"))
    if name in {"dolly_zoom","parallax"}:
        if not isinstance(options.get("plate"),str) or not options['plate']:raise RecipeError("plate must name a source")
        shot['cutout']=True
        background_fx=(shot.get('background') or {}).get('fx')
        if name=="dolly_zoom":
            amount=options.get('amount',.25);duration=options.get('frames',min(24,shot.get('frames',24)))
            if type(amount) not in (int,float) or not 0<amount<=1 or type(duration) is not int or duration<1 or options.get('direction','in') not in ('in','out'):raise RecipeError('dolly_zoom takes amount (0,1], positive frames and direction in/out')
            zoom={'from':1,'to':1+amount,'over':duration}
            if options.get('direction')=='out':zoom['from'],zoom['to']=zoom['to'],zoom['from']
            shot['background']={'source':options['plate'],'transform':{'zoom':zoom}}
            # Independent cutout already preserves size; adding inverse scale would shrink it twice.
            shot.setdefault('subject',{})['scale']=1
        else:
            travel=options.get('travel',[.04,0]);depth=options.get('depth',.5)
            if not isinstance(travel,list) or len(travel)!=2 or not all(type(v) in (int,float) and math.isfinite(v) and abs(v)<=.5 for v in travel) or type(depth) not in (int,float) or not 0<=depth<=1:raise RecipeError('parallax needs travel [x,y] and depth 0–1')
            shot['background']={'source':options['plate'],'transform':dict({axis:{'from':0,'to':travel[k]*depth} for k,axis in enumerate(('x','y'))},zoom=1/max(.1,1-2*max(abs(v) for v in travel)*depth))}
            shot.setdefault('subject',{})['offset']={'from':[0,0],'to':travel}
        if background_fx:shot['background']['fx']=background_fx
        return
    at = options.get("at")
    if "at" in options and (not isinstance(at, list) or len(at) != 2
                            or any(type(v) not in (int, float) or not 0 <= v <= 1 for v in at)):
        raise RecipeError("at must be an [x, y] pair between 0 and 1")
    if type(fps) not in (int, float) or not math.isfinite(fps) or fps <= 0:
        raise RecipeError("a recipe needs a positive, finite canvas fps")

    for key in ("color", "stroke_color", "backing", "accent"):
        if key in options and not _hex(options[key]):
            raise RecipeError("%s must be a colour like \"#ff2e88\"" % key)
    if "colors" in options and (not isinstance(options["colors"], list) or not options["colors"]
                                or not all(_hex(c) for c in options["colors"])):
        raise RecipeError("colors must be a nonempty list of colours like \"#ff2e88\"")
    if "fit" in options and (type(options["fit"]) not in (int, float) or not 0.1 <= options["fit"] <= 1.0):
        raise RecipeError("fit is the text width as a share of the frame, between 0.1 and 1.0")
    if "font" in options:
        from .layers import FONTS, font_path
        if not isinstance(options["font"], str) or not font_path(options["font"]):
            raise RecipeError("font %r not found; built-in names: %s, or a path to a .ttf/.otf"
                              % (options.get("font"), ", ".join(sorted(FONTS))))
    style = {k: options[k] for k in ("color", "fit", "stroke_color") if k in options}
    font = options.get("font", DEFAULT_FONT.get(name))

    text = options.get("text")
    if "text" in keys and (not isinstance(text, str) or not text.strip() or "\n" in text or "\r" in text):
        raise RecipeError("%s needs a nonempty, single-line text value" % name)
    new_layers, new_post = [], []
    if name in cards.CARDS:
        for key in ("subtitle", "source", "second_source"):
            if key in options and (not isinstance(options[key], str) or not options[key].strip() or "\n" in options[key]):
                raise RecipeError("%s must be a nonempty single line" % key)
        if "stars" in options and (type(options["stars"]) is not int or not 0 <= options["stars"] <= 5):
            raise RecipeError("stars must be an integer from 0 to 5")
        new_layers = cards.layers(name, options, fps, beat, shot.get("frames", round(fps * 3)))
    elif name == "title_slam":
        label = _label(text, at or [0.46, 0.46], 0.73, style)
        label.update(font=font, **{"in": {"type": "slam", "frames": _frames(fps, 0.21)}})
        new_layers.append(label)
        new_post.append({"type": "shake", "amount": 0.011, "decay": _frames(fps, 0.12),
                         "to_frame": _frames(fps, 0.21)})
    elif name == "pop_in":
        label = _label(text, at or [0.46, 0.46], 0.58, style)
        label.update(font=font, **{"in": {"type": "pop", "frames": _frames(fps, 0.23)}})
        new_layers.append(label)
    elif name == "whip_transition":
        new_post.append({"type": "whip", "frames": _frames(fps, 0.25),
                         "direction": 1, "distance": 0.44})
    elif name == "kinetic_words":
        words = options["words"]
        if not isinstance(words, list) or not words or any(
            not isinstance(word, str) or len(word.split()) != 1 or word != word.strip()
            for word in words
        ):
            raise RecipeError("kinetic_words needs a nonempty list of individual words")
        if not beat:
            raise RecipeError("kinetic_words needs a top-level bpm")
        label = _label("", at or [0.46, 0.47], 0.72, style)
        label.pop("text")
        label.update(words=words, every=1, font=font)
        if "colors" in options:
            label["colors"] = options["colors"]
        # Studio's words layer cycles. Stop it before it repeats the first word.
        label["end"] = math.ceil(len(words) * beat)
        if isinstance(shot.get("frames"), int):
            label["end"] = min(label["end"], shot["frames"])
        new_layers.append(label)
    else:
        at = at or [0.46, 0.72]
        entrance = {"type": "fade", "frames": _frames(fps, 0.23)}
        fit = style.get("fit", 0.65)
        # The backing grows with the label so a larger fit never spills past it.
        new_layers.append({"type": "rect", "size": [round(min(0.98, 0.74 * fit / 0.65), 3), round(0.085 * max(1.0, fit / 0.65), 3)], "radius": 0.014,
                           "color": options.get("backing", "#151722"), "at": at, "in": entrance})
        label = _label(text, at, 0.65, style)
        label.update(font=font, **{"in": entrance})
        new_layers.append(label)
    for key, additions in (("layers", new_layers), ("post", new_post)):
        if additions:
            existing = shot.get(key, [])
            if not isinstance(existing, list):
                raise RecipeError("shot %s must be an array" % key)
            shot[key] = additions + existing
