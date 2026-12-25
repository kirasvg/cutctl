# cutctl

cutctl is a local video editing engine and MCP server for AI agents. The agent writes the
edit and cutctl renders the video itself, so there is no editor app to open, no account and
no cloud. Agents can't watch video, so cutctl gives them measurements instead: shots, motion,
loudness, transcripts and contact sheets. The edit is one JSON timeline, rendered
deterministically with audio stems, and a critic checks the export before anyone sees it.
Nothing is generated: the picture always comes from your footage.

![An agent runs cutctl demo, the critic checks the render, a wrong edit comes back with its fix, and a person's note on the review page reaches the agent](docs/demo.gif)

<sub>Made with cutctl from a real render, the real critic report and the real review page. Source: [docs/demo](docs/demo). Project page: [kirasvg.github.io/cutctl](https://kirasvg.github.io/cutctl/)</sub>

```sh
pip install cutctl          # or: uvx cutctl demo
cutctl demo                 # render, critique and review a bundled edit (about a minute)
cutctl init my-project      # project folders, plus the MCP command for each agent it finds
```

Register it with an agent:

```sh
claude mcp add cutctl -- uvx cutctl mcp --workspace ~/my-project
```

`cutctl init` prints the same line for Claude Code, Codex and Gemini CLI. For Claude
Desktop, Cursor and Windsurf it prints the JSON to paste.

## What it does

| Step | What cutctl does | Command |
|---|---|---|
| Understand footage | Find cuts, motion peaks, people, loudness, beat and speech; write contact sheets | `perceive` |
| Search | Find a moment by describing it, such as "a red car" | `find` |
| Edit | Apply guarded edits atomically, with revision checks and byte-exact undo | `apply`, `undo` |
| Finish | Render grades, green screens, type, masks, transitions and a synthesised score from the timeline | `render` |
| Check | Measure flashing (WCAG 2.3.1), reading time, text size, contrast, safe zones, loudness and pace | `critic` |
| Review | Watch the edit change live in the browser, add media, talk to your own agent, mark frames, and keep the moments you love | `review`, `notes` |
| Hand off | Send a source-linked OpenTimelineIO cut or a rendered timeline to DaVinci Resolve | `resolve` |
| Deliver | Encode Reels, TikTok, Shorts, YouTube, WhatsApp and a ProRes master, with SRT and a cover | `deliver` |

Specialist workflows are built in: long-form to vertical shorts (`shorts`), talking-head
cleanup by its words (`talk-edit`), two-camera podcast sync (`multicam`), and matching the pace of
reference videos you admire (`teardown --profile`).

## Built for any agent

- **A harness, so the model matters less.** `mcp --pack plain` gives a model 18 editing steps in seconds and names
  instead of the edit format. cutctl puts the cuts on whole words and beats, and a request isn't finished while a
  fault can still be measured. `cutctl assist` runs the same steps with a model on your own computer or any
  OpenAI-compatible server. See [editing with any model](guides/any-model.md) and the results below.

- **A small default tool list.** `cutctl mcp` lists 14 core tools, about 7 KB of schema.
  Add `--pack footage,shorts,multicam,resolve,…` or `--full` (87 tools) when you need more.
- **Errors that say how to fix themselves.** A refused edit returns the failing path, the
  allowed values, a "did you mean" and a corrected operation.
- **Guarded edits.** Every change checks the revision it was based on and journals the
  result. Undo restores the exact bytes. A person's KEEP notes protect their shots: edits elsewhere go through, edits to kept shots wait until they say so.
- **No hung sessions.** Long tool calls stop with a structured timeout. Long renders run as
  background jobs.

### Small models against large ones

`cutctl bench-people` gives an agent 25 plain requests, such as "the street shot is too dark, brighten it" or "make a
12 second video that introduces the cafe", and checks the finished edit.

| Edits with every check right | 18 single changes | 4 whole videos |
|---|---|---|
| Haiku 5.5, writing the edit file itself (cutctl before this) | 13 | 1 |
| Opus 5.6, writing the edit file itself (cutctl before this) | 16 | 3 |
| Haiku 5.5 with the plain steps | 17 (18 on a repeat) | 4 |
| Opus 5.6 with the plain steps | 18 | 4 |
| Qwen3.5 4B on an 8 GB Mac, offline, with the plain steps | 17 | 2 (2 on a repeat) |
| Qwen3.5 4B, after `new_video` and the fixes in the guide | 18 | 4 |

Read this as a direction, not a ranking. The footage is generated, most requests ran once, the scorer is ours, and
some steps were improved after seeing these requests, the whole-video ones included. The scores say the edit does
what was asked and avoids measured faults; they don't say it is good. On the last
run every 4B edit took between 24 seconds and about two minutes.

## Requirements

Python 3.9+, NumPy, Pillow, FFmpeg and ffprobe. Apple speech recognition and some probes need
macOS (Swift and Apple Vision). Cutting out a person uses Apple Vision on a Mac and a small model from
`cutctl matte --setup` on Linux. What a system lacks is reported as unavailable and everything else runs. `cutctl doctor` shows what is ready.

## Documentation

- [AGENTS.md](AGENTS.md): the full instructions agents read first
- [Agent quick start](guides/agents-quickstart.md) and the [topic guides](guides/)
- [The first-cut example](examples/README.md)
- [Stability and the 1.0 promise](STABILITY.md), [changelog](CHANGELOG.md), [security](SECURITY.md), [contributing](CONTRIBUTING.md)

cutctl was called Zoetro until 0.2.0. The `zoetro` and `studio` commands, and the
`zoetro_*` and `studio_*` MCP tool names, still work. Apache-2.0. Bundled fonts and other
third-party material are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

<!-- mcp-name: io.github.kirasvg/cutctl -->
