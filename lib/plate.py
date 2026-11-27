"""Observed background medians, explicit hole maps and conservative still-camera checks."""
import json
import math
from pathlib import Path
import subprocess
import tempfile
import warnings
from fractions import Fraction

import numpy as np
from PIL import Image, ImageFilter, ImageOps

from . import motion, media

MAX_SAMPLES = 64
STRIP_ROWS = 8


def _resize(channel, size):
    return np.asarray(Image.fromarray(channel.astype(np.float32), "F").resize(size, Image.BILINEAR), np.float32)


def diffuse(image, holes):
    """Fill never-observed pixels smoothly from their edges (push-pull).

    Known pixels are averaged down a pyramid, weighted by how much of each cell was seen,
    until every cell has a value; then each level is filled from the smoother level below.
    Observed pixels keep their exact values. This is a blend of nearby colour, not recovered
    texture.
    """
    if not holes.any():
        return image.copy()
    if holes.all():
        raise ValueError('plate: no background was observed; no plate can be recovered')
    levels = [(image.astype(np.float32) * (~holes)[..., None], (~holes).astype(np.float32))]
    while levels[-1][1].min() <= 0 and min(levels[-1][1].shape) > 1:
        colour, weight = levels[-1]
        h, w = weight.shape
        ph, pw = h % 2, w % 2
        colour = np.pad(colour, ((0, ph), (0, pw), (0, 0)), mode='edge')
        weight = np.pad(weight, ((0, ph), (0, pw)), mode='edge')
        weight_sum = weight[0::2, 0::2] + weight[1::2, 0::2] + weight[0::2, 1::2] + weight[1::2, 1::2]
        colour_sum = colour[0::2, 0::2] + colour[1::2, 0::2] + colour[0::2, 1::2] + colour[1::2, 1::2]
        levels.append((colour_sum, weight_sum / 4))
    # Turn each level's weighted sums into colours where anything was seen.
    pull = []
    for colour, weight in levels:
        count = np.maximum(weight, 1e-6)[..., None]
        mean = colour / (count * (4 ** len(pull)))
        pull.append((mean, np.clip(weight, 0, 1)))
    filled = pull[-1][0]
    if pull[-1][1].min() <= 0:  # single-cell top level with nothing seen cannot happen here
        filled = np.broadcast_to(filled.mean(axis=(0, 1)), filled.shape).copy()
    for mean, weight in reversed(pull[:-1]):
        h, w = weight.shape
        up = np.stack([_resize(filled[..., k], (w, h)) for k in range(3)], axis=2)
        filled = mean * weight[..., None] + up * (1 - weight[..., None])
    out = image.astype(np.float32).copy()
    out[holes] = filled[holes]
    return np.uint8(np.clip(np.round(out), 0, 255))


def recover(frames, masks, dilate=1, check_camera=True, tolerance=3, camera_report=None):
    """Array-like (including memmap) input; only a row strip is converted to float."""
    n, h, w, _ = frames.shape
    if not 2 <= n <= MAX_SAMPLES:
        raise ValueError('plate: choose 2–64 samples')
    if masks.shape != (n, h, w):
        raise ValueError('plate: masks must match sampled frames')
    if check_camera:
        ref = motion.gray(frames[0])
        scale = w / ref.shape[1]
        for i in range(1, n):
            current = motion.gray(frames[i])
            valid = np.asarray(
                Image.fromarray(np.uint8((masks[0] < 16) & (masks[i] < 16)) * 255)
                .resize((ref.shape[1], ref.shape[0]), Image.NEAREST)) > 0
            delta, confidence = motion.translation(ref, current, valid)
            if camera_report is not None:
                camera_report.append(dict(sample=i, shift_px=(delta * scale).tolist(), confidence=confidence))
            if confidence < .25:
                raise ValueError('plate: cannot verify a still camera; not enough reliable unmasked background texture')
            if np.linalg.norm(delta) * scale > tolerance:
                raise ValueError('plate: camera moves %.1f pixels; use a still-camera span (limit %.1f px)'
                                 % (np.linalg.norm(delta) * scale, tolerance))
    plate = np.zeros((h, w, 3), np.uint8)
    holes = np.zeros((h, w), bool)
    for y in range(0, h, STRIP_ROWS):
        end = min(h, y + STRIP_ROWS)
        margin = max(0, int(dilate))
        top = max(0, y - margin)
        bottom = min(h, end + margin)
        selected = []
        for i in range(n):
            mask = Image.fromarray(np.asarray(masks[i, top:bottom]))
            if margin:
                mask = mask.filter(ImageFilter.MaxFilter(2 * margin + 1))
            selected.append(np.asarray(mask)[y - top:end - top] > 16)
        blocked = np.asarray(selected)
        sample = np.asarray(frames[:, y:end], np.float32).copy()
        sample[blocked] = np.nan
        holes[y:end] = blocked.all(0)
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', RuntimeWarning)
            median = np.nanmedian(sample, axis=0)
        plate[y:end] = np.uint8(np.nan_to_num(median))
    return diffuse(plate, holes), holes


