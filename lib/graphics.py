"""Deterministic alpha sprites for Studio's 3D and typography layers."""

import functools
import math

import numpy as np
from PIL import Image, ImageDraw, ImageFont


@functools.lru_cache(maxsize=8)
def _mesh(shape):
    if shape == "torus":
        u = np.arange(40)[:, None] * (2 * np.pi / 40)
        v = np.arange(12)[None, :] * (2 * np.pi / 12)
        r = 0.68 + 0.25 * np.cos(v)
        vertices = np.stack((r * np.cos(u), r * np.sin(u),
                             np.broadcast_to(0.25 * np.sin(v), (40, 12))), axis=-1)
        faces = [(a * 12 + b, ((a + 1) % 40) * 12 + b,
                  ((a + 1) % 40) * 12 + (b + 1) % 12, a * 12 + (b + 1) % 12)
                 for a in range(40) for b in range(12)]
        return vertices.reshape(-1, 3), np.array(faces)
    if shape == "gem":
        theta = np.arange(8) * np.pi / 4
        ring = np.column_stack((0.8 * np.cos(theta), 0.8 * np.sin(theta), np.zeros(8)))
        vertices = np.vstack((ring, [[0, 0, 0.93], [0, 0, -0.93]]))
        faces = [(j, (j + 1) % 8, 8) for j in range(8)]
        faces += [((j + 1) % 8, j, 9) for j in range(8)]
        return vertices, np.array(faces)
    vertices = np.array([[-1,-1,-1], [1,-1,-1], [1,1,-1], [-1,1,-1],
                         [-1,-1,1], [1,-1,1], [1,1,1], [-1,1,1]]) * 0.56
    return vertices, np.array([(0,3,2,1),(4,5,6,7),(0,1,5,4),
                               (1,2,6,5),(2,3,7,6),(3,0,4,7)])


def mesh_sprite(shape, px, angles, tint, edge):
    """Project a lit mesh into a transparent sprite with depth-ordered faces."""
    yaw, pitch = np.radians(angles)
    cy, sy, cx, sx = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch)
    ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    rx = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    vertices, faces = _mesh(shape)
    xyz = vertices @ (rx @ ry).T
    polygons = xyz[faces]
    normals = np.cross(polygons[:, 1] - polygons[:, 0], polygons[:, 2] - polygons[:, 0])
    normals /= np.linalg.norm(normals, axis=1)[:, None]
    toward = np.array([0, 0, 4]) - polygons.mean(axis=1)
    visible = np.einsum("ij,ij->i", normals, toward) > 0
    light = np.array([-0.48, 0.58, 0.66])
    diffuse = np.clip(normals @ light, 0, 1)
    specular = np.clip(normals @ np.array([-0.23, 0.30, 0.93]), 0, 1) ** 18
    rgb = np.clip(np.array(tint[:3]) * (0.34 + 0.72 * diffuse[:, None])
                  + 165 * specular[:, None], 0, 255).astype(int)
    aa = 2 if px < 1200 else 1
    side = px * aa
    proj = xyz[:, :2] * ((4 / (4 - xyz[:, 2])) * side * 0.42)[:, None]
    proj[:, 1] *= -1
    proj += side / 2
    image = Image.new("RGBA", (side, side))
    draw = ImageDraw.Draw(image)
    for j in np.argsort(polygons[:, :, 2].mean(axis=1)):
        if visible[j]:
            draw.polygon([tuple(pt) for pt in proj[faces[j]]], fill=tuple(rgb[j]) + (255,),
                         outline=edge, width=aa)
    return image.resize((px, px), Image.LANCZOS) if aa > 1 else image


@functools.lru_cache(maxsize=24)
def type_layout(text, font_path, px, tracking, color):
    """Prepare individual glyph sprites with kerning-aware advance and a common baseline."""
    font = ImageFont.truetype(font_path, px, index=1 if font_path.endswith("Didot.ttc") else 0)
    asc, desc = font.getmetrics()
    positions = []
    for i, char in enumerate(text):
        x = font.getlength(text[:i+1]) - font.getlength(char) + tracking * i
        if not char.isspace():
            left, top, right, bottom = font.getbbox(char, anchor="ls")
            glyph = Image.new("RGBA", (max(1, right-left), max(1, bottom-top)))
            ImageDraw.Draw(glyph).text((-left, -top), char, font=font, fill=color, anchor="ls")
            positions.append((glyph, round(x + left), asc + top, i))
    width = math.ceil(font.getlength(text) + tracking * (len(text)-1))
    return positions, width, asc + desc
