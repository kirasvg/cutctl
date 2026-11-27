"""Package a transparent PNG sequence from an external renderer for Studio."""
import os
from pathlib import Path
import subprocess
import tempfile

from PIL import Image


def pack(pattern, out, fps, start):
    if fps <= 0 or start < 0:
        raise ValueError("fps must be positive and start must be nonnegative")
    first = Path(pattern % start)
    with Image.open(first) as frame:
        if frame.format != "PNG" or ("A" not in frame.getbands() and "transparency" not in frame.info):
            raise ValueError("the first frame must be a PNG with alpha")
    dest = Path(out).resolve()
    if dest.suffix.lower() != ".mov":
        raise ValueError("output must be a .mov")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".studio-overlay-") as directory:
        staged = Path(directory) / "overlay.mov"
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-framerate", str(fps),
                        "-start_number", str(start), "-i", pattern, "-an", "-c:v", "prores_ks",
                        "-profile:v", "4", "-pix_fmt", "yuva444p10le", str(staged)], check=True)
        os.replace(staged, dest)
    return {"type": "video", "file": str(dest), "width": 1, "at": [0.5, 0.5]}
