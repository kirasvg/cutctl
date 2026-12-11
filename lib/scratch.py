"""Explicit scratch ownership for tests and synthetic bench controls; no prefix sweeps.

Only directories created by TemporaryDirectory here are cleanup candidates. Scopes
observe final test results, so tearDown cannot erase evidence before a failure is
reported. Production benchmark outputs deliberately do not use this helper.
"""
import atexit
import json
import itertools
import uuid
import stat
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time
import unittest

from . import fsutil

_STACK=[]
_OPEN=set()
MARKER='.studio-scratch-owner'
LEASE='.studio-scratch-lock'
MAX_RETAIN_BYTES=64*1024*1024


def inventory(path):
    files=[];complete=True;entries=0
    def failed(error):
        nonlocal complete
        complete=False
    for base,dirs,names in os.walk(path,followlinks=False,onerror=failed):
        entries+=len(dirs)+len(names)
        if entries>20000:return files,False
        dirs[:]=[d for d in dirs if not (Path(base)/d).is_symlink()]
        for name in names:
            p=Path(base)/name
            try:
                info=p.lstat()
                if stat.S_ISREG(info.st_mode):files.append((info.st_size,p))
            except OSError:complete=False
            if len(files)>=20000:return files,False
    return files,complete


def prune_stale(base=None,now=None):
    """Only marked, same-inode, unlocked owned roots; never a prefix sweep."""
    base=Path(base or tempfile.gettempdir());now=time.time() if now is None else now
    result={'removed':[],'skipped':0}
    try:roots=list(itertools.islice(base.iterdir(),2000))
    except OSError:return result
    for root in roots:
        lock=None
        try:
            info=root.lstat();marker=root/MARKER
            if not stat.S_ISDIR(info.st_mode) or info.st_uid!=getattr(os,'getuid',lambda:info.st_uid)() or marker.is_symlink() or marker.stat().st_size>4096:continue
            data=json.loads(marker.read_text())
            if data.get('schema')!='studio.owned-scratch/1' or data.get('identity')!=[info.st_dev,info.st_ino] or data.get('unsafe_cleanup'):continue
            if now-max(data.get('created_at',now),data.get('retained_at',0))<86400:continue
            if (root/LEASE).is_symlink():continue
            lock=(root/LEASE).open('r+');fsutil.lock(lock,blocking=False)
            files,complete=inventory(root)
            if not complete or any(now-p.stat().st_mtime<86400 for _,p in files):result['skipped']+=1;continue
            size=sum(n for n,_ in files);shutil.rmtree(root);result['removed'].append({'path':str(root),'bytes':size})
        except (OSError,ValueError,TypeError):result['skipped']+=1
        finally:
            if lock:lock.close()
    if result['removed']:print('SCRATCH expired cleanup: '+json.dumps(result),flush=True)
    return result


def group(parent,name,function):
    """Sibling of run root: failed evidence survives successful-root cleanup."""
    previous=tempfile.tempdir
    with Scope() as scope:
        directory=TemporaryDirectory(prefix='studio-selftest-'+name+'-',dir=str(Path(parent).parent))
        print('SCRATCH group active: '+directory.name,flush=True)
        tempfile.tempdir=directory.name
        try:result=function(directory.name);scope.mark(bool(result))
        finally:tempfile.tempdir=previous
    return bool(result) and not scope.errors



class CleanupError(RuntimeError):pass


