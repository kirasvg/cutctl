"""Scoped review-surface judgments. No CLI/MCP mutation interface or role input.

Local provenance is not authentication: a filesystem owner or browser automation
can imitate a person. Records are never critic overrides or transferable approval.
"""
import contextlib
import datetime
from fractions import Fraction
import json
import os
from pathlib import Path
import re
import stat
from . import diagnostics as D,fsutil,media,notes,project,revisions,entities

SCHEMA='studio.verdict/1'
MAX_BYTES=8*1024*1024
SCOPES=('picture','sound','picture_sound')
DECISIONS=('accept','fix','reject')


def schema():
    digest={'type':'string','pattern':'^sha256:[0-9a-f]{64}$'}
    integer={'type':'integer','minimum':1}
    def obj(props,required=None):return {'type':'object','additionalProperties':False,'properties':props,'required':list(props) if required is None else required}
    return {'$schema':'http://json-schema.org/draft-07/schema#',**obj({
        'schema':{'const':SCHEMA},'id':integer,'revision':integer,'actor':{'const':'person'},
        'decision':{'enum':list(DECISIONS),'type':'string'},'scope':{'enum':list(SCOPES),'type':'string'},
        'edit_digest':digest,'edit_digest_kind':{'const':'studio.project/1: edit plus planning'},'media_digest':digest,'sidecar_digest':digest,
        'head_revision':digest,'target':obj({'kind':{'enum':['revision','shot'],'type':'string'},'shot_id':{'anyOf':[{'type':'string'},{'type':'null'}]},
            'frames':{'type':'array','minItems':2,'maxItems':2,'items':{'type':'integer','minimum':0}},'rate':obj({'num':integer,'den':integer})}),
        'reason':{'type':'string','maxLength':4000},'recorded_at':{'type':'string'},
        'supersedes':{'anyOf':[integer,{'type':'null'}]},'provenance':obj({'surface':{'const':'studio-review'},'session':{'type':'string','minLength':1}}),
        'overrides_floor':{'const':False}})}


def _read(path,default):
    try:fd=os.open(path,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0)|getattr(os,'O_NONBLOCK',0))
    except FileNotFoundError:return default,None
    try:
        info=os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size>MAX_BYTES:raise ValueError('Review metadata must be regular and <=8 MiB')
        with os.fdopen(fd,'rb',closefd=False) as f:raw=f.read(MAX_BYTES+1)
        if len(raw)>MAX_BYTES:raise ValueError('Review metadata exceeds 8 MiB')
        return json.loads(raw),D.digest(raw)
    finally:os.close(fd)


def _rows(data):
    from .operation_registry import matches
    if not isinstance(data,dict) or any(not isinstance(data.get(k,[]),list) or any(not isinstance(r,dict) for r in data.get(k,[])) for k in ('notes','asks')):raise ValueError('Invalid notes store')
    rows=data.get('verdicts',[])
    if not isinstance(rows,list) or len(rows)>10000:raise ValueError('Invalid verdict collection')
    for i,row in enumerate(rows,1):
        if not matches(row,schema()) or row['id']!=i:raise ValueError('Invalid verdict history; preserve it for review')
    return rows


@contextlib.contextmanager
def _locks(edit,write=False):
    store,_=notes.paths(edit);index=revisions._state(edit)
    # Same ordering as ops/prune: lifetime -> document -> feedback -> index.
    with revisions.lifetime(edit),revisions.file_lock(Path(str(edit)+'.lock'),exclusive=False), \
         revisions.file_lock(Path(str(store)+'.lock'),exclusive=write),revisions.file_lock(index.with_suffix('.lock'),exclusive=write):
        yield store,index


def _stamp(path):
    st=Path(path).lstat()
    if not stat.S_ISREG(st.st_mode):raise ValueError('Review media must be a regular archive')
    return (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)


def _movie(path,cache=None,fresh=False):
    signature=_stamp(path);key=(str(path),signature)
    if not fresh and cache is not None and key in cache:return cache[key]
    digest=fsutil.sha256_file(path)
    try:info=media.probe(str(path))['video']
    except SystemExit as exc:raise ValueError('Cannot verify revision media') from exc
    if _stamp(path)!=signature:raise ValueError('Media changed during review binding')
    if not info or not info.get('frames'):raise ValueError('Review needs verified frame count/rate')
    rate=Fraction(info['fps_str']);value=(digest,{'num':rate.numerator,'den':rate.denominator},info['frames'])
    if cache is not None:
        if len(cache)>=32:cache.clear()
        cache[key]=value
    return value


def _snapshot(edit,index,version,cache=None,fresh=False):
    rows,index_digest=_read(index,[])
    if not isinstance(rows,list):raise ValueError('Invalid revision index')
    completed=[r for r in rows if r.get('status')=='complete' and r.get('media_state') not in ('pruning','pruned') and Path(r.get('file','')).is_file()]
    latest=max((r['version'] for r in completed),default=None)
    version=latest if version is None else int(version)
    revision=next((r for r in completed if r['version']==version),None)
    head=D.digest(edit.read_bytes());project_digest='sha256:'+project.digest(edit)
    common={'latest':latest,'head_project':project_digest,'head':head}
    if revision is None:return dict(common,binding=None,shots=[],reason='Revision media is unavailable')
    recorded=str(revision.get('edit_digest','')).removeprefix('sha256:')
    if not re.fullmatch('[a-f0-9]{64}',recorded):return dict(common,binding=None,shots=[],reason='Render lacks a recorded edit digest; rerender before judging it')
    movie=Path(revision['file']);side,side_digest=_read(Path(str(movie)+'.studio.json'),{})
    digest,rate,count=_movie(movie,cache,fresh);shots=side.get('shots',[]);offset=0;seen=set()
    if not isinstance(shots,list) or not shots:raise ValueError('Render lacks shot ranges')
    for shot in shots:
        if type(shot.get('start')) is not int or type(shot.get('frames')) is not int or shot['start']!=offset or shot['frames']<=0:raise ValueError('Invalid rendered shot ranges')
        offset+=shot['frames']
        if shot.get('id'):
            if not isinstance(shot['id'],str) or not re.fullmatch(entities.PATTERN,shot['id']):raise ValueError('Invalid rendered shot identity')
            if shot['id'] in seen:raise ValueError('Duplicate rendered shot identity')
            seen.add(shot['id'])
    if offset!=count:raise ValueError('Rendered shot ranges disagree with media frame count')
    binding={'document':str(edit),'revision':version,'edit_digest':'sha256:'+recorded,'media_digest':digest,'sidecar_digest':side_digest,
             'head_revision':head,'head_project_digest':project_digest,'index_digest':index_digest,'rate':rate,'frames':count}
    return dict(common,binding=binding,shots=shots,reason=None)


