"""Transcript phrase search and explicitly selected contiguous short drafts."""
from fractions import Fraction
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unicodedata

from . import diagnostics, fsutil, interchange, workspace

SCHEMA = 'studio.shorts-proposals/1'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def path_for(value, write=False):
    path = Path(value).expanduser().absolute()
    policy = workspace.active()
    if policy is not None:
        resolved = policy.asset(path, write=write)
        require(policy.beneath(resolved, policy.root), 'Shorts paths must be inside the workspace')
    return path if write else path.resolve()


def read_json(path):
    require(path.is_file() and path.stat().st_size <= 4*1024**2, 'Expected a JSON input up to 4 MiB')
    with path.open('rb') as file:
        data = file.read(4*1024**2 + 1)
    require(len(data) <= 4*1024**2, 'JSON input exceeds 4 MiB')
    return json.loads(data), diagnostics.digest(data)


def tokens(text):
    return re.findall(r'[^\W_]+', unicodedata.normalize('NFKC', text).casefold())


def conformed_info(source, video, duration):
    """Timing for a phone or camera file as the renderer will play it: upright, SDR, at the nearest
    whole frame rate. Frames are chosen by time, so picture and sound stay together."""
    from . import conform
    conform.hdr_filters(str(source))  # refuses what can't be converted
    real, average = (Fraction(video.get(key) or '0/1') if not str(video.get(key,'0/0')).endswith('/0') else Fraction(0)
                     for key in ('r_frame_rate','avg_frame_rate'))
    rate = round(average or real)
    length = min(duration, Fraction(video.get('duration') or str(float(duration))))
    return {'sha256': fsutil.sha256_file(source), 'rate': {'num': rate, 'den': 1}, 'rotation': 0,
            'frames': int(length*rate)}


def inspect(source):
    require(source.is_file() and source.stat().st_size <= 512*1024**2,
            'Expected one source video up to 512 MiB')
    before = source.stat()
    raw = subprocess.check_output(['ffprobe','-v','error','-show_streams','-show_format',
                                   '-of','json',str(source)], timeout=20)
    metadata = json.loads(raw)
    streams = [stream for stream in metadata['streams'] if stream.get('codec_type') in ('video','audio')
               and not stream.get('disposition',{}).get('attached_pic')]
    clock = {}
    for stream in streams:  # phones add data tracks and sometimes a second (spatial) audio track
        clock.setdefault(stream['codec_type'], stream)
    require(set(clock) == {'video','audio'}, 'Shorts needs a picture and an audio stream')
    require(all(abs(Fraction(stream.get('start_time','1'))) <= Fraction(1,20) for stream in clock.values()),
            'Source must start picture and audio together at zero')
    duration = Fraction(metadata['format'].get('duration','0'))
    require(3 <= duration <= 1800, 'Expected a source between 3 seconds and 30 minutes')
    try:
        proof = interchange.source_info(source)
    except (interchange.Unsupported, ValueError):
        proof = None  # variable rate, HDR or 10-bit: render conforms these when it decodes
    if proof is None or proof['rotation'] or proof['rate']['den'] != 1:
        proof = conformed_info(source, clock['video'], duration)
    fps = proof['rate']
    require(1 <= fps['num'] <= 60, 'Source frame rate must be 1 to 60')
    audio_duration = Fraction(clock['audio'].get('duration','0'))
    require(audio_duration > 0, 'Explicit audio stream extent is required')
    end = min(proof['frames'], int(audio_duration*fps['num']))
    require(end >= 3*fps['num'], 'Less than three seconds of shared picture/audio coverage')
    after = source.stat()
    require((before.st_ino,before.st_ctime_ns,before.st_size)==(after.st_ino,after.st_ctime_ns,after.st_size),
            'Source changed during inspection')
    return proof['sha256'], fps['num'], end


