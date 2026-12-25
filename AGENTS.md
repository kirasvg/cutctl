# cutctl project instructions

cutctl uses local media and deterministic graphics. Keep inputs and editable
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

## Rules

1. **No generated video.** Picture comes from the person's footage plus elements you
   compute (type, shapes, grades, synthesised sound), with fixed seeds.
2. **Look before you decide.** Run `perceive` and open every contact sheet before writing
   a concept or a shot list.
3. **Nothing ships without the critic.** Fix each FAIL and each WARN you can't justify. A
   pass is necessary, not sufficient: it does not judge the idea or how the mix sounds.
4. **Say what you could not verify.** You cannot watch or hear the result. Report the
   numbers you measured and name what the person should check by eye and ear.
5. **Ask before** installing anything, spending money, or touching an existing project in
   another editor. Open KEEP notes mark what the person loves: leave those ranges alone.

Never read `schemas/edit.schema.json` into context; use `catalog`, `check` and `operation_schema`.
Commands and MCP tools are marked stable or experimental below; see `STABILITY.md`.

The generated `examples/first-cut.edit.json` exercises a complete local
render without external footage. Its assets are defined in JSON. Run the
commands in `examples/README.md` from the source root.

## Command and tool map

Run the installed `cutctl` command or use `./studio` from this checkout.
For image-to-moment search use `cutctl search`, for transcript-based vertical
drafts use `cutctl shorts`, and for two-camera sync and cuts use `cutctl multicam`.
Run `python3 -m lib.agent_docs --write` in the checkout to refresh this map.

<!-- BEGIN GENERATED: command-and-tool-map -->
cutctl has **77 top-level CLI commands** and **85 primary MCP tools** (**84** in a workspace). `cutctl mcp` lists the **14 core tools** by default; add `--pack NAME` or `--full` for the rest. Older `zoetro_*` and `studio_*` names still work when called but are not listed.

Status describes the command's primary use. See its guide or `--help` for profile-specific limits.

