"""Browse and audition the sound library: `studio sounds [query] [--audition out.wav]`.

The audition writes every chosen sound back to back with a gap, an index of where each one
starts, and a sheet of labelled spectrograms (time across, 20 Hz-20 kHz up on a log scale),
so an agent can see what it can't hear and a person can listen through the set in one go.
"""
import json
import os

import numpy as np
from PIL import Image, ImageDraw

from . import samples, sound

GAP_S = 0.6


def listing(query=None):
    q = (query or "").lower()
    synth = {}
    for name in sorted(sound.SFX):
        info = sound.SFX_INFO.get(name, {})
        if q and q not in name and q not in info.get("group", "") and q not in info.get("about", "").lower():
            continue
        synth.setdefault(info.get("group", "other"), []).append(
            dict(name=name, about=info.get("about"), dur_s=info.get("dur_s"), lands=_lands(info.get("peak", 0))))
    return {"synth": synth, "packs": samples.listing(query), "library_roots": samples.roots()}


def _lands(peak):
    return "start" if not peak else "end" if peak >= 1 else "%d%% in" % round(100 * peak)


def _spectrogram(x, w=300, h=120):
    x = np.asarray(x, np.float64)
    if x.ndim == 2:
        x = x.mean(1)
    size, hop = 2048, max(64, len(x) // w)
    pad = np.pad(x, (size // 2, size))
    cols = []
    win = np.hanning(size)
    freqs = np.fft.rfftfreq(size, 1.0 / sound.SR)
    edges = np.geomspace(20, 20000, h + 1)
    idx = np.clip(np.searchsorted(freqs, edges), 1, len(freqs) - 1)
    for s in range(0, len(x), hop):
        mag = np.abs(np.fft.rfft(pad[s:s + size] * win))
        band = np.array([mag[a:max(a + 1, b)].max() for a, b in zip(idx[:-1], idx[1:])])
        cols.append(20 * np.log10(band + 1e-9))
    img = np.array(cols).T[::-1]
    img = np.clip((img - (img.max() - 80)) / 80, 0, 1)
    rgb = np.stack([img ** 0.6, img ** 1.4, 0.35 * img + 0.15 * (1 - img)], -1)
    return Image.fromarray((rgb * 255).astype(np.uint8)).resize((w, h))


def audition(names, out, seed=1, tune=None):
    """Render sounds (synth names or pack/sample names) back to back. Returns the index."""
    from . import music
    root_hz = None
    if tune:
        r_, _ = music.parse_key(tune)
        root_hz = music.hz(24 + r_)
    parts, index, at = [], [], 0.0
    for k, name in enumerate(names):
        e = {"sample": name} if "/" in name else {"type": name, "tune": bool(tune)}
        snd, frac, _ = sound.cue_sound(e, seed + k, root_hz)
        st = snd if snd.ndim == 2 else np.stack([snd, snd], 1)
        parts.append((name, st))
        index.append({"name": name, "start_s": round(at, 3), "dur_s": round(len(st) / sound.SR, 3),
                      "lands_at_s": round(at + frac * len(st) / sound.SR, 3)})
        at += len(st) / sound.SR + GAP_S
    total = np.zeros((int(at * sound.SR) + 1, 2), np.float32)
    for (name, st), row in zip(parts, index):
        a = int(row["start_s"] * sound.SR)
        total[a:a + len(st)] += st
    peak = float(np.abs(total).max())
    if peak > 0:
        total *= 0.89 / peak
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    sound.write_wav(out, total)
    tiles = []
    for (name, st), row in zip(parts, index):
        im = _spectrogram(st)
        d = ImageDraw.Draw(im)
        d.rectangle([0, 0, im.width, 14], fill=(0, 0, 0))
        d.text((3, 1), "%s  @%.1fs  %.2fs" % (name, row["start_s"], row["dur_s"]), fill=(255, 255, 255))
        tiles.append(im)
    cols = 4
    rows = (len(tiles) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * 304, rows * 124), (20, 20, 20))
    for i, im in enumerate(tiles):
        sheet.paste(im, ((i % cols) * 304 + 2, (i // cols) * 124 + 2))
    base = os.path.splitext(out)[0]
    sheet.save(base + ".spectra.jpg", quality=90)
    with open(base + ".json", "w") as f:
        json.dump(index, f, indent=1)
    return {"wav": out, "sheet": base + ".spectra.jpg", "index": base + ".json", "sounds": len(index),
            "seconds": round(at, 1)}