def propose(source, transcript, query):
    source, transcript = path_for(source), path_for(transcript)
    require(isinstance(query, str) and 0 < len(query) <= 160, 'Expected a bounded query phrase')
    phrase = tokens(query)
    require(1 <= len(phrase) <= 16, 'Query needs 1–16 words')
    doc, revision = read_json(transcript)
    require(isinstance(doc,dict) and not doc.get('error') and doc.get('time_base')=='decoded_audio_local',
            'Expected a successful source-bound Studio transcript')
    segments = doc.get('segments')
    require(isinstance(segments,list) and len(segments) <= 10000, 'Expected at most 10,000 transcript segments')
    source_rev, fps, end = inspect(source)
    binding = doc.get('source')
    require(isinstance(binding,dict) and binding.get('sha256')==source_rev
            and binding.get('audio_start_s') in (0, None), 'Transcript does not bind the zero-origin source')
    results = []
    last = Fraction(-1)
    for i, segment in enumerate(segments):
        text = segment['text']
        require(all(type(segment[k]) in (int,float) for k in ('start_s','end_s')),
                'Transcript timestamps must be seconds as numbers')
        start, stop = (Fraction(str(segment[k])) for k in ('start_s','end_s'))
        require(isinstance(text,str) and 0 < len(text) <= 1000 and 0 <= start < stop <= 1801 and start >= last,
                'Invalid or out-of-order transcript segment')
        last = start
        words = tokens(text)
        if not any(words[j:j+len(phrase)] == phrase for j in range(len(words))):
            continue
        floor = start*fps
        ceil = stop*fps
        a, b = floor.numerator//floor.denominator, -(-ceil.numerator//ceil.denominator)
        if b > end or b-a > 30*fps:
            continue
        lo, hi = max(0, a-fps), min(end, b+fps)
        if hi-lo < 3*fps:
            hi = min(end, lo+3*fps)
            lo = max(0, hi-3*fps)
        if hi-lo > 30*fps:
            hi = lo+30*fps
            if hi < b:
                lo, hi = b-30*fps, b
        results.append({'id':f'segment-{i+1}', 'source_frames':[lo,hi],
                        'matched_frames':[a,b], 'matched_text':text,
                        'needs_review':True})
    return {'schema':SCHEMA,'query':query,'source_sha256':source_rev,'transcript_sha256':revision,
            'fps':fps,'total_matches':len(results),'candidates':results[:12],
            'scope':'Literal phrase within one transcript segment. Review context and crop before use.'}


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)+'\n').encode()


def save_plan(source, transcript, query, out):
    report = propose(source, transcript, query)
    target = path_for(out, write=True)
    with tempfile.NamedTemporaryFile(dir=target.parent) as file:
        file.write(json_bytes(report))
        file.flush()
        os.link(file.name,target)
    return dict(report, status='planned')


def select(source, transcript, report_path, candidate_id, out, follow=None):
    plan, plan_rev = read_json(path_for(report_path))
    require(isinstance(plan,dict) and plan.get('schema')==SCHEMA, 'Expected a shorts proposal report')
    if plan.get('method') == 'scored':
        current = score(source, transcript, plan.get('sentences_file'), plan.get('picks'), *plan['range_s'])
    else:
        current = propose(source, transcript, plan.get('query'))
    require(current == plan, 'Proposal or inputs changed; regenerate the shortlist')
    picked = next((row for row in current['candidates'] if row['id']==candidate_id),None)
    require(picked is not None, 'Choose an explicit candidate ID from the shortlist')
    source_path = path_for(source)
    require(fsutil.sha256_file(source_path)==current['source_sha256'], 'Source changed during selection')
    lo, hi = picked['source_frames']
    fps = current['fps']
    edit = {'canvas':{'width':540,'height':960,'fps':fps},'profile':'talk','platform':'shorts',
            'sources':{'original':str(source_path)},
            'shots':[{'name':'Selected excerpt','source':'original','in_s':lo/fps,
                      'frames':hi-lo,'keep_audio':True,'focus':[.5,.5]}]}
    receipt = {'status':'selected','proposal_sha256':plan_rev,'source_sha256':current['source_sha256'],
               'candidate':picked,'fps':fps,'generated_captions':False,'human_acceptance':'unverified'}
    if follow:
        from . import follow as follower
        plan_ = follower.plan(str(source_path), follow, lo/fps, hi/fps)
        edit['shots'][0].pop('focus')
        edit['shots'][0]['follow'] = plan_['follow']
        receipt['follow'] = {'what':follow, 'keys':len(plan_['follow']['keys']), 'warnings':plan_['warnings']}
    directory = path_for(out, write=True)
    directory.mkdir(mode=0o700)
    fsutil.atomic_write(directory/'short.edit.json', json_bytes(edit))
    fsutil.atomic_write(directory/'selection.json', json_bytes(receipt))
    return dict(receipt, edit=str(directory/'short.edit.json'))


