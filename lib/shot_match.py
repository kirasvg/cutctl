"""Pinned still-sample colour proposals; deliberately no edit mutation or acceptance."""
import hashlib
import io
import json
import re
from pathlib import Path

import numpy as np
import PIL
from PIL import Image
from . import grading

QUANTILES = [0., .1, .25, .5, .75, .9, 1.]
CONTRACT = {'version': 1, 'domain': grading.DOMAIN,
            'selection': 'explicit opaque RGB PNG sample files, required SHA-256 pins',
            'sampling': 'origin-aligned grid; independent ceil(width/128), ceil(height/128) strides; no resize',
            'fit': 'linear quantiles at 0,.1,.25,.5,.75,.9,1; internal pairs plus fixed (0,0),(1,1)',
            'scope': 'proposal only; no automatic edit, acceptance, semantic or managed colour match'}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def sample(path, pin):
    if not isinstance(pin, str) or not re.fullmatch('[0-9a-f]{64}', pin):
        raise ValueError('sample SHA-256 must be 64 lowercase hexadecimal characters')
    path = Path(path).expanduser().resolve()
    # Read once: pin and decode the same bytes, including if the pathname changes.
    with path.open('rb') as stream:
        data = stream.read(32 * 1024 * 1024 + 1)
    if len(data) > 32 * 1024 * 1024:
        raise ValueError('sample exceeds 32 MiB limit')
    if digest(data) != pin:
        raise ValueError('sample SHA-256 mismatch: ' + str(path))
    try:
        opened = Image.open(io.BytesIO(data))
    except Image.DecompressionBombError as exc:
        raise ValueError('sample exceeds safe decoded image dimensions') from exc
    with opened as im:
        if im.format != 'PNG' or im.mode != 'RGB' or im.info.get('transparency') is not None:
            raise ValueError('sample must be an opaque RGB PNG; no implicit mode conversion')
        if getattr(im, 'n_frames', 1) != 1:
            raise ValueError('sample must be a single still image, not animated PNG')
        if im.info.get('icc_profile') or im.getexif().get(274, 1) != 1:
            raise ValueError('ICC profiles and EXIF orientation require an explicitly prepared sample')
        w, h = im.size
        if w * h > 4096 * 4096 or min(w, h) < 8:
            raise ValueError('sample needs dimensions >=8 and <=16777216 pixels')
        im.load()
        sx, sy = (w + 127) // 128, (h + 127) // 128
        pixels = np.asarray(im)[::sy, ::sx].copy()
    if pixels.shape[0] * pixels.shape[1] < 64:
        raise ValueError('sample grid needs at least 64 pixels')
    return pixels.astype(np.float64) / 255., {
        'path': str(path), 'sha256': pin, 'bytes': len(data), 'width': w, 'height': h,
        'stride_xy': [sx, sy], 'origin_xy': [0, 0], 'sample_shape': list(pixels.shape),
        'sample_rgb8_sha256': digest(pixels.tobytes()),
        'interpretation': 'raw encoded RGB code values; PNG colour tags not converted'}


def quantiles(image):
    # Linear is the documented default in both older and current NumPy; versions are pinned in the report.
    return np.quantile(image.reshape(-1, 3), QUANTILES, axis=0)


def clipping(image):
    return {'zero_fraction_rgb': np.mean(image <= 0, axis=(0, 1)).tolist(),
            'one_fraction_rgb': np.mean(image >= 1, axis=(0, 1)).tolist()}


