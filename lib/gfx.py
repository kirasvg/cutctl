"""Render motion graphics with an outside engine and bring them in as a studio `video` layer.

Engines:
  raea          React/TypeScript compositions on the GPU (https://github.com/shinyobjectz/raea,
                FSL-1.1-ALv2: free for any use except a product competing with raea). A .tsx file.
  hyperframes   HTML + CSS + seekable animation (GSAP, CSS, WAAPI) rendered frame by frame in
                headless Chrome (https://github.com/heygen-com/hyperframes, Apache-2.0). An .html
                file, or a folder holding index.html. Node 22.19+ and a pinned CLI under
                ~/.cutctl/hyperframes (see guides/motion-graphics.md).
  blender       A .blend file, or a .py script that builds a scene with bpy (Blender is separately
                installed, GPL; it runs as its own program). Rendered with a transparent film.

`./studio gfx title.tsx --out gfx/title.mov --edit edit.json` renders the composition with a
transparent background at the edit's size and frame rate, checks the result really has alpha
(and doesn't cover the whole frame), and prints a layer to paste into the edit.

Renders run offline (RAEA_OFFLINE=1) so nothing is fetched: fonts come from studio's fonts/,
copied next to the composition as media/fonts/ (use staticFile("fonts/<file>") in the TSX).
"""
import json
import math
import os
import re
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


HF_HOME = os.path.expanduser("~/.cutctl/hyperframes")
HF_ENV = {"HYPERFRAMES_NO_TELEMETRY": "1", "DO_NOT_TRACK": "1", "HYPERFRAMES_NO_UPDATE_CHECK": "1",
          "HYPERFRAMES_NO_AUTO_INSTALL": "1", "HYPERFRAMES_NO_OPTIONAL_INSTALL": "1",
          "HYPERFRAMES_NO_CAPTURE_DOTENV": "1", "HYPERFRAMES_NO_PREVIEW_DISCOVERY": "1"}
HF_NODE_MIN = (22, 19)


def engine_for(path):
    """raea for a .tsx; hyperframes for an .html file or a folder with index.html."""
    if os.path.isdir(path) or path.lower().endswith((".html", ".htm")):
        return "hyperframes"
    from . import lottie
    if lottie.is_lottie(path):
        return "lottie"
    if path.lower().endswith((".tsx", ".jsx")):
        return "raea"
    if path.lower().endswith((".blend", ".py")):
        return "blender"
    raise SystemExit("studio gfx: give a HyperFrames .html file or folder with index.html, a Lottie .json or .lottie, a raea .tsx, or a Blender .blend or .py")


def _node_version(exe):
    try:
        out = subprocess.run([exe, "-v"], capture_output=True, text=True, timeout=20).stdout.strip()
        return tuple(int(x) for x in out.lstrip("v").split(".")[:2])
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def find_node():
    """A Node new enough for HyperFrames: STUDIO_NODE, then PATH, then nvm installs (newest first)."""
    cands = [os.environ.get("STUDIO_NODE"), shutil.which("node")]
    nvm = os.path.expanduser("~/.nvm/versions/node")
    if os.path.isdir(nvm):
        def key(v):
            try:
                return tuple(int(x) for x in v.lstrip("v").split("."))
            except ValueError:
                return (0,)
        cands += [os.path.join(nvm, v, "bin", "node") for v in sorted(os.listdir(nvm), key=key, reverse=True)]
    for c in cands:
        if c and os.path.exists(c):
            v = _node_version(c)
            if v and v >= HF_NODE_MIN:
                return c
    return None


def find_hyperframes():
    for p in (os.environ.get("STUDIO_HYPERFRAMES"),
              os.path.join(HF_HOME, "node_modules", "hyperframes", "dist", "cli.js")):
        if p and os.path.exists(p):
            return p
    return None


def _hf_entry(path):
    """(project folder, composition file relative to it)."""
    path = os.path.abspath(path)
    if os.path.isdir(path):
        if not os.path.exists(os.path.join(path, "index.html")):
            raise SystemExit("studio gfx: %s has no index.html" % path)
        return path, "index.html"
    if not os.path.exists(path):
        raise SystemExit("studio gfx: no such composition: %s" % path)
    return os.path.dirname(path), os.path.basename(path)


