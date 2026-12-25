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
cutctl has **77 top-level CLI commands** and **88 primary MCP tools** (**87** in a workspace). `cutctl mcp` lists the **14 core tools** by default; add `--pack NAME` or `--full` for the rest. Older `zoetro_*` and `studio_*` names still work when called but are not listed.

| Everyday | What it does |
|---|---|
| `init` | set up a project folder and connect your agent |
| `demo` | make and check an example video in about a minute |
| `perceive` | measure your clips and make contact sheets of them |
| `assist` | change an edit in plain words, with a model on this computer or a server you name |
| `review` | open the edit in your browser: watch it, comment on frames, chat |
| `check` | find mistakes in an edit before rendering |
| `render` | make the video |
| `critic` | measure the result and list what to fix |
| `deliver` | export for Reels, TikTok, Shorts, YouTube, WhatsApp |
| `resolve` | carry on in DaVinci Resolve |

- **Understand footage:** `sheet`, `transcribe`, `matte`, `suggest`, `teardown`, `palette`
- **Edit:** `next`, `ids`, `revision`, `apply`, `undo`, `recover`, `schema`
- **Finish picture and sound:** `plate`, `key`, `lut`, `gfx`, `blocks`, `style`, `overlay`, `song`, `fit-music`, `sounds`
- **Review:** `live`, `notes`, `say`
- **Agent runtime and tests:** `jobs`, `doctor`, `bench`, `guide`, `mcp`, `eval`, `catalog`, `selftest`
- **Experimental:** `probe`, `visual-observe`, `sound-events`, `sound-events-score`, `find`, `search`, `observation-index`, `shorts`, `multicam`, `follow`, `track-plane`, `talk-edit`, `talk-cleanup`, `import-otio`, `proxy`, `interchange`, `execute`, `match-grade`, `scopes`, `translate-captions`, `translation-probe`, `upscale-probe`, `flow-probe`, `speech-cleanup-audition`, `upscale`, `verdict-evidence`, `prune`, `bench-apple`, `bench-hard`, `bench-evidence`, `bench-horizon`, `capabilities`, `bench-people`

`cutctl help WORDS` finds a command by what it does. `guides/commands.md` has every command with its status and MCP tools.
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
| A sound for anything you can describe | `sounds "a door closing" --find`, `--make`, `--online` (`guides/sound.md`) |
| Slow motion without double images | `"interpolation": "flow"` with `speed` |
| Cutout edges that flicker; cutouts on Linux | `"matte": {"steady": true}`; `matte --setup` |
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
| `guides/agents-quickstart.md` | Agent quick start (v0.3.0) |
| `guides/any-model.md` | Editing with any model |
| `guides/bench-evidence.md` | Frozen benchmark evidence bundle |
| `guides/caption-pixel-audit.md` | Rendered caption audit |
| `guides/commands.md` | Every command, its status and its MCP tools |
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
