<h1 align="center">cutctl</h1>

<p align="center"><a href="https://kirasvg.github.io/cutctl/"><img src="https://kirasvg.github.io/cutctl/film/readme-hero.webp" width="100%" alt="A rocket at night in front of the words Agents can't watch video. The engines light, the screen burns white, and the words become: cutctl lets them edit it anyway"></a></p>

<p align="center"><b>A free video editing engine for AI agents, on your own computer.</b><br>
<a href="https://kirasvg.github.io/cutctl/">Project page, with the film and its sound</a> · <a href="guides/agents-quickstart.md">Agent quick start</a> · <a href="guides/">Guides</a> · <a href="CHANGELOG.md">Changelog</a></p>

Your agent writes the edit. cutctl renders it, checks it, and hands you a finished video. There is
no editor app to open, no account and no cloud. Agents can't watch video, so cutctl gives them
measurements instead: shots, motion, loudness, transcripts and contact sheets. The picture always
comes from your footage. No AI-generated video.

```sh
pip install cutctl          # or: uvx cutctl demo
cutctl demo                 # makes and checks a short video, about a minute
cutctl init my-project      # a folder, and the line that connects your agent
```

```sh
claude mcp add cutctl -- uvx cutctl mcp --workspace ~/my-project
```

`cutctl init` prints the same line for Claude Code, Codex and Gemini CLI, and the JSON to paste for
Claude Desktop, Cursor and Windsurf.

> Plain steps for small models and the live review page are newer than release 0.2.2. Until the next
> release, install them with `pip install git+https://github.com/kirasvg/cutctl`.

## Ask for a change

![Four requests and the frames before and after each: a bigger orange title, a slower liftoff shot, a vertical version, a brighter opening](https://kirasvg.github.io/cutctl/film/readme-requests.jpg)

We cut NASA's Artemis I launch to the words of the countdown. Then Qwen3.5 4B, a small model running
offline on a Mac with 8 GB of memory, took these four requests with `cutctl assist`. Each took under a minute,
one run each. [Watch what it made](https://kirasvg.github.io/cutctl/#edit), or read
[how the film was made](docs/film/README.md).

## It catches what you miss

![Neighbouring frames of a flickering fire, crossed out, above the steady version after the fix](https://kirasvg.github.io/cutctl/film/readme-critic.jpg)

Our own first render flickered ten times a second, which can trigger a seizure in some viewers. It
looked fine in every still. `critic` measures each export: flashing (WCAG 2.3.1), reading time, text
size and contrast, safe zones for Reels, TikTok and Shorts, loudness, pace, black frames and silence.
It can't tell you whether the film is any good.

## Small models keep up

![Film strips with one lit frame for each edit that passed every check](https://kirasvg.github.io/cutctl/film/readme-models.jpg)

`cutctl bench-people` gives an agent 25 plain requests, such as "the street shot is too dark, brighten
it", and checks the finished edit. The strips show 18 single changes and 4 whole videos.

<details><summary>The numbers, and how far to trust them</summary>

| Edits with every check right | 18 single changes | 4 whole videos |
|---|---|---|
| Haiku 5.5, writing the edit file itself (cutctl before this) | 13 | 1 |
| Opus 5.6, writing the edit file itself (cutctl before this) | 16 | 3 |
| Haiku 5.5 with the plain steps | 17 (18 on a repeat) | 4 |
| Opus 5.6 with the plain steps | 18 | 4 |
| Qwen3.5 4B on an 8 GB Mac, offline, with the plain steps | 17 | 2 (2 on a repeat) |
| Qwen3.5 4B, after `new_video` and the fixes in the guide | 18 | 4 |

A direction, not a ranking. The footage is generated, most requests ran once, the scorer is ours, and
some steps were improved after seeing these requests. On three whole videos asked for later, the offline
model got two right. The scores say an edit does what was asked and avoids measured faults; they don't
say it is good. More in [editing with any model](guides/any-model.md).

</details>

`mcp --pack plain` gives a model 19 editing steps in seconds and names instead of the edit format.
cutctl puts the cuts on whole words and beats, and a request isn't finished while a fault can still
be measured. `cutctl assist` runs the same steps with a model on your computer or any
OpenAI-compatible server.

## Point at the frame

![The review page: the launch film, its timeline, one note to change and one to keep](https://kirasvg.github.io/cutctl/film/review.jpg)

`cutctl review` opens the edit in your browser. Watch it change, mark a moment and say what you want;
the agent gets the exact shot. Mark it Keep, and it stays the way it is until you say so.

## The commands

| | |
|---|---|
| `perceive` | Finds the shots, motion, people, speech and beat in your footage |
| `check` | Finds mistakes before anything renders |
| `render` | Makes the video. The same edit always gives the same frames |
| `critic` | Measures the export and lists what to fix |
| `review` | Opens it in your browser for notes |
| `deliver` | Reels, TikTok, Shorts, YouTube, WhatsApp, a ProRes master, subtitles and a cover |
| `resolve` | Carries on in DaVinci Resolve, or any editor that reads OpenTimelineIO |

There is more when you need it: find a moment by describing it (`find`), long-form to vertical shorts
(`shorts`), cleaning up a talking head by its words (`talk-edit`), two-camera sync (`multicam`) and
matching the pace of videos you admire (`teardown --profile`). `cutctl help WORDS` finds a command by
what it does.

## Built for agents

- **A small tool list.** 14 core tools, about 7 KB of schema. Add
  `--pack footage,shorts,multicam,resolve,…` or `--full` (88 tools) for more.
- **Errors that carry the fix.** A refused edit returns the failing path, the allowed values, a
  "did you mean" and a corrected operation.
- **Guarded edits.** Every change checks the revision it was based on. Undo restores the exact bytes.
- **No hung sessions.** Long calls stop with a structured timeout, and long renders run in the background.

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
`zoetro_*` and `studio_*` MCP tool names, still work.

Apache-2.0. The launch footage and sound are NASA's, public domain; NASA has no part in cutctl. Bundled fonts and other
third-party material are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

<!-- mcp-name: io.github.kirasvg/cutctl -->
