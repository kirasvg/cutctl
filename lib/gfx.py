"""Render motion graphics with an outside engine and bring them in as a studio `video` layer.

Engines:
  raea   React/TypeScript compositions on the GPU (https://github.com/shinyobjectz/raea,
         FSL-1.1-ALv2: free for any use except a product competing with raea). A .tsx file.

`./studio gfx title.tsx --out gfx/title.mov --edit edit.json` renders the composition with a
transparent background at the edit's size and frame rate, checks the result really has alpha
(and doesn't cover the whole frame), and prints a layer to paste into the edit.

Renders run offline (RAEA_OFFLINE=1) so nothing is fetched: fonts come from studio's fonts/,
copied next to the composition as media/fonts/ (use staticFile("fonts/<file>") in the TSX).
"""
import math
import os
import shutil
import subprocess
import tempfile

import numpy as np

from . import media

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def find_raea():
    for p in (os.environ.get("STUDIO_RAEA"), os.path.expanduser("~/.raea/bin/raea"), shutil.which("raea")):
        if p and os.path.exists(p):
            return p
    return None


def _stage_fonts(tsx):
    """Copy studio's fonts (and their licences) to <tsx dir>/media/fonts when the TSX uses them."""
    with open(tsx) as f:
        src = f.read()
    if "fonts/" not in src:
        return []
    dst = os.path.join(os.path.dirname(os.path.abspath(tsx)), "media", "fonts")
    os.makedirs(dst, exist_ok=True)
    made = []
    for name in os.listdir(os.path.join(HERE, "fonts")):
        if name in src or name.startswith("OFL"):
            t = os.path.join(dst, name)
            if not os.path.exists(t):
                shutil.copy2(os.path.join(HERE, "fonts", name), t)
                made.append(t)
    return made


def _alpha_stats(path, info):
    n = info["video"].get("frames") or 0
    mid = max(0, int(n) // 2) if n else 0
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-vf", "select=eq(n\\,%d)" % mid, "-frames:v", "1",
                          "-pix_fmt", "rgba", "-f", "rawvideo", "-"], capture_output=True).stdout
    w, h = info["video"]["width"], info["video"]["height"]
    if len(raw) != w * h * 4:
        return None
    a = np.frombuffer(raw, np.uint8).reshape(h, w, 4)[..., 3]
    return {"frame": mid, "opaque_share": round(float((a > 250).mean()), 3),
            "transparent_share": round(float((a < 5).mean()), 3)}


def _has_alpha(video):
    pix = video.get("pix_fmt") or ""
    return pix.startswith(("yuva", "rgba", "bgra", "argb", "abgr", "gbrap", "ya", "ayuv", "vuya"))


def _conform(src, dst, video, size, fps, frames, codec):
    """Apply output overrides that raea can ignore for registered compositions."""
    filters = []
    if fps and abs(video["fps"] - fps) > 0.001:
        filters.append("fps=%g" % fps)
    if size and size != (video["width"], video["height"]):
        filters.extend(["scale=%d:%d:force_original_aspect_ratio=decrease:flags=bicubic" % size,
                        "pad=%d:%d:(ow-iw)/2:(oh-ih)/2:color=black@0" % size, "setsar=1"])
    if not filters and (frames is None or frames == video["frames"]):
        return src
    formats = {"prores": ("yuva444p10le", ["-c:v", "prores_ks", "-profile:v", "4"]),
               "rle": ("argb", ["-c:v", "qtrle"]),
               "png": ("rgba", ["-c:v", "png"])}
    if codec not in formats:
        raise SystemExit("studio gfx: raea ignored an output override and Studio cannot safely conform %s alpha; "
                         "use ProRes or set the composition metadata to the requested values" % codec)
    pix, encoding = formats[codec]
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-i", src, "-map", "0:v:0",
           "-vf", ",".join(["format=" + pix, *filters]), *encoding, "-pix_fmt", pix]
    if frames is not None:
        cmd += ["-frames:v", str(frames)]
    r = subprocess.run([*cmd, dst], capture_output=True, text=True)
    if r.returncode:
        raise SystemExit("studio gfx: could not conform the alpha render:\n" + r.stderr[-3000:])
    return dst


