# Talking-head quiet-range cleanup

The first cleanup workflow proposes **acoustic quiet**, then lets you choose cuts,
hear an audition, commit through guarded operations and undo the exact edit bytes.
It does not classify speech, remove filler words, judge meaning or approve a cut.
Whispers, breaths and intentional pauses can be important even below the threshold.

Start with `studio perceive` on the footage and inspect its sheets. Prepare a plain
rough-cut edit with explicit shot IDs, matching verified CFR sources and
`keep_audio: true`. Use the existing `studio ids` preview/write workflow if IDs are
missing; identity migration is explicit and needs the current byte revision.
This stage comes before layers, captions, score and planning/feedback attachments.

```
./studio talk-cleanup project/edit.json --out project/quiet.json
```

Stdout is a short report path/count/blocker summary. The new JSON file contains
exact local/timeline/source ranges, source SHA pins, the exact edit-byte revision,
threshold/padding parameters and deterministic candidate IDs. It never overwrites
an existing output. Proposal generation does not change the edit, notes or journal.

The default detector computes one RMS window per output frame, **separately per
channel**, and uses the louder channel. It never averages opposite-phase stereo
into false silence. Threshold is -42 dBFS, minimum enclosing quiet run .6 s; keep
.12 s of context on each side, rounded upward to frames with exact decimal-rational
arithmetic. Remove at least .2 s and keep nonempty endpoints of the shot. For a
quiet run `[20,45)` at 25 fps, the proposal is `[23,42)`: 19 frames. Values describe
decoded signal level, not the probability that there is no speech.
`--threshold` supports -80..-20, `--minimum` .4..5 s, `--padding` .04...5 s.
Parameters are stored in the report and revalidated when selecting it.

Select explicit IDs (repeat `--accept` for several). Without an action this is a
read-only transaction dry-run with the full candidate and source/time changes:

```
./studio talk-cleanup project/edit.json --report project/quiet.json --accept quiet_ID
./studio talk-cleanup project/edit.json --report project/quiet.json --accept quiet_ID --audition project/audition-01
```

Audition requires a **new** directory, keeps original sources at their original
locations, and writes a derivative edit/batch, half-size draft MP4/stems, render log
and neutral critic report/sheets. It does not publish an edit transaction or claim
person approval. Listen to the actual audition around every join and compare with
the original: inspect for lost consonants, breaths, changed emphasis, distracting
picture jumps and new clip fades. Inspect both critic sheets and address any FAIL.
A technical small/silent fixture can have justified warnings; real speech still
needs measured and human review. The return state is `needs-listening-review`,
including the actual critic verdict, even if all numeric checks pass.

After reviewing, explicitly commit the selected IDs, then use the returned undo
command if needed:

```
./studio talk-cleanup project/edit.json --report project/quiet.json --accept quiet_ID --commit
./studio undo project/edit.json --base-revision sha256_CURRENT_REVISION
```

The proposal is freshly recomputed before selection. Changed edit bytes, sources,
parameters, candidate ranges or feedback invalidate it. Selection never means
“all candidates” by default. Descending local ranges preserve original coordinates
when several cuts affect one shot. Attempt IDs bind the current journal, so a
selection reapplied after undo gets fresh lineage IDs rather than reusing retired
identities. Commit rechecks each accepted source SHA through
the registered `excise` operation, whole-candidate validation, source proofs and CAS;
publication/journal/exact byte undo are the existing OEP implementation. There is
no atomic media-file transaction: do not change original sources under an edit.
Undo also obeys protections and does not remove historical renders/journal evidence.

## Audio and operation contract

`excise` is a separate registered `oep.ops/0.2` editorial operation. It requires a
target shot ID, unused operation ID, source SHA, exact local `start`/`end` frame
values at the timeline rate and `audio_join: "clip_fades"`. The removed interval is
strictly interior `[start,end)`; both retained fragments must be nonempty. The
left keeps its ID; the right gets a deterministic derived ID/readable name and
original source offset. Total duration ripples by the removed frame count.

This deliberately uses the existing per-clip 12 ms edge fades. It does **not**
promise phonetic continuity, a crossfade, pitch changes or identical old audio at
the new clip edges. The old `split` operation still refuses retained audio.
`excise` source/timeline/identity guards cannot be bypassed with generic `set`.
Capabilities and `studio schema --kind ops` advertise its bounded contract.

## Bounds and protection

Proposal input: 1..8 plain speed-one original-source shots, at most 120 s timeline
and 120 s per source, <=2 GiB/source, canvas sides <=1920 / <=1080×1920 pixels.
Require zero-origin 48 kHz mono/stereo audio covering the selected video, matching
integer CFR fps 1..120 that divides 48000 exactly. Audio decoding is bounded and
source stamps/digests are checked before/after analysis. No VFR, retimes, tempo
maps, score/cues/DSP, layers/captions, planning sidecars or ambiguous origins.
At most 32 proposals; accepted cuts can create at most 40 fragments. A resulting
edit with more than 8 fragments cannot start a new proposal pass in this first
profile. Preview holds one ordinary half-size render and reserves the board's
6 GiB free floor plus 512 MiB; render/critic children have deadlines and owned-group
shutdown on errors, interrupt or SIGTERM.

KEEP and unanswered questions conservatively block changes. Existing temporal
notes/feedback anchors, including resolved history, also block this profile: their
mapping has not been implemented. The report can show blocked candidates but
cannot audition/commit them. **Do not clear feedback to make an operation pass.**
A broader protected-range/attachment migration is separate work. No filler/ASR
or semantic deletion is enabled by this workflow.

CLI, `cutctl_talk_cleanup` MCP, schema/capabilities and doctor expose the same
bounded workflow. Doctor's fixture health proves range arithmetic only; it is not
speech-detection precision, real edit quality or human acceptance.

References: [FFmpeg silence detection](https://ffmpeg.org/ffmpeg-filters.html#silencedetect),
[sample trimming](https://ffmpeg.org/ffmpeg-filters.html#atrim). This frame-RMS method
is explicitly distinct from silencedetect. Existing local FFmpeg/NumPy only; no
model, account, download or paid service.

## Editing by the words (`talk-edit`)

`talk-cleanup` above only shortens quiet stretches. `talk-edit` reads what was said:

```sh
cutctl transcribe take1.mov --words --verbatim --out take1.json
cutctl talk-edit propose take1.mov --transcript take1.json --out plan.json
# read plan.json, write choices.json, then:
cutctl talk-edit build --plan plan.json --choices choices.json --punch-in 0.08 --out cut/
```

Pass several clips (and a transcript for each) to compare takes across files. The plan lists every line, the fillers,
repeated words and abandoned starts in it, which lines are takes of the same sentence with a suggested best, and
long pauses. **Nothing is cut until you choose.** Lines are kept or dropped whole, so half of one take is never joined
to half of another, and every cut lands in silence or at the quietest point between two words. `build` writes a normal
`edit.json`, re-timed words for captions, and `cuts.md` with everything that was removed: show that list to the person.

`--verbatim` keeps the ums and repeats that Whisper normally tidies away, and works pause by pause because Whisper
otherwise merges a repeated sentence. `--names "Asha, cutctl"` helps with spelling. Tested with synthetic English and
Hindi round trips and two real English clips; real Hindi talking footage has not been tried.
