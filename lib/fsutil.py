"""Small file helpers shared by ops, notes, proxies and diagnostics."""
import hashlib
import os
from pathlib import Path
import tempfile
import time

try:  # POSIX
    import fcntl as _fcntl
except ImportError:  # Windows
    _fcntl = None
    import msvcrt as _msvcrt


def lock(f, blocking=True, shared=False):
    """Advisory lock on an open file or descriptor; BlockingIOError when busy and not blocking.

    POSIX uses flock. Windows has no shared mode, so a shared lock is exclusive there.
    """
    if _fcntl is not None:
        mode = _fcntl.LOCK_SH if shared else _fcntl.LOCK_EX
        _fcntl.flock(f, mode | (0 if blocking else _fcntl.LOCK_NB))
        return
    fd = f if isinstance(f, int) else f.fileno()
    while True:  # LK_LOCK gives up after 10 s; wait like flock instead
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            _msvcrt.locking(fd, _msvcrt.LK_NBLCK, 1)
            return
        except OSError as exc:
            if not blocking:
                raise BlockingIOError(str(exc)) from exc
            time.sleep(0.05)


def unlock(f):
    if _fcntl is not None:
        _fcntl.flock(f, _fcntl.LOCK_UN)
        return
    fd = f if isinstance(f, int) else f.fileno()
    os.lseek(fd, 0, os.SEEK_SET)
    _msvcrt.locking(fd, _msvcrt.LK_UNLCK, 1)


def fsync_dir(path):
    """Persist a directory entry change; a no-op where directories cannot be opened (Windows)."""
    if os.name == 'nt':
        return
    fd = os.open(str(path), os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_write(path, raw, mode=0o644):
    """Write bytes so readers see the old file or the new one, never a torn one."""
    path = Path(path)
    stage = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.' + path.name, delete=False) as f:
            stage = f.name
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
            if hasattr(os, 'fchmod'):
                os.fchmod(f.fileno(), mode)
        os.replace(stage, path)
        fsync_dir(path.parent)
    finally:
        if stage and os.path.exists(stage):
            os.unlink(stage)


def sha256_file(path, chunk=1 << 20):
    """'sha256:<hex>' of a file, streamed so large exports never load into memory."""
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(chunk), b''):
            h.update(block)
    return 'sha256:' + h.hexdigest()


def stamp(path):
    """Cheap change detector: size and modification time in nanoseconds."""
    st = os.stat(path)
    return [st.st_size, st.st_mtime_ns]