def response(operation, *args):
    try:
        return operation(*args)
    except workspace.Denied:
        return {'status':'refused','message':'Shorts paths must be permitted by the workspace'}
    except (OSError, ValueError, KeyError, TypeError, ZeroDivisionError, subprocess.SubprocessError) as exc:
        return {'status':'refused','message':str(exc)[:500]}


def health():
    match = tokens('Find the RED, door!')[2:4] == tokens('red door')
    return {'status':'fixture-token-pass' if match else 'fixture-token-fail',
            'scope':'literal normalized phrase only; ASR and edit quality are separate'}


# --- Scored shorts: sentences measured by cutctl, spans judged by the agent ------------------

SENTENCES_SCHEMA = 'studio.shorts-sentences/1'
RUBRIC = {'hook': .30, 'coherence': .20, 'payoff': .20, 'value': .15, 'emotion': .15}
RUBRIC_HELP = {
    'hook': 'the first line makes a scrolling viewer stop: a claim, a question, tension, a surprise',
    'coherence': 'it stands alone: no "as I said", no missing setup, no dangling reference',
    'payoff': 'it lands: the question is answered, the story resolves, the point is made',
    'value': 'it is dense: a useful idea, a fact or a laugh per few seconds, no throat-clearing',
    'emotion': 'it carries feeling: conviction, humour, vulnerability, energy in the voice'}
END = re.compile(r'[.?!।॥…]["\')\]]*$')
HOP = 0.01   # audio analysis step, seconds


def _transcript(source, transcript):
    """Validated (segments, source sha, transcript sha, fps, end frame) for a source-bound transcript."""
    doc, revision = read_json(transcript)
    require(isinstance(doc,dict) and not doc.get('error') and doc.get('time_base')=='decoded_audio_local',
            'Expected a successful source-bound Studio transcript')
    segments = doc.get('segments')
    require(isinstance(segments,list) and 0 < len(segments) <= 20000, 'Expected 1 to 20,000 transcript segments')
    source_rev, fps, end = inspect(source)
    binding = doc.get('source')
    require(isinstance(binding,dict) and binding.get('sha256')==source_rev
            and binding.get('audio_start_s') in (0, None), 'Transcript does not bind the zero-origin source')
    last = -1.0
    for segment in segments:
        require(isinstance(segment,dict) and isinstance(segment.get('text'),str)
                and all(type(segment.get(k)) in (int,float) for k in ('start_s','end_s')),
                'Transcript segments need text, start_s and end_s')
        require(0 <= segment['start_s'] <= segment['end_s'] <= 1801 and segment['start_s'] >= last,
                'Invalid or out-of-order transcript segment')
        last = segment['start_s']
    return segments, source_rev, revision, fps, end


