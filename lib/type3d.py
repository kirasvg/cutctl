"""Extruded 3D lettering: solid sides that catch the light, and a flat, chrome or gold face.

The letters are built from thin slices, back to front, each projected through one camera. A side is lit by the
direction its edge faces; a metal face reflects a sky-and-ground gradient that slides as the word turns.
"""
import functools
import math

import numpy as np
from PIL import Image, ImageFilter

MATERIALS = {
    # position on the reflected gradient -> colour, bottom to top of the letter
    "chrome": [(0, (36, 40, 52)), (.30, (120, 130, 146)), (.47, (238, 242, 248)), (.50, (42, 46, 58)),
               (.56, (92, 104, 124)), (.78, (196, 208, 224)), (1, (255, 255, 255))],
    "gold": [(0, (74, 38, 4)), (.30, (176, 112, 22)), (.47, (255, 232, 150)), (.50, (96, 52, 8)),
             (.58, (188, 126, 30)), (.80, (250, 208, 104)), (1, (255, 250, 220))],
    "flat": None,
}
LIGHT = np.array([-.55, -.70, .46])     # from the upper left, towards the viewer


def _gradient(stops, t):
    xs = [s[0] for s in stops]
    return np.stack([np.interp(t, xs, [s[1][k] for s in stops]) for k in range(3)], -1)


@functools.lru_cache(maxsize=16)
def _parts(mask_bytes, size):
    """Alpha mask, and for each pixel the direction the nearest edge faces."""
    mask = Image.frombytes("L", size, mask_bytes)
    soft = np.asarray(mask.filter(ImageFilter.GaussianBlur(max(1.2, size[1] / 90))), np.float32) / 255
    gy, gx = np.gradient(soft)
    length = np.hypot(gx, gy) + 1e-6
    return np.asarray(mask, np.float32) / 255, -gx / length, -gy / length, length


def _coefficients(src, dst):
    """PIL's perspective coefficients mapping output points `dst` back to `src`."""
    rows = []
    for (x, y), (u, v) in zip(dst, src):
        rows += [[x, y, 1, 0, 0, 0, -u * x, -u * y], [0, 0, 0, x, y, 1, -v * x, -v * y]]
    return np.linalg.solve(np.array(rows, float), np.array(src, float).reshape(8))


def sprite(mask, tint, side, material, yaw, pitch, depth, slices=None):
    """mask: an L image of the word. Angles in degrees; depth in letter-image pixels. Returns RGBA."""
    w, h = mask.size
    alpha, nx, ny, length = _parts(mask.tobytes(), mask.size)
    a, b = math.radians(yaw), math.radians(pitch)
    ry = np.array([[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]])
    rx = np.array([[1, 0, 0], [0, math.cos(b), -math.sin(b)], [0, math.sin(b), math.cos(b)]])
    turn = rx @ ry
    away = 3.2 * max(w, h)

    def project(z):
        pts = []
        for x, y in ((0, 0), (w, 0), (w, h), (0, h)):
            p = turn @ np.array([x - w / 2, y - h / 2, z])
            s = away / (away - p[2])
            pts.append((p[0] * s, p[1] * s))
        return pts
    front, back = depth / 2, -depth / 2
    corners = np.array(project(front) + project(back))
    lo, hi = np.floor(corners.min(0)) - 2, np.ceil(corners.max(0)) + 2
    W, H = (int(v) for v in hi - lo)
    # Sides: lit by which way the edge faces once turned; the inside of the slice is the same dark tone.
    normal = np.stack([nx, ny, np.zeros_like(nx)], -1) @ turn.T
    lit = np.clip(normal @ LIGHT, 0, 1)
    edge = np.clip(length * 24, 0, 1)
    base = np.array(side[:3], np.float32)
    shade = (base * (.42 + .85 * (lit * edge))[..., None] + 90 * ((lit * edge) ** 6)[..., None])
    sides = np.dstack([np.clip(shade, 0, 255), alpha * 255]).astype(np.uint8)
    layer = Image.fromarray(sides, "RGBA")
    out = Image.new("RGBA", (W, H))
    # Enough slices that the gaps between them stay under a pixel on screen.
    travel = np.abs(np.array(project(front)) - np.array(project(back))).max()
    count = slices or int(min(220, max(2, math.ceil(travel * 1.3))))
    src = [(0, 0), (w, 0), (w, h), (0, h)]
    for z in np.linspace(back, front, count, endpoint=False):
        dst = [(x - lo[0], y - lo[1]) for x, y in project(z)]
        out.alpha_composite(layer.transform((W, H), Image.PERSPECTIVE, _coefficients(src, dst), Image.BILINEAR))
    stops = MATERIALS[material]
    if stops is None:
        glow = 1 + .10 * float(np.clip(turn[:, 2] @ LIGHT, -1, 1))
        face = np.broadcast_to(np.array(tint[:3], np.float32) * glow, (h, w, 3)).copy()
    else:
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        slide = yaw / 90 * .55 + pitch / 90 * .8
        t = 1 - yy / h + slide * .6 + .05 * np.sin(xx / w * 7 + yaw / 12)
        face = _gradient(stops, np.clip(t, 0, 1))
        band = np.exp(-(((xx / w + .25 * yy / h) - (.5 + yaw / 45)) / .05) ** 2)      # one glint crossing the word
        face = face + 120 * band[..., None]
    # A thin bevel: edges facing the light brighten, the others darken.
    rim = np.clip(length * 16, 0, 1) * (nx * LIGHT[0] + ny * LIGHT[1])
    face = np.clip(face + 95 * rim[..., None], 0, 255)
    top = Image.fromarray(np.dstack([face, alpha * 255]).astype(np.uint8), "RGBA")
    dst = [(x - lo[0], y - lo[1]) for x, y in project(front)]
    out.alpha_composite(top.transform((W, H), Image.PERSPECTIVE, _coefficients(src, dst), Image.BICUBIC))
    # Keep the word's centre at the sprite's centre, so `at` means the same at every angle.
    cx, cy = -lo[0], -lo[1]
    half = (int(math.ceil(max(cx, W - cx))), int(math.ceil(max(cy, H - cy))))
    centred = Image.new("RGBA", (2 * half[0], 2 * half[1]))
    centred.paste(out, (int(round(half[0] - cx)), int(round(half[1] - cy))))
    return centred
