# Moves: turning a note into a change

A note from the person ("it's too much", "I can't read it", "it drags") is a request for a
**move**, not a request to tweak whatever is nearest. Before touching `edit.json` for a note:

1. **Name the move.** Find the note's words in the table below. One note can need two moves; do
   them one at a time, in the order listed.
2. **Read that move's section** (`./studio guide <move>` prints just one).
3. **Write the note down as a check** wherever one fits: a profile threshold, a `"read"` flag,
   a `hook` on the shots, a refuse rule. A note that becomes a check can't get lost in the next
   round. Say in the shot's `note` which note it answers.
4. **Change, render stills at the same frames as before, compare side by side,** then render
   and run the critic.
5. **Keep the strongest moment.** Name it before changing anything and leave it alone.

| The note says | Move |
|---|---|
| too much, too busy, calm it, tone it down, the glows, too loud | `quieter` |
| boring, flat, safe, needs life, more energy, hit harder | `bolder` |
| drags, too slow, too fast, rushed, off the beat, timing feels wrong | `retime` |
| I don't get it, what is this, confusing, lost me | `clarify` |
| can't read it, too small, too quick, hard to see | `typeset` |
| looks muddy, too dark, washed out, colours fight, skin looks off | `regrade` |
| wrong order, cut this, that shot doesn't belong, show X earlier | `recut` |
| too many ideas, overloaded, simplify | `distill` |
| weak start, nobody will stop scrolling | `hook` |
| the music is wrong, sound is thin, effects are annoying | `resound` |
| almost there, tidy it, final pass | `polish` |

---

## quieter
Less of the thing the note names, with the point of view intact.
- **Assess.** What pulls the eye or ear more than its meaning earns: glow, saturation, motion,
  shake, flashes, a repeated whoosh? It is usually more than one place. Name the one accent that
  stays loud.
- **Change.** Remove before turning down: drop the second glow, the extra layer, the repeated
  sfx. Then lower what's left on the named part only (`amount`, `saturation`, `shake` `amount`,
  sfx `gain_db`). Lower saturation *around* the accent, not on it. Fewer moving things at once.
  Never solve quiet with blur, fog or grain over the work.
- **Verify.** Same stills before and after: the named part is calmer, the accent still lands.
  `check` shows no `refuse:` glow or stacking warnings.
- **Gone wrong** if the whole frame got darker or greyer, or the accent went quiet too.

## bolder
More conviction in one place, not more of everything.
- **Assess.** Which moment should hit hardest? Is it already the biggest change in picture and
  sound, or is everything at the same level?
- **Change.** Make contrast between moments: quiet the shot before the hit, then slam (scale,
  colour, `flash` on the beat, `impact` + `sub_drop`, a cut on the downbeat). Bigger type with
  `fit`, a stronger grade on the hit shot, a held frame before it. Use `spring`, `anticipate`
  or `squash` entrances for weight.
- **Verify.** `hook` and `beat_sync` in the critic; stills either side of the hit look clearly
  different. `flashing` still passes.
- **Gone wrong** if every shot got the same boost, so nothing stands out.

