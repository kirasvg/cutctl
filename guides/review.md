# Review: watching agents work and leaving notes on frames

`./studio review [edit.json or folder ...] [--port 7317] [--open]` serves an editor-style
page at `http://127.0.0.1:7317/` (this machine only). It needs nothing beyond Python's
standard library and the files cutctl already writes.

## What the person sees

- **Now and Rendered.** *Now* is the edit as it stands: a small film that is rebuilt a few seconds after
  every save, whoever made it. Unchanged shots are reused, the shot under the playhead comes first, and
  parts still being made are dimmed on the timeline. *Rendered* shows finished versions. `V` switches.
- **Program monitor.** The selected revision, frame-accurate. Toggle the platform safe
  zones (`S`) and the text boxes measured at render time (`T`). **Live** shows the frame an
  agent is rendering right now.
- **Timeline.** Ruler with beat ticks; Notes; Critic (warnings at the times they name, blue
  dots for review moments); V2 layers; V1 shots with thumbnails and transition marks; A1
  score, A2 sound effects (with each cue labelled), A3 location sound and the mix, drawn
  from the render's stems on one shared scale, so a buried effect looks buried.
- **Agent bar.** One line in the header says what the agent is doing now: **working** (with
  the command and render progress filling the bar), **needs you** (it asked a question),
  **last run failed**, or idle with its latest words. Click it (or `G`) for recent activity;
  there is no log panel, because the conversation happens on the notes.
- **Compare.** `C` cycles A only, flip (`F` swaps A and B), wipe (drag the line) and side by
  side against revision B. B follows A by shot, so a retimed revision still lines up.
- **Stems.** `M` and `S` on the score, effects and location tracks mute or solo them; playback
  then comes from the render's stems (Web Audio) instead of the finished mix.
- **Render menu.** Draft, full render, critic and exports, with progress and **Stop**. A full render still
  needs the brief and concept files.
- **Media, Chat and speaking.** See the next section.
- **Shot, Words, Changes.** Shot has fields for the text, size, colour and timing the person can change
  directly; **Undo my edit** puts it back unless someone has changed the edit since. Words lists what is
  said: click a word to go there, drag across words to mark that range. Changes says in plain words what
  each save did and who made it. `notes` and `next` tell agents about hand edits, so they keep them.
- **Notes, Critic.** Notes are conversations: the agent's replies and yours sit under each note, with a reply box on the selected one; its questions sit at the
  top until you answer. Shot shows the shot under the playhead with its `edit.json` pointer,
  layers and cues. Critic jumps to the times its checks name.

Shortcuts: `Space`/`K` play, `←`/`→` frame (`Shift` one second), `↑`/`↓` cuts, hold `R` while
playing to sweep a range, `I`/`O` range, `X` whole shot, `B`/`P`/`A` region, grease pencil and
arrow, `⌘Z` undo a stroke, `N` note, `Shift`+`N` keep note, `⌘↵` save, `Esc` clear, `?` all of
them. Drag on the picture to mark a region or draw; drag on the timeline to mark a range.

## Media, chat and speaking

**Media.** Drop clips, pictures, sound or plain text anywhere on the page. Files are checked, then copied to
`media/` in the project and listed in `media/library.json`. **Link from this Mac** uses a file where it is, for
big footage. Clips are analysed in the background (`perceive`, one at a time, never during a render); the sheets
and `footage.json` are in the item's `looked` folder. Remove moves a copy to `media/removed`, only unlinks a
linked file, and refuses while the edit uses it.

**Chat.** cutctl has no AI. If Claude Code or Gemini CLI is installed and signed in, the Chat tab starts it
in the project folder and shows its replies beside the live preview. Each message carries the frame, the shot,
a single text element on screen and any marked range, so "make this bigger" is enough. There is one conversation
per project. **Stop** ends the reply. **Undo this** puts back every small text file the latest reply changed
(edit, plan, captions, graphics), and refuses if any has changed since; renders are left alone.

What the agent can reach:

- Claude Code runs in its restricted mode with file tools for this folder only, plus cutctl's tools confined to
  it. It has no shell, web or other tools, and none of the person's own settings, skills or servers.
- Gemini gets the same list through its settings file. That path has not been checked against a live reply.
- Outside the folder, cutctl's tools open only files the person linked, or that the edit used before the
  agent touched it. That list is in `~/.studio/links.json`, where the agent can't write.
- API keys in the shell are not passed on, so a message uses the person's own sign-in, never a metered key.
- Messages, and whatever the agent reads, go to that agent's maker. The conversation is kept in
  `~/.studio/chat`.

**Speaking.** Hold `M`, or a microphone button, and talk. On release the words appear in the message or note to
read before sending. Whisper runs on this machine and the recording is deleted at once.

## The look

