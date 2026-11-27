"""Local speech-to-text with whisper.cpp. Nothing leaves the machine."""
import json
import os
import re
import shutil
import subprocess
import tempfile

import numpy as np

from . import media

MODEL_DIR = os.path.expanduser("~/.cache/whisper")
MODELS = ["ggml-small.bin", "ggml-base.bin", "ggml-medium.bin", "ggml-large-v3-turbo.bin"]
VAD = os.path.join(MODEL_DIR, "ggml-silero-v5.1.2.bin")  # optional; skips non-speech


def model_path():
    p = os.environ.get("STUDIO_WHISPER_MODEL")
    root=os.environ.get("STUDIO_WORKSPACE")
    if root:
        from pathlib import Path
        if p and Path(p).expanduser().resolve().is_relative_to(Path(root).resolve()) and Path(p).expanduser().is_file():return str(Path(p).expanduser().resolve())
        return None
    if p and os.path.exists(p):
        return p
    for m in MODELS:
        if os.path.exists(os.path.join(MODEL_DIR, m)):
            return os.path.join(MODEL_DIR, m)
    return None


def available():
    """None when transcription can run, else the reason it can't."""
    if not shutil.which("whisper-cli"):
        return "whisper-cli not installed (brew install whisper-cpp)"
    if not model_path():
        return ("no whisper model in %s; download ggml-small.bin from "
                "https://huggingface.co/ggerganov/whisper.cpp" % MODEL_DIR)
    return None


def _snap(segs, x, sr=16000, reach=0.3):
    """Move each word's start to the nearest onset of speech energy (whisper word boundaries
    are contiguous, so a word often 'starts' when the previous one ends), and strip the
    commas whisper adds to isolated words."""
    hop = sr // 100
    k = len(x) // hop
    if not k:
        return segs
    db = 20 * np.log10(np.sqrt((x[:k * hop].reshape(k, hop) ** 2).mean(1)) + 1e-9)
    floor = np.percentile(db, 10)
    voiced = db > max(-45.0, floor + 12)
    onsets = np.nonzero(voiced[1:] & ~voiced[:-1])[0] + 1
    # silence before each onset, in 10 ms steps (a word boundary usually follows a pause)
    gaps = []
    for j in onsets:
        g = 0
        while j - 1 - g >= 0 and not voiced[j - 1 - g] and g < 30:
            g += 1
        gaps.append(g)
    gaps = np.array(gaps)
    out, prev = [], -1.0
    for i, w in enumerate(segs):
        w = dict(w)
        w["text"] = w["text"].strip().rstrip(",")
        if len(onsets):
            t = w["start_s"] * 100
            ok = (np.abs(onsets - t) <= reach * 100) & (onsets > prev * 100 + 10)
            if ok.any():
                score = np.abs(onsets - t) - 0.5 * np.minimum(gaps, 30)
                score[~ok] = 1e9
                w["start_s"] = round(onsets[int(np.argmin(score))] / 100.0, 2)
        prev = w["start_s"]
        out.append(w)
    for a, b in zip(out, out[1:]):  # keep order and no overlaps
        b["start_s"] = max(b["start_s"], a["start_s"] + 0.05)
        a["end_s"] = min(a["end_s"], b["start_s"])
    return out


