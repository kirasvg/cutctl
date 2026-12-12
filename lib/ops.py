"""Small semantic operation API with guarded atomic publication and byte-exact undo.

The append-only journal is a write-ahead log. A prepared transaction is resolved by
comparing the document digest, never by guessing which bytes an external editor meant.
Advisory locks serialize cooperating writers; external editors must honor them too.
"""
import base64
import contextlib
import copy
import json
import math
import os
from pathlib import Path
import stat
import uuid

from . import diagnostics as D, entities, fsutil, notes, editorial


class Refused(ValueError):
    def __init__(self, code, message, revision=None):
        super().__init__(message)
        self.code = code
        self.revision = revision


def encode(document):
    return (json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False)+'\n').encode('utf8')


def _journal(path):
    return Path(str(path)+'.history.jsonl')


def _append(path, row):
    with _journal(path).open('ab') as f:
        f.write(encode(row).replace(b'\n', b'')+b'\n'); f.flush(); os.fsync(f.fileno())


def _rows(path):
    file = _journal(path)
    rows = []
    if file.exists():
        for line in file.read_bytes().splitlines(keepends=True):
            try:
                if not line.endswith(b'\n'): raise ValueError('incomplete line')
                rows.append(json.loads(line))
            except ValueError:
                raise Refused('history.corrupt', 'Journal has an incomplete/corrupt line; preserve it for manual recovery.')
    return rows


def _atomic(path, raw, mode):
    fsutil.atomic_write(path, raw, mode)


def _snapshots(path):
    return Path(str(path)+'.history')


def _store_snapshot(path, raw):
    """Content-addressed document snapshot; the journal row only names its digest."""
    folder = _snapshots(path); folder.mkdir(exist_ok=True)
    target = folder/(D.digest(raw).split(':')[1]+'.json')
    if not target.exists(): fsutil.atomic_write(target, raw, 0o600)


def _load_snapshot(path, row, side):
    """Bytes of a prepared transaction's before/after document (legacy rows carry base64)."""
    if row.get(side):
        return base64.b64decode(row[side], validate=True)
    target = _snapshots(path)/(row[side+'_revision'].split(':')[1]+'.json')
    if not target.is_file(): raise Refused('history.corrupt', 'Missing snapshot %s for transaction %s.' % (target.name, row['transaction']))
    return target.read_bytes()


@contextlib.contextmanager
def _locks(path):
    # Notes writers use the same lock; reading the store here does not rewrite it.
    store, _ = notes.paths(path)
    with open(str(path)+'.lock','a') as doc, open(str(store)+'.lock','a') as feedback:
        fsutil.lock(doc); fsutil.lock(feedback)
        yield


def _protections(path, scoped_keeps=False):
    """Refuse on malformed feedback, unanswered questions and, unless scoped, any open KEEP.

    With scoped_keeps the open KEEP notes are returned instead, for check_keep_scope.
    """
    store, _ = notes.paths(path)
    data = json.loads(store.read_bytes()) if store.exists() else {}
    if not isinstance(data,dict) or not isinstance(data.get('notes',[]),list) or not isinstance(data.get('asks',[]),list) or any(not isinstance(n,dict) for n in data.get('notes',[])+data.get('asks',[])):
        raise Refused('feedback.invalid','Malformed feedback store blocks operations.')
    keeps = [n for n in data.get('notes',[]) if n.get('status')=='open' and notes.is_keep(n)]
    if keeps and not scoped_keeps:
        raise Refused('feedback.keep','Open KEEP protection blocks this creative operation (mix normalization can affect all ranges).')
    if any(not q.get('answer') for q in data.get('asks',[])):
        raise Refused('feedback.question','Unanswered question blocks creative operations.')
    return keeps


def keep_shots(path, keeps):
    """Shot IDs each open KEEP note covers, placed with the render it was made on.

    Returns {shot_id: [note ids]}, or None when any note can't be placed exactly (no shot
    anchor, no recorded render, or shots without IDs): then nothing may be edited.
    """
    renders = {r['version']: r for r in notes.revisions(path)}
    covered = {}
    for note in keeps:
        anchor = note.get('anchor') or {}
        render = renders.get(note.get('revision'))
        shots = notes.sidecar(render['file']).get('shots') if render else None
        frames = note.get('frames')
        if not anchor.get('shot_id') or not shots or not isinstance(frames, list) or len(frames) != 2:
            return None
        f0, f1 = frames
        hits = [s for s in shots if s['start'] <= f1 and f0 <= s['start'] + s['frames'] - 1]
        if any(not s.get('id') for s in hits):
            return None
        for shot_id in {anchor['shot_id'], *(s['id'] for s in hits)}:
            covered.setdefault(shot_id, []).append(note.get('id'))
    return covered