cutctl's review page uses a graphite surround so the picture carries the color.
Orange marks identify the person's notes, drawn regions and playhead. Keep marks
use a dashed outline. The timeline keeps clip fills neutral and uses quiet hues
to separate audio stems. The interface uses bundled IBM Plex Sans and Mono, so
it works offline.

## Notes

A note is a frame or range of one revision, optionally a region of the picture (fractions
of the frame), plus text and a kind (picture, sound, text, timing, motion, colour, story,
other). cutctl records its context when it is made: every shot it touches with its
`shots[i]` pointer and the layers on screen (`shots[i].layers[j]`), text the region covers,
sound cues within half a second (`audio.sfx[k]`), critic warnings and review moments at those
times, and a still (plus a crop of the region). Strokes drawn on the picture (pen and arrow,
in frame fractions) are kept on the note, give it its region, and are burnt into the still
and crop. Notes live in `<edit>.notes.json` beside the edit, stills in `<edit>.notes/`.

A **keep** note (`"intent": "keep"`) is the opposite: something the person likes. It isn't a
task, so `next` doesn't count it, but `notes` lists keep notes first and checks each one
against the latest render: the middle frame of the kept range (inside its region) is compared
with the same moment found by its shot anchor, and a mean change above 6 (of 255) is reported
as CHANGED. Encoding noise is about 1-2.

A note is anchored to the shot that holds most of its range, as frames within that shot. On
another revision it is shown at that shot's new position, so retiming the edit doesn't
strand it; if the shot is gone, the page and the agent view say so.

## What agents do

1. `./studio next <edit>` reports open notes first.
2. `./studio notes <edit>` prints each open note with where it is, the pointers to change,
   nearby cues, critic findings and stills (`--json` for the raw data, `--all` for resolved
   ones). Open the still or crop before deciding what the note means.
3. Tell the person what you're trying, on the note: `./studio say <edit> "Layering a click on
   each shutter instead of more gain" --note 2`. It joins that note's conversation and shows
   in the agent bar; without `--note` it only shows in the bar. Read the person's replies on
   the note in `./studio notes`.
4. Fix it, render a new revision (`--note "what changed"`), run the critic.
5. `./studio notes <edit> --resolve 2 --reply "Layered a click; shutters now -4 dB under the
   drums, true peak -1.2 dBTP"`. Use `--wontfix ID --reply "why"` when a note conflicts with
   the brief or the floor, and `--on ID --reply` to answer on a note without closing it.

When a note can be read two ways, ask rather than guess: `./studio say <edit> "Louder pop, or a
different sound?" --ask [--note 3]`. The page shows the question and the header turns to
*waiting on you*; `next` reports `waiting` until it is answered, and `notes` prints the answer.
Keep notes are never resolved by an agent; the person releases them.

`./studio resolve` puts open notes on the new timeline as markers (red to change, green to
keep, spanning their range) and into the `.otio`.

MCP: `cutctl_notes` (read, reply, resolve) and `cutctl_say` (`ask: true` for a question).

## How it stays fast

- One HTML file, no framework or build. The timeline is two canvases: tracks are redrawn
  only when the view or data change; the playhead layer is redrawn per video frame
  (`requestVideoFrameCallback`).
- Video is served with byte ranges and cached by the browser, so seeking is instant.
- Waveforms (1,600 peak and RMS buckets per stem) and a filmstrip sprite are computed once
  per revision and cached beside it.
- One server-sent-event stream per page. The server tails the activity log and polls a few
  file timestamps four times a second; the page refetches state only when something changed.
- Stems for mute and solo are fetched and decoded only when a track is first muted or soloed.
- Writes need an `X-Studio` header (a cross-site page can't send one without a preflight
  this server never grants) and a local `Host` (stops DNS rebinding).

## Layout and timeline details

The agent message gets room before the Edit and Revision selects; full selected names are
available in each select's tooltip and accessible name. Playback controls stay inline when
they fit the monitor pane. Otherwise one `⋯` disclosure contains Compare, SAFE/TEXT/LIVE,
start/end, volume and info. Escape or an outside click closes it.

**Panel** or `]` collapses the right panel. **Tracks** shows checkboxes and compact, normal
or tall track heights, plus keyboard-accessible mute/solo buttons. Hiding an audio track
does not mute it. Scroll vertically to reach all tracks; the ruler stays pinned.
Shift+wheel or horizontal scrolling pans time; command/control+wheel zooms. Arrow keys
resize the focused timeline divider. Preferences use `studio.review.ui.v1` in localStorage;
invalid or unavailable storage falls back to defaults.

Hover a shot, layer, sound cue, critic mark or note for full text and pointers. Cue labels
that would collide are skipped; their ticks and full details remain. Click an item or use
Shot's **Timeline item** selector for details. Shot/layer/cue pointers have **Copy** buttons;
if clipboard access is unavailable, select and copy the fallback text. Old renders can lack
a matching pointer in the current edit; the page says so.

