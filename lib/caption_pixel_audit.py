"""Advisory comparison of decoded caption pixels with an explicit sidecar."""
from collections import Counter
from fractions import Fraction
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata

import numpy as np
from PIL import Image
from . import interchange, media, native, workspace

SCHEMA = 'studio.caption-pixel-audit/1'


def tokens(text):
    return re.findall(r"[^\W_]+", unicodedata.normalize('NFKC', text).casefold())


def compare(expected, lines):
    high = [line for line in lines if line.get('conf', 0) >= .5 and tokens(line['text'])]
    high.sort(key=lambda line: (round(line['y0'], 2), line['x0']))
    observed = [line['text'] for line in high]
    if not observed:
        status = 'unread' if expected else 'no-evidence'
    elif not expected:
        status = 'unexpected-text'
    else:
        actual = tokens(' '.join(observed))
        target = tokens(expected)
        status = 'matched' if target and any(actual[i:i+len(target)] == target
                                              for i in range(len(actual))) else 'text-mismatch'
    return {'status': status, 'expected': expected, 'observed': observed}


def audit(video, sidecar):
    video, sidecar = (Path(p).expanduser().resolve(strict=True) for p in (video, sidecar))
    policy = workspace.active()
    if policy is not None:
        for path in (video, sidecar):
            if not policy.beneath(policy.asset(path), policy.root):
                raise workspace.Denied('Caption audit inputs must be inside the workspace')
    if not video.is_file() or video.stat().st_size > 64 * 1024**2:
        raise ValueError('Expected a video proxy up to 64 MiB')
    if not sidecar.is_file() or sidecar.stat().st_size > 2 * 1024**2:
        raise ValueError('Expected a render sidecar up to 2 MiB')
    from .diagnostics import digest as digest_bytes
    with sidecar.open('rb') as file:
        data = file.read(2 * 1024**2 + 1)
    if len(data) > 2 * 1024**2:
        raise ValueError('Expected a render sidecar up to 2 MiB')
    digest = digest_bytes(data)
    document = json.loads(data)
    info = interchange.source_info(video)
    w, h, n = map(info.get, ('width', 'height', 'frames'))
    fps = Fraction(info['rate']['num'], info['rate']['den'])
    if not 1 <= n <= 900 or not 32 <= w <= 1920 or not 32 <= h <= 1920 or info['rotation']:
        raise ValueError('Expected an unrotated CFR proxy of at most 900 frames')
    captions = document.get('captions')
    if not isinstance(captions, list) or len(captions) > 16:
        raise ValueError('Expected explicit Studio captions, at most 16 intervals')
    intervals = []
    for row in captions:
        start, end, value = row['start_s'], row['end_s'], row['text']
        if (not isinstance(value, str) or len(value) > 400 or not tokens(value)
                or not all(type(v) in (int,float) and math.isfinite(v) for v in (start,end))
                or not 0 <= start < end <= float(n/fps)+1e-9):
            raise ValueError('Invalid caption text or range')
        a, b = round(start * fps), round(end * fps)
        if abs(a - start * fps) > 1e-6 or abs(b - end * fps) > 1e-6 or a >= b:
            raise ValueError('Caption intervals must cover whole frames')
        intervals.append((a,b,value))
    intervals.sort()
    if any(right[0] < left[1] for left,right in zip(intervals,intervals[1:])):
        raise ValueError('Overlapping captions are outside the single-caption profile')
    grid = {round(i*(n-1)/7) for i in range(8)}
    indices = sorted(grid | {(a+b-1)//2 for a,b,_ in intervals})
    scale = min(1, 720/max(w,h))
    dw, dh = round(w*scale), round(h*scale)
    select = '+'.join(f'eq(n\\,{i})' for i in indices)
    raw = subprocess.check_output(['ffmpeg','-v','error','-nostdin','-noautorotate','-i',str(video),
        '-map','0:v:0','-vf',f'select={select},scale={dw}:{dh}','-frames:v',str(len(indices)),
        '-fps_mode','passthrough','-f','rawvideo','-pix_fmt','rgb24','-'],timeout=45)
    if len(raw) != len(indices)*dw*dh*3:
        raise ValueError('Decoded sample count differs from planned frame indices')
    with tempfile.TemporaryDirectory(prefix='studio-g0-') as tmp:
        files = []
        for idx, image in zip(indices,np.frombuffer(raw,np.uint8).reshape(-1,dh,dw,3)):
            path = Path(tmp)/f'{idx}.png'
            Image.fromarray(image).save(path)
            files.append(str(path))
        with native.heavy_job():
            if sys.platform != 'darwin' or not shutil.which('swiftc'):
                raise ValueError('Apple Vision OCR requires the installed Swift toolchain')
            helper=media.swift_tool('ocr')
            result=subprocess.check_output([helper,*files],text=True,timeout=45)
        observations={}
        for line in result.splitlines():
            row=json.loads(line)
            if row['file'] not in files or row['file'] in observations or not isinstance(row['lines'],list):
                raise ValueError('Unexpected OCR helper response')
            observations[row['file']]=row
        rows=[]
        for idx, path in zip(indices,files):
            expected=next((value for a,b,value in intervals if a<=idx<b),None)
            observation=observations.get(path,{})
            finding=compare(expected,observation['lines']) if observation.get('status')=='ok' else {
                'status':'unknown', 'expected':expected, 'observed':[],
                'reason':observation.get('status','missing status or response')}
            rows.append({'frame':idx, **finding})
    if interchange.sha(video)!=info['sha256'] or interchange.sha(sidecar)!=digest:
        raise ValueError('Source or sidecar changed during audit')
    return {'schema':SCHEMA,'video_sha256':info['sha256'],'sidecar_sha256':digest,
            'pairing':'caller supplied; sidecar carries no original video digest',
            'frames':n,'sampled_frames':len(rows),'rows':rows}



def response(video, sidecar):
    try:
        result = audit(video, sidecar)
    except workspace.Denied:
        return {'schema': SCHEMA, 'status': 'refused', 'reason': 'Caption audit inputs must be inside the workspace'}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
        return {'schema': SCHEMA, 'status': 'unavailable', 'reason': str(exc)[:500]}
    counts = Counter(row['status'] for row in result['rows'])
    unknown = counts['unknown']
    status = 'unavailable' if unknown == result['sampled_frames'] else 'partial' if unknown else 'complete'
    return dict(result, status=status, counts=dict(counts), advisory=True)


def health():
    line = {'text': 'check this!', 'conf': .9, 'x0': 0, 'y0': 0}
    decision = compare('Check this', [line])['status']
    return {'status': 'fixture-token-pass' if decision == 'matched' else 'fixture-token-fail',
            'scope': 'token comparison only; native OCR not probed'}