_REMOTE = re.compile(r"""(?:src|href)\s*=\s*["']\s*(https?:)?//|url\(\s*["']?\s*(https?:)?//|@import\s+["']?(https?:)?//""", re.I)


_GSAP = re.compile(r"https?://cdn\.jsdelivr\.net/npm/gsap@[^/\"']+/(?:dist/)?gsap(?:\.min)?\.js")


def localise(text, up=""):
    """Point a page's CDN GSAP at the local copy, and drop font links the page can do without."""
    text = _GSAP.sub(up + "gsap.min.js", text)
    return re.sub(r"<link[^>]+fonts\.(?:googleapis|gstatic)\.com[^>]*>\s*", "", text)


def _stage_hf(project, entry, online):
    """Copy studio fonts and a local GSAP next to the composition; refuse remote fetches offline."""
    with open(os.path.join(project, entry)) as f:
        src = f.read()
    made = []
    if "fonts/" in src:
        dst = os.path.join(project, "fonts")
        os.makedirs(dst, exist_ok=True)
        for name in os.listdir(os.path.join(HERE, "fonts")):
            if name in src or name.startswith("OFL"):
                t = os.path.join(dst, name)
                if not os.path.exists(t):
                    shutil.copy2(os.path.join(HERE, "fonts", name), t)
                    made.append(t)
    if "gsap.min.js" in src and not os.path.exists(os.path.join(project, "gsap.min.js")):
        g = os.path.join(HF_HOME, "node_modules", "gsap", "dist", "gsap.min.js")
        if os.path.exists(g):
            shutil.copy2(g, os.path.join(project, "gsap.min.js"))
            made.append(os.path.join(project, "gsap.min.js"))
    if not online:
        bad = [m.group(0) for m in _REMOTE.finditer(src)]
        if bad:
            raise SystemExit("studio gfx: the composition loads from the network (%s). Renders run offline so the "
                             "same file always gives the same frames: reference local files (gsap.min.js and fonts/ "
                             "are copied in for you), or pass --online." % bad[0].strip())
    return made


OVERRIDE_KEYS = {"at", "n", "text", "style", "move", "scale", "rotate", "hide", "note"}


def overrides_for(page):
    """Hand edits kept beside a page, in <page>.overrides.json, so rewriting the page doesn't lose them."""
    path = os.path.splitext(page)[0] + ".overrides.json"
    if not os.path.exists(path):
        return None, path
    with open(path) as f:
        rows = json.load(f)
    if not isinstance(rows, list) or len(rows) > 200:
        raise SystemExit("studio gfx: %s must be a list of up to 200 edits" % path)
    for r in rows:
        number = lambda v: type(v) in (int, float) and math.isfinite(v)
        if (not isinstance(r, dict) or set(r) - OVERRIDE_KEYS or not isinstance(r.get("at"), str) or not r["at"].strip()
                or not isinstance(r.get("text", ""), str) or type(r.get("n", 1)) is not int or r.get("n", 1) < 1
                or not isinstance(r.get("style", {}), dict)
                or not all(re.fullmatch(r"-?-?[a-zA-Z][a-zA-Z-]*", k) and type(v) in (str, int, float) and not re.search(r"url\(|[;{}<]", str(v), re.I)
                           for k, v in r.get("style", {}).items())
                or not (isinstance(r.get("move", [0, 0]), list) and len(r.get("move", [0, 0])) == 2 and all(map(number, r.get("move", [0, 0]))))
                or not number(r.get("scale", 1)) or not number(r.get("rotate", 0)) or type(r.get("hide", False)) is not bool):
            raise SystemExit("studio gfx: each edit in %s takes at (a CSS selector), and any of n, text, style, move [x, y] px, "
                             "scale, rotate, hide, note" % path)
    return rows, path


