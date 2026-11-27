"""Compile the bounded two-picture-track edit into the existing shot engine."""
from bisect import bisect_right
from fractions import Fraction
import math
from pathlib import Path
import re

from . import interchange as I

SCHEMA = 'studio.picture-tracks/1'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def shape(value, fields):
    return isinstance(value, dict) and set(value) == set(fields.split())


def compile_edit(document, base):
    require(isinstance(document, dict) and
            {'schema', 'canvas', 'frames', 'sources', 'tracks'} <= document.keys() and
            not document.keys() - {'schema', 'canvas', 'frames', 'sources', 'tracks', 'audio'} and
            document['schema'] == SCHEMA,
            'Expected the bounded two-picture-track document')
    canvas = document['canvas']
    require(shape(canvas, 'width height fps'), 'Expected explicit canvas dimensions and fps')
    width, height, fps = (canvas[field] for field in ('width', 'height', 'fps'))
    require(all(type(v) is int for v in (width, height, fps)) and
            2 <= width <= 1920 and 2 <= height <= 1920 and width % 2 == height % 2 == 0 and
            width * height <= 2073600 and 1 <= fps <= 60, 'Unsupported canvas')
    total = document['frames']
    require(type(total) is int and 1 <= total <= 30 * fps, 'Timeline must be positive and at most 30 seconds')
    sources = document['sources']
    require(isinstance(sources, dict) and len(sources) <= 8, 'Expected at most eight sources')
    require(all(isinstance(v, str) and v for v in sources.values()), 'Source paths must be nonempty strings')
    tracks = document['tracks']
    require(isinstance(tracks, list) and len(tracks) == 2, 'Exactly two ordered picture tracks required')
    used_ids = set()
    media = {}

    def check_id(value):
        require(isinstance(value, str) and re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}', value)
                and value not in used_ids, 'Expected unique explicit track and item identities')
        used_ids.add(value)

    def read_track(track, top):
        require(shape(track, 'id items'), 'Unknown track attributes or nesting')
        check_id(track['id'])
        items = track['items']
        require(isinstance(items, list) and 1 <= len(items) <= 12, 'Track must have 1 to 12 clip/gap items')
        at = 0
        starts = []
        for item in items:
            require(isinstance(item, dict), 'Track items must be objects')
            kind = item.get('kind')
            fields = 'id kind frames' if kind == 'gap' else 'id kind frames source source_frame'
            if kind == 'clip' and top:
                fields += ' opacity'
            require(kind in ('gap', 'clip') and shape(item, fields), 'Expected a strict flat clip or gap')
            check_id(item['id'])
            frames = item['frames']
            require(type(frames) is int and 0 < frames <= total - at, 'Item overruns timeline or has invalid duration')
            starts.append(at)
            at += frames
            if kind == 'gap':
                continue
            key = item['source']
            require(isinstance(key, str) and key in sources, 'Unknown clip source')
            start = item['source_frame']
            require(type(start) is int and start >= 0, 'Expected a nonnegative source frame')
            if top:
                opacity = item['opacity']
                require(type(opacity) in (int, float) and 0 <= opacity <= 1, 'Opacity must be between zero and one')
            if key not in media:
                path = I.absolute(sources[key], base)
                require(path.is_file() and path.stat().st_size <= 128 * 1024**2,
                        'Source must be an existing file up to 128 MiB')
                proof = I.source_info(path)
                rate = Fraction(proof['rate']['num'], proof['rate']['den'])
                require(rate == fps and not proof['rotation'] and
                        (proof['width'], proof['height']) == (width, height),
                        'Source must match canvas and CFR with zero rotation')
                media[key] = proof
            require(start + frames <= media[key]['frames'], 'Clip exceeds source handles')
        require(at == total, 'Track must explicitly cover the project, including all gaps')
        return starts, items

    indexed = [read_track(track, index == 1) for index, track in enumerate(tracks)]
    boundaries = sorted({total}.union(*(set(starts) for starts, _ in indexed)))
    shots = []
    mappings = []
    for index, (lo, hi) in enumerate(zip(boundaries, boundaries[1:])):
        shot_id = 'b2_span_%d' % index
        shot = {'id': shot_id, 'name': 'Track span %d' % (index + 1), 'frames': hi - lo}
        items = []
        for starts, track_items in indexed:
            i = bisect_right(starts, lo) - 1
            item = track_items[i]
            source_frame = item['source_frame'] + lo - starts[i] if item['kind'] == 'clip' else None
            items.append((item, source_frame))
        (bottom, bottom_frame), (top, top_frame) = items
        if bottom_frame is None:
            shot['background'] = {'color': '#000000'}
        else:
            shot.update(source=bottom['source'], in_s=bottom_frame / fps, keep_audio=False)
        if top_frame is not None:
            shot['layers'] = [{'id': shot_id + '_top', 'type': 'panel', 'source': top['source'],
                               'box': [0, 0, 1, 1], 'in_s': top_frame / fps, 'opacity': top['opacity']}]
        shots.append(shot)
        mappings.append({'frames': [lo, hi], 'shot_id': shot_id, 'bottom': bottom['id'], 'top': top['id'],
                         'bottom_source_frame': bottom_frame, 'top_source_frame': top_frame})
    edit = {'canvas': canvas, 'profile': 'neutral', 'seed': 1,
            'sources': {key: value['path'] for key, value in media.items()}, 'shots': shots}
    if 'audio' in document:
        from . import audio_edits
        audio = document['audio']
        require(isinstance(audio, dict) and not audio.keys() - {'clips', 'target_lufs'},
                'Track audio accepts only absolute PCM clips and a master target')
        target = audio.get('target_lufs', -20)
        require(type(target) in (int, float) and math.isfinite(target) and -70 <= target <= -5,
                'Track audio target_lufs must be in [-70, -5]')
        clips = audio.get('clips', [])
        require(isinstance(clips, list), 'Track audio clips must be a list')
        for cue in clips:
            require(isinstance(cue, dict), 'Expected an audio clip object')
            check_id(cue.get('id'))
            require(not re.fullmatch(r'b2_span_\d+(?:_top)?', cue['id']),
                    'Audio clip ID collides with the compiled picture namespace')
            key = cue.get('source')
            require(isinstance(key, str) and key in sources, 'Unknown audio clip source')
            edit['sources'][key] = str(I.absolute(sources[key], base))
        edit['audio'] = audio
        try:
            audio_edits.clip_model(edit, base, total)
        except OSError as exc:
            raise ValueError('Cannot read PCM audio clip source') from exc
    return edit, {'spans': mappings, 'sources': media, 'frames': total}


