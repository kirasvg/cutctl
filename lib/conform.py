"""Make source footage right before any effect sees it: HDR to SDR, and small repairs.

HDR happens by itself. A phone's HLG clip (or PQ) is read at its own bit depth and taken through a
3D table to SDR, everywhere studio decodes footage. SDR files get no extra filter, so their pixels
don't change. The tables are OpenFilm's (MIT, vendor/openfilm/).

Repairs are asked for per shot (or panel):

  "repair": {"deinterlace": true, "crop_bars": "auto", "straighten": -1.5,
             "denoise": 0.5, "deflicker": true, "lens": -0.15}
"""
import functools
import json
import math
import os
import re
import subprocess

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TABLES = {"hlg": "hdr-hlg-sdr.cube", "pq": "hdr-pq-sdr.cube"}
TRANSFERS = {"arib-std-b67": "hlg", "smpte2084": "pq"}
KEYS = {"deinterlace", "crop_bars", "straighten", "denoise", "deflicker", "lens"}
MAX_ANGLE = 15
VIDEO = (".mov", ".mp4", ".m4v", ".mkv", ".webm", ".avi", ".mts", ".m2ts", ".ts", ".mxf", ".hevc", ".mpg", ".mpeg", ".3gp")


class Unsupported(ValueError):
    pass


def _stamp(path):
    s = os.stat(path)
    return s.st_mtime_ns, s.st_size


@functools.lru_cache(maxsize=256)
def _facts(path, stamp):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams", "-of", "json", path],
                       capture_output=True, text=True, timeout=60)
    try:
        s = json.loads(r.stdout)["streams"][0]
    except (ValueError, KeyError, IndexError):
        return {"hdr": None, "field_order": None, "width": 0, "height": 0}
    rotation, dolby = 0, None
    for side in s.get("side_data_list", []):
        rotation = int(round(float(side.get("rotation", rotation))))
        if "dv_profile" in side:
            dolby = side["dv_profile"], side.get("dv_bl_signal_compatibility_id")
    w, h = s.get("width", 0), s.get("height", 0)
    if abs(rotation) % 180 == 90:
        w, h = h, w
    return {"hdr": TRANSFERS.get(s.get("color_transfer")), "dolby": dolby, "field_order": s.get("field_order"),
            "width": w, "height": h, "rotation": rotation}


def facts(path):
    """HDR kind ('hlg', 'pq' or None), scan type and displayed size of a video file."""
    path = os.path.abspath(path)
    if "%" in path or not path.lower().endswith(VIDEO) or not os.path.isfile(path):
        return {"hdr": None, "field_order": None, "width": 0, "height": 0}
    return _facts(path, _stamp(path))


def interlaced(path):
    return facts(path).get("field_order") in ("tt", "bb", "tb", "bt")


def escape(path):
    """A path inside an ffmpeg filter argument (option level, then graph level)."""
    path = re.sub(r"([\\':])", r"\\\1", path)
    return re.sub(r"([\\'\[\],;])", r"\\\1", path)


def hdr_filters(path):
    """Filters that turn an HDR file into SDR; none for an SDR file."""
    f = facts(path)
    if f.get("dolby") and f["dolby"][0] == 5:
        raise Unsupported("%s is Dolby Vision profile 5, which has no HLG or PQ base picture to convert. Export it "
                          "from Photos or the camera app as HDR10, HLG or SDR first" % os.path.basename(path))
    if not f["hdr"]:
        return []
    return ["scale=" + _READ, "format=gbrp16le"] + _table(f["hdr"])


_READ = "in_color_matrix=bt2020:in_range=auto:out_range=full"


def _table(kind):
    return ["lut3d=file=%s:interp=tetrahedral" % escape(os.path.join(HERE, "vendor", "openfilm", TABLES[kind])),
            "setparams=color_primaries=bt709:color_trc=bt709:colorspace=gbr:range=full"]


def resize(path, scale, *after):
    """A scale filter (then `after`, such as a crop) for this source, with HDR taken to SDR on the way. The
    table runs on the resized picture: the same result, and at 4K many times less work."""
    if not hdr_filters(path):
        return [scale, *after]
    return [scale + ":" + _READ, "format=gbrp16le", *after] + _table(facts(path)["hdr"])


def validate(repair, where, err):
    if not isinstance(repair, dict) or not repair or set(repair) - KEYS:
        err("%s: repair takes %s" % (where, ", ".join(sorted(KEYS))))
        return
    if "deinterlace" in repair and type(repair["deinterlace"]) is not bool:
        err("%s: repair deinterlace must be true or false" % where)
    if "deflicker" in repair and type(repair["deflicker"]) is not bool:
        err("%s: repair deflicker must be true or false" % where)
    if "denoise" in repair and (type(repair["denoise"]) not in (int, float) or not 0 < repair["denoise"] <= 1):
        err("%s: repair denoise is a number above 0, up to 1 (0.3 light, 0.6 strong)" % where)
    if "lens" in repair and (type(repair["lens"]) not in (int, float) or not 0 < abs(repair["lens"]) <= .5):
        err("%s: repair lens straightens lines that bow: negative for lines bowing out (wide lenses, action cameras), "
            "positive for lines bowing in, within +/-0.5" % where)
    bars = repair.get("crop_bars", "auto")
    if bars != "auto" and not (isinstance(bars, list) and len(bars) == 4
                               and all(type(v) in (int, float) and math.isfinite(v) and 0 <= v <= 1 for v in bars)
                               and bars[2] > .1 and bars[3] > .1 and bars[0] + bars[2] <= 1.0001
                               and bars[1] + bars[3] <= 1.0001):
        err("%s: repair crop_bars must be \"auto\" or [x, y, width, height] of the picture to keep, "
            "as fractions of the source" % where)
    angle = repair.get("straighten", 0)
    if type(angle) not in (int, float) or not math.isfinite(angle) or abs(angle) > MAX_ANGLE:
        err("%s: repair straighten is degrees clockwise, within +/-%d" % (where, MAX_ANGLE))


