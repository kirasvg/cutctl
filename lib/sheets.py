"""Labelled contact sheets: the way an agent 'watches' a video."""
from PIL import Image, ImageDraw, ImageFont

from . import media

_FONTS = ["/System/Library/Fonts/Supplemental/Arial Bold.ttf",
          "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]


def _font(size):
    for p in _FONTS:
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            pass
    return ImageFont.load_default()


def thumb_size(video, width):
    h = int(round(width * video["height"] / float(video["width"]) / 2)) * 2
    return width, max(2, h)


def write(tiles, out, cols=8, safe=None):
    """tiles: list of (rgb array, label). safe: fractions {top,bottom,left,right} to shade."""
    if not tiles:
        return None
    th, tw = tiles[0][0].shape[:2]
    cols = min(cols, len(tiles))
    rows = (len(tiles) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * tw, rows * th), (20, 20, 20))
    font = _font(max(12, tw // 11))
    for k, (arr, label) in enumerate(tiles):
        im = Image.fromarray(arr).convert("RGBA")
        if safe:
            ov = Image.new("RGBA", im.size, (0, 0, 0, 0))
            d = ImageDraw.Draw(ov)
            red = (255, 40, 40, 95)
            d.rectangle((0, 0, tw, int(th * safe.get("top", 0))), fill=red)
            d.rectangle((0, th - int(th * safe.get("bottom", 0)), tw, th), fill=red)
            d.rectangle((0, 0, int(tw * safe.get("left", 0)), th), fill=red)
            d.rectangle((tw - int(tw * safe.get("right", 0)), 0, tw, th), fill=red)
            im = Image.alpha_composite(im, ov)
        d = ImageDraw.Draw(im)
        box = d.textbbox((0, 0), label, font=font)
        d.rectangle((0, 0, box[2] + 8, box[3] + 6), fill=(0, 0, 0, 255))
        d.text((4, 2), label, fill=(255, 235, 0, 255), font=font)
        sheet.paste(im.convert("RGB"), ((k % cols) * tw, (k // cols) * th))
    sheet.save(out, quality=85)
    return out


def from_video(path, info, out, start=0.0, end=None, step_s=None, cols=8, width=180,
               max_tiles=64, safe=None):
    """Sheet of evenly spaced frames. Labels are '<seconds>s f<frame at native rate>'."""
    v = info["video"]
    fps = v["fps"]
    end = info["duration"] if end is None else min(end, info["duration"])
    span = max(0.0, end - start)
    if step_s is None:
        step_s = max(0.25, span / max_tiles)
    idx, t = [], start
    while t < end - 1e-6 and len(idx) < 400:
        idx.append(int(round(t * fps)))
        t += step_s
    got = media.grab(path, v["fps_str"], idx, thumb_size(v, width))
    tiles = [(got[i], "%.2fs f%d" % (i / fps, i)) for i in sorted(got)]
    return write(tiles, out, cols=cols, safe=safe)
