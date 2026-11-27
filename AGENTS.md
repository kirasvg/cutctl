# Zoetro project instructions

Zoetro uses local media and deterministic graphics. Keep inputs and editable
project files with the workspace. Save exports separately from source files.

Run `./studio doctor --json` to check the local runtime. Read
`guides/agents-quickstart.md` for the CLI and MCP workflows, and
`guides/protocol.md` for stable IDs, guarded operations and undo.

For an edit using footage, run `./studio perceive` on the inputs and inspect
the contact sheets. Save the project brief, concept and edit JSON. Run
`./studio check`, render selected stills and inspect them at delivery size.
Run `./studio critic` on the export and inspect both review sheets. Report
what needs human review, including pacing, readability and the mix.

Keep changes within the selected workspace. Confirm authorization before
touching an existing project in an external editor or publishing an export.

The generated `examples/first-cut.edit.json` exercises a complete local
render without external footage. Its assets are defined in JSON. Run the
commands in `examples/README.md` from the source root.

## Command and tool map

Run the installed `zoetro` command or use `./studio` from this checkout.
For image-to-moment search use `zoetro search`, for transcript-based vertical
drafts use `zoetro shorts`, and for two-camera sync and cuts use `zoetro multicam`.
Run `python3 -m lib.agent_docs --write` in the checkout to refresh this map.

<!-- BEGIN GENERATED: command-and-tool-map -->
Zoetro has **65 top-level CLI commands** and **58 primary MCP tools** (**57** in a workspace). Each primary MCP tool has a `studio_*` compatibility alias in 0.1.0.

Status describes the command's primary use. See its guide or `--help` for profile-specific limits.