def _voiced(source):
    """Per-10 ms voiced mask of the source audio (energy above the noise floor)."""
    import numpy as np
    from . import media
    x = media.audio(str(source), 16000)
    hop = int(16000 * HOP)
    k = len(x) // hop
    require(k > 0, 'Source has no decodable audio')
    db = 20 * np.log10(np.sqrt((x[:k * hop].reshape(k, hop) ** 2).mean(1)) + 1e-9)
    floor = float(np.percentile(db, 10))
    voiced = db > max(-45.0, floor + 12)
    # Close gaps under 80 ms (stops inside words) so they don't read as pauses.
    i = 0
    while i < k:
        if not voiced[i]:
            j = i
            while j < k and not voiced[j]:
                j += 1
            if 0 < i and j < k and (j - i) * HOP < .08:
                voiced[i:j] = True
            i = j
        else:
            i += 1
    return voiced


def _edge(voiced, t, forward, reach=.35):
    """Snap a text time to the real speech edge: the nearest voiced onset (forward=False, a start)
    or offset (forward=True, an end) within reach seconds."""
    k = len(voiced)
    c = min(k - 1, max(0, round(t / HOP)))
    r = round(reach / HOP)
    best = None
    for d in range(r + 1):
        for i in (c - d, c + d):
            if 0 < i < k:
                hit = (voiced[i] and not voiced[i - 1]) if not forward else (voiced[i - 1] and not voiced[i])
                if hit:
                    best = i
                    break
        if best is not None:
            break
    return (best if best is not None else c) * HOP


def _silence(voiced, t, forward):
    """Length of silence just before (forward=False) or after (forward=True) time t, capped at 3 s."""
    k = len(voiced)
    i = min(k - 1, max(0, round(t / HOP)))
    n = 0
    step = 1 if forward else -1
    j = i if forward else i - 1
    while 0 <= j < k and not voiced[j] and n < 300:
        n += 1
        j += step
    return round(n * HOP, 2)


SPLIT = re.compile(r'(?<=[.?!।॥…])["\')\]]*\s+')


def _explode(segments):
    """Split segments that hold several sentences. Times inside a segment are estimated by
    character share and marked, so the caller can move those boundaries onto real silences."""
    out = []
    for s in segments:
        parts = [t for t in SPLIT.split(s['text'].strip()) if t.strip()]
        if len(parts) < 2:
            out.append(s)
            continue
        total = sum(len(t) for t in parts)
        t0, span = s['start_s'], s['end_s'] - s['start_s']
        for j, t in enumerate(parts):
            t1 = t0 + span * len(t) / total
            out.append(dict(s, text=t, start_s=t0, end_s=t1, estimated=j > 0))
            t0 = t1
    return out


def _longest_silence(voiced, t, reach, lo_s=0., hi_s=1e9):
    """(start, end) in seconds of the longest silence of at least 0.1 s that starts within reach
    of t and lies wholly between lo_s and hi_s."""
    k = len(voiced)
    lo = max(1, round(max(t - reach, lo_s) / HOP))
    hi = min(k - 1, round(min(t + reach, hi_s) / HOP))
    best, i = None, lo
    while i < hi:
        if not voiced[i]:
            j = i
            while j < k - 1 and not voiced[j]:
                j += 1
            if (j - i) * HOP >= .1 and j * HOP <= hi_s and (best is None or j - i > best[1] - best[0]):
                best = (i, j)
            i = j
        else:
            i += 1
    return (best[0] * HOP, best[1] * HOP) if best else None


def _mean(values):
    values = [v for v in values if isinstance(v, (int, float))]
    return round(sum(values) / len(values), 2) if values else None


def _split_sentences(segments):
    """Group transcript segments (sentence-level or one word each) into sentences: end on
    sentence punctuation (including the Devanagari danda) or a 0.8 s gap; cap at 20 s."""
    groups, cur = [], []
    for i, s in enumerate(_explode(segments)):
        if cur and (s['start_s'] - cur[-1]['end_s'] >= .8 or s['end_s'] - cur[0]['start_s'] > 20):
            groups.append(cur)
            cur = []
        cur.append(s)
        if END.search(s['text'].strip()):
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    out = []
    for g in groups:
        text = ' '.join(t['text'].strip() for t in g).strip()
        text = re.sub(r'\s+([,.?!।])', r'\1', text)
        if tokens(text):
            out.append({'start_s': g[0]['start_s'], 'end_s': g[-1]['end_s'], 'text': text,
                        'confidence': _mean(t.get('confidence') for t in g)})
    return out