_APPLY = """<script>(function(){var rows=%s,missed=[],count=0,sheet=document.createElement("style");document.head.appendChild(sheet);
function rule(e,css){if(!css.length)return;var id="e"+(count++);e.setAttribute("data-studio-edit",(e.getAttribute("data-studio-edit")||"")+" "+id);
 sheet.textContent+='[data-studio-edit~="'+id+'"]{'+css.join(";")+"}"}
function go(){rows.forEach(function(r){
var e;try{e=document.querySelectorAll(r.at)[(r.n||1)-1]}catch(x){}
if(!e){missed.push(r.at);return}
if(r.text!==undefined){var t=[].find.call(e.childNodes,function(c){return c.nodeType===3&&c.data.trim()});
 if(!e.children.length)e.textContent=r.text;else if(t)t.data=r.text;else e.insertBefore(document.createTextNode(r.text),e.firstChild)}
var css=[],put=function(k,v){css.push(k+":"+v+" !important")};
Object.keys(r.style||{}).forEach(function(k){put(k.replace(/[A-Z]/g,function(c){return"-"+c.toLowerCase()}),r.style[k])});
if(r.hide)put("clip-path","inset(100%%)");
if(r.move){var c=getComputedStyle(e),m=function(k){return parseFloat(c[k])||0};if(c.display==="inline")put("display","inline-block");
 put("margin-left",m("marginLeft")+r.move[0]+"px");put("margin-right",m("marginRight")-r.move[0]+"px");
 put("margin-top",m("marginTop")+r.move[1]+"px");put("margin-bottom",m("marginBottom")-r.move[1]+"px")}
if(r.scale!==undefined)css.push("scale:"+r.scale);if(r.rotate!==undefined)css.push("rotate:"+r.rotate+"deg");
rule(e,css)});
if(missed.length)console.warn("studio overrides missed: "+missed.join(", "))}
go()})();</script>"""


def apply_overrides(text, rows):
    """The page with its edits applied before its own scripts measure or split anything."""
    script = _APPLY % json.dumps(rows, ensure_ascii=False).replace("</", "<\\/")
    at = re.search(r"<script(?![^>]*\bsrc=)[^>]*>", text[text.lower().find("<body"):] if "<body" in text.lower() else text, re.I)
    offset = (text.lower().find("<body") if "<body" in text.lower() else 0) + at.start() if at else text.lower().rfind("</body>")
    # Moves are margins (with matching negative ones, so nothing else shifts): GSAP folds a CSS translate into its
    # own transform and would count it twice. Scale and rotate are meant to be folded in, so they are not forced.
    return text[:offset] + script + "\n" + text[offset:] if offset >= 0 else text + script


def missing_targets(text, rows):
    """Selectors that name an id or class the page doesn't have (complex selectors are left to the browser)."""
    out = []
    for r in rows:
        m = re.fullmatch(r"([#.])([\w-]+)", r["at"].strip())
        if m and not re.search(r"\bid=[\"']%s[\"']" % re.escape(m.group(2)) if m.group(1) == "#" else
                               r"\bclass=[\"'][^\"']*(?<![\w-])%s(?![\w-])" % re.escape(m.group(2)), text):
            out.append(r["at"])
    return out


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


