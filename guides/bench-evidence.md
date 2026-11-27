# Frozen benchmark evidence bundle

Use existing P1 run directories, including stopped runs:

```sh
./studio bench-evidence RUN_DIRECTORY [RUN_DIRECTORY ...] > evidence.json
```

The tool rereads the existing P1 evidence and verifies its consistency. For
MCP call `zoetro_bench_evidence` with `runs` (one to eight directories)
and optional paired `review_edit` and `artifact`. The standalone tool remains available. The bundle lists process
exit, automated check status, and qualified success separately. Stopped
runs remain non-scorable. Agent claims, prompts and filesystem paths are
excluded. Budgets, freeze hashes and comparison warnings are retained.

Optionally use `--review-edit EDIT --artifact FILE` to attach current
revision-level Zoetro review decisions after checking the artifact SHA.
The P1 verifier does not bind those artifact bytes to a trial, so this
view stays separate from the scored records. No review is invented from
an automated pass. A genuine human verdict is still needed for acceptance.

## Three-checkpoint editorial fixture

The independent H0 fixture has a 60-second, three-shot edit and three
successive guarded change requests in `brief.json`. Freeze and prepare it
before carrying out the requests:

```sh
./studio bench-horizon freeze --out horizon-freeze
./studio bench-horizon prepare horizon-freeze --out horizon-work
./studio bench-horizon verify horizon-freeze horizon-work --checkpoint 1
```

After a single guarded apply, verify the corresponding checkpoint before
proceeding. Use checkpoints 2 and 3 after their respective requests. Once
all three are verified, render the specified technical draft and verify
its decoded source-frame sequence:

```sh
./studio render horizon-work/task.edit.json --draft --workers 1 --out horizon-work/export.mp4
./studio bench-horizon verify horizon-freeze horizon-work
```

For MCP, use `zoetro_bench_horizon_verify` with `freeze`, `work` and optional
`checkpoint`. A checkpoint checks the current document and replays its
guarded journal. Final verification also decodes the export and checks
sampled channel values at the centre of both frame-ID patches on every
frame. Frozen media, task and code digests plus FFmpeg versions must match.

This is one source-visible synthetic task with no agent launcher. It
measures revision carryover and decoded frame identity. Creative
quality, model comparisons and human acceptance are separate.
