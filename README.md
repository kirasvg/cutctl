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
| Edit | Apply guarded edits atomically, with revision checks and byte-exact undo | `apply`, `undo` |
| Finish | Render grades, type, masks, transitions and a synthesised score from the timeline | `render` |
| Check | Measure flashing (WCAG 2.3.1), reading time, text size, contrast, safe zones, loudness and pace | `critic` |
| Review | Watch the cut in the browser, mark frames, and keep the moments you love | `review`, `notes` |
| Hand off | Send a source-linked OpenTimelineIO cut or a rendered timeline to DaVinci Resolve | `resolve` |
| Deliver | Encode Reels, TikTok, Shorts, YouTube, WhatsApp and a ProRes master, with SRT and a cover | `deliver` |

Specialist workflows are built in: long-form to vertical shorts (`shorts`), talking-head
cleanup (`talk-cleanup`), two-camera podcast sync (`multicam`), and matching the pace of
reference videos you admire (`teardown --profile`).

## Built for any agent

- **A small default tool list.** `cutctl mcp` lists 14 core tools, about 7 KB of schema.
  Add `--pack footage,shorts,multicam,resolve,…` or `--full` (58 tools) when you need more.
- **Errors that say how to fix themselves.** A refused edit returns the failing path, the
  allowed values, a "did you mean" and a corrected operation.
- **Guarded edits.** Every change checks the revision it was based on and journals the
  result. Undo restores the exact bytes. A person's KEEP notes protect their shots: edits elsewhere go through, edits to kept shots wait until they say so.
- **No hung sessions.** Long tool calls stop with a structured timeout. Long renders run as
  background jobs.

## Requirements

Python 3.9+, NumPy, Pillow, FFmpeg and ffprobe. Person mattes, Apple speech recognition and
some probes need macOS (Swift and Apple Vision). On Linux and Windows those features report
themselves unavailable and everything else runs. `cutctl doctor` shows what is ready.

## Documentation

- [AGENTS.md](AGENTS.md): the full instructions agents read first
- [Agent quick start](guides/agents-quickstart.md) and the [topic guides](guides/)
- [The first-cut example](examples/README.md)
- [Stability and the 1.0 promise](STABILITY.md), [changelog](CHANGELOG.md), [security](SECURITY.md), [contributing](CONTRIBUTING.md)

cutctl was called Zoetro until 0.2.0. The `zoetro` and `studio` commands, and the
`zoetro_*` and `studio_*` MCP tool names, still work. Apache-2.0. Bundled fonts and other
third-party material are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

<!-- mcp-name: io.github.kirasvg/cutctl -->
