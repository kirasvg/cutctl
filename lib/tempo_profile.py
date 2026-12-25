"""First positively gated document profile for the exact step-tempo clock."""
from fractions import Fraction
import re
from . import tempo, tempo_words, tempo_score, tempo_chords

SHOT = {'id', 'name', 'note', 'frames', 'beats', 'source', 'in_s', 'focus', 'keep_audio', 'background', 'fx', 'post', 'layers'}
TOP = {'schema', 'title', 'canvas', 'tempo_map', 'seed', 'profile', 'platform', 'sources', 'shots', 'audio'}
CONTRACT = {'profile': 'plain-cuts-v1', 'beat_unit': 'quarter note',
            'beat_shots': 'ideal beat cursor; cumulative half-even frame boundaries',
            'frame_shots': 'exact frame length, then inverse re-anchor at actual end frame',
            'attachments': 'muted source cuts; static absolute-time music only; no beat-following audio',
            'operations': 'all OEP apply profiles refuse; no automatic map changes or protection migration',
            'scope': 'plain cuts, bounded grade exposure, or one static Inter ASCII word layer; no nested/recipes/captions/score/retiming/transitions',
            'grade_profile': 'cuts-grade-pulse-v1; one grade exposure in fx OR post; optional local window',
            'pulse': 'edit-zero beat ticks, cumulative half-even boundaries, frame-age decay; never re-trigger at cuts/windows',
            'word_profile': tempo_words.CONTRACT, 'score_profile':tempo_score.CONTRACT, 'chord_profile':tempo_chords.CONTRACT, 'duration_limit_s':120}


def require(condition, message):
    if not condition:
        raise ValueError('tempo_map plain-cuts-v1: ' + message)


def exposure_effect(shot, length, clock, fps):
    """Positive gate: do not accidentally enable another beat/animation consumer."""
    fields = [name for name in ('fx', 'post') if name in shot]
    require(len(fields) <= 1, 'at most one grade exposure in fx OR post')
    if not fields:
        return False
    chain = shot[fields[0]]
    require(isinstance(chain, list) and len(chain) == 1 and isinstance(chain[0], dict), 'grade chain needs exactly one effect')
    effect = chain[0]
    require(effect.get('type') == 'grade' and 'exposure' in effect and not set(effect) - {'type', 'id', 'exposure', 'from_frame', 'to_frame'},
            'only grade exposure with optional id/from_frame/to_frame is enabled')
    start, end = effect.get('from_frame', 0), effect.get('to_frame', length)
    require(type(start) is int and type(end) is int and 0 <= start < end <= length, 'grade window must be nonempty and inside the shot')
    value = effect['exposure']
    if not isinstance(value, dict):
        require(type(value) in (int, float) and .25 <= value <= 2.25, 'static exposure must be finite in .25..2.25')
        return True
    require(set(value) == {'base', 'pulse', 'decay', 'every'}, 'exposure pulse requires exactly base/pulse/decay/every')
    for name, lo, hi in (('base', .25, 2), ('pulse', 0, .25), ('decay', 1, 240), ('every', .25, 64)):
        require(type(value[name]) in (int, float) and lo <= value[name] <= hi, name + ' is outside its finite mapped pulse range')
    for bpm in clock._bpms:
        seconds = tempo.number(value['every'], 'every', positive=True) * 60 / bpm
        require(seconds >= Fraction(1, 2) and seconds * fps >= 2, 'mapped exposure pulse needs >=.5 s and >=2 frames per tick interval in every segment')
    return True


FRAME_TIMED = 'frame-timed-v1'
NESTED = ('panel', 'group', 'clone')


def follows_beat(node):
    """True if a value or layer steps on the beat (a pulse with no period of its own, a word cycle, a recipe)."""
    if isinstance(node, dict):
        if node.get('type') == 'caption':
            return False                    # timed by the speech
        return ('pulse' in node and not node.get('period')) or 'words' in node or 'recipe' in node or any(map(follows_beat, node.values()))
    return isinstance(node, list) and any(map(follows_beat, node))


def _pulses(node, name=''):
    """Every mapped pulse in a value, with the name of the control it drives."""
    if isinstance(node, dict):
        if 'pulse' in node and not node.get('period'):
            yield name, node
        for key, value in node.items():
            yield from _pulses(value, key)
    elif isinstance(node, list):
        for value in node:
            yield from _pulses(value, name)


def safe_pulse(name, value, clock, fps):
    for key, lo, hi in (('every', .25, 64), ('decay', .5, 240)):
        n = value.get(key, 1 if key == 'every' else 2.5)
        require(type(n) in (int, float) and lo <= n <= hi, 'a pulse needs %s from %g to %g' % (key, lo, hi))
    for bpm in clock._bpms:
        seconds = tempo.number(value.get('every', 1), 'every', positive=True) * 60 / bpm
        require(seconds * fps >= 2, 'a pulse needs at least two frames between beats in every part of the map')
        require(name not in ('exposure', 'brightness') or seconds >= Fraction(1, 2), 'a brightness pulse needs at least half a second between beats (flashing)')


