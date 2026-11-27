"""Create song maps and splice music on edit bar boundaries."""
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile

import numpy as np

from . import audio, gfx, media


def analyze(path, bpm=None, anchor=None, beats_per_bar=4, native=True):
    supplied_anchor = anchor is not None
    reference, note = None, None
    exe = gfx.find_raea() if native else None
    if exe:
        with tempfile.TemporaryDirectory(prefix="studio-song-") as tmp:
            out = os.path.join(tmp, "song.json")
            result = subprocess.run([exe, "song", os.path.abspath(path), "--srt", "none", "-o", out],
                                    capture_output=True, text=True, env=dict(os.environ, RAEA_OFFLINE="1"))
            if result.returncode == 0 and os.path.isfile(out):
                reference = json.loads(Path(out).read_text())
            else:
                note = (result.stderr or result.stdout).strip().splitlines()[:1]
    sr = 22050
    x = media.audio(path, sr)
    if len(x) < sr // 2:
        raise ValueError("song analysis needs at least half a second of audio")
    length = len(x) / sr

    def native_times(key):
        raw = reference.get(key) if isinstance(reference, dict) else None
        if not isinstance(raw, list):
            return []
        times = [item.get("t", item.get("time_s")) if isinstance(item, dict) else item for item in raw]
        if (not all(type(t) in (int, float) and 0 <= t < length for t in times)
                or any(a >= b for a, b in zip(times, times[1:]))):
            return []
        return times

    native_beats, native_bars = native_times("beats"), native_times("downbeats")
    env, _ = audio.onset_env(x, sr)
    grid = audio.tempo(env, sr, bpm)
    if bpm is None and len(native_beats) > 1:
        bpm = float(60 / np.median(np.diff(native_beats)))
    if bpm is None and grid:
        bpm = grid["bpm"]
    if bpm is None:
        raise ValueError("no stable beat detected; supply --bpm and a measured --anchor")
    if anchor is None:
        anchor = (native_bars or native_beats or [grid["first_beat_s"] if grid else 0])[0]
    beats = native_beats if native_beats and not supplied_anchor else np.arange(anchor, length, 60 / bpm)
    if native_bars and not supplied_anchor:
        down, downbeat_source = native_bars, "raea"
    else:
        down, downbeat_source = beats[::beats_per_bar], "grid"
    if not len(down):
        raise ValueError("downbeat anchor is outside the track")
    levels = []
    for a, b in zip(down, [*down[1:], length]):
        bar = x[round(a * sr):round(b * sr)]
        levels.append(float(np.sqrt(np.mean(bar ** 2))) if len(bar) else 0)
    ref = max(max(levels, default=0), 1e-8)
    events, sections = [], []
    for k, level in enumerate(levels):
        energy = level / ref
        kind = "quiet" if energy < 0.28 else "high" if energy > 0.7 else "mid"
        if not sections or sections[-1]["energy"] != kind:
            sections.append({"start_bar": k, "energy": kind})
        if k and level - levels[k - 1] > 0.22 * ref:
            events.append({"type": "drop", "bar": k})
        if k > 1 and levels[k - 2] < levels[k - 1] < level and level - levels[k - 2] > 0.22 * ref:
            events.append({"type": "build", "bar": k - 2, "end_bar": k})
    return {"schema": "studio.song/1", "file": os.path.abspath(path), "engine": "raea" if reference else "local",
            "duration_s": round(length, 6), "downbeat_source": downbeat_source, "bpm": bpm,
            "first_downbeat_s": round(float(down[0]), 6), "beats_per_bar": beats_per_bar,
            "beats": [round(t, 6) for t in beats], "bars": [round(t, 6) for t in down],
            "sections": sections, "events": events, "raea": reference, "raea_note": note}


def _read_bars(config):
    if not config.get("map"):
        return None
    bars = json.loads(Path(config["map"]).read_text())["bars"]
    if not isinstance(bars, list) or not bars or any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in bars):
        raise ValueError("song map must contain a list of downbeat times")
    if any(a >= b for a, b in zip(bars, bars[1:])):
        raise ValueError("song map downbeats must increase")
    return bars