def document_schema():
    def object_schema(properties, required=None):
        return {'type': 'object', 'properties': properties,
                'required': list(properties) if required is None else required,
                'additionalProperties': False}

    def integer(minimum, maximum):
        return {'type': 'integer', 'minimum': minimum, 'maximum': maximum}

    def items(schema, minimum, maximum):
        return {'type': 'array', 'items': schema, 'minItems': minimum, 'maxItems': maximum}

    id_schema = {'type': 'string', 'pattern': '^[A-Za-z][A-Za-z0-9_-]{0,63}$'}
    string = {'type': 'string', 'minLength': 1}
    duration = integer(1, 1800)
    fields = {'id': id_schema, 'kind': {'const': 'gap'}, 'frames': duration}
    gap = object_schema(fields)
    clip = dict(fields, kind={'const': 'clip'}, source=string, source_frame={'type': 'integer', 'minimum': 0})
    upper = dict(clip, opacity={'type': 'number', 'minimum': 0, 'maximum': 1})
    def track(fields):
        return object_schema({'id': id_schema, 'items': items({'oneOf': [gap, object_schema(fields)]}, 1, 12)})

    def number(lo, hi):
        return {'type': 'number', 'minimum': lo, 'maximum': hi}

    cue = object_schema({'id': id_schema, 'source': string, 'frame': integer(0, 1799),
                         'in_s': number(0, 120), 'dur_s': number(0, 30),
                         'gain_db': number(-96, 24), 'fade_s': number(0, .1)}, ['id', 'source', 'dur_s'])
    return object_schema({
        'schema': {'const': SCHEMA},
        'canvas': object_schema({'width': integer(2, 1920), 'height': integer(2, 1920), 'fps': integer(1, 60)}),
        'frames': duration,
        'sources': {'type': 'object', 'maxProperties': 8, 'additionalProperties': string},
        'tracks': {'type': 'array', 'prefixItems': [track(clip), track(upper)], 'minItems': 2, 'maxItems': 2},
        'audio': object_schema({'clips': items(cue, 0, 8), 'target_lufs': number(-70, -5)}, []),
    }, ['schema', 'canvas', 'frames', 'sources', 'tracks'])


def health():
    doc = {'schema': SCHEMA, 'canvas': {'width': 96, 'height': 64, 'fps': 25}, 'frames': 3, 'sources': {},
           'tracks': [{'id': 'lower', 'items': [{'id': 'a', 'kind': 'gap', 'frames': 3}]},
                      {'id': 'upper', 'items': [{'id': 'b', 'kind': 'gap', 'frames': 1},
                                                {'id': 'c', 'kind': 'gap', 'frames': 2}]}]}
    edit, report = compile_edit(doc, Path('.'))
    spans = [row['frames'] for row in report['spans']]
    return {'status': 'fixture-plan-pass' if spans == [[0, 1], [1, 3]] and all(
            shot.get('background', {}).get('color') == '#000000' for shot in edit['shots']) else 'fixture-plan-fail',
            'scope': 'double-gap span compiler', 'spans': spans}
