"""Bounded revision-prune planning and explicit journaled execution."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat

from . import notes, revisions, runtime, fsutil

MAX_METADATA=8*1024*1024
MAX_REVISIONS=10000
STEMS=('score.wav','sfx.wav','location.wav','mix.wav')


class Refused(ValueError):
    def __init__(self,code,message):super().__init__(message);self.code=code


def digest(raw):return 'sha256:'+hashlib.sha256(raw).hexdigest()


def read_metadata(path,missing=None,limit=MAX_METADATA):
    try:
        initial=path.lstat()
        if not stat.S_ISREG(initial.st_mode) or initial.st_size>limit:raise Refused('prune.metadata','Metadata must be a regular file <=%d bytes: '%limit+str(path))
        fd=os.open(path,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0)|getattr(os,'O_NONBLOCK',0))
    except FileNotFoundError:return missing,None
    try:
        info=os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size>limit:raise Refused('prune.metadata','Metadata must be a regular file <=%d bytes: '%limit+str(path))
        with os.fdopen(fd,'rb',closefd=False) as f:raw=f.read(limit+1)
        if len(raw)>limit:raise Refused('prune.metadata','Metadata grew beyond %d bytes: '%limit+str(path))
        try:return json.loads(raw),digest(raw)
        except (ValueError,UnicodeError,RecursionError) as exc:raise Refused('prune.metadata','Invalid JSON metadata: '+str(path)) from exc
    finally:os.close(fd)


def archive_info(path,root):
    """Never traverse an archive symlink, even when its target stays inside root."""
    try:relative=path.relative_to(root)
    except ValueError:raise Refused('prune.path','Path is not in the canonical revision archive: '+str(path))
    cursor=root
    pieces=(None,)+relative.parts
    for i,piece in enumerate(pieces):
        if piece is not None:cursor=cursor/piece
        try:info=cursor.lstat()
        except FileNotFoundError:return None
        if stat.S_ISLNK(info.st_mode):raise Refused('prune.path','Archive symlink refused: '+str(cursor))
        if i<len(pieces)-1 and not stat.S_ISDIR(info.st_mode):raise Refused('prune.path','Archive parent is not a directory: '+str(cursor))
    return info


def reference_versions(value,rows,reason,protected):
    """Read all machine references conservatively, including resolved notes/threads.

    Unknown future acceptance encodings refuse rather than silently lose evidence.
    """
    found=False
    if isinstance(value,dict):
        for key,item in value.items():
            if key in ('revision','version','render_revision','edit_digest','media_digest','video_digest','video') and item is not None:
                matches=[]
                if type(item) is int:matches=[r['version'] for r in rows if r['version']==item]
                elif isinstance(item,str):
                    if key=='video':matches=[r['version'] for r in rows if item in (r.get('file'),r.get('requested'))]
                    elif re.fullmatch(r'(sha256:)?[0-9a-f]{64}',item):
                        bare=item.removeprefix('sha256:')
                        matches=[r['version'] for r in rows if any(str(r.get(k,'')).removeprefix('sha256:')==bare for k in ('edit_digest','media_digest','video_digest'))]
                    elif item.isdecimal():matches=[r['version'] for r in rows if r['version']==int(item)]
                if not matches:raise Refused('prune.reference','Unresolved '+reason+' reference '+key+'='+repr(item))
                for version in matches:protected[version].add(reason)
                found=True
            elif isinstance(item,(dict,list)):found=reference_versions(item,rows,reason,protected) or found
    elif isinstance(value,list):
        for item in value:found=reference_versions(item,rows,reason,protected) or found
    return found


def _plan(edit,keep_last):
    index=revisions._state(edit);root=runtime.revision_dir(edit);store,_=notes.paths(edit)
    _,edit_hash=read_metadata(edit)
    if edit_hash is None:raise Refused('prune.edit','Edit must exist: '+str(edit))
    rows,index_hash=read_metadata(index,[]);feedback,feedback_hash=read_metadata(store,{'notes':[]})
    if not isinstance(rows,list) or len(rows)>MAX_REVISIONS:raise Refused('prune.metadata','Revision index must be an array of at most 10,000 records')
    if not isinstance(feedback,dict):raise Refused('prune.metadata','Feedback store must be an object')
    versions=set();videos={};reasons={};folders={}
    for row in rows:
        if not isinstance(row,dict) or type(row.get('version')) is not int or row['version']<1 or row['version'] in versions:
            raise Refused('prune.metadata','Revision versions must be unique positive integers')
        if type(row.get('draft')) is not bool or row.get('status') not in ('complete','failed','rendering','pruned'):
            raise Refused('prune.metadata','Unknown revision draft/status; refusing to guess retention')
        if 'pinned' in row and type(row['pinned']) is not bool:raise Refused('prune.metadata','pinned must be a boolean')
        version=row['version'];versions.add(version);reasons[version]=set()
        folder=root/('%04d'%version);video=folder/'render.mp4';folders[version]=folder
        declared=row.get('file')
        if not isinstance(declared,str):raise Refused('prune.path','Revision file must name its canonical render.mp4')
        actual=Path(os.path.abspath(edit.parent/declared))
        if actual!=video:raise Refused('prune.path','Noncanonical revision file refused: '+declared)
        videos[version]=archive_info(video,root)
        if videos[version] is not None and not stat.S_ISREG(videos[version].st_mode):raise Refused('prune.path','Render is not a regular file: '+str(video))
        if row.get('pinned'):reasons[version].add('pin')
        if row['status']=='rendering':reasons[version].add('incomplete_render')
        if row.get('media_state')=='pruning':reasons[version].add('pending_prune')
    for version in sorted(versions,reverse=True)[:keep_last]:reasons[version].add('latest_k')
    for draft in (False,True):
        available=[r['version'] for r in rows if r['draft']==draft and r['status']=='complete' and r.get('media_state') not in ('pruning','pruned') and videos[r['version']] is not None and videos[r['version']].st_size>0]
        if available:reasons[max(available)].add('newest_available_draft' if draft else 'newest_available_final')
    for key in ('notes','asks','verdicts','acceptance','acceptances','acceptance_records'):
        records=feedback.get(key,[])
        if not isinstance(records,list) or any(not isinstance(r,dict) for r in records):raise Refused('prune.metadata','Feedback '+key+' must be an array of objects')
        for record in records:
            if not reference_versions(record,rows,key,reasons):raise Refused('prune.reference','Unanchored '+key+' record; no safe retention plan')
    pins=feedback.get('pins',[])
    if not isinstance(pins,list):raise Refused('prune.metadata','Feedback pins must be an array')
    for version in pins:
        if type(version) is not int or version not in versions:raise Refused('prune.reference','Invalid feedback pin')
        reasons[version].add('pin')
    # Unknown collections may be future verdicts; inspect their machine references too.
    known={'schema','notes','asks','verdicts','acceptance','acceptances','acceptance_records','pins'}
    for key,value in feedback.items():
        if key not in known and isinstance(value,(dict,list)):
            if not reference_versions(value,rows,'feedback:'+key,reasons) and value:
                raise Refused('prune.reference','Unknown feedback collection needs an explicit retention reader: '+key)
    candidates=[]
    for row in sorted(rows,key=lambda r:r['version']):
        version=row['version']
        if reasons[version] or row['status']=='pruned':continue
        folder=folders[version]
        for path in [folder/'render.mp4']+[folder/'render_stems'/name for name in STEMS]:
            info=archive_info(path,root)
            if info is None:continue
            if not stat.S_ISREG(info.st_mode):raise Refused('prune.path','Candidate is not a regular file: '+str(path))
            if root.stat().st_dev!=info.st_dev:raise Refused('prune.path','Candidate is on a different device: '+str(path))
            candidates.append({'version':version,'path':str(path),'relative_path':str(path.relative_to(root)),
                               'size_bytes':info.st_size,'allocated_bytes':info.st_blocks*512 if hasattr(info,'st_blocks') else None,
                               'device_id':info.st_dev,'inode':info.st_ino,'link_count':info.st_nlink,
                               'mtime_ns':info.st_mtime_ns,'ctime_ns':info.st_ctime_ns})
    grouped={}
    for candidate in candidates:grouped.setdefault((candidate['device_id'],candidate['inode']),[]).append(candidate)
    allocated=None if any(v[0]['allocated_bytes'] is None for v in grouped.values()) else sum(v[0]['allocated_bytes'] for v in grouped.values())
    exclusive=[v for v in grouped.values() if v[0]['link_count']==len(v)]
    upper=None if any(v[0]['allocated_bytes'] is None for v in exclusive) else sum(v[0]['allocated_bytes'] for v in exclusive)
    result={'schema':'studio.prune.plan/1','dry_run':True,'execution_supported':True,'edit':str(edit),'archive_root':str(root),'keep_last':keep_last,
            'inputs':{'edit_sha256':edit_hash,'index_sha256':index_hash,'feedback_sha256':feedback_hash},
            'retained':[{'version':v,'reasons':sorted(reasons[v])} for v in sorted(versions) if reasons[v]],
            'candidates':candidates,'totals':{'file_count':len(candidates),'logical_bytes':sum(c['size_bytes'] for c in candidates),
                'unique_file_bytes':sum(v[0]['size_bytes'] for v in grouped.values()),'allocated_bytes':allocated,
                'fully_unlinked_block_upper_bound_bytes':upper,'inodes_with_remaining_links':sum(v[0]['link_count']>len(v) for v in grouped.values())},
            'unverified':['This plan deletes nothing; execution requires this exact saved plan and revalidation under exclusive locks.',
                          'Locks coordinate cooperating writers only; hostile filesystem races and old writers ignoring locks are outside this policy.',
                          'Newest available final/draft means complete metadata and a nonempty regular archive; this is not a decode or quality check.',
                          'Allocation counts are not reclaimable-byte promises: APFS clones/snapshots/compression and open files can retain storage.',
                          'Requested-output aliases, unknown files, stills, sidecars, journals and operation snapshots are never candidates.',
                          'Zero-byte no-follow coordination lock files can be created; project/feedback/revision contents are unchanged.']}
    result['plan_id']=digest(json.dumps(result,sort_keys=True,separators=(',',':')).encode())
    return result


def plan(edit,keep_last=3):
    if type(keep_last) is not int or not 0<=keep_last<=MAX_REVISIONS:raise Refused('prune.keep-last','keep-last must be an integer in 0..10000')
    edit=Path(edit).expanduser().resolve()
    if not edit.is_file():raise Refused('prune.edit','Edit must exist as a regular file: '+str(edit))
    store,_=notes.paths(edit);index=revisions._state(edit)
    try:
        with revisions.lifetime(edit,exclusive=True,nonblocking=True):
            with revisions.file_lock(Path(str(store)+'.lock'),exclusive=False,nonblocking=True):
                with revisions.file_lock(index.with_suffix('.lock'),exclusive=False,nonblocking=True):
                    return _plan(edit,keep_last)
    except RecursionError as exc:raise Refused('prune.metadata','Feedback nesting exceeds safe planning depth') from exc
    except BlockingIOError as exc:raise Refused('prune.busy','A render or feedback/index writer holds this edit lock; retry after it finishes') from exc
    except ValueError as exc:
        if isinstance(exc,Refused):raise
        raise Refused('prune.lock','Unsafe coordination lock: '+str(exc)) from exc
    except OSError as exc:raise Refused('prune.path','Unsafe/unreadable archive metadata or lock: '+str(exc)) from exc


def _save(path,value):
    fsutil.atomic_write(path,(json.dumps(value,indent=2,allow_nan=False)+'\n').encode())


def _checkpoint(stage,index=None):
    """Fault-injection boundary for durability tests; no production side effect."""


def _journal(edit,plan_id,create=False):
    if not re.fullmatch(r'sha256:[a-f0-9]{64}',plan_id):raise Refused('prune.plan','Invalid plan ID')
    base=edit.parent/('.'+edit.name+'.prune');folder=base/plan_id.split(':')[1]
    for path in (base,folder):
        if create:
            try:
                path.mkdir(mode=0o700)
                fd=os.open(path.parent,os.O_RDONLY)
                try:os.fsync(fd)
                finally:os.close(fd)
            except FileExistsError:pass
        info=path.lstat()
        if not stat.S_ISDIR(info.st_mode) or path.is_symlink():raise Refused('prune.path','Unsafe prune journal directory')
    return folder


def _check_plan(saved,edit):
    if not isinstance(saved,dict) or saved.get('schema')!='studio.prune.plan/1' or saved.get('edit')!=str(edit) or saved.get('archive_root')!=str(runtime.revision_dir(edit)):
        raise Refused('prune.plan','Wrong plan schema/edit/archive')
    body=dict(saved);plan_id=body.pop('plan_id',None)
    if plan_id!=digest(json.dumps(body,sort_keys=True,separators=(',',':')).encode()):raise Refused('prune.plan','Plan digest mismatch')
    for c in saved['candidates']:
        folder=runtime.revision_dir(edit)/('%04d'%c['version'])
        allowed=[folder/'render.mp4']+[folder/'render_stems'/n for n in STEMS]
        if Path(c['path']) not in allowed or c['relative_path']!=str(Path(c['path']).relative_to(runtime.revision_dir(edit))):raise Refused('prune.path','Noncanonical recorded candidate')
    return plan_id


def _index_transition(edit,journal,state,tag):
    index=revisions._state(edit)
    if state.get('index_intent') is None:
        rows,current=read_metadata(index,[])
        if current!=state['expected_index']:raise Refused('prune.stale','Revision index changed since this prune began')
        versions={c['version'] for c in state['_plan']['candidates']}
        if not versions:return
        for row in rows:
            if row['version'] in versions:row.update(media_state=tag,prune_plan_id=state['plan_id'])
        raw=(json.dumps(rows,indent=1)+'\n').encode()
        if len(raw)>MAX_METADATA:raise Refused('prune.metadata','Pruned revision index would exceed the metadata limit')
        state['index_intent']={'before':current,'after':digest(raw),'rows':rows}
        _persist(journal,state)
    intent=state['index_intent'];_,current=read_metadata(index,[])
    raw=(json.dumps(intent['rows'],indent=1)+'\n').encode()
    if digest(raw)!=intent['after']:raise Refused('prune.journal','Corrupt staged index')
    if current==intent['before']:
        fsutil.atomic_write(index,raw);_checkpoint('after_index_write')
    elif current!=intent['after']:raise Refused('prune.stale','Revision index conflicts with pending index transition')
    state['expected_index']=intent['after'];state['index_intent']=None
    _persist(journal,state)


def _persist(journal,state):_save(journal/'state.json',{k:v for k,v in state.items() if k!='_plan'})


def _available_bytes(path):
    v=os.statvfs(path);return v.f_bavail*(v.f_frsize or v.f_bsize)


def _drive(edit,journal,state,saved):
    files=saved['candidates'];count=state.get('completed_count')
    if type(count) is not int or not 0<=count<=len(files) or state.get('intent') not in (None,count):raise Refused('prune.journal','Invalid journal progress')
    if state.get('phase')=='complete':return state['result']
    if state.get('phase') not in ('prepared','deleting','marking'):raise Refused('prune.journal','Unknown journal phase')
    _,head=read_metadata(edit);_,feedback=read_metadata(notes.paths(edit)[0],{})
    if head!=saved['inputs']['edit_sha256'] or feedback!=saved['inputs']['feedback_sha256']:raise Refused('prune.stale','Edit/feedback changed; no further files removed')
    state['_plan']=saved
    if state['phase']=='prepared':
        _index_transition(edit,journal,state,'pruning')
        state['phase']='deleting';_persist(journal,state)
    elif state.get('index_intent') is None:
        if read_metadata(revisions._state(edit),[])[1]!=state['expected_index']:raise Refused('prune.stale','Revision index changed; no further files removed')
    done={}
    for c in files[:count]:
        key=(c['device_id'],c['inode']);done[key]=done.get(key,0)+1
    for i in range(count,len(files)):
        c=files[i];path=Path(c['path']);info=archive_info(path,runtime.revision_dir(edit));key=(c['device_id'],c['inode'])
        if info is None:
            if state.get('intent')!=i:raise Refused('prune.stale','Unrecorded missing candidate: '+str(path))
            state['recovered_missing_intents']+=1
        else:
            removed=done.get(key,0)
            if not stat.S_ISREG(info.st_mode) or (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns)!=(c['device_id'],c['inode'],c['size_bytes'],c['mtime_ns']) or info.st_nlink!=c['link_count']-removed or (removed==0 and info.st_ctime_ns!=c['ctime_ns']):
                raise Refused('prune.stale','Candidate fingerprint changed: '+str(path))
            state['intent']=i;_persist(journal,state);_checkpoint('before_unlink',i)
            path.unlink()
            fd=os.open(path.parent,os.O_RDONLY)
            try:os.fsync(fd)
            finally:os.close(fd)
            _checkpoint('after_unlink',i)
            state['unlink_calls_recorded']+=1
        done[key]=done.get(key,0)+1
        state['completed_count']=i+1;state['intent']=None;_persist(journal,state)
    state['phase']='marking';_persist(journal,state)
    _index_transition(edit,journal,state,'pruned')
    result={'schema':'studio.prune.result/1','plan_id':saved['plan_id'],'edit':str(edit),'state':'complete',
            'journal':str(journal),'files_processed':len(files),'logical_bytes_processed':sum(c['size_bytes'] for c in files),
            'unlink_calls_recorded':state['unlink_calls_recorded'],'recovered_missing_intents':state['recovered_missing_intents'],
            'observed_free_delta_bytes':_available_bytes(edit.parent)-state['free_before'],
            'unverified':['Free-space delta is an observation, not attributed or guaranteed reclaimed bytes.',
                          'An absent file after durable intent is recorded as recovery; the crashed unlink return value cannot be observed.',
                          'Resume requires unchanged edit/feedback/index except recorded transitions. External conflicts retain the journal and stop deletion.',
                          'Cooperating locks and stat fingerprints do not defend against a hostile filesystem owner.']}
    state.update(phase='complete',result=result);_persist(journal,state)
    return result


def execute(edit,plan_file=None,resume_id=None):
    if (plan_file is None)==(resume_id is None):raise Refused('prune.mode','Choose a saved plan or a resume ID')
    edit=Path(edit).expanduser().resolve();index=revisions._state(edit);store,_=notes.paths(edit)
    try:
        with revisions.lifetime(edit,exclusive=True,nonblocking=True),revisions.file_lock(Path(str(store)+'.lock'),exclusive=True,nonblocking=True),revisions.file_lock(index.with_suffix('.lock'),exclusive=True,nonblocking=True):
            if resume_id is None:
                saved,_=read_metadata(Path(plan_file).expanduser().resolve(),limit=64*1024*1024)
                plan_id=_check_plan(saved,edit)
                current=_plan(edit,saved['keep_last'])
                if current!=saved:raise Refused('prune.stale','Saved plan no longer matches current metadata, retention or files; regenerate it')
                rows,_=read_metadata(index,[])
                if any(r.get('media_state')=='pruning' for r in rows):raise Refused('prune.pending','Resume the pending prune before starting another')
                journal=_journal(edit,plan_id,create=True)
                if (journal/'state.json').exists():raise Refused('prune.pending','Recorded execution exists; use --resume '+plan_id)
                _save(journal/'plan.json',saved)
                state={'schema':'studio.prune.journal/1','plan_id':plan_id,'phase':'prepared','expected_index':saved['inputs']['index_sha256'],
                       'index_intent':None,'completed_count':0,'intent':None,'unlink_calls_recorded':0,'recovered_missing_intents':0,'free_before':_available_bytes(edit.parent)}
                _persist(journal,state)
            else:
                journal=_journal(edit,resume_id);saved,_=read_metadata(journal/'plan.json',limit=64*1024*1024)
                if _check_plan(saved,edit)!=resume_id:raise Refused('prune.journal','Wrong recorded plan')
                state,_=read_metadata(journal/'state.json',limit=64*1024*1024)
                if not isinstance(state,dict) or state.get('schema')!='studio.prune.journal/1' or state.get('plan_id')!=resume_id:raise Refused('prune.journal','Wrong journal schema/identity')
            return _drive(edit,journal,state,saved)
    except (KeyError,TypeError,RecursionError) as exc:raise Refused('prune.journal','Malformed plan/journal; no further deletion: '+str(exc)) from exc
    except BlockingIOError as exc:raise Refused('prune.busy','Render/feedback/index lock is busy') from exc
    except OSError as exc:raise Refused('prune.io','Prune stopped; recorded progress is retained: '+str(exc)) from exc
