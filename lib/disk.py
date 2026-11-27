"""Read-only, bounded metadata inventory. Never a cleanup/deletion authorization.

Regular-file sizes/blocks only; hard links deduplicated for allocation. APFS clones,
compression, snapshots and open files prevent these counts predicting bytes freed.
The time budget is cooperative between local filesystem calls, not an I/O timeout.
"""
import os
from pathlib import Path
import stat
import tempfile
import time

from . import runtime

LOW_FREE_BYTES=5_000_000_000
DEFAULT_LIMITS={'max_entries':20000,'max_seconds':1.0,'max_depth':32,'max_roots':64}


class Budget:
    def __init__(self,limits):
        self.limits=limits;self.started=time.monotonic();self.entries=0;self.reason=None
    def take(self):
        if self.entries>=self.limits['max_entries']:self.reason='entry_limit';return False
        if time.monotonic()-self.started>=self.limits['max_seconds']:self.reason='time_limit';return False
        self.entries+=1;return True


def normalized(path):
    path=Path(os.path.abspath(os.path.expanduser(os.fsdecode(path))))
    # Normalize parent aliases (/var -> /private/var) but never follow the leaf.
    return path.parent.resolve()/path.name


def known_roots(budget):
    workspace=os.environ.get('STUDIO_WORKSPACE');context=Path(workspace).resolve() if workspace else Path.cwd()
    roots=[{'path':runtime.cache_dir(),'kind':'cache'},
           {'path':context/'.studio-cache','kind':'cache'},
           {'path':context/'.studio-tmp','kind':'temp'},
           {'path':context/'.studio-jobs','kind':'job_evidence'}]
    # Do not invoke tempfile.gettempdir(): its initial discovery can write a probe.
    temp=Path(tempfile.tempdir or os.environ.get('TMPDIR') or '/tmp')
    roots.append({'path':temp,'kind':'temp_candidates','selection':'studio-prefix'})
    if not workspace:
        roots += [{'path':runtime.ROOT/'.studio-cache','kind':'legacy_cache'},
                  {'path':runtime.ROOT/'tools/.build','kind':'swift_build'}]
    contexts=list(dict.fromkeys([context]+([] if workspace else [runtime.ROOT])))
    project_bases={p/'projects' for p in contexts}
    pending=list(dict.fromkeys([p for c in contexts for p in (c,c/'examples',c/'projects')]))
    visited=set();complete=True;notes=[]
    # Inspect only these known directories plus their immediate project children.
    # Archives must have a neighbouring JSON edit matching the render convention.
    while pending:
        base=pending.pop(0)
        if base in visited:continue
        visited.add(base)
        try:
            if base.is_symlink():notes.append('Skipped symlink discovery root: '+str(base));complete=False;continue
            with os.scandir(base) as entries:
                while True:
                    if not budget.take():complete=False;notes.append('Discovery reached '+budget.reason);break
                    try:entry=next(entries)
                    except StopIteration:break
                    if len(roots)>=budget.limits['max_roots']:
                        complete=False;notes.append('Discovery reached root_limit');break
                    if entry.name=='.studio-cache':
                        roots.append({'path':Path(entry.path),'kind':'project_cache'})
                    elif entry.name.endswith('.revisions'):
                        edit=base/(entry.name[:-len('.revisions')]+'.json')
                        if not budget.take():complete=False;notes.append('Discovery reached '+budget.reason);break
                        if not edit.is_symlink() and edit.is_file() and runtime.revision_dir(edit)==Path(entry.path):
                            roots.append({'path':Path(entry.path),'kind':'revision_archive'})
                    elif base in project_bases and entry.is_dir(follow_symlinks=False):
                        if len(pending)+len(visited)>=budget.limits['max_roots']:
                            complete=False;notes.append('Discovery directory limit')
                        else:pending.append(Path(entry.path))
        except FileNotFoundError:pass
        except OSError as exc:complete=False;notes.append('Discovery unavailable: '+str(exc))
        if budget.reason:break
    return roots,complete,notes[:8]


