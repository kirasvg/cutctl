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
# Most accurate first. large-v3-turbo (q8_0, 834 MB) cut Hindi word errors from ~42% to ~15%
# against small on known-script test speech, with English level (its only English "errors" were
# digits for spoken numbers); it takes about as long as small on an idle M3 (tests in CHANGELOG.md).
MODELS = ["ggml-large-v3-turbo-q8_0.bin", "ggml-large-v3-turbo.bin", "ggml-small.bin", "ggml-base.bin",
          "ggml-medium.bin"]
# Silero v5.1.2 stays: v6.2.0 raised Hindi word errors on the same test (small 40% -> 64%,
# turbo 16% -> 28% on clean speech).
VAD = os.path.join(MODEL_DIR, "ggml-silero-v5.1.2.bin")  # optional; skips non-speech


def model_path():
    p = os.environ.get("STUDIO_WHISPER_MODEL")
    root=os.environ.get("STUDIO_WORKSPACE")
    if root:
        from pathlib import Path
        if p and Path(p).expanduser().resolve().is_relative_to(Path(root).resolve()) and Path(p).expanduser().is_file():return str(Path(p).expanduser().resolve())
        p = None        # a model outside the workspace is only used by its known name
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
        return ("no whisper model in %s; download ggml-large-v3-turbo-q8_0.bin (best, 834 MB) or "
                "ggml-small.bin (488 MB) from https://huggingface.co/ggerganov/whisper.cpp" % MODEL_DIR)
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
            # Never move a start past the word's own end (short words like "a" would invert).
            ok = ((np.abs(onsets - t) <= reach * 100) & (onsets > prev * 100 + 10)
                  & (onsets < w["end_s"] * 100 - 3))
            if ok.any():
                score = np.abs(onsets - t) - 0.5 * np.minimum(gaps, 30)
                score[~ok] = 1e9
                w["start_s"] = round(onsets[int(np.argmin(score))] / 100.0, 2)
        prev = w["start_s"]
        out.append(w)
    for a, b in zip(out, out[1:]):  # keep order and no overlaps
        b["start_s"] = round(max(b["start_s"], a["start_s"] + 0.05), 2)
        a["end_s"] = round(max(min(a["end_s"], b["start_s"]), a["start_s"] + 0.02), 2)
    if out:
        out[-1]["end_s"] = round(max(out[-1]["end_s"], out[-1]["start_s"] + 0.02), 2)
    return out


# Whisper tidies speech as it writes. Shown messy text, and reminded of it all the way through, it
# writes down the "um"s and doubled words too, which editing by transcript needs.
VERBATIM = {"en": "Umm, let me think like, hmm... Okay, here's what I'm, uh, I'm thinking. So, um, the the thing is, uh,",
            "hi": "उम्म, तो, अम्म, मैं मैं सोच रही थी। हम्म, मतलब, वो वो बात ये है। उम्म, ठीक है।"}


def _detect(wav):
    r = subprocess.run(["whisper-cli", "-m", model_path(), "-f", wav, "-dl", "-np"], capture_output=True, text=True, errors="replace")
    m = re.search(r"auto-detected language: (\w+)", r.stderr + r.stdout)
    return m.group(1) if m else "auto"


def _stretches(x, sr=16000, pause=.3, longest=24, shortest=1.2):
    """Speech between pauses, as sample ranges that cover everything said. Very short bits join a neighbour."""
    hop = sr // 100
    k = len(x) // hop
    if not k:
        return [(0, len(x))]
    db = 20 * np.log10(np.sqrt((x[:k * hop].reshape(k, hop) ** 2).mean(1)) + 1e-9)
    loud = np.nonzero(db > max(-45.0, np.percentile(db, 10) + 12))[0]
    if not len(loud):
        return [(0, len(x))]
    runs = [[int(loud[0]), int(loud[0]) + 1]]
    for i in loud[1:]:
        if i - runs[-1][1] >= pause * 100:
            runs.append([int(i), int(i) + 1])
        else:
            runs[-1][1] = int(i) + 1
    out = [runs[0]]
    for r in runs[1:]:
        small = min(r[1] - r[0], out[-1][1] - out[-1][0]) < shortest * 100
        if small and r[0] - out[-1][1] < 80 and r[1] - out[-1][0] <= longest * 100:
            out[-1][1] = r[1]
        else:
            out.append(r)
    return [(max(0, (a - 20) * hop), min(len(x), (b + 25) * hop)) for a, b in out]


