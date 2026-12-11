# Workflow recipes

Four complete workflows, each from raw footage to a checked export. Every step is a
command you or an agent can run. Each one links to the guide with the details.

## Long-form recording to a vertical short

Find a moment by its exact words, then build a 9:16 draft around it.
[Guide](../guides/long-form-shorts.md)

```sh
cutctl transcribe recording.mp4 --asr whisper --language en > transcript.json
cutctl shorts propose recording.mp4 --transcript transcript.json --query 'the exact phrase' --out shortlist.json
cutctl shorts select recording.mp4 --transcript transcript.json --proposals shortlist.json --id segment-2 --out short
cutctl render short/short.edit.json --draft --scale 0.5 --out short/draft.mp4
cutctl render short/short.edit.json --out short/final.mp4
cutctl critic short/final.mp4 --out short/critic
cutctl deliver short/final.mp4 --out short/delivery --preset reels --preset shorts
```

Read the transcript segment before using it on screen: transcription can be wrong.

## Talking head: remove the quiet gaps, then hand off to Resolve

cutctl proposes quiet ranges from the sound only. You choose which ones to cut, audition
them, then commit. Undo restores the exact previous file. [Guide](../guides/talking-head.md)

```sh
cutctl talk-cleanup project/edit.json --out project/quiet.json
cutctl talk-cleanup project/edit.json --report project/quiet.json --accept quiet_ID --audition project/audition
cutctl talk-cleanup project/edit.json --report project/quiet.json --accept quiet_ID --commit
cutctl resolve --otio-handoff project/resolve-bundle -- project/edit.json
```

## Match the pace of videos you admire

Measure reference videos, save their numbers as a critic profile, and check your cut
against it. [Guide](../guides/editing.md)

```sh
cutctl teardown ref1.mp4 ref2.mp4 --out refs --profile my-style
cutctl critic my-cut.mp4 --profile my-style --out critic
cutctl teardown my-cut.mp4 --out mine --compare refs/ref1/teardown.json
```

## Two-camera podcast

Measure the sync between two angles, then cut between them from an explicit list.
[Guide](../guides/multicam.md)

```sh
cutctl multicam sync angle-a.mov angle-b.mov --start-frame 0 --end-frame 250 --out sync.json
cutctl multicam cut angle-a.mov angle-b.mov --sync-report sync.json --cuts cuts.json --out podcast
cutctl render podcast/multicam.edit.json --draft --scale 0.5 --out podcast/draft.mp4
cutctl critic podcast/draft.mp4 --out podcast/critic
```

With an agent, start the MCP server with the matching pack, for example
`cutctl mcp --pack shorts` or `cutctl mcp --pack multicam`.
