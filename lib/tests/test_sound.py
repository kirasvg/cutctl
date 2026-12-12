"""Sound library, cue treatments, sample packs and mix checks, against known answers."""
import json
import os
import wave
from unittest import mock

import numpy as np

from .. import mixcheck, samples, sfxlib, sound, spec

SR = sound.SR


def _edit(sfx, frames=100, extra=None):
    E = {"canvas": {"width": 64, "height": 64, "fps": 25}, "seed": 3,
         "shots": [{"name": "a", "frames": frames, "background": {"color": "#000000"}}],
         "audio": {"sfx": sfx}}
    E.update(extra or {})
    return E


def _bus(E):
    return sound.build(E, E["shots"])["sfx"]


def _first(x, rel=0.05):
    mono = np.abs(x).max(1) if x.ndim == 2 else np.abs(x)
    hit = np.nonzero(mono > rel * mono.max())[0]
    return hit[0] / SR if len(hit) else None


def _write(path, mono):
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes((np.clip(mono, -1, 1) * 32767).astype(np.int16).tobytes())


def run(tmp, check):
    ok = True
    legacy = {"kick", "snare", "hat", "impact", "whoosh", "riser", "shutter", "pop", "click", "sub_drop", "swell"}
    bad = []
    for name, f in sorted(sound.SFX.items()):
        x, y = f(5), f(5)
        if not (np.array_equal(x, y) and np.isfinite(x).all() and len(x) > 0):
            bad.append(name + " not deterministic/finite")
        elif name not in legacy and (np.abs(x).max() > 0.95 or abs(float(x.mean())) > 0.01):
            bad.append("%s peak %.2f dc %.3f" % (name, np.abs(x).max(), x.mean()))
        elif name not in legacy and abs(float(x[-1])) > 0.02:
            bad.append("%s ends on %.3f (click)" % (name, x[-1]))
    ok &= check("sound library: %d sounds deterministic, under 0.95 peak, no DC or end click" % len(sound.SFX),
                not bad, "; ".join(bad[:4]) or "all clean")
    ok &= check("sound library: every sound described in the catalog",
                set(sound.SFX) <= set(sound.SFX_INFO), sorted(set(sound.SFX) - set(sound.SFX_INFO)))

    # An unprocessed cue is placed exactly as before the library grew (byte-identical).
    E = _edit([{"type": "impact", "frame": 10, "gain_db": -3}])
    manual = np.zeros_like(_bus(E))
    sound._place(manual, sound.SFX["impact"](3), 10 / 25.0, -3)
    ok &= check("sfx cue: untreated synth cue unchanged", np.array_equal(_bus(E), manual), "same samples as the old mixer")

    # Peak-landing sounds land on their frame; reversing a hit makes it end on its frame.
    whoosh = _bus(_edit([{"type": "whoosh", "frame": 50}]))
    env = np.convolve(np.abs(whoosh).max(1), np.ones(480) / 480, "same")
    peak_s = np.argmax(env) / SR
    ok &= check("sfx cue: whoosh peaks on its frame", abs(peak_s - 2.0) < 0.04, "peak at %.3f s, frame at 2.000 s" % peak_s)
    rev = _bus(_edit([{"type": "impact", "frame": 50, "reverse": True}]))
    after = np.abs(rev[int(2.0 * SR) + 600:]).max()
    ok &= check("sfx cue: reversed hit stops on its frame", after < 1e-4 and np.abs(rev).max() > 0.1,
                "level after the frame %.5f" % after)
    wet = _bus(_edit([{"type": "snap", "frame": 25, "reverb": 0.6, "room": 1.5}]))
    dry = _bus(_edit([{"type": "snap", "frame": 25}]))
    on_w, on_d = _first(wet), _first(dry)
    tail = np.abs(wet[int(1.5 * SR):int(2.0 * SR)]).max()
    ok &= check("sfx cue: reverb keeps the onset and adds a tail",
                on_w is not None and abs(on_w - on_d) < 0.002 and tail > 0.01 and np.abs(dry[int(1.5 * SR):]).max() < 1e-4,
                "onset %.4f vs %.4f s, tail level %.3f" % (on_w or -1, on_d or -1, tail))
    up = sfxlib._pitch(np.sin(np.arange(SR) * 2 * np.pi * 440 / SR).astype(np.float32), 12)
    spec_ = np.abs(np.fft.rfft(up))
    f_up = np.argmax(spec_) * SR / len(up)
    ok &= check("sfx cue: pitch +12 doubles frequency and halves length",
                abs(len(up) - SR / 2) <= 1 and abs(f_up - 880) < 4, "%d samples, %.0f Hz" % (len(up), f_up))
    wide = _bus(_edit([{"type": "clap", "frame": 0, "width": 1.0}]))
    narrow = _bus(_edit([{"type": "clap", "frame": 0, "width": 0}]))
    corr = float((wide[:, 0] * wide[:, 1]).sum() / np.sqrt((wide[:, 0] ** 2).sum() * (wide[:, 1] ** 2).sum()))
    mid_same = np.allclose(wide.mean(1), narrow.mean(1), atol=1e-5)
    ok &= check("sfx cue: width spreads the sides and keeps the mono sum", 0.1 < corr < 0.9 and mid_same,
                "L/R correlation %.2f, mid unchanged %s" % (corr, mid_same))
    v0 = _bus(_edit([{"type": "glass", "frame": 0, "variant": 1}]))
    v0b = _bus(_edit([{"type": "kick", "frame": 50}, {"type": "glass", "frame": 0, "variant": 1}]))
    v1 = _bus(_edit([{"type": "glass", "frame": 0, "variant": 2}]))
    early = slice(0, int(1.5 * SR))
    ok &= check("sfx cue: variant fixes the take regardless of cue order, and changes it",
                np.array_equal(v0[early], v0b[early]) and not np.array_equal(v0, v1), "variant 1 stable, 2 differs")

    # Sample packs: a temporary library with two takes and leading silence.
    lib = os.path.join(tmp, "sounds")
    pack = os.path.join(lib, "testpack")
    os.makedirs(pack, exist_ok=True)
    t = np.arange(int(0.3 * SR)) / SR
    for k in (1, 2):
        _write(os.path.join(pack, "hit_%d.wav" % k),
               np.r_[np.zeros(int(0.1 * SR)), 0.8 * np.sin(2 * np.pi * 300 * k * t) * np.exp(-t * 12)])
    with open(os.path.join(pack, "pack.json"), "w") as f:
        json.dump({"license": "CC0-1.0", "source": "generated by the self-test"}, f)
    loose = os.path.join(lib, "unlicensed")
    os.makedirs(loose, exist_ok=True)
    _write(os.path.join(loose, "x.wav"), 0.5 * np.sin(2 * np.pi * 200 * t))
    with mock.patch.dict(os.environ, {"STUDIO_SOUNDS": lib}):
        picks = {samples.find("testpack/hit_*", s) for s in range(4)}
        ok &= check("samples: wildcard picks every take deterministically", len(picks) == 2 and
                    samples.find("testpack/hit_*", 7) == samples.find("testpack/hit_*", 7), sorted(map(os.path.basename, picks)))
        bus = _bus(_edit([{"sample": "testpack/hit_1", "frame": 25}]))
        on = _first(bus)
        ok &= check("samples: leading silence trimmed so the sound starts on its frame",
                    on is not None and abs(on - 1.0) < 0.003, "onset %.4f s, frame 1.000 s" % (on or -1))
        edit_path = os.path.join(tmp, "cues.edit.json")
        with open(edit_path, "w") as f:
            json.dump(_edit([{"sample": "testpack/hit_*", "frame": 0}, {"sample": "unlicensed/x", "frame": 5},
                                  {"sample": "testpack/missing", "frame": 9}, {"type": "boom", "frame": 1, "reverb": 3},
                                  {"type": "stab", "chord": "diminished"}, {"type": "pop", "wobble": 1}]), f)
        E = spec.load(edit_path)
        errors, warns, _ = spec.check(E)
        text = " ".join(errors + warns)
        ok &= check("samples and cues: check catches missing samples, bad values, unknown keys, no licence",
                    all(s in text for s in ("testpack/missing", "reverb must be", "chord must be", "wobble",
                                            "no pack.json or LICENSE")), "%d errors, %d warnings" % (len(errors), len(warns)))
        listed = samples.listing("hit")
        ok &= check("samples: listing reports the pack licence", listed and listed[0]["license"] == "CC0-1.0",
                    [(p["pack"], p["license"], p["files"]) for p in listed])

    # Mix checks with known answers.
    stems = os.path.join(tmp, "mixstems")
    os.makedirs(stems, exist_ok=True)
    n = 4 * SR
    tt = np.arange(n) / SR
    rng = np.random.RandomState(4)
    sub = 0.5 * np.sin(2 * np.pi * 45 * tt)                       # only phones-can't-play bass
    voice = 0.3 * np.sin(2 * np.pi * 220 * tt) * (np.sin(2 * np.pi * 3 * tt) > 0) \
        + 0.15 * np.sin(2 * np.pi * 1200 * tt) * (np.sin(2 * np.pi * 3 * tt) > 0)
    hit = np.zeros(n)
    hit[2 * SR:2 * SR + 2400] = 0.002 * rng.uniform(-1, 1, 2400)   # a buried effect
    for name, x in (("score", sub), ("location", voice), ("sfx", hit)):
        sound.write_wav(os.path.join(stems, name + ".wav"), np.stack([x, x], 1))
    mixp = os.path.join(tmp, "mix.wav")
    sound.write_wav(mixp, np.stack([sub + voice + hit, -(sub + voice + hit) * 0.9], 1))
    m = mixcheck.measure(mixp, stems, [{"sound": "pop", "at_s": 2.0}])
    got = []
    mixcheck.checks(m, {}, lambda cid, st, *a, **k: got.append((cid, st)))
    got = dict(got)
    ok &= check("mix checks: sub-only bass fails the phone check, inverted channels fail stereo, buried hit found",
                got.get("phone_speaker") == "WARN" and got.get("stereo") == "WARN" and got.get("sfx_audibility") == "WARN",
                "%s; phone drop %.1f dB, correlation %.2f" % (got, m["phone_drop_db"], m["stereo_correlation"]))
    ok &= check("mix checks: voice margin measured from the stems", "voice" in m and m["voice"]["median_margin_db"] > 6,
                m.get("voice"))
    return ok
