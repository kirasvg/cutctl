"""Validation of the audio block: music edits, clips, drums, chords, mix moves and sound-effect cues."""
import math
import os

from . import footage, media, reactive, sfxlib, sound
from .ease import EASE
from .spec_common import AUDIO, _number


SFX_CUE_KEYS = {"id", "type", "file", "sample", "shot", "frame", "gain_db", "dur_s", "pan", "tune", "variant",
                "align", "pitch", "reverse", "lowpass", "highpass", "reverb", "room", "width"}


def check_audio(E, fps, beat, g, names, probes, err, warn):
    """Validate E["audio"]; g is the edit length in frames, probes the probed sources."""
    A = E.get("audio", {})
    if "dialogue" in A:
        from . import dialogue
        problem=dialogue.problem(A["dialogue"])
        if problem:err(problem)
        elif A["dialogue"] and not A.get("clips") and not any(s.get("keep_audio") for s in E.get("shots",[])):
            warn("audio.dialogue has nothing to work on: it evens out original sound from keep_audio shots and audio.clips")
    if "bus_fx" in A:
        from . import busfx
        try:busfx.normalize(A["bus_fx"],g/float(fps))
        except (ValueError,TypeError) as exc:err("audio.bus_fx: "+str(exc))
    for k in set(A) - AUDIO:
        err("audio: unknown key '%s'; allowed: %s" % (k, sorted(AUDIO)))
    for key in ("fade_in_s", "fade_out_s"):
        if key in (A.get("music") or {}) and not _number(A["music"][key], 0):
            err("audio.music.%s must be a length in seconds" % key)
    if A.get("music") and not os.path.exists(A["music"].get("file", "")):
        err("audio.music file not found: %s" % A["music"].get("file"))
    elif (A.get("music") or {}).get("edit") is not None:
        from .song import splice_plan
        m = A["music"]
        config = m["edit"]
        try:
            if not isinstance(config, dict):
                raise ValueError("edit must be an object")
            if {"in_s", "start_s"} & set(m):
                raise ValueError("use the edit bar positions instead of in_s or start_s")
            splice_plan(config, fps, E.get("bpm"), media.probe(m["file"])["duration"])
            hit = config.get("ending_hit")
            if hit is not None and (not isinstance(hit, dict) or hit.get("type") not in sound.SFX
                    or type(hit.get("frame")) is not int or not 0 <= hit["frame"] < g
                    or not _number(hit.get("gain_db", -4), -math.inf)):
                raise ValueError("ending_hit needs a Studio SFX type and a frame within the edit")
        except (OSError, TypeError, ValueError, KeyError, IndexError) as exc:
            err("audio.music.edit: %s" % exc)
    elif "pieces" in (A.get("music") or {}):
        from . import arrange
        try:
            if {"in_s", "start_s"} & set(A["music"]):
                raise ValueError("pieces already say where the music starts; drop in_s and start_s")
            arrange.validate(A["music"]["pieces"], media.probe(A["music"]["file"])["duration"])
            last = A["music"]["pieces"][-1]
            over = last["at_s"] + last["out_s"] - last["in_s"] - g / float(fps)
            if abs(over) > .35:
                warn("audio.music: the fitted song ends %.1f s %s the video; run fit-music again for the new length"
                     % (abs(over), "after" if over > 0 else "before"))
        except (OSError, TypeError, ValueError) as exc:
            err("audio.music.pieces: %s" % exc)
    if "sfx_vs_voice_db" in A:
        if not _number(A["sfx_vs_voice_db"], -30) or A["sfx_vs_voice_db"] > 6:
            err("audio.sfx_vs_voice_db: effect level against the voice, -30 to 6 dB (try -8)")
        elif not (A.get("clips") or any(s.get("keep_audio") for s in E.get("shots") or [])):
            warn("audio.sfx_vs_voice_db has no voice to measure: no shot keeps its audio")
    for clip in A.get("clips", []):
        where = "audio.clips"
        if not isinstance(clip, dict):
            err("%s: entries must be objects" % where)
            continue
        if set(clip) - {"id", "source", "shot", "frame", "in_s", "dur_s", "gain_db", "fade_s"}:
            err("%s: use source, shot, frame, in_s, dur_s, gain_db and fade_s" % where)
        if clip.get("source") not in E["sources"]:
            err("%s: unknown source %r" % (where, clip.get("source")))
        elif footage.is_sequence(E["sources"][clip["source"]]) or (
                clip["source"] in probes and not probes[clip["source"]]["audio"]):
            err("%s: %r has no original audio" % (where, clip["source"]))
        if "shot" in clip and clip["shot"] not in names:
            err("%s: unknown shot %r" % (where, clip["shot"]))
        if type(clip.get("frame", 0)) is not int or clip.get("frame", 0) < 0:
            err("%s: frame must be a nonnegative integer" % where)
        for key, default, low in (("in_s", 0, 0), ("dur_s", 1, 0), ("gain_db", 0, -math.inf), ("fade_s", 0.012, 0)):
            if not _number(clip.get(key, default), low, strict=key == "dur_s"):
                err("%s: invalid %s" % (where, key))
    for sec in A.get("drums", []):
        if not beat and "tempo_map" not in E:
            err("audio.drums needs a top-level bpm")
        if sec.get("pattern", "four") not in sound.PATTERNS:
            err("audio.drums: unknown pattern '%s'; choose from %s" % (sec.get("pattern"), sorted(sound.PATTERNS)))
        if "from_beat" not in sec or "to_beat" not in sec:
            err("audio.drums: each section needs from_beat and to_beat")
    if "tempo_map" in E:
        tails=[e for e in E.get("_tempo",{}).get("score",{}).get("events",[]) if e["clipped_samples"]]
        if tails:warn("tempo_map drums: %d one-shot tail(s) clipped at output end; extend the timeline or revise the section"%len(tails))
    from . import music as _mu
    for ch in A.get("chords", []):
        try:
            for num in ch.get("progression", []):
                _mu.chord(ch.get("key", ""), num)
        except (ValueError, KeyError) as ex:
            err("audio.chords: %s (key %r, progression %r)" % (ex, ch.get("key"), ch.get("progression")))
        if ch.get("instrument", "pad") not in ("pad", "pluck", "bell"):
            err("audio.chords: instrument must be pad, pluck or bell")
        if not beat and "tempo_map" not in E:
            err("audio.chords needs a top-level bpm")
    if "tempo_map" in E:
        tails=[e for e in E.get("_tempo",{}).get("chords",{}).get("events",[]) if e["clipped_samples"]]
        if tails:warn("tempo_map chords: %d full chord tail(s) clipped at section end; section fade applies"%len(tails))
    if A.get("key"):
        try:
            _mu.parse_key(A["key"])
        except ValueError:
            err("audio.key must look like 'E minor' or 'C major'")
    for e in A.get("fx", []):
        if not isinstance(e, dict):
            err("audio.fx entries must be objects")
            continue
        if e.get("type") not in ("tape_stop", "stutter", "filter"):
            err("audio.fx: type must be tape_stop, stutter or filter")
        if e.get("type") == "filter":
            if (set(e) - {"id", "type", "mode", "shot", "frame", "dur_s", "from_hz", "to_hz", "ease", "q"}
                    or e.get("mode", "lowpass") not in {"lowpass", "highpass"}
                    or e.get("ease", "linear") not in EASE or type(e.get("frame", 0)) is not int
                    or not _number(e.get("dur_s", 1), 0, strict=True)
                    or not all(_number(e.get(key), 0, strict=True) and e[key] <= sound.SR/2
                               for key in ("from_hz", "to_hz"))
                    or not _number(e.get("q", .7), 0, strict=True) or e.get("q", .7) > 8):
                err("audio.fx filter needs lowpass/highpass, valid cutoff frequencies, duration, ease and q between zero and eight")
        if "shot" in e and e["shot"] not in names:
            err("audio.fx: shot '%s' does not exist" % e["shot"])
    for e in A.get("sfx", []):
        _check_sfx_cue(e, names, err, warn)
    from . import policy
    if policy.taste(E, "score") and not A.get("music") and not A.get("drums") and not A.get("chords"):
        warn("No score: add audio.music or audio.drums.")
    if policy.taste(E, "sfx") and not A.get("sfx"):
        warn("No sound design: add audio.sfx hits on the cuts and titles that matter.")
    available = {"score": any(A.get(k) for k in ("music", "drums", "chords")),
                 "sfx": bool(A.get("sfx") or (((A.get("music") or {}).get("edit") or {}).get("ending_hit"))),
                 "location": bool(A.get("clips") or any(s.get("keep_audio") for s in E.get("shots") or []))}
    available["mix"] = any(available.values())
    for bus in sorted({v["audio"] for v in reactive.values(E.get("shots") or [])}):
        if not available[bus]:
            warn("audio-reactive value uses the silent %s bus" % bus)