def run(tsx, out, edit=None, fps=None, size=None, frames=None, composition=None, codec="prores", online=False):
    exe = find_raea()
    if not exe:
        raise SystemExit("studio gfx: raea isn't installed. Get the macOS tarball from "
                         "https://github.com/shinyobjectz/raea/releases, check its .sha256, and extract it to "
                         "~/.raea (or set STUDIO_RAEA to the raea binary).")
    if not out.endswith(".mov"):
        raise SystemExit("studio gfx: --out must be a .mov (an .mp4 can't hold transparency)")
    if edit:
        from . import spec
        E = spec.load(edit)
        fps = E["canvas"]["fps"] if fps is None else fps
        if not size:
            size = (E["canvas"]["width"], E["canvas"]["height"])
    if size is not None:
        size = tuple(size)
        if len(size) != 2 or any(type(v) is not int or v <= 0 for v in size):
            raise SystemExit("studio gfx: --size must be positive width and height (WxH)")
    if fps is not None and (not math.isfinite(fps) or fps <= 0):
        raise SystemExit("studio gfx: --fps must be finite and positive")
    if frames is not None and (type(frames) is not int or frames <= 0):
        raise SystemExit("studio gfx: --frames must be a positive whole number")
    staged = _stage_fonts(tsx)
    out_dir = os.path.dirname(os.path.abspath(out))
    os.makedirs(out_dir, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".studio-gfx-", dir=out_dir) as tmp:
        src, info, notes = _render(exe, tsx, tmp, fps, size, frames, composition, codec, online)
        v = info["video"]
        pix = v["pix_fmt"]
        st = _alpha_stats(src, info)
        if st is None:
            raise SystemExit("studio gfx: could not decode an alpha frame for verification")
        os.replace(src, out)
    warnings = []
    if st["transparent_share"] < 0.05:
        warnings.append("the middle frame is %d%% opaque: a full-frame background will hide the footage; draw "
                        "nothing behind the graphics" % (100 * (1 - st["transparent_share"])))
    rel = out
    if edit:
        rel = os.path.relpath(os.path.abspath(out), os.path.dirname(os.path.abspath(edit)))
    layer = {"type": "video", "file": rel, "width": 1.0, "at": [0.5, 0.5], "in_s": 0, "loop": False}
    return {"file": out, "engine": "raea", "size": [v["width"], v["height"]], "fps": v["fps"],
            "frames": v.get("frames"), "pix_fmt": pix, "alpha": st, "fonts_staged": staged,
            "raea_notes": notes[:10], "warnings": warnings, "layer": layer}


def _render(exe, tsx, tmp, fps, size, frames, composition, codec, online):
    src = os.path.join(tmp, "render.mov")
    cmd = [exe, "render", os.path.abspath(tsx), "-o", src, "--alpha", "--alpha-codec", codec]
    if fps:
        cmd += ["--fps", "%g" % fps]
    if size:
        cmd += ["--w", str(size[0]), "--h", str(size[1])]
    if frames:
        cmd += ["--frames", str(frames)]
    if composition:
        cmd += ["--composition", composition]
    env = dict(os.environ)
    if not online:
        env["RAEA_OFFLINE"] = "1"
    r = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=os.path.dirname(os.path.abspath(tsx)))
    log = (r.stdout or "") + (r.stderr or "")
    # raea's exposure check reads transparent pixels as white; that warning is noise for an overlay.
    notes = [ln.strip() for ln in log.splitlines()
             if ln.strip() and "exposure:" not in ln and ("NOTE" in ln or "ERROR" in ln or "didn't" in ln
                                                          or "REFUSED" in ln)]
    if r.returncode != 0 or not os.path.exists(src):
        raise SystemExit("studio gfx: raea render failed:\n" + log[-3000:])
    info = media.probe(src)
    v = info["video"]
    if not v or not _has_alpha(v):
        raise SystemExit("studio gfx: raea rendered no video with alpha (%s)" % (v["pix_fmt"] if v else "no video"))
    final = _conform(src, os.path.join(tmp, "conformed.mov"), v, size, fps, frames, codec)
    if final != src:
        info = media.probe(final)
        v = info["video"]
        if not v or not _has_alpha(v):
            raise SystemExit("studio gfx: conformed render lost its alpha channel")
    if size and (v["width"], v["height"]) != size:
        raise SystemExit("studio gfx: expected %dx%d, got %dx%d" % (*size, v["width"], v["height"]))
    if fps and abs(v["fps"] - fps) > 0.001:
        raise SystemExit("studio gfx: expected %g fps, got %g fps" % (fps, v["fps"]))
    if frames is not None and v["frames"] != frames:
        raise SystemExit("studio gfx: requested %d frames, but the composition produced %s" % (frames, v["frames"]))
    return final, info, notes