def check_keep_scope(keeps, covered, changes):
    """Allow a batch under open KEEP notes only if every change is a visual edit on an unkept shot.

    Timing and audio changes move or remix every range after them, and a change outside any
    shot can reach every frame, so those stay blocked whatever the notes cover.
    """
    ids = ', '.join('#%s' % n.get('id') for n in keeps)
    if covered is None:
        raise Refused('feedback.keep', 'Open KEEP note(s) %s cannot be placed on shots, so every creative '
                      'operation stays blocked. Resolve the note or re-render so it can be placed.' % ids)
    for change in changes:
        if change.get('temporal'):
            raise Refused('feedback.keep', '%s is a timing or audio change, which can affect every kept range; '
                          'blocked by open KEEP note(s) %s.' % (change.get('op'), ids))
        shot = change.get('affected_shot')
        if shot is None:
            raise Refused('feedback.keep', '%s is not tied to one shot; blocked by open KEEP note(s) %s.'
                          % (change.get('op'), ids))
        if shot in covered:
            raise Refused('feedback.keep', '%s changes shot %s, which KEEP note(s) %s protect. Edit another '
                          'shot, or ask the person to resolve the note.'
                          % (change.get('op'), shot, ', '.join('#%s' % i for i in covered[shot])))


def _recover(path, abandon=False):
    rows = _rows(path)
    finished = {r['transaction'] for r in rows if r.get('event') in ('commit','abort')}
    for r in rows:
        if r.get('event')!='prepare' or r['transaction'] in finished: continue
        head = D.digest(path.read_bytes())
        if head not in (r['before_revision'],r['after_revision']):
            if not abandon:
                raise Refused('history.conflict','Interrupted publication conflicts with the document as it is now (edited outside OEP). '
                              'Run `studio recover EDIT --abandon` to keep the current document and close the transaction.')
            # The person's current bytes win; the half-published operation is abandoned, never replayed.
            _append(path,dict(event='abort',transaction=r['transaction'],recovered=True,abandoned_at=head))
            continue
        _append(path,dict(event='commit' if head==r['after_revision'] else 'abort',transaction=r['transaction'],recovered=True))
    return _rows(path)


def _no_pending(path):
    rows = _rows(path)
    finished = {r['transaction'] for r in rows if r.get('event') in ('commit','abort')}
    if any(r.get('event')=='prepare' and r['transaction'] not in finished for r in rows):
        raise Refused('history.pending','Interrupted publication: run studio recover before another operation.')


def _publish(path, before, after, kind, **metadata):
    tid = uuid.uuid4().hex
    _store_snapshot(path,before); _store_snapshot(path,after)
    row = dict(event='prepare',transaction=tid,kind=kind,
               before_revision=D.digest(before),after_revision=D.digest(after),**metadata)
    _append(path,row)
    if path.read_bytes()!=before:
        _append(path,dict(event='abort',transaction=tid,reason='document changed during publication'))
        raise Refused('revision.conflict','Document changed during publication.')
    _atomic(path,after,stat.S_IMODE(path.stat().st_mode))
    _append(path,dict(event='commit',transaction=tid))
    return tid


def _validate(path, document):
    if document.get('OTIO_SCHEMA'):
        from . import interchange
        interchange.parse(document, path.parent)
        return []
    result = D.check_document(path, document)
    errors = [r['message'] for r in result['findings'] if r['severity']=='error']
    if errors: raise Refused('candidate.invalid','; '.join(errors))
    return result['findings']