def _whisper(path, language="auto", words=False):
    """Speech segments [{start_s, end_s, text}] plus the detected language.

    Segments over near-silence and bracketed non-speech tags ("[Music]") are dropped:
    whisper invents words when nobody is talking.
    """
    why = available()
    if why:
        return {"error": why}
    x = media.audio(path, 16000)
    if not len(x):
        return {"language": None, "segments": []}
    tmp = tempfile.mkdtemp(prefix="studio-whisper-")
    try:
        wav = os.path.join(tmp, "a.wav")
        import wave
        with wave.open(wav, "wb") as wf:
            wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(16000)
            wf.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
        base = os.path.join(tmp, "out")
        # -mc 0: no carried-over context, which stops whisper looping one line over and over.
        # -sns: suppress non-speech tokens. --vad: only transcribe where someone is speaking.
        cmd = ["whisper-cli", "-m", model_path(), "-f", wav, "-l", language, "-ojf", "-of", base,
               "-t", str(max(2, (os.cpu_count() or 4) - 1)), "-np", "-mc", "0", "-sns"]
        if os.environ.get("STUDIO_WHISPER_CPU")=="1":cmd += ["-ng"]
        if words:
            # One word per segment, with DTW token alignment for tighter timing.
            cmd += ["-ml", "1", "-sow"]
            preset = os.path.basename(model_path()).replace("ggml-", "").replace(".bin", "")
            if preset in ("tiny", "base", "small", "medium", "large-v3-turbo"):
                cmd += ["-dtw", preset.replace("large-v3-turbo", "large.v3.turbo")]
        if not os.environ.get("STUDIO_WORKSPACE") and os.path.exists(VAD):
            cmd += ["--vad", "-vm", VAD]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode or not os.path.exists(base + ".json"):
            return {"error": "whisper-cli failed: " + (r.stderr.strip().splitlines() or ["unknown"])[-1]}
        with open(base + ".json") as f:
            j = json.load(f)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    win = 1600  # 0.1 s
    k = len(x) // win
    db = 20 * np.log10(np.sqrt((x[:k * win].reshape(k, win) ** 2).mean(1)) + 1e-9) if k else np.zeros(0)
    segs = []
    for s in j.get("transcription", []):
        text = s.get("text", "").strip()
        a, b = s["offsets"]["from"] / 1000.0, s["offsets"]["to"] / 1000.0
        if not text or re.fullmatch(r"[\[\(\*♪].*[\]\)\*♪]", text):
            continue
        part = db[int(a * 10):max(int(a * 10) + 1, int(b * 10))]
        if len(part) and part.max() < -45:
            continue
        ps = [t["p"] for t in s.get("tokens", []) if not t.get("text", "").startswith("[_")]
        conf = round(float(np.mean(ps)), 2) if ps else None
        segs.append({"start_s": round(a, 2), "end_s": round(b, 2), "text": text, "confidence": conf})
    if words and segs:
        segs = _snap(segs, x)
    repeats = sum(1 for p, q in zip(segs, segs[1:]) if p["text"] == q["text"])
    notes = []
    if segs and repeats >= 2:
        notes.append("Repeated lines: likely invented over music or noise. Treat as unreliable.")
    low = [s for s in segs if s["confidence"] is not None and s["confidence"] < 0.7]
    if low:
        notes.append("%d of %d segments under 0.7 confidence: verify before quoting them on screen."
                     % (len(low), len(segs)))
    return {"language": j.get("result", {}).get("language"), "model": os.path.basename(model_path()),
            "vad": os.path.exists(VAD), "segments": segs, "notes": notes}


def run(path,language="auto",words=False,asr=None):
    # Omitted policy is the exact legacy library/caption path.
    if asr is None:return _whisper(path,language,words)
    if asr not in ('auto','apple','whisper'):return {'error':'asr must be auto, apple or whisper'}
    from pathlib import Path
    from . import fsutil
    source=Path(path).expanduser().resolve()
    if not source.is_file():return {'error':'Source must exist','backend_requested':asr}
    digest=fsutil.sha256_file(source)
    fallback=None;preflight=None
    if asr!='whisper':
        if language=='auto':
            fallback='Apple requires an explicit locale; Whisper handles auto language detection.'
            if asr=='apple':return {'error':fallback,'backend':'apple','backend_requested':asr,'person_action':'Choose --language en-US or another supported locale; ./studio transcribe --probe lists installed/supported locales.'}
        else:
            from . import apple_asr
            preflight=apple_asr.probe(language)
            if preflight['status']=='resource-busy':
                return {'error':preflight['reason'],'backend':None,'backend_requested':asr,'probe':preflight}
            if preflight['ready']:
                try:
                    result=apple_asr.transcribe(path,preflight,words)
                    return dict(result,backend='apple',backend_requested=asr,fallback_reason=None)
                except (OSError,ValueError,KeyError,TypeError) as exc:
                    # Once selected, do not switch engines or publish partial text.
                    return {'error':str(exc),'backend':'apple','backend_requested':asr,'fallback_reason':None,'probe':preflight}
            fallback=preflight['reason']
            if asr=='apple':return {'error':fallback,'backend':'apple','backend_requested':asr,'probe':preflight,'person_action':preflight['person_action']}
    whisper_language=language.lower().replace('_','-').split('-')[0]
    whisper_language={'nb':'no','nn':'no','fil':'tl'}.get(whisper_language,whisper_language)
    result=_whisper(path,whisper_language,words)
    if fsutil.sha256_file(source)!=digest:return {'error':'Source changed during ASR; discard observation','backend':'whisper','backend_requested':asr}
    result=dict(result,source={'path':str(source),'sha256':digest,'audio_start_s':None},time_base='decoded_audio_local',confidence_semantics='Whisper token mean; uncalibrated')
    return dict(result,backend='whisper',backend_requested=asr,requested_language=language,whisper_language=whisper_language,whisper_execution='cpu-requested' if os.environ.get('STUDIO_WHISPER_CPU')=='1' else 'backend-default',fallback_reason=fallback,**({'apple_probe':preflight} if preflight else {}))
