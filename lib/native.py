"""Bounded local Swift helper build/transport. Asset requests are possible only through the explicitly invoked speech install mode."""
import fcntl
import json
import os
from pathlib import Path
import platform
import shutil
import signal
import subprocess
import sys
import time
import threading
import uuid
from contextlib import contextmanager
from . import fsutil,runtime

class Unavailable(ValueError):pass
class Busy(Unavailable):pass


def execute(argv,timeout=45):
    started=time.monotonic();p=None
    main_thread=threading.current_thread() is threading.main_thread()
    previous=signal.getsignal(signal.SIGTERM) if main_thread else None
    def interrupted(signum,frame):raise SystemExit(128+signum)
    def stop():
        if p is not None:
            # Signal only a still-owned unreaped leader, never a persisted PID.
            if p.returncode is None:
                try:os.killpg(p.pid,signal.SIGKILL)
                except ProcessLookupError:pass
            p.communicate()
    if main_thread:signal.signal(signal.SIGTERM,interrupted)
    try:
        p=subprocess.Popen(argv,stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
        try:out,err=p.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            stop();raise Unavailable('Native operation timed out; owned process group stopped')
        except BaseException:
            stop();raise
    finally:
        if main_thread:signal.signal(signal.SIGTERM,previous)
    if p.returncode:
        detail=(out+err)[-4000:].decode(errors='replace')
        if p.returncode<0:
            try:name=signal.Signals(-p.returncode).name
            except ValueError:name='signal '+str(-p.returncode)
            raise Unavailable('Native process crashed (%s)'%name+(': '+detail if detail else ''))
        raise Unavailable(detail or 'Native process failed: '+str(p.returncode))
    return out,time.monotonic()-started


@contextmanager
def heavy_job():
    """One bundled native compiler/model per shared cache; do not queue invisibly."""
    directory=runtime.cache_dir();directory.mkdir(parents=True,exist_ok=True)
    with (directory/'native-heavy.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise Busy('Native heavy job already running in this cache; retry after it finishes (P4)')
        try:yield
        finally:fcntl.flock(lock,fcntl.LOCK_UN)


def _build(name):
    if name not in ('sound_events','speech_native','foreground','visual_native','vt_flow','ci_preview','bench_apple','vt_upscale','translation_native','composite_preview'):raise Unavailable('Unknown bundled native helper')
    if sys.platform!='darwin' or not shutil.which('swiftc'):raise Unavailable('Requires macOS and existing swiftc; nothing is installed')
    source=runtime.ROOT/'tools'/(name+'.swift');source_hash=fsutil.sha256_file(source)
    compiler,_=execute(['swiftc','--version'],10);compiler=compiler.decode(errors='replace').strip()
    key=fsutil.sha256_file(source).split(':')[1][:20]+'-'+__import__('hashlib').sha256((compiler+platform.version()).encode()).hexdigest()[:12]
    directory=runtime.cache_dir()/'native'/key;directory.mkdir(parents=True,exist_ok=True);exe=directory/name
    compiled=False;compile_seconds=0.
    with (directory/'build.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if not exe.is_file():
            modules=directory/'modules';modules.mkdir(exist_ok=True);stage=directory/(name+'.'+uuid.uuid4().hex)
            try:
                _,compile_seconds=execute(['swiftc','-O']+(['-parse-as-library'] if name=='bench_apple' else [])+['-module-cache-path',str(modules),str(source),'-o',str(stage)],90)
                os.replace(stage,exe)
                compiled=True
            finally:stage.unlink(missing_ok=True)
    return exe,{'helper_source_sha256':source_hash,'helper_binary_sha256':fsutil.sha256_file(exe),'compiler':compiler,
                'platform_kernel':platform.version(),'machine':platform.machine(),'sdk_revision':None,
                'helper_path':str(exe.resolve()),'helper_compiled':compiled,'compile_seconds':compile_seconds,'resource_class':'heavy-native'}


def build(name):
    with heavy_job():return _build(name)


def call(name,args=(),timeout=45):
    with heavy_job():
        exe,provenance=_build(name);raw,seconds=execute([str(exe)]+list(map(str,args)),timeout)
    try:data=json.loads(raw)
    except (ValueError,UnicodeError) as exc:raise Unavailable('Native helper returned invalid JSON') from exc
    if data.get('status')=='error':raise Unavailable(data.get('message','Native failure'))
    return data,dict(provenance,seconds=seconds)


def save_health(name,status,detail):
    directory=runtime.cache_dir()/'native-health';directory.mkdir(parents=True,exist_ok=True)
    row={'status':status,'detail':detail,'helper_source_sha256':fsutil.sha256_file(runtime.ROOT/'tools'/(name+'.swift')),
         'platform_kernel':platform.version(),'measured_at':time.time()}
    fsutil.atomic_write(directory/(name+'.json'),(json.dumps(row,allow_nan=False)+'\n').encode())


def health(name):
    if sys.platform!='darwin':return {'status':'unsupported'}
    try:
        path=runtime.cache_dir()/'native-health'/(name+'.json')
        if path.stat().st_size>65536:return {'status':'not-probed'}
        row=json.loads(path.read_text())
        if row['helper_source_sha256']!=fsutil.sha256_file(runtime.ROOT/'tools'/(name+'.swift')) or row['platform_kernel']!=platform.version():return {'status':'stale-probe'}
        return row
    except (OSError,ValueError,KeyError):return {'status':'not-probed'}