def _candidate(path, raw, batch):
    if not isinstance(batch,dict) or set(batch) != {'schema','base_revision','ops'} or batch['schema']!='oep.ops/0.1':
        raise Refused('batch.invalid','Expected schema, base_revision and ops only (oep.ops/0.1).')
    if batch['base_revision']!=D.digest(raw): raise Refused('revision.conflict','base_revision differs from current bytes.')
    if not isinstance(batch['ops'],list) or not 1<=len(batch['ops'])<=100:
        raise Refused('batch.invalid','ops must contain 1–100 operations.')
    document = json.loads(raw); candidate = copy.deepcopy(document)
    _protections(path)
    feedback=document.get('metadata',{}).get('oep',{}).get('feedback',{}) if document.get('OTIO_SCHEMA') else {}
    if feedback.get('keeps') or feedback.get('pending_questions'):
        raise Refused('feedback.protected','Exported KEEP/question snapshot blocks creative operations.')
    for op in batch['ops']:
        if not isinstance(op,dict): raise Refused('operation.invalid','Each operation must be an object.')
        if op.get('op')=='gain':
            if set(op)!={'op','target','gain_db'}: raise Refused('operation.invalid','gain requires target and gain_db only.')
            value=op['gain_db']
            if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or not -96<=value<=24:
                raise Refused('gain.invalid','gain_db must be finite and between -96 and 24.')
            if candidate.get('OTIO_SCHEMA'):
                from . import interchange
                interchange.gain(candidate,op['target'],value)
            else:
                matches=[(p,e) for kind,p,e in entities.walk(candidate) if e.get('id')==op['target']]
                if len(matches)!=1 or not matches[0][0].startswith('/audio/sfx/'):
                    raise Refused('target.unsupported','gain target must identify one existing authored audio.sfx cue.')
                matches[0][1]['gain_db']=value
        elif op.get('op')=='trim':
            from . import interchange
            interchange.trim(candidate,op,path)
        else: raise Refused('operation.unsupported','Unsupported operation: %s' % op.get('op'))
    findings=_validate(path,candidate)
    return encode(candidate),findings


def _candidate_v2(path,raw,batch):
    from . import operation_registry as registry
    if len(raw)>16*1024*1024:raise Refused('batch.limit','J1 document exceeds 16 MiB')
    if batch.get('base_revision')!=D.digest(raw):raise Refused('revision.conflict','base_revision differs from current bytes.')
    keeps=_protections(path,scoped_keeps=True)
    # A KEEP that can't be placed refuses before anything else, exactly as an open KEEP always did.
    covered=keep_shots(path,keeps) if keeps else {}
    if keeps and covered is None:check_keep_scope(keeps,None,[])
    store,_=notes.paths(path);feedback=json.loads(store.read_bytes()) if store.exists() else {}
    try:
        document,changes=registry.stage(json.loads(raw),batch,feedback,_rows(path),path)
    except (registry.Invalid,AttributeError,KeyError,TypeError,RecursionError) as exc:
        refusal=Refused('operation.invalid',str(exc));refusal.repair=getattr(exc,'repair',None)
        raise refusal from exc
    try:findings=_validate(path,document)
    except (AttributeError,KeyError,TypeError) as exc:raise Refused('candidate.invalid','Malformed candidate: '+str(exc)) from exc
    from . import editorial
    try:editorial.verify_sources(changes)
    except ValueError as exc:raise Refused('source.conflict',str(exc)) from exc
    for change in changes:
        if 'affected_shot' in change:continue
        if 'parent' in change:change['affected_shot']=change['parent']
        else:
            pointer=change['pointer'].split('/')
            change['affected_shot']=document['shots'][int(pointer[2])]['id'] if pointer[1]=='shots' else None
    if keeps:check_keep_scope(keeps,covered,changes)
    return encode(document),findings,changes


def apply(path, batch, dry_run=False):
    from . import picture_tracks
    path=Path(path).resolve()
    def validate_profile(raw):
        document = json.loads(raw)
        if document.get('schema') == picture_tracks.SCHEMA:
            raise Refused('tracks.unsupported', 'OEP apply requires authored shot IDs; edit the two-track document directly.')
        if 'tempo_map' in document:
            raise Refused('tempo.unsupported', 'OEP apply on tempo_map documents requires a verified map/attachment/protection migration; unsupported')
    validate_profile(path.read_bytes())
    def work():
        _no_pending(path)
        before=path.read_bytes()
        validate_profile(before)
        modern=isinstance(batch,dict) and batch.get('schema')=='oep.ops/0.2'
        if modern:
            after,findings,changes=_candidate_v2(path,before,batch)
            metadata={'changes':changes}
        else:
            after,findings=_candidate(path,before,batch);metadata={}
        tid=None if dry_run else _publish(path,before,after,'apply',operations=batch['ops'],**metadata)
        details={'changes':changes,'document_preview':json.loads(after),'operation_schema':'oep.ops/0.2',
                 'temporal_effect':(editorial.impact(json.loads(before),json.loads(after)) if any(c.get('temporal') for c in changes) else {'duration_changed':False,'source_maps_changed':False,'audio_changed':False})} if modern else {}
        return D.envelope(path,D.digest(after),findings,method='semantic-operation-validation',
                          dry_run=dry_run,base_revision=D.digest(before),transaction=tid,**details)
    if dry_run: return work()  # No files, locks, journal, telemetry or caption cache.
    with _locks(path): return work()