def sentences(source, transcript):
    """Sentences with real speech edges and the pauses around them, for the agent to read."""
    source, transcript = path_for(source), path_for(transcript)
    segments, source_rev, revision, fps, end = _transcript(source, transcript)
    voiced = _voiced(source)
    found = _split_sentences(segments)
    spans = []
    for s in found:
        a = _edge(voiced, s['start_s'], False)
        b = _edge(voiced, s['end_s'], True)
        spans.append([a, b] if b > a else [s['start_s'], s['end_s']])
    # Whisper's boundaries butt together and in-segment splits are estimates: where two sentences
    # touch or overlap, put the boundary on the longest silence near it.
    for i in range(1, len(spans)):
        prev, cur = spans[i - 1], spans[i]
        if cur[0] - prev[1] < .1:
            mid = (prev[1] + cur[0]) / 2
            gap = _longest_silence(voiced, mid, .8, prev[0] + .05, cur[1] - .05)
            if gap:
                prev[1], cur[0] = gap
            else:
                # No pause between them: they run together, so the boundary is a word boundary.
                cut = min(max(mid, prev[0] + HOP), cur[1] - HOP)
                prev[1] = cur[0] = cut
    rows = []
    for i, (s, (a, b)) in enumerate(zip(found, spans)):
        rows.append({'id': 's%d' % (i + 1), 'start_s': round(a, 2), 'end_s': round(b, 2),
                     'pause_before_s': _silence(voiced, a, False), 'pause_after_s': _silence(voiced, b, True),
                     'text': s['text'], 'confidence': s['confidence']})
    return {'schema': SENTENCES_SCHEMA, 'source_sha256': source_rev, 'transcript_sha256': revision, 'fps': fps,
            'end_frame': end, 'sentences': rows,
            'rubric': {k: {'weight': w, 'means': RUBRIC_HELP[k]} for k, w in RUBRIC.items()},
            'scope': 'Sentence edges are snapped to measured speech energy. Pauses are silences in the source '
                     'audio, not punctuation. Transcript text may be wrong; listen before quoting it on screen.'}


def save_sentences(source, transcript, out):
    report = sentences(source, transcript)
    target = path_for(out, write=True)
    require(not target.exists(), 'Output exists; choose a fresh path')
    fsutil.atomic_write(target, json_bytes(report))
    return dict(report, status='planned', file=str(target))


def _norm(text):
    return ' '.join(tokens(text))


