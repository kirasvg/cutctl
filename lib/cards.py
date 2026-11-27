"""Editable card recipes using native Studio layers."""
import math

# description, required fields, suggested sound
CARDS = {
    "polaroid_stack": ("Offset polaroid prints with a handwritten caption", ("text",), "shutter"),
    "dossier": ("Case-file subject profile", ("text",), "click"),
    "stamp": ("Angled ink stamp", ("text",), "impact"),
    "pill": ("Compact rounded tag", ("text",), "pop"),
    "star_rating": ("Five-star rating card", ("text",), "click"),
    "timer": ("Running elapsed-time display", (), "click"),
    "rec_display": ("Camcorder REC indicator", (), "click"),
    "cast_card": ("Editorial cast credit", ("text",), None),
    "lower_third_clean": ("Editorial lower third with an accent rule", ("text",), None),
    "lower_third_tag": ("High-contrast compact nameplate", ("text",), None),
    "sticker_end_card": ("Bright final card with a sticker headline", ("text",), "pop"),
    "cta": ("High-contrast call to action", ("text",), "pop"),
    "countdown": ("Three-second countdown with a pulse", (), "click"),
}

OPTIONS = ("at", "color", "backing", "accent", "font", "fit", "subtitle", "source", "second_source", "stars")


def layers(name, p, fps, beat, n):
    """The default plate and text occupy the union of the vertical safe zones."""
    default_y = {"polaroid_stack": 0.43, "dossier": 0.35, "stamp": 0.47, "pill": 0.64, "star_rating": 0.45,
                 "timer": 0.2, "rec_display": 0.2, "cast_card": 0.54, "lower_third_clean": 0.69,
                 "lower_third_tag": 0.675, "sticker_end_card": 0.47, "cta": 0.64, "countdown": 0.45}[name]
    x, y = p.get("at", [0.46, default_y])
    fg = p.get("color", "#ffffff")
    bg = p.get("backing", "#17121d")
    accent = p.get("accent", "#ff4b91")
    text = p.get("text", "")
    subtitle = p.get("subtitle")
    fade = {"type": "fade", "frames": max(2, round(fps * 0.18))}
    pop = {"type": "pop", "frames": max(3, round(fps * 0.22))}

    def rect(w, h, color, dx=0, dy=0, radius=0.0, **kw):
        return {"type": "rect", "at": [x + dx, y + dy], "size": [w, h],
                "radius": radius, "color": color, **{"in": fade}, **kw}

    def label(value, fit, dy=0, dx=0, font="inter", color=None, **kw):
        return {"type": "text", "text": value, "at": [x + dx, y + dy], "font": p.get("font", font),
                "fit": p.get("fit", fit), "color": color or fg, **{"in": fade}, **kw}

    if name == "polaroid_stack":
        result = [rect(0.37, 0.30, "#e8dcd8", -0.115, -0.014, 0.007, rotate=8),
                  rect(0.41, 0.34, "#fff8ef", 0.07, 0.02, 0.007)]
        for key, box in (("second_source", [x - 0.27, y - 0.14, 0.30, 0.23]),
                         ("source", [x - 0.106, y - 0.13, 0.35, 0.245])):
            if p.get(key):
                result.append({"type": "panel", "source": p[key], "box": box, "hold": True})
        return result + [label(text, 0.30, 0.153, 0.065, "instrument_italic", "#2a1d28")]
    if name == "dossier":
        return [rect(0.66, 0.16, bg, radius=0.012), rect(0.006, 0.12, accent, -0.31),
                label(subtitle or "SUBJECT PROFILE", 0.24, -0.046, color=accent, font="plex_mono"),
                label(text, 0.52, 0.017, font="barlow")]
    if name == "stamp":
        return [rect(0.53, 0.078, accent, radius=0.004, rotate=7),
                label(text, 0.45, font="barlow", color="#151018", rotate=7)]
    if name in ("pill", "lower_third_tag", "cta"):
        wide = name == "cta"
        items = [rect(0.60 if wide else 0.48, 0.088 if wide else 0.065, accent, radius=0.04),
                 label(text, 0.49 if wide else 0.38, font="barlow", color="#0e0c13")]
        if subtitle:
            items.append(label(subtitle, 0.34, 0.073, font="inter"))
        return items
    if name == "star_rating":
        stars = p.get("stars", 4)
        icons = [{"type": "star", "radius": 0.025, "at": [x + (i - 2) * 0.065, y],
                  "filled": i < stars, "color": "#ffd45b", "in": fade} for i in range(5)]
        return [rect(0.62, 0.19, bg, radius=0.025), label(text, 0.45, -0.052, font="barlow"),
                *icons, label(subtitle or "%d / 5" % stars, 0.17, 0.058, font="plex_mono")]
    if name in ("timer", "rec_display"):
        result = [rect(0.26, 0.052, bg, radius=0.012)]
        if name == "rec_display":
            result += [{"type": "circle", "at": [x - 0.084, y], "radius": 0.012, "color": "#ff3355",
                        "opacity": {"base": 0.35, "pulse": 0.65, "period": fps, "decay": fps / 3}}]
            result += [label(text or "REC", 0.11, dx=0.025, font="plex_mono")]
        else:
            values = ["%02d:%02d" % divmod(s, 60) for s in range(max(1, math.ceil(n / fps)))]
            item = label("00:00", 0.18, font="plex_mono", read=False)
            item.pop("text")
            item.update(words=values, every=fps / (beat or fps / 2))
            result.append(item)
        return result
    if name in ("cast_card", "lower_third_clean"):
        return [rect(0.65, 0.14, bg, radius=0.012), rect(0.11, 0.003, accent, dy=-0.059),
                label(text, 0.54, -0.014, font="instrument_italic" if name == "cast_card" else "barlow"),
                label(subtitle or ("STARRING" if name == "cast_card" else "ON CAMERA"), 0.22, 0.041,
                      font="plex_mono", color=accent)]
    if name == "sticker_end_card":
        return [rect(0.64, 0.22, "#100e1a", 0.016, 0.014, 0.025, rotate=-4),
                rect(0.64, 0.22, accent, radius=0.025, rotate=-4),
                rect(0.59, 0.19, "#ffffff", radius=0.02, rotate=-4),
                label(text, 0.52, -0.033, font="barlow", color="#160c1c", rotate=-4),
                label(subtitle or "LIMITED EDITION", 0.33, 0.059, font="plex_mono", color="#160c1c")]
    # Use the existing words clock with a one-second beat and hold 1 on short edits.
    plate = rect(0.37, 0.21, bg, radius=0.04)
    item = label("3", 0.22, font="barlow", color=accent, read=False)
    item.pop("text")
    item.update({"words": ["3", "2", "1"], "every": fps / (beat or fps / 2),
                 "end": min(n, round(3 * fps)), "in": pop})
    return [plate, item]