def run(tsx, out, edit=None, fps=None, size=None, frames=None, composition=None, codec="prores", online=False,
        engine=None, variables=None):
    engine = engine or engine_for(tsx)
    if engine == "lottie":
        # Played by a small HyperFrames page made for it, at the size and length asked for.
        from . import lottie
        if edit:
            from . import spec
            canvas = spec.load(edit)["canvas"]
            fps, size = fps or canvas["fps"], size or (canvas["width"], canvas["height"])
        with tempfile.TemporaryDirectory(prefix="studio-lottie-") as page:
            _, said, seconds = lottie.project(tsx, page, size, fps, frames)
            res = run(page, out, edit, fps, size, frames, codec=codec, engine="hyperframes")
        return dict(res, engine="lottie", natural_seconds=round(seconds, 3), warnings=said + res["warnings"])
    if engine == "raea":
        exe = find_raea()
        if not exe:
            raise SystemExit("studio gfx: raea isn't installed. Get the macOS tarball from "
                             "https://github.com/shinyobjectz/raea/releases, check its .sha256, and extract it to "
                             "~/.raea (or set STUDIO_RAEA to the raea binary).")
    elif engine == "hyperframes":
        exe = find_hyperframes()
        node = find_node()
        if not exe:
            raise SystemExit("studio gfx: HyperFrames isn't installed. Install the pinned CLI once:\n"
                             "  mkdir -p ~/.cutctl/hyperframes && cd ~/.cutctl/hyperframes && "
                             "npm install --save-exact --ignore-scripts hyperframes@0.10.15 gsap@3.15.0\n"
                             "(or set STUDIO_HYPERFRAMES to its dist/cli.js)")
        if not node:
            raise SystemExit("studio gfx: HyperFrames needs Node %d.%d or newer (nvm install 22, or set STUDIO_NODE)"
                             % HF_NODE_MIN)
        if codec != "prores":
            raise SystemExit("studio gfx: HyperFrames renders alpha as ProRes 4444 only")
    elif engine == "blender":
        exe = find_blender()
        if not exe:
            raise SystemExit("studio gfx: Blender isn't installed (blender.org, free), or set STUDIO_BLENDER to its program")
        if not os.path.isfile(tsx):
            raise SystemExit("studio gfx: no such scene: %s" % tsx)
        if codec != "prores":
            raise SystemExit("studio gfx: Blender renders are packed as ProRes 4444 only")
    else:
        raise SystemExit("studio gfx: unknown engine %r (hyperframes, raea or blender)" % engine)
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
    if engine == "hyperframes":
        project, entry = _hf_entry(tsx)
        if composition:
            entry = composition
        staged = _stage_hf(project, entry, online)
    elif engine == "blender":
        staged = []
    else:
        staged = _stage_fonts(tsx)
    out_dir = os.path.dirname(os.path.abspath(out))
    os.makedirs(out_dir, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".studio-gfx-", dir=out_dir) as tmp:
        if engine == "hyperframes":
            rows, where = overrides_for(os.path.join(project, entry))
            shown = entry
            if rows:
                with open(os.path.join(project, entry)) as f:
                    page = f.read()
                lost = missing_targets(page, rows)
                shown = "studio-edited-%d-%s" % (os.getpid(), os.path.basename(entry))
                with open(os.path.join(project, shown), "w") as f:
                    f.write(apply_overrides(page, rows))
            try:
                src, info, notes = _render_hf(node, exe, project, shown, tmp, fps, size, frames, variables)
            finally:
                if shown != entry:
                    os.remove(os.path.join(project, shown))
        elif engine == "blender":
            src, info, notes = _render_blender(exe, tsx, tmp, fps, size, frames)
        else:
            src, info, notes = _render(exe, tsx, tmp, fps, size, frames, composition, codec, online)
        v = info["video"]
        pix = v["pix_fmt"]
        st = _alpha_stats(src, info)
        if st is None:
            raise SystemExit("studio gfx: could not decode an alpha frame for verification")
        os.replace(src, out)
    warnings = []
    if engine == "hyperframes" and rows:
        notes = ["%d hand edits applied from %s" % (len(rows), os.path.basename(where))] + notes
        if lost:
            warnings.append("hand edits with nothing to act on: %s. The page was rewritten without them: rename the element back, "
                            "or update %s" % (", ".join(lost), os.path.basename(where)))
    if st["transparent_share"] < 0.05:
        warnings.append("the middle frame is %d%% opaque: a full-frame background will hide the footage; draw "
                        "nothing behind the graphics" % (100 * (1 - st["transparent_share"])))
    rel = out
    if edit:
        rel = os.path.relpath(os.path.abspath(out), os.path.dirname(os.path.abspath(edit)))
    layer = {"type": "video", "file": rel, "width": 1.0, "at": [0.5, 0.5], "in_s": 0, "loop": False}
    return {"file": out, "engine": engine, "size": [v["width"], v["height"]], "fps": v["fps"],
            "frames": v.get("frames"), "pix_fmt": pix, "alpha": st, "fonts_staged": staged,
            "engine_notes": notes[:10], "warnings": warnings, "layer": layer}