@functools.lru_cache(maxsize=128)
def _bars(path, stamp, duration):
    """The picture inside black bars, as fractions, or None. A dark scene must not read as bars, so the box
    is the largest seen at eight points of the clip."""
    f = facts(path)
    W, H = f["width"], f["height"]
    if not W or not H:
        return None
    boxes = []
    for k in range(8):
        r = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-ss", "%.3f" % (duration * (k + .5) / 8), "-i", path,
                            "-an", "-sn", "-frames:v", "3", "-vf", "cropdetect=limit=24:round=2:reset=1:skip=0",
                            "-f", "null", "-"], capture_output=True, text=True, timeout=120)
        for w, h, x, y in re.findall(r"crop=(-?\d+):(-?\d+):(-?\d+):(-?\d+)", r.stderr)[-1:]:
            w, h, x, y = int(w), int(h), int(x), int(y)
            if w > W * .2 and h > H * .2:
                boxes.append((x, y, x + w, y + h))
    if not boxes:
        return None
    x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    x1, y1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
    if x0 + (W - x1) < W * .015 and y0 + (H - y1) < H * .015:
        return None
    return x0 / W, y0 / H, (x1 - x0) / W, (y1 - y0) / H


def bars(path):
    """[x, y, width, height] of the picture inside black bars, as fractions; None when there are none."""
    from . import media
    path = os.path.abspath(path)
    return _bars(path, _stamp(path), media.probe(path)["duration"])


def straighten_zoom(w, h, degrees):
    """How much a w x h picture must grow so no empty corner shows after turning it."""
    a = abs(math.radians(degrees))
    return max(math.cos(a) + h / w * math.sin(a), math.cos(a) + w / h * math.sin(a))


def filters(path, repair=None):
    """Repairs to run on a source before it is scaled to the canvas (see resize for its colour)."""
    vf = []
    repair = repair or {}
    if repair.get("deinterlace"):
        vf.append("bwdif=mode=send_frame:parity=auto:deint=all")
    if "crop_bars" in repair:
        box = bars(path) if repair["crop_bars"] == "auto" else repair["crop_bars"]
        if box:
            vf.append("crop=w=iw*%.6f:h=ih*%.6f:x=iw*%.6f:y=ih*%.6f" % (box[2], box[3], box[0], box[1]))
    if repair.get("lens"):
        k, keep = float(repair["lens"]), 1.
        vf.append("lenscorrection=k1=%.6f:k2=0:i=bilinear" % k)
        if k > 0:
            # Pulling the edges in leaves empty corners: keep the largest box that is all picture.
            while keep * (1 + k * keep * keep) > 1:
                keep -= .002
            vf.append("crop=w=iw*%.4f:h=ih*%.4f" % (keep - .006, keep - .006))
    angle = float(repair.get("straighten", 0))
    if angle:
        # Turn, then keep the largest centred box of the same shape with no empty corner.
        a = abs(math.radians(angle))
        z = "max(%.8f+ih/iw*%.8f\\,%.8f+iw/ih*%.8f)" % (math.cos(a), math.sin(a), math.cos(a), math.sin(a))
        vf += ["rotate=%.8f:ow=iw:oh=ih:c=black:bilinear=1" % math.radians(angle),
               "crop=w=iw/%s:h=ih/%s" % (z, z)]
    return vf


def finish(repair):
    """Repairs that run on the resized picture: the same result for the viewer, and far less work at 4K."""
    repair, vf = repair or {}, []
    if repair.get("deflicker"):
        # Evens out brightness that jumps from frame to frame (lamps, time-lapse). Slow changes stay.
        vf.append("deflicker=size=5:mode=pm")
    if repair.get("denoise"):
        vf.append("nlmeans=s=%.3f:p=5:r=9" % (1 + 6 * float(repair["denoise"])))
    return vf


def notes(path):
    """What `perceive` should say about a clip's condition."""
    out = []
    f = facts(path)
    if f["hdr"]:
        try:
            hdr_filters(path)
            out.append("HDR footage (%s): converted to SDR automatically when it is decoded." % f["hdr"].upper())
        except Unsupported as exc:
            out.append(str(exc) + ".")
    if interlaced(path):
        out.append('Interlaced footage: add "repair": {"deinterlace": true} to shots that use it.')
    box = bars(path)
    if box:
        out.append('Black bars around the picture (it fills %d%% x %d%% of the frame): add "repair": '
                   '{"crop_bars": "auto"} to shots that use it.' % (round(box[2] * 100), round(box[3] * 100)))
    return out