`,` / `.` step one beat when BPM is present. Pointer range drags snap to the nearest cut or
beat within three screen pixels; Alt bypasses snapping. A right edge at boundary frame 20
means an inclusive range ending on 19. I/O and hold-R remain frame-exact. **Focus**, Shift+F
or double-clicking the picture hides the timeline and side panel; Exit focus or Escape
restores the layout. Lowercase F still flips comparison. The compact composer expands on
focus or when a range, region or drawing is marked; drafts survive tab switches. Empty note
lists show a short shortcut card. Reduced motion removes decorative animation and fading,
while deliberate video playback remains available.

## Compact and structured agent output

- `./studio notes <edit> --json` remains an array, with an additive `todo` on each note.
- `./studio notes <edit> --agent-json` returns the versioned `studio.notes.agent/1` envelope:
  `edit`, `latest_revision`, `notes`, `questions`, `next_command`, `visual_review`.
- `./studio notes <edit> --brief` prints at most 40 lines, prioritising KEEP protections
  and questions. It names omitted notes, KEEP entries and questions and gives the command
  for full context. Long text is shortened only in this summary. `--all` includes closed notes.

`schemas/notes.schema.json` describes the envelope using JSON Schema draft-07, supported by the
installed validator without upgrading packages. Each note's `todo` includes candidate
`pointers`, `mapping` (`current`, `remapped`, `unmapped`), current textual `context`, advisory
`suggested_moves` with `matched_words`, and staged `verify` commands. Every command has an
argument list, a shell-quoted string, and a condition describing when it applies. Read the
matched move with `studio guide` before choosing a change. No-match and negated language
may produce no suggestion; keyword matching is not an interpretation of the person's intent.

Open change notes with valid anchors can carry check → matched stills → render with
`--note` → critic commands, using the edit's profile/BPM/platform. The separate `resolve`
command is conditional: only after checks and review, replacing its reply placeholder with
what changed and actual measurements. Never run it automatically. KEEP notes and closed or
unmapped notes have no verification/resolve commands. Unanswered questions block the action
path until the person replies. Stale historical pointers are replaced with current context
when a shot can be mapped; inspect those candidates before changing anything.

Text includes available shot/layer/cue/critic and region context; it cannot establish visual
or audio correctness. Follow AGENTS.md's still and critic-sheet review and explicitly name
what the person must verify by eye and ear. The JSON path never opens an image on the
agent's behalf. MCP `cutctl_notes` accepts `json`, `agent_json`, `brief`, and `all`; its
default text output and existing reply/resolve arguments are unchanged.

## Plan and execute archive retention

```sh
./studio prune projects/example/edit.json --dry-run --keep-last 3
```

This emits a complete `studio.prune.plan/1` JSON plan (`schemas/prune.schema.json`), not a
cleanup operation. MCP exposes `cutctl_prune` with `edit`, optional `keep_last`,
and required `dry_run: true`. No flag disables note/KEEP/verdict protection.
Planning deletes nothing. To execute, explicitly save and inspect the complete plan:

```sh
./studio prune EDIT --dry-run > plan.json
./studio prune EDIT --execute plan.json
./studio prune EDIT --resume sha256:PLAN_ID
```

Execution regenerates the exact plan under exclusive lifetime, feedback and index
locks, refusing stale files, metadata or retention. `cutctl_prune_execute` accepts
`edit` and exactly one of `plan_file` or `resume_id`; it is destructive. The journal
is beside the edit in `.EDIT_FILENAME.prune/PLAN_HASH/`. Each unlink has durable
intent and progress; index transitions are journaled as well. Resume only accepts
unchanged edit/feedback/index except its own recorded transitions. A conflict stops
further deletion and retains evidence; do not delete or edit a pending journal.
Completed resumes return the recorded result without repeating deletion.

Affected revisions show `pruning`, then `pruned`, with metadata and saved stills
retained. Review history labels unavailable media; playback/comparison and decoding
refuse it, and notes JSON reports `unavailable_revisions`. Render skips unavailable
predecessors. The result reports logical bytes processed and an observed free-space
delta, which is not attributable reclaimed storage. Locks guard cooperating writers;
stat checks do not protect against a hostile filesystem owner.

The planner keeps the latest K numbered records (K may be zero), newest available
completed final and draft, incomplete `rendering` records, explicit pins, and all
versions referenced by notes, threads, asks or verdict/acceptance records. Resolved
and wontfix notes still count. “Available” here means a nonempty regular archive
with completed metadata; this is not a video decode/quality check. A missing latest
video does not displace an older available final/draft from retention.

