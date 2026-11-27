"""Read-only SDK-26 VT video super-resolution readiness. No model installation/processing."""
import math
from . import native

SCHEMA = 'studio.vt-upscale-probe/1'


def validate(width, height, factor=4):
    if any(type(v) is not int for v in (width, height, factor)) or not (64 <= width <= 1920 and 64 <= height <= 1080 and width % 2 == height % 2 == 0 and factor in (2, 4)):
        raise ValueError('VT video probe requires even 64..1920 x 64..1080 source and factor 2 or 4; portrait 1080x1920 is outside this profile')


def probe(width=540, height=960, factor=4):
    validate(width, height, factor)
    data, provenance = native.call('vt_upscale', ['--probe', width, height, factor], 20)
    if data.get('schema') != SCHEMA or data.get('status') not in ('probe-only', 'unavailable') or data.get('native_processing') is not False or data.get('downloads_requested') is not False:
        raise ValueError('Unexpected upscale probe response; no processing/download claim')
    if data.get('size') != [width, height] or data.get('factor') != factor or data.get('output_size') != [width * factor, height * factor]:
        raise ValueError('Upscale probe configuration mismatch')
    if data.get('input_type') != 'video' or data.get('quality') != 'normal' or data.get('revision') != 1 or type(data.get('configuration_created')) is not bool or type(data.get('processor_supported')) is not bool:
        raise ValueError('Unexpected upscale probe mode/revision')
    state = data.get('model_status')
    if state not in ('ready', 'download-required', 'downloading', 'unknown', 'not-probed'):
        raise ValueError('Unknown model-status response')
    ready = data.get('processor_supported') is True and data.get('configuration_created') is True and state == 'ready' and factor in data.get('supported_scales', []) and 1 in data.get('supported_revisions', [])
    if type(data.get('model_ready')) is not bool or data['model_ready'] != ready:
        raise ValueError('Inconsistent model readiness response')
    progress = data.get('model_fraction_available')
    if progress is not None and (type(progress) not in (int, float) or not math.isfinite(progress) or not 0 <= progress <= 1):
        raise ValueError('Invalid model download progress')
    result = dict(data, provenance=provenance, processing_implemented=False,
                  unverified=['Configuration/model state is not allocation, processing, repeatability or upscaled quality.',
                              'Model byte size and asset revision are not supplied by this probe; no download requested.',
                              'No deliver --upscale vt path is enabled; ordinary delivery remains unchanged.'])
    native.save_health('vt_upscale', 'probe-only', {'size': [width, height], 'factor': factor,
                       'model_status': state, 'model_ready': ready, 'native_processing': False,
                       'downloads_requested': False, 'processing_implemented': False})
    return result


def health():
    return native.health('vt_upscale')