def build(clip, start, end, out_file, samples=48, matte_pattern=None):
    if not 2 <= samples <= MAX_SAMPLES:
        raise ValueError('plate: --samples must be 2–64')
    if not 0 <= start < end:
        raise ValueError('plate: require 0 <= --in < --out')
    info = media.probe(clip)
    video = info['video']
    if not video or info['duration'] <= 0:
        raise ValueError('plate: input must be a video clip with a positive duration')
    try:
        fps = float(Fraction(video['fps_str']))
    except (ValueError, ZeroDivisionError, TypeError):
        raise ValueError('plate: source needs a valid frame rate')
    if fps <= 0:
        raise ValueError('plate: source needs a positive frame rate')
    w, h = video['width'], video['height']
    if matte_pattern and video.get('variable_frame_rate'):
        raise ValueError('plate: source-aligned mattes need a constant-frame-rate proxy')
    # A 1080-wide production plate bounds decode and sample-spool size; source aspect is preserved.
    scale = min(1, 1080 / w, 1920 / h)
    w, h = round(w * scale), round(h * scale)
    first = math.ceil(start * fps - 1e-7)
    last = math.ceil(end * fps - 1e-7) - 1
    if last - first < 1:
        raise ValueError('plate: span must contain at least two source frames')
    indices = np.unique(np.rint(np.linspace(first, last, min(samples, last - first + 1))).astype(int))
    samples = len(indices)
    positions = indices / fps
    if end > info['duration'] + .05:
        raise ValueError('plate: requested span exceeds the clip duration')
    target = Path(out_file)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='studio-plate-') as tmp:
        root = Path(tmp)
        frames = np.memmap(root / 'frames.bin', mode='w+', dtype=np.uint8, shape=(samples, h, w, 3))
        masks = np.memmap(root / 'masks.bin', mode='w+', dtype=np.uint8, shape=(samples, h, w))
        names = []
        for k, t in enumerate(positions):
            result = subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-ss', str(max(0, t - .25 / fps)), '-i', clip,
                                     '-frames:v', '1', '-vf', 'scale=%d:%d' % (w, h), '-pix_fmt', 'rgb24',
                                     '-f', 'rawvideo', '-'], capture_output=True, check=True)
            if len(result.stdout) != w * h * 3:
                raise ValueError('plate: could not sample frame at %.3f s' % t)
            frames[k] = np.frombuffer(result.stdout, np.uint8).reshape(h, w, 3)
            name = root / ('%04d.png' % k)
            Image.fromarray(frames[k]).save(name)
            names.append(str(name))
        if not matte_pattern:
            (root / 'matte').mkdir()
            subprocess.run([media.seg_exe(), str(root / 'matte'), *names], check=True, capture_output=True)
        for k, t in enumerate(positions):
            path = Path(matte_pattern % (int(indices[k]) + 1)) if matte_pattern else root / 'matte' / ('%04d.png' % k)
            if not path.exists():
                raise ValueError('plate: missing sampled matte ' + str(path))
            masks[k] = np.asarray(ImageOps.fit(Image.open(path).convert('L'), (w, h), Image.BILINEAR))
        camera = []
        image, holes = recover(frames, masks, dilate=max(1, round(w * .003)), camera_report=camera)
        Image.fromarray(image).save(target)
        hole_file = target.with_name(target.stem + '.holes.png')
        Image.fromarray(np.uint8(holes) * 255).save(hole_file)
        report = dict(
            source=str(Path(clip).resolve()), span_s=[start, end], samples=samples, width=w, height=h,
            hole_share=float(holes.mean()), holes=str(hole_file), camera_limit_px=3, camera_samples=camera,
            sample_storage_bytes=frames.nbytes + masks.nbytes, strip_rows=STRIP_ROWS,
            warning='More than 2% of the plate was never observed; diffusion is approximate, not recovered detail.'
            if holes.mean() > .02 else None)
        target.with_suffix('.json').write_text(json.dumps(report, indent=2) + '\n')
        frames._mmap.close()
        masks._mmap.close()
    return report
