# Independent audio: guarded J/L cuts

B1 uses the existing absolute `audio.clips` adapter. Picture stays on its
sequential shot track; location audio may start before a cut or continue after
it. This is a bounded implemented adapter for the [B0 design](../protocol/MULTITRACK.md),
not a migration to a new general track schema. The same bounded PCM clip
fields can also be authored in a [two-picture-track edit](picture-tracks.md)
and rendered directly. The guarded operations below are for shot-based edits.

Use explicit migrated entity IDs, muted plain source cuts, matching CFR source
and timeline rates, and stereo PCM16 48 kHz WAV audio. The timeline is at most
120 seconds, at most eight audio clips, each source WAV at most 120 seconds.
Canvas dimensions are even, each at most 1920 and at most 2,073,600 pixels.
Integer FPS must divide 48000. Every audio interval must fit both its source
and the project: no implicit clipping, snapping or extension. Audio additions
sum on the location bus; static gain is -96 through 24 dB, clip-edge fades
0 through 0.1 seconds. The existing default fade is 0.012 seconds.

1. Run `./studio check edit.json` and obtain the current revision digest from
   `./studio revision edit.json`. Use `./studio capabilities` to discover the
   exact operation schema and conditions.
2. Write an `oep.ops/0.2` batch with `base_revision` and the following operation.
   At 25 fps this places source frames `[20,70)` at timeline frames `[28,78)`,
   crossing the example picture cut at frame 40:

```json
{
  "op": "audio_clip_edit", "target": "dialog",
  "timeline_start": {"value": 28, "rate": {"num": 25, "den": 1}},
  "source_start": {"value": 20, "rate": {"num": 25, "den": 1}},
  "duration": {"value": 50, "rate": {"num": 25, "den": 1}},
  "gain_db": -3, "fade_s": 0.012
}
```

3. Run `./studio apply edit.json batch.json --dry-run`, then without
   `--dry-run`. Inspect the receipt: audio changed, picture ranges and project
   duration did not. Render a draft, inspect it and run the critic before use.
   `./studio undo edit.json --help` describes guarded exact-byte undo.

`audio_clip_insert` takes the same range fields plus a source dictionary key and
a unique `operation_id`, and derives a stable cue ID. `audio_clip_remove` takes
the existing clip ID. Edit replaces all three range values explicitly; gain
and fade stay unchanged when omitted. Reusing retired/request identities
refuses. These operations cannot mix with picture operations in one batch.
CAS, KEEP/questions, whole-document checks, source digest rechecks, journal and
undo use the existing transaction kernel. Missing/changed media refuses.

Canonical interchange with these clips uses `oep.otio/0.2` and the named
`independent-pcm-clips-v1` profile, one audio track per clip with explicit
leading/trailing gaps to the project end. Documents without independent clips
retain the original `oep.otio/0.1` representation. Use the existing interchange
export and independent `execute` commands (see `./studio --help`); the new
executor also writes `<output>.pcm.wav`, stereo float32 48 kHz mixed audio
before loudness mastering, with a digest in its report. Either output already
existing refuses. Publication of the pair is not an atomic two-file operation.
The C0 foreign importer and old OTIO mutation profile refuse this new profile.

The two executors are checked against literal source samples, fades, zeros,
picture frame counts and cut boundaries in `lib/tests/test_audio_clip_edits.py`. AAC comparison
uses waveform correlation, since it is lossy. These measurements do not verify
dialogue usefulness, human listening, arbitrary source codecs, linking, ripple
scope, pan/bus DSP, retime, shot-relative audio, tempo maps or sample-grid cuts
between video frames. Those remain outside this mutation profile.
