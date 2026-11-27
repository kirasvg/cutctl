"""Installed-only headless Translation readiness/sample; no caption mutation or downloads."""
import re
from . import native

SCHEMA = 'studio.translation-probe/1'
TAG = re.compile(r'[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8}){0,3}')


def validate(source, target, exercise=False):
    if any(type(x) is not str or not TAG.fullmatch(x) for x in (source, target)) or source.lower() == target.lower():
        raise ValueError('Explicit distinct bounded language tags required (e.g. en, es, hi, en-US)')
    if type(exercise) is not bool or exercise and source.split('-')[0].lower() != 'en':
        raise ValueError('Fixed Hello. sample exercise requires an English source; other pairs support probe only')


def probe(source='en', target='es', exercise=False):
    validate(source, target, exercise)
    args = ['--probe', source, target] + (['--exercise'] if exercise else [])
    try:
        data, provenance = native.call('translation_native', args, 30)
    except native.Unavailable as exc:
        if exercise:
            exc.request_outcome_unknown = True
        raise
    if data.get('schema') != SCHEMA or data.get('source') != source or data.get('target') != target or data.get('strategy') != 'lowLatency':
        raise ValueError('Translation probe schema/pair/strategy mismatch')
    states = ('probe-only', 'unavailable', 'exercise-blocked', 'exercise-failed', 'headless-sample-pass')
    pairs = ('installed', 'supported-not-installed', 'unsupported', 'unknown', 'not-probed')
    if data.get('status') not in states or data.get('pair_status') not in pairs or data.get('downloads_requested') is not False or data.get('generated_needs_review') is not True or data.get('exercise_requested') is not exercise:
        raise ValueError('Unexpected translation probe state or asset/review claim')
    if any(type(data.get(k)) is not bool for k in ('session_created', 'translation_performed')):
        raise ValueError('Translation probe needs explicit session/sample booleans')
    if exercise and data['status'] == 'probe-only':
        raise ValueError('Exercise did not report its disposition')
    if not data['translation_performed'] and any(k in data for k in ('sample_text', 'translated_sample')):
        raise ValueError('Sample text without a performed translation')
    if not exercise and (data['session_created'] or data['translation_performed'] or data['status'] not in ('probe-only', 'unavailable')):
        raise ValueError('Probe unexpectedly started a session or translated')
    if data['session_created'] and (not exercise or data['pair_status'] != 'installed' or data.get('session_can_request_downloads') is not False):
        raise ValueError('Headless session is not bound to installed-only/no-download mode')
    if data['translation_performed']:
        text = data.get('translated_sample')
        if not exercise or data['status'] != 'headless-sample-pass' or not data['session_created'] or data.get('session_ready') is not True or data.get('sample_text') != 'Hello.' or type(text) is not str or not text.strip() or len(text.encode()) > 4096:
            raise ValueError('Invalid headless translation sample claim')
    elif data['status'] == 'headless-sample-pass':
        raise ValueError('Success without a translated sample')
    result = dict(data, provenance=provenance, caption_translation_implemented=False,
                  unverified=['Fixed greeting transport only; not translation accuracy or caption semantics.',
                              'No source text, IDs, intervals or word timings are mutated; caption re-segmentation remains gated.',
                              'Cached pair state is not a live all-language readiness guarantee.'])
    native.save_health('translation_native', data['status'], {'source': source, 'target': target,
                       'strategy': 'lowLatency', 'pair_status': data['pair_status'],
                       'translation_performed': data['translation_performed'], 'downloads_requested': False,
                       'caption_translation_implemented': False})
    return result


def health():
    return native.health('translation_native')


def translate_sidecar(path, source, target):
    """Produce a separate generated caption report, preserving original intervals."""
    import json
    import math
    from pathlib import Path
    import tempfile
    from . import fsutil

    validate(source, target)
    path=Path(path)
    with path.open('rb') as f:raw=f.read(512*1024+1)
    if len(raw)>512*1024:
        raise ValueError('Caption sidecar exceeds 512 KiB')
    data=json.loads(raw)
    rows=data.get('captions') if isinstance(data,dict) else None
    if not isinstance(rows,list) or not 1<=len(rows)<=12:
        raise ValueError('Expected 1–12 explicit Studio caption intervals')
    stop=0
    for row in rows:
        if not isinstance(row,dict) or set(row)!={'start_s','end_s','text'}:
            raise ValueError('Expected text and explicit start/end for each caption')
        a,b,text=row['start_s'],row['end_s'],row['text']
        if (any(type(v) not in (int,float) or not math.isfinite(v) for v in (a,b))
                or not stop<=a<b<=300 or not isinstance(text,str) or not text.strip()
                or len(text.encode())>768):
            raise ValueError('Caption intervals must be ordered, bounded, and have nonempty text')
        stop=b
    request=json.dumps([r['text'] for r in rows],ensure_ascii=False).encode()
    if len(request)>16384:
        raise ValueError('Encoded caption request exceeds 16 KiB')
    with tempfile.TemporaryDirectory(prefix='studio-caption-translate-') as temp:
        staged=Path(temp)/'captions.json';staged.write_bytes(request)
        try:
            result,provenance=native.call('translation_native',['--captions',source,target,staged],60)
        except native.Unavailable as exc:
            exc.request_outcome_unknown=True
            raise
    if (result.get('schema')!=SCHEMA or result.get('source')!=source or result.get('target')!=target
            or result.get('strategy')!='lowLatency' or result.get('downloads_requested') is not False):
        raise ValueError('Unexpected caption translation receipt')
    status=result.get('status')
    if status in ('unavailable','exercise-blocked','exercise-failed') and result.get('translation_performed') is False:
        attempted=status=='exercise-failed'
        return {'schema':'studio.caption-translation/1','status':'blocked',
                'pair_status':result.get('pair_status'),'reason':result.get('reason'),
                'translation_performed':None if attempted else False,
                'request_outcome_unknown':attempted,'downloads_requested':False}
    translated=result.get('translated_captions')
    if (status!='headless-captions-pass' or result.get('pair_status')!='installed'
            or result.get('translation_performed') is not True or result.get('session_created') is not True
            or result.get('session_ready') is not True or result.get('session_can_request_downloads') is not False
            or not isinstance(translated,list) or len(translated)!=len(rows)
            or any(type(t) is not str or not t.strip() or len(t.encode())>4096 for t in translated)):
        raise ValueError('Invalid installed-only caption translation result')
    import hashlib
    digest='sha256:'+hashlib.sha256(raw).hexdigest()
    if fsutil.sha256_file(path)!=digest:
        raise ValueError('Caption sidecar changed during translation')
    return {'schema':'studio.caption-translation/1','status':'generated-needs-review',
            'source':source,'target':target,'source_sha256':digest,'translation_performed':True,
            'downloads_requested':False,'provenance':provenance,
            'captions':[{'start_s':r['start_s'],'end_s':r['end_s'],'original_text':r['text'],'generated_text':t}
                        for r,t in zip(rows,translated)]}