| Workflow | CLI | Status | One-line help | MCP |
|---|---|---|---|---|
| Understand footage | `perceive` | stable | analyse raw clips into footage.json + contact sheets | `zoetro_perceive` |
| Understand footage | `probe` | probe-only | container facts for one file, as JSON | — |
| Understand footage | `sheet` | stable | numbered contact sheet of part of a video | `zoetro_sheet` |
| Understand footage | `transcribe` | stable | local Apple/Whisper speech; assets install only when explicitly requested | `zoetro_transcribe` |
| Understand footage | `matte` | stable | person mattes for still frames (macOS, Apple Vision) | — |
| Understand footage | `visual-observe` | experimental | bounded advisory aesthetics/feature-print observations; no quality verdict | `zoetro_visual_observe` |
| Understand footage | `sound-events` | experimental | bounded local SoundAnalysis candidate windows; no downloads | `zoetro_sound_events` |
| Understand footage | `sound-events-score` | experimental | score reviewed temporal labels; no native analysis | `zoetro_sound_events_score` |
| Understand footage | `search` | experimental | rank moments in a short proxy against a local image | `zoetro_search` |
| Understand footage | `observation-index` | experimental | build or query a private source-bound observation index | `zoetro_observation_query` |
| Understand footage | `suggest` | stable | cut-on-action points and match cuts between clips | `zoetro_suggest` |
| Understand footage | `teardown` | stable | measure videos you admire; optionally save their numbers as a profile | `zoetro_teardown` |
| Understand footage | `palette` | stable | main colours of a video or image, OKLCH harmonies and readable text colours | `zoetro_palette` |
| Edit | `next` | stable | show the next step and missing project files | `zoetro_next` |
| Edit | `check` | stable | validate an edit.json and print its timeline, without rendering | `zoetro_check` |
| Edit | `ids` | experimental | experimental guarded OEP ids | `zoetro_ids` |
| Edit | `revision` | experimental | experimental guarded OEP revision | `zoetro_revision` |
| Edit | `apply` | experimental | experimental guarded OEP apply | `zoetro_apply`, `zoetro_apply_batch` |
| Edit | `undo` | experimental | experimental guarded OEP undo | `zoetro_undo` |
| Edit | `recover` | experimental | experimental guarded OEP recover | `zoetro_recover` |
| Edit | `shorts` | experimental | search a pinned transcript and prepare an explicitly selected vertical draft | `zoetro_shorts_propose`, `zoetro_shorts_select` |
| Edit | `multicam` | experimental | measure two-camera sync and build explicit picture cuts | `zoetro_multicam_cut`, `zoetro_multicam_sync` |
| Edit | `track-plane` | experimental | track a short CFR source with five coloured planar markers | `zoetro_track_plane` |
| Edit | `talk-cleanup` | experimental | acoustic quiet proposals; explicit audition/commit, guarded undo | `zoetro_talk_cleanup` |
| Edit | `import-otio` | experimental | strict flat cut/PCM timeline-offset OTIO import into a new bundle | `zoetro_import_otio` |
| Edit | `proxy` | experimental | explicit full-FOV preview proxy; originals for finals/eval | `zoetro_proxy` |
| Edit | `interchange` | experimental | experimental source-linked OTIO interchange | `zoetro_interchange` |
| Edit | `execute` | experimental | experimental source-linked OTIO execute | `zoetro_execute` |
| Edit | `schema` | stable | print the JSON Schema for edit.json (generated from the registries) | `zoetro_operation_schema` |
| Finish picture and sound | `plate` | stable | recover an observed still-camera background and report holes | `zoetro_plate` |
| Finish picture and sound | `key` | stable | musical key of a song or video soundtrack | `zoetro_key` |
| Finish picture and sound | `lut` | stable | bake a shot's colour effects into a .cube LUT (for Resolve or any grader) | — |
| Finish picture and sound | `gfx` | stable | render a raea .tsx composition with alpha and print a video layer for it | `zoetro_gfx` |
| Finish picture and sound | `overlay` | stable | pack RGBA PNG frames into a ProRes 4444 overlay | — |
| Finish picture and sound | `match-grade` | experimental | pinned RGB PNG shot-match proposal; never applies an edit | `zoetro_match_grade` |
| Finish picture and sound | `scopes` | experimental | sampled BT.709 SDR signal scopes; neutral observations | `zoetro_scopes` |
| Finish picture and sound | `translate-captions` | experimental | installed-only translation of Studio caption intervals to a separate JSON report | — |
| Finish picture and sound | `translation-probe` | probe-only | installed-only native language-pair state and optional fixed headless greeting; no downloads | — |
| Finish picture and sound | `upscale-probe` | probe-only | read-only VT video super-resolution model/configuration state; no download or processing | — |
| Finish picture and sound | `flow-probe` | experimental | read-only VT FRC configuration probe; no processing | `zoetro_flow_probe` |
| Finish picture and sound | `speech-cleanup-audition` | experimental | prepare a matched blind audition of production denoise | `zoetro_speech_cleanup_audition` |
| Finish picture and sound | `song` | stable | measure song downbeats, sections, builds and drops locally | `zoetro_song` |
| Finish picture and sound | `sounds` | stable | browse the sound library (synthesised and sample packs); audition sounds | `zoetro_sounds` |
| Finish picture and sound | `render` | stable | render an edit.json to video with sound | `zoetro_render` |
| Review | `review` | stable | open the editor-style review page: watch agents work, leave notes on frames | — |
| Review | `critic` | stable | measure a rendered export against a profile | `zoetro_critic` |
| Review | `notes` | stable | read and resolve review notes left on an edit | `zoetro_notes` |
| Review | `say` | stable | tell the person watching the review page what you are doing | `zoetro_say` |
| Review | `verdict-evidence` | experimental | read-only descriptive review counts with no private paths or IDs | `zoetro_verdict_evidence` |
| Hand off | `resolve` | stable | prepare an offline source-linked bundle or send a rendered edit as a new timeline | `zoetro_resolve` |
| Deliver | `deliver` | stable | write platform encodes, SRT and cover | `zoetro_deliver` |
| Agent runtime and tests | `jobs` | stable | durable allowlisted local work | `zoetro_job_cancel`, `zoetro_job_result`, `zoetro_job_start`, `zoetro_job_status` |
| Agent runtime and tests | `prune` | experimental | plan or explicitly execute/resume recorded archive pruning | `zoetro_prune`, `zoetro_prune_execute` |
| Agent runtime and tests | `doctor` | stable | core readiness and optional runtime probes; no installs | `zoetro_doctor` |
| Agent runtime and tests | `bench` | stable | generated tasks and an explicit agent-command harness | — |
| Agent runtime and tests | `bench-apple` | probe-only | P1a installed Foundation Models availability probe; no model request | — |
| Agent runtime and tests | `bench-hard` | experimental | P1 frozen compound technical suite; explicit external agent runs | — |
| Agent runtime and tests | `bench-evidence` | experimental | collect frozen run evidence and optional separate review | `zoetro_bench_evidence` |
| Agent runtime and tests | `bench-horizon` | experimental | freeze or verify the three-checkpoint editorial fixture | `zoetro_bench_horizon_verify` |
| Agent runtime and tests | `capabilities` | experimental | experimental operation support, distinct from runtime health | `zoetro_capabilities` |
| Agent runtime and tests | `guide` | stable | moves for turning a person's note into a change (guides/moves.md) | `zoetro_guide` |
| Agent runtime and tests | `mcp` | stable | run as an MCP server on stdio, so any agent can call studio as tools | — |
| Agent runtime and tests | `eval` | stable | regression check: re-render example frames and compare fingerprints | — |
| Agent runtime and tests | `catalog` | stable | list every effect, layer, sound and key an edit.json can use | `zoetro_catalog` |
| Agent runtime and tests | `selftest` | stable | check the tools against generated videos with known answers | — |
<!-- END GENERATED: command-and-tool-map -->