def _counts():
    return {'logical_bytes':0,'unique_file_bytes':0,'allocated_bytes':0,'files':0,'hardlink_aliases':0,
            'directories':0,'skipped_symlinks':0,'skipped_special':0,'skipped_mounts':0}


def _account(path,info,counts,inodes,paths):
    if path in paths:return
    paths.add(path)
    if stat.S_ISDIR(info.st_mode):counts['directories']+=1;return
    if not stat.S_ISREG(info.st_mode):return
    counts['files']+=1;counts['logical_bytes']+=info.st_size
    key=(info.st_dev,info.st_ino)
    if key in inodes:counts['hardlink_aliases']+=1;return
    inodes.add(key);counts['unique_file_bytes']+=info.st_size
    blocks=getattr(info,'st_blocks',None)
    if blocks is None:counts['allocated_bytes']=None
    elif counts['allocated_bytes'] is not None:counts['allocated_bytes']+=blocks*512


def scan_root(spec,budget,totals,global_inodes,global_paths,kind_states):
    path=spec['path'];selection=spec['selection'];local=_counts();inodes=set();paths=set()
    row=dict(path=str(path),kinds=spec['kinds'],selection=selection,state='scanned',complete=True,
             errors=[],error_count=0,stop_reasons=[],**local)
    def stop(reason):
        row['complete']=False
        if reason not in row['stop_reasons']:row['stop_reasons'].append(reason)
    def error(exc):
        row['error_count']+=1;stop('io_error')
        if len(row['errors'])<8:row['errors'].append(str(exc))
    def skipped(field,candidate):
        local[field]+=1
        if candidate not in global_paths:totals[field]+=1;global_paths.add(candidate)
        for kind in spec['kinds']:
            counts,seen_inodes,seen_paths=kind_states[kind]
            if candidate not in seen_paths:counts[field]+=1;seen_paths.add(candidate)
    def visit(candidate,info,depth):
        if stat.S_ISLNK(info.st_mode):
            skipped('skipped_symlinks',candidate)
            return
        if info.st_dev!=device:
            skipped('skipped_mounts',candidate);stop('different_device');return
        if not stat.S_ISDIR(info.st_mode) and not stat.S_ISREG(info.st_mode):
            skipped('skipped_special',candidate)
            return
        _account(candidate,info,local,inodes,paths);_account(candidate,info,totals,global_inodes,global_paths)
        for kind in spec['kinds']:_account(candidate,info,*kind_states[kind])
        if not stat.S_ISDIR(info.st_mode):return
        if depth>=budget.limits['max_depth']:stop('depth_limit');return
        directory(candidate,depth)
    def directory(folder,depth):
        try:
            with os.scandir(folder) as entries:
                while True:
                    if not budget.take():stop(budget.reason);return
                    try:entry=next(entries)
                    except StopIteration:return
                    if selection=='studio-prefix' and folder==path and not entry.name.startswith(('studio-','.studio-')):continue
                    try:visit(Path(entry.path),entry.stat(follow_symlinks=False),depth+1)
                    except OSError as exc:error(exc)
                    if budget.reason:return
        except OSError as exc:error(exc)
    if not budget.take():stop(budget.reason)
    else:
        try:
            from . import workspace
            if workspace.active():workspace.active().asset(path)
            info=path.lstat();device=info.st_dev
            if stat.S_ISLNK(info.st_mode):
                skipped('skipped_symlinks',path)
                row['state']='skipped';stop('root_symlink')
            elif selection=='studio-prefix' and stat.S_ISDIR(info.st_mode):directory(path,0)
            else:visit(path,info,0)
        except FileNotFoundError:row['state']='missing'
        except OSError as exc:error(exc)
    row.update(local)
    if not row['complete'] and row['state']=='scanned':row['state']='partial'
    return row


