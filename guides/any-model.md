# Editing with any model

A large model can edit by writing `edit.json`. A small one gets lost: it has to know the format,
work out exact times, and notice its own mistakes. cutctl can do those three parts itself. The model
then only has to understand the request.

## What cutctl takes over

| The model would have to | cutctl does it instead |
|---|---|
| read files and transcripts to learn what is there | one page of plain text: every shot, every clip, who says what and when, what moves, the beat |
| know the edit format | 19 editing steps in seconds and names: `new_video`, `set_shape`, `add_shot`, `add_speech`, `change_text`, `set_look`, `replace_background`, `cut_to_beat`, `cover_speech`, `polish`... |
| find the frame where a word ends or a beat falls | cuts land on measured word edges and beats |
| find when something happens in the picture | `find_moment "a red car"`, or `when_seen` on a text (needs `find --setup` once) |
| spell shot names exactly | "the Maya shot" finds `maya`; a wrong name comes back with the right ones |
| check the result | `finish` refuses while something measurable is wrong, then shows the request beside what really changed |
| not get stuck | a call that failed is not run a second time; after five failures in a row it stops and says what is missing |

What `finish` measures: a line cut off in the middle, a stumble left in, a green screen still visible,
words too small or too short to read, cuts off the beat, and a length that isn't the one asked for.
Things that were already so before the request are left alone, except a length the person asked for.

## Craft an editor would expect

AI-made edits mostly fail on finish rather than on mistakes. In a blind study of 896 of them, editors marked
down too few picture changes, still shots held too long and footage used twice
([Timeline-Bench](https://arxiv.org/pdf/2609.35143)). cutctl counts those three from the edit
(`lib/rhythm.py`) and gives any model three ways to fix them:

- `cover_speech` shows other footage while somebody keeps talking. Give the words it should be shown over, or
  let it pick a place; it chooses a part of the clip that isn't in the edit yet.
- `polish` adds small zooms where a new thought starts, a slow push on pictures where nothing moves, a closer
  view across a jump cut, and a music fade at the end. It never changes what is said or shown.
- `finish` mentions what is still slow, repeated or jumpy, but only when most of the video was made in this
  request, or the person asked for something livelier. It is advice: the model may ignore it.

`check` also warns when the same footage appears twice. None of this measures whether the idea is any good.

Shots with an open Keep note are locked: the steps refuse to change them, or the sound and captions over them, and the
model is told to say so.

## Ways to use it

**In the review page.** Open Chat. It lists Claude Code and Gemini CLI when installed, *Model on this Mac*
when llama.cpp and a model file are there, and *Your model server* when `CUTCTL_MODEL_URL` is set.
After every reply the page measures the edit and sends faults back to the agent once.

**From a terminal.**

```bash
cutctl assist my.edit.json "make the title bigger and pink"
```

runs the largest `.gguf` in `~/.cutctl/models` with llama.cpp (`brew install llama.cpp`). For a model
anywhere else that speaks the OpenAI chat format:

```bash
CUTCTL_MODEL_KEY=... cutctl assist my.edit.json "..." --url https://host/v1 --model name
```

Without a request it prints the page the model reads, which is also a quick way to see an edit.
The model gets text and the steps, never your files. With a server that isn't on this computer, that
text (shot names, transcript, request) goes to that server.

**From any MCP client.** `cutctl mcp --pack plain` lists the steps, `render`, `critic` and `deliver`, and leaves out
the guarded operation tools. Add `--pack plain,review` for the guide, checks and notes as well.

## What the steps can't do

They cover common edits. Layer animation, masks, sound design, transitions and everything else in
`cutctl catalog` still need `edit.json`, and a model that can write it. The two mix freely: the
steps keep whatever is in the file.

## Measuring it

`cutctl bench-people --agent claude --model NAME --out runs/` gives an agent plain requests on generated
footage with known answers and scores the finished edit, never what the agent says about it. The first set
of nine was used while building the steps. `--set second` is nine more that were written afterwards.
`--set whole` asks for four whole videos and scores the craft points above as well. `--set fresh` is three more whole
videos, written after `new_video`.

| Edits with every check right | 18 single changes | 4 whole videos |
|---|---|---|
| Haiku 5.5, writing the edit file itself (cutctl before this) | 13 | 1 |
| Opus 5.6, writing the edit file itself (cutctl before this) | 16 | 3 |
| Haiku 5.5 with the plain steps | 17 (18 on a repeat) | 4 |
| Opus 5.6 with the plain steps | 18 | 4 |
| Qwen3.5 4B on an 8 GB Mac, offline, with the plain steps | 17 | 2 (2 on a repeat) |
| Qwen3.5 4B, after `new_video` and the fixes below | 18 | 4 |

Read this as a direction, not a ranking. The footage is generated, most requests ran once, the scorer is ours, and
some steps were improved after seeing these requests, the whole-video ones included. The scores say the edit does
what was asked and avoids measured faults; they don't say it is good. On the last
run every 4B edit took between 24 seconds and about two minutes.

With the plain steps but without `cover_speech`, `polish` and the craft advice, Haiku got none of the four whole
videos fully right, which is why those three exist. The 4B's whole-video misses looked like judgement: a stray extra
shot, a piece of footage used twice, a picture held too long. Reading its steps one by one showed that many were ours.
It took a good first cut apart because `finish` asked it to look again, was told nothing had changed after it
had moved a shot, and nudged lengths by hand because a cut was left off the beat. Those are fixed, and `new_video` makes the first cut.

On the three `fresh` requests it got none fully right at first, and two or three of three after those fixes. A silent
teaser still holds a picture too long on some runs. Since the fixes came from these requests, none of the 25 is unseen
any more, and the larger models weren't run again with the new steps.
