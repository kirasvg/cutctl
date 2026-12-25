# Changelog

## Unreleased

- `cutctl --version` prints the installed version.

## 0.3.0

- **Rendering is two to three times faster, with the same frames.** 1080x1920 on an 8 GB M3: the demo went from 2.6 to 7.3 frames a second and a talking clip with captions from 12.5 to 23. Colour and film effects run in bands on several cores, footage is decoded ahead, and the final encode uses a faster preset at a higher quality setting (files are about a third larger).
- **Ten commands to learn instead of 77.** `cutctl --help` shows the everyday ones, `cutctl help WORDS` finds one by what it does, `cutctl help all` lists everything with the experimental ones apart. Every old command still works. A mistyped command suggests the right one. `AGENTS.md` is 23% shorter; the full table is `guides/commands.md`. `assist` is now stable.
- **Sounds for anything you can describe.** `cutctl sounds "a door closing" --find`, `--make` (Earshot, offline), `--online` (Openverse, licence checked, credits kept), and an `add_sound` plain step. `deliver` writes `credits.txt` when a sound needs one.
- **Steadier cutouts:** `"matte": {"steady": true}` takes out patches and edges that flash on for a frame.
- **Cutouts on Linux (tested only on a Mac so far):** `cutctl matte --setup` adds MODNet (Apache-2.0) once; edits stay the same.
- **Cleaner slow motion:** the plain steps use motion flow when a clip lacks real frames, and `check` recommends it over blending, which leaves double images.
- Fixed: exports could hang with FFmpeg 9.1, whose AAC encoder loops forever on some sound. cutctl uses its average-bitrate mode there, which passed 600 test sounds; exports with older FFmpeg are unchanged.
- `set_shape` plain step: "make it vertical for Reels" keeps every shot, sets the titles again for the new frame and switches the safe zones. "Bigger" and "smaller" now change a title from the size it really is, also when it was sized by width, and a new length or shape is carried into the brief so the edit still renders.
- `new_video` plain step: a whole first cut from the footage (chosen lines, other clips, title, zooms, ending) that is then changed as asked.
- **Any model can edit.** `cutctl assist` gives a model plain editing steps instead of the edit format, puts its cuts on whole words and beats, and doesn't accept "done" while a fault can be measured. It works with a model on this Mac (llama.cpp), any OpenAI-compatible address, or any MCP client (`mcp --pack plain`). See `guides/any-model.md`.
- The page's Chat uses the same steps, lists a local model or your own server, and sends measured faults back to the agent once after each reply.
- The plain steps can finish a video, not only change it: `cover_speech` shows other footage while somebody talks and `polish` adds punch-ins, slow pushes and a music fade. `finish` and `check` point out footage used twice; `finish` also mentions pictures held too long and jump cuts. `audio.music` gains `fade_in_s` and `fade_out_s`.
- `cutctl bench-people` scores agents and models on 25 plain requests, by the finished edit.
- Green and blue screens: `chroma_key` on a shot, with soft hair and the screen's colour taken off the person.
- `hue_curves` effect; `within` limits any effect to a shape, a tracked box or the person; `grade.temperature`; `adjust` puts one look on several shots.
- `repair` gains `denoise`, `deflicker` and `lens`. `audio.dialogue` removes hum and levels voices.
- `cutctl find "a red car" footage/` finds moments by description. `gfx` renders Lottie files.
- Fixed: agents confined to a project can transcribe speech with the installed Whisper model.
- **Review page: watch the edit as it is being made.** The new Now view plays the current edit and re-renders only what changed: a title change shows in about three seconds, the playhead stays where it was, and dimmed parts of the timeline are still catching up. A Changes tab says in plain words what the agent (or you) changed; a Words tab shows what is said, to click, search and mark; the Shot tab changes text, colours, sizes, lengths, sound levels and effects directly, with undo; a Render menu makes drafts and full renders, runs the critic and exports, with progress and Stop. Agents see your direct edits in `cutctl notes`.
- **Review page: media, chat and speaking.** Drop clips, pictures, sound or text on the page, or link big footage where it is; clips are analysed in the background. Chat starts the Claude Code or Gemini CLI you already have, inside the project folder only, with your own sign-in: it sees the frame and shot you are on, the preview updates as it works, and each reply can be stopped or undone. Hold `M` to speak a message or note; it is written out on your machine. Everything else works with no agent.
- `cutctl check` reports an edit without shots instead of stopping with a traceback.
- HDR phone footage (HLG, PQ) is converted to SDR everywhere, using OpenFilm's tables (MIT).
- New shot keys `repair` (deinterlace, crop black bars, straighten) and `follow` (moving crop); new `redact` effect; `stabilize.rotation`.
- `cutctl follow` tracks a cursor, face or object, and can write masks for a cutout or a moving `redact`.
- `cutctl talk-edit` proposes and builds a cut from the words: fillers, repeated words, abandoned starts, best takes, long pauses. `transcribe` gains `--verbatim` and `--names`.
- `cutctl fit-music` ends a song with the video and can put its drop on a shot; `audio.sfx_vs_voice_db` levels effects against the voice.
- `cutctl style` applies one of six looks; `cutctl blocks` adds one of 21 checked HyperFrames blocks; `gfx` keeps hand edits in an overrides file and renders Blender scenes.
- `type3d` layer (flat, chrome, gold) and a `spin` transition.
- `tempo_map` now works with footage sound, effects, layers, captions, transitions, sound effects and pulses.
- `teardown` accepts a link (yt-dlp). `shorts` accepts rotated, HDR and 29.97 fps clips, and `--follow`.
- `cutctl upscale` enlarges a clip with Apple's on-device model (experimental, macOS 26+).
- Fixed: caption words no longer wobble on their baseline; `check` reports an effect's `from_frame`/`to_frame` when they aren't whole numbers.
- `cutctl shorts sentences` and `cutctl shorts score` find shorts without a known phrase. cutctl splits the transcript into sentences, snaps them to measured speech and pauses, and prints a rubric; the agent picks whole-sentence spans and scores hook, coherence, payoff, value and emotion (1-5) with a quoted hook line. `score` refuses invented hooks, malformed scores and spans outside `--min`/`--max`, ranks the rest, and cuts inside the pauses so no word is clipped. The shortlist feeds `shorts select`, which refuses if the picks changed. MCP: `cutctl_shorts_sentences`, `cutctl_shorts_score`.
- Transcripts prefer `ggml-large-v3-turbo-q8_0.bin` when it is in `~/.cache/whisper`. On known-script test speech (macOS voices, clean and with pink noise) it had 15-16% Hindi word errors against 40-45% for `small`; English was level apart from writing numbers as digits. It takes about the same time (2.4 s for 15 s of speech on an M3). Silero VAD stays on v5.1.2: v6.2.0 raised Hindi word errors (turbo 16% to 28%, small 40% to 64%).
- `transcribe` no longer crashes when whisper.cpp splits a multi-byte character (Devanagari, emoji) across tokens.
- `transcribe --words` no longer drops a word whose timing falls in the pause before it, or moves a short word's start past its end.
- `gfx` renders HyperFrames compositions (HTML + GSAP/CSS in headless Chrome, Apache-2.0) as well as raea `.tsx`: pass an `.html` file or a folder with `index.html`. Renders are offline (pages that fetch from the network are refused unless `--online`), copy cutctl's fonts and a pinned local GSAP next to the page, run with HyperFrames telemetry and auto-installs off, and give identical frames on a re-render. Example: `examples/gfx/hf-title/`. Setup in `guides/motion-graphics.md`.
- KEEP notes now protect their own shots instead of freezing the whole edit. Visual edits on other shots go through; timing and audio changes, undo, and edits to kept shots stay blocked, and the refusal names the note. A KEEP that can't be placed exactly still blocks everything.
- Guarded editing (`apply`, `undo`, `revision`, `recover`, `ids`) is now stable. `STABILITY.md` lists every command's tier and says what 1.0 will promise.
- The critic adds a `dynamics` check: peak-to-loudness ratio flags a mix limited flat, and loudness range flags quiet passages that vanish on a phone.
- Two of Kenney's CC0 packs ship in `sounds/` (`impact-sounds`, `ui-audio`; 181 recorded sounds), so every install has real foley.
- `edit.schema.json` is about 9× smaller (1.3 MB to 150 KB): repeated blocks are defined once and referenced. A `follow` position no longer matches every object, so animated `at` pairs validate.
- Schemas live in `schemas/`, and the self-tests in `lib/tests/` with descriptive names (`test_roll_edits.py` instead of `j2b1_selftest.py`). `cutctl selftest` still runs them all from an installed package.
- CI runs the self-test once instead of twice, and frame fingerprints are a required check. `cutctl eval --frames-only` compares frames without the self-test.
- `AGENTS.md` carries the five working rules.
- OTIO interchange carries constant-speed shots (`oep.otio/0.4`, an OTIO `LinearTimeWarp`), and `cutctl execute` plays them back showing the same source frames as `render`. Retimed shots are picture only.
- `cutctl execute` no longer fails on an edit with no audible sound: it skips loudness normalisation, which turned digital silence into NaN.
- Release: PyPI uploads skip Sigstore attestations for now, because its transparency log was returning server errors.

