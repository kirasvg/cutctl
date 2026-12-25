"""Encode review and publication variants from a completed export."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

from PIL import Image

from . import media, sheets

PRESETS = {"reels": (1080, 1920), "tiktok": (1080, 1920), "shorts": (1080, 1920),
           "youtube": (1920, 1080), "whatsapp": (720, 1280), "master": (3840, 2160)}


def _clock(t):
    ms = max(0, round(t * 1000))
    seconds, ms = divmod(ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    h, m = divmod(minutes, 60)
    return "%02d:%02d:%02d,%03d" % (h, m, seconds, ms)


def _srt(rows):
    parts = []
    for row in sorted(rows, key=lambda r: r["start_s"]):
        start, end, msg = row["start_s"], row["end_s"], row["text"].strip()
        if end > start and msg:
            parts.append("%d\n%s --> %s\n%s" % (len(parts) + 1, _clock(start), _clock(end), msg))
    return "\n\n".join(parts) + "\n" if parts else ""


def _run(args):
    p = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", *args], capture_output=True, text=True)
    if p.returncode:
        raise ValueError("FFmpeg: " + p.stderr.strip()[-1200:])


def run(video, out, presets, whatsapp_mb=16, cover_frame=None):
    info = media.probe(video)
    v = info["video"]
    if not v or v["duration"] <= 0:
        raise ValueError("delivery requires a finished video with a measurable duration")
    if not 1 <= whatsapp_mb <= 100:
        raise ValueError("WhatsApp limit must be between 1 and 100 MiB")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    sidecar = Path(video + ".studio.json")
    checks = json.loads(sidecar.read_text()) if sidecar.is_file() else {}
    made = {}
    with tempfile.TemporaryDirectory(prefix=".deliver-", dir=out) as tmp:
        tmp = Path(tmp)
        for preset in dict.fromkeys(presets):
            w, h = PRESETS[preset]
            portrait = v["height"] > v["width"]
            if preset == "master" and portrait:
                w, h = h, w
            if preset == "whatsapp" and not portrait:
                w, h = h, w
            filters = "scale=%d:%d:force_original_aspect_ratio=decrease:force_divisible_by=2,pad=%d:%d:(ow-iw)/2:(oh-ih)/2,setsar=1,setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv" % (w, h, w, h)
            args = ["-i", video, "-map", "0:v:0", "-map", "0:a:0?", "-vf", filters]
            audio = ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"]
            enc = ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "fast", "-threads", "4"]
            target = tmp / (preset + (".mov" if preset == "master" else ".mp4"))
            if preset == "master":
                _run(args + ["-c:v", "prores_ks", "-profile:v", "3", "-pix_fmt", "yuv422p10le",
                             "-threads", "4", "-c:a", "pcm_s24le", str(target)])
            elif preset == "whatsapp":
                limit = whatsapp_mb * 1024 * 1024
                audio_bits = 64000 if info.get("audio") else 0
                bitrate = int((limit * 8 / v["duration"] - audio_bits) * 0.88)
                if bitrate < 30000:
                    raise ValueError("video is too long for the selected WhatsApp limit")
                bitrate = min(bitrate, 3500000)
                stem = str(tmp / "whatsapp-pass")
                for _ in range(3):
                    controls = ["-b:v", str(bitrate), "-passlogfile", stem]
                    _run(args + enc + controls + ["-pass", "1", "-an", "-f", "null", os.devnull])
                    _run(["-y"] + args + enc + controls + ["-pass", "2", "-c:a", "aac", "-b:a", "64k", str(target)])
                    if target.stat().st_size <= limit:
                        break
                    bitrate = int(bitrate * 0.90 * limit / target.stat().st_size)
                else:
                    raise ValueError("could not encode WhatsApp version below the byte limit")
            else:
                _run(args + enc + ["-crf", "18", *audio, str(target)])
            actual = media.probe(str(target))
            if (actual["video"]["width"], actual["video"]["height"]) != (w, h):
                raise ValueError("preset %s has incorrect output dimensions" % preset)
            made[preset] = {"file": str(out / target.name), "size": [w, h], "bytes": target.stat().st_size}
        n = max(1, v["frames"] or round(v["duration"] * v["fps"]))
        frame = cover_frame if cover_frame is not None else round(min(n - 1, n * 0.12))
        if not 0 <= frame < n:
            raise ValueError("cover frame must be within the video")
        rgb = media.grab(video, v["fps_str"], [frame], sheets.thumb_size(v, min(v["width"], 1080)))[frame]
        Image.fromarray(rgb).save(tmp / "cover.jpg", quality=95)
        (tmp / "captions.srt").write_text(_srt(checks.get("captions", [])), encoding="utf-8")
        owed = checks.get("credits") or []
        if owed:
            (tmp / "credits.txt").write_text("\n".join(owed) + "\n", encoding="utf-8")
        for name in [*(Path(v["file"]).name for v in made.values()), "cover.jpg", "captions.srt", *(["credits.txt"] if owed else [])]:
            os.replace(tmp / name, out / name)
    if checks.get("revision"):
        from .revisions import record_status
        record_status(checks["revision"], video, delivery=str(out.resolve()))
    return {"presets": made, "cover": str(out / "cover.jpg"), "cover_frame": frame,
            "captions": str(out / "captions.srt"), "caption_count": len(checks.get("captions", [])),
            "whatsapp_limit_bytes": whatsapp_mb * 1024 * 1024,
            **({"credits": str(out / "credits.txt"), "credit_these": owed} if owed else {})}
