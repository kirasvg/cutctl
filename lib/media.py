"""ffmpeg/ffprobe plumbing. Everything else in studio works on numpy arrays."""
import functools
import json
import re
import shutil
import subprocess
import sys

import numpy as np


# Hardware video decoding on macOS (about 2x faster on 4K/6K HEVC). ffmpeg falls back to
# software decoding by itself when a file can't be decoded in hardware.
HW = ["-hwaccel", "videotoolbox"] if sys.platform == "darwin" else []


def _conform(path, scale):
    from . import conform
    return conform.resize(path, scale)


@functools.lru_cache(maxsize=None)
def _aac_can_average(ffmpeg):
    try:
        return "-aac_rc" in subprocess.run([ffmpeg, "-hide_banner", "-h", "encoder=aac"], capture_output=True, text=True, errors="replace",
                                           stdin=subprocess.DEVNULL, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return False


def aac():
    """Arguments for AAC sound. FFmpeg 9.1's constant-bitrate control loops forever on some sound, with either of
    its best encoders; its average-bitrate mode doesn't. Older versions lack the option and don't need it."""
    return ["-c:a", "aac"] + (["-aac_rc", "abr"] if _aac_can_average(shutil.which("ffmpeg") or "ffmpeg") else [])


def need(*tools):
    missing = [t for t in tools if not shutil.which(t)]
    if missing:
        sys.exit("studio: missing required tool(s): " + ", ".join(missing))


def _rate(s):
    try:
        a, b = s.split("/")
        return float(a) / float(b) if float(b) else 0.0
    except Exception:
        return 0.0


def probe(path):
    """Container facts, with width/height as displayed (rotation applied)."""
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
        capture_output=True, text=True)
    if r.returncode:
        sys.exit("studio: ffprobe failed on %s: %s" % (path, r.stderr.strip()))
    j = json.loads(r.stdout)
    fmt = j.get("format", {})
    v = next((s for s in j["streams"] if s["codec_type"] == "video"
              and not s.get("disposition", {}).get("attached_pic")), None)
    a = next((s for s in j["streams"] if s["codec_type"] == "audio"), None)
    info = {"path": path, "duration": float(fmt.get("duration", 0) or 0),
            "size_bytes": int(fmt.get("size", 0) or 0), "video": None, "audio": None}
    if v:
        rot = 0
        for sd in v.get("side_data_list", []):
            if "rotation" in sd:
                rot = int(round(float(sd["rotation"])))
        if "rotate" in v.get("tags", {}):
            rot = int(v["tags"]["rotate"])
        w, h = v["width"], v["height"]
        if abs(rot) % 180 == 90:
            w, h = h, w
        avg, real = _rate(v.get("avg_frame_rate", "")), _rate(v.get("r_frame_rate", ""))
        fps = avg or real
        fps_str = v.get("avg_frame_rate") if avg else v.get("r_frame_rate")
        info["video"] = {
            "width": w, "height": h, "fps": round(fps, 3), "fps_str": fps_str,
            "variable_frame_rate": bool(avg and real and abs(avg - real) > 0.01 * real),
            "codec": v.get("codec_name"), "pix_fmt": v.get("pix_fmt"), "rotation": rot,
            "duration": float(v.get("duration", info["duration"]) or 0),
            "frames": int(v["nb_frames"]) if v.get("nb_frames", "").isdigit() else None,
        }
    if a:
        info["audio"] = {"codec": a.get("codec_name"), "sample_rate": int(a.get("sample_rate", 0) or 0),
                         "channels": a.get("channels"),
                         "duration": float(a.get("duration", info["duration"]) or 0)}
    return info


