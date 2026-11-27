"""Where each vertical platform's buttons, captions and header cover the frame.

Values are pixels on a 1080x1920 frame (top, bottom, left, right), as published in raea's
craft floor (sdk/guides/craft/floor.md, Nov 2026); "any" is the union to use when the
platform is unknown. Platforms move their UI, so re-check these against a screenshot of
the app before relying on them for a client delivery.
"""
PX = {
    "any":    {"top": 220, "bottom": 420, "left": 60, "right": 140},
    "tiktok": {"top": 108, "bottom": 320, "left": 60, "right": 120},
    "reels":  {"top": 210, "bottom": 310, "left": 60, "right": 84},
    "shorts": {"top": 120, "bottom": 300, "left": 60, "right": 96},
}
# Feed shapes with no fixed side rail (pixels at 1080 wide).
SHAPES = {
    "4:5":  {"top": 110, "bottom": 170, "left": 60, "right": 60},
    "1:1":  {"top": 70, "bottom": 120, "left": 60, "right": 60},
    "16:9": {"top": 120, "bottom": 120, "left": 60, "right": 60},
}


def zones(name, width=1080, height=1920):
    """Safe zones as fractions of the frame for a platform name or an aspect like '4:5'."""
    if name in PX:
        z, ref_w, ref_h = PX[name], 1080.0, 1920.0
    elif name in SHAPES:
        z = SHAPES[name]
        a, b = [float(x) for x in name.split(":")]
        ref_w, ref_h = 1080.0, 1080.0 * b / a
    else:
        raise ValueError("unknown platform '%s'; choose from %s" % (name, sorted(PX) + sorted(SHAPES)))
    return {"top": round(z["top"] / ref_h, 4), "bottom": round(z["bottom"] / ref_h, 4),
            "left": round(z["left"] / ref_w, 4), "right": round(z["right"] / ref_w, 4)}


def names():
    return sorted(PX) + sorted(SHAPES)
