"""Resolve editorial policy once, independently of renderer and transport."""
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent


def resolve(edit=None, override=None, evidence=None):
    edit, evidence = edit or {}, evidence or {}
    canvas = edit.get("canvas") or {}
    name = override or edit.get("profile") or evidence.get("effective_profile")
    if not name:
        name = "hype" if canvas.get("height", 0) > canvas.get("width", 0) else "neutral"
    path = Path(name)
    if not override and not path.is_file() and edit.get("_edit_dir") and (Path(edit["_edit_dir"]) / path).is_file():
        path = Path(edit["_edit_dir"]) / path
    selector = str(path.resolve()) if path.is_file() else str(name)
    if not path.is_file():
        path = HERE / "profiles" / (str(name) + ".json")
    try:
        profile = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise ValueError("profile %r unavailable: %s" % (name, exc)) from exc
    if not isinstance(profile, dict):
        raise ValueError("profile must be an object")
    # Safety and readability defaults are common, not optional taste rules.
    floor = dict(read_s_per_word=0.3, read_min_s=1.0, text_min_px=60)
    floor.update(profile)
    profile = floor
    for key in ("text_min_px", "read_s_per_word", "read_min_s"):
        if type(profile[key]) not in (int, float) or not math.isfinite(profile[key]):
            raise ValueError("profile %s must be finite" % key)
    if not isinstance(profile.get("taste", {}), dict):
        raise ValueError("profile taste must be an object")
    profile["text_min_px"] = max(60, profile["text_min_px"])
    profile["read_s_per_word"] = max(0.3, profile["read_s_per_word"])
    # A profile may relax the reading minimum to its own documented floor, never below 0.8 s;
    # read from the profile's data so "hype" and "profiles/hype.json" behave the same.
    floor_s = profile.get("read_floor_s", 1.0)
    if type(floor_s) not in (int, float) or not math.isfinite(floor_s):
        raise ValueError("profile read_floor_s must be finite")
    profile["read_min_s"] = max(max(0.8, floor_s), profile["read_min_s"])
    target = edit.get("audio", {}).get("target_lufs", profile.get("target_lufs", -11))
    if type(target) not in (int, float) or not math.isfinite(target):
        raise ValueError("target_lufs must be finite")
    return selector, profile, target


def taste(edit, key):
    try:
        return bool(resolve(edit)[1].get("taste", {}).get(key, False))
    except ValueError:
        return False  # spec.check reports the invalid profile once
