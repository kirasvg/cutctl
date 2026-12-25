"""Fit a song to an edit: keep its real ending, shorten or loop it on the beat, and make the join hard to hear.

The song always plays to its own last note as the video ends. Between the start and that ending, whole beats are
skipped (or repeated) where the music before and after the join sounds alike. `drop_at` puts the song's biggest
lift on a chosen moment instead of starting at the top.

The result is a `music.pieces` list: [{"at_s", "in_s", "out_s"}], played end to end with a short crossfade.
"""
import math

import numpy as np

from . import media, song

SR = 22050
FADE = .03          # seconds of crossfade at a join
MAX_PIECES = 64


def _features(x, beats):
    """What each beat sounds like: pitch content, loudness and brightness."""
    rows = []
    for a, b in zip(beats, beats[1:]):
        y = x[int(a * SR):int(b * SR)]
        n = 8192
        y = np.pad(y, (0, max(0, n - len(y))))[:max(n, len(y))]
        f = np.fft.rfftfreq(len(y), 1 / SR)
        m = np.abs(np.fft.rfft(y * np.hanning(len(y)))) ** 2
        band = (f > 55) & (f < 2000)
        pc = np.bincount((np.round(12 * np.log2(f[band] / 440) + 9) % 12).astype(int), weights=m[band], minlength=12)
        pc = pc / (np.linalg.norm(pc) + 1e-9)
        split = [m[(f >= lo) & (f < hi)].sum() for lo, hi in ((20, 150), (150, 600), (600, 2500), (2500, 10000))]
        rows.append(np.r_[pc, .5 * np.log10(np.array(split) + 1e-6)])
    return np.array(rows)


def _costs(rows, context=4):
    """cost[a, b]: how different the song is around beat b compared with around beat a."""
    n = len(rows)
    d = np.sqrt(((rows[:, None, :] - rows[None, :, :]) ** 2).sum(2))
    out = np.zeros((n, n))
    weight = np.zeros((n, n))
    for k in range(-context, context):
        w = 1. if k < 0 else 1.4       # what comes after the join matters most
        i = np.arange(max(0, -k), min(n, n - k))
        out[np.ix_(i, i)] += w * d[np.ix_(i + k, i + k)]
        weight[np.ix_(i, i)] += w
    return out / np.maximum(weight, 1e-9)


def _end(x):
    """Where the last sound has died away."""
    hop = SR // 50
    k = len(x) // hop
    db = 20 * np.log10(np.sqrt((x[:k * hop].reshape(k, hop) ** 2).mean(1)) + 1e-9)
    loud = np.nonzero(db > max(-55, db.max() - 48))[0]
    return (loud[-1] + 1) * hop / SR if len(loud) else len(x) / SR


def lift(report, x, earliest=0.):
    """The start of the bar where the song opens up the most, no earlier than `earliest` seconds."""
    bars = [b for b in report["bars"]] + [report["duration_s"]]
    level = [float(np.sqrt(np.mean(x[int(a * SR):int(b * SR)] ** 2) + 1e-12)) for a, b in zip(bars, bars[1:])]
    best = max([k for k in range(1, len(level) - 1) if bars[k] >= earliest - 1e-6], key=lambda k: np.mean(level[k:k + 2]) - np.mean(level[max(0, k - 2):k]), default=None)
    return None if best is None else bars[best]


