# Open Edit Protocol — experimental v0.1 draft

Status: **experimental implementation draft**, for review. This specifies the existing
Studio slice, not an interoperable industry standard. OEP version strings name separate
contracts: `oep.ops/0.1`, `oep.diagnostics/0.1`, `oep.capabilities/0.1` and
`oep.otio/0.1`. `studio.edit/1` and Studio rendering features remain engine extensions.
The implemented transport is local CLI/MCP, with local files and advisory locks. There
is no remote-session, authenticated multi-user or distributed-transaction guarantee.
The [draft 0.2 design annex](#draft-02-design-annex--proposed-not-implemented-j0) records
future identity, attachment and timing contracts; it does not extend runtime support.

B1 adds a separate implemented canonical `oep.otio/0.2` profile for independent
PCM source-audio clips, without changing the old 0.1 representation. See the
[bounded adapter guide](../guides/independent-audio.md) and its joint-clock,
source-handle and no-link/ripple restrictions. The general B0 multi-track
design remains informative.

`oep.otio/0.4` adds constant-speed picture shots to the 0.1/0.2 profiles. A retimed
clip carries exactly one `LinearTimeWarp.1` effect (`time_scalar` 0.1 to 10), its
timeline length in `metadata.oep.frames`, and a `source_range` whose duration counts
timeline frames, as OTIO core does. Retimed shots are picture only (`keep_audio` false)
and cannot sit beside C1 dissolves; animated speed stays a Studio render feature. The
independent executor retimes with the renderer's own FFmpeg chain, so both show the same
source frames, including at fractional speeds (`lib/tests/test_retime_interchange.py`).
How Resolve reads this effect is measured separately (`tools/resolve_speed_probe.py`);
the offline Resolve handoff refuses speed until that measurement is recorded.

## Conformance and traceability

The numbered rows below are the only normative requirements in this draft. Each row
links an input/output schema, an exposed command, and an executable enforcing test.
Schema links specify data shape; tests and runtime code enforce semantics that JSON
Schema cannot express. `python3 tools/check_oep_spec.py` checks those references exist;
it does **not** prove the wording, test sufficiency, creative quality or external-engine
compatibility. Run `python3 -m unittest lib.tests.test_oep_protocol -q` for the cited behaviors.
CLI examples use `./studio` from the repository root. Links are repository-relative.

| ID | Requirement | Schema (shape) | Command | Enforcing test |
|---|---|---|---|---|
| N01 | A revision token MUST be `sha256:` followed by the SHA256 of the exact document bytes; formatting changes invalidate a prior operation base. | [batch base](../schemas/ops.schema.json#/properties/base_revision) | `studio revision` | [test](../lib/tests/test_protocol.py#SpecTests.test_byte_revision_and_batch_shape) |
| N02 | Identity migration MUST be explicit: preview is read-only, writing requires the current base revision, authored nested entities receive stable unique IDs, and load/check do not mint persisted IDs. | [shot identity](../schemas/edit.schema.json#/properties/shots) | `studio ids` | [test](../lib/tests/test_oep_protocol.py#OperationTests.test_explicit_ids_nested_generated_read_stability_and_pixels) |
| N03 | ID-bearing note anchors MUST follow matching shot identity through rename/reorder and MUST NOT fall back to a different ID with the old name. Legacy anchors without IDs retain name matching. | [notes envelope](../schemas/notes.schema.json) | `studio notes` | [test](../lib/tests/test_oep_protocol.py#OperationTests.test_note_identity_survives_rename_and_reorder) |
| N04 | Recipe-generated identity MUST derive reproducibly from its authored origin; generated layers are read-only operation targets, not authored array positions. | [layer shape](../schemas/edit.schema.json) | `studio check` | [test](../lib/tests/test_oep_protocol.py#OperationTests.test_recipe_identity_and_read_only_derived_pointers) |
| N05 | A batch MUST contain exactly `schema`, `base_revision` and 1–100 `ops`; unknown operation names, unsupported targets and nonfinite/out-of-range gain values refuse before document publication. | [batch](../schemas/ops.schema.json) | `studio apply` | [test](../lib/tests/test_protocol.py#SpecTests.test_byte_revision_and_batch_shape) |
| N06 | `gain` MUST set an absolute finite gain in [-96,24] dB on one existing authored `audio.sfx` cue ID (or the corresponding OTIO cue); it is not a relative delta or arbitrary JSON patch. | [gain](../schemas/ops.schema.json#/properties/ops/items/oneOf/0) | `studio apply` | [test](../lib/tests/test_oep_protocol.py#OperationTests.test_gain_undo_exact_dry_run_and_schemas) |
| N07 | Dry-run MUST validate without writing document, history, snapshots, locks, activity or caption caches. A returned proposed revision is not a committed head. | [diagnostics](../schemas/diagnostics.schema.json) | `studio apply` | [test](../lib/tests/test_oep_protocol.py#OperationTests.test_cli_dry_run_no_files_and_check_envelope) |
| N08 | Cooperating writers MUST check the base and validate the complete candidate under document/feedback locks; stale concurrent writers refuse. Publication uses durable snapshots, prepare, atomic document replacement and commit. | [operation input](../schemas/ops.schema.json) | `studio apply` | [test](../lib/tests/test_oep_protocol.py#OperationTests.test_concurrent_stale_writers_and_interrupted_commit) |
| N09 | Undo MUST guard the current head and restore the exact preimage bytes from the last eligible committed transaction; it refuses an unrelated externally edited head. | [diagnostics result](../schemas/diagnostics.schema.json) | `studio undo` | [test](../lib/tests/test_oep_protocol.py#OperationTests.test_external_head_and_feedback_refuse) |
| N10 | Recovery MUST commit a pending publication when the head equals its after digest, abort when it equals before, and refuse an unknown head by default. | [diagnostics result](../schemas/diagnostics.schema.json) | `studio recover` | [test](../lib/tests/test_oep_protocol.py#OperationTests.test_recovery_before_after_and_external_conflict) |
| N11 | Explicit recovery with `--abandon` MUST retain external document bytes while recording an abort for the interrupted transaction; it does not replay the operation. | [diagnostics result](../schemas/diagnostics.schema.json) | `studio recover --abandon` | [test](../lib/tests/test_oep_protocol.py#ReviewFixTests.test_abandon_recovers_after_external_edit) |
| N12 | Unanswered questions, exported active feedback snapshots, undo and every timing, audio or shot-independent change MUST stay blocked while any KEEP protection is open. A v0.2 visual change MAY proceed only when every change in the batch targets a shot that no open KEEP covers, placed with the render the note was made on; a KEEP that cannot be placed exactly blocks everything. The API provides no implicit override. | [operation input](../schemas/ops.schema.json) | `studio apply` | [test](../lib/tests/test_protocol.py#SpecTests.test_byte_revision_and_batch_shape), [snapshot](../lib/tests/test_oep_protocol.py#ConformanceTests.test_export_feedback_snapshot_and_schema_results), [scope](../lib/tests/test_keep_scope.py#KeepScopeTests.test_edit_inside_the_kept_shot_is_refused_and_names_the_note) |
| N13 | `trim` MUST use absolute integer source-frame start/duration with a positive rational rate equal to the integer timeline rate, positive duration and `ripple:true`; out-of-media ranges or dependent cues refuse. | [trim](../schemas/ops.schema.json#/properties/ops/items/oneOf/1) | `studio apply` | [test](../lib/tests/test_oep_protocol.py#ConformanceTests.test_unsupported_loss_source_identity_and_trim_bounds) |
| N14 | Source-linked export/execution MUST verify original source identity and refuse unsupported extensions instead of silently baking or dropping them. The independent executor consumes original ranges without invoking `studio.render`. | [diagnostics/loss result](../schemas/diagnostics.schema.json) | `studio execute` | [test](../lib/tests/test_oep_protocol.py#ConformanceTests.test_shared_cut_trim_gain_two_executors) |
| N15 | The shared fixture MUST produce its specified frame order/count/geometry and relative cue gain within its pixel/audio tolerances on both execution paths; encoded-byte or mastering equality is not required. | [operation shape](../schemas/ops.schema.json) | `studio execute` | [test](../lib/tests/test_oep_protocol.py#ConformanceTests.test_shared_cut_trim_gain_two_executors) |
| N16 | Diagnostics MUST retain `document`, `status`, `findings`, `unverified` and scoped `acceptance`; current acceptance is measured evidence only, never an agent's promotion to person approval. | [envelope](../schemas/diagnostics.schema.json) | `studio check --json` | [test](../lib/tests/test_oep_protocol.py#ConformanceTests.test_export_feedback_snapshot_and_schema_results) |
| N17 | Capability output MUST report trim as conditional/partial and distinguish support from runtime health; it does not claim full catalog interoperability. | [capabilities](../schemas/capabilities.schema.json) | `studio capabilities` | [test](../lib/tests/test_protocol.py#SpecTests.test_capability_schema_and_partial_support) |
| N18 | Preview proxies MUST remain opt-in for draft/stills; final and eval paths use original sources. Proxy pixels have separate matte-cache identity, while source audio and caption timing remain original. | [edit shape](../schemas/edit.schema.json) | `studio render --preview-proxy` | [CLI](../lib/tests/test_protocol.py#SpecTests.test_public_preview_cli), [mapping](../lib/tests/test_oep_protocol.py#ConformanceTests.test_proxy_captions_original_audio_and_matte_cache_separation) |

There is no complete OTIO subset JSON Schema; its canonical structural parser and tests
are the current validation authority. The capability schema describes only the emitted
slice, not complete catalog coverage or feature-combination support.

## Document, entities and revisions

A revision identifies one representation's raw file bytes. Studio JSON and an exported
OTIO document have different revisions even when their supported timelines are equivalent.
`ids` previews a deterministic migration proposal; `--write --base-revision TOKEN` persists
it. Missing IDs are legal for legacy reads. Valid provided IDs match
`^[A-Za-z][A-Za-z0-9_.:-]{0,127}$` and are globally unique among authored shots, nested
layers, effects and cues. Generated recipe/caption child IDs derive from their shot; they are not
new authored mutation targets. Arbitrary external writers can replace IDs; the local API
cannot guarantee identity across edits performed outside its boundary.

Name/index fallback is for legacy notes only. Exported sidecars carry identity; pre-migration
renders do not retroactively acquire it. Migration preserves IDs already present. The
current semantic operations have no ID-editing or arbitrary patch surface.

## Operations, source time and supported subset

```json
{"schema":"oep.ops/0.1","base_revision":"sha256:<64 lowercase hex digits>",
 "ops":[{"op":"gain","target":"cue_tone","gain_db":-6},
        {"op":"trim","target":"shot_b",
         "source_start":{"value":22,"rate":{"num":25,"den":1}},
         "duration":{"value":8,"rate":{"num":25,"den":1}},"ripple":true}]}
```

These are two sequential operations in one validated batch. Rational rate is frames per
second. Duration zero is allowed by the broad schema shape but rejected semantically.
No speed integration, caption, layer or effect retiming is inferred. Trim accepts only
plain sequential original-source clips: integer CFR matching the timeline, forward
speed one, static focus/location gain, external file SFX. Shots with attached cues cannot
be trimmed. The canonical source-linked parser rejects layers, effects, transitions,
recipes, BPM, synthetic SFX and other extensions. Existing planning sidecar conflicts
refuse; interchange export of planning-bearing projects is outside this bounded slice.
See `lib/interchange.py` for the exact whitelist and runtime media restrictions.

Cut is the sequential adjacency of source clips, not a new insert/move operation. New
assembly can be authored as a Studio document, but OEP v0.1 has no insert/move/remove API.

## Local transactions and recovery

`<edit>.history.jsonl` is append-only metadata. `<edit>.history/` stores content-addressed
before/after document snapshots; legacy journals with inline base64 snapshots remain
readable. Atomic replacement uses a temporary file in the same directory and fsync;
source document mode is preserved. The durability boundary assumes a filesystem honoring
those operations. Advisory locks serialize participating writers, not editors ignoring
them. Only the document participates in the transaction; notes and planning documents
are read as guards, not automatically rewritten or rolled back.

A prepare without commit/abort blocks new work until recovery. Before/after digest
comparison resolves known heads. `recover --abandon` preserves an externally edited
unknown head and records abort. Torn/corrupt journal lines refuse and are retained for
manual recovery; `--abandon` does not repair invalid JSON. Undo is a new journaled
transaction; there is no redo API, journal compaction or multi-document transaction.

## Media, color, loss and conformance

`oep.otio/0.1` is a deliberately canonical `Timeline.1`/`Stack.1`/`Track.1`/`Clip.1`
JSON subset with local original file URIs, `RationalTime.1` ranges and namespaced source
SHA256, canvas, cue gain and association metadata. It is not general OTIO import support.
The source checks cover a supported one-packet-per-frame codec subset, square pixels,
zero-origin CFR timestamps and right-angle rotation. The executor accepts 8-bit SDR and
outputs lossy H.264/AAC. It makes no HDR, 10-bit, managed-color, arbitrary VFR, bit-exact
pixel or identical-mastering promise. Proxy creation separately supports specified
10-bit SDR inputs for explicitly degraded 8-bit previews.

`protocol/fixtures/cut-trim-gain.json` defines generated 25 fps frame-coded media, 440 Hz
location audio and an 880 Hz file cue. Both paths execute the same gain/trim semantics
from their own revisions. Its test checks the expected 18 source frames, dimensions,
maximum pixel error and relative tone gain. This is one narrow engine-independence proof;
it does not establish portability of Studio effects or general editing quality.

## Evidence, feedback and capabilities

`check --json` validates documents without a render. `critic --json` wraps sampled export
measurements; its legacy report remains unchanged. Findings have codes/severity/messages.
`status:ok` means no error finding in that envelope's scope. `unverified` records limits;
acceptance names actor, method, scope and revision. The schema currently permits only
`measured`, not `model-inspected` or `person-accepted`. There is no cryptographic provenance
or authenticated human-signoff channel in this slice.

KEEP guards are conservative because mastering can affect the whole mix. An exported
feedback snapshot blocks creative operations if it contains active protections/questions;
it is a snapshot, not live synchronization to the source project's later feedback.
Operation diagnostics are not conversation notes. Notes keep their own store/schema.

`capabilities` declares native, partial, baked or unsupported behavior plus conditions.
Runtime Vision/VideoToolbox health starts unprobed; supported feature names do not imply
healthy hardware. Resolve export contains baked finished shots and is not the second
engine. There is no complete catalog-fidelity manifest or automatic client routing.

## Transports and future work (informative)

The CLI reads JSON files and emits JSON envelopes; errors use nonzero exit status. MCP
wrappers invoke the same CLI rather than a second mutation implementation. Tools such as
`studio guide protocol`, `studio notes --agent-json` and explicit output flags let clients
choose presentation without suppressing mandatory verification. A smaller context budget
is not evidence of a passed render.

Future proposals include version negotiation, remote sessions, stronger source/media
contracts, insert/move semantics, broader diagnostics and capability schemas, authenticated
acceptance, cross-engine fixtures, deterministic model baselines and a shared render graph
before GPU/WebGPU implementations. None of these is part of v0.1 conformance.

## B0 multi-track design boundary

The [B0 rational-time/track/migration contract](MULTITRACK.md) is informative
future design only. It does not add accepted schemas, multitrack commands or
operation capabilities. Current v0.2 profiles and explicit refusals are unchanged.

## Draft 0.2 design annex — proposed, not implemented (J0)

Status: **design contract for later slices**, 2026-11-21. This annex is informative;
it does not add normative requirements to N01–N18, an accepted input schema, a wire
version, or a supported command. J1/J2a now implement the bounded Studio visual and plain-cut profiles described in
[the operation guide](../guides/protocol.md#j1-authored-visual-profile-v02-partial) and
[its generated schema](../schemas/ops-v0.2.schema.json). Only that registered subset accepts
`oep.ops/0.2`; other operations and combinations below remain proposals and refuse.
The examples describe intended semantics, not JSON that can be submitted today.
A future implementation gets a versioned schema, capability conditions, refusal/no-write
fixtures and measured postconditions before any part is promoted to conformance.

### Entity identity and lineage

The proposed authored entity set includes sources, shots, nested layers/groups, shot
`fx` and `post` effects, audio cues/clips, caption tracks and authored caption segments.
The schema for each supported kind decides which nodes are entities; numeric/vector
components and animation samples are values, not independently addressable entities.
J1 adds authored effect IDs to the Studio schema and explicit migration; the v0.1
operation batch still does not support addressing an effect by ID. A source's ID is stable identity; its content digest is
separate provenance. Names, source-map keys and array indices are display/location data.

Use the existing ID grammar and document-wide uniqueness across entity kinds. An ID
belongs to the entity for its lifetime and does not change on rename, reorder, slip,
parameter edits or reparenting. Changing the media behind a source ID is an explicit
replace/relink operation with source revalidation, not a harmless text edit. A removed
ID is retired in that lineage; ordinary insert does not recycle it. Exact undo can
restore the previous bytes and therefore the original entity IDs.

Migration remains explicit and guarded by the byte revision. A preview does not write;
a committed migration preserves valid existing IDs, assigns only missing authored IDs,
and rejects duplicates. Load, check, discovery and render do not persist new IDs.
Legacy name/index lookup stays confined to the legacy reader: a missing ID-bearing
target never falls back to a different entity at the old index/name. Earlier exports
and person feedback are historical evidence; migration does not rewrite their anchors.

New entities use a caller-supplied valid unused ID or deterministic operation lineage.
The proposed derivation is `kind_` plus the lowercase SHA256 hex of the UTF-8 compact
JSON array `["oep.identity/0.2", operation_id, origin_id, role]`, with ASCII escaping and
no insignificant whitespace. `kind` is a fixed registered ASCII kind token; `role` is
a registered role string or an explicitly enumerated child path. Operation IDs are
stable caller request IDs, distinct from entity IDs and transaction journal IDs.
Repeating a dry-run with the same base, operation ID and inputs yields the same IDs;
a different base still needs ordinary compare-and-swap validation. An existing derived
ID is a conflict, not permission to overwrite or append a random suffix. Request IDs
are not by themselves an implemented retry/idempotency API.

For a split, the left surviving shot keeps its ID; the right shot derives an ID with
the original shot as origin and role `split.right`. A wholly left/right child keeps
its ID when moved to its one surviving owner. When a supported child is actually
cloned across the boundary, its left fragment keeps its ID and its right fragment
uses that child's original ID and role `split.right`. Parent/target references are
remapped consistently in the staged candidate. An inserted entity's default role is
`insert`; nested children use registered stable child roles, never their later array
position. Empty split fragments, collisions or unresolved dependencies refuse.

Recipe-generated and automatically expanded caption children remain derived, read-only
entities. IDs derive from the authored origin plus stable expansion roles, not a fresh
random ID on each read. Editing their authored origin is supported only where declared;
editing an expansion's transient array position is not. Materializing generated output
would be a distinct future operation with an explicit identity/ownership migration.

Lineage records old/new IDs, parent changes, source/time mappings and the responsible
operation. It supports review of history; it does not silently move a person's note or
acceptance to new media. Old notes remain bound to the revision they reviewed. Existing
KEEP/question guards still block protected creative changes; a split is no bypass.

### Attachment policy: ownership and clock are separate

Every supported temporal attachment has an owner, a clock domain and an interval or
instant. Nesting alone is not a complete timing policy. The proposed clocks are:

| Clock | Meaning | Structural-edit policy |
|---|---|---|
| Shot-local | Offset from its owning shot's start on the edit grid | Moves with that shot. A split partitions/remaps only explicitly supported attachment kinds. |
| Timeline-locked | Absolute edit time, independent of shot order | Remains at that absolute time during ripple/reorder. If the new edit cannot contain it, refuse unless the operation explicitly declares a supported adjustment. |
| Source-anchored | Source ID plus exact source time/range and a declared shot association | Recompute placement through the supported shot source map. Out-of-selection, duplicated or ambiguous mappings need an explicit supported policy; otherwise refuse. |

An instant is distinct from a zero-duration interval. Instants on a split boundary
belong to the right shot, preventing duplicate cue triggers. A bounded attachment is
half-open. Splitting a continuous interval is allowed only when its kind declares
clipping and state-continuation semantics: reset animation/envelope phase is not an
acceptable accidental consequence. An audio tail, caption, animated effect and still
image layer need different policies; being representable as JSON does not establish
support. Ownership references are updated together with interval changes.

Legacy defaults come from the existing field/reader contract: e.g. an `audio.sfx` cue
with `shot` and `frame` is shot-local. Absence of the new policy does not reinterpret
existing caption or audio fields as a new clock. A future explicit migration records
the known legacy interpretation; ambiguous combinations refuse. A default for a newly
supported attachment kind is declared in its registry/schema and shown in dry-run.
Unknown clocks, unsupported attachments, generated children and unhandled dependencies
refuse rather than being dropped, duplicated or re-anchored by guesswork.

Worked split: a 20-frame shot at 25 fps is split at local frame 8. A clip-safe local
caption interval `[6,12)` becomes left `[6,8)` and right `[0,4)` with the identity rules
above; the same words are neither doubled at frame 8 nor lost. A local impulse at
frame 8 becomes right frame 0 only. A timeline-locked cue at global frame 10 stays at
10 because this split preserves total duration. This example specifies a later supported
attachment behavior; the first plain-cut operation profile can and should refuse the
caption/cue case until corresponding conformance fixtures exist. For an animated layer,
clipping also requires preserving evaluation phase; until defined and tested, refuse.

### Exact time, ranges and quantization

The proposed boundary type retains integer `value` plus positive integer rational
`rate: {num, den}` in ticks per second. Its exact time is `value * den / num` seconds.
Rates are reduced by their greatest common divisor; zero, negative or nonfinite rates
are invalid. Proposed wire bounds are `abs(value) <= 2^53-1` and `1 <= num,den <= 10^9`,
so integer fields remain exact for ordinary JSON clients. Intermediates use exact checked
arithmetic; an executor reports/refuses its resource or overflow limit rather than wrapping
or falling back to binary floating point. Those limits belong in operation discovery.
The clock/source context is explicit: 10 source frames and 10 timeline frames are not
interchangeable merely because both values are 10.

Timeline rate, source rate and audio sample rate are distinct. At `30000/1001` fps,
one frame is exactly `1001/30000` seconds, not a rounded `0.033` seconds. At 25 fps,
frame 10 is exactly `2/5` seconds; at 48 kHz that boundary is sample 19200. Integer
frame indices and sample indices are preferred at their respective boundaries. Existing
Studio seconds/BPM fields keep their current meaning until an explicit migration or
supported adapter defines exact conversion; the annex does not change their parser.

All ranges are `[start,end)`, with duration `end-start` in one declared clock. Adjacent
shots share one boundary value. Zero/negative-duration shots and empty split results
refuse; an event instant has its own type. At a boundary, the outgoing last frame is
`end-1` and the next frame starts the incoming shot. Splitting never adds a duplicate
boundary frame, a transition overlap or an audio sample by treating both ends inclusive.

Do calculations with exact rationals, compose source/time maps first, and quantize once
at the declared output grid. The proposed nearest conversion rounds ties away from
zero (e.g. a half frame becomes +1; a negative half frame becomes -1). Shared boundaries
use the same converted value for both neighbours; durations are differences of those
boundaries, not independently rounded quantities. Python's ties-to-even `round` is not
this policy. A measured covering window may use floor/ceil, but is labelled an analysis
window, not silently substituted for mutation boundaries.

Initial editing operations require exact grid alignment and refuse off-grid input.
Any later operation permitting conversion declares it explicitly and reports the exact
requested value, chosen frame/sample and error in dry-run. It does not repeatedly
round after each intermediate edit. Fractional/VFR timestamps, speed integration,
reverse maps and curve discontinuities stay unsupported until their mapping and sample
selection rules are specified and tested. A rational time syntax alone does not imply
that the existing integer-CFR executor supports these cases.

### Source handles and the first editorial profile

A source handle is verified available media before/after the selected range, identified
by source ID, content digest, rate, decoded span and stream timing contract. Handles are
measured against originals, not preview length, a filename or a stale probe. A source
map defines which original samples produce the shot; source geometry/rotation and audio
association are explicit provenance too. Synthetic/still/hold media have separate rules,
not fictional unlimited moving-media handles. Unknown duration/timestamps or a changed
source identity refuse operations that need unverified handles.

The first J2a profile is deliberately narrow: plain original-source cuts, matching
integer CFR/timeline rate, forward constant speed one, no curves, transition overlap,
generated visuals or unsupported attachments. It implements one operation family at a
time under J1's transaction/protection mechanism. Until its fixtures pass, the following
are intended semantics, not available operations:

- `split`: preserve source samples and total duration, creating two nonempty shots.
- `slip`: preserve timeline start/duration; offset both source boundaries by the same
  exact delta; refuse insufficient handles or unsupported dependent mappings.
- Ripple `trim`: specify absolute source start and duration; shift later sequential
  shots by the exact duration delta; report all affected ranges/dependencies.
- `ripple_delete`: remove a whole shot, close its duration, retire its IDs, and refuse
  dangling references or protected/dependent material without an explicit supported rule.

Worked source split: original source range `[10,30)` at 25 fps has 20 frames. Split at
local 8 yields left `[10,18)` (8 frames) and right `[18,30)` (12 frames). Concatenating
those source samples gives exactly 10 through 29 once each. A slip of +2 yields
`[12,32)` with unchanged 20-frame timeline duration and needs source media through frame
31; it does not extend the timeline to 32. Ripple trim from 20 to 15 frames moves every
later shot start earlier by 5; timeline-locked attachments keep their absolute times
and can therefore make the candidate invalid, which is a refusal rather than an implicit
policy change. Source audio follows the supported exact sample map; unsupported tails,
stretching and pitch treatment refuse, not silent muting or a different tempo.

### Limits of sequential shots and publication

The first profile is one ordered video sequence. Shot starts are prefix sums of positive
durations. It cannot express an unowned gap, arbitrary overlap, independent multitrack
video, arbitrary NLE track locks, or a non-ripple trim that leaves a hole. An explicitly
authored background shot is content, not a hidden gap inserted to make an operation pass.
Existing Studio transitions/layers are extensions; their presence is not evidence that
J2a can preserve them. `roll`/`slide` and transitions need separate contracts for adjacent
handle consumption and total duration; retiming needs J3 curve and audio rules first.
Unsupported combinations return a scoped diagnostic before publication or media work.

The staged transaction validates the entire candidate, not each operation in isolation.
Operation discovery is registry-generated and states entity kinds, permitted non-temporal
leaves, value types, clocks, attachment handling and source/runtime conditions. Generic
`set` is for those allowed leaves; it cannot bypass semantic timing, identity, ownership
or source changes. `insert/remove/move` use typed entities and sibling IDs, never a fragile
array-index patch. Planning/brief references and feedback are dependencies too; a final
candidate does not discard them merely to pass validation. Repair of an invalid starting
document needs an explicit repair contract and a fully valid final candidate.

Dry-run reports resolved IDs, before/after values, source/time maps, quantization, all
affected ranges, attachment decisions and unsupported conditions, without publication.
Commit checks the byte base and feedback protections under the same locks, durably
journals the exact before/after snapshots and publishes atomically. Interrupted/foreign
heads keep the existing fail-closed recovery behavior; undo restores exact bytes under
its current-head guard. There is no promised atomic transaction over media, feedback,
planning sidecars and multiple project files. Person verdicts are never manufactured by
successful validation or inherited automatically by a new revision.

Promotion gate: J1/J4a first demonstrate candidate atomicity, stale/conflict/no-write
refusals, crash recovery and exact undo; each J2a family adds source-handle, identity,
attachment-refusal and decoded frame/audio postconditions. J5 advertises only that tested
subset. Further entities, clocks, curve mappings and cross-engine support remain explicit
future slices rather than capabilities inferred from this document.


J4a implementation evidence for J1's bounded profile is available through
`python3 tools/check_j1_conformance.py --out REPORT.json`, using
[the literal fixture](fixtures/j1-visual.json) and
[the executable controls](../lib/tests/test_operation_conformance.py). It records fixture identity,
per-case outcomes and limitations; it does not promote the rest of this annex to
implemented behavior or certify another engine. Existing N01–N18 tests remain the
v0.1 conformance guard.


J2a now implements the declared standalone plain-cut subset in the same v0.2
registry: [support/refusal conditions](../guides/protocol.md#j2a-plain-cut-editorial-profile-v02-partial),
[literal source-range fixture](fixtures/j2a-cuts.json), and
[decoded frame/audio controls](../lib/tests/test_plain_cuts.py). The first split profile
refuses retained source audio; attachment/feedback/planning retiming remains unsupported.
This does not implement the broader source/clock/curve contracts proposed above.


O1 adds a separate [scoped person-verdict record](../schemas/verdict.schema.json) and
[review-surface workflow](../guides/review.md#scoped-person-verdicts). It does not add
human approval to the diagnostics acceptance enum or override the critic. UI provenance
is local evidence, not authentication; CLI/MCP expose read-only verdict context only.
New revisions keep historical verdicts stale. Broader attachment/split re-anchoring
remains unsupported and fails closed in J2a.

### Informative Studio sparse-value extension: version 1 (J3a)

This is an implemented Studio JSON value extension, not a new OEP operation or an
interchange conformance claim. The wrapper is exactly `{"curve": {"version": 1,
"clock": "local_frame", "keys": [...]}}`. A key has integer `frame`, scalar numeric
`value`, and optional `interp` (`linear` or `hold`, default linear). There are 1..256
keys; frame indices are strictly increasing and unique, 0..10,000,000; values are
finite in [-1e12,1e12]. Mixed legacy/curve wrappers, discrete values and splines refuse.

The evaluator uses its owner-local frame index, without normalizing to duration,
changing global phase or inferring seconds. The left key owns each half-open segment;
at the right boundary the next key’s value takes effect. Outside the key span the
nearest endpoint holds. A constant curve can be collapsed only when every key value
is equal. Numeric pairs use the existing array-of-values representation.

This extension does not authorize generic compound `set`, procedural-to-curve
conversion, arbitrary keyframe edits, temporal splitting or transition changes. Existing bounded
operation profiles continue refusing unsupported animated dependencies. J3b separately
registers the bounded grade mutation targets/fields; J3c semantic wrappers reuse the transaction
kernel. Split/trim support needs a separately proven local-clock/phase mapping. See
`guides/motion-graphics.md` for authored examples and field-compatibility limits.

### J3d Studio incoming dissolve extension (partial)

`transition_edit` is a separate transition-only operation profile, over the J1
transaction and J2a original-source proof. It names the incoming shot `target` and
the expected immediate `previous` shot ID; stale adjacency refuses. `transition`
is exactly `{"type":"dissolve","frames":n}` or null to remove an existing
supported dissolve. An absent transition cannot be removed. Only explicit lengths
1..48 are accepted. Unknown/implicit transition forms refuse rather than convert.

For outgoing A of nominal length a at source start x, incoming B at timeline
boundary t and source start y, the composite occupies half-open [t,t+n). At local
i in 0..n-1, A samples x+a+i, B samples y+i, and linear blend progress is
(i+1)/(n+1). The frames immediately before t and at t+n remain pure A and B.
The cut t, nominal shot lengths, subsequent starts, IDs and total duration do not
move. There is no incoming pre-roll and no duration-consuming overlap. Require
n <= B nominal length and x+a+n <= A available original source frames; no clipped
transition, frozen last frame or black fallback. Two adjacent boundary tails are
bounded to 256 MiB RGB at the unscaled canvas; masks/effects are outside this profile.

The entire document, after stripping only these supported transitions, must satisfy
J2a's integer-CFR forward speed-one plain-cut proof (including canonical in_s,
source identity, sidecar and attachment refusals). No animation phase migration,
layer/effect extension, captions, planning or temporal feedback remapping is claimed.
Cut location audio retains its nominal source ranges and existing cut-edge fades;
no outgoing audio tail or crossfade is added. Source digests are rechecked before
publication. Receipt `source_maps_changed` includes changed picture transition
sampling/composition, while duration/audio flags reflect nominal cut timing. Both
owner IDs, affected timeline range and before/after source-composite ranges are
recorded. Global KEEP/question protections, CAS, staged validation, journal and
byte-exact undo are unchanged; mixed visual/editorial/transition batches refuse.

This is a Studio-specific incoming-only dissolve; it does not advertise OTIO or
Resolve transition interchange. [OTIO's transition model](https://opentimelineio.readthedocs.io/en/v0.17.0/tutorials/otio-timeline-structure.html)
also distinguishes transition overlap from track duration but permits other offset
arrangements; conversion needs a separately verified mapping.

### J2b1 roll extension (partial)

A `roll` request identifies incoming target B and expected previous A. An exact
reduced rational delta at the timeline rate moves the boundary: for positive d,
A.frames += d, B.source_start += d, B.frames -= d. Negative d reverses this move.
Both lengths remain positive, A's source start and B's source end are unchanged,
and original handles are re-proven with the same J2a source model. Pair/total
duration, later timeline positions, entity IDs and all other authored fields stay
fixed. Zero delta is identity. Missing/stale adjacency, off-grid time, unsupported
source/shot dependencies and insufficient handles refuse before publication.

The entire J2a plain-cut eligibility and J1 transaction/protection/undo contracts
apply. Retained location audio uses the new source ranges with the renderer's
existing per-clip fades; no new pitch/stretch/crossfade or continuity claim.
Receipts expose both affected owners and prior authored states plus exact before/
after ranges and source proofs. This does not advertise slide, speed or transition
editing through the roll operation. `protocol/fixtures/j2b1-roll.json` is the literal
range oracle; decoded frame/PCM checks live in `lib/tests/test_roll_edits.py`.

### J2b2 slide extension (partial)

`slide` names middle target B and its expected immediate `previous` A and `next` C.
For exact reduced-rational delta d at the timeline rate, A.frames += d,
C.source_start += d and C.frames -= d. Positive d shifts B later, negative earlier.
B remains unchanged as an authored shot, including source selection and duration.
A start and C end stay fixed; pair of compensating neighbour durations, the
three-shot/total duration and later timeline positions are unchanged. Both outer
shots must stay nonempty within verified original handles. Zero delta does not
author default fields.

J2a plain-cut eligibility and J1 transaction/protection/undo/source-proof rules
apply. Location audio follows these ranges and shifted cuts with existing clip-edge
fades. No stretch/pitch/crossfade or audio continuity is implied. The receipt names
all three affected owners and prior authored states plus exact before/after ranges.
`protocol/fixtures/j2b2-slide.json` independently fixes positive/negative/identity
range expectations; `lib/tests/test_slide_edits.py` checks middle invariance, decoded pictures,
PCM, subsequent cuts, refusals/no-write, CLI/MCP and undo.

### J2b3 constant sampled retime extension (partial)

`speed` names an authored source shot, a reduced dyadic positive num/den speed
(denominator 1/2/4/8/16, speed 1/16..16), an explicit reduced-rational output
duration at the timeline rate, and `audio_policy: require-muted-target`. It writes
a one-key constant version-1 sparse local-frame speed. For output i, source
offset is floor(i*p/q); bounded dyadic steps are exactly representable by the
existing cumulative sampler. Source start stays fixed, required source extent is
floor((n-1)*p/q)+1, and subsequent starts ripple by the explicit length difference.

A separate internal proof view uses this decoded source extent for J2a's original-
source/CFR/handle proof, then restores authored output lengths in its returned
model. It never publishes or interchanges a fictitious timeline. Receipts record
output/source ranges, source proofs and exact sampling formula/count/first/last/
index digest; `samples_changed` reflects sequence equality. Source-map impact also
conservatively includes speed representation changes. No source sample may rely
on EOF freezing. Each shot has at most 10,000 output / 100,000 decoded frames, and
source start must be exactly on-grid after the current decoder's `%g` formatting.

The target must already be muted. Other plain speed-one shots may keep their
audio, moving with output duration. No implicit speech loss, pitch/stretch, flow,
blend, scalar non-one clock conversion, varying/procedural speed or attachment
phase migration is supported. Existing generated constants may be edited again
(including speed 1). J1 publication/protection/undo and J2a dependency/source proof
contracts apply; only retime operations mix within this profile. Literal sample
oracles: `protocol/fixtures/j2b3-speed.json`; actual raw/encoded/PCM/guard checks:
`lib/tests/test_speed_edits.py`.

[FFmpeg's filter reference](https://ffmpeg.org/ffmpeg-filters.html) documents timestamp
and audio-tempo operations separately; this profile uses neither for target audio.
[OTIO's time-warp schema](https://github.com/AcademySoftwareFoundation/OpenTimelineIO/blob/main/docs/tutorials/otio-serialized-schema.md)
similarly distinguishes rate from item duration; no time-warp interchange is claimed.

### J2b4 sparse sampled-speed extension (partial)

`speed_curve` provides a complete v1 sparse local-frame speed, explicit output
duration and `audio_policy: require-muted-target`, with required
`phase_policy: replace-from-local-zero`. First key is frame 0; all sorted unique
keys lie in [0,n). Values are positive dyadic multiples of 1/16 in [1/16,16],
up to 256 linear/hold keys. The independent source-coordinate oracle uses exact
Fraction arithmetic: S_0=0, S_(i+1)=S_i+v(i), selected source offset floor(S_i).
This is a discrete left-sampled sum. A continuous integral is a different mapping.

Require every index to equal the existing renderer sampler; a float/epsilon
rounding discrepancy refuses rather than modifies renderer math or source phase.
Source start is fixed and output duration remains an explicit choice. The J2b3
source-handle view, bounds, exact seek-time adapter, muted target, original proof,
source revalidation and J1 protection/transaction/undo rules apply. Local phase is
independent of timeline position/FPS; output duration never rescales authored keys.
No split/trim phase migration, scalar non-one/procedural conversion, audio retime,
flow/blend or attachment migration is advertised. Old constant `speed` cannot
overwrite a varying curve; explicit replacement by one constant key uses this new
operation and its phase policy.

Receipts include phase policy, integration description, source/output intervals
and the digest of exact absolute sampled indices. Literal oracles in
`protocol/fixtures/j2b4-speed-curves.json` cover linear, hold, fractional-interior
and boundary cases. `lib/tests/test_speed_curves.py` also checks actual raw/encoded frames,
near-EOF slow sampling, later PCM placement, refusal/atomicity/source drift, real
CLI/confined MCP, replacement/undo and injected sampler mismatch. This nonlinear
profile is Studio-specific; [OTIO's time-warp schema](https://opentimelineio.readthedocs.io/en/latest/tutorials/otio-serialized-schema.html)
is background for separating rate and duration, not a claimed interchange mapping.

### I0 quiet-range excise extension (partial)

`oep.ops/0.2` now registers a source-SHA-pinned strict interior `excise`, requiring
explicit clip-edge-fade audio policy, two nonempty retained spans, exact frame-grid
ranges and deterministic right identity. This does not relax legacy split, source
proof, feedback, planning, candidate CAS/journal or undo guards.
[The implemented workflow](../guides/talking-head.md) is acoustic proposal/explicit
selection/audition/commit only, not automatic speech/filler decisions or B0/B1
multitrack migration.
