# Music and sound design

The score, the sound-effect library, sample packs, music edits and the mix checks.

## The score

`drums` sections play on the beat grid (patterns `four`, `drive`, `half`, `build`, optional
`bass` note). The mix is levelled to `target_lufs` with a soft limiter at -2.5 dBFS (true
peak lands under -1 dBTP after AAC).

`"fade_in_s"` and `"fade_out_s"` on `audio.music` fade the music at the start and end of the video, whatever its
length: `"music": {"file": "song.wav", "fade_out_s": 1.5}`.

With `tempo_map`, the bounded drum profile schedules these four patterns directly
on the exact 48 kHz sample clock, with fixed kick/snare/hat voices and reported
output-tail clipping. It accepts quarter-grid `from_beat`/`to_beat`, `pattern` and
`gain_db`; bass, pumping and other cues remain refused. Mapped canonical pad
progressions have their own bounded [sample-span profile](tempo.md#mapped-pad-chords-k5b2b2b1). See
[step-tempo maps](tempo.md#mapped-drum-score-k5b2b2a) for limits and clock policy.

## Sound effects

`./studio sounds` lists every sound by group with a one-line description, its length and
where it lands; `./studio sounds comedy` filters; `./studio sounds --audition out.wav`
(optionally `--names boom,glass --key "E minor"`) renders them back to back and writes
`out.spectra.jpg` (one labelled spectrogram per sound) and `out.json` (start times). Look at
the spectra before choosing: you can't hear them, the person can.

66 sounds are synthesised from physical and musical models, seeded, so a re-render gives
the same samples:

| Group | Sounds |
|---|---|
| impacts | `impact`, `boom`, `braam`, `trailer_hit`, `sub_drop`, `thud`, `punch`, `slap`, `metal_hit`, `glass`, `wood`, `knock` |
| transitions | `whoosh`, `swish`, `whip`, `swoosh_deep`, `riser`, `swell`, `reverse_cymbal`, `downlifter`, `tension`, `zip`, `glitch`, `static`, `rewind`, `vinyl_scratch` |
| interface | `pop`, `click`, `shutter`, `ding`, `chime`, `notify`, `coin`, `blip`, `beep`, `tick`, `key`, `typing`, `swipe`, `bubble`, `success`, `error` |
| comedy | `boing`, `slide_whistle` (`direction` up/down), `rimshot`, `honk`, `squeak`, `crickets`, `record_scratch` |
| foley | `clap`, `snap`, `footstep`, `heartbeat`, `applause` |
| ambience | `wind`, `rain`, `fire`, `rumble` (use `dur_s`) |
| musical | `kick`, `snare`, `hat`, `crash`, `808`, `gong`, `stab` (`chord` minor/major), `pluck` |

**Where a sound lands.** Hits start on their frame. Sounds that build land their peak or
end on it: `whoosh` peaks at 70%, `swish` 60%, `whip` snaps at 85%, `swoosh_deep` 55%;
`riser`, `swell`, `reverse_cymbal`, `tension` and `zip` end on the frame. Override with
`"align": "start" | "peak" | "end"` (peak is the loudest 10 ms).

**Tuned hits.** `"tune": true` puts `impact`, `riser`, `sub_drop`, `boom`, `braam`,
`trailer_hit`, `metal_hit`, `tension`, `ding`, `chime`, `notify`, `success`, `808`, `gong`,
`stab` and `pluck` on the key's root (`audio.key` or the chords' key).

**Treatments on any cue** (synth, sample or file):

```json
{"type": "glass", "shot": "drop", "frame": 0, "gain_db": -2, "variant": 3,
 "pitch": -3, "reverse": false, "highpass": 200, "lowpass": 9000,
 "reverb": 0.35, "room": 1.6, "width": 0.6, "pan": -0.2}
```

`pitch` in semitones (-24..24, changes length like tape), `reverse`, `highpass`/`lowpass` in Hz,
`reverb` wet 0-1 with `room` decay in seconds, `width` 0-1 (decorrelated sides; the mono sum
is unchanged, so it is phone-safe), `pan` -1..1. `variant` picks a different seeded take of
the same sound and keeps it when cues are reordered; without it, repeated cues of one sound
still differ because each cue's seed comes from its position. A cue with none of these keys
renders exactly as before.

**Layering.** Big moments are usually two or three cues on one frame: a `boom` for weight,
a `punch` or `thud` so a phone speaker hears it (phones play little below ~200 Hz), and a
`glass`, `metal_hit` or `crash` for the top. Put a `reverse_cymbal`, `tension` or `riser`
ending on the frame before it.

## Sample packs

Recorded samples live in packs: a folder of audio files plus a licence. Packs are found
in `sounds/` (in the repo), `~/.studio/sounds`, and every folder in `$STUDIO_SOUNDS`
(colon-separated). A cue names `pack/file` without the extension; end it with `*` to choose
among takes by the cue's seed (`"sample": "impacts/metal_heavy_*"`), so a re-render keeps
its choices and repeated cues don't machine-gun one file. Leading silence is skipped so
the sound starts on its frame. Each pack needs a `pack.json`
(`{"license": "CC0-1.0", "source": "...", "author": "..."}`) or a LICENSE file; `check`
warns about a sample from a pack without one. `./studio sounds` lists packs with their
licence. Only add packs whose licence allows use in the person's videos (CC0 is simplest).

Two of Kenney's CC0 packs ship with cutctl in `sounds/`, so every install has recorded foley:
`impact-sounds` (130 files) and `ui-audio` (51 files). The other five are a free download
from kenney.nl. Kenney's seven CC0 packs (521 files) are the recommended full set, installed
as `~/.studio/sounds/<pack>/` with each pack's `License.txt` and a `pack.json`:
`impact-sounds` (footsteps on carpet, concrete, grass, snow and wood; bell, glass, metal,
plank, plate, punch, soft, tin and wood impacts, five takes each, e.g.
`impact-sounds/impactPunch_heavy_*`), `interface-sounds`, `ui-audio` (clicks, switches,
rollovers), `digital-audio` (lasers, power-ups, phasers), `sci-fi-sounds` (computer noise,
engines, lasers, force fields), `rpg-audio` (cloth, coins, doors, footsteps, metal, books) and
`casino-audio` (cards, chips, dice). Run `./studio sounds <pack>` for exact names. Recorded
foley often sells a physical moment better than a synthesised one; layer it with a synth hit
for weight.

## Music edits

Use `studio song FILE --out song.json` to map the music locally. When Raea or its
beat model is unavailable, cutctl estimates the beat grid and labels sections by measured
bar energy. Supply `--anchor` and `--bpm` for a known fixed grid. Under `audio.music.edit`,
use `map` or `source_anchor_s` and `source_bpm`, then
`"splices":[{"at_bar":0,"in_bar":4,"out_bar":8},{"at_bar":4,"in_bar":12}]`.
Bars are zero-based, and out_bar is exclusive. The edit's BPM determines destination bars.
Use `crossfade_s`, `silence` frame ranges and an optional `ending_hit` with `type` and `frame`.

## Keys, chords and mix moves

- `./studio key <song>` detects the key (Krumhansl-Kessler profiles; reports a runner-up,
  usually the relative major/minor, when it's close). `teardown` reports it too.
- `audio.chords`: chord progressions in roman numerals, synthesised and looped over a beat
  range: `{"key": "E minor", "progression": ["i", "VI", "III", "VII"], "from_beat": 0,
  "to_beat": 16, "beats_per_chord": 4, "instrument": "pad" | "pluck" | "bell", "gain_db": -6}`.
- `audio.drums[].pump: true` ducks the chords on every kick (sidechain pump; depth `audio.pump_db`).
- `audio.key` (or the chords' key) tunes `riser`, `impact` and `sub_drop` hits marked `"tune": true`
  to the root, so hits sit in the music instead of fighting it.
- `audio.fx`: mix moves on the score at a shot frame: `{"type": "tape_stop", "shot": "b",
  "frame": 84, "dur_s": 0.5}` and `{"type": "stutter", "shot": "b", "frame": 60, "slice_s": 0.125,
  "repeats": 4}`. New SFX: `swell` (reverse-reverb swell that ends on the frame).
- `audio.fx` also accepts `{"type":"filter","mode":"lowpass","shot":"build","frame":0,"dur_s":2,"from_hz":400,"to_hz":18000,"ease":"in_cubic","q":0.7}`.
  A highpass works the same way. The sweep is on the score and acts only for `dur_s`. Moves
  that touch form one cutoff line, so to keep music muffled until a drop, hold it with one
  move at a fixed cutoff (`from_hz` = `to_hz`) and open it with the next, starting where the hold ends.
- `"keep_audio":true,"audio_lead_s":0.4,"audio_tail_s":0.6` places the incoming source sound
  under the previous picture and keeps the outgoing sound under the next shot. These offsets
  require original source sound at speed one. Available media and edit boundaries limit the overlap.
- The master targets -1 dBTP with a 4x oversampled check. This is not a hard guarantee
  after codec encoding: measure and critic the actual final export, including dense mixes.

## Mix checks

The critic measures the mix of every export; with a cutctl render it also reads the stems
(`<video>_stems/`) and the cue times in the sidecar.

| Check | Meaning |
|---|---|
| `phone_speaker` | How much level the mix loses through a small phone speaker (little below ~200 Hz), and its share of energy under 80 Hz. A licensed pop track measured 8.3 dB and 25%; cutctl's demo measured 13 dB and 58% before any fix. WARN over `mix_phone_drop_db` (default 9). |
| `spectral_balance` | Octave levels and their slope from 125 Hz to 8 kHz in dB/octave. WARN outside `mix_tilt_db_oct` (default -7 to -1). |
| `stereo` | Left/right correlation and level lost in mono. WARN when channels cancel; INFO when the mix is essentially mono. |
| `voice_clarity` | With a location stem that sounds like speech: how far it sits over score and effects in the speech band (300-3400 Hz). WARN under `mix_voice_margin_db` (default 6). |
| `sfx_audibility` | Each cue against the score and location sound over its loudest 150 ms. WARN for cues more than 9 dB under (`mix_sfx_buried_db`). |

| `dynamics` | Peak-to-loudness ratio (true peak minus integrated loudness) and EBU R128 loudness range. WARN when PLR is under `plr_min_db` (default 6 dB: the mix is limited flat) or the range is over `lra_max_lu` (default 12 LU: quiet passages vanish on a phone). The range ignores material more than 20 LU below the main level, as R128 does. |

These describe the mix; they don't replace listening on a phone speaker and headphones.

## Style policy and mastering defaults

Choose `profile: "talk"` for speech-led edits or `neutral` for technical checks without
forced score, SFX, repeated-treatment or pace advice. Hype keeps those editorial checks.
The flashing safety rules and default readability floor remain active for every style.
An explicit `audio.target_lufs` wins; otherwise talk/neutral master at −14 LUFS and hype
at −11. Completed render sidecars record `effective_profile` and `target_lufs`.
`studio critic` uses that profile unless `--profile` overrides it; legacy exports without
profile evidence retain the critic's hype fallback. Never infer human approval from meters.


## SoundAnalysis candidate moments (H1)

```sh
./studio sound-events clip.mov --start 0 --duration 30 --out sound.json --labels-template labels.json
./studio sound-events --probe
# The person listens and completes labels.json before scoring real-excerpt accuracy.
./studio sound-events-score sound.json --labels labels.json --out score.json
```

Analysis is explicit and opt-in; it does not change perceive/render defaults or edits.
MCP exposes `cutctl_sound_events` and `cutctl_sound_events_score`. The native helper
builds locally with existing swiftc/SoundAnalysis; it requests no asset installation,
model download, microphone access or network service. NonmacOS can score saved reports;
native analysis refuses clearly. Choose new report/template output paths.

The tool decodes a bounded **<=300-second span** to 48 kHz mono PCM16, with no loudness
normalization. It streams one 4096-frame application buffer into the built-in classifier.
The framework's own allocations are not an application-buffer guarantee. One native
process runs at a time per invocation, with compile/execution/finalization deadlines,
a 2000-result cap and a 2 GiB helper RSS stop. Disk preflight reserves PCM plus margin.
Only the recorded span is observed: `status:ok` describes classification-window coverage
there, not a completed review of the whole file. Uncovered head/tail spans are explicit.
The last optional runtime health observation is fingerprinted and timestamped in the
cache; `doctor --probe` reruns the synthetic native check. Availability alone is not health.

Every result records actual window/hop, request identifier and curated class IDs,
helper source/binary/compiler, OS build and helper peak RSS. The explicit probe lists
the full available class IDs. SDK/model asset revision
may be unavailable and is null rather than invented. A cache hit or matching OS does
not establish deterministic native regeneration. Helper RSS excludes Python, FFmpeg,
shared daemons and system pressure. The first M3 synthetic probe observed a 3-second
window / 1.5-second hop and about 37 MB helper peak RSS; these are measurements, not a
permanent API contract or full-device memory certification.

Times use `decoded_audio_local`: reset the first decoded audio PTS to zero, then apply
start/duration. Native CMTime numerators/scales are retained, and span start is added
once. `source.audio_start_s` records the original stream offset when known; otherwise
mapping to source/media timeline is explicitly unknown. WAV sample origin is zero.
Windows are candidate moments, **not frame-exact cut points or calibrated probabilities**.
Only known exact IDs in the declared curated set are candidates at score >=0.5. Raw top
labels/scores remain visible; below-threshold/outside-set results are explicit unknowns.
A separate 10 ms RMS signal measures below -50 dBFS intervals; it is not semantic silence.

`labels.json` follows `schemas/sound-labels.schema.json` and starts **pending**, actor/reviewer
null, no labels or reviewed coverage. The person supplies `actor:person`, reviewer
provenance, reviewed class IDs, reviewed spans and labelled event intervals, then marks
complete. Review all selected labels within those spans, including negative regions;
unreviewed audio is never silently treated as negative truth. Event/coverage times are
in the report's audio-local span. The source SHA256/time base must match. Scoring keeps
unreviewed classes separate and reports time-weighted union/intersection precision and
recall; overlapping windows count once. This is a stated temporal metric, not onset
accuracy or calibration. Pending labels produce no metrics. Synthetic test annotations
use `actor:fixture` and never count as person-labelled real-excerpt evidence.

Real-excerpt P/R is **pending the person's labels**. No agent labels or Whisper agreement
are substituted. File provenance is local, not authentication of the named reviewer.
The implementation uses Apple's [classification request](https://developer.apple.com/documentation/soundanalysis/snclassifysoundrequest),
[window contract](https://developer.apple.com/documentation/soundanalysis/snclassifysoundrequest/windowduration),
and [PCM stream analyzer](https://developer.apple.com/documentation/soundanalysis/snaudiostreamanalyzer).

Saved reports (`--out`) now print a compact JSON summary: status, observed span,
window/candidate counts, uncovered ranges, output path and compile/inference provenance.
The saved file retains all windows and top-k scores. The full model class list is returned
only by the explicit `sound-events --probe` (also included in `doctor --probe`), never by
a normal report. A span at least one native window long gets an additional end-aligned
window when the regular grid leaves a tail; `alignment:span_end`, `overlapping:true`
and `native_range.input_start_frame` identify its exact offset. Scoring unions overlap,
so this does not count the tail twice. No padding manufactures evidence for short spans.

The **first run compiles** locally with existing Swift tools. Provenance distinguishes
`helper_compiled`, `compile_seconds` (zero on a hit), and native inference `seconds`.
Compilation is a **heavy job under P4**, too: host review measured 52.6 seconds / 938 MB
compiler peak against subsecond warm inference. Those are observations, not guarantees.
A nonblocking lease serializes bundled helper compile/inference calls sharing the same
cache; contention refuses explicitly. It does not coordinate different cache directories,
other applications or older render/decoder entry points: run those heavy workflows
sequentially as P4 requires. Doctor's availability message calls out the cold build.

## Static bus DSP (K4a)

```json
"audio": {
  "bus_fx": {
    "score": [
      {"type":"eq", "frequency_hz":1000, "q":1, "gain_db":3},
      {"type":"compressor", "threshold_db":-18, "ratio":4, "knee_db":0,
       "attack_ms":10, "release_ms":100, "makeup_db":0},
      {"type":"limiter", "ceiling_db":-3, "lookahead_ms":5, "release_ms":50}
    ]
  }
}
```

`score`, `sfx`, `location` are the existing stable bus names. Chains run in declared
order **after existing source-driven score ducking and score mix moves, before master**.
An omitted/empty bus_fx takes the exact legacy path: no DSP child, buffer copy or metadata.
The profile is static (no automation/curves), <=8 effects per bus, <=300 seconds of edit
audio, float32 stereo at 48 kHz. Unknown buses/types/parameters, animated values, NaN,
unsupported lengths/formats and low scratch space refuse; no quality fallback or truncation.
Source-linked interchange refuses bus DSP instead of dropping it. No new OEP bus/effect
mutation operation is claimed by this slice. `catalog` and the generated edit schema
expose the shared parameter defaults/ranges; `check` validates them.

- `eq`: peaking biquad, default 1000 Hz (20..20000), Q 1 (0.1..20), gain 0 dB (-24..24).
  FFmpeg equalizer, all channels, full wet, coefficient normalization disabled, transposed
  direct form II, float64 filter precision, blocksize zero (causal IIR). Its phase/group
  delay is part of the EQ response; this is not a zero-phase filter.
- `compressor`: downward, full wet, peak detection, stereo maximum linking, input/sidechain
  gains 1; defaults shown above. Threshold -60..0 dBFS, ratio 1..20, knee width 0..18 dB,
  attack 0.01..2000 ms, release 0.01..9000 ms, makeup 0..24 dB. The emitted threshold/makeup
  amplitudes are 10^(dB/20), knee factor 10^(knee_db/20). No auto makeup or sidechain source.
  Attack/release state means it is **not an instantaneous peak ceiling**.
- `limiter`: FFmpeg alimiter, ceiling -24..0 dBFS, lookahead 0.1..80 ms, release 1..8000 ms.
  Input/output gains 1, auto level disabled, adaptive release disabled (asc_level fixed 0.5),
  latency compensation enabled. Sample count/alignment are verified after flush.
  This is a **sample-peak limiter**, not a true-peak/delivery guarantee: intersample peaks
  can exceed the configured ceiling. Tests explicitly measure that limitation.

One FFmpeg process/filter graph runs continuously per selected bus, with zero initial
state once per bus. State is never restarted at I/O block boundaries or shared across
buses. External reads/writes use <=5-second blocks and two temporary raw float PCM files,
sequentially per bus. Scratch preflight requires two bus files plus 50 MB. Output sample
count and finite values are checked before replacing a bus's samples. Deadline is 120 s
per bus under the shared-cache heavy-job lease. Existing engine-owned whole-edit/source
allocations remain; this bounds **additional DSP** memory, not the entire renderer's
memory pressure. EQ ring-down beyond the edit end is truncated; the edit is not extended.

Partial renders process the full edit's DSP state first, then select samples. Opt-in
`<export>_stems/bus-dsp.json` records defaults, actual filters/FFmpeg/code hashes, input/output
pre-master PCM hashes, timings, whole-edit frames, rendered sample range and master target.
Hashes describe whole-edit pre-master PCM, not encoded/mastered stem bytes. Revision
publication carries the metadata, and a later bypass render removes this reserved derived
metadata so it cannot describe the wrong output. Doctor's measured processing health names
the last filter types; availability is not proof of successful processing/listening.

The existing master still applies common loudness gain, limiting and true-peak handling.
It can change the apparent bus ceiling/transfer; test processors **before mastering** and
critic the final export. For example, a -2 dBFS sample-peak bus limiter does not
guarantee a final -1 dBTP ceiling after loudness mastering and AAC encoding. Global DSP/master changes can affect protected ranges and invalidate
prior person judgments: recheck the new render/feedback. Numeric success does not establish
natural speech, timbre, pumping, musical intent or mono acceptability by ear. Human listening
remains necessary. No models, installation or paid service is involved.

Filter references: FFmpeg [equalizer](https://ffmpeg.org/ffmpeg-filters.html#equalizer),
[acompressor](https://ffmpeg.org/ffmpeg-filters.html#acompressor),
[alimiter](https://ffmpeg.org/ffmpeg-filters.html#alimiter). Exact emitted options are retained
for the installed FFmpeg version; regeneration across versions is not assumed identical.

### Downward bus gate (K4b first part)

```json
"audio": {"bus_fx": {"location": [{"type":"gate", "threshold_db":-42,
  "range_db":-24, "ratio":4, "knee_db":6, "attack_ms":10, "release_ms":100}]}}
```

Opt-in FFmpeg `agate`, downward mode, unity input/makeup/sidechain, peak detection,
maximum stereo linking. Threshold defaults -42 dBFS (-80..0); range is the **minimum
remaining gain**, default -24 dB (-80..0), not an output ceiling or a noise estimate.
Ratio defaults 4 (1..20); knee is converted from dB to a linear factor, default 6 dB
(0..18). Attack defaults 10 ms (.01..2000), opening on loud input; release defaults
100 ms (.01..9000), closing on quiet input. These are detector time constants, not a
promise that a consonant survives. No lookahead or intentional sample delay, no edit
extension, zero initial state once per bus; state persists across all I/O blocks.

Use a conservative threshold and compare dry/wet at matched listening levels. Whispers,
word endings, breaths and intentional room tone can be lost; a mathematically correct
gate can still sound poor. Maximum linking lets the louder channel open both; channels
are not gated independently. All K4a bounds, declared chain order, pre-master staging,
provenance and no-processing legacy path apply. Source-linked OTIO refuses this bus
processing rather than silently dropping it. Catalog/schema/check/MCP render expose the
same declared parameters; health reports actual processed filter types, not an inference
that every installed filter works. No OEP gate operation or automated voice approval.

The opt-in cleanup effects are `{"type":"deesser","intensity":0.35}` and
`{"type":"denoise","reduction_db":9,"noise_floor_db":-42,"smoothing_bins":4}`.
De-esser controls are normalized 0–1, not Hertz or measured dB. The bounded
FFT profile uses a static white-noise floor with mean channel linking.
It allows one FFT denoiser per bus. cutctl probes the local filter delay,
pads zeros at the end and trims 1,200 samples at the start. A mismatched
probe or a changed output length refuses processing. It does not extend
render duration. Clip edges may still have filtering artifacts.

The [FFmpeg de-esser](https://ffmpeg.org/ffmpeg-filters.html#deesser),
[FFT denoiser](https://ffmpeg.org/ffmpeg-filters.html#afftdn) and
[gate](https://ffmpeg.org/ffmpeg-filters.html#agate) need no weights.
Voice naturalness, hiss, and consonant preservation need listening.
Synthetic impulse and tone tests establish timing and band selectivity.

### Blind audition through production FFT denoise

Provide a clean reference and a fresh destination. cutctl uses the first
eight seconds at most, adds repeatable white noise, and passes the noisy
clip through the actual location-bus denoiser with latency compensation.

```sh
./studio speech-cleanup-audition clean-reference.wav --out cleanup-audition
```

Listen to both matched WAVs before opening `reveal.json`. The measurement
receipt reports alignment, sample count and SI-SDR against the clean input.
This fixture measures performance against synthetic white noise. Use a
separate listening comparison for consonant clarity, timbre and real-world
noise. For MCP, call `cutctl_speech_cleanup_audition` with `file` and `out`.
It does not edit the source or add cleanup to any edit automatically.

## Fit a song to the edit (`fit-music`)

`cutctl fit-music song.wav --edit edit.json --drop-at "title slam"` returns an `audio.music` block whose `pieces`
play parts of the song joined on matching beats, so its real ending lands as the video ends and its biggest lift lands
where you ask. If no clean join exists it says so and fades instead. `--preview fit.wav` writes the result to listen
to; joins are chosen by measurement, so someone should hear them.

## Effects levelled against the voice

`"audio": {"sfx_vs_voice_db": -8}` measures how loud the speaker is and sets every effect that much below, so the same
effect list works for a quiet and a loud recording. Per-cue `gain_db` still adds on top.

## Dialogue at one level

`"audio": {"dialogue": true}` treats each piece of original sound before the mix. It takes out mains hum (50 or 60 Hz, only
when it is measured), brings clips recorded at different distances to one level, and lifts quiet words.
Options: `{"hum": "auto", "match": true, "level": 0.6}`. Pieces without a voice are left alone. The render's `checks.dialogue`
says what was done to each clip. It doesn't remove echo or a second voice.

## A sound for anything you can describe

`cutctl sounds "a wooden door closing" --find` ranks the sounds already on this computer. When nothing is close:

| Source | Command | What you get | Licence |
|---|---|---|---|
| Earshot, offline | `sounds --setup earshot` once (350 MB), then `sounds "a dog barking" --make dog.wav` | 922 everyday sounds, made on this computer in about 3 s; `--seed 1` gives another take; `lacks` says what it couldn't do | the sound is yours |
| uisfx | `sounds --setup uisfx` once | 78 clicks, toggles and notifications, used like any `sample` | CC0 |
| Openverse, online | `sounds "crowd cheering" --online`, then add `--get 2 --out sounds` | recorded clips from Freesound, Wikimedia and Jamendo | CC0 or public domain; `--credit` also shows CC BY |

The words of an `--online` search are sent to openverse.org; nothing else is, and nothing is searched unless you ask.
Openverse allows 10 searches a day without a key. For more, register a free key yourself
(https://api.openverse.org/v1/#tag/auth) and put it in `~/.cutctl/openverse.json` as
`{"client_id": "...", "client_secret": "..."}`.

Downloads are re-encoded, and `sounds.json` beside them keeps the maker, licence and page. `cutctl sounds --credits my.edit.json`
lists them, and `deliver` writes `credits.txt` when a CC BY sound is in the edit: paste it into the description.

With the plain steps, `add_sound` does this alone: an exact match here, else Earshot, else the nearest one, and it says which.

**Placing them.** Put the loud point on the event or up to 20 ms after it (`"align": "peak"`). One sound per thing the
viewer sees, about five in ten seconds, at most three layers for a big hit. Give the first two seconds one. Keep low
booms for heavy moments, and small sounds 6 to 10 dB lower while somebody talks.
