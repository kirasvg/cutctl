# Stability

cutctl is at 0.x. This page says what you can build on today and what 1.0 will promise.

## Tiers

- **Stable.** The command, its flags, its exit codes and the shape of its JSON output keep
  working across 0.x minor releases. A change that would break them goes through a
  deprecation first (below).
- **Experimental.** Works and is tested, but its flags, output or behaviour may change in
  any release. Fine for trying out, not yet for scripts you can't update.
- **Probe-only.** Reports what the machine can do (hardware, OS frameworks, installed
  models). Output is informational and may change with the OS.

The MCP tools follow their command's tier. The `zoetro_*` and `studio_*` tool names and the
`zoetro` and `studio` commands are stable aliases until at least 1.0.

<!-- BEGIN GENERATED: command-tiers -->
**Stable (43):** `apply`, `bench`, `blocks`, `catalog`, `check`, `critic`, `deliver`, `demo`, `doctor`, `eval`, `fit-music`, `gfx`, `guide`, `ids`, `init`, `jobs`, `key`, `live`, `lut`, `matte`, `mcp`, `next`, `notes`, `overlay`, `palette`, `perceive`, `plate`, `recover`, `render`, `resolve`, `review`, `revision`, `say`, `schema`, `selftest`, `sheet`, `song`, `sounds`, `style`, `suggest`, `teardown`, `transcribe`, `undo`

**Experimental (30):** `assist`, `bench-evidence`, `bench-hard`, `bench-horizon`, `bench-people`, `capabilities`, `execute`, `find`, `flow-probe`, `follow`, `import-otio`, `interchange`, `match-grade`, `multicam`, `observation-index`, `proxy`, `prune`, `scopes`, `search`, `shorts`, `sound-events`, `sound-events-score`, `speech-cleanup-audition`, `talk-cleanup`, `talk-edit`, `track-plane`, `translate-captions`, `upscale`, `verdict-evidence`, `visual-observe`

**Probe-only (4):** `bench-apple`, `probe`, `translation-probe`, `upscale-probe`
<!-- END GENERATED: command-tiers -->

## Formats

- **`edit.json`** is stable: an edit that checks clean today still checks and renders the
  same frames in later 0.x releases (`cutctl eval` holds us to this). New keys may be added.
- **Operations** carry a version in `schema` (today `oep.ops/0.2`). A batch with a known
  version keeps its meaning; a new version is added alongside, never changed in place.
- **Critic reports** keep their check ids and PASS/WARN/FAIL levels. New checks may be added
  and thresholds may move with a profile, which the report names.

## Deprecation

A stable command, flag or field is never removed in a patch release. It is first marked
deprecated in the CHANGELOG and in `--help`, keeps working for at least one minor release,
and is removed only in the next minor release after that.

## What 1.0 will promise

1.0 freezes the stable tier above, `edit.json`, the `oep.ops` batch format and the core MCP
tool list (`cutctl mcp` without packs) under semantic versioning: no breaking change before
2.0. Experimental commands either graduate, with tests and docs, or stay clearly marked.