def fit(source, reference):
    """Internal bounded float reference; caller supplies loaded samples, never an edit."""
    for image in (source, reference):
        if image.ndim != 3 or image.shape[-1] != 3 or not np.isfinite(image).all() or np.any((image < 0) | (image > 1)):
            raise ValueError('fit needs finite HxWx3 samples in [0,1]')
    sq, rq = quantiles(source), quantiles(reference)
    before = float(np.mean(np.abs(sq - rq)))
    diagnostics = {'quantile_levels': QUANTILES, 'source_quantiles_rgb': sq.tolist(),
                   'reference_quantiles_rgb': rq.tolist(), 'before_quantile_mae': before,
                   'source_clipping': clipping(source), 'reference_clipping': clipping(reference)}
    effect = {'type': 'grade_curves', 'domain': grading.DOMAIN}
    reasons = []
    for channel, name in enumerate(('red', 'green', 'blue')):
        x, y = sq[1:-1, channel], rq[1:-1, channel]
        if sq[-2, channel] - sq[1, channel] < .05 or rq[-2, channel] - rq[1, channel] < .05:
            reasons.append(name + ': insufficient 10..90% contrast')
            continue
        points = np.vstack(([0., 0.], np.column_stack((x, y)), [1., 1.]))
        spacing = np.diff(points[:, 0])
        if np.any(spacing < 1e-6):
            reasons.append(name + ': duplicate or endpoint sample knots')
            continue
        slopes = np.diff(points[:, 1]) / spacing
        if np.any((slopes < .25) | (slopes > 4)):
            reasons.append(name + ': slope outside conservative .25..4 guard')
            continue
        effect[name] = points.tolist()
    if reasons:
        return None, diagnostics, reasons
    grading.validate_tone(effect)
    adjusted = grading.tone(source, **{k: effect[k] for k in ('red', 'green', 'blue')})
    aq = quantiles(adjusted)
    after = float(np.mean(np.abs(aq - rq)))
    contrast = (aq[-2] - aq[1]) / (sq[-2] - sq[1])
    clip = clipping(adjusted)
    diagnostics.update(after_quantile_mae=after, adjusted_clipping=clip,
                       contrast_ratio_10_90_rgb=contrast.tolist(),
                       structure='strictly increasing per-channel curves; spatial coordinates unchanged; no semantic guarantee')
    for key in clip:
        if np.any(np.asarray(clip[key]) > np.asarray(diagnostics['source_clipping'][key]) + .005):
            reasons.append('new endpoint clipping exceeds .005 fraction')
    if np.any((contrast < .5) | (contrast > 2)):
        reasons.append('10..90% contrast ratio outside .5..2 guard')
    if after > before + 1e-12:
        reasons.append('quantile error increased')
    return (None if reasons else effect), diagnostics, reasons


def propose(source, reference, source_sha256, reference_sha256, domain):
    if domain != grading.DOMAIN:
        raise ValueError('explicit domain must be encoded_rgb_v1; no automatic colour conversion')
    src, src_meta = sample(source, source_sha256)
    ref, ref_meta = sample(reference, reference_sha256)
    effect, diagnostics, reasons = fit(src, ref)
    report = {'schema': 'studio.shot-match/1', 'status': 'needs-review' if effect else 'refused',
              'contract': CONTRACT, 'versions': {'numpy': np.__version__, 'pillow': PIL.__version__},
              'source': src_meta, 'reference': ref_meta, 'proposal': effect,
              'diagnostics': diagnostics, 'refusals': reasons,
              'review_required': ['Confirm these exact exported samples represent the intended shots and input FX stage.',
                                  'Check intent, subjects/skin, clipping and appearance on other frames; statistics can match different scenes.',
                                  'Preview the explicit effect before choosing to apply it. No automatic acceptance or edit mutation.']}
    report['proposal_sha256'] = digest(canonical(effect).encode()) if effect else None
    report['report_sha256'] = digest(canonical(report).encode())
    return report


def health():
    ramp = np.linspace(.05, .95, 256).reshape(16, 16, 1) * np.ones((1, 1, 3))
    effect, diagnostics, reasons = fit(ramp, ramp)
    return {'status': 'fixture-proposal-pass' if effect and not reasons and diagnostics['after_quantile_mae'] < 1e-14 else 'fixture-proposal-fail',
            'method': 'in-process neutral ramp fit', 'scope': 'numeric proposal only; no semantic or human appearance acceptance'}
