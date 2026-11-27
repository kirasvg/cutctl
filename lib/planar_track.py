"""Track a planar target with four colored corner markers and a fifth witness."""
import json
import hashlib
import math
import re
from pathlib import Path
import subprocess

import numpy as np

from . import interchange, workspace

SCHEMA = 'studio.planar-track/1'

UV = np.array([[0,0],[1,0],[1,1],[0,1],[.5,.5]], dtype=float)
COLORS = np.array([[240,30,30],[30,240,30],[30,30,240],[240,240,30],[240,30,240]], dtype=np.int16)
THRESHOLD = 48
MAX_WITNESS_ERROR = 2.5


def centers(image):
    points=[]
    image=image.astype(np.int16)
    for rgb in COLORS:
        y,x=np.nonzero(np.max(np.abs(image-rgb),axis=2)<=THRESHOLD)
        if not 4<=len(x)<=256 or np.ptp(x)>24 or np.ptp(y)>24:
            raise ValueError('marker missing or ambiguous')
        points.append([x.mean(),y.mean()])
    return np.array(points)


def project(h, points):
    projected=np.column_stack((points,np.ones(len(points))))@h.T
    denom=projected[:,2]
    if not np.isfinite(denom).all() or (denom<=.001).any():
        raise ValueError('projective horizon crosses target')
    return projected[:,:2]/denom[:,None]


def fit(points):
    edges=np.roll(points[:4],-1,axis=0)-points[:4]
    next_edge=np.roll(edges,-1,axis=0)
    if np.any(edges[:,0]*next_edge[:,1]-edges[:,1]*next_edge[:,0] < 36):
        raise ValueError('nonconvex, inverted or collapsed target')
    equations=[]
    values=[]
    for (u,v),(x,y) in zip(UV[:4],points[:4]):
        equations.extend([[u,v,1,0,0,0,-u*x,-v*x],[0,0,0,u,v,1,-u*y,-v*y]])
        values.extend([x,y])
    h=np.append(np.linalg.solve(equations,values),1).reshape(3,3)
    reprojection=project(h,UV)
    error=float(np.linalg.norm(reprojection[-1]-points[-1]))
    if error>MAX_WITNESS_ERROR:
        raise ValueError(f'independent center residual {error:.2f}px exceeds threshold')
    return h,error


def track(frames, reanchors):
    active=False
    previous=None
    for frame,image in enumerate(frames):
        if frame and not active and frame not in reanchors:
            yield {'frame':frame,'state':'lost','reason':'explicit re-anchor required'}
            continue
        try:
            measured=centers(image)
            h,error=fit(measured)
            if active and frame not in reanchors and np.linalg.norm(measured-previous,axis=1).max()>24:
                raise ValueError('marker displacement exceeds 24 px per frame')
        except (ValueError,np.linalg.LinAlgError) as exc:
            active=False
            yield {'frame':frame,'state':'lost','reason':str(exc)}
            continue
        state='reanchored' if frame in reanchors else 'tracked'
        active=True
        previous=measured
        yield {'frame':frame,'state':state,'canvas_from_unit_plane':h.tolist(),
               'witness_error_px':error,'center_px':project(h,UV[-1:])[0].tolist()}


def run(source,reanchors):
    source = Path(source).expanduser().resolve(strict=True)
    policy = workspace.active()
    if policy is not None:
        policy.asset(source)
    if source.stat().st_size>32*1024**2:
        raise ValueError('Proxy exceeds 32 MiB')
    info=interchange.source_info(source)
    w,h,n=map(info.get,('width','height','frames'))
    if not 1<=w<=640 or not 1<=h<=360 or not 1<=n<=120 or info['rotation']:
        raise ValueError('Expected unrotated proxy up to 640×360 and 120 frames')
    if not all(0<r<n for r in reanchors):
        raise ValueError('Re-anchor frames must follow frame zero and precede the end')
    raw=subprocess.check_output(['ffmpeg','-v','error','-nostdin','-noautorotate','-i',str(source),
                                 '-map','0:v:0','-fps_mode','passthrough','-frames:v',str(n+1),
                                 '-f','rawvideo','-pix_fmt','rgb24','-'], timeout=30)
    if len(raw)!=w*h*3*n:
        raise ValueError('Decoded frame count differs from the source proof')
    if interchange.sha(source)!=info['sha256']:
        raise ValueError('Source changed during decode')
    return {'schema':SCHEMA,'source_sha256':info['sha256'],'size':[w,h],
            'rate':info['rate'],'threshold_px':MAX_WITNESS_ERROR,
            'rows':list(track(np.frombuffer(raw,np.uint8).reshape(n,h,w,3),reanchors))}



def anchor_schema():
    return {'type': 'object', 'required': ['plane'], 'additionalProperties': False,
            'properties': {'plane': {'type': 'object', 'required': ['file', 'sha256'],
                                      'additionalProperties': False,
                                      'properties': {'file': {'type': 'string', 'minLength': 1},
                                                     'sha256': {'type': 'string', 'pattern': '^sha256:[a-f0-9]{64}$'},
                                                     'uv': {'type': 'array', 'minItems': 2, 'maxItems': 2,
                                                            'items': {'type': 'number', 'minimum': 0, 'maximum': 1}}}}}}


def require(condition, message):
    if not condition:
        raise ValueError('Planar placement: ' + message)


