"""Read frozen benchmark evidence and optional separate current review."""
import hashlib
import json
from pathlib import Path
import tempfile

from . import bench_hard, fsutil, verdicts, workspace


def collect(paths, review_edit=None, artifact=None):
    if not isinstance(paths, (tuple, list)) or not 1 <= len(paths) <= 8:
        raise ValueError('Choose 1–8 frozen P1 run directories')
    if (review_edit is None) != (artifact is None):
        raise ValueError('Provide both review edit and artifact')
    roots = [Path(p).expanduser().resolve(strict=True) for p in paths]
    policy = workspace.active()
    if policy is not None:
        for path in roots:
            policy.asset(path)
        if review_edit is not None:
            policy.asset(review_edit)
            policy.asset(artifact)
    manifests = [fsutil.sha256_file(root/'run.json') for root in roots
                 if (root/'run.json').stat().st_size <= 16*1024**2]
    if len(manifests) != len(roots):
        raise ValueError('Run manifest exceeds 16 MiB')
    with tempfile.TemporaryDirectory(prefix='studio-h0-') as tmp:
        checked = bench_hard.report(roots, Path(tmp)/'report')
    accepted = {row['run_id'] for row in checked['runs']}
    output = []
    for root, expected in zip(roots, manifests):
        manifest_path = root/'run.json'
        with manifest_path.open('rb') as file:
            raw = file.read(16 * 1024**2 + 1)
        if len(raw) > 16 * 1024**2:
            raise ValueError('Run manifest exceeds 16 MiB')
        digest = 'sha256:'+hashlib.sha256(raw).hexdigest()
        if digest != expected:
            raise ValueError('Run manifest changed during verification')
        manifest = json.loads(raw)
        verified = manifest['run_id'] in accepted
        trials = []
        for row in manifest['trials']:
            process = row.get('process')
            if not process:
                execution = 'no-result'
            elif process.get('timed_out'):
                execution = 'timed-out'
            elif process.get('exit_code') == 0 and not process.get('termination_error') and not process.get('launch_error'):
                execution = 'exited-zero'
            else:
                execution = 'failed'
            automated = row.get('verification', {}).get('status') if verified else None
            trials.append({'case':row['case'],'repeat':row['repeat'],'execution':execution,
                           'automated_checks':'passed' if automated=='ok' else 'failed' if automated=='error'
                           else 'harness-error' if automated=='harness_error' else 'unverified',
                           'disposition':row.get('outcome'),'qualified_success':row['passed'] if verified else None,
                           'human_review':'not-reviewed'})
        # Retain the manifest identity, without surfacing paths, prompts or agent claims.
        output.append({'id':manifest['run_id'],'label':manifest['label'],
                       'run_sha256':digest,
                       'limits':manifest['limits'],'freeze_sha256':manifest['freeze_sha256'],
                       'scorable':verified,'trials':trials})
    review = None
    if review_edit is not None:
        artifact = Path(artifact).expanduser().resolve(strict=True)
        snapshot = verdicts.view(Path(review_edit).expanduser())
        digest = fsutil.sha256_file(artifact)
        binding = snapshot['binding']
        if not binding or binding['media_digest'] != digest:
            raise ValueError('Review binding does not match the supplied artifact bytes')
        votes = [{'scope':r['scope'],'decision':r['decision'],'id':r['id']}
                 for r in snapshot['verdicts'] if r['state']=='current'
                 and r['target']['kind']=='revision']
        review={'artifact_sha256':digest,'revision':binding['revision'],'decisions':votes,
                'status':'review-recorded' if votes else 'not-reviewed',
                'scope':'Current O1 review only. P1 verifier evidence does not bind this artifact digest to a trial.'}
    return {'schema':'studio.bench-evidence/1','runs':output,'separate_review':review,
            'comparability_warnings':checked['comparability_warnings'],
            'notes':'Local evidence integrity checks. No creative rank or reviewer authentication.'}



def response(runs, review_edit=None, artifact=None):
    try:
        return dict(collect(runs, review_edit, artifact), status='collected')
    except workspace.Denied:
        return {'status':'refused','message':'Evidence paths must be permitted by the workspace'}
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        return {'status':'refused','message':str(exc)[:500]}