## retime
Change when things happen, not what they are.
- **Assess.** Where does attention drop (a shot holding after its idea has landed) or get lost
  (text gone before it's read, a cut before the action finishes)? Read `pacing_arc`,
  `longest_shot`, `reading_time` and `beat_sync`.
- **Change.** Shorten shots once their idea lands; lengthen ones that carry words. Move cuts onto
  beats or into actions (`./studio suggest` gives cut-on-action points). Cues tied to speech
  start on the word (captions do this; for titles, use the transcript's word times). Vary shot
  lengths with what they hold: a constant length per shot reads as a metronome.
- **Verify.** `beat_sync` lock, `reading_time` PASS, and the pacing arc moves the way the story does.

## clarify
Make the one point land for someone seeing it once.
- **Assess.** Write the point in one plain sentence. Which shot shows it? If none does, that's the problem.
- **Change.** Put the thing being talked about on screen when it's named. Cut shots that add no
  new information. Hold the key shot longer. Label it in plain words if it can't be shown.
- **Verify.** Read the shot notes in order: each adds something the previous didn't.

## typeset
Words that can be read at a glance on a phone.
- **Assess.** The critic's `text_size`, `reading_time`, `text_contrast` and `text_safe_zone`
  name the layers. Look at them at full size, not in a contact sheet.
- **Change.** At least 60 px at 1080 wide (`size` 0.031 of a 1920 frame, or more with `fit`).
  About 0.3 s a word and 1 s at minimum while it stands out. Contrast from a `stroke`, a backing
  `rect` or a darker grade behind it; `"color": "auto"` picks a readable colour. Keep it out of
  the platform's UI (`"platform"` in edit.json, `"at": "auto"`). One typeface family, two at most.
- **Verify.** The four text checks pass; stills at the moment each line appears and halfway through.

## regrade
Colour that serves the subject.
- **Assess.** `./studio palette` on a still: is skin natural, are the darks blocked, do two
  shots that should match look different?
- **Change.** `grade` exposure and gamma first, then contrast, then colour (`warm`, `teal`,
  `saturation`). Match neighbouring shots before styling them. Bake the shot's grade to a LUT
  (`./studio lut`) when it should apply to several shots.
- **Verify.** Stills of neighbouring shots side by side; no clipped skin; text contrast still passes.

## recut
Change the order or the selection.
- **Assess.** Murch's order: emotion, story, rhythm, eye trace, screen direction, 3D space.
  Which shot breaks the first two? Does the opening raise a question the end answers?
- **Change.** Reorder shots, drop shots, find better moments with `./studio sheet --step`.
  Plan the cuts as a chain (`hook` on each shot) so the eye lands where the next shot needs it.
- **Verify.** `jump_cuts`, `shot_variety`, `match_chain`; read the shot notes top to bottom as a story.

## distill
One idea per shot, one point per piece.
- **Assess.** List every idea on screen: titles, graphics, effects, sounds. Which serve the point?
- **Change.** Remove ideas that don't serve it, starting with effects. Merge two shots that say
  the same thing. One effect per shot, used where it means something.
- **Verify.** `check` shows no `refuse:` or "same effects and layers" warnings.

## hook
Something in the first second that makes this audience stop.
- **Assess.** What is in frames 0-25? Is the strongest picture, word or sound there, or saved for later?
- **Change.** Open on the best moment (it can return later), a sound hit on frame 0, a title that
  raises a question the piece answers. No black first frame.
- **Verify.** Critic `hook` and `first_frame`; the first still alone would make you stop.

## resound
Sound that marks moments rather than filling space.
- **Assess.** Is the voice clear? Do effects land on cuts and hits that matter, or on everything?
  Does the score's key fight the hits? (`./studio key` on the music.)
- **Change.** Cut repeated sfx before lowering levels. Tune hits to the key (`"tune": true`).
  Duck the score under speech (`keep_audio`), pump chords on kicks for drive. Silence before a
  hit makes the hit.
- **Verify.** `loudness`, `true_peak`, `silence`; the person listens on a phone speaker and on headphones.

## polish
Small fixes, nothing new.
- **Assess.** Run every check. Look at every shot's middle frame and every cut at full size.
- **Change.** Only fix what a check or a still shows. No new effects, no new ideas.
- **Verify.** The critic passes; nothing the person liked has changed.

---

## Refuse unless the brief asks
Each of these makes work look cheap. `check` flags the measurable ones as `refuse:` warnings.
If the brief asks for one by name, add `refuse-ok` and the reason to that shot's `note`.

- **Stacked effects.** Bloom, grain, halation, blur, light leaks and lens tricks piled until the
  work softens. One finishing effect that means something.
- **Glow on everything.** Light is a cue: it goes where the eye should go.
- **The same move everywhere.** One entrance, transition or sound on every beat weakens every beat.
- **Template captions.** White bold words with one yellow word popping. Give captions the piece's
  own type, colour and motion.
- **Close-ups with no reason.** A cut to a detail answers something the viewer just wondered about.
- **Cutting to a metronome.** Cut to the music's structure (downbeats, builds, drops) and to
  action, not to a fixed number of beats per shot.
- **Cameras that ease to a stop.** A punch-in or push keeps moving through the cut, so motion
  joins motion.
- **A tour of features.** Follow one subject through one story.
- **Copy that sounds like an ad.** Buzzwords, slogans, a label over every headline.
- **Invented facts.** Never put a number, quote or name on screen that the brief or footage doesn't give.
