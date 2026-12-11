#!/usr/bin/env python3
"""Write readme.edit.json, the edit behind docs/demo.gif.

Every text line is measured with the bundled font at its final pixel size, so terminal
lines share one left edge and one baseline grid. Run from the repository root:

    python3 docs/demo/make_edit.py
    ./studio check docs/demo/readme.edit.json
    ./studio render docs/demo/readme.edit.json --out docs/demo/readme.mp4
"""
import json
import os
from pathlib import Path
import sys

# Measure with the same text shaping the renderer uses: like ./studio, relaunch once with
# Homebrew's FriBiDi on the library path so Pillow's Raqm layout is available.
HB = "/opt/homebrew/lib"
if sys.platform == "darwin" and os.path.isdir(HB) and HB not in os.environ.get("DYLD_FALLBACK_LIBRARY_PATH", ""):
    env = dict(os.environ, DYLD_FALLBACK_LIBRARY_PATH=":".join(
        p for p in (os.environ.get("DYLD_FALLBACK_LIBRARY_PATH"), HB, "/usr/local/lib", "/usr/lib") if p))
    os.execve(sys.executable, [sys.executable, os.path.abspath(__file__)] + sys.argv[1:], env)

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
W, H, FPS = 1280, 720, 30

MONO, SANS, SANS_MEDIUM, DISPLAY = ("IBMPlexMono-Regular.ttf", "IBMPlexSans-Regular.ttf", "IBMPlexSans-Medium.ttf", "inter")
FONT_FILES = {"inter": "Inter-Variable.ttf"}

# A grading suite at night: graphite surround, quiet text, one grease-pencil colour that
# only ever marks what the person said.
BG, CARD, EDGE, RULE = "#0f0f10", "#161618", "#26262a", "#222225"
TEXT, SOFT, MUTED = "#ededed", "#a1a1a6", "#6e6e73"
GREEN, RED, AMBER, MARKER = "#4cc38a", "#e5484d", "#e2b340", "#ff6a3d"

LEFT = (40, 62, 508, 540)     # x, y, w, h of the agent card
RIGHT = (572, 62, 668, 540)   # x, y, w, h of the picture card
REVIEW_CROP = (352, 0, 2480, 1517)   # monitor plus the notes column of the 2560x1520 screenshot
PAD, ROW, TERM_PX = 24, 36, 20

_draw = ImageDraw.Draw(Image.new("L", (8, 8)))
GLYPHS = {"$", "›", "!", "×", "·", "{", "}"}   # prompts and marks: shapes, not words to read


def font(name, px):
    return ImageFont.truetype(str(ROOT / "fonts" / FONT_FILES.get(name, name)), px)