def score(source, transcript, sentences_path, picks_path, min_s=15, max_s=60):
    """Validate the agent's picks against measured sentences, snap cuts into pauses and rank."""
    source, transcript = path_for(source), path_for(transcript)
    sentences_path, picks_path = path_for(sentences_path), path_for(picks_path)
    require(3 <= min_s < max_s <= 90, 'Length range must satisfy 3 <= min < max <= 90 seconds')
    current = sentences(source, transcript)
    saved, sentences_rev = read_json(sentences_path)
    require(saved == current, 'Sentences or inputs changed; run shorts sentences again')
    picks, picks_rev = read_json(picks_path)
    if isinstance(picks, dict):
        picks = picks.get('picks')
    require(isinstance(picks, list) and 1 <= len(picks) <= 40, 'Picks must be a list of 1 to 40 spans')
    rows = current['sentences']
    index = {r['id']: i for i, r in enumerate(rows)}
    fps, end = current['fps'], current['end_frame']
    results, refused = [], []
    for n, pick in enumerate(picks):
        label = 'pick %d' % (n + 1)
        try:
            require(isinstance(pick, dict), 'each pick is an object')
            a, b = index.get(pick.get('from')), index.get(pick.get('to'))
            require(a is not None and b is not None and a <= b, 'from/to must be sentence ids in order')
            scores = pick.get('scores')
            require(isinstance(scores, dict) and set(scores) == set(RUBRIC)
                    and all(type(v) in (int, float) and 1 <= v <= 5 for v in scores.values()),
                    'scores needs %s, each 1 to 5' % ', '.join(RUBRIC))
            span = rows[a:b + 1]
            text = ' '.join(r['text'] for r in span)
            hook = pick.get('hook_line')
            require(isinstance(hook, str) and _norm(hook) and _norm(hook) in _norm(' '.join(r['text'] for r in span[:2])),
                    'hook_line must quote words from the first two sentences of the span')
            why = pick.get('why')
            require(isinstance(why, str) and 0 < len(why) <= 400, 'why: one or two sentences, up to 400 characters')
            first, last = span[0], span[-1]
            pre = min(.15, first['pause_before_s'] / 2)
            post = min(.3, last['pause_after_s'] / 2)
            start, stop = max(0., first['start_s'] - pre), last['end_s'] + post
            lo, hi = int(start * fps), min(end, -int(-stop * fps // 1))
            length = (hi - lo) / fps
            require(min_s <= length <= max_s, 'span lasts %.1f s; keep it within %g-%g s' % (length, min_s, max_s))
            warnings = []
            if first['pause_before_s'] < .12:
                warnings.append('starts without a pause: the speaker is mid-flow; check the first word is clean')
            if last['pause_after_s'] < .12:
                warnings.append('ends without a pause: the next word may be clipped; listen to the tail')
            if any(r['confidence'] is not None and r['confidence'] < .7 for r in span):
                warnings.append('some lines are under 0.7 transcript confidence')
            total = round(100 * sum(RUBRIC[k] * (scores[k] - 1) / 4 for k in RUBRIC))
            results.append({'id': 'pick-%d' % (n + 1), 'source_frames': [lo, hi],
                            'matched_frames': [int(first['start_s'] * fps), min(end, -int(-last['end_s'] * fps // 1))],
                            'matched_text': text, 'sentences': [first['id'], last['id']], 'seconds': round(length, 2),
                            'scores': {k: scores[k] for k in RUBRIC}, 'total': total, 'hook_line': hook, 'why': why,
                            'cut': {'pause_before_s': first['pause_before_s'], 'pause_after_s': last['pause_after_s']},
                            'warnings': warnings, 'needs_review': True})
        except ValueError as exc:
            refused.append({'pick': label, 'reason': str(exc)})
    results.sort(key=lambda r: (-r['total'], r['source_frames'][0]))
    return {'schema': SCHEMA, 'method': 'scored', 'source_sha256': current['source_sha256'],
            'transcript_sha256': current['transcript_sha256'], 'sentences_file': str(sentences_path),
            'sentences_sha256': sentences_rev,
            'picks': str(picks_path), 'picks_sha256': picks_rev, 'range_s': [min_s, max_s], 'fps': fps,
            'total_matches': len(results), 'candidates': results, 'refused': refused,
            'rubric': {k: w for k, w in RUBRIC.items()},
            'scope': 'Scores are the agent\'s judgement, validated and ranked here; cut points are measured. '
                     'Watch and listen to each candidate before selecting it.'}


def save_scored(source, transcript, sentences_path, picks_path, out, min_s=15, max_s=60):
    report = score(source, transcript, sentences_path, picks_path, min_s, max_s)
    require(report['candidates'], 'No pick survived validation: ' +
            '; '.join('%s: %s' % (r['pick'], r['reason']) for r in report['refused'])[:400])
    target = path_for(out, write=True)
    require(not target.exists(), 'Output exists; choose a fresh path')
    fsutil.atomic_write(target, json_bytes(report))
    return dict(report, status='planned')
