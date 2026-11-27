"""Clean person mattes and composite silhouette treatments."""
import math

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from . import fx
from .ease import val

TREATMENTS = {"outline", "sticker"}


def _shapes(mask, preserve_all=False):
    """Find the substantial connected foreground shapes at a bounded resolution."""
    scale = min(1, 160 / max(mask.size))
    small = mask.resize(tuple(max(1, round(v * scale)) for v in mask.size), Image.BILINEAR)
    binary = small.point(lambda v: 255 if v >= 128 else 0)
    arr = np.asarray(binary).astype(bool)
    remaining = binary.copy()
    total = int(arr.sum())
    parts = []
    while arr.any():
        y, x = np.unravel_index(arr.argmax(), arr.shape)
        ImageDraw.floodfill(remaining, (int(x), int(y)), 0)
        after = np.asarray(remaining).astype(bool)
        pixels = arr & ~after
        parts.append((int(pixels.sum()), pixels))
        arr = after
    kept = np.zeros(arr.shape, dtype=bool)
    accepted = 0
    largest = max((size for size, _ in parts), default=0)
    # Keep every shape at least 15% the size of the largest: group shots hold several people.
    for size, pixels in parts:
        if preserve_all or size >= largest * 0.15:
            kept |= pixels
            accepted += size
    discarded = total - accepted
    core = Image.fromarray(kept.astype(np.uint8) * 255).resize(mask.size, Image.NEAREST)
    return core, discarded / kept.size


def _slide(a, k, fn, axis):
    """fn (np.maximum/np.minimum) over every window of k along an axis that was edge-padded by
    k // 2 on each side. Doubling: log2(k) passes instead of k."""
    a = np.moveaxis(a, axis, 0)
    m, w = a, 1
    while 2 * w <= k:
        m = fn(m[:-w], m[w:])
        w *= 2
    if w < k:
        m = fn(m[:len(m) - (k - w)], m[k - w:])
    return np.moveaxis(m, 0, axis)


def rank(img, size, fn=np.maximum):
    """Same pixels as Pillow's MaxFilter/MinFilter(size) on an L image, but separable: rows
    then columns, so cost grows with log(size) rather than size squared."""
    r = size // 2
    a = np.pad(np.asarray(img), r, mode="edge")
    out = _slide(_slide(a, size, fn, 0), size, fn, 1)
    return Image.fromarray(np.ascontiguousarray(out))


def _guard(core, size=9):
    return rank(core, size, np.maximum)


def _halo(mask, guard):
    a = np.asarray(mask)
    return float(np.mean((a >= 16) & (a < 128) & (np.asarray(guard) == 0)))


def inspect(mask, preserve_all=False):
    core, blobs = _shapes(mask,preserve_all)
    return {"blobs": blobs, "halo": _halo(mask, _guard(core, 13)), "empty": core.getbbox() is None}


def clean(mask, preserve_all=False):
    core, blobs = _shapes(mask,preserve_all)
    guard = _guard(core)
    a = np.asarray(mask)
    isolated = (np.asarray(guard) > 0)
    trimmed = Image.fromarray(np.where(isolated, a, 0).astype(np.uint8))
    cleaned = rank(trimmed, 3, np.minimum).filter(ImageFilter.GaussianBlur(0.85))
    return cleaned, {"blobs": blobs, "halo": _halo(mask, guard), "empty": core.getbbox() is None}


