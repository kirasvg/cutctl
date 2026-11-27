"""Opt-in, revision-scoped diagnostics; measured is never human approval."""
import hashlib
from pathlib import Path

SCHEMA = 'oep.diagnostics/0.1'


def digest(raw):
    return 'sha256:' + hashlib.sha256(raw).hexdigest()


def finding(code, message, severity='error', **context):
    return dict(code=code, message=str(message), severity=severity, **context)


def envelope(path, revision=None, findings=(), method='document-check', **data):
    rows = list(findings)
    result = {'schema': SCHEMA,
              'document': {'path': str(Path(path).resolve()), 'revision': revision},
              'status': 'error' if any(f['severity']=='error' for f in rows) else 'ok',
              'findings': rows,
              'unverified': [{'code':'render.unverified','scope':'output','message':'No claim about pixels, mix, pacing or human acceptance follows from document checks.'}],
              'acceptance': [{'level':'measured','actor':'studio','method':method,'scope':'document','revision':revision}]}
    result.update(data)
    return result


def check_document(path, document=None):
    from . import spec, project
    path = Path(path).resolve()
    raw = path.read_bytes()
    E = spec.load(str(path), document=document, expand_captions=False)
    errors, warnings, timeline = spec.check(E)
    if not errors:
        pe, pw, _ = project.check(path, E, require=False)
        errors += pe
        warnings += pw
    rows = [finding('check.error', e) for e in errors] + [finding('check.warning', w, 'warning') for w in warnings]
    return envelope(path, digest(raw), rows, timeline=timeline,
                    **({'tempo_timing': E['_tempo']} if '_tempo' in E else {}),
                    **({'picture_tracks': E['_picture_tracks']} if '_picture_tracks' in E else {}))


def critic_summary(report):
    rows = [finding(c['id'],c['message'],'error' if c['status']=='FAIL' else 'warning' if c['status']=='WARN' else 'info') for c in report['checks']]
    path = report['file']
    from .fsutil import sha256_file
    revision = sha256_file(path)  # streamed: exports can be several GB
    result = envelope(path,revision,rows,method='export-measurements',verdict=report['verdict'],artifacts=report['sheets'])
    result['acceptance'][0]['scope']='sampled exported media measurements'
    if 'caption_pixel_audit' in report:
        result['caption_pixel_audit'] = report['caption_pixel_audit']
    return result