def frame_timed(document, loaded, reason):
    """The wider profile: the map sets shot lengths, and everything else is timed in frames or seconds, so the edit
    is the same edit as one with those frame counts written out. Pulses follow the map in a shot's own effects and
    layers. Whatever would have to guess a beat is refused, with the reason the strict profile gave."""
    clock = tempo.TempoMap(document['tempo_map'])
    require('bpm' not in document, 'use bpm or tempo_map, not both')
    fps = document.get('canvas', {}).get('fps')
    require(type(fps) is int and 1 <= fps <= 120, 'integer fps in 1..120 required')
    shots = document.get('shots')
    require(isinstance(shots, list) and 1 <= len(shots) <= 256 and all(isinstance(s, dict) for s in shots), '1..256 shots required')
    cursor, end, rows, lengths, pulses = Fraction(0), 0, [], [], False
    for i, shot in enumerate(shots):
        authored = 'beats' in shot
        require(authored or 'frames' in shot, 'each shot needs exactly one of beats or frames')
        require(not (authored and 'frames' in shot and not loaded), 'authored beats and frames are mutually exclusive')
        start, start_beat = end, cursor
        if authored:
            cursor += tempo.number(shot['beats'], 'shot beats', positive=True)
            end = clock.frame_at_beat(cursor, fps)
        else:
            count = len(shot['frames']) if isinstance(shot['frames'], list) else shot['frames']
            require(type(count) is int and count > 0, 'frames must be a positive integer')
            end += count
            cursor = clock.beat_at_frame(end, fps)
        require(end > start, 'zero-frame shot; no rounding/freeze fallback')
        require(not loaded or shot.get('frames') == end - start, 'stale or altered compiled frame count')
        for key, value in shot.items():
            open_parts = key in ('fx', 'post', 'layers') and isinstance(value, list)
            for item in value if open_parts else [value]:
                layered = isinstance(item, dict)
                if key in ('recipe', '_recipe') or (layered and ('words' in item and item.get('type') != 'caption' or 'recipe' in item)):
                    raise ValueError(reason)
                if follows_beat(item):
                    if not open_parts or (key == 'layers' and item.get('type') in NESTED):
                        raise ValueError(reason)
                    pulses = True
                    for name, pulse in _pulses(item):
                        safe_pulse(name, pulse, clock, fps)
        rows.append({'shot_index': i, 'shot_id': shot.get('id'), 'timing': 'beats' if authored else 'frames',
                     'start_frame': start, 'end_frame': end, 'start_beat': str(start_beat), 'end_beat': str(cursor),
                     'end_rounding_frames': str(Fraction(end) - clock.seconds_at_beat(cursor) * fps)})
        lengths.append(end - start)
    require(Fraction(end, fps) <= 600, 'mapped timeline exceeds ten minutes')
    manifest = {'profile': FRAME_TIMED, 'fps': fps, 'shots': rows, 'total_frames': end,
                'attachment_policy': 'everything but shot lengths, pulses, drums and chords is timed in frames or seconds',
                'operations': CONTRACT['operations']}
    if pulses:
        manifest['pulse_clock'] = CONTRACT['pulse']
    for name, module in (('score', tempo_score), ('chords', tempo_chords)):
        part = module.schedule(document, clock, end)
        if part is not None:
            manifest[name] = part
    return lengths, manifest


def compile(document, loaded=False):
    """The strict profiles when they fit (with their own guarantees), the wider frame-timed one otherwise."""
    try:
        return _strict(document, loaded)
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        return frame_timed(document, loaded, str(exc))