## Topic guides

Use `zoetro_guide` with `topic` set to the guide filename without `.md`.

<!-- BEGIN GENERATED: topic-guide-table -->
| Guide | Topic |
|---|---|
| `guides/agents-quickstart.md` | Agent quick start (v0.1.0) |
| `guides/bench-evidence.md` | Frozen benchmark evidence bundle |
| `guides/caption-pixel-audit.md` | Rendered caption audit |
| `guides/composite-preview.md` | Core Image two-plane preview |
| `guides/editing.md` | Editing intelligence, match cuts and references |
| `guides/grading.md` | Encoded-buffer grading reference (K2a) |
| `guides/independent-audio.md` | Independent audio: guarded J/L cuts |
| `guides/layers.md` | Layers |
| `guides/long-form-shorts.md` | Search long-form footage for a short excerpt |
| `guides/managed-sdr.md` | Managed SDR patch reference |
| `guides/motion-graphics.md` | Motion graphics and transparent overlays |
| `guides/motion-teardown.md` | Marked-target motion teardown |
| `guides/moves.md` | Moves: turning a note into a change |
| `guides/multicam.md` | Two-camera podcast draft |
| `guides/native-experiments.md` | Native readiness experiments |
| `guides/otio-import.md` | Cut-only OTIO import |
| `guides/picture-tracks.md` | Two picture tracks |
| `guides/planar-track.md` | Planar marker tracking |
| `guides/protocol.md` | Guarded editing with OEP |
| `guides/resolve-cut-handoff.md` | Offline source-linked Resolve cuts |
| `guides/review.md` | Review: watching agents work and leaving notes on frames |
| `guides/scopes.md` | Sampled SDR signal scopes (K1) |
| `guides/sound.md` | Music and sound design |
| `guides/talking-head.md` | Talking-head quiet-range cleanup |
| `guides/tempo.md` | Step-tempo maps: plain-cut profile |
| `guides/visual-search.md` | Advisory local image search |
<!-- END GENERATED: topic-guide-table -->