Pins use a revision record's `pinned: true` or a feedback-store `pins` array of
revision numbers; this slice reads pins but adds no pin-writing command. Machine
references can be revision numbers, matching edit/media digests or known rendered
video paths. A digest matching multiple records retains all of them. Malformed,
unanchored or unresolved references refuse the plan, including future acceptance
encodings that need an explicit reader. The later person-verdict feature must
extend that reader if it adds a different representation or storage location.

Only canonical `<edit-stem>.revisions/<version>/render.mp4` and the four named
`render_stems/{score,sfx,location,mix}.wav` files may be candidates. Paths come from
the edit's canonical archive convention shared with doctor, not arbitrary index
paths or requested-output aliases. Candidate/ancestor symlinks, escaping/noncanonical index
paths, special files, different-device candidates and malformed metadata refuse.
Sidecars, comparison stills, notes, unknown files, operation snapshots and journals
are preserved. Metadata files are bounded to 8 MiB each and 10,000 revision records.

The plan includes input digests, candidate inode/device/link counts and timestamps,
retention reasons and a deterministic plan ID. Allocation is counted once per
inode; logical bytes count pathnames. `fully_unlinked_block_upper_bound_bytes`
excludes inodes with links outside the candidate set. It is still **not guaranteed
space freed**, because clones, snapshots, compression and open file handles can
retain storage. This slice deliberately offers no “bytes freed” claim.

Render holds a shared per-edit lifetime lock from version allocation through
rendering, archive publication/comparison and final metadata. Planning requires
that lifetime lock exclusively and nonblocking, followed by shared feedback and
revision-index locks, in that order. A busy cooperating render/writer returns a
`prune.busy` diagnostic. A render waits for a planner to release its lifetime
lock. Crashes release kernel locks; stale `rendering` records remain protected.
Locks coordinate cooperating writers, not hostile filesystem owners or older
programs that ignore the lock. Dry-run can create zero-byte coordination lock
files but does not rewrite project, feedback, revision or media contents. Do not
delete lock files to bypass an active owner.

MCP edit paths are passed after the CLI end-of-options marker, so flag-like
filenames remain data. A confined child tool also refuses attempts to change or
disable its inherited workspace; it cannot widen that root through argv.


## Scoped person verdicts

Open **Your verdict** in the review page. Choose the rendered revision or a stable
shot ID, choose **Picture**, **Sound**, or **Picture + sound**, then **Accept**,
**Needs fixes**, or **Reject**. An optional reason stays with the judgment. Picture
review never establishes that someone listened. Critic failures still apply to an
accepted render; a verdict does not change a diagnostic's measured acceptance level.

Records append to the existing notes store under `verdicts` (`schemas/verdict.schema.json`).
They bind the render revision, the render index's recorded project digest (edit plus
brief/concept), exact media and sidecar SHA256, stable shot/range and actual media
rate, current edit head, server time and local review session. The full revision
scope means the rendered artifact, including a partial/draft artifact, not every
shot in the project. Legacy shot sidecars without IDs allow revision verdicts only;
missing edit digests or unverified media/ranges require a new render first.

Submission rechecks those bindings under lifetime/document/feedback/index locks.
A changed head, render index, media or sidecar refuses with a refresh message. The
page loads its primary video with the bound digest in the URL. Cached state digests
are keyed by file identity/size/timestamps; submit always hashes/probes freshly.
Earlier records remain intact. A later judgment supersedes only the same revision,
target and picture/sound scope. New revisions or changed edit/media become stale;
no verdict transfers to a new render. Exact undo to the same edit and unchanged
latest media can restore a current match; it does not approve a new artifact.

The server assigns `actor: person` only on this explicit review route; no cutctl
CLI/MCP writer or caller-supplied actor exists. This is **local surface provenance**,
not human authentication: browser automation or direct filesystem edits can imitate
it. Arbitrary note author strings are not verdict authority. The session identifies
a review-server run; it does not distinguish individual reviewers.

`studio notes EDIT --agent-json` exposes `human_verdicts` read-only, including current,
stale, superseded or unverified state. Markdown/brief notes summarize them. Prune
retains every referenced verdict revision, including historical fixes/rejections.
New renders record media digests; the review writer backfills the observed digest
for legacy indexes so metadata-only retention can resolve it. The verdict append
is atomic; this harmless index backfill and the append are not a multi-file transaction.
Concurrent note changes use the same feedback lock and are preserved.

J2a currently refuses temporal feedback-anchor retiming, including saved verdicts.
Old records stay bound to their rendered revision; the system does not guess split
anchors or silently carry judgments to derived shots. Browser playback/layout and
human listening still need direct review beyond the socket-free route tests.


Verdict controls are disabled for historical renders: either the edit has changed,
or a newer completed render exists. Choose the latest render of the current edit
to submit a fresh judgment. The server enforces this independently of the UI,
including a freshly loaded historical binding. Existing historical records remain
visible and retain their original evidence.
