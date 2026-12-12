# Marked-target motion teardown

Reuse the [five-marker plane](planar-track.md) on a short reference and
candidate proxy. Record one motion per proxy with at least three stable
frames at each endpoint. Compare from matching video origins:

```sh
./studio teardown reference.mov --motion --compare candidate.mov --out motion-review
```

The JSON receipt is saved as `motion-review/motion.json`. For MCP, call
`cutctl_teardown` with `files` (one reference), `motion: true`, `out`, and
optional `compare` (candidate video). The standalone command remains available.

The tool measures the plane center, fits cutctl easing families to the
sampled X and Y trajectories, and reports onset, settle, duration, endpoints,
fit error, overshoot and signed timing differences. It reports `?` for lost
samples, insufficient motion, ambiguous curves and poor fits. A single
target provides no stagger evidence. The first profile measures marked
position only. It does not track arbitrary text and objects, infer spring
parameters, or judge feel.

The decoded controls in `python3 -m unittest lib.tests.test_motion_teardown -v` cover
quadratic and cubic motion and unknown cases.