def _whisper(path, language="auto", words=False, verbatim=False, names=()):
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
    # Whisper writes a sentence said twice only once when it hears both together. For a verbatim
    # transcript each stretch of speech between pauses is transcribed by itself, so retakes stay.
    pieces = _stretches(x) if verbatim else [(0, len(x))]
    tmp = tempfile.mkdtemp(prefix="studio-whisper-")
    rows, heard = [], []
    try:
        import wave
        files = []
        for k, (a, b) in enumerate(pieces):
            wav = os.path.join(tmp, "%04d.wav" % k)
            with wave.open(wav, "wb") as wf:
                wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(16000)
                wf.writeframes((np.clip(x[a:b], -1, 1) * 32767).astype(np.int16).tobytes())
            files.append(wav)
        if verbatim and language == "auto":
            language = _detect(max(files, key=os.path.getsize))
        # -mc 0: no carried-over context, which stops whisper looping one line over and over.
        # -sns: suppress non-speech tokens. --vad: only transcribe where someone is speaking.
        base_cmd = ["whisper-cli", "-m", model_path(), "-l", language, "-ojf",
                    "-t", str(max(2, (os.cpu_count() or 4) - 1)), "-np", "-mc", "0", "-sns"]
        if os.environ.get("STUDIO_WHISPER_CPU")=="1":base_cmd += ["-ng"]
        if verbatim:
            base_cmd[base_cmd.index("-mc") + 1] = "224"     # the prompt lives in the context window that -mc 0 closes
            base_cmd += ["--prompt", (", ".join(names) + ". " if names else "") + VERBATIM.get(language, VERBATIM["en"])]
        elif names:
            base_cmd[base_cmd.index("-mc") + 1] = "64"
            base_cmd += ["--prompt", ", ".join(names) + "."]
        if words:
            # One word per segment, with DTW token alignment for tighter timing.
            base_cmd += ["-ml", "1", "-sow"]
            preset = re.sub(r"-q\d_\d$", "", os.path.basename(model_path()).replace("ggml-", "").replace(".bin", ""))
            if preset in ("tiny", "base", "small", "medium", "large-v3-turbo"):
                base_cmd += ["-dtw", preset.replace("large-v3-turbo", "large.v3.turbo")]
        if not os.environ.get("STUDIO_WORKSPACE") and os.path.exists(VAD) and not verbatim:
            base_cmd += ["--vad", "-vm", VAD]
        for first in range(0, len(files), 40):
            group = files[first:first + 40]
            cmd = base_cmd + [a for f in group for a in ("-f", f, "-of", f[:-4])]
            # whisper.cpp can split one multi-byte character (Devanagari, emoji) across tokens, so its
            # log and token text are not always valid UTF-8: decode with replacement instead of crashing.
            r = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
            if r.returncode or not all(os.path.exists(f[:-4] + ".json") for f in group):
                return {"error": "whisper-cli failed: " + (r.stderr.strip().splitlines() or ["unknown"])[-1]}
        for wav, (a, b) in zip(files, pieces):
            with open(wav[:-4] + ".json", encoding="utf-8", errors="replace") as f:
                j = json.load(f)
            heard.append((j.get("result", {}).get("language"), b - a))
            for s in j.get("transcription", []):
                lo, hi = (min(s["offsets"][k] / 1000.0, (b - a) / 16000) + a / 16000 for k in ("from", "to"))
                rows.append((lo, hi, s))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    win = 1600  # 0.1 s
    k = len(x) // win
    db = 20 * np.log10(np.sqrt((x[:k * win].reshape(k, win) ** 2).mean(1)) + 1e-9) if k else np.zeros(0)
    segs = []
    for a, b, s in rows:
        text = s.get("text", "").strip()
        if not text or re.fullmatch(r"[\[\(\*♪].*[\]\)\*♪]", text):
            continue
        # A word's DTW time can sit in the pause before it, so look 0.3 s either side of a word.
        pad = 3 if words else 0
        part = db[max(0, int(a * 10) - pad):max(int(a * 10) + 1, int(b * 10)) + pad]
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
    return {"language": max(heard, key=lambda h: h[1])[0] if heard else None, "model": os.path.basename(model_path()),
            "vad": os.path.exists(VAD), "segments": segs, "notes": notes}


def run(path,language="auto",words=False,asr=None,verbatim=False,names=()):
    # Omitted policy is the exact legacy library/caption path.
    if verbatim:
        words=True
        if asr not in (None,'whisper'):return {'error':'verbatim needs --asr whisper: only whisper takes the prompt that keeps fillers','backend_requested':asr}
    if names and asr not in (None,'whisper'):return {'error':'names need --asr whisper','backend_requested':asr}
    if asr is None:return _whisper(path,language,words,verbatim,names)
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
    result=_whisper(path,whisper_language,words,verbatim,names)
    if verbatim and "error" not in result:result["verbatim"]=True
    if fsutil.sha256_file(source)!=digest:return {'error':'Source changed during ASR; discard observation','backend':'whisper','backend_requested':asr}
    result=dict(result,source={'path':str(source),'sha256':digest,'audio_start_s':None},time_base='decoded_audio_local',confidence_semantics='Whisper token mean; uncalibrated')
    return dict(result,backend='whisper',backend_requested=asr,requested_language=language,whisper_language=whisper_language,whisper_execution='cpu-requested' if os.environ.get('STUDIO_WHISPER_CPU')=='1' else 'backend-default',fallback_reason=fallback,**({'apple_probe':preflight} if preflight else {}))
