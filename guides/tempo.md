# Step-tempo maps

`tempo_map` replaces `bpm` when the tempo changes: `[{"beat": 0, "bpm": 120}, {"beat": 32, "bpm": 90}]`. Shots given in
`beats` get their length from the map.

**What works with a map.** Everything timed in frames or seconds: footage with its own sound, effects, layers, captions,
transitions, speed changes, sound effects, music. The result is identical, picture and sound, to the same edit with the
frame counts written out (`test_everything_else_equals_written_out_frames`). Pulses (`{"base", "pulse", "every"}`) in a
shot's `fx`, `post` and plain layers follow the map, and so do `drums` and `chords` within the limits below. This is the
`frame-timed-v1` profile.

**What is refused,** because it would have to guess a beat: recipes, word cycles beside other layers, pulses inside a
panel, group or clone, brightness pulses closer than half a second (flashing), and guarded OEP edits.

When an edit is only plain cuts, the stricter profiles below still apply, with their own guarantees.

## Plain-cut profile

The exact clock in `lib/tempo.py` is enabled through the strictly gated
`plain-cuts-v1` document profile in `lib/tempo_profile.py`. Use `tempo_map` in
place of `bpm`; the two keys cannot coexist. The existing single-`bpm` path keeps
its original per-shot rounding and output. Doctor reports the numeric clock and
plain-cut document profile separately. The bounded exposure extension is described below;
the word-cycle, bounded drum-score and pad-chord extensions are described below. Other score
features and broader tempo-map editing remain gated.

`TempoMap` accepts a list of 1–256 `{beat, bpm}` step objects, with no other keys.
Beats count quarter notes from edit zero. The first step is exactly beat 0; later
beats are strictly increasing and nonnegative. BPM is positive and finite. JSON
integers/floats are accepted; bools, strings, nonfinite values and ramps are refused.
A step owns its start boundary; the final tempo continues indefinitely. Caller
dictionaries are copied into rational segment/prefix tuples.

For each segment, elapsed seconds = elapsed beats × 60 / BPM. Prefix times and
forward/inverse queries use exact `fractions.Fraction` arithmetic. JSON floats are
interpreted through Python's shortest decimal string: `1.1` means `11/10`, rather
than the exact ratio of its binary float. Queries also accept explicit Fraction
values, including a rational frame rate such as `Fraction(30000,1001)`; the decimal
float `29.97` has its literal decimal meaning and does not silently become that rate.
There are no negative beats, times or frames in this first clock.

`seconds_at_beat`, `beat_at_seconds` and `bpm_at_beat` never quantize. For an output
boundary, `frame_at_beat` computes exact cumulative seconds × fps and rounds once
to the nearest integer, ties to even. `frames_between` subtracts two rounded
cumulative boundaries, rather than rounding local durations or beat periods. At
120 BPM / 25 fps, boundaries 0…4 are 0,12,25,38,50; spans are 12,13,13,12. Rounding
each beat independently would incorrectly total 48. Sub-frame spans can have zero
frames; the eventual document/operation layer must refuse zero-length shots.
`beat_at_frame` maps an integer frame timestamp through the exact inverse; mapping
a beat to a frame generally loses sub-frame information.

Later K5b2 subsets must audit and migrate recipes, remaining Ctx consumers,
audio cues/chords/music splice, transitions, captions/absolute-time and
beat-locked attachments, OEP ranges/protections/handles, previews and exports before
expanding the allowed profile. It must pin the legacy branch, report timing/range changes,
refuse handle overruns, and prove decoded picture/audio synchronization across a
tempo boundary, fractional-frame periods and long timelines. Passing this kernel's
tests is not proof of any of those integrations. Exact new cumulative rounding must
not silently replace legacy per-shot rounding.

