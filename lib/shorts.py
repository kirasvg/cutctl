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


def inspect(source):
    require(source.is_file() and source.stat().st_size <= 512*1024**2,
            'Expected one source video up to 512 MiB')
    before = source.stat()
    raw = subprocess.check_output(['ffprobe','-v','error','-show_streams','-show_format',
                                   '-of','json',str(source)], timeout=20)
    metadata = json.loads(raw)
    streams = metadata['streams']
    require(len(streams) == 2 and {stream['codec_type'] for stream in streams} == {'video','audio'},
            'Shorts expects one picture and one audio stream')
    clock = {stream['codec_type']:stream for stream in streams}
    require(all(Fraction(stream.get('start_time','1')) == 0 for stream in streams),
            'Source must start picture and audio together at zero')
    duration = Fraction(metadata['format'].get('duration','0'))
    require(3 <= duration <= 1800, 'Expected a source between 3 seconds and 30 minutes')
    proof = interchange.source_info(source)
    fps = proof['rate']
    require(not proof['rotation'] and fps['den'] == 1 and 1 <= fps['num'] <= 60,
            'Source needs unrotated integer-frame-rate SDR video')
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


def select(source, transcript, report_path, candidate_id, out):
    plan, plan_rev = read_json(path_for(report_path))
    require(isinstance(plan,dict) and plan.get('schema')==SCHEMA, 'Expected a shorts proposal report')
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
