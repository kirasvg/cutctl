# Changelog

## 0.2.2

- Release: PyPI uploads skip Sigstore attestations for now, because its transparency log was returning server errors.
- Windows: the workspace guard no longer mistakes drive paths such as `C:\...` for URLs, which blocked Python's own imports and broke `cutctl mcp` there.
- Windows: a blocking file lock now waits for the holder, as it does on macOS and Linux, instead of failing after 10 seconds.

## 0.2.1

- Packaging: the source archive now carries `PKG-INFO`, so standard build tools accept it. 0.2.0 was tagged but never reached PyPI because of this.
- Windows: the `cutctl` launcher runs the CLI as a child process instead of `os.execv`, so piped input (the MCP server's stdin) reaches it.

## 0.2.0

Zoetro is now **cutctl**. The `zoetro` and `studio` commands, and `zoetro_*` and `studio_*` MCP tool names, keep working.

- MCP: `cutctl mcp` lists 14 core editing tools by default (about 7 KB of schema, down from 118 KB for 114 tools). `--pack footage,search,shorts,multicam,resolve,finish,ops,bench` or `--full` adds the rest. Old names are still callable but no longer listed.
- MCP: `apply_batch` lists a small envelope instead of the 52 KB operation schema; `operation_schema` serves the full one. A refused batch returns `repair` with the failing path, allowed values, a "did you mean" and a corrected operation. The edited document is returned only with `include_preview: true`.
- MCP: tool calls stop after `STUDIO_MCP_TIMEOUT` seconds (default 600) with a structured `timeout` result that points to `job_start`, so the server never hangs.
- MCP: free text starting with `-` (notes replies, `say` text, render notes, sound queries, Resolve names) no longer breaks argument parsing. `scopes` reports a missing file or output correctly.
- New `cutctl demo` renders, critiques and opens the review page for a bundled example. New `cutctl init` creates a project folder and prints the install and MCP registration steps for the agents it finds. Neither changes another app's settings.
- File locking works on Windows (`fsutil.lock`), replacing direct `fcntl` calls in 9 modules; directory syncs are skipped where Windows cannot open directories.
- The critic reads the render sidecar once.
- Packaging: the version comes from `pyproject.toml`; PyPI metadata carries the README, links and classifiers.

## 0.1.1

- Review page: the keyboard shortcut table is always listed in help (`?`), including on touch screens; the inline shortcut hint shows only with a mouse or trackpad.
- Resolve: `tools/resolve_matrix_probe.py` measures how Pan, Tilt, Anchor, Crop and Zoom move the picture in a disposable scratch project, with no render. The measured units, and which of speed, Fusion and Text+ can be scripted, are in `guides/resolve-cut-handoff.md`.
- Apple on-device benchmark helper: the structured plan schema now gives roll, grade-key and text edits separate object variants with required fields, so invalid field mixes can no longer be generated.

## 0.1.0

- First public release.
