"""Generate private blind audition WAVs through Studio's production bus DSP."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

import numpy as np

from . import busfx, fsutil, workspace

RATE = 48000
PROFILE = {'location': [{'type': 'denoise', 'reduction_db': 9, 'noise_floor_db': -42, 'smoothing_bins': 4}]}


def command(*args, data=None):
    return subprocess.run(['ffmpeg','-hide_banner','-nostdin',*args], input=data,
                          capture_output=True, check=True, timeout=20)


def read(path):
    return np.frombuffer(command('-loglevel','error','-i',str(path),'-t','8',
                                 '-ar',str(RATE),'-ac','1','-f','f32le','-').stdout, '<f4').astype(float)


def wav(path, data):
    command('-loglevel','error','-f','f32le','-ar',str(RATE),'-ac','1','-i','-',
            '-c:a','pcm_f32le',str(path), data=np.asarray(data,dtype='<f4').tobytes())


def levels(path):
    raw = command('-i',str(path),'-af','loudnorm=print_format=json','-f','null','-').stderr.decode()
    values = json.JSONDecoder().raw_decode(raw[raw.rindex('{'):])[0]
    return float(values['input_i']), float(values['input_tp'])


def benchmark(source, output):
    source = Path(source).expanduser().resolve(strict=True)
    output = Path(output).expanduser().absolute()
    policy = workspace.active()
    if policy is not None:
        policy.asset(source)
        policy.asset(output, write=True)
    if output.exists() or output.is_symlink():
        raise ValueError('Choose a new audition directory')
    if not source.is_file() or source.stat().st_size>16*1024**2:
        raise ValueError('Use a short clean-reference audio file up to 16 MiB')
    source_sha = fsutil.sha256_file(source)
    clean=read(source)
    if len(clean)<RATE or not np.isfinite(clean).all() or np.std(clean)<1e-4:
        raise ValueError('Reference must have at least one second of finite, audible PCM')
    clean=clean*.6 / np.max(np.abs(clean))
    rng=np.random.default_rng(42)
    noise=rng.normal(0,np.sqrt(np.mean(clean**2))/10**(9/20),len(clean))
    dry = (clean + noise).astype(np.float32)
    if fsutil.sha256_file(source) != source_sha:
        raise ValueError('Reference changed during decode')
    stereo = np.repeat(dry[:, None], 2, axis=1)
    buses = {'location': stereo, 'score': np.zeros_like(stereo), 'sfx': np.zeros_like(stereo)}
    start = time.monotonic()
    processed = busfx.apply(buses, PROFILE)
    elapsed = time.monotonic() - start
    wet = processed['location'][:, 0].astype(float)
    dsp = processed.dsp_report['buses']['location']
    with tempfile.TemporaryDirectory(prefix='.studio-e1-', dir=output.parent) as tmp:
        p=Path(tmp)
        # Regression check: residual lag stays zero after the production compensation.
        n = 1 << (2*len(wet)-1).bit_length()
        corr = np.fft.irfft(np.fft.rfft(wet,n) * np.fft.rfft(clean,n).conj(), n)
        lags = np.arange(-5760, 5761)
        delay = int(lags[np.argmax(corr[lags%n])])
        if delay:
            raise ValueError(f'Expected zero residual lag after compensation, observed {delay} samples')
        def sisdr(value):
            projected=(value@clean)/(clean@clean)*clean
            error=value-projected
            return float(10*np.log10((projected@projected)/(error@error)))
        dry_si, wet_si=sisdr(dry),sisdr(wet)
        wav(p/'dry.wav',dry)
        wav(p/'wet.wav',wet)
        measured=[levels(p/f'{name}.wav') for name in ('dry','wet')]
        target=min(-20, *(lufs-peak-2 for lufs,peak in measured))
        if not np.isfinite(target):
            raise ValueError('Could not measure finite loudness')
        order=['dry','wet']
        # Randomize listening order without printing the key or adding a filename clue.
        import secrets
        if secrets.randbelow(2):
            order.reverse()
        final={}
        for label,name in zip(('A','B'),order):
            i=('dry','wet').index(name)
            data=(dry,wet)[i]*10**((target-measured[i][0])/20)
            wav(p/f'{label}.wav',data)
            final[label]=dict(zip(('lufs','dbtp'),levels(p/f'{label}.wav')))
        (p/'reveal.json').write_text(json.dumps(dict(zip(('A','B'),order)))+'\n')
        report={'schema':'studio.speech-cleanup-audition/1','status':'prepared','profile':PROFILE,'weights':'none','source_sha256':source_sha,'samples':len(dry),
                'residual_lag_samples':delay,'production_wall_seconds':elapsed,
                'compensation_samples':dsp['fft_compensated_samples'],'filter':dsp['filter'],
                'si_sdr_db':{'dry':dry_si,'wet':wet_si},'matched_auditions':final,
                'scope':'seeded white noise on clean reference; intelligibility and artifacts need blind listening'}
        (p/'measurements.json').write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
        output.mkdir(mode=0o700, exist_ok=False)
        for name in ('A.wav', 'B.wav', 'reveal.json', 'measurements.json'):
            os.link(p/name, output/name)
    return report



def response(source, output):
    try:
        return benchmark(source, output)
    except workspace.Denied:
        return {'status': 'refused', 'message': 'Audition files must be permitted by the workspace'}
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        return {'status': 'refused', 'message': str(exc)[:500]}