Reference: [Python Fraction construction and half-even rounding](https://docs.python.org/3/library/fractions.html).
The implementation uses the existing Python standard library; no download or install.

## Enabled document subset

```json
{
  "canvas": {"width": 96, "height": 64, "fps": 25},
  "profile": "neutral",
  "tempo_map": [{"beat": 0, "bpm": 120}, {"beat": 2, "bpm": 60}],
  "shots": [
    {"name": "first", "beats": 1, "background": {"color": "#204060"}},
    {"name": "second", "beats": 1, "background": {"color": "#604020"}},
    {"name": "third", "beats": 1, "background": {"color": "#406020"}}
  ]
}
```

Run `studio check edit.json --json`, then your normal review-still/draft render.
The example has shot lengths 12,13,25 at 25 fps. `tempo_timing` in JSON diagnostics
and the render `.studio.json` sidecar reports whole-edit half-open frame intervals,
exact beat positions, rounding errors and attachment/operation policy. A subset
export still carries the whole-edit manifest; use its normal shot/export offsets.
Stale compiled lengths/manifests refuse rather than silently reusing them.

The profile requires integer fps 1..120, 1..256 shots, <=10,000 total frames, and
exactly one authored `beats` or `frames` per shot; total mapped duration is <=120 s. Beat-authored shots advance the
ideal cumulative beat cursor. A frame-authored shot starts at the previous rounded
boundary, consumes exactly its explicit frame count, then **re-anchors** the beat
cursor through the inverse clock at its actual end frame. Subsequent beat shots
start there. This explicit discontinuity in quantization error prevents drift from
independently rounding local durations. Zero-frame shots refuse.

Picture is static `#rrggbb` backgrounds, JPG/PNG stills at `in_s:0`, or matching
verified integer-CFR, forward speed-one SDR sources. Video `in_s` must be exactly
frame-aligned and survive the existing decoder's `%g` timestamp formatting. Sources
use the established packet/PTS/count proof; missing/insufficient original handles
are errors, with no frozen-last-frame fallback. Source colour interpretation is
still inherited from the current renderer, with no automatic managed/HDR transform.

Sources must already be muted (`keep_audio` absent or false). The base audio profile contains
`target_lufs` (-70..0) and a static `music` object with `file`, nonnegative `in_s`
and absolute `start_s`, and `gain_db` (-96..24). Music stays at its absolute time;
the map does not stretch, shift or beat-lock it. Existing placement edge fades and
mastering apply. No source audio is silently discarded: requesting it refuses.

Positive allowlists refuse even empty unsupported fields: no scalar `bpm`, captions,
general FX/post/layers, recipes, transitions, speed/reverse/hold/step, subject controls,
unmigrated score features, music edits, audio clips or bus DSP. The bounded drum
extension below adds its own explicit schedule/profile. This prevents a
new document from accidentally falling through to a scalar/no-beat runtime branch.
The existing second executor/interchange refuses maps. **All OEP apply operations
refuse map documents**, in dry-run and real mode, before lock/journal publication;
map changes, attachment/protection migration and exact undo need a separate verified
transaction profile. Manual map edits can move later cuts and invalidate a review:
compare the timing manifests and preserve KEEP/absolute-time intent yourself.

K5b1 tests prove decoded plain-cut source indices, fixed-frame re-anchoring and an
absolute PCM event across a tempo change. They do not prove words/score, captions/recipes, live map mutation, protected attachment migration,
perceptual pacing or Resolve handoff. Those remain gated or unverified.

## Mapped exposure pulses (K5b2a)

A mapped shot may have **one** `grade` effect in `fx` **or** `post` (never both),
with only `exposure`, optional `id`, and optional local `from_frame`/`to_frame`.
The chain must contain exactly one effect; all other FX/layers remain refused.
Exposure is either a static .25..2.25 multiplier or this exact object:

```json
{"type":"grade","exposure":{"base":0.9,"pulse":0.2,"decay":3,"every":1}}
```

`base` is .25..2, nonnegative `pulse` 0...25, `decay` 1..240 **frames**, and
`every` .25..64 **quarter-note beats**, all finite numbers with bools refused.
Every tempo segment must give at least .5 seconds **and** 2 output frames per tick
interval. This limits this effect's event rate; it does not certify footage safe.
Run the critic on the export and retain the normal flashing floor. The effect is
the existing encoded-buffer `grade` exposure multiplier, with its math unchanged.
It does not manage source colourimetry, recover clipped detail or create light.

Ticks are anchored at edit beat zero: event k is beat `k*every`, mapped to its exact
cumulative time and rounded to a frame with the same half-even rule as cuts. At
120 BPM/25 fps, tick frames 0,12,25,38,50 include the even/odd half-frame ties. The
pulse at output frame g is `base + pulse*exp(-(g-last_tick_frame)/decay)`, using the
latest quantized tick at/before g. A tempo change changes future tick times, not the
frame-based decay of the last tick. A cut or entering an effect window does not
re-trigger it; an effect window remains a local half-open frame interval wholly
inside its shot. Empty/negative/reversed/out-of-shot windows refuse.

The renderer builds one exact clock per footage generator; `Ctx.local` retains it
while preserving absolute `g`. No map is rebuilt for each pixel/frame, and there is
no shared mutable phase cache. The tick lookup uses an exact upper half-frame edge
and handles the odd-frame tie explicitly; no float epsilon or accumulated beat
period is used. Internal frame-period animations keep their legacy modulo path,
but explicit `period` and all other animation forms remain refused by this mapped
exposure profile. The scalar-BPM path keeps its previous phase and pixel math.

Timing manifests identify `cuts-grade-pulse-v1` and describe `pulse_clock`; plain
map cuts retain `plain-cuts-v1`. Tests cover independent event enumeration, ties,
steps, local contexts, cut/window phase, actual raw/encoded frames and one/two-worker
identity. This does not enable nested contexts, words/score, captions/recipes,
retiming or OEP map mutations. Those need their own measured phase/attachment
semantics before their positive gates expand.

## Mapped word cycles (K5b2b1)

A mapped shot may contain one `text` layer with `words`, an explicit bundled
`font:"inter"`, static `size`/opaque `color`, `every` in quarter-note beats, an
optional static `at` pair and an optional local `start`/`end` window. `read` is true
or absent. No text entrances/exits, nested layers, colour cycling, masks, opacity,
post effects or other style/animation keys are enabled. Existing bounded shot
`fx` exposure may run before text. All OEP map apply remains refused.

```json
{"type":"text","words":["ONE","TWO","THREE"],"font":"inter",
 "size":0.16,"color":"#ffffff","every":1,"start":5,"end":60}
```

This first profile supports 1..16 printable ASCII tokens (no whitespace), each
1..16 characters; at most 16 word layers per edit and one per shot. Canvas sides
are 16..1920 pixels. Explicit finite size is .032..0.2 and must measure >=60 px at
1080 wide; every token's glyph must fit inside the canvas. Position defaults to
[.5,.5] and cannot animate/follow faces. `every` is .25..64; every tempo segment
must yield >=.5 seconds and >=2 frames per interval. Unicode/shaping, decorative
read:false and arbitrary fonts/styles remain refused in this profile.

Word zero starts at the **actual layer start frame**, even on an off-grid cut.
The inverse clock determines the beat at that frame; successive events are
origin_beat + k*every, each converted to an exact time and rounded half-even to
an absolute output frame. Cycle k modulo the word list. The half-open layer end
truncates the final word; its duration is not assumed to be a whole beat. A new
layer starts its own sequence; exposure pulses remain anchored at edit beat zero.

For example, at 25 fps with 120 BPM until beat 2 then 60 BPM, a layer beginning
at global frame 12 has tick frames 12,24,49,74. If it ends at frame 67, appearances
are [12,24), [24,49), [49,67): .48,1.00,.72 seconds. Reusing a scalar half-second
period or independently rounding relative intervals gives the wrong second word.

JSON check's `tempo_timing.word_layers` is explicitly **timing only**. A render
adds `text_reading[].word_intervals` containing the text/index, absolute half-open
frame range in the original edit, measured/readable frame counts, `readable_s`,
and measured readable edge flags. A `--shots` export retains those original edit
frame coordinates; apply its normal shot/export offset for playback times. Every visible frame is measured for text contrast in this bounded
profile; unmeasured or unreadable frames contribute zero. Static geometry/opaque
type and the post-effect refusal make those measurements describe the final
picture. Size/off-frame/safe-zone checks still apply. This costs more than the
legacy six-frame sampling; legacy text and scalar-BPM sampling remain unchanged.

The critic checks each visible hold against max(profile minimum seconds, word
count * profile seconds per word). A short final word can warn even when earlier
words pass. Adjacent identical words add up only when their ranges touch and both
boundary frames were measured readable, including across cuts. No joining across
a visibility gap or unreadable boundary. No layer-wide per_word_s estimate is used
for mapped words, and the reading floor is not lowered to make a fast cycle pass.

Timing/glyph/metadata tests do not prove human readability, linguistic intent or
pleasant pacing. Review the normal stills/export/critic sheets, especially at
tempo changes and the last word. Score, caption transcripts/translation, recipes,
retiming, general layers/styles and map/attachment/protection operations remain
gated for later slices.

## Mapped drum score (K5b2b2a)

Mapped `audio.drums` accepts 1..32 sections with explicit `from_beat`, `to_beat`,
`pattern` and optional static `gain_db` (-96..12). Ranges are half-open, nonempty
and on the exact quarter-beat grid in beat 0..1024. Patterns `four`, `drive`,
`half`, `build` retain their existing global 16-step phase, instrument gains and
k-parity hat pan. A section does not reset the pattern. All map tempos must be
<=600 BPM for this drum profile; seed is an integer in 0..2^31-1. At most 4096
quarter ticks and 4096 events may be scheduled across all sections, including
overlaps. Unknown fields (even `bass`/`pump`), empty/no-hit sections and bad grid
values refuse rather than falling through to a scalar-BPM/default path.

```json
"audio": {"target_lufs": -20, "drums": [
  {"from_beat": 0, "to_beat": 4, "pattern": "four", "gain_db": -3}
]}
```

Each onset uses exact cumulative clock seconds, multiplied by 48000 and rounded
once to the nearest sample, ties to even. Placement writes directly at that integer
sample; it never routes through a float seconds offset or a rounded video frame.
Picture uses its own nearest frame boundary, so audio/picture can differ by at most
half a video frame plus half a sample. No independently accumulated beat periods.
The scalar-BPM scheduler retains its previous arithmetic and output.

Kick/snare/hat are the existing seeded one-shots, with unchanged duration and
waveform. Kick/snare use the base seed; hats use base + absolute quarter index,
including across section/tempo changes. Tails may overlap and cross a section or
tempo boundary; there is no stretching, pitch change or automatic cut at to_beat.
Only the final output end truncates a tail. Every onset must lie inside the output;
an out-of-range onset refuses rather than being silently skipped. The section end
must also fit the rounded output-frame timeline. A clipped one-shot tail produces
a `check` warning; extend the timeline or change the section and review the ending.

`tempo_timing.score` in JSON check/render sidecars records sample rate/extent and
each event's exact beat/time, quarter index, integer sample/nearest frame, kind,
seed, gain, pan, full/mixed/clipped sample counts, and clock/tail policies. This is
a schedule/transport measurement, not a judgment that the music fits the picture.
Successful MCP `cutctl_render` receipts return complete JSON even above 60 KB,
with CLI check warnings preserved in `cli_warnings`; errors preserve diagnostic stderr. Use paths/normal job receipts when a
large schedule is unnecessary in the agent's context.

**All mapped timelines now have a 120-second maximum**, alongside the 10,000-frame
limit, including maps without drums. Three float32 stereo 48 kHz buses alone need
138.24 MB at that limit, with additional working copies during mastering; this is
a memory bound for the current local mixer, not a measured whole-process RSS claim.
Longer edits need a streamed-audio migration before the profile can expand.

Absolute music keeps its existing placement; mapped drums are added on the score
bus. The pad-chord extension below adds bounded harmony. Bass, pumping, music splices, score FX, source audio, other cue/clip
attachments and all OEP map apply remain refused. Clip-tail warnings and the usual
critic floor still apply. Listen to the actual mix and review the export: scheduling
and PCM/AAC alignment cannot establish musical taste, groove or how it sounds.

## Mapped pad chords (K5b2b2b1)

Mapped `audio.chords` now accepts a bounded supersaw-pad progression profile:

```json
"chords": [{"from_beat": 0, "to_beat": 6, "key": "C major",
            "progression": ["I", "IV", "V"], "beats_per_chord": 2,
            "instrument": "pad", "gain_db": -6, "pan": 0}]
```

All six timing/voice fields shown are required; gain defaults to -6 dB and pan to
0. Use canonical sharp note names `C`, `C#`, … `B` followed by ` major` or
` minor`, and one of `i`..`vii` or the uppercase equivalents. Numeral case keeps
the existing diatonic key semantics; it does not override chord quality.
This pad profile has no seventh/flat-altered numerals, key aliases, bass or pumping. The separate bell arpeggio profile is described below.

Section endpoints and `beats_per_chord` are quarter-grid quarter-note beats.
Progression starts at its section's `from_beat`, loops to `to_beat`, and resets
its numeral/seed phase on each loop: seed = edit seed + section index + numeral
index within the progression. A tempo change inside a held chord changes its
elapsed duration, not its pitches or oscillator tuning. Each full chord begins
and ends at independently rounded cumulative exact beat times in 48 kHz samples;
its length is the difference of those endpoints. The existing supersaw voice has
an explicit integer sample-count path so float duration multiplication cannot
truncate a sample. Legacy single-BPM voice/progression calls keep their old math.

The full chord is synthesised even when it crosses the section end, then clipped
to that half-open section. This preserves its full-length envelope rather than
inventing a shorter release. The section's final `min(2400, section_samples//4)`
samples receive the existing linear 1→0 fade, exactly once before gain/pan.
Clipped chord tails warn, including intentional partial progression endings.
Adjacent chords remain separate voices; overlapping sections add in authored
order. Drums, pad harmony and absolute music share the score bus normally.

Limits: 1..8 sections, 1..8 triad numerals/progression, at most 128 total chord
events; `beats_per_chord` .25..64, section endpoints within beat 0..1024;
1..384,000 samples per full chord (8 s), at most 5,760,000 summed full samples
(120 s synthesis including overlaps/clipped tails); uint31 edit seed, finite
gain -96..12 dB and pan -1..1. The rounded **audio sample** section end must lie
inside the output; merely fitting its rounded picture frame is insufficient.
The whole mapped timeline still caps at 120 s / 10,000 frames. These are resource
bounds, not measured whole-system memory or latency guarantees.

`tempo_timing.chords` records each exact start/full-end beat and second, integer
sample/full/mixed/clipped lengths, MIDI pitches, seed/loop index/gain/pan and
section fade extent. Check/CLI/MCP/sidecar expose the same plan; doctor labels
its fixture event health separately from musical quality. Human listening and
harmony/mix acceptance remain necessary. Other score/cue, caption/recipe and
map-operation paths retain their positive gates.

References: [Fraction exact arithmetic](https://docs.python.org/3/library/fractions.html),
[NumPy integer arange and float-step caveats](https://numpy.org/doc/stable/reference/generated/numpy.arange.html).
No new dependency or download.

### Mapped bell and pluck arpeggios

Set `instrument: "bell"` or `"pluck"` on a mapped chord section. Use 0.5–8
`beats_per_chord` in half-beat increments. The receipt lists each eighth-note
onset with its exact cumulative 48 kHz sample index and MIDI note, including
onsets on opposite sides of a tempo change. Tails are at most one second and
clip at the chord or section end; the existing section fade still applies.
Use the usual `studio check --json` and draft-render paths. The pluck excitation seed is section- and note-local. The mapped
profile still refuses pump, bass, and map mutations.