def _key(row):return (row['revision'],row['scope'],row['target']['kind'],row['target']['shot_id'])


def _view(rows,snapshot):
    binding=snapshot['binding'];latest={_key(r):r['id'] for r in rows};out=[]
    for row in rows:
        if latest[_key(row)]!=row['id']:state='superseded'
        elif row['revision']!=snapshot['latest'] or row['edit_digest']!=snapshot['head_project']:state='stale'
        elif binding is None or row['revision']!=binding['revision']:state='unverified'
        elif row['media_digest']!=binding['media_digest'] or row['sidecar_digest']!=binding['sidecar_digest']:state='stale'
        else:state='current'
        out.append(dict(row,state=state))
    return {'binding':binding,'shots':snapshot['shots'],'reason':snapshot['reason'],'verdicts':out,
            'historical':bool(binding and (binding['edit_digest']!=snapshot['head_project'] or binding['revision']!=snapshot['latest'])),
            'provenance_limit':'Local review-surface provenance; not human authentication. Critic failures still apply.'}


def view(edit,version=None,cache=None,bind=True):
    edit=Path(edit).resolve();store,_=notes.paths(edit)
    # Ordinary agent-note reads with no verdicts need no media hashing or new locks.
    if not bind and not _rows(_read(store,{'notes':[]})[0]):return {'verdicts':[]}
    with _locks(edit) as (store,index):
        data,_=_read(store,{'notes':[]});rows=_rows(data)
        return _view(rows,_snapshot(edit,index,version,cache))


def _append_from_review(edit,payload,session):
    """Only review.State calls this; actor/provenance are server values, not inputs."""
    allowed={'binding','decision','scope','shot_id','reason'}
    if set(payload)-allowed or not isinstance(payload.get('binding'),dict):raise ValueError('Expected a review binding and scoped decision')
    if payload.get('decision') not in DECISIONS or payload.get('scope') not in SCOPES:raise ValueError('Choose a verdict and picture/sound scope')
    reason=payload.get('reason','')
    if not isinstance(reason,str) or len(reason)>4000:raise ValueError('Verdict reason is limited to 4000 characters')
    edit=Path(edit).resolve()
    with _locks(edit,True) as (store,index):
        data,_=_read(store,{'schema':notes.SCHEMA,'notes':[]});rows=_rows(data)
        snapshot=_snapshot(edit,index,payload['binding'].get('revision'),fresh=True);binding=snapshot['binding']
        if binding is None or binding!=payload['binding']:raise ValueError('Review changed; refresh before submitting a verdict')
        if binding['edit_digest']!=snapshot['head_project'] or binding['revision']!=snapshot['latest']:
            raise ValueError('Historical render: choose the latest render of the current edit before leaving a verdict')
        target={'kind':'revision','shot_id':None,'frames':[0,binding['frames']],'rate':binding['rate']}
        if payload.get('shot_id') is not None:
            match=[s for s in snapshot['shots'] if s.get('id')==payload['shot_id']]
            if len(match)!=1:raise ValueError('Shot verdict needs an exact rendered stable ID; no name fallback')
            shot=match[0];target.update(kind='shot',shot_id=shot['id'],frames=[shot['start'],shot['start']+shot['frames']])
        row={'schema':SCHEMA,'id':len(rows)+1,'revision':binding['revision'],'actor':'person',
             'decision':payload['decision'],'scope':payload['scope'],'target':target,'reason':reason,
             'edit_digest':binding['edit_digest'],'edit_digest_kind':'studio.project/1: edit plus planning',
             'media_digest':binding['media_digest'],'sidecar_digest':binding['sidecar_digest'],'head_revision':binding['head_revision'],
             'recorded_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),
             'provenance':{'surface':'studio-review','session':session},'overrides_floor':False,'supersedes':None}
        previous=[r for r in rows if _key(r)==_key(row)]
        if previous:row['supersedes']=previous[-1]['id']
        rows.append(row);data['verdicts']=rows;_rows(data)
        raw=(json.dumps(data,indent=1,allow_nan=False)+'\n').encode()
        if len(raw)>MAX_BYTES:raise ValueError('Review store exceeds the bounded metadata limit')
        # Legacy indexes lack media digests. Backfill only after all validation,
        # so metadata-only prune can resolve every recorded verdict reference.
        index_rows,_=_read(index,[])
        current=next(r for r in index_rows if r['version']==binding['revision'])
        if current.get('media_digest')!=binding['media_digest']:
            current['media_digest']=binding['media_digest']
            fsutil.atomic_write(index,(json.dumps(index_rows,indent=1)+'\n').encode())
        fsutil.atomic_write(store,raw)
        return row
