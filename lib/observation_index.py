"""Bounded source-bound SoundAnalysis index and queries."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import tempfile
import time
import unicodedata

from . import workspace


def in_workspace(value, write=False):
    path=Path(value)
    policy=workspace.active()
    if policy is not None:
        authorized=policy.asset(path,write=write)
        if not policy.beneath(authorized,policy.root):
            raise workspace.Denied('Observation index assets must be inside the workspace')
    return path


SCHEMA = 'studio.observation-index/1'
MAX_JSON = 16 * 1024**2
MAX_ROWS = 20000
MAX_REPORTS = 16
MAX_MEDIA = 8 * 1024**3
DIGEST = re.compile(r'sha256:[a-f0-9]{64}')
LIMITS = ['Advisory model-score windows, not event truth or calibrated probabilities.',
          'Overlapping windows are separate observations, not independent event counts.',
          'Only decoded_audio_local time is indexed; no edit-revision/frame mapping.',
          'Digests bind bytes at check time, not authenticated authors or hostile concurrent writers.',
          'Private local paths/labels are retained; this bundle is not a sanitised public export.']
MIXED_LIMITS = [
    'Each row declares its producer clock. Time filters apply on each row’s own clock.',
    'Shot and visual times are nominal and do not establish source frame identity or edit time.',
    'A text match returns the whole machine-transcript span, not token timing or verified speech.',
    'Visual rows are sampled availability observations. Scores and embeddings are not indexed.',
    *LIMITS[:2], *LIMITS[3:],
]


def require(value, message):
    if not value:
        raise ValueError(message)


def number(value, low=0, high=1e9):
    require(type(value) in (int, float) and math.isfinite(value) and low <= value <= high, 'invalid bounded number')
    return value


def digest(raw):
    return 'sha256:' + hashlib.sha256(raw).hexdigest()


def raw_json(value):
    return (json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':'))+'\n').encode()


def regular_bytes(path, limit=MAX_JSON):
    path = in_workspace(path)
    fd = os.open(path, os.O_RDONLY | getattr(os,'O_NOFOLLOW',0) | getattr(os,'O_NONBLOCK',0))
    try:
        a = os.fstat(fd)
        require(stat.S_ISREG(a.st_mode) and a.st_size <= limit, 'bounded regular metadata required')
        with os.fdopen(fd,'rb',closefd=False) as f:
            raw = f.read(limit+1)
        b = os.fstat(fd)
        require(len(raw) <= limit and (a.st_size,a.st_mtime_ns,a.st_ctime_ns)==(b.st_size,b.st_mtime_ns,b.st_ctime_ns), 'metadata changed during read')
        return raw
    finally:
        os.close(fd)


def parse(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result, 'duplicate JSON key')
            result[key] = value
        return result
    def invalid(_):
        raise ValueError('nonfinite JSON')
    def finite(text):
        value=float(text);require(math.isfinite(value),'nonfinite JSON');return value
    return json.loads(raw,object_pairs_hook=pairs,parse_constant=invalid,parse_float=finite)


def source_hash(path, max_bytes=MAX_MEDIA):
    path = in_workspace(path)
    deadline = time.monotonic()+30
    fd = os.open(path,os.O_RDONLY | getattr(os,'O_NOFOLLOW',0) | getattr(os,'O_NONBLOCK',0))
    try:
        a = os.fstat(fd)
        require(stat.S_ISREG(a.st_mode) and a.st_size <= max_bytes, 'source must be regular and <=8 GiB')
        h = hashlib.sha256();read_count=0
        with os.fdopen(fd,'rb',closefd=False) as f:
            while True:
                require(time.monotonic() <= deadline,'source hash cooperative deadline exceeded')
                block = f.read(1 << 20)
                if not block:
                    break
                read_count+=len(block);require(read_count<=a.st_size,'source grew during hashing')
                h.update(block)
        b = os.fstat(fd)
        require((a.st_size,a.st_mtime_ns,a.st_ctime_ns)==(b.st_size,b.st_mtime_ns,b.st_ctime_ns),'source changed during hashing')
        return 'sha256:'+h.hexdigest(),a.st_size
    finally:
        os.close(fd)


def extract(path, raw):
    report = parse(raw)
    require(isinstance(report,dict),'Expected a source-bound report object')
    if report.get('schema')!='studio.sound-events/1':
        from . import observation_adapters
        return observation_adapters.extract(path, raw, report)
    require(report.get('status') in ('ok','partial') and report.get('time_base')=='decoded_audio_local','unsupported report status/time base')
    source = report['source']
    require(isinstance(source,dict) and isinstance(source.get('path'),str) and Path(source['path']).is_absolute(),'absolute source path required')
    require(isinstance(source.get('sha256'),str) and DIGEST.fullmatch(source['sha256']),'source digest required')
    origin = source.get('audio_start_s')
    if origin is not None:
        number(origin,-86400,86400)
    lo,hi = report['span'];number(lo,0,86400);number(hi,lo,86700);require(0 < hi-lo <= 300.001,'report span exceeds profile')
    labels = report['curated_labels']
    require(isinstance(labels,list) and 0 < len(labels) <= 64 and all(isinstance(x,str) and re.fullmatch(r'[A-Za-z0-9_ -]{1,80}',x) for x in labels) and len(set(labels))==len(labels),'bounded unique labels required')
    threshold=number(report['threshold'],0,1)
    windows = report['windows'];require(isinstance(windows,list) and len(windows)<=1024,'bounded window list required')
    rows=[];report_digest=digest(raw)
    for i,window in enumerate(windows):
        a=number(window['start_s'],lo,hi);b=number(window['end_s'],a,hi);require(b>a,'empty or reversed window')
        scores=window['scores'];require(isinstance(scores,list) and len(scores)<=len(labels),'invalid score list')
        seen=set()
        for score in scores:
            label=score['label'];require(label in labels and label not in seen,'unknown or duplicate score label');seen.add(label)
            value=number(score['score'],0,1)
            identity=digest(raw_json([report_digest,i,label]))
            rows.append({'id':'obs_'+identity[7:],'report_sha256':report_digest,'window':i,'label':label,
                         'start_s':a,'end_s':b,'model_score':value,'producer_threshold':threshold,
                         'source_pts_range':None if origin is None else [origin+a,origin+b]})
        require(len(rows)<=MAX_ROWS,'too many rows')
    uncovered=report['uncovered_ranges'];require(isinstance(uncovered,list) and len(uncovered)<=1025,'invalid uncovered ranges')
    for a,b in uncovered:
        number(a,lo,hi);number(b,a,hi);require(b>a,'empty uncovered range')
    # Full native/model/provenance details remain available at the pinned producer report.
    require(isinstance(report.get('provenance'),dict) and isinstance(report.get('native'),dict),'producer provenance required')
    meta={'path':str(path),'sha256':report_digest,'source_path':source['path'],'source_sha256':source['sha256'],
          'time_base':'decoded_audio_local','span':[lo,hi],'uncovered_ranges':uncovered,'labels':labels}
    return meta,rows


def create(paths):
    require(1 <= len(paths) <= MAX_REPORTS,'1..16 explicit reports required')
    reports=[];rows=[];seen=set();sources={};read_bytes=0
    for path in sorted({str(Path(p).absolute()) for p in paths}):
        raw=regular_bytes(path);read_bytes+=len(raw);require(read_bytes<=32*1024**2,'total metadata exceeds 32 MiB')
        if digest(raw) in seen:
            continue
        seen.add(digest(raw));meta,items=extract(path,raw)
        require(len(rows)+len(items)<=MAX_ROWS,'index exceeds 20000 rows')
        if meta['source_path'] not in sources:
            sources[meta['source_path']]=source_hash(meta['source_path'], MAX_MEDIA-sum(x[1] for x in sources.values()))
        require(sources[meta['source_path']][0]==meta['source_sha256'],'stale source; regenerate observations')
        require(sum(x[1] for x in sources.values())<=MAX_MEDIA,'total source validation exceeds 8 GiB')
        reports.append(meta);rows.extend(items);require(len(rows)<=MAX_ROWS,'index exceeds 20000 rows')
    rows.sort(key=lambda r:(r['report_sha256'], -1 if r['start_s'] is None else r['start_s'],
                           -1 if r['end_s'] is None else r['end_s'],r['window'],r['label']))
    mixed = any('adapter' in report for report in reports)
    return {'schema':SCHEMA,'profile':'source-observations-v1' if mixed else 'sound-event-windows-v1',
            'reports':reports,'rows':rows,'limitations':MIXED_LIMITS if mixed else LIMITS}


def build(paths,out):
    result=create(paths);raw=raw_json(result);require(len(raw)<=MAX_JSON,'index exceeds 16 MiB')
    out=in_workspace(out,write=True);out.mkdir(mode=0o700)
    # Fresh private bundle; publish only the fully written/fsynced metadata.
    with tempfile.NamedTemporaryFile(dir=out,delete=False) as f:
        stage=Path(f.name);f.write(raw);f.flush();os.fsync(f.fileno())
    os.replace(stage,out/'index.json')
    return {'schema':SCHEMA,'status':'indexed','path':str(out/'index.json'),'revision':digest(raw),
            'reports':len(result['reports']),'rows':len(result['rows']),'advisory':True}


def tokens(text):
    return re.findall(r'[^\W_]+', unicodedata.normalize('NFKC',text).casefold())


def health():
    match = tokens('Ａ red, DOOR!') == ['a','red','door']
    return {'status':'fixture-token-pass' if match else 'fixture-token-fail',
            'scope':'literal normalized text only; producer accuracy is separate'}


def query(path,revision,label=None,start=0,end=None,min_score=.5,limit=20,text=None):
    require(isinstance(revision,str) and DIGEST.fullmatch(revision),'expected index revision digest required')
    number(start,0,86700)
    if end is not None:
        number(end,start,86700);require(end>start,'query needs a nonempty half-open range')
    number(min_score,0,1);require(type(limit) is int and 1<=limit<=100,'limit 1..100 required')
    raw=regular_bytes(path);require(digest(raw)==revision,'index revision conflict')
    value=parse(raw);require(isinstance(value,dict) and value.get('schema')==SCHEMA and
                             value.get('profile') in ('sound-event-windows-v1','source-observations-v1'),'unknown index profile')
    require(isinstance(value.get('reports'),list) and 1<=len(value['reports'])<=MAX_REPORTS and isinstance(value.get('rows'),list) and len(value['rows'])<=MAX_ROWS,'invalid index bounds')
    # Re-extract from pinned reports to validate stored rows as well as their source/report revisions.
    paths=[r['path'] for r in value['reports']]
    for report in value['reports']:
        require(digest(regular_bytes(report['path']))==report['sha256'],'producer report revision conflict')
    expected=create(paths);require(value==expected,'index contents differ from pinned producer reports')
    labels={x for r in value['reports'] for x in r['labels']}
    require(label is None or isinstance(label,str) and label in labels,'unknown label; only exact recorded labels supported')
    context={r['sha256']:r for r in value['reports']}
    if text is not None:
        require(isinstance(text,str) and 0<len(text)<=160 and bool(tokens(text)),
                'Expected bounded literal text query')
    phrase = None if text is None else tokens(text)
    def match(row):
        if label is not None and row['label'] != label:
            return False
        if 'model_score' in row and row['model_score'] < min_score:
            return False
        if phrase is not None:
            words = tokens(row.get('text',''))
            if not any(words[i:i+len(phrase)]==phrase for i in range(len(words))):
                return False
        a,b = row['start_s'],row['end_s']
        if a is None:
            return start==0 and end is None
        if a==b:
            return a>=start and (end is None or a<end)
        return b>start and (end is None or a<end)
    hits=[r for r in value['rows'] if match(r)]
    return {'schema':'studio.observation-query/1','status':'ok','revision':revision,'advisory':True,
            'matches':[{**r,'source_path':context[r['report_sha256']]['source_path'],'source_sha256':context[r['report_sha256']]['source_sha256'],'report_path':context[r['report_sha256']]['path'],'time_base':context[r['report_sha256']]['time_base']} for r in hits[:limit]],
            'total_matches':len(hits),'truncated':len(hits)>limit,'uncovered_ranges_by_report':[{'report_sha256':r['sha256'],'ranges':r['uncovered_ranges']} for r in value['reports']],
            'limitations':value['limitations']+['Empty matches do not establish event absence or coverage.']}



def response(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except workspace.Denied:
        return {'status':'refused','code':'workspace.escape','message':'Observation index assets must be inside the workspace','matches':[]}
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError) as exc:
        return {'status':'refused','code':'observations.invalid_or_stale','message':str(exc)[:600],'matches':[]}