def _strict(document, loaded=False):
    allowed = TOP | ({'_beat', '_caption_notes', '_edit_dir', '_tempo'} if loaded else {'_edit_dir'})
    require(not set(document) - allowed, 'unsupported top-level fields: ' + ', '.join(sorted(set(document) - allowed)))
    clock = tempo.TempoMap(document['tempo_map'])
    canvas = document.get('canvas', {})
    require(type(canvas.get('fps')) is int and 1 <= canvas['fps'] <= 120, 'integer fps in 1..120 required')
    fps = canvas['fps']
    shots = document.get('shots')
    require(isinstance(shots, list) and 1 <= len(shots) <= 256, '1..256 shots required')
    audio = document.get('audio', {})
    require(isinstance(audio, dict) and not set(audio) - {'music', 'target_lufs', 'drums', 'chords'}, 'only absolute music, bounded drums/pad chords and target_lufs audio fields supported')
    if 'target_lufs' in audio:
        require(type(audio['target_lufs']) in (int, float) and -70 <= audio['target_lufs'] <= 0,
                'target_lufs must be a finite static number in -70..0')
    if 'music' in audio:
        music = audio['music']
        require(isinstance(music, dict) and 'file' in music and not set(music) - {'file', 'in_s', 'start_s', 'gain_db'}, 'music requires file and static in_s/start_s/gain_db only')
        require(isinstance(music['file'], str) and bool(music['file']), 'music file must be a nonempty path')
        for key in ('in_s', 'start_s'):
            tempo.number(music.get(key, 0), 'music ' + key)
        gain = music.get('gain_db', 0)
        require(type(gain) in (int, float) and -96 <= gain <= 24, 'music gain_db must be finite in -96..24')
    cursor, end = Fraction(0), 0
    rows, lengths, graded, word_layers = [], [], False, []
    for i, shot in enumerate(shots):
        require(isinstance(shot, dict) and not set(shot) - SHOT, 'shot %d has unsupported fields' % (i + 1))
        beat_authored = 'beats' in shot
        require(beat_authored or 'frames' in shot, 'each shot needs exactly one of beats or frames')
        require(not (beat_authored and 'frames' in shot and not loaded), 'authored beats and frames are mutually exclusive')
        start, start_beat = end, cursor
        if beat_authored:
            cursor += tempo.number(shot['beats'], 'shot beats', positive=True)
            end = clock.frame_at_beat(cursor, fps)
        else:
            require(type(shot['frames']) is int and shot['frames'] > 0, 'frames must be a positive integer')
            end += shot['frames']
            cursor = clock.beat_at_frame(end, fps)
        length = end - start
        require(0 < length <= 10000 and end <= 10000, 'zero-frame shot or >10000-frame timeline; no rounding/freeze fallback')
        if loaded:
            require(shot.get('frames') == length, 'stale or altered compiled frame count')
        graded = exposure_effect(shot, length, clock, fps) or graded
        if tempo_words.validate(shot,length,clock,canvas):
            require(len(word_layers)<16, 'at most 16 word layers per edit')
            layer=shot['layers'][0]
            spans=tempo_words.intervals(layer,clock,fps,start,length)
            word_layers.append({'shot_index':i,'layer_id':layer.get('id'),'timing_only':True,
                                'intervals':[{k:v for k,v in r.items() if k not in ('measured_frames','readable_frames','readable_start','readable_end')} for r in spans]})
        require(shot.get('keep_audio', False) is False, 'source audio must be explicitly/implicitly muted; no implicit audio removal')
        require(('source' in shot) != ('background' in shot), 'each shot needs exactly one source or background')
        if 'source' in shot:
            require(isinstance(shot['source'], str) and bool(shot['source']), 'source must name one source key')
            tempo.number(shot.get('in_s', 0), 'source in_s')
            focus = shot.get('focus', [.5, .5])
            require(isinstance(focus, list) and len(focus) == 2 and
                    all(type(v) in (int, float) and 0 <= v <= 1 for v in focus), 'focus must be a static [x,y] pair in [0,1]')
        if 'background' in shot:
            background = shot['background']
            require(isinstance(background, dict) and set(background) == {'color'} and isinstance(background['color'], str)
                    and re.fullmatch('#[0-9a-fA-F]{6}', background['color']) is not None, 'background must be a static #rrggbb colour')
            require(not {'in_s', 'focus', 'keep_audio'} & set(shot), 'source controls require a source')
        rows.append({'shot_index': i, 'shot_id': shot.get('id'), 'timing': 'beats' if beat_authored else 'frames',
                     'start_frame': start, 'end_frame': end, 'start_beat': str(start_beat), 'end_beat': str(cursor),
                     'end_rounding_frames': str(Fraction(end) - clock.seconds_at_beat(cursor) * fps)})
        lengths.append(length)
    require(Fraction(end,fps)<=120, 'mapped timeline exceeds 120-second audio bus memory bound')
    score=tempo_score.schedule(document,clock,end)
    chords=tempo_chords.schedule(document,clock,end)
    manifest = {'profile': 'cuts-grade-pulse-v1' if graded else CONTRACT['profile'], 'fps': fps, 'shots': rows, 'total_frames': end,
                'attachment_policy': CONTRACT['attachments'], 'operations': CONTRACT['operations']}
    if graded:
        manifest['pulse_clock'] = CONTRACT['pulse']
    if word_layers:
        manifest.update(profile='cuts-words-v1',word_clock=tempo_words.CONTRACT,word_layers=word_layers)
    if score is not None:
        manifest['score'] = score
        manifest['attachment_policy'] = 'muted sources; static absolute music; mapped beat-clock drum onsets; no map mutations'
    if chords is not None:
        manifest['chords'] = chords
        manifest['attachment_policy'] = 'muted sources; absolute music; mapped drums and pad/bell/pluck chords; no map mutations'
    return lengths, manifest