def frames(path, fps, size=(128, 128)):
    """Yield RGB uint8 frames at a constant `fps`, squashed to `size` (w, h).

    Frame i always sits at time i / fps, whatever the source frame rate was.
    """
    w, h = size
    cmd = ["ffmpeg", "-v", "error", "-nostdin"] + HW + ["-i", path, "-an", "-sn",
           "-vf", ",".join(["fps=%s" % fps] + _conform(path, "scale=%d:%d:flags=area" % (w, h))),
           "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    n = w * h * 3
    try:
        while True:
            buf = p.stdout.read(n)
            if len(buf) < n:
                break
            yield np.frombuffer(buf, np.uint8).reshape(h, w, 3)
    finally:
        p.stdout.close()
        p.wait()


def _any_of(terms):
    """Join terms with + as a balanced tree. ffmpeg's expression parser recurses on a flat chain
    and silently returns nothing past ~100 terms; a tree keeps the depth at log2(n)."""
    if len(terms) == 1:
        return terms[0]
    mid = len(terms) // 2
    return "(%s+%s)" % (_any_of(terms[:mid]), _any_of(terms[mid:]))


def grab(path, fps, indices, size):
    """Return the frames at the given constant-rate indices (sorted, unique), sized (w, h)."""
    indices = sorted(set(int(i) for i in indices))
    if not indices:
        return {}
    w, h = size
    sel = _any_of(["eq(n,%d)" % i for i in indices])
    cmd = ["ffmpeg", "-v", "error", "-nostdin"] + HW + ["-i", path, "-an", "-sn",
           "-vf", ",".join(["fps=%s,select='%s'" % (fps, sel)] + _conform(path, "scale=%d:%d" % (w, h))),
           "-fps_mode", "passthrough", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    r = subprocess.run(cmd, capture_output=True)
    raw = r.stdout
    n = w * h * 3
    got = len(raw) // n
    if got == 0:
        sys.exit("studio: could not read frames from %s: %s"
                 % (path, r.stderr.decode(errors="replace").strip()[-300:] or "ffmpeg returned nothing"))
    return {indices[k]: np.frombuffer(raw[k * n:(k + 1) * n], np.uint8).reshape(h, w, 3)
            for k in range(got)}


def audio(path, sr=22050):
    """Mono float32 samples, or an empty array when the file has no audio."""
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-i", path, "-vn", "-sn",
           "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"]
    raw = subprocess.run(cmd, capture_output=True).stdout
    return np.frombuffer(raw, np.float32).copy()


def loudness(path):
    """EBU R128 integrated loudness (LUFS), loudness range (LU) and true peak (dBTP)."""
    cmd = ["ffmpeg", "-hide_banner", "-nostats", "-nostdin", "-i", path, "-vn", "-sn",
           "-af", "ebur128=peak=true", "-f", "null", "-"]
    err = subprocess.run(cmd, capture_output=True, text=True).stderr
    tail = err[err.rfind("Summary:"):] if "Summary:" in err else ""

    def num(pat):
        m = re.search(pat, tail)
        try:
            return float(m.group(1)) if m else None
        except ValueError:
            return None

    return {"integrated_lufs": num(r"I:\s+(-?[\d.]+|-inf) LUFS"),
            "range_lu": num(r"LRA:\s+(-?[\d.]+) LU"),
            "true_peak_db": num(r"Peak:\s+(-?[\d.]+|-inf) dBFS")}


def seg_exe():
    """Path to the person-matte tool: Apple Vision on a Mac (built on first use), else the optional add-on."""
    from . import cutout
    if not cutout.vision():
        return cutout.tool()
    return swift_tool("seg")


def swift_tool(name):
    """Compile tools/<name>.swift on first use (or after it changes) and return the binary."""
    import os
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    from . import runtime
    local = os.path.join(here,"tools",".build")
    build = local if os.path.isdir(os.path.join(here,".git")) and not os.environ.get("STUDIO_WORKSPACE") else str(runtime.cache_dir()/"swift")
    exe, src = os.path.join(build,name), os.path.join(here,"tools",name+".swift")
    if not os.path.exists(exe) or os.path.getmtime(exe) < os.path.getmtime(src):
        need("swiftc")
        os.makedirs(os.path.dirname(exe), exist_ok=True)
        subprocess.check_call(["swiftc", "-O", src, "-o", exe])
    return exe
