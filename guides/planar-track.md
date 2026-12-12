# Planar marker tracking

Use a short proxy of a flat target with four colored corner markers:
red at top left, green at top right, blue at bottom right, yellow at
bottom left. Put a magenta marker at the plane's geometric center.
The detector expects the RGB values in `lib/planar_track.py` and small,
unique patches. Motion blur, color drift and other similarly colored
objects can interfere.

```sh
./studio track-plane proxy.mov --reanchor 42 > plane-track.json
shasum -a 256 plane-track.json
```

The report binds the source digest and records per-frame homographies
from a unit square to decoded pixel coordinates, with the independent
center residual. The tracker drops a transform for ambiguous markers,
inverted geometry, excess motion or a center residual above 2.5 px.
After loss it needs an explicitly selected re-anchor frame that passes
the same tests. For MCP, call `cutctl_track_plane` with `file` and optional
`reanchor` frame indices, then save and hash the returned JSON. The
standalone tracker still works.

Put this object in the `at` field of a top-level `rect` or plain `text`
layer and substitute the report digest. The plane coordinates run from
`[0,0]` at the top-left to `[1,1]` at the bottom-right. The default is the center.

```json
{"plane":{"file":"plane-track.json","sha256":"sha256:REPLACE_WITH_REPORT_DIGEST","uv":[0.25,0.75]}}
```

Check the edit and render stills around each loss and re-anchor. The layer
is hidden on lost rows. Use the exact tracked source bytes in a plain
forward cut with matching canvas geometry and integer CFR, and a
frame-aligned source offset. Source and report changes refuse. Frame
transforms, transitions, proxy substitutions, nested layers, natural-feature
tracking and corner-pinning remain outside this profile. The source bounds
are 120 frames, 640×360 and 32 MiB. Digest checks identify the report and
source bytes used for placement.

Run `python3 -m unittest lib.tests.test_planar_track -v` for decoded placement
and loss/recovery verification.