def prepare(document):
    lengths, manifest = compile(document)
    for shot, count in zip(document['shots'], lengths):
        if not isinstance(shot.get('frames'), list):      # a list of exact source frames is already its length
            shot['frames'] = count
    document['_tempo'] = manifest


def check(document, err):
    try:
        _, expected = compile(document, loaded=True)
        require(document.get('_tempo') == expected, 'stale or missing timing manifest; reload authored document')
    except (ValueError, TypeError, KeyError) as exc:
        err(str(exc))


def handles(document, probes, err):
    """Use the already-established packet-CFR proof, not container duration guesses."""
    from . import footage, interchange
    if document.get('_tempo', {}).get('profile') == FRAME_TIMED:
        return          # the ordinary footage checks apply, as they would to written-out frame counts
    fps = document['canvas']['fps']
    proofs = {}
    for shot in document['shots']:
        key = shot.get('source')
        if key not in document.get('sources', {}) or key not in probes:
            continue  # ordinary check reports missing files/keys
        path = document['sources'][key]
        try:
            value = shot.get('in_s', 0)
            start = tempo.number(value, 'source in_s') * fps
            require(start.denominator == 1 and Fraction('%g' % value) == start / fps,
                    'in_s must be frame-aligned and exact through the current decoder seek format')
            if footage.is_photo(path):
                require(start == 0, 'still samples require in_s zero')
                continue
            if path not in proofs:
                proofs[path] = interchange.source_info(path)
            source = proofs[path]
            require(Fraction(source['rate']['num'], source['rate']['den']) == fps, 'source must have matching verified CFR')
            require(start + shot['frames'] <= source['frames'], 'shot exceeds verified source handles (freeze forbidden)')
        except (ValueError, KeyError, TypeError, ZeroDivisionError) as exc:
            err(str(exc))


def map_schema():
    return {'type': 'array', 'minItems': 1, 'maxItems': 256, 'items': {
        'type': 'object', 'required': ['beat', 'bpm'], 'additionalProperties': False,
        'properties': {'beat': {'type': 'number', 'minimum': 0}, 'bpm': {'type': 'number', 'exclusiveMinimum': 0}}}}


def document_schema():
    return {'not': {'required': ['bpm']}, 'properties': {
        'canvas': {'properties': {'fps': {'type': 'integer', 'minimum': 1, 'maximum': 120}}},
        'shots': {'maxItems': 256, 'items': {
            'not': {'required': ['recipe']},
            'oneOf': [{'required': ['beats'], 'not': {'required': ['frames']}}, {'required': ['frames'], 'not': {'required': ['beats']}}]}},
        'audio': {'properties': {'drums': tempo_score.drums_schema(), 'chords': tempo_chords.chords_schema()}}}}


def exposure_schema():
    pulse = {'type':'object','required':['base','pulse','decay','every'],'additionalProperties':False,
             'properties': {name:{'type':'number','minimum':lo,'maximum':hi} for name,lo,hi in
                            (('base',.25,2),('pulse',0,.25),('decay',1,240),('every',.25,64))}}
    return {'type':'object','required':['type','exposure'],'additionalProperties':False,
            'properties':{'type':{'const':'grade'},'id':{'type':'string'},
                          'exposure':{'oneOf':[{'type':'number','minimum':.25,'maximum':2.25},pulse]},
                          'from_frame':{'type':'integer','minimum':0},'to_frame':{'type':'integer','minimum':1}}}


def pulse_health():
    from .ease import Ctx, val
    clock = tempo.TempoMap.constant(120)
    value = {'base':1,'pulse':.2,'decay':2,'every':1}
    measured = [val(value,Ctx(0,20,g,25,None,1,1,1,tempo_clock=clock)) for g in (12,25,38)]
    return {'status':'fixture-phase-pass' if measured == [1.2]*3 else 'fixture-phase-fail',
            'measured':measured,'scope':'quantized global pulse/context arithmetic only; not render/flashing/human appearance'}


def health():
    doc = {'canvas': {'fps': 25}, 'tempo_map': [{'beat': 0, 'bpm': 120}, {'beat': 2, 'bpm': 60}],
           'shots': [{'beats': 1, 'background': {'color': '#000000'}} for _ in range(4)]}
    lengths, _ = compile(doc)
    return {'status': 'fixture-timing-pass' if lengths == [12, 13, 25, 25] else 'fixture-timing-fail',
            'frames': lengths, 'scope': 'plain-cut timing only; not decoded video/audio or aesthetic acceptance'}
