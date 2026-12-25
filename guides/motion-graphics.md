# Motion graphics and transparent overlays

Use Studio's built-in layers to author motion in an edit. For an external
composition, export one canvas-sized RGBA PNG per frame. Use straight alpha
and the edit's frame rate. Preserve transparent margins around the graphics.

```sh
./studio overlay 'graphics/frame-%04d.png' --start 1 --fps 25 --out graphics/title.mov
```

Studio packages the input with its existing separate FFmpeg dependency and
returns a `video` layer. Add the layer to the appropriate shot, then make the
file path relative to the edit. Check the edit and inspect rendered stills for
alpha edges and legibility over the actual background.

CPU transitions such as `dissolve` and `wipe` are built in. The GL shader pack
is outside this review tree. `studio catalog` reports the available names.
The optional TSX adapter requires a separately installed raea engine and its
version-specific terms. Confined MCP sessions list the workspace-compatible
tools. PNG packaging runs without the external adapter.

## HTML motion graphics with HyperFrames (`gfx`)

[HyperFrames](https://github.com/heygen-com/hyperframes) (Apache-2.0) renders an HTML page
frame by frame in headless Chrome: write the graphic as HTML and CSS, animate it with a paused
GSAP timeline (or CSS/WAAPI), and `gfx` brings it in as a transparent `video` layer. Use it
for kinetic type, UI mock-ups, charts and anything the built-in layers can't draw. Chrome
gives you real text outlines (`-webkit-text-stroke`), blend modes, filters, SVG and web fonts.

```
./studio gfx examples/gfx/hf-title --out examples/gfx/hf-title.mov --edit examples/gfx/hf.edit.json
```

Give it a folder with `index.html` or an `.html` file (`--composition other.html` picks
another file in the folder; `--engine hyperframes` forces the engine). It renders at the
edit's frame rate as ProRes 4444, checks the alpha is real and doesn't cover the whole
frame, conforms size and length like raea, and prints a layer to paste. Two renders of the
same page give identical frames. About 10 s for 50 frames at 1080x1920 on an M3 once Chrome
is warm; `--size 270x480 --frames 12` previews faster.

Rules for the page (`examples/gfx/hf-title/index.html` follows all of them):
- The root element carries `data-composition-id`, `data-width`, `data-height`, `data-fps` and
  `data-duration` (seconds); each animated element has `class="clip"` with `data-start`,
  `data-duration` and `data-track-index`. Register the paused timeline as
  `window.__timelines["<composition id>"]`. Set the page size to the edit's canvas.
- `html, body { background: transparent }`: draw nothing behind the graphics.
- Renders run **offline**: a page that loads `http(s)://` scripts, styles, fonts or media is
  refused (`--online` lifts it). Reference `gsap.min.js` and `fonts/<file>` instead: `gfx`
  copies GSAP from the pinned install and cutctl's fonts (with their OFL licences) next to
  the page.
- Size text for the floor (60 px at 1080 wide) and outline light type: the critic measures
  the overlay's contrast against the footage under it.

**Install once** (free; Node 22.19+, which nvm can add beside an older default):

```
nvm install 22
mkdir -p ~/.cutctl/hyperframes && cd ~/.cutctl/hyperframes
npm install --save-exact --ignore-scripts hyperframes@0.10.15 gsap@3.15.0
```

`gfx` finds Node 22.19+ on PATH or in nvm (or `STUDIO_NODE`), and the CLI there (or
`STUDIO_HYPERFRAMES`). It uses your installed Chrome or downloads Chrome for Testing on the
first render. Telemetry, update checks and automatic installs are switched off for every
render. `STUDIO_HF_WORKERS` sets the Chrome workers (default 2, about 256 MB each). Don't use
`hyperframes init` for gfx pages: it installs HyperFrames' agent skills. HyperFrames' cloud,
HeyGen sign-in and generative media commands are outside cutctl. GSAP is free for commercial
use under its own standard licence (not open source); CSS animations work without it.

## Ready-made blocks and named styles

`cutctl blocks [QUERY]` lists 21 HyperFrames blocks that were rendered offline and checked by eye; `--add NAME --out DIR`
fetches one from a pinned commit and checks its hash. `cutctl gfx PAGE --variables '{"title": "..."}'` fills in the ones
that take variables.

`cutctl style EDIT --name editorial --out styled.edit.json` applies a whole look to talking footage: captions, grade,
moves, sounds and an optional `--title`. `cutctl style` lists them. They are starting points: change what the piece
needs, and use `--keep SHOT` for shots that must stay as they are.

**Hand edits survive a rewrite.** Put text, colour or position changes in `<page>.overrides.json` beside the page
(`[{"at": "#title", "text": "New", "style": {"color": "#ff6a3d"}, "move": [20, 0]}]`, where `at` is a CSS selector;
also `scale`, `rotate` and `hide`). They are applied at render time, so an agent can rewrite
the page without losing them.

**Blender.** `gfx` also takes a folder with `scene.py`: see `examples/gfx/blender-ring/`. Blender must be installed.

## 3D lettering

`{"type": "type3d", "text": "GOLD", "size": 0.2, "at": [0.5, 0.5], "material": "gold", "yaw": {"from": -30, "to": 12}, "pitch": 8, "depth": 0.22}`.
Materials are `flat` (your `color`), `chrome` and `gold`; the reflection slides as the word turns. One word reads best.

## Charts that move

- One chart, one point. Write the sentence it proves first, and use that as the title.
- Draw in the order it is read: axis, then the data, then the one number that matters. The label arrives with its mark.
- Bars grow from zero with `out_cubic` over 12 to 18 frames, two frames apart. Never start an axis above zero.
- A counting number should finish before the cut and hold for at least a second. Use `tabular-nums` so it doesn't jitter.
- One accent colour, on the bar that matters. The rest stay neutral.
- Don't invent data to fill a chart. If the numbers aren't in the brief, ask.

## Kinetic type

- Cut words where the voice stresses them, not on every beat. Two to four words on screen at a time.
- Give each move a reason: size for volume, position for contrast, speed for urgency. One entrance per idea.
- Let words land and rest. In a 20-frame slot, 5 frames of arrival and 15 of rest reads; 10 and 10 doesn't.
- Keep the baseline still while words change, or the line seems to shake.
- For more than about six words, use captions instead.

## Lottie files (`gfx`)

```bash
cutctl gfx sticker.json --out sticker.mov
```

renders a Lottie `.json` or `.lottie` with alpha through HyperFrames and prints the `video` layer for it.
`cutctl gfx --setup-lottie` fetches the player once (lottie-web 5.13.0, MIT). Files that use expressions are
drawn without them, and a warning says so. Check the licence of files you download.