def splice_plan(config, fps, bpm, duration):
    if type(bpm) not in (int, float) or not math.isfinite(bpm) or bpm <= 0:
        raise ValueError("music edit needs a positive top-level bpm")
    allowed = {"map", "source_bpm", "source_anchor_s", "beats_per_bar", "splices", "crossfade_s",
               "silence", "ending_hit"}
    if set(config) - allowed:
        raise ValueError("music edit keys: " + ", ".join(sorted(allowed)))
    beats = config.get("beats_per_bar", 4)
    anchor = config.get("source_anchor_s", 0)
    source_bpm = config.get("source_bpm", bpm)
    fade = config.get("crossfade_s", 0.012)
    if (type(beats) is not int or beats < 1
            or any(type(v) not in (int, float) or not math.isfinite(v) for v in (anchor, source_bpm, fade))
            or anchor < 0 or source_bpm <= 0 or not 0 <= fade <= 0.25):
        raise ValueError("invalid music grid or crossfade")
    source_bars = _read_bars(config)
    src_period, edit_period = beats * 60 / source_bpm, beats * 60 / bpm

    def source_bar(i):
        return source_bars[i] if source_bars is not None else anchor + i * src_period

    cuts = []
    for part in config.get("splices", []):
        if not isinstance(part, dict) or set(part) - {"at_bar", "in_bar", "out_bar"}:
            raise ValueError("each splice takes at_bar, in_bar and optional out_bar")
        at, a, b = part.get("at_bar"), part.get("in_bar"), part.get("out_bar")
        if (type(at) is not int or at < 0 or type(a) is not int or a < 0 or
                (b is not None and (type(b) is not int or b <= a))):
            raise ValueError("bar positions must be nonnegative integers and out_bar must follow in_bar")
        begin = source_bar(a)
        stop = min(duration, source_bar(b)) if b is not None else duration
        t = round(at * edit_period * fps) / fps
        if stop <= begin:
            raise ValueError("splice starts after the source ends")
        if cuts and (t <= cuts[-1][0] or cuts[-1][0] + cuts[-1][2] - cuts[-1][1] - t > 0.51 / fps):
            raise ValueError("place music splices in timeline order with no overlap")
        cuts.append((t, begin, stop))
    if not cuts:
        raise ValueError("music edit needs at least one splice")
    for span in config.get("silence", []):
        if not isinstance(span, list) or len(span) != 2 or any(type(i) is not int for i in span) or not 0 <= span[0] < span[1]:
            raise ValueError("music silence requires [first_frame, end_frame] ranges")
    return cuts


def splice(source, output, config, fps, bpm, sr):
    cuts = splice_plan(config, fps, bpm, len(source) / sr)
    fade = round(config.get("crossfade_s", 0.012) * sr) // 2
    for idx, (at, begin, stop) in enumerate(cuts):
        dest, a, b = [round(t * sr) for t in (at, begin, stop)]
        n = b - a
        end_dest = min(len(output), dest + n)
        if idx + 1 < len(cuts):
            end_dest = min(end_dest, round(cuts[idx + 1][0] * sr))
        left = min(fade, dest, a)
        head = dest - left
        right = min(fade, len(source) - b, max(0, len(output) - end_dest))
        if end_dest <= dest:
            continue
        chunk = source[a - left:a + end_dest - head + right - left].copy()
        if left:
            cross = min(left + fade, len(chunk))
            weight = np.linspace(0, 1, cross, endpoint=True, dtype=np.float32)[:, None]
            output[head:head + cross] = output[head:head + cross] * (1 - weight) + chunk[:cross] * weight
        else:
            cross = min(fade, len(chunk))
            if cross:
                output[head:head + cross] += chunk[:cross] * np.linspace(0, 1, cross, dtype=np.float32)[:, None]
        next_at = round(cuts[idx + 1][0] * sr) if idx + 1 < len(cuts) else len(output)
        if end_dest < next_at and fade:
            tail = min(fade * 2, len(chunk) - cross)
            if tail:
                chunk[-tail:] *= np.linspace(1, 0, tail, dtype=np.float32)[:, None]
        output[head + cross:head + len(chunk)] = chunk[cross:]
    for a, b in config.get("silence", []):
        start, end = (min(len(output), round(t * sr / fps)) for t in (a, b))
        output[start:end] = 0
        n = min(fade, start)
        if n:
            output[start - n:start] *= np.linspace(1, 0, n, dtype=np.float32)[:, None]
        n = min(fade, len(output) - end)
        if n:
            output[end:end + n] *= np.linspace(0, 1, n, dtype=np.float32)[:, None]