def volumes(roots,threshold):
    found={};unavailable=[]
    for spec in roots:
        path=spec['path'];existing=path
        try:
            from . import workspace
            if workspace.active():workspace.active().asset(path)
            # A symlink root/parent is never a route to another volume for inventory.
            if existing.is_symlink():existing=existing.parent
            while not existing.exists():existing=existing.parent
            info=existing.stat();device=info.st_dev
            if device in found:found[device]['paths'].append(str(path));continue
            v=os.statvfs(existing);unit=v.f_frsize or v.f_bsize
            free=max(0,v.f_bavail*unit)
            found[device]={'device_id':device,'sample_path':str(existing),'paths':[str(path)],
                           'free_bytes':free,'total_bytes':max(0,v.f_blocks*unit),
                           'status':'warning' if free<threshold else 'ok'}
        except (OSError,AttributeError) as exc:unavailable.append({'path':str(path),'message':str(exc)})
    return list(found.values()),unavailable


def inventory(roots=None,**overrides):
    limits=dict(DEFAULT_LIMITS,**overrides)
    if set(limits)!=set(DEFAULT_LIMITS) or any(type(limits[k]) is not int or limits[k]<1 for k in ('max_entries','max_depth','max_roots')) or not 0<limits['max_seconds']<float('inf'):
        raise ValueError('Disk scan limits must be finite and positive')
    budget=Budget(limits);discovery_complete=True;discovery_notes=[]
    if roots is None:roots,discovery_complete,discovery_notes=known_roots(budget)
    unique={}
    for spec in roots:
        path=normalized(spec['path']);key=(path,spec.get('selection','all'))
        if key not in unique:
            if len(unique)>=limits['max_roots']:discovery_complete=False;discovery_notes.append('root_limit');break
            unique[key]={'path':path,'selection':key[1],'kinds':[]}
        if spec['kind'] not in unique[key]['kinds']:unique[key]['kinds'].append(spec['kind'])
    totals=_counts();inodes=set();paths=set()
    kind_states={kind:(_counts(),set(),set()) for spec in unique.values() for kind in spec['kinds']}
    rows=[scan_root(s,budget,totals,inodes,paths,kind_states) for s in unique.values()]
    by_kind={kind:dict(counts,root_count=sum(kind in r['kinds'] for r in rows),
                       complete=discovery_complete and all(r['complete'] for r in rows if kind in r['kinds']))
             for kind,(counts,_,_) in kind_states.items()}
    volume_rows,volume_errors=volumes(list(unique.values()),LOW_FREE_BYTES)
    complete=discovery_complete and all(r['complete'] for r in rows)
    warnings=[]
    if any(v['status']=='warning' for v in volume_rows):warnings.append('disk.low-free')
    if not complete:warnings.append('disk.partial-scan')
    if volume_errors:warnings.append('disk.volume-unavailable')
    return {'schema':'studio.disk/1','status':'warning' if warnings else 'ok','complete':complete,
            'warning_below_free_bytes':LOW_FREE_BYTES,'limits':limits,'entries_examined':budget.entries,
            'elapsed_s':max(0,time.monotonic()-budget.started),'roots':rows,'totals':totals,'by_kind':by_kind,
            'volumes':volume_rows,'volume_errors':volume_errors,'warnings':warnings,
            'discovery_complete':discovery_complete,'discovery_notes':discovery_notes[:8],
            'notes':['Metadata-only inventory; no file contents read, directories created or data deleted.',
                     'by_kind deduplicates within each kind, but kinds can overlap; sum totals, not category totals, for the unique overall footprint.',
                     'Logical bytes count regular-file paths; unique_file_bytes and allocation deduplicate hard links. Totals also deduplicate overlapping roots.',
                     'Allocated bytes use regular-file st_blocks * 512, exclude directory metadata, and are null when unavailable.',
                     'Symlinks, special files and descendant mount points are not traversed. Incomplete scans are lower bounds, not complete totals.',
                     'APFS clones, compression, snapshots and open files mean allocated bytes are not a reclaimable-space promise.',
                     'Inventory is a best-effort observation, not an atomic filesystem snapshot; files can change during a scan.',
                     'Available volume bytes use statvfs f_bavail, not a promise about Finder purgeable space. The time budget is cooperative between filesystem calls.',
                     'Temp prefix matches indicate candidates only; ownership and deletion safety are not established.',
                     'Scope: configured/context caches, source legacy cache/helper build, workspace/source/examples and immediate project caches plus canonical revision archives next to JSON edits, context job evidence and Studio-prefix temporary entries; not arbitrary nested/home trees.']}