def _verify(src, size, fps, frames, codec, who):
    info = media.probe(src)
    v = info["video"]
    if not v or not _has_alpha(v):
        raise SystemExit("studio gfx: %s rendered no video with alpha (%s)" % (who, v["pix_fmt"] if v else "no video"))
    final = _conform(src, os.path.join(os.path.dirname(src), "conformed.mov"), v, size, fps, frames, codec)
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
    return final, info


def _render_hf(node, cli, project, entry, tmp, fps, size, frames, variables=None):
    src = os.path.join(tmp, "render.mov")
    cmd = [node, cli, "render", project, "--format", "mov", "-o", src, "--quiet", "--no-best-effort",
           "--workers", os.environ.get("STUDIO_HF_WORKERS", "2")]
    if entry != "index.html":
        cmd += ["--composition", entry]
    if variables:
        cmd += ["--variables", json.dumps(variables), "--strict-variables"]
    if fps:
        cmd += ["--fps", "%g" % fps]
    if frames and fps:
        # Render only what's asked for (plus a frame of slack); _conform trims to the exact count.
        cmd += ["--end", "%.4f" % ((frames + 1) / fps)]
    env = dict(os.environ, **HF_ENV)
    env["PATH"] = os.path.dirname(node) + os.pathsep + env.get("PATH", "")
    r = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=project)
    log = (r.stdout or "") + (r.stderr or "")
    notes = [ln.strip() for ln in log.splitlines()
             if ln.strip() and not ln.startswith("[static-dedup]") and "getting Chrome ready" not in ln
             and any(w in ln.lower() for w in ("warn", "error", "fail", "missing", "lint"))]
    if r.returncode != 0 or not os.path.exists(src):
        raise SystemExit("studio gfx: HyperFrames render failed:\n" + log[-3000:])
    final, info = _verify(src, size, fps, frames, "prores", "HyperFrames")
    return final, info, notes


def find_blender():
    for p in (os.environ.get("STUDIO_BLENDER"), shutil.which("blender"), "/Applications/Blender.app/Contents/MacOS/Blender"):
        if p and os.path.exists(p):
            return p
    return None


def _render_blender(exe, scene, tmp, fps, size, frames):
    """Render a scene to RGBA stills with a transparent film, then pack them."""
    out = os.path.join(tmp, "frames")
    os.makedirs(out)
    job = {"scene": os.path.abspath(scene), "out": os.path.join(out, "f"), "fps": fps, "size": size, "frames": frames}
    cmd = [exe, "--background", "--factory-startup", "--offline-mode", "--python-exit-code", "7",
           "--python", os.path.join(HERE, "tools", "blender_overlay.py"), "--", json.dumps(job)]
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=os.path.dirname(os.path.abspath(scene)))
    made = sorted(n for n in os.listdir(out) if n.endswith(".png"))
    if r.returncode or not made:
        raise SystemExit("studio gfx: Blender render failed:\n" + (r.stdout + r.stderr)[-3000:])
    rate = next((float(line.split()[1]) for line in r.stdout.splitlines() if line.startswith("STUDIO_FPS ")), fps or 24)
    src = os.path.join(tmp, "render.mov")
    first = int(re.search(r"(\d+)\.png$", made[0]).group(1))
    p = subprocess.run(["ffmpeg", "-v", "error", "-y", "-framerate", "%g" % rate, "-start_number", str(first), "-i", os.path.join(out, "f%04d.png"),
                        "-c:v", "prores_ks", "-profile:v", "4", "-pix_fmt", "yuva444p10le", "-color_primaries", "bt709", "-color_trc", "bt709",
                        "-colorspace", "bt709", src], capture_output=True, text=True)
    if p.returncode:
        raise SystemExit("studio gfx: could not pack the Blender frames:\n" + p.stderr[-1500:])
    final, info = _verify(src, size, fps, frames, "prores", "Blender")
    return final, info, []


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
    final, info = _verify(src, size, fps, frames, codec, "raea")
    return final, info, notes