def plan(path, seconds, drop_at=None, bpm=None, anchor=None, native=True):
    if not 2 <= seconds <= 1800:
        raise ValueError("fit-music: the edit must last 2 s to 30 minutes")
    x = media.audio(path, SR)
    if len(x) < 4 * SR:
        raise ValueError("fit-music: the song is shorter than 4 s")
    report = song.analyze(path, bpm=bpm, anchor=anchor, native=native)
    end = _end(x)
    beats = np.array([b for b in report["beats"] if b < end - .05])
    if len(beats) < 12:
        raise ValueError("fit-music: too few beats found; give --bpm and --anchor")
    period = float(np.median(np.diff(beats)))
    bar_beats = {int(np.argmin(np.abs(beats - b))) for b in report["bars"]}
    phase = (np.arange(n := len(beats)) - min(bar_beats)) % report["beats_per_bar"]
    costs = _costs(_features(x, np.r_[beats, end]))
    # A join must stay on the same beat of the bar, or the rhythm trips.
    costs = np.where(phase[:, None] == phase[None, :], costs, np.inf)
    typical = float(np.median(costs[np.isfinite(costs)]))
    warnings = []
    drop = None
    if drop_at is not None:
        drop = lift(report, x, drop_at)
        if drop is None:
            raise ValueError("fit-music: the song has no lift after %.1f s; ask for an earlier moment" % drop_at)
        if not 0 <= drop_at < seconds - 1:
            raise ValueError("fit-music: --drop-at must be inside the edit")
    best = None

    def consider(score, start, joins):
        nonlocal best
        if best is None or score < best[0]:
            best = (score, start, joins)
    if drop is None:
        whole = end - seconds
        if whole >= -.02:           # simply start later
            consider(.35 * min(1, whole / period / 8) if whole > .02 else 0, max(0., whole), [])
        for a in range(4, n - 4):
            for b in range(4, n - 4):
                if a == b or not np.isfinite(costs[a, b]):
                    continue
                step = beats[a] - beats[b]            # > 0 repeats, < 0 skips
                if abs(step) < 4 * period:
                    continue
                times = 1 if step < 0 else range(max(1, math.ceil((seconds - end) / step - 1e-9)), math.ceil((seconds - end) / step - 1e-9) + 2)
                for k in ([1] if step < 0 else times):
                    start = end + k * step - seconds
                    if start < -.02 or start > min(beats[a], beats[b]) - 2 * period or k > MAX_PIECES - 2:
                        continue
                    late = start / period
                    score = costs[a, b] / typical * (1 + .25 * (k - 1)) + .06 * min(late, 16) + (.05 if step > 0 and k > 4 else 0)
                    consider(score, max(0., start), [(a, b)] * k)
    else:
        start = drop - drop_at
        need = end - start - seconds
        if abs(need) <= .25:
            consider(0, start, [])
        first = int(np.searchsorted(beats, drop + 2 * period))
        for a in range(first, n - 3):
            for b in range(4, n - 3):
                if a == b or not np.isfinite(costs[a, b]):
                    continue
                step = beats[a] - beats[b]
                for k in range(1, 1 + (1 if step < 0 else 12)):
                    left = need + k * step              # leftover: how long after the video ends the song would still play
                    if step < 0 and b <= a or step > 0 and beats[b] < start:
                        continue
                    if -.3 <= left <= .02:              # it may finish just before the picture, never after
                        consider(costs[a, b] / typical * (1 + .25 * (k - 1)) + abs(left), start, [(a, b)] * k)
                    elif 0 < left < 2.5 * period * report["beats_per_bar"]:     # else the ending is cut short by a fade
                        consider(1.5 + costs[a, b] / typical * (1 + .25 * (k - 1)) + .1 * left, start, [(a, b)] * k)
        if .02 < need:
            consider(1.5 + .1 * min(need, 20), start, [])
    if best is None:
        raise ValueError("fit-music: no clean way to make this song last %.1f s; try another length, song or drop" % seconds)
    score, start, joins = best
    pieces, at, here = [], 0., start
    for a, b in joins:
        out = float(beats[a])
        pieces.append((at, here, out))
        at += out - here
        here = float(beats[b])
    faded = drop is not None and at + end - here > seconds + .02
    pieces.append((at, here, here + seconds - at if faded else end))
    if faded:
        warnings.append("with the lift on that moment the song's own ending can't also land on time, so it fades out; "
                        "move the lift a little, or change the length, to get the real ending")
    worst = max([costs[a, b] / typical for a, b in joins], default=0)
    if worst > .6:
        warnings.append("the best join still changes the music noticeably: listen at " + ", ".join("%.1f s" % p[0] for p in pieces[1:]))
    if len(joins) > 6:
        warnings.append("the same part repeats %d times; a longer song would be less repetitive" % len(joins))
    block = {"file": path, "pieces": [{"at_s": round(float(p), 4), "in_s": round(float(a), 4), "out_s": round(float(b), 4)}
                                      for p, a, b in pieces]}
    if faded:
        block["pieces"][-1]["fade_out_s"] = .8
    return {"schema": "studio.fit-music/1", "seconds": seconds, "song_s": round(float(end), 3), "bpm": round(60 / period, 2),
            "joins": [{"at_s": round(p[0], 2), "difference": round(float(costs[a, b] / typical), 2)} for p, (a, b) in zip(pieces[1:], joins)],
            "drop": None if drop is None else {"song_s": round(float(drop), 3), "edit_s": round(float(drop_at), 3)},
            "ends_at_s": round(float(pieces[-1][0] + pieces[-1][2] - pieces[-1][1]), 3), "real_ending": not faded, "music": block, "warnings": warnings,
            "scope": "Joins were chosen by measured likeness (1.0 is a typical random join). Listen to each one."}


def validate(pieces, duration):
    if not isinstance(pieces, list) or not 1 <= len(pieces) <= MAX_PIECES:
        raise ValueError("pieces needs 1 to %d entries" % MAX_PIECES)
    at = None
    for p in pieces:
        if not isinstance(p, dict) or set(p) - {"fade_out_s"} != {"at_s", "in_s", "out_s"} or any(
                type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in p.values()):
            raise ValueError("each piece takes at_s, in_s and out_s in seconds (and fade_out_s)")
        if p["out_s"] - p["in_s"] < 2 * FADE or p["out_s"] > duration + .05:
            raise ValueError("a piece must be longer than %.2f s and end inside the song (%.2f s)" % (2 * FADE, duration))
        if at is not None and abs(p["at_s"] - at) > .02:
            raise ValueError("pieces must follow each other without a gap or overlap")
        at = p["at_s"] + p["out_s"] - p["in_s"]


def render(source, bus, pieces, sr):
    """Lay the pieces into a stereo bus with equal-power crossfades centred on each join."""
    half = int(FADE * sr / 2)
    for k, p in enumerate(pieces):
        a, b, at = (int(round(p[key] * sr)) for key in ("in_s", "out_s", "at_s"))
        before = half if k and a >= half and at >= half else 0
        after = half if k + 1 < len(pieces) else 0
        seg = source[a - before:min(len(source), b + after)].copy()
        if before:
            ramp = np.sin(np.linspace(0, np.pi / 2, min(2 * half, len(seg)), dtype=np.float32))[:, None]
            seg[:len(ramp)] *= ramp
        elif a:                                  # starting mid-song: a very short fade, so it doesn't click
            n = min(int(.02 * sr), len(seg))
            seg[:n] *= np.linspace(0, 1, n, dtype=np.float32)[:, None]
        if after:
            ramp = np.cos(np.linspace(0, np.pi / 2, min(2 * half, len(seg)), dtype=np.float32))[:, None]
            seg[-len(ramp):] *= ramp
        if p.get("fade_out_s"):
            n = min(int(p["fade_out_s"] * sr), len(seg))
            seg[len(seg) - n:] *= np.linspace(1, 0, n, dtype=np.float32)[:, None] ** 1.5
        i = at - before
        m = min(len(seg), len(bus) - i)
        if m > 0:
            bus[i:i + m] += seg[:m]