def text(value, x, y, px, color=TEXT, face=MONO, start=0, end=None, typed=None, fade=None, read=True):
    """Place a text layer so its origin sits exactly at (x, y), top-left."""
    bb = [int(-(-v // 1)) for v in _draw.multiline_textbbox((0, 0), value, font=font(face, px), spacing=px * 0.12)]
    w, h = bb[2] - bb[0] + 4, bb[3] - bb[1] + 4
    layer = {"type": "text", "text": value, "font": face, "size": round((px + 0.5) / H, 6), "color": color,
             "at": [round((x - 2 + bb[0] + w / 2) / W, 6), round((y - 2 + bb[1] + h / 2) / H, 6)]}
    if not read:
        layer["read"] = False
    if start:
        layer["start"] = start
    if end is not None:
        layer["end"] = end
    if typed:
        layer["in"] = {"type": "type", "frames": typed}
    elif fade:
        layer["in"] = {"type": "fade", "frames": fade}
    return layer


def advance(value, px, face=MONO):
    return _draw.textlength(value, font=font(face, px))


def line(segments, row, start=0, typed=False, card=LEFT, px=TERM_PX, top=None):
    """One terminal row of coloured segments; typed rows type left to right."""
    x, y = card[0] + PAD, (top if top is not None else card[1] + 56) + row * ROW
    layers, offset, total = [], 0.0, sum(len(s) for s, _ in segments)
    for value, color in segments:
        frames = max(2, round(len(value) / max(total, 1) * 22)) if typed else None
        begin = start + (round(offset / max(advance("x" * total, px), 1) * 22) if typed else 0)
        if value.startswith("✓"):
            # Plex Mono's check reads as a root sign at this size; draw the mark in Inter,
            # keep the monospace advance so the columns stay on the grid.
            layers.append(text("✓", x + offset, y, px, color, face=DISPLAY, start=begin, fade=4 if start else None,
                               read=False))
            offset += advance("✓", px)
            value = value[1:]
        if value.strip():
            # Rows carried over from the previous beat appear at once, so cuts don't blink.
            layers.append(text(value, x + offset, y, px, color, start=begin, typed=frames,
                               fade=None if typed or not start else 4, read=value.strip() not in GLYPHS))
        offset += advance(value, px)
    return layers


def card(box, label, extra=()):
    x, y, w, h = box
    return [
        {"type": "rect", "size": [(w + 2) / W, (h + 2) / H], "color": EDGE, "radius": 12 / W,
         "at": [(x + w / 2) / W, (y + h / 2) / H], "read": False},
        {"type": "rect", "size": [w / W, h / H], "color": CARD, "radius": 11 / W,
         "at": [(x + w / 2) / W, (y + h / 2) / H], "read": False},
        {"type": "rect", "size": [w / W, 1 / H], "color": RULE, "at": [(x + w / 2) / W, (y + 40) / H], "read": False},
        text(label, x + PAD, y + 13, 15, MUTED),
        *extra,
    ]


def caption(index, words, start=0):
    y = LEFT[1] + LEFT[3] + 30
    return [text("%d/4" % index, LEFT[0], y + 5, 15, MUTED),
            text(words, LEFT[0] + 46, y, 24, TEXT, face=SANS_MEDIUM, start=start, fade=6),
            text("pip install cutctl", RIGHT[0] + RIGHT[2] - advance("pip install cutctl", 15), y + 5, 15, MUTED)]


def picture_box(box, inset_w, inset_h, top=48):
    x, y, w, h = box
    cx, cy = x + w / 2, y + top + (h - top) / 2
    return [round(v, 6) for v in ((cx - inset_w / 2) / W, (cy - inset_h / 2) / H, inset_w / W, inset_h / H)]


def build():
    prompt = [("$ ", MUTED)]
    agent = [("› ", MUTED)]
    shots = []

    # 1. One command renders a real edit.
    render_rows = [
        (prompt + [("cutctl demo", TEXT)], 6, True),
        ([("· checking the edit", SOFT)], 34, False),
        ([("· rendering 3 s at 720 × 720, 25 fps", SOFT)], 44, False),
        ([("· running the critic", SOFT)], 78, False),
    ]
    layers = card(LEFT, "terminal") + card(RIGHT, "preview")
    for i, (segs, start, typed) in enumerate(render_rows):
        layers += line(segs, i, start, typed)
    layers.append(text("no render yet", RIGHT[0] + RIGHT[2] / 2 - advance("no render yet", 15) / 2,
                       RIGHT[1] + 290, 15, MUTED, end=44, read=False))
    layers.append({"type": "panel", "source": "first_cut", "box": picture_box(RIGHT, 430, 430), "start": 44,
                   "in_s": 0})
    layers += caption(1, "Agents can't watch video. cutctl renders edits they can measure.")
    shots.append({"name": "render", "note": "The real first-cut render appears as the agent's command finishes.",
                  "frames": 108, "background": {"color": BG}, "layers": layers})

    # 2. The critic checks the export.
    done = [segs for segs, _, _ in render_rows]
    layers = card(LEFT, "terminal") + card(RIGHT, "critic report")
    for i, segs in enumerate(done):
        layers += line(segs, i)
    layers += line([("critic  ", TEXT), ("11 pass", GREEN), ("  ·  ", MUTED), ("1 warn", AMBER)], 5, 8)
    layers += line([("  loudness −70 LUFS (silent example)", SOFT)], 6, 22)
    layers.append({"type": "panel", "source": "sheet", "read": False,
                   "box": [round((RIGHT[0] + PAD) / W, 6), round((RIGHT[1] + 64) / H, 6), round(620 / W, 6), round(103 / H, 6)]})
    checks = [("✓", GREEN, "flashing", "≤ 3 flashes a second (WCAG 2.3.1)"),
              ("✓", GREEN, "reading time", "every line on screen ≥ 1 s"),
              ("✓", GREEN, "text size", "≥ 60 px at 1080 wide"),
              ("✓", GREEN, "contrast", "2 of 2 text layers stand out"),
              ("✓", GREEN, "frame rate", "25 fps, constant"),
              ("!", AMBER, "loudness", "−70 LUFS, silent example")]
    for i, (mark, color, name, detail) in enumerate(checks):
        layers += line([(mark + "  ", color), (name.ljust(14), TEXT), (detail, SOFT)], i, 14 + i * 6,
                       card=RIGHT, px=17, top=RIGHT[1] + 200)
    layers += caption(2, "A critic checks every export before a person sees it.")
    shots.append({"name": "critic", "note": "The critic's real checks for this render, read from report.json.",
                  "frames": 132, "background": {"color": BG}, "layers": layers})

    # 3. A wrong edit comes back with the fix.
    repair_rows = [
        (agent + [("apply_batch  text_edit  font: ", TEXT), ('"Arial"', TEXT)], 6, True),
        ([("× refused  ", RED), ("ops[0].changes.font", SOFT)], 32, False),
        ([("  did you mean  ", SOFT), ('"inter"', TEXT)], 44, False),
        (agent + [("apply_batch  text_edit  font: ", TEXT), ('"inter"', TEXT)], 62, True),
        ([("✓ applied  ", GREEN), ("undo is byte-exact", SOFT)], 86, False),
    ]
    layers = card(LEFT, "agent · cutctl mcp") + card(RIGHT, "what the agent gets back")
    for i, (segs, start, typed) in enumerate(repair_rows):
        layers += line(segs, i, start, typed)
    payload = [[("{", SOFT)],
               [('  "error_path": ', SOFT), ('"ops[0].changes.font"', TEXT)],
               [('  "got": ', SOFT), ('"Arial"', TEXT)],
               [('  "reason": ', SOFT), ('"value not in allowed set"', TEXT)],
               [('  "allowed": ', SOFT), ('["inter", "plex_mono", …]', TEXT)],
               [('  "did_you_mean": ', SOFT), ('"inter"', GREEN)],
               [('  "example_fix": ', SOFT), ('{… "font": "inter"}', TEXT)],
               [("}", SOFT)]]
    for i, segs in enumerate(payload):
        layers += line(segs, i, 38 + i * 2, card=RIGHT, px=17, top=RIGHT[1] + 68)
    layers += caption(3, "A wrong edit comes back with its fix, so small local models recover.")
    shots.append({"name": "repair", "note": "Exact repair payload cutctl returns for a bad font value.",
                  "frames": 165, "background": {"color": BG}, "layers": layers})

    # 4. The person marks a frame; the agent reads it.
    note_rows = [
        (agent + [("notes  first-cut.edit.json", TEXT)], 6, True),
        ([("#1 open  frame 0  Title", SOFT)], 28, False),
        ([('  "Rule could be a touch thicker"', MARKER)], 36, False),
        (agent + [('say  "Making the rule thicker"', TEXT)], 60, True),
        ([("✓ shown to the person", GREEN)], 84, False),
    ]
    layers = card(LEFT, "agent · cutctl mcp") + card(RIGHT, "review page · localhost:7317")
    for i, (segs, start, typed) in enumerate(note_rows):
        layers += line(segs, i, start, typed)
    crop_w, crop_h = REVIEW_CROP[2] - REVIEW_CROP[0], REVIEW_CROP[3] - REVIEW_CROP[1]
    box_h = 472
    box = picture_box(RIGHT, round(box_h * crop_w / crop_h), box_h, top=44)
    layers.append({"type": "panel", "source": "review", "box": box, "read": False})
    # Grease-pencil ring around the person's note (pin and text at about x 1835-2300,
    # y 565-695 in the screenshot), drawn on while the agent reads it.
    scale = box_h / crop_h
    cx = box[0] * W + (2085 - REVIEW_CROP[0]) * scale
    cy = box[1] * H + (630 - REVIEW_CROP[1]) * scale
    layers.append({"type": "scribble", "shape": "circle", "at": [round(cx / W, 6), round(cy / H, 6)],
                   "size": [round(600 * scale / W, 6), round(185 * scale / H, 6)], "width": 0.0034,
                   "jitter": 0.0015, "boil": 1, "color": MARKER, "draw": 16, "start": 28, "seed": 4,
                   "read": False})
    layers += caption(4, "People mark frames in the browser. The agent reads the note and replies.")
    shots.append({"name": "review", "note": "Real review page with a real note; the ring is the only warm colour.",
                  "frames": 165, "background": {"color": BG}, "layers": layers})

    # End card.
    name_px = 96
    layers = [text("cutctl", W / 2 - advance("cutctl", name_px, DISPLAY) / 2, 238, name_px, TEXT, face=DISPLAY,
                   fade=8),
              {"type": "scribble", "shape": "underline", "at": [0.5, 368 / H], "size": [0.2, 0.012], "width": 0.0042, "jitter": 0.0012,
               "color": MARKER, "draw": 14, "start": 6, "boil": 1, "seed": 9, "read": False},
              text("pip install cutctl", W / 2 - advance("pip install cutctl", 22) / 2, 404, 22, TEXT, fade=8,
                   start=10),
              text("Local, deterministic video editing for AI agents",
                   W / 2 - advance("Local, deterministic video editing for AI agents", 18, SANS) / 2, 452, 18,
                   SOFT, face=SANS, fade=8, start=14)]
    shots.append({"name": "end card", "note": "Name, install line and promise; the marker underline echoes the demo's rule.",
                  "frames": 96, "background": {"color": BG}, "layers": layers})

    return {"title": "cutctl README demo", "canvas": {"width": W, "height": H, "fps": FPS}, "seed": 11,
            "profile": "readme.profile.json", "platform": "16:9",
            "sources": {"first_cut": "assets/first-cut.mp4", "sheet": "assets/safe_zones.jpg",
                        "review": "assets/review-crop.png"},
            "shots": shots}


def crop_review():
    """Derive the review crop from the full screenshot so the ring mapping is exact."""
    with Image.open(HERE / "assets" / "review.png") as image:
        image.crop(REVIEW_CROP).save(HERE / "assets" / "review-crop.png", optimize=True)


if __name__ == "__main__":
    crop_review()
    out = HERE / "readme.edit.json"
    out.write_text(json.dumps(build(), indent=1, ensure_ascii=False) + "\n")
    print("wrote", out.relative_to(ROOT))