def _check_sfx_cue(e, names, err, warn):
    from . import samples
    if not isinstance(e, dict):
        err("audio.sfx entries must be objects")
        return
    sources = [k for k in ("type", "file", "sample") if k in e]
    if len(sources) != 1:
        err("audio.sfx: give exactly one of type, file or sample (got %s)" % (sources or "none"))
        return
    options = sfxlib.OPTIONS.get(e.get("type"), {})
    unknown = set(e) - SFX_CUE_KEYS - set(options)
    if unknown:
        err("audio.sfx: unknown key(s) %s; allowed: %s" % (sorted(unknown), sorted(SFX_CUE_KEYS | set(options))))
    if "file" in e:
        if not os.path.exists(e["file"]):
            err("audio.sfx file not found: %s" % e["file"])
    elif "sample" in e:
        hits = samples.matches(str(e["sample"]))
        if not hits:
            err("audio.sfx: sample '%s' not found; `studio sounds` lists the library" % e["sample"])
        else:
            pack = samples.packs()[hits[0][1]]
            if not pack["license"]:
                warn("audio.sfx: pack '%s' has no pack.json or LICENSE; confirm you may use '%s'"
                     % (hits[0][1], e["sample"]))
    elif e.get("type") not in sound.SFX:
        err("audio.sfx: unknown type '%s'; choose from %s" % (e.get("type"), sorted(sound.SFX)))
    for key, allowed in options.items():
        if key in e and e[key] not in allowed:
            err("audio.sfx %s: %s must be one of %s" % (e.get("type"), key, list(allowed)))
    if "shot" in e and e["shot"] not in names:
        err("audio.sfx: shot '%s' does not exist" % e["shot"])
    if "frame" in e and type(e["frame"]) is not int:
        err("audio.sfx: frame must be a whole number")
    if "align" in e and e["align"] not in ("start", "peak", "end", "raw"):
        err("audio.sfx: align must be start, peak, end or raw")
    ranges = {"pitch": (-24, 24), "reverb": (0, 1), "width": (0, 1), "pan": (-1, 1), "room": (0.1, 6),
              "lowpass": (20, sound.SR / 2), "highpass": (20, sound.SR / 2), "dur_s": (0.01, 60),
              "gain_db": (-60, 24)}
    for key, (lo, hi) in ranges.items():
        if key in e and (not _number(e[key], lo) or not lo <= e[key] <= hi):
            err("audio.sfx: %s must be a number from %g to %g" % (key, lo, hi))
    if "variant" in e and type(e["variant"]) is not int:
        err("audio.sfx: variant must be a whole number")
    if "lowpass" in e and "highpass" in e and _number(e["lowpass"], 0) and _number(e["highpass"], 0) \
            and e["highpass"] >= e["lowpass"]:
        err("audio.sfx: highpass must be below lowpass")
