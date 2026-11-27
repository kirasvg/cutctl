"""Small file helpers shared by ops, notes, proxies and diagnostics."""
import hashlib
import os
from pathlib import Path
import tempfile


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
            os.fchmod(f.fileno(), mode)
        os.replace(stage, path)
        fd = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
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
