# Find shorts in long-form footage

Start with one original, unrotated SDR source with constant integer video
frame rate and an audio stream starting at the same zero timestamp.
The first profile accepts up to 30 minutes and 512 MiB. Use the original
source for both the transcript and the selected draft.

```sh
./studio perceive recording.mp4 --out perception --fps 3 --no-people --no-transcript
./studio transcribe recording.mp4 --asr whisper --language en > transcript.json
./studio shorts propose recording.mp4 --transcript transcript.json --query 'the exact phrase' --out shortlist.json
```

### Find the best moments: sentences, picks, score

When you don't know the phrase, let cutctl measure and the agent judge:

```sh
./studio transcribe recording.mp4 --asr whisper --words > words.json
./studio shorts sentences recording.mp4 --transcript words.json --out sentences.json
# read sentences.json, write picks.json (below)
./studio shorts score recording.mp4 --transcript words.json --sentences sentences.json \
    --picks picks.json --min 15 --max 60 --out shortlist.json
```

`sentences` splits the transcript into sentences (on `. ? ! । ॥ …` or a 0.8 s gap, at most
20 s each; a segment holding several sentences is split too), snaps each start and end onto
the measured speech energy, puts the boundary between touching sentences on the longest
silence between them, and measures the pause before and after each. It also prints the
rubric. Use a word-level transcript (`--words`): segment-level times inside a segment are
estimates, and short words like "No." can land a few hundred milliseconds early. With the
`large-v3-turbo` model, Hindi transcripts carry the danda, so sentences split cleanly.

Read every sentence, then write up to 40 picks. Each pick is a run of whole sentences:

```json
[{"from": "s5", "to": "s14", "hook_line": "Nobody tells you that your first product will probably fail",
  "scores": {"hook": 5, "coherence": 5, "payoff": 4, "value": 4, "emotion": 3},
  "why": "A contrarian claim, a funny proof (his mother bought three shirts) and a lesson that lands."}]
```

Score each 1-5. **hook** (30%): the first line stops a scrolling viewer. **coherence**
(20%): it stands alone, with no "as I said" or missing setup. **payoff** (20%): the point
lands or the story resolves. **value** (15%): no throat-clearing. **emotion** (15%):
conviction, humour or energy you can hear. Start a pick on the strongest line, not on the
greeting before it. `hook_line` must quote words from the first two sentences of the pick.

`score` refuses picks whose hook isn't in the span, whose scores are malformed, or whose
length falls outside `--min`/`--max`, and says why. It ranks the rest by weighted total
(0-100) and snaps the cuts: the start sits inside the pause before the first sentence
(up to 0.15 s of breath), the end inside the pause after the last (up to 0.3 s), so a word
is never clipped. A pick that starts or ends without a real pause gets a warning: listen
to it. The shortlist feeds `shorts select` like a phrase search, and selection re-reads the
source, transcript, sentences and picks, refusing if any changed. MCP:
`cutctl_shorts_sentences` and `cutctl_shorts_score`.

The scores are your judgement, not a measurement. Say so when you hand a short over, and
watch each candidate before choosing.

### Find a known phrase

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

### Rotated, HDR and screen recordings

Phone clips with a rotation flag, HDR colour or frame rates such as 29.97 are accepted: the short is built from the
upright, converted picture at a whole frame rate. `shorts select --follow cursor` (or `face`) moves the vertical crop
with the mouse in a screen recording, or with the speaker.
