"""Turn a few spoken seconds from the review page into text, on this Mac. The recording is deleted straight away."""
from pathlib import Path
import subprocess
import tempfile

from . import transcribe

MAX_BYTES, MAX_S = 24 << 20, 120
SUFFIX = {"audio/webm": ".webm", "audio/mp4": ".m4a", "audio/ogg": ".ogg", "audio/wav": ".wav"}


def hear(raw, mime, names=()):
    suffix = SUFFIX.get((mime or "").split(";")[0].strip().lower())
    if not suffix or not raw or len(raw) > MAX_BYTES:
        raise ValueError("That recording could not be used. Try again")
    with tempfile.TemporaryDirectory(prefix="studio-voice-") as home:
        src, wav = Path(home) / ("said" + suffix), Path(home) / "heard.wav"
        src.write_bytes(raw)
        got = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-t", str(MAX_S), "-vn", "-ac", "1", "-ar", "16000", str(wav)],
                             capture_output=True, timeout=60)
        if got.returncode or not wav.is_file() or wav.stat().st_size < 16000 * 2 * .3:
            raise ValueError("That was too short to hear. Hold the key while you speak")
        said = transcribe.run(str(wav), names=tuple(names))
    if said.get("error"):
        raise ValueError("Speaking needs the local speech model: %s" % said["error"])
    text = " ".join(s.get("text", "").strip() for s in said.get("segments", [])).strip()
    if not text:
        raise ValueError("No words heard. Check the microphone, then try again")
    return {"text": text[:4000], "language": said.get("language")}
