# Search long-form footage for a short excerpt

Start with one original, unrotated SDR source with constant integer video
frame rate and an audio stream starting at the same zero timestamp.
The first profile accepts up to 30 minutes and 512 MiB. Use the original
source for both the transcript and the selected draft.

```sh
./studio perceive recording.mp4 --out perception --fps 3 --no-people --no-transcript
./studio transcribe recording.mp4 --asr whisper --language en > transcript.json
./studio shorts propose recording.mp4 --transcript transcript.json --query 'the exact phrase' --out shortlist.json
```

Look at the contact sheet and read the surrounding transcript before
selecting a candidate. The search uses a literal Unicode-normalized
phrase within a single segment. It keeps the whole segment, rounds out
to the source frame grid and includes up to a second of neighboring
context on either side, within its 3–30 second range. An empty result
means no eligible segment matched. It does not establish that the phrase
was absent from speech.

```sh
./studio shorts select recording.mp4 --transcript transcript.json --proposals shortlist.json --id segment-2 --out short-draft
./studio check short-draft/short.edit.json --json
./studio render short-draft/short.edit.json --stills 0 --scale 0.5 --out short-draft/stills
./studio render short-draft/short.edit.json --draft --workers 1 --scale 0.5 --out short-draft/draft.mp4
./studio critic short-draft/draft.mp4 --out short-draft/critic
```

Use an ID that appears in the shortlist. Selection rereads the source
and transcript digests and recomputes the shortlist before writing a new
9:16 edit. It keeps the original audio in one uninterrupted shot. Adjust
`focus` after reviewing the crop, and check whether the excerpt preserves
the speaker's meaning. It does not generate captions or mark a result as
approved. Final export still requires the normal brief, concept, critic
and human review.

MCP equivalents are `cutctl_shorts_propose` and `cutctl_shorts_select`,
using file, transcript, query or proposals and id, and the fresh output path.
