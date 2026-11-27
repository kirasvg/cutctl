"""Measure two-camera audio alignment and build explicit camera cuts."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

import numpy as np

from . import fsutil, shorts

SCHEMA = 'studio.multicam-sync/1'
RATE = 8000
WINDOW = 10000  # 1.25 seconds
SEARCH = 2 * RATE
require = shorts.require


def pcm(path, start, count):
    raw = subprocess.check_output([
        'ffmpeg','-v','error','-nostdin','-ss',f'{start/RATE:.6f}','-i',str(path),
        '-map','0:a:0','-t',f'{count/RATE:.6f}','-ar',str(RATE),'-ac','1','-f','f32le','-',
    ], timeout=20)
    result = np.frombuffer(raw, '<f4').astype(np.float64)
    require(len(result) == count and np.isfinite(result).all(), 'Short or invalid decoded sync window')
    return result


def correlate(reference, search):
    """Find a unique normalized peak while removing each window's DC."""
    width = len(reference)
    template = reference - reference.mean()
    energy = float(template @ template)
    require(energy >= width * 1e-6, 'Reference audio is too quiet for synchronization')
    nums = np.fft.irfft(np.fft.rfft(search) * np.conj(np.fft.rfft(template, len(search))), len(search))
    spans = len(search) - width + 1
    sums = np.concatenate(([0.], np.cumsum(search)))
    squares = np.concatenate(([0.], np.cumsum(search*search)))
    power = (squares[width:] - squares[:-width]) - (sums[width:] - sums[:-width])**2/width
    valid = power >= width*1e-6
    scores = np.full(spans, -1.)
    scores[valid] = np.clip(nums[:spans][valid]/np.sqrt(power[valid]*energy), -1, 1)
    best = int(np.argmax(scores))
    peak = float(scores[best])
    other = float(np.max(scores[np.abs(np.arange(spans)-best)>RATE*.04]))
    require(0 < best < spans-1 and peak >= .72 and peak-other >= .12,
            'Ambiguous or weak synchronization peak')
    return best-SEARCH, peak, peak-other