class TemporaryDirectory:
    """Small TemporaryDirectory-compatible owner, without destructive GC cleanup."""
    def __init__(self,suffix=None,prefix=None,dir=None,owner=None):
        self.name=tempfile.mkdtemp(suffix=suffix,prefix=prefix,dir=dir)
        info=Path(self.name).lstat();self.identity=(info.st_dev,info.st_ino)
        self.owner=owner;self.scope=_STACK[-1] if _STACK else None
        self.closed=False;self.reported=False;self.unsafe=False
        self.lease=open(str(Path(self.name)/LEASE),'a');fsutil.lock(self.lease,blocking=False)
        self.record={'schema':'studio.owned-scratch/1','identity':list(self.identity),'nonce':uuid.uuid4().hex,'created_at':time.time()}
        (Path(self.name)/MARKER).write_text(json.dumps(self.record))
        _OPEN.add(self)
        if self.scope:self.scope.directories.append(self)
    def __enter__(self):return self.name
    def __exit__(self,kind,value,tb):
        if self.scope:return  # the final result decides, including expected exceptions
        if kind is not None:self.retain()
        else:self.cleanup()
    def retain(self,unsafe=False):
        if self.closed:return
        root=Path(self.name)
        if not root.exists():return
        info=root.lstat()
        if root.is_symlink() or (info.st_dev,info.st_ino)!=self.identity:
            print('SCRATCH identity changed; left untouched: '+self.name,flush=True);return
        self.unsafe |= unsafe
        if self.scope and not self.scope.finished:
            print('SCRATCH pending retention: '+self.name,flush=True);return
        files,complete=inventory(self.name);before=sum(n for n,_ in files);removed=[];total=before;budget=MAX_RETAIN_BYTES-min(4096,MAX_RETAIN_BYTES//4)
        if complete and not self.unsafe:
            for size,path in sorted(files,reverse=True):
                if total<=budget:break
                if path.name in (MARKER,LEASE) or path.suffix in ('.log','.json','.txt'):continue
                path.unlink();total-=size;removed.append({'file':str(path.relative_to(self.name)),'bytes':size})
        if complete and not self.unsafe and total>budget:
            for size,path in sorted(inventory(self.name)[0],reverse=True):
                if total<=budget:break
                if path.name in (MARKER,LEASE):continue
                path.unlink();total-=size;removed.append({'file':str(path.relative_to(self.name)),'bytes':size})
        self.record.update(retained_at=time.time(),unsafe_cleanup=self.unsafe,bytes_before=before,bytes_retained=total,cap_bytes=MAX_RETAIN_BYTES,inventory_complete=complete,removed_files=len(removed))
        marker=Path(self.name)/MARKER
        if marker.parent.is_dir():
            # Include the updated ownership record in the printed logical size.
            for _ in range(3):
                old_size=marker.stat().st_size if marker.exists() else 0
                self.record['bytes_retained']=total
                marker.write_text(json.dumps(self.record))
                total+=marker.stat().st_size-old_size
        if not self.unsafe and self.lease:self.lease.close();self.lease=None
        if not self.reported:
            print('SCRATCH retained: %s (bytes=%d cap=%d removed=%d%s)'%(self.name,total,MAX_RETAIN_BYTES,len(removed),'; unsafe cleanup: no trim' if self.unsafe else '; incomplete inventory: bytes lower bound, no trim' if not complete else ''),flush=True);self.reported=True
    def _remove(self):
        if self.closed:return
        path=Path(self.name)
        if path.exists() or path.is_symlink():
            info=path.lstat()
            if path.is_symlink() or (info.st_dev,info.st_ino)!=self.identity:
                raise CleanupError('Owned scratch identity changed: '+self.name)
            shutil.rmtree(path)
        if self.lease:self.lease.close();self.lease=None
        self.closed=True;_OPEN.discard(self)
    def cleanup(self):
        if self.closed:return
        if self.owner and getattr(self.owner,'_scratch_failed',False):
            self.retain();return
        # Final TestResult arrives after tearDown/context-manager cleanup requests.
        if self.scope and not self.scope.finished and self.owner is None:return
        if self.reported:self.retain()
        else:self._remove()


class Scope:
    """Own directory handles and direct Popen children for one test or full run."""
    def __init__(self):
        self.directories=[];self.children=[];self.failed=False;self.success=False
        self.finished=False;self.errors=[]
    def __enter__(self):
        if not _STACK:
            self.original_popen=subprocess.Popen
            def launch(*args,**kw):
                owner=_STACK[-1]
                # Keep child groups disjoint from the interactive agent's group.
                if os.name=='posix':kw.setdefault('start_new_session',True)
                child=self.original_popen(*args,**kw)
                owner.children.append((child,bool(kw.get('start_new_session'))))
                return child
            subprocess.Popen=launch
        _STACK.append(self);return self
    def mark(self,success):self.success=bool(success)
    def _stop(self,child,group):
        # A Popen handle with an unreaped leader is ownership; a saved PID isn't.
        if child.returncode is not None:return
        def send(sig):
            try:
                if group:os.killpg(child.pid,sig)
                else:child.send_signal(sig)
            except ProcessLookupError:pass
        send(signal.SIGTERM)
        if group:
            # Escalate before reaping: the group can outlive its leader. Never
            # signal the numeric group after releasing that ownership boundary.
            time.sleep(.15)
            denied=False
            try:send(signal.SIGKILL)
            except PermissionError:denied=True
            child.wait(timeout=3)
            if denied:
                try:os.killpg(child.pid,0)
                except ProcessLookupError:pass
                else:raise CleanupError('Cannot verify owned process group stopped')
        else:
            try:child.wait(timeout=.3)
            except subprocess.TimeoutExpired:
                send(signal.SIGKILL);child.wait(timeout=3)
        # Only this direct child/group is owned. Detached grandchildren and jobs
        # retain their own cancellation contract; never scan or signal PID files.
        for stream in (child.stdin,child.stdout,child.stderr):
            if stream and not stream.closed:stream.close()
    def __exit__(self,kind,value,tb):
        try:
            for child,group in reversed(self.children):
                try:self._stop(child,group)
                except (OSError,subprocess.TimeoutExpired,CleanupError) as exc:self.errors.append(str(exc))
            self.finished=True
            keep=kind is not None or self.failed or not self.success or bool(self.errors)
            for directory in reversed(self.directories):
                if keep:directory.retain(unsafe=bool(self.errors))
                else:
                    try:directory.cleanup()
                    except OSError as exc:self.errors.append(str(exc));directory.retain()
                    except CleanupError as exc:self.errors.append(str(exc));directory.retain()
            if self.errors:
                print('SCRATCH cleanup errors: '+'; '.join(self.errors),flush=True)
        finally:
            _STACK.pop()
            if not _STACK:subprocess.Popen=self.original_popen
        return False


class TestCase(unittest.TestCase):
    """Result-aware scope, including tearDown and class-shared fixture failures."""
    _scratch_failed=False
    def __init_subclass__(cls,**kwargs):
        super().__init_subclass__(**kwargs);cls._scratch_failed=False
    def run(self,result=None):
        result=result if result is not None else self.defaultTestResult()
        def failures():return len(result.failures)+len(result.errors)+len(result.unexpectedSuccesses)
        before=failures()
        with Scope() as scope:
            try:super().run(result)
            finally:
                success=failures()==before
                scope.mark(success)
                if not success:type(self)._scratch_failed=True
        if scope.errors:
            exc=CleanupError('; '.join(scope.errors))
            result.addError(self,(type(exc),exc,None));type(self)._scratch_failed=True
        return result


@atexit.register
def _report_unclosed():
    for directory in tuple(_OPEN):directory.retain()
