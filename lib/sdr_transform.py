"""Explicit SDR code-value conversions for patch and rendered shot inputs."""
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image

PRIMARIES = {'srgb': ((.64,.33), (.30,.60), (.15,.06)),
             'display-p3': ((.68,.32), (.265,.69), (.15,.06))}
WHITE = (.3127,.3290)


def xyz(xy):
    x, y = xy
    return np.array([x/y, 1, (1-x-y)/y], dtype=np.float64)


def rgb_to_xyz(name):
    columns = np.column_stack([xyz(xy) for xy in PRIMARIES[name]])
    return columns * np.linalg.solve(columns, xyz(WHITE))


def transform(rgb, source, working, output, exposure_stops=0, gamut='reject'):
    if (source not in PRIMARIES or working not in PRIMARIES or output not in PRIMARIES
            or gamut not in ('reject', 'clip')):
        raise ValueError('Use declared sRGB or Display P3 spaces and an explicit gamut policy')
    if type(exposure_stops) not in (int, float) or not -4 <= exposure_stops <= 4:
        raise ValueError('Exposure must be finite and in [-4,4] stops')
    if not isinstance(rgb,list) or not 1 <= len(rgb) <= 4096 or any(
        not isinstance(p,list) or len(p)!=3 or any(type(c) not in (int,float) or not 0<=c<=1 for c in p)
        for p in rgb
    ):
        raise ValueError('Expected 1–4096 normalized SDR RGB triplets')
    if source == working == output and exposure_stops == 0:
        return rgb, 0
    result = linear_convert(np.asarray(rgb, dtype=np.float64), source, working, output, exposure_stops)
    outside = int(np.count_nonzero(np.any((result < -1e-12) | (result > 1+1e-12), axis=1)))
    if outside and gamut == 'reject':
        raise ValueError(f'{outside} patch(es) outside output gamut; choose clip explicitly to clamp')
    result = np.clip(result, 0, 1)
    output_rgb = np.where(result <= .0031308, result*12.92, 1.055*result**(1/2.4)-.055)
    return output_rgb.tolist(), outside


def linear_convert(encoded, source, working, output, stops):
    linear = np.where(encoded <= .04045, encoded/12.92, ((encoded+.055)/1.055)**2.4)
    to_working, to_output = matrices(source, working, output)
    return (linear @ to_working.T * 2**stops) @ to_output.T


@lru_cache(maxsize=8)
def matrices(source, working, output):
    return (np.linalg.solve(rgb_to_xyz(working), rgb_to_xyz(source)),
            np.linalg.solve(rgb_to_xyz(output), rgb_to_xyz(working)))


EFFECT = 'grade_sdr'


def validate(effect):
    if (effect.get('source_space') not in tuple(PRIMARIES)
            or effect.get('working_space') not in tuple(PRIMARIES)
            or effect.get('output_space') != 'bt709'
            or effect.get('gamut') != 'clip'):
        raise ValueError('grade_sdr requires explicit sRGB (srgb) or display-p3 source and working spaces, bt709 output, and gamut: clip')
    stops = effect.get('exposure_stops', 0)
    if type(stops) not in (int, float) or not -4 <= stops <= 4:
        raise ValueError('grade_sdr exposure_stops must be a static number in [-4, 4]')


def render(rgb, effect):
    validate(effect)
    linear = linear_convert(rgb, effect['source_space'], effect['working_space'],
                            'srgb', effect.get('exposure_stops', 0))
    np.clip(linear, 0, 1, out=linear)
    return np.where(linear < .018, 4.5 * linear, 1.099 * linear**.45 - .099).astype(np.float32)


def check_shot(effect, shot, stage, index, sources, where, err):
    try:
        validate(effect)
        if stage != 'fx' or index != 0 or {'from_frame', 'to_frame'} & effect.keys():
            raise ValueError('grade_sdr must be the first shot FX and cover the whole shot')
        path = Path(sources.get(shot.get('source'), ''))
        if path.suffix.lower() != '.png' or not path.is_file() or path.stat().st_size > 16 * 1024**2:
            raise ValueError('grade_sdr requires one local opaque RGB PNG up to 16 MiB')
        with Image.open(path) as image:
            if (image.format != 'PNG' or image.mode != 'RGB' or 'transparency' in image.info
                    or {'icc_profile', 'gamma', 'chromaticity'} & image.info.keys()
                    or ('srgb' in image.info and effect['source_space'] != 'srgb')
                    or getattr(image, 'n_frames', 1) != 1
                    or image.width * image.height > 2_073_600):
                raise ValueError('grade_sdr requires a single opaque RGB PNG with compatible colour metadata, up to 2,073,600 pixels')
    except (ValueError, OSError, TypeError, Image.DecompressionBombError) as exc:
        err(f'{where}: {exc}')


def effect_properties():
    spaces = {'enum': list(PRIMARIES)}
    return {'source_space': spaces, 'working_space': spaces,
            'output_space': {'const': 'bt709'}, 'gamut': {'const': 'clip'},
            'exposure_stops': {'type': 'number', 'minimum': -4, 'maximum': 4}}


def health():
    got = render(np.array([[[.5, .5, .5]]], dtype=np.float32),
                 {'source_space':'srgb','working_space':'display-p3','output_space':'bt709','gamut':'clip'})
    error = abs(float(got[0,0,0]) - .4501885294)
    return {'status': 'fixture-transfer-pass' if error < 1e-6 else 'fixture-transfer-fail',
            'mid_gray_error': error, 'scope': 'one SDR transfer patch'}