| Workflow | CLI | Status | One-line help | MCP |
|---|---|---|---|---|
| Start | `demo` | stable | render, critique and review a bundled example edit in about a minute | — |
| Start | `init` | stable | set up a project folder and print install and MCP registration steps | — |
| Understand footage | `perceive` | stable | analyse raw clips into footage.json + contact sheets | `cutctl_perceive` |
| Understand footage | `probe` | probe-only | container facts for one file, as JSON | — |
| Understand footage | `sheet` | stable | numbered contact sheet of part of a video | `cutctl_sheet` |
| Understand footage | `transcribe` | stable | local Apple/Whisper speech; assets install only when explicitly requested | `cutctl_transcribe` |
| Understand footage | `matte` | stable | person mattes for still frames (macOS, Apple Vision) | — |
| Understand footage | `visual-observe` | experimental | bounded advisory aesthetics/feature-print observations; no quality verdict | `cutctl_visual_observe` |
| Understand footage | `sound-events` | experimental | bounded local SoundAnalysis candidate windows; no downloads | `cutctl_sound_events` |
| Understand footage | `sound-events-score` | experimental | score reviewed temporal labels; no native analysis | `cutctl_sound_events_score` |
| Understand footage | `find` | experimental | find moments by describing them, in the picture and in what people say | `cutctl_find` |
| Understand footage | `search` | experimental | rank moments in a short proxy against a local image | `cutctl_search` |
| Understand footage | `observation-index` | experimental | build or query a private source-bound observation index | `cutctl_observation_query` |
| Understand footage | `suggest` | stable | cut-on-action points and match cuts between clips | `cutctl_suggest` |
| Understand footage | `teardown` | stable | measure videos you admire; optionally save their numbers as a profile | `cutctl_teardown` |
| Understand footage | `palette` | stable | main colours of a video or image, OKLCH harmonies and readable text colours | `cutctl_palette` |
| Edit | `next` | stable | show the next step and missing project files | `cutctl_next` |
| Edit | `check` | stable | validate an edit.json and print its timeline, without rendering | `cutctl_check` |
| Edit | `ids` | stable | experimental guarded OEP ids | `cutctl_ids` |
| Edit | `revision` | stable | experimental guarded OEP revision | `cutctl_revision` |
| Edit | `apply` | stable | experimental guarded OEP apply | `cutctl_apply`, `cutctl_apply_batch` |
| Edit | `undo` | stable | experimental guarded OEP undo | `cutctl_undo` |
| Edit | `recover` | stable | experimental guarded OEP recover | `cutctl_recover` |
| Edit | `shorts` | experimental | find, score and snap short excerpts in a pinned transcript, and prepare a vertical draft | `cutctl_shorts_propose`, `cutctl_shorts_score`, `cutctl_shorts_select`, `cutctl_shorts_sentences` |
| Edit | `multicam` | experimental | measure two-camera sync and build explicit picture cuts | `cutctl_multicam_cut`, `cutctl_multicam_sync` |
| Edit | `follow` | experimental | follow the mouse, a face or any object, and write keys that move the crop with it | `cutctl_follow` |
| Edit | `track-plane` | experimental | track a short CFR source with five coloured planar markers | `cutctl_track_plane` |
| Edit | `talk-edit` | experimental | edit talking footage by its words: fillers, stutters, abandoned starts, best takes and long pauses | `cutctl_talk_edit_build`, `cutctl_talk_edit_propose` |
| Edit | `talk-cleanup` | experimental | acoustic quiet proposals; explicit audition/commit, guarded undo | `cutctl_talk_cleanup` |
| Edit | `import-otio` | experimental | strict flat cut/PCM timeline-offset OTIO import into a new bundle | `cutctl_import_otio` |
| Edit | `proxy` | experimental | explicit full-FOV preview proxy; originals for finals/eval | `cutctl_proxy` |
| Edit | `interchange` | experimental | experimental source-linked OTIO interchange | `cutctl_interchange` |
| Edit | `execute` | experimental | experimental source-linked OTIO execute | `cutctl_execute` |
| Edit | `schema` | stable | print the JSON Schema for edit.json (generated from the registries) | `cutctl_operation_schema` |
| Finish picture and sound | `plate` | stable | recover an observed still-camera background and report holes | `cutctl_plate` |
| Finish picture and sound | `key` | stable | musical key of a song or video soundtrack | `cutctl_key` |
| Finish picture and sound | `lut` | stable | bake a shot's colour effects into a .cube LUT (for Resolve or any grader) | — |
| Finish picture and sound | `gfx` | stable | render a HyperFrames .html, raea .tsx or Blender scene with alpha and print a video layer for it | `cutctl_gfx` |
| Finish picture and sound | `blocks` | stable | ready-made overlays (lower thirds, handwriting, callouts, a graph), vetted for offline use | `cutctl_blocks` |
| Finish picture and sound | `style` | stable | give a plain talking cut a named look: captions, grade, camera rhythm, sounds and a title | `cutctl_style` |
| Finish picture and sound | `overlay` | stable | pack RGBA PNG frames into a ProRes 4444 overlay | — |
| Finish picture and sound | `match-grade` | experimental | pinned RGB PNG shot-match proposal; never applies an edit | `cutctl_match_grade` |
| Finish picture and sound | `scopes` | experimental | sampled BT.709 SDR signal scopes; neutral observations | `cutctl_scopes` |
| Finish picture and sound | `translate-captions` | experimental | installed-only translation of Studio caption intervals to a separate JSON report | — |
| Finish picture and sound | `translation-probe` | probe-only | installed-only native language-pair state and optional fixed headless greeting; no downloads | — |
| Finish picture and sound | `upscale-probe` | probe-only | read-only VT video super-resolution model/configuration state; no download or processing | — |
| Finish picture and sound | `flow-probe` | experimental | read-only VT FRC configuration probe; no processing | `cutctl_flow_probe` |
| Finish picture and sound | `speech-cleanup-audition` | experimental | prepare a matched blind audition of production denoise | `cutctl_speech_cleanup_audition` |
| Finish picture and sound | `song` | stable | measure song downbeats, sections, builds and drops locally | `cutctl_song` |
| Finish picture and sound | `fit-music` | stable | shorten or loop a song on the beat so it ends with the video | `cutctl_fit_music` |
| Finish picture and sound | `upscale` | experimental | enlarge a small clip up to 4x with Apple's on-device model (macOS 26+) | `cutctl_upscale` |
| Finish picture and sound | `sounds` | stable | browse the sound library (synthesised and sample packs); audition sounds | `cutctl_sounds` |
| Finish picture and sound | `render` | stable | render an edit.json to video with sound | `cutctl_render` |
| Review | `review` | stable | open the editor-style review page: watch agents work, leave notes on frames | — |
| Review | `live` | stable | refresh the small preview of the edit as it is now (the review page runs this for you) | — |
| Review | `critic` | stable | measure a rendered export against a profile | `cutctl_critic` |
| Review | `notes` | stable | read and resolve review notes left on an edit | `cutctl_notes` |
| Review | `say` | stable | tell the person watching the review page what you are doing | `cutctl_say` |
| Review | `verdict-evidence` | experimental | read-only descriptive review counts with no private paths or IDs | `cutctl_verdict_evidence` |
| Hand off | `resolve` | stable | prepare an offline source-linked bundle or send a rendered edit as a new timeline | `cutctl_resolve` |
| Deliver | `deliver` | stable | write platform encodes, SRT and cover | `cutctl_deliver` |
| Agent runtime and tests | `jobs` | stable | durable allowlisted local work | `cutctl_job_cancel`, `cutctl_job_result`, `cutctl_job_start`, `cutctl_job_status` |
| Agent runtime and tests | `prune` | experimental | plan or explicitly execute/resume recorded archive pruning | `cutctl_prune`, `cutctl_prune_execute` |
| Agent runtime and tests | `doctor` | stable | core readiness and optional runtime probes; no installs | `cutctl_doctor` |
| Agent runtime and tests | `bench` | stable | generated tasks and an explicit agent-command harness | — |
| Agent runtime and tests | `bench-apple` | probe-only | P1a installed Foundation Models availability probe; no model request | — |
| Agent runtime and tests | `bench-hard` | experimental | P1 frozen compound technical suite; explicit external agent runs | — |
| Agent runtime and tests | `bench-evidence` | experimental | collect frozen run evidence and optional separate review | `cutctl_bench_evidence` |
| Agent runtime and tests | `bench-horizon` | experimental | freeze or verify the three-checkpoint editorial fixture | `cutctl_bench_horizon_verify` |
| Agent runtime and tests | `capabilities` | experimental | experimental operation support, distinct from runtime health | `cutctl_capabilities` |
| Agent runtime and tests | `guide` | stable | moves for turning a person's note into a change (guides/moves.md) | `cutctl_guide` |
| Agent runtime and tests | `mcp` | stable | run as an MCP server on stdio, so any agent can call studio as tools | — |
| Agent runtime and tests | `assist` | experimental | let any model edit in plain steps: one on this Mac, or a server you name | `cutctl_add_captions`, `cutctl_add_shot`, `cutctl_add_speech`, `cutctl_add_text`, `cutctl_change_shot`, `cutctl_change_text`, `cutctl_cover_speech`, `cutctl_cut_to_beat`, `cutctl_find_moment`, `cutctl_finish`, `cutctl_open_edit`, `cutctl_polish`, `cutctl_remove_shot`, `cutctl_replace_background`, `cutctl_set_look`, `cutctl_set_music`, `cutctl_undo_change` |
| Agent runtime and tests | `bench-people` | experimental | score an agent and model on plain editing requests, by the finished edit | — |
| Agent runtime and tests | `eval` | stable | regression check: re-render example frames and compare fingerprints | — |
| Agent runtime and tests | `catalog` | stable | list every effect, layer, sound and key an edit.json can use | `cutctl_catalog` |
| Agent runtime and tests | `selftest` | stable | check the tools against generated videos with known answers | — |
<!-- END GENERATED: command-and-tool-map -->

