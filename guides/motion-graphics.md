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
