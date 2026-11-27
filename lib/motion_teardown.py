"""Fit bounded marked-target position tracks to Studio easing families."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

import numpy as np
from .planar_track import run as track_video
from .ease import EASE
from . import workspace

SCHEMA = 'studio.motion-teardown/1'


def property_fit(values, fps):
    if len(values)<9:
        return {'easing':'?','reason':'need motion plus three samples at both holds'}
    n=len(values)
    initial, final=float(np.median(values[:3])),float(np.median(values[-3:]))
    delta=final-initial
    if abs(delta)<6:
        return {'easing':'?','reason':'endpoint travel below six pixels'}
    if max(np.max(np.abs(values[:3]-initial)),np.max(np.abs(values[-3:]-final)))>.9:
        return {'easing':'?','reason':'three stable samples required at each endpoint'}
    depart=np.flatnonzero(np.abs(values-initial)>1)
    moving=np.flatnonzero(np.abs(values-final)>1)
    if not len(depart) or not len(moving):
        return {'easing':'?','reason':'no finite motion segment'}
    start_hint=int(depart[0])-1
    end_hint=int(moving[-1])+1
    frames=np.arange(n)
    ranked=[]
    for name,curve in EASE.items():
        best=None
        for start in range(max(0,start_hint-5),min(n-2,start_hint+3)+1):
            for end in range(max(start+5,end_hint-3),min(n-1,end_hint+5)+1):
                x=np.clip((frames-start)/(end-start),0,1)
                predicted=initial+delta*np.array([curve(t) for t in x])
                error=float(np.sqrt(np.mean((predicted-values)**2)))
                record=(error,start,end,name)
                if best is None or record<best:
                    best=record
        if best is not None:
            ranked.append(best)
    if not ranked:
        return {'easing':'?','reason':'no bounded fit'}
    ranked.sort()
    err,a,b,name=ranked[0]
    if err>max(1.25,abs(delta)*.035):
        return {'easing':'?','reason':'trajectory differs from candidate easings','best_rmse_px':err}
    if len(ranked)>1 and ranked[1][0]-err<.15:
        return {'easing':'?','reason':'multiple families fit within 0.15 px RMSE','best_rmse_px':err}
    overshoot=max(0,float(((values-initial)/delta).max()-1))
    return {'easing':name,'start_frame':a,'settle_frame':b,
            'start_ms':1000*a/fps,'duration_ms':1000*(b-a)/fps,
            'from_px':initial,'to_px':final,'rmse_px':err,'overshoot_fraction':overshoot}


def describe(track):
    rows=track['rows']
    fps=track['rate']['num']/track['rate']['den']
    if any('center_px' not in row for row in rows):
        properties={axis:{'easing':'?','reason':'lost sample; no interpolation'} for axis in ('x','y')}
    else:
        data=np.asarray([r['center_px'] for r in rows],dtype=float)
        properties={axis:property_fit(data[:,i],fps) for i,axis in enumerate(('x','y'))}
    return {'source_sha256':track['source_sha256'],'element':'marked-plane center',
            'size':track['size'],'rate':track['rate'],'stagger':'?','properties':properties}


def compare(a,b):
    rows={}
    for axis in ('x','y'):
        x,y=(r['properties'][axis] for r in (a,b))
        rows[axis]=({'start_error_ms':y['start_ms']-x['start_ms'],
                     'duration_error_ms':y['duration_ms']-x['duration_ms'],
                     'easing_family_match':x['easing']==y['easing']}
                    if x['easing']!='?' and y['easing']!='?' else {'status':'unread'})
    return rows



def measure(reference, candidate=None):
    first = describe(track_video(reference, set()))
    report = {'schema': SCHEMA, 'reference': first}
    if candidate is not None:
        second = describe(track_video(candidate, set()))
        report.update(candidate=second, comparison=compare(first, second))
    return report


def response(reference, candidate, out):
    try:
        directory = Path(out).expanduser()
        policy = workspace.active()
        if policy is not None:
            policy.asset(directory, write=True)
        path = directory/'motion.json'
        if path.exists() or path.is_symlink():
            raise ValueError('Choose a destination without motion.json')
        report = measure(reference, candidate)
        raw = json.dumps(report, indent=2, allow_nan=False) + '\n'
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=directory) as file:
            file.write(raw)
            file.flush()
            os.link(file.name, path)
        return dict(report, status='measured', report=str(path.absolute()))
    except workspace.Denied:
        return {'schema': SCHEMA, 'status': 'refused', 'message': 'Motion files must be permitted by the workspace'}
    except (OSError, ValueError, TypeError, subprocess.SubprocessError) as exc:
        return {'schema': SCHEMA, 'status': 'refused', 'message': str(exc)[:500]}