def load_report(settings, canvas, source, cache):
    require(isinstance(settings, dict) and {'file', 'sha256'} <= settings.keys()
            and not settings.keys() - {'file', 'sha256', 'uv'}, 'expected file, sha256 and optional uv')
    require(isinstance(settings['file'], str) and bool(settings['file']), 'expected local report path')
    pin = settings['sha256']
    require(isinstance(pin, str) and re.fullmatch(r'sha256:[a-f0-9]{64}', pin), 'expected report SHA-256')
    uv = settings.get('uv', [.5, .5])
    require(isinstance(uv, list) and len(uv) == 2 and all(type(v) in (int, float) and 0 <= v <= 1 for v in uv),
            'uv must be a pair inside the unit plane')
    path = Path(settings['file'])
    key = (path, pin, source)
    if key not in cache:
        require(path.is_file() and path.stat().st_size <= 256 * 1024, 'expected a report up to 256 KiB')
        with path.open('rb') as stream:
            data = stream.read(256 * 1024 + 1)
        require('sha256:' + hashlib.sha256(data).hexdigest() == pin and len(data) <= 256 * 1024,
                'report changed since it was pinned')
        report = json.loads(data)
        require(isinstance(report, dict) and report.get('schema') == SCHEMA and
                report.get('threshold_px') == MAX_WITNESS_ERROR, 'invalid report schema or witness threshold')
        require(Path(source).is_file() and Path(source).stat().st_size <= 32 * 1024**2, 'expected original tracked media up to 32 MiB')
        proof = interchange.source_info(source)
        require(proof['sha256'] == report.get('source_sha256'), 'report source digest differs from the edit source')
        require(not proof['rotation'] and report.get('size') == [proof['width'], proof['height']]
                and report.get('rate') == proof['rate'] and isinstance(report.get('rows'), list)
                and len(report['rows']) == proof['frames'], 'report does not match source geometry or frame count')
        cache[key] = report
    report = cache[key]
    w, h, fps = (canvas[k] for k in ('width', 'height', 'fps'))
    require(type(fps) is int and report.get('size') == [w, h] and
            report.get('rate') == {'num': fps, 'den': 1} and 1 <= w <= 640 and 1 <= h <= 360,
            'source and canvas dimensions and integer FPS must match the report')
    return report, uv


def prepare(edit, descendants):
    """Bind the authored report to shot-local points before check and render."""
    cache = {}
    for shot in edit.get('shots', []):
        layers = shot.get('layers', [])
        for layer in descendants(layers):
            require('_plane_positions' not in layer, '_plane_positions is reserved')
            at = layer.get('at')
            if not isinstance(at, dict) or 'plane' not in at:
                continue
            require(set(at) == {'plane'} and any(layer is root for root in layers)
                    and layer.get('type') in ('rect', 'text') and not layer.get('path')
                    and not layer.get('behind_subject'), 'expected a top-level rect or plain text layer')
            allowed = {'id', 'name', 'note', 'frames', 'source', 'in_s', 'speed', 'keep_audio', 'layers'}
            require(not shot.keys() - allowed and type(shot.get('speed', 1)) in (int, float)
                    and shot.get('speed', 1) == 1
                    and shot.get('source') in edit['sources'] and type(shot.get('frames')) is int
                    and 1 <= shot['frames'] <= 120,
                    'expected a matching plain source cut of at most 120 frames')
            fps = edit['canvas']['fps']
            start_s = shot.get('in_s', 0)
            require(type(fps) is int and 1 <= fps <= 120 and type(start_s) in (int, float)
                    and 0 <= start_s <= 120 / fps, 'invalid cut clock')
            first = round(start_s * fps)
            require(start_s == first / fps, 'cut source offset must land on a source frame')
            report, uv = load_report(at['plane'], edit['canvas'], edit['sources'][shot['source']], cache)
            rows = report.get('rows')
            require(isinstance(rows, list) and first + shot['frames'] <= len(rows) <= 120,
                    'cut exceeds report coverage')
            out = []
            for i in range(first, first + shot['frames']):
                row = rows[i]
                require(isinstance(row, dict) and type(row.get('frame')) is int
                        and row['frame'] == i, 'invalid report frame order')
                state = row.get('state')
                if state == 'lost':
                    out.append(None)
                    continue
                residual = row.get('witness_error_px')
                matrix = row.get('canvas_from_unit_plane')
                require(state in ('tracked', 'reanchored') and type(residual) in (int, float)
                        and 0 <= residual <= MAX_WITNESS_ERROR and isinstance(matrix, list)
                        and len(matrix) == 3 and all(isinstance(r, list) and len(r) == 3
                        and all(type(v) in (int, float) and math.isfinite(v) for v in r) for r in matrix),
                        'invalid tracked row')
                xy = project(np.array(matrix), [uv])[0]
                normalized = (xy / report['size']).tolist()
                require(all(0 <= v <= 1 for v in normalized), 'tracked anchor outside canvas')
                out.append(normalized)
            layer['_plane_positions'] = out
            layer['at'] = [.5, .5]


def response(source, reanchors=()):
    try:
        if not isinstance(reanchors, (list, tuple)) or len(reanchors) > 119 or any(type(i) is not int for i in reanchors):
            raise ValueError('Expected up to 119 integer re-anchor frames')
        result = run(source, set(reanchors))
        return dict(result, status='ok')
    except (OSError, ValueError, TypeError, subprocess.SubprocessError) as exc:
        return {'schema': SCHEMA, 'status': 'refused', 'message': str(exc)[:600]}


def health():
    translation = np.array([[60, 0, 10], [0, 40, 20], [0, 0, 1]])
    expected = project(translation, UV)
    recovered, residual = fit(expected)
    max_error = float(np.max(np.abs(project(recovered, UV) - expected)))
    return {'status': 'fixture-fit-pass' if max_error < 1e-8 else 'fixture-fit-fail',
            'max_error_px': max_error, 'witness_error_px': residual,
            'scope': 'synthetic five-point solve only'}
