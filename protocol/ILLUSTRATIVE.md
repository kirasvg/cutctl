# OEP working slice (experimental, informative)

This illustrates the implemented slice; it is not the final normative OEP spec.
The implemented-slice draft is now `OEP.md`; it remains experimental. CLI files and MCP use the same implementation.
The contracts distinguish document identity, semantic operations, execution, evidence,
feedback and capability support. Studio-only effects remain extensions.

## Identity and guarded operations

`studio revision EDIT` returns `sha256:` of the exact document bytes. `studio ids EDIT`
previews deterministic IDs. Persist with `--write --base-revision sha256:…`. Loading,
checking and rendering never initialize IDs or rewrite the edit. Legacy documents remain
valid; migration is the boundary before ID anchoring. Authored shots, nested layers and
sound cues have globally unique IDs; generated recipe/caption layers derive identity
from their authored shot. IDs survive rename/reorder by callers; arbitrary external
rewrites can still replace them. Operation APIs cannot edit IDs.

```
studio apply EDIT batch.json --dry-run
studio apply EDIT batch.json
studio undo EDIT --base-revision sha256:… [--dry-run]
studio recover EDIT
```

Batch `schema` = `oep.ops/0.1`, `base_revision` is the exact current byte digest, `ops`
is a nonempty list (at most 100). `gain` has `target` (existing authored audio.sfx ID)
and an absolute finite `gain_db` in [-96,24]. No public arbitrary JSON Patch API exists.
Whole-batch validation precedes publication. No implicit ID creation. Dry-run produces
no files (including locks, activity, history or caption caches) and is an optimistic
snapshot: apply repeats validation under the lock. Advisory document and feedback locks
serialize cooperating writers, not external editors ignoring locks. Open KEEP notes
or unanswered questions block creative operations conservatively: mix mastering can
affect every range. Malformed feedback blocks too. ID migration is noncreative.

Publication stores content-addressed before/after snapshots in `<edit>.history/`, writes/fsyncs a prepare record naming their digests, atomically
replaces the document, fsyncs its directory, then appends/fsyncs commit. Explicit recovery
commits a prepared transaction if current bytes equal its after digest, aborts if equal
before; any other digest refuses; `recover --abandon` then keeps the current bytes and records an abort. Corrupt/torn journal records
refuse and are retained for manual recovery. New operations require resolved history.
Undo checks current head and restores the exact preimage bytes, not reformatted inverse
patches. No automatic rollback over an external edit. History snapshots are full documents;
protect it as you protect the source edit. Only the document is in the transaction;
planning sidecar conflicts refuse rather than silently rewriting plans.

## Time, media and losses (round C subset)

Time is a nonnegative integer `value` plus rational `rate: {num,den}` (frames/second),
not a floating-second tolerance. Studio's first interoperable slice accepts integer CFR
rates only, forward speed 1, straight sequential cuts and frame-aligned source ranges.
`trim` names a shot ID, supplies absolute `source_start` and `duration` in that form,
and requires `ripple:true`. The whole new source range must exist. No speed, reverse,
hold, frame-list, transition, layer, effect or caption retiming is inferred. Unsupported
combinations and affected cue/planning dependencies refuse with diagnostics. No inserts,
moves or general structural API yet. Cut means sequential source clips, not an insert op.

The source-linked OTIO subset records source SHA256, original file URI, display geometry,
frame rate, location gain and cue gain/association in namespaced metadata. The independent
FFmpeg executor consumes those source ranges, never studio.render or baked studio clips.
Only 8-bit SDR sources/outputs, no color-managed/HDR/10-bit fidelity claim. Unsupported
extensions return explicit unsupported/loss findings and produce no purported faithful
export. Missing media/hash mismatch refuses. Output encoding is lossy: conformance tests
check frame order/count, duration, dimensions and relative cue gain with tolerances,
not bit-identical encoded pixels or mastering parity. See the executable fixture tests.

## Diagnostics and capability

`check --json`, `critic --json` (summary only; legacy report unchanged), operations and
undo use `oep.diagnostics/0.1` and `schemas/diagnostics.schema.json`. Acceptance records name actor,
method, scope and revision. A document check is measured document validity, never human
acceptance, creative quality or an export PASS. Missing evidence stays in `unverified`.
Critic measurements are sampled media measurements, still requiring eyes and ears.
`studio capabilities` declares only this slice, conditions and unprobed runtime health;
it does not claim complete catalog portability. Resolve export is baked. Automatic
client routing, broad feature negotiation and model comparisons remain later work.