def measure(camera_a, camera_b, start, end):
    a, b = (shorts.path_for(path) for path in (camera_a,camera_b))
    hash_a, fps, end_a = shorts.inspect(a)
    hash_b, fps_b, end_b = shorts.inspect(b)
    require(hash_a != hash_b and fps==fps_b, 'Choose two distinct camera sources at the same FPS')
    require(type(start) is int and type(end) is int and 0 <= start < end <= end_a
            and 10*fps <= end-start <= 120*fps, 'Choose a 10–120 second reference A range within its shared audio/video extent')
    first = round(start*RATE/fps)
    last = round(end*RATE/fps)
    anchors = [first+SEARCH, (first+last-WINDOW)//2, last-SEARCH-WINDOW]
    second_extent = round(end_b*RATE/fps)
    evidence = []
    for anchor in anchors:
        require(anchor-SEARCH >= 0 and anchor+WINDOW+SEARCH <= second_extent,
                'Camera B lacks the two-second search handles')
        ref = pcm(a, anchor, WINDOW)
        search = pcm(b, anchor-SEARCH, WINDOW+2*SEARCH)
        lag, peak, gap = correlate(ref, search)
        evidence.append({'a_start_sample':anchor,'b_minus_a_samples':lag,
                         'correlation':round(peak,6),'peak_margin':round(gap,6)})
    lags = [row['b_minus_a_samples'] for row in evidence]
    frame = round(sorted(lags)[1]*fps/RATE)
    tolerance = .25*RATE/fps
    require(max(lags)-min(lags) <= tolerance and
            all(abs(lag-frame*RATE/fps) <= tolerance for lag in lags),
            'Audio drift or sub-frame offset exceeds the supported quarter-frame limit')
    require(fsutil.sha256_file(a)==hash_a and fsutil.sha256_file(b)==hash_b,
            'Camera source changed during synchronization')
    return {'schema':SCHEMA,'a_sha256':hash_a,'b_sha256':hash_b,
            'reference_range':[start,end],'fps':fps,'b_end_frame':end_b,'b_minus_a_frames':frame,
            'sample_rate':RATE,'windows':evidence,'confidence':'three consistent unique peaks',
            'scope':'Fixed frame offset with three sampled checks; review the full cut and sync.'}


def sync(camera_a, camera_b, start, end, out):
    report = measure(camera_a, camera_b, start, end)
    target = shorts.path_for(out, write=True)
    with tempfile.NamedTemporaryFile(dir=target.parent) as file:
        file.write(shorts.json_bytes(report))
        file.flush()
        os.link(file.name,target)
    return dict(report,status='measured')


def cut(camera_a, camera_b, report_path, cuts_path, out):
    report, revision = shorts.read_json(shorts.path_for(report_path))
    require(isinstance(report,dict) and report.get('schema')==SCHEMA, 'Expected a multicam sync report')
    first, last = report['reference_range']
    actual = measure(camera_a, camera_b, first, last)
    require(report==actual, 'Synchronization report or camera inputs changed')
    cuts, cuts_revision = shorts.read_json(shorts.path_for(cuts_path))
    require(isinstance(cuts,list) and 1<=len(cuts)<=16, 'Choose 1–16 explicit cuts')
    positions = []
    for row in cuts:
        require(isinstance(row,dict) and set(row)=={'camera','at_frame'} and row['camera'] in ('a','b')
                and type(row['at_frame']) is int, 'Each cut requires camera a or b and an integer A-clock at_frame')
        positions.append(row['at_frame'])
    require(positions[0]==first and positions==sorted(set(positions)) and positions[-1]<last,
            'Cuts must start at the reference range start and strictly increase within it')
    fps, offset = actual['fps'], actual['b_minus_a_frames']
    shots = []
    for i, (row, start, end) in enumerate(zip(cuts,positions,positions[1:]+[last]),1):
        camera = row['camera']
        source_frame = start if camera=='a' else start+offset
        require(camera=='a' or (source_frame>=0 and end+offset<=actual['b_end_frame']),
                'Camera B cut exceeds verified source handles')
        shots.append({'name':f'Camera {camera.upper()} cut {i}','source':camera,'in_s':source_frame/fps,
                      'frames':end-start,'keep_audio':False})
    a, b = (shorts.path_for(path) for path in (camera_a,camera_b))
    require(fsutil.sha256_file(a)==actual['a_sha256'] and fsutil.sha256_file(b)==actual['b_sha256'],
            'Camera source changed during cut preparation')
    edit = {'canvas':{'width':960,'height':540,'fps':fps},'profile':'talk',
            'sources':{'a':str(a),'b':str(b)},'shots':shots,
            'audio':{'clips':[{'id':'primary_audio','source':'a','frame':0,'in_s':first/fps,
                               'dur_s':(last-first)/fps,'fade_s':.012}]}}
    receipt = {'status':'prepared','sync_sha256':revision,'cuts_sha256':cuts_revision,
               'reference_range':[first,last],'b_minus_a_frames':offset,'shots':len(shots),
               'audio':'continuous camera A','human_acceptance':'unverified'}
    directory = shorts.path_for(out, write=True)
    directory.mkdir(mode=0o700)
    fsutil.atomic_write(directory/'multicam.edit.json',shorts.json_bytes(edit))
    fsutil.atomic_write(directory/'selection.json',shorts.json_bytes(receipt))
    return dict(receipt,edit=str(directory/'multicam.edit.json'))


def health():
    template = np.random.default_rng(11).normal(0, .1, WINDOW)
    search = np.zeros(WINDOW+2*SEARCH)
    search[SEARCH+240:SEARCH+240+WINDOW] = template
    lag, _, _ = correlate(template, search)
    return {'status':'fixture-lag-pass' if lag==240 else 'fixture-lag-fail',
            'lag_samples':lag,'scope':'one synthetic kernel fixture; camera drift and live sync separate'}
