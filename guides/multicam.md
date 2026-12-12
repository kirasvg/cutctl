# Two-camera podcast draft

Use two originals with scratch audio, each with zero-origin audio and
unrotated SDR picture at the same integer frame rate. Camera A supplies
the timeline clock and the continuous location audio. Start with a
10–120 second range. Perceive both sources and inspect their contact
sheets before choosing angles.

```sh
./studio perceive angle-a.mov angle-b.mov --out perception --fps 3 --no-people --no-transcript
./studio multicam sync angle-a.mov angle-b.mov --start-frame 0 --end-frame 250 --out sync.json
```

Three 1.25-second audio windows check the beginning, middle and end
of the requested range, allowing a search of up to two seconds either
way. The report gives `b_minus_a_frames`, per-window normalized
correlation and the margin over the next separated peak. Weak, periodic,
drifting or sub-frame matches outside the quarter-frame tolerance
refuse. Three windows sample the alignment; listen and inspect the
switches throughout the draft. No resampling or drift correction is
applied to the edit.

Write your picture switches in A-clock frames in `cuts.json`. The first
cut must start at the requested source range start. Later cuts strictly
increase. For example:

```json
[{"camera":"a","at_frame":0},{"camera":"b","at_frame":75},{"camera":"a","at_frame":165}]
```

```sh
./studio multicam cut angle-a.mov angle-b.mov --sync-report sync.json --cuts cuts.json --out multicam-draft
./studio check multicam-draft/multicam.edit.json --json
./studio render multicam-draft/multicam.edit.json --draft --workers 1 --scale .5 --out multicam-draft/draft.mp4
./studio critic multicam-draft/draft.mp4 --out multicam-draft/critic
```

The cut compiler rechecks both hashes and repeats the sync measurement.
It writes an ordinary cutctl edit with one continuous A audio clip and
sequential source-linked pictures. This profile has two cameras, up to
16 cuts and no automatic switching, alternate audio track, external master or
Resolve timeline import. The originals remain intact. Both MCP
equivalents, `cutctl_multicam_sync` and `cutctl_multicam_cut`, accept the
same fields. Run `python3 -m unittest lib.tests.test_multicam -v` for the
decoded switch and continuous-audio checks.
