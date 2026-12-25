# Every command, its status and its MCP tools

`cutctl --help` shows the ten everyday commands. `cutctl help WORDS` finds one by what it does and
`cutctl help all` lists them all. Experimental commands work and are tested, but their flags and output may change
in any release (`STABILITY.md`).

<!-- BEGIN GENERATED: command-and-tool-map -->
cutctl has **77 top-level CLI commands** and **88 primary MCP tools** (**87** in a workspace). `cutctl mcp` lists the **14 core tools** by default; add `--pack NAME` or `--full` for the rest. Older `zoetro_*` and `studio_*` names still work when called but are not listed.

Status describes the command's primary use. See its guide or `--help` for profile-specific limits.

| Workflow | CLI | Status | One-line help | MCP |
|---|---|---|---|---|
| Start | `demo` | stable | render, critique and review a bundled example edit in about a minute | — |
| Start | `init` | stable | set up a project folder and print install and MCP registration steps | — |
| Understand footage | `perceive` | stable | analyse raw clips into footage.json + contact sheets | `cutctl_perceive` |
| Understand footage | `probe` | probe-only | container facts for one file, as JSON | — |
| Understand footage | `sheet` | stable | numbered contact sheet of part of a video | `cutctl_sheet` |
| Understand footage | `transcribe` | stable | local Apple/Whisper speech; assets install only when explicitly requested | `cutctl_transcribe` |
| Understand footage | `matte` | stable | person mattes for still frames (Apple Vision, or a one-time setup on Linux) | — |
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
| Edit | `ids` | stable | list the stable ids of shots, layers and sounds in an edit | `cutctl_ids` |
| Edit | `revision` | stable | fingerprint of an edit as it is now | `cutctl_revision` |
| Edit | `apply` | stable | change an edit through checked operations, with undo | `cutctl_apply`, `cutctl_apply_batch` |
| Edit | `undo` | stable | take back the last operation | `cutctl_undo` |
| Edit | `recover` | stable | finish or roll back an interrupted change | `cutctl_recover` |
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
| Agent runtime and tests | `assist` | stable | let any model edit in plain steps: one on this Mac, or a server you name | `cutctl_add_captions`, `cutctl_add_shot`, `cutctl_add_sound`, `cutctl_add_speech`, `cutctl_add_text`, `cutctl_change_shot`, `cutctl_change_text`, `cutctl_cover_speech`, `cutctl_cut_to_beat`, `cutctl_find_moment`, `cutctl_finish`, `cutctl_new_video`, `cutctl_open_edit`, `cutctl_polish`, `cutctl_remove_shot`, `cutctl_replace_background`, `cutctl_set_look`, `cutctl_set_music`, `cutctl_set_shape`, `cutctl_undo_change` |
| Agent runtime and tests | `bench-people` | experimental | score an agent and model on plain editing requests, by the finished edit | — |
| Agent runtime and tests | `eval` | stable | regression check: re-render example frames and compare fingerprints | — |
| Agent runtime and tests | `catalog` | stable | list every effect, layer, sound and key an edit.json can use | `cutctl_catalog` |
| Agent runtime and tests | `selftest` | stable | check the tools against generated videos with known answers | — |
<!-- END GENERATED: command-and-tool-map -->
