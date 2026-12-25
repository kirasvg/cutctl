# Editing intelligence, match cuts and references

Cut points, match cuts planned on the thirds, the director's review, and learning from reference videos.

## Editing intelligence

`./studio suggest clipA clipB ... --out DIR [--bpm 150 | --music track.wav]` proposes:
- **cut-on-action points** per clip (where movement starts; cutting a beat into an action
  hides the cut), each with its shot size, where the viewer is looking, and how far it sits
  from the beat grid;
- **match cuts** between clips: out and in points where the layout matches and the viewer's
  eye stays in the same place (`shape_match`, `eye_trace`), with a `match_cuts.jpg` sheet
  pairing the two frames. Tested: on synthetic clips it finds the exact crossing points.

The critic adds shot grammar: `shot_variety` (shot sizes and the longest run of one size),
`jump_cuts` (same size and framing either side of a cut) and `pacing_arc` (mean shot length
by third, and the shot-length spectrum slope; about -1 is the "1/f" rhythm films trend
towards, which describes rhythm but doesn't predict quality).

### Director's review (do this before handing over)

Walter Murch ranks what makes a cut work: emotion 51%, story 23%, rhythm 10%, eye trace 7%,
2D screen plane 5%, 3D space 3%. cutctl measures the bottom four; you judge the top two.
For each section of the edit, write one line each:
1. **Emotion:** what should the viewer feel here, and does this shot order make them feel it?
2. **Story:** what new information or joke does each shot add? Cut any that add nothing.
3. **Rhythm:** `beat_sync`, `pacing_arc`, `cut on action` from `suggest`.
4. **Eye trace:** `match_cuts` / attention points; does the eye land where the next shot needs it?
5. **2D/3D continuity:** screen direction and shot size (`shot_variety`, `jump_cuts`).
If you must give one up, give up from the bottom of the list, never emotion or story.

### Match cuts planned on the thirds (`hook`)

Plan where the eye goes across each cut. Each shot can carry:

```json
"hook": {"in": "BR", "out": "TL", "cut": "graphic", "glyph": "circle", "carry": "she points up-left"}
```

Points are the nine thirds points `TL TC TR / ML C MR / BL BC BR`, `[x, y]`, or `"full"`.
`cut` says how this shot is cut into: `graphic` (same shape, same place), `motion` (movement
carries on), `eye` (the point of attention carries over), `full` (something fills the frame),
`sound` or `hard`. `glyph` (`circle rect hline vline diag blob dots streaks vanish face text`)
is the shape the eye is on. `check` runs the plan: a linked cut whose out and in points are
apart, a graphic cut between different shapes, a shot whose eye travels with nothing to
carry it, a chain of mostly hard cuts. `render` then measures where the viewer is likely
looking (Apple Vision attention) on the frames either side of each linked cut; the critic's
`match_chain` reports jumps, and `<video>.chain.jpg` shows each pair with the thirds, the
plan (cyan rings) and the measurement (magenta dots). Text pulls attention, so a title on
the frame moves the measured point: that's real, not noise.

## Learning from references (`teardown`)

`teardown` measures finished videos the person admires and writes, per video,
`teardown.md` (plain-language numbers), `teardown.json`, `rhythm.png` (one strip showing
segments in their colours, cuts, the beat grid, energy, on-screen text and level) and
`shots.jpg`. It measures pace and segment lengths, strobe/flash use, cut-to-beat lock,
tempo, loudness, the opening, energy sections, brightness/contrast/saturation, shadow and
highlight tint, main colours, and every piece of on-screen text with its timing, size and
position (Apple Vision text recognition).

- `--profile <style>` turns one or more references into `profiles/<style>.json`, so
  `critic --profile <style>` checks your edit against the references' pace, sync, loudness
  and opening. Every reference passes its own profile.
- `--compare my/teardown.json` (a teardown of your own export) prints a side-by-side table.

Use the numbers to set your tempo, segment lengths, text size and placement, and grade.
They describe what the reference does, not why it works: watch `shots.jpg`, read the text
timeline, and name the ideas yourself. Use references to learn a style; don't copy a
specific video's content, text or look wholesale.

### Studying a link

`cutctl teardown https://...` fetches a reel with yt-dlp (`brew install yt-dlp`) into the teardown's
`references/` folder with a note of where it came from, and measures it. Public links only, no sign-in. It is for studying
pace and structure: never put the downloaded picture or sound in an edit.
