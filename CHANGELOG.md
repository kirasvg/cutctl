# Changelog

## Unreleased

- KEEP notes now protect their own shots instead of freezing the whole edit. Visual edits on other shots go through; timing and audio changes, undo, and edits to kept shots stay blocked, and the refusal names the note. A KEEP that can't be placed exactly still blocks everything.
- Guarded editing (`apply`, `undo`, `revision`, `recover`, `ids`) is now stable. `STABILITY.md` lists every command's tier and says what 1.0 will promise.
- The critic adds a `dynamics` check: peak-to-loudness ratio flags a mix limited flat, and loudness range flags quiet passages that vanish on a phone.
- Two of Kenney's CC0 packs ship in `sounds/` (`impact-sounds`, `ui-audio`; 181 recorded sounds), so every install has real foley.
- `edit.schema.json` is about 9× smaller (1.3 MB to 150 KB): repeated blocks are defined once and referenced. A `follow` position no longer matches every object, so animated `at` pairs validate.
- Schemas live in `schemas/`, and the self-tests in `lib/tests/` with descriptive names (`test_roll_edits.py` instead of `j2b1_selftest.py`). `cutctl selftest` still runs them all from an installed package.
- CI runs the self-test once instead of twice, and frame fingerprints are a required check. `cutctl eval --frames-only` compares frames without the self-test.
- `AGENTS.md` carries the five working rules.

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
