# Security

## What cutctl does with your files

- **Everything runs locally.** cutctl makes no network calls while editing. The only
  downloads are ones you ask for explicitly, such as `transcribe --install-assets` or a
  speech model you fetch yourself.
- **Originals are read-only.** Renders, caches and revisions are written beside the edit or
  in the cache folder, never over source footage.
- **Workspace confinement.** `cutctl mcp --workspace DIR` refuses paths outside `DIR`,
  including symlinks that lead out of it. Use a workspace whenever an agent drives cutctl.
- **Guarded edits.** `apply` checks the revision it was based on, journals every change,
  and `undo` restores the exact previous bytes. Open KEEP notes and unanswered questions
  from the person block edits.
- **No telemetry.**

## Untrusted media

cutctl passes media to FFmpeg and ffprobe, and on macOS to Apple frameworks. A malformed
file can exercise bugs in those decoders. Keep FFmpeg up to date, and use a workspace
containing only the files you mean to edit when the footage comes from someone you
don't trust.

`edit.json` files are data. cutctl never evaluates code from them. `gfx` compositions
(`.tsx`) are code and run through the raea renderer, so `gfx` is not listed in the MCP
server when a workspace is active.

## Reporting a vulnerability

Use GitHub's private vulnerability reporting on this repository (Security → Report a
vulnerability). Please don't open a public issue for security problems. Include the
version (`cutctl doctor`), your OS and the smallest steps that reproduce it.