def initialize(path, write=False, base_revision=None):
    from . import picture_tracks
    path=Path(path).resolve()
    def work():
        _no_pending(path)
        raw=path.read_bytes(); revision=D.digest(raw)
        if write and base_revision!=revision: raise Refused('revision.conflict','ID migration requires matching --base-revision.',revision=revision)
        document=json.loads(raw)
        if document.get('schema') == picture_tracks.SCHEMA:
            raise Refused('migration.unsupported','Track and item IDs are already explicit in two-track edits.',revision=revision)
        if document.get('OTIO_SCHEMA'): raise Refused('migration.unsupported','Migrate studio IDs before interchange export.')
        added=entities.assign(document,revision); findings=_validate(path,document)
        after=encode(document) if added else raw
        tid=_publish(path,raw,after,'ids') if write and added else None
        return D.envelope(path,D.digest(after),findings,method='explicit-id-migration',
                          dry_run=not write,base_revision=revision,added=added,transaction=tid,document_preview=document)
    if not write: return work()
    with _locks(path): return work()


def undo(path, base_revision, dry_run=False):
    path=Path(path).resolve()
    def work():
        _no_pending(path); before=path.read_bytes()
        if D.digest(before)!=base_revision: raise Refused('revision.conflict','Undo base differs from current document.')
        _protections(path)
        document=json.loads(before)
        feedback=document.get('metadata',{}).get('oep',{}).get('feedback',{}) if document.get('OTIO_SCHEMA') else {}
        if feedback.get('keeps') or feedback.get('pending_questions'):
            raise Refused('feedback.protected','Exported KEEP/question snapshot blocks undo.')
        rows=_rows(path); committed={r['transaction'] for r in rows if r.get('event')=='commit'}
        undone={r['undoes'] for r in rows if r.get('event')=='prepare' and r['transaction'] in committed and r.get('kind')=='undo'}
        target=next((r for r in reversed(rows) if r.get('event')=='prepare' and r['transaction'] in committed and r.get('kind')!='undo' and r['transaction'] not in undone),None)
        if not target: raise Refused('undo.empty','No committed operation to undo.')
        if target['after_revision']!=base_revision: raise Refused('history.conflict','External edit or unrelated head blocks undo.')
        after=_load_snapshot(path,target,'before')
        if D.digest(after)!=target['before_revision']: raise Refused('history.corrupt','Snapshot digest mismatch.')
        tid=None if dry_run else _publish(path,before,after,'undo',undoes=target['transaction'])
        return D.envelope(path,D.digest(after),method='byte-exact-undo',dry_run=dry_run,transaction=tid)
    if dry_run:return work()
    with _locks(path):return work()


def recover(path, abandon=False):
    path=Path(path).resolve()
    with _locks(path): rows=_recover(path, abandon)
    return D.envelope(path,D.digest(path.read_bytes()),method='journal-recovery',journal_events=len(rows))


def capabilities():
    from .doctor import availability
    from . import runtime, operation_registry as registry
    return {'schema':'oep.capabilities/0.1','engine':runtime.NAME,'experimental':True,
            'features':[{'name':'revision-prune-plan','support':'native','conditions':['planning; canonical archives; mandatory note/verdict/pin retention; cooperating lifetime locks']},
                        {'name':'revision-prune-execute','support':'native','conditions':['explicit saved plan revalidation; exclusive cooperating locks; durable per-file intent/progress; resume refuses foreign metadata changes']},
                        {'name':'ids','support':'native','conditions':['explicit migration; no read-time writes']},
                        {'name':'gain','support':'native','conditions':['authored audio.sfx cue ID','finite -96..24 dB','revision and feedback guards']},
                        {'name':'trim','support':'partial','conditions':['only documents inside the source-linked v0 subset: sequential cuts with original sources, no layers, fx, post, transitions, bpm, captions, recipes, retiming or synthesized SFX','integer CFR, forward speed 1, ripple:true, no dependent cues','other cutctl edits refuse with a diagnostic; see protocol/ILLUSTRATIVE.md']},
                        {'name':'person-verdicts','support':'partial','conditions':['review surface only; scoped append-only records; fresh digest submission guards; no CLI/MCP writer; not human authentication or a critic override']},
                        {'name':'resolve-export','support':'baked','conditions':['rendered shots; effects are not native nodes']},
                        {'name':'arbitrary-patch','support':'unsupported','conditions':[]}]+registry.capability_rows(),
            'operation_profiles':[registry.discovery()],
            'runtime_health':{'vision':'not-probed','videotoolbox':'not-probed'},'runtime_capabilities':availability(),
            'unverified':['creative quality','person acceptance','full catalog interoperability']}
