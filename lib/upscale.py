"""Sharper enlargement of a small clip with Apple's on-device video model (macOS 26+).

It enlarges 4x, then sizes down to what was asked for. The model works out plausible detail, so it can misread
small text and faces: compare the result with the original before using it. On 540x960 talking footage edges came
out crisper, but a plain resize measured slightly closer to the true 1080p frames (SSIM 0.918 against 0.901). Sound is copied, timing is unchanged.
"""
import json
import os
from pathlib import Path
import subprocess
import threading
import time

import numpy as np

from . import media

MAX_FRAMES = 1800


def run(clip, out, long_side=1920, start=0.0, seconds=None):
    clip, out = str(clip), Path(out)
    if out.exists():
        raise ValueError("%s already exists; choose a new name" % out)
    if out.suffix.lower() not in (".mov", ".mp4"):
        raise ValueError("write a .mov or .mp4 file")
    info = media.probe(clip)
    v = info["video"]
    if not v:
        raise ValueError("%s has no picture" % clip)
    from . import conform
    if conform.facts(clip).get("hdr"):
        raise ValueError("this clip is HDR; upscaling works on ordinary (SDR) footage only")
    w, h = v["width"] // 2 * 2, v["height"] // 2 * 2
    if not (64 <= w <= 1920 and 64 <= h <= 1920 and w * h <= 1920 * 1080):
        raise ValueError("the clip is %dx%d; upscaling takes clips up to 1080p" % (w, h))
    if long_side <= max(w, h) or long_side > 4 * max(w, h):
        raise ValueError("the clip is %dx%d; choose a long side from %d to %d" % (w, h, max(w, h) + 2, 4 * max(w, h)))
    k = long_side / max(w, h)
    W, H = (int(round(a * k / 2)) * 2 for a in (w, h))
    fps, length = v["fps"], info["duration"] - start
    if seconds:
        length = min(length, seconds)
    if length <= 0 or length * fps > MAX_FRAMES:
        raise ValueError("up to %d frames at a time (%.0f s of this clip); pass --in and --seconds for the part you need" % (MAX_FRAMES, MAX_FRAMES / fps))
    helper = media.swift_tool("upscale")
    cut = ["-ss", "%.6f" % start] if start else []
    trim = ["-t", "%.6f" % length]
    part = out.with_name(out.stem + ".part" + out.suffix)
    codec = ["-c:v", "prores_ks", "-profile:v", "3", "-pix_fmt", "yuv422p10le"] if out.suffix.lower() == ".mov" else ["-c:v", "libx264", "-crf", "14", "-preset", "medium", "-pix_fmt", "yuv420p"]
    began = time.time()
    dec = subprocess.Popen(["ffmpeg", "-v", "error", *cut, "-i", clip, *trim, "-map", "0:v:0", "-vf", "scale=%d:%d:in_color_matrix=auto:out_range=full,format=rgb48le" % (w, h),
                            "-f", "rawvideo", "-"], stdout=subprocess.PIPE)
    up = subprocess.Popen([helper, str(w), str(h)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    enc = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb48le", "-s", "%dx%d" % (4 * w, 4 * h), "-r", v["fps_str"], "-i", "-",
                            *cut, "-i", clip, "-map", "0:v:0", "-map", "1:a:0?", *trim, "-vf",
                            "scale=%d:%d:flags=lanczos:in_range=full:out_range=tv:out_color_matrix=bt709,setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv" % (W, H),
                            *codec, "-c:a", "aac", "-b:a", "192k", str(part)], stdin=subprocess.PIPE)
    stuck = threading.Timer(60, up.kill)        # one frame should take well under a second
    small, big, count = w * h * 6, w * h * 16 * 8, 0
    try:
        while True:
            raw = dec.stdout.read(small)
            if len(raw) < small:
                break
            rgba = np.ones((h, w, 4), np.float16)
            rgba[..., :3] = np.frombuffer(raw, "<u2").reshape(h, w, 3) / np.float32(65535)
            stuck.cancel()
            stuck = threading.Timer(60, up.kill)
            stuck.start()
            up.stdin.write(rgba.tobytes())
            up.stdin.flush()
            got = up.stdout.read(big)
            if len(got) < big:
                raise ValueError(up.stderr.read().decode(errors="replace").strip() or "the upscaler stopped")
            full = np.frombuffer(got, np.float16).reshape(4 * h, 4 * w, 4)[..., :3].astype(np.float32)
            enc.stdin.write((np.clip(full, 0, 1) * 65535 + .5).astype("<u2").tobytes())
            count += 1
        up.stdin.close()
        enc.stdin.close()
        if enc.wait() or not count:
            raise ValueError("the enlarged clip could not be written")
        os.replace(part, out)
    except BrokenPipeError:
        raise ValueError(up.stderr.read().decode(errors="replace").strip() or "the upscaler stopped")
    finally:
        stuck.cancel()
        for p in (dec, up, enc):
            if p.poll() is None:
                p.kill()
            p.wait()
        if part.exists():
            part.unlink()
    return {"schema": "studio.upscale/1", "file": str(out), "from": [w, h], "to": [W, H], "frames": count, "seconds": round(time.time() - began, 1),
            "check": "The model fills in detail. Compare faces and small text with the original before using this."}


def text(report):
    return "%dx%d -> %dx%d, %d frames in %.0f s\n%s\n%s" % (*report["from"], *report["to"], report["frames"], report["seconds"], report["file"], report["check"])