## More tools for common jobs

| Job | Use |
|---|---|
| Edit with a small or local model, or in plain steps | `assist`, `mcp --pack plain` (`guides/any-model.md`) |
| Green or blue screen | `"chroma_key": true` on the shot (`guides/motion-and-plates.md`) |
| Colour by hue, inside a shape, or across shots | `hue_curves`, `within`, `adjust` (`guides/grading.md`) |
| Noise, flicker, lens; hum and uneven voices | `repair`; `audio.dialogue` (`guides/motion-and-plates.md`, `guides/sound.md`) |
| Find "a red car" in the footage | `find` (`guides/visual-search.md`) |
| Tighten talking footage: fillers, retakes, pauses | `talk-edit` (`guides/talking-head.md`) |
| Keep a face, cursor or object in frame, cut it out or hide it | `follow` (`guides/motion-and-plates.md`) |
| End a song with the video, or put its drop on a shot | `fit-music` (`guides/sound.md`) |
| Same effect levels for any voice | `audio.sfx_vs_voice_db` (`guides/sound.md`) |
| A finished look, or a ready-made graphic | `style`, `blocks` (`guides/motion-graphics.md`) |
| Extruded, chrome or gold type; charts; kinetic type | `type3d` and the notes in `guides/motion-graphics.md` |

Phone HDR is converted to SDR on its own. In a shot, `"repair"` deinterlaces, crops black bars or straightens,
`"follow"` moves the crop with a subject, and the `redact` effect hides a face or a screen.

## MCP server

`cutctl mcp` lists the core editing loop: guide, perceive, check, operation_schema,
apply_batch, undo, render, critic, notes, say, deliver, doctor and jobs. Add
`--pack footage,search,shorts,multicam,resolve,finish,ops,bench` or `--full` for the rest.
A call that runs longer than `STUDIO_MCP_TIMEOUT` seconds (600) stops with a `timeout`
result; run long renders with `job_start`. A refused `apply_batch` returns `repair` with
the failing path, the allowed values and an example fix. `cutctl init` prints the
registration command for each agent it finds.

## Topic guides

Use `cutctl_guide` with `topic` set to the guide filename without `.md`.

<!-- BEGIN GENERATED: topic-guide-table -->
| Guide | Topic |
|---|---|
| `guides/agents-quickstart.md` | Agent quick start (v0.2.2) |
| `guides/any-model.md` | Editing with any model |
| `guides/bench-evidence.md` | Frozen benchmark evidence bundle |
| `guides/caption-pixel-audit.md` | Rendered caption audit |
| `guides/composite-preview.md` | Core Image two-plane preview |
| `guides/editing.md` | Editing intelligence, match cuts and references |
| `guides/grading.md` | Encoded-buffer grading reference (K2a) |
| `guides/independent-audio.md` | Independent audio: guarded J/L cuts |
| `guides/layers.md` | Layers |
| `guides/long-form-shorts.md` | Find shorts in long-form footage |
| `guides/managed-sdr.md` | Managed SDR patch reference |
| `guides/motion-and-plates.md` | Motion estimation and observed background plates (wave 3) |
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
| `guides/tempo.md` | Step-tempo maps |
| `guides/visual-search.md` | Advisory local image search |
<!-- END GENERATED: topic-guide-table -->