def composite(L, rgb, mask, c):
    """Draw behind the source subject. Width, blur and offset are canvas-width fractions."""
    lc = c.local(c.i - L.get("start", 0), L.get("end", c.n) - L.get("start", 0))
    border = max(1, round(val(L.get("width"), lc, 0.012 if L["type"] == "sticker" else 0.006) * c.W))
    # Pillow's rank filter is quadratic in kernel width. Dilate the matte on a smaller grid.
    grid = max(1, math.ceil(border / 4))
    reduced = mask.resize((max(1, c.W // grid), max(1, c.H // grid)), Image.BILINEAR)
    edge = rank(reduced, 2 * max(1, round(border / grid)) + 1, np.maximum).resize(mask.size, Image.BILINEAR)
    opacity = val(L.get("opacity"), lc, 1)
    if L["type"] == "outline" and L.get("offset"):
        # An offset rim: the same silhouette border pushed sideways, for two-colour print looks.
        dx, dy = [round(v * c.W) for v in val(L["offset"], lc, [0, 0])]
        shifted = Image.new("L", mask.size)
        shifted.paste(edge, (dx, dy))
        edge = shifted
    if L["type"] == "sticker":
        x, y = [round(v * c.W) for v in val(L.get("offset"), lc, [0.014, 0.018])]
        shadow = Image.new("L", mask.size)
        shadow.paste(edge, (x, y))
        shadow = shadow.filter(ImageFilter.GaussianBlur(val(L.get("blur"), lc, 0.012) * c.W))
        a = (np.asarray(shadow, dtype=np.float32) / 255 * val(L.get("shadow_opacity"), lc, 0.65) * opacity)[..., None]
        rgb = rgb * (1 - a) + fx.color(L.get("shadow_color", "#100820")) * a
    a = (np.asarray(edge, dtype=np.float32) / 255 * opacity)[..., None]
    return rgb * (1 - a) + fx.color(L.get("color", "#ffffff")) * a


SUBJECT_KEYS = {"scale", "rotate", "offset", "pivot"}


def move(subject, mask, s, c):
    """Scale and rotate the cut-out subject and its matte about `pivot`, then shift by `offset`.
    rotate is in degrees, counter-clockwise like layer rotation; pivot and offset are frame fractions."""
    from .ease import val
    z = val(s.get("scale"), c, 1.0)
    rot = val(s.get("rotate"), c, 0.0)
    ox, oy = val(s.get("offset"), c, [0, 0])
    if z == 1.0 and rot == 0.0 and ox == 0 and oy == 0:
        return subject, mask
    px, py = val(s.get("pivot"), c, [0.5, 0.5])
    px, py = px * c.W, py * c.H
    dx, dy = ox * c.W, oy * c.H
    a = -math.radians(rot)
    ca, sa = math.cos(a) / z, math.sin(a) / z
    # Output point o maps back to pivot + R / z (o - pivot - offset).
    tx, ty = px + dx, py + dy
    co = (ca, sa, px - ca * tx - sa * ty, -sa, ca, py + sa * tx - ca * ty)
    size = (c.W, c.H)
    mask = mask.transform(size, Image.AFFINE, co, resample=Image.BILINEAR)
    img = Image.fromarray(np.clip(subject * 255 + 0.5, 0, 255).astype(np.uint8))
    subject = np.asarray(img.transform(size, Image.AFFINE, co, resample=Image.BICUBIC), np.float32) / 255
    return subject, mask


class MatteError(ValueError):
    """A required mask could not be produced or decoded; never substitute transparency."""


def read(path, expected=None):
    try:
        with Image.open(path) as im:
            im.load()
            if im.format != 'PNG' or im.width <= 0 or im.height <= 0:
                raise ValueError('expected a non-empty PNG image')
            if expected is not None and im.mode != 'L':
                raise ValueError('generated masks must be 8-bit grayscale')
            if expected is not None and im.size != expected:
                raise ValueError('size %s, expected %s' % (im.size, expected))
            return im.convert('L')
    except (OSError, ValueError) as exc:
        raise MatteError('required matte %s is missing/corrupt: %s' % (path, exc)) from exc


def validate(folder, names, size):
    from pathlib import Path
    if not names:
        raise MatteError('no matte frames requested; refusing an empty cache')
    paths = list(Path(folder).glob('*.png'))
    if len(paths) != len(names):
        raise MatteError('Vision matte output incomplete: expected %d PNGs, found %d in %s' %
                         (len(names), len(paths), folder))
    for name in names:
        read(str(Path(folder) / name), size)


def generate(tool, folder, inputs, size):
    """Validate every batch and its complete output, even when the helper exits zero."""
    import subprocess
    from pathlib import Path
    names = [Path(p).stem + '.png' for p in inputs]
    messages = []
    for start in range(0, len(inputs), 200):
        result = subprocess.run([tool, folder, *inputs[start:start+200]], capture_output=True, text=True)
        messages.append((result.stdout + result.stderr)[-1500:])
        if result.returncode:
            raise MatteError('Vision helper failed (%d): %s' % (result.returncode, messages[-1]))
    try:
        validate(folder, names, size)
    except MatteError as exc:
        raise MatteError('%s; helper: %s' % (exc, '\n'.join(messages)[-2000:])) from exc


def any_subject(shot):
    return isinstance(shot.get('cutout'),dict) and shot['cutout']=={'subject':'any'}


def profile(shot):
    if not any_subject(shot):return {'request':'VNGeneratePersonSegmentationRequest','revision':'legacy current','selection':'person','cleanup':'legacy substantial components','orientation':'decoded output-aligned raster'}
    return {'request':'VNGenerateForegroundInstanceMaskRequest','revision':1,'selection':'allInstances union',
            'cleanup':'all components; 3px erosion and Gaussian 0.85px when cleanup enabled',
            'cleanup_enabled':(shot.get('matte') or {}).get('cleanup',True),
            'orientation':'up; decoded output-aligned raster; half-size JPEG then bilinear mask resize'}


def generate_foreground(tool,folder,inputs,size):
    from pathlib import Path
    import json
    from . import native,fsutil
    counts=[];peak=0
    with native.heavy_job():
        for start in range(0,len(inputs),16):
            raw,_=native.execute([tool,folder,*inputs[start:start+16]],120)
            result=json.loads(raw)
            if result.get('status')!='generated' or len(result.get('instance_counts',[]))!=len(inputs[start:start+16]):
                raise MatteError('Foreground inference failed/incomplete: '+str(result.get('message','invalid result')))
            counts+=result['instance_counts'];peak=max(peak,result.get('peak_rss_bytes',0))
        validate(folder,[Path(p).stem+'.png' for p in inputs],size)
    metadata={'profile':result['profile'],'instance_counts':counts,'empty_indices':[i for i,n in enumerate(counts) if n==0],'peak_rss_bytes':peak,
              'helper_binary_sha256':fsutil.sha256_file(Path(tool)),'quality':'unverified on independently labelled photos; instance IDs do not persist across frames'}
    fsutil.atomic_write(Path(folder)/'foreground.json',(json.dumps(metadata)+'\n').encode())
    native.save_health('foreground','healthy-inference',metadata)