## 0.2.2

- Windows: the workspace guard no longer mistakes drive paths such as `C:\...` for URLs, which blocked Python's own imports and broke `cutctl mcp` there.
- Windows: a blocking file lock now waits for the holder, as it does on macOS and Linux, instead of failing after 10 seconds.

## 0.2.1

- Packaging: the source archive now carries `PKG-INFO`, so standard build tools accept it. 0.2.0 was tagged but never reached PyPI because of this.
- Windows: the `cutctl` launcher runs the CLI as a child process instead of `os.execv`, so piped input (the MCP server's stdin) reaches it.

## 0.2.0

Zoetro is now **cutctl**. The `zoetro` and `studio` commands, and `zoetro_*` and `studio_*` MCP tool names, keep working.

- MCP: `cutctl mcp` lists 14 core editing tools by default (about 7 KB of schema, down from 118 KB for 114 tools). `--pack footage,search,shorts,multicam,resolve,finish,ops,bench` or `--full` adds the rest. Old names are still callable but no longer listed.
- MCP: `apply_batch` lists a small envelope instead of the 52 KB operation schema; `operation_schema` serves the full one. A refused batch returns `repair` with the failing path, allowed values, a "did you mean" and a corrected operation. The edited document is returned only with `include_preview: true`.
- MCP: tool calls stop after `STUDIO_MCP_TIMEOUT` seconds (default 600) with a structured `timeout` result that points to `job_start`, so the server never hangs.
- MCP: free text starting with `-` (notes replies, `say` text, render notes, sound queries, Resolve names) no longer breaks argument parsing. `scopes` reports a missing file or output correctly.
- New `cutctl demo` renders, critiques and opens the review page for a bundled example. New `cutctl init` creates a project folder and prints the install and MCP registration steps for the agents it finds. Neither changes another app's settings.
- File locking works on Windows (`fsutil.lock`), replacing direct `fcntl` calls in 9 modules; directory syncs are skipped where Windows cannot open directories.
- The critic reads the render sidecar once.
- Packaging: the version comes from `pyproject.toml`; PyPI metadata carries the README, links and classifiers.

## 0.1.1

- Review page: the keyboard shortcut table is always listed in help (`?`), including on touch screens; the inline shortcut hint shows only with a mouse or trackpad.
- Resolve: `tools/resolve_matrix_probe.py` measures how Pan, Tilt, Anchor, Crop and Zoom move the picture in a disposable scratch project, with no render. The measured units, and which of speed, Fusion and Text+ can be scripted, are in `guides/resolve-cut-handoff.md`.
- Apple on-device benchmark helper: the structured plan schema now gives roll, grade-key and text edits separate object variants with required fields, so invalid field mixes can no longer be generated.

## 0.1.0

- First public release.
