"""Person cutouts without a Mac: MODNet (Apache-2.0, code and model), run on the processor.

On macOS cutouts use Apple Vision and need no setup. On Linux `cutctl matte --setup` downloads the model
(26 MB) and its Python packages once, into ~/.cutctl/cutout. Rendering never downloads anything.
"""
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

HOME = Path(os.environ.get("STUDIO_CUTOUT_HOME", "~/.cutctl/cutout")).expanduser()
MODEL = ("https://huggingface.co/Xenova/modnet/resolve/main/onnx/model.onnx", 25888640,
         "07c308cf0fc7e6e8b2065a12ed7fc07e1de8febb7dc7839d7b7f15dd66584df9")
PACKAGES = ("onnxruntime==1.22.1", "Pillow==11.1.0", "numpy>=1.26,<3")
WORKER = Path(__file__).resolve().parent.parent / "tools" / "cutout_worker.py"
HOW = "Person cutouts need a one-time setup on this computer: cutctl matte --setup (free, about 300 MB)"


def vision():
    """Apple Vision is used on a Mac unless STUDIO_CUTOUT=modnet asks for the other one."""
    return sys.platform == "darwin" and os.environ.get("STUDIO_CUTOUT") != "modnet"


def python():
    return HOME / "venv" / "bin" / "python"


def ready():
    model = HOME / "modnet.onnx"
    return python().exists() and model.is_file() and model.stat().st_size == MODEL[1]


def available():
    return vision() or ready()


def setup(say=print):
    from .find import _sha
    if os.name == "nt":
        raise ValueError("The cutout add-on runs on Linux and macOS. On Windows, run cutctl inside WSL")
    HOME.mkdir(parents=True, exist_ok=True)
    url, size, digest = MODEL
    model = HOME / "modnet.onnx"
    if not (model.is_file() and _sha(model) == digest):
        say("downloading the cutout model (26 MB)")
        part = model.with_suffix(".part")
        subprocess.run(["curl", "-fLsS", url, "-o", str(part)], check=True)
        if part.stat().st_size != size or _sha(part) != digest:
            part.unlink()
            raise ValueError("The cutout model arrived damaged; run the setup again")
        part.replace(model)
    if not python().exists():
        base = next((p for p in map(shutil.which, ("python3.12", "python3.13", "python3.11", "python3.10")) if p), None)
        if not base:
            raise ValueError("The cutout add-on needs Python 3.10 to 3.13 beside this one")
        say("installing onnxruntime and Pillow for " + os.path.basename(base))
        subprocess.run([base, "-m", "venv", str(HOME / "venv")], check=True)
        subprocess.run([str(python()), "-m", "pip", "--disable-pip-version-check", "-q", "install", "--only-binary", ":all:", *PACKAGES], check=True)
    return {"status": "ready", "folder": str(HOME), "tool": tool()}


def tool():
    """A command with the same arguments as tools/seg.swift: OUTDIR FRAME...

    The matte cache trusts this file's hash, so it names the hashes of what it runs."""
    if not ready():
        raise ValueError(HOW)
    from .find import _sha
    from . import fsutil
    path = HOME / "seg"
    text = "#!/bin/sh\n# model %s worker %s packages %s\nexec %s -I %s %s \"$@\"\n" % (
        MODEL[2], _sha(WORKER), " ".join(PACKAGES), *(shlex.quote(str(p)) for p in (python(), WORKER, HOME / "modnet.onnx")))
    if not path.is_file() or path.read_text() != text:
        fsutil.atomic_write(path, text.encode())
        path.chmod(0o755)
    return str(path)
