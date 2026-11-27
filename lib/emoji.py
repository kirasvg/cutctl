"""Local Apple Color Emoji fallback for mixed text lines."""
from functools import lru_cache
import os

from PIL import Image, ImageDraw, ImageFont

FONT = "/System/Library/Fonts/Apple Color Emoji.ttc"
JOIN = "\u200d"
VARIANTS = {"\ufe0e", "\ufe0f"}


def _emoji_base(c):
    return ord(c) >= 0x1F000 and ord(c) <= 0x1FAFF


def _flag(c):
    return 0x1F1E6 <= ord(c) <= 0x1F1FF


def runs(text):
    """Keep styled sequences, flags, skin modifiers, keycaps and ZWJ emoji together."""
    out, plain = [], ""
    i = 0
    while i < len(text):
        c = text[i]
        j = i + 1
        upcoming = text[j:j + 2]
        colored = _emoji_base(c) or upcoming.startswith("\ufe0f") or upcoming.startswith("\u20e3")
        if not colored:
            plain += c
            i = j
            continue
        if plain:
            out.append((False, plain))
            plain = ""
        if _flag(c) and j < len(text) and _flag(text[j]):
            j += 1
        while j < len(text):
            code = ord(text[j])
            if text[j] in VARIANTS or text[j] == "\u20e3" or 0x1F3FB <= code <= 0x1F3FF or 0xE0020 <= code <= 0xE007F:
                j += 1
            elif text[j] == JOIN and j + 1 < len(text):
                j += 2
            else:
                break
        out.append((True, text[i:j]))
        i = j
    if plain:
        out.append((False, plain))
    return out


def contains(text):
    return any(colored for colored, _ in runs(text))


def available():
    return os.path.isfile(FONT)


@lru_cache(maxsize=128)
def glyph(text):
    font = ImageFont.truetype(FONT, 160)
    canvas = Image.new("RGBA", (224, 224))
    ImageDraw.Draw(canvas).text((18, 12), text, font=font, embedded_color=True)
    bbox = canvas.getbbox()
    return canvas.crop(bbox) if bbox else canvas


def rich(text, font, px, fill, stroke_px, stroke_fill, tracking_px, align):
    lines = []
    for line in text.split("\n"):
        ascent, descent = font.getmetrics()
        h = ascent + descent + 2 * stroke_px
        d = ImageDraw.Draw(Image.new("L", (1, 1)))
        parts = []
        for colored, part in runs(line):
            if colored:
                im = glyph(part)
                width = max(1, round(im.width / im.height * px))
                parts.append((im.resize((width, px), Image.LANCZOS), width, int(ascent - px * 0.82)))
            else:
                width = max(1, int(d.textlength(part, font=font) + 0.99))
                im = Image.new("RGBA", (width + 2 * stroke_px + 4, h))
                ImageDraw.Draw(im).text((stroke_px + 2, ascent), part, anchor="ls", fill=fill, font=font,
                                        stroke_width=stroke_px, stroke_fill=stroke_fill)
                parts.append((im, width, 0))
        gap = max(1, tracking_px)
        width = sum(p[1] for p in parts) + max(0, len(parts) - 1) * gap + 2 * stroke_px + 6
        im = Image.new("RGBA", (width, h))
        x = 0
        for run, advance, y in parts:
            im.alpha_composite(run, (x, max(0, y)))
            x += advance + gap
        lines.append(im)
    w = max(im.width for im in lines)
    spacing = round(px * 0.12)
    result = Image.new("RGBA", (w, sum(im.height for im in lines) + spacing * (len(lines) - 1)))
    y = 0
    for im in lines:
        x = {"center": (w - im.width) // 2, "right": w - im.width}.get(align, 0)
        result.alpha_composite(im, (x, y))
        y += im.height + spacing
    return result
