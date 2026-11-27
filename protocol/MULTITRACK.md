# B0: multi-track time and migration contract

Status: **informative design, not an accepted edit/operation schema**, 2026-11-25.
This specifies the boundary for B1/B2 work. The bounded B1 adapter is now
implemented over existing absolute `audio.clips`; see
[independent audio](../guides/independent-audio.md) for its supported operations,
joint clock and canonical OTIO 0.2 profile. The general design here adds no command, registry
capability, supported wire version, track renderer or automatic migration.
`studio.edit/1`, the current `oep.ops/0.2` profiles and their refusals keep working
unchanged. Do not submit the design examples to `studio apply`.

B2's [two-picture-track compiler](../guides/picture-tracks.md) uses a separate
input document and emits a new ordinary Studio edit plus source mapping. It
implements the flat picture gap and order rules below for matching CFR media.

## Time and ownership

Retain the [J0 exact-time contract](OEP.md#exact-time-ranges-and-quantization):
an integer `value` and reduced positive rational `rate: {num,den}` ticks/second,
meaning exactly `value * den / num` seconds. Value/rate bounds remain those in J0;
booleans, floating tick counts, zero rates and ambiguous clock domains refuse.
Each time names its timeline, source-video or source-audio clock. Timeline frame
rate, each source rate and the output sample rate are distinct. Decimal 29.97
must not silently become 30000/1001.

Ranges are `[start,end)` in one clock with positive duration. Instants are a
separate type, not zero-duration clips. Shared boundaries are stored once/reused;
durations are endpoint differences. A frame at `end` belongs to the next clip.
Source references bind a stable media identity, content digest and verified
available range; paths are locations, not identity. Repeated uses of one source
have distinct clip IDs. Every track, clip, gap, link group and attachment has a
stable ID and explicit owner; an array index is never an identity.

The first future mutation profile accepts only exact alignment on every affected
grid. Off-grid requests refuse before writes. At 25 fps, frame 10 is exactly
2/5 s and sample 19200 at 48 kHz. At 30000/1001 fps, one frame is 1601.6 samples:
a linked video/audio cut there is off the joint grid and refuses. Five frames
are exactly 8008 samples. Independent audio cuts may still land on their own
sample grid, and picture cuts on their own frame grid, when no linked constraint
requires a shared instant. An executor must advertise these restrictions.

No new implicit rounding policy: J0's **proposed** nearest conversion is ties away
from zero, while the implemented tempo-map profiles use cumulative ties-even.
Those are distinct clock profiles. Current operations require exact grids, so
neither policy authorizes a new lossy mutation. A future conversion adapter must
name its rule and report requested time, chosen frame/sample and signed error.
It must never re-round compiled tempo-map durations as if they were authored
scalar-BPM durations. Analysis floor/ceil windows are not mutation boundaries.

## Track and gap semantics

The baseline future model is one explicit project range starting at zero, one
video track first, then independent audio tracks. B2 may add a second picture
track after compositor conformance; nesting, transitions and same-track overlaps
remain separate capabilities. This document does not enable any of them.

Within a track, ordered clip/gap items cover its declared range without overlap
or an unexplained hole. Any empty interval is an explicit typed gap. Audio gaps
produce digital zero; video gaps contribute transparent picture, revealing lower
tracks. If all picture tracks are gaps, the declared canvas background is opaque
black. A black content clip is distinct from a gap. Initial tracks start at zero
and explicitly pad to the project end; no hidden preroll, inferred duration or
last-frame repetition. Nonzero external timecode remains source metadata until
an adapter supplies an exact origin map.

Video order is bottom-to-top painter order. Future alpha/colour-domain and
resampling rules must be named and verified before B2 is executable; a time
contract alone supplies none. Audio contributions add in stable track/item order
on the declared sample grid, with explicit gain/pan, bus routing and envelope
state. Preserve existing score/sfx/location/master meanings during any supported
migration; changing a track order, bus or fade can change output and is reported.
Track mute/lock/solo are explicit state, never inferred from display ordering.
Missing/unsupported state blocks migration rather than silently defaulting.

A source clip has a timeline range, selected source range and explicit supported
time map. The first adapter is forward, speed-one, verified matching CFR for
picture, and a declared sample mapping for audio. Source handles are hard
requirements, including any future transition handles. Missing media, VFR,
unknown origin, speed curves/reverse or undersized available ranges refuse until
a separately tested mapping exists. OTIO may represent unavailable handles;
Studio must not invent footage, freeze an endpoint or silently insert a gap.

## Links, attachments and guarded edits

A link group expresses an editorial relationship between clip IDs. It does not
force their starts/ends to coincide and does not itself define ripple scope.
J/L cuts require independent audio intervals/source offsets. Linking is not
ownership: each clip keeps its own track owner and clocks.

Keep J0's explicit shot/clip-local, timeline-locked and source-anchored attachment
clocks. Split/trim/move policies name whether an attachment moves, clips, splits,
continues state or refuses. State includes oscillator/envelope/DSP/animation
phase, caption grouping and source sampling. There is no automatic phase reset
at a newly created clip. Generated children remain read-only unless a distinct
materialization operation is implemented.

A future mutation names the affected tracks and ripple domain; unmentioned
tracks never move implicitly. Validate the **whole candidate**, including source
handles, every linked dependent, track locks, KEEP intervals/regions/questions,
planning references and output extent. Changes touching protected media refuse
unless the existing protection workflow explicitly permits them. Existing notes,
verdicts and render digests stay historical; migration does not rewrite their
anchors or pretend an old acceptance applies to new media. Stable IDs, lineage,
base-byte CAS, journaled atomic publication and byte-exact undo remain required.
Generic `set`, `move` or a raw JSON patch cannot bypass temporal/link policies.

## Worked J-cut (design values only)

At 25 fps/48 kHz, project duration is 2 s = 50 frames = 96000 samples. Assume
verified sources with enough picture/audio handles and matching origins:

| Item | Timeline range | Source selection |
|---|---|---|
| Picture A | frames [0,25) | A frames [0,25) |
| Picture B | frames [25,50) | B frames [5,30), i.e. [.2,1.2) s |
| Audio A | samples [0,38400) | A samples [0,38400) |
| Audio B | samples [38400,96000) | B samples [0,57600), i.e. [0,1.2) s |

B's voice starts at .8 s, .2 s before its picture. At timeline 1 s, both B tracks
refer to source .2 s (picture frame 5 / audio sample 9600). Extending the picture
boundary alone must not silently extend A's audio or trim B's lead. Current
Studio audio placements can express some such arrangements, but current v0.2
plain-cut operations do **not** promise independent multitrack J-cut mutation.

## Explicit migration and refusal matrix

Every mapping below is a future adapter requirement, **not a command available
today**. Current v0.2 load/apply/undo remains sequential. Future migration must be
an explicit reviewed candidate with base CAS, preserved authored IDs/bytes in
history, lineage and a per-construct loss manifest. No automatic load upgrade.

| Existing construct | Forward mapping requirement | Reverse/execution boundary |
|---|---|---|
| Plain speed-one verified CFR shot sequence | One video track; exact prefix-sum boundaries and source selections | Reversible only with one contiguous picture sequence and no independent timing losses |
| Static absolute music file | Explicit timeline-locked audio clip with original source offset/gain/fades and bus | Preserve existing placement/resampling; refuse if the sample/seek map cannot be proved |
| `keep_audio` / source `audio.clips` | Independent audio clip IDs, source/sample map and explicit video link/ownership | Existing plain-cut audio guards remain; refuse unsupported J/L edits rather than recouple |
| Synthetic drums/chords/SFX and bus DSP | Preserve authored generator/state/routing semantics as named extensions | No pretending these are source-linked media; refuse unsupported interchange, no automatic bake |
| Tempo maps / beat attachments | Preserve the named cumulative clock and compiled timing evidence | Initial migration refuses maps; no silent first-BPM or new-rounding fallback |
| Layers/panels/cutouts/grades | Preserve order, colour/alpha domain and parameter/phase ownership | A second track is not an equivalent layer by default; unsupported mapping refuses |
| Existing incoming dissolve / retimes | Require explicit handle/overlap/source-map adapter and conformance | No inference from OTIO structure or multi-track syntax; keep current bounded profiles |
| Captions/KEEP/questions/verdicts/briefs | Explicit dependency/clock mapping; retain original revision-bound evidence | Unresolved or ambiguous protection/planning mapping refuses; never re-anchor silently |
| Track gaps/overlaps/mute/locks/nesting | Typed semantics and declared executor capability | Current top-level `tracks` is rejected; no flatten, dummy-shot fill or generic-patch escape |

Loss manifests identify each construct by stable ID/pointer and classify exact
preservation, explicit measured conversion, retained-but-unexecutable metadata,
or refusal. Unsupported data cannot disappear under a blanket “round trip pass”.
Any proposed bake is a separate derivative action with provenance and approval
within its applicable workflow, never an automatic import/migration side effect.

## Evidence required before implementation claims

B1 needs independently authored J/L/source-offset, impulse/PCM, exact-grid and
fractional-grid refusal fixtures, KEEP/link/lock/no-write tests, atomic failure
and byte-undo proofs, plus a second executor. B2 adds explicit gap/alpha/order,
track duration and decoded-frame conformance. C0 imports only its declared cut
and audio-offset subset with per-construct losses, independent of this design;
unknown stacks/effects/handles refuse. Resolve persistence/visual tests stay M1/M2.
Schema expressiveness and passing numeric tests do not establish editorial quality.

References: [J0 design annex](OEP.md#draft-02-design-annex--proposed-not-implemented-j0),
[official OTIO time ranges](https://opentimelineio.readthedocs.io/en/v0.18.1/tutorials/time-ranges.html),
[official OTIO timeline structure](https://opentimelineio.readthedocs.io/en/v0.18.1/tutorials/otio-timeline-structure.html).
