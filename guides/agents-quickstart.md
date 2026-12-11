# Agent quick start (v0.2.2)

cutctl runs locally with Python 3.9+, NumPy, Pillow, FFmpeg and ffprobe. No model
API, model download or paid service is required for the first edit. Install the private `cutctl` package to use the
`cutctl` command. Apache-2.0 is the selected licence
for a future clean candidate. Bundled third-party notices are in
`THIRD_PARTY_NOTICES.md` and beside their assets.

## Local setup

With the person's approval to install, from a source checkout choose **one**:

```sh
pipx install .
# Alternative, if uv is already installed: uv tool install .
```

The package installs NumPy 1.23+ and Pillow 9+ if needed. Put FFmpeg and ffprobe
on `PATH`. The first-edit workflow uses FFmpeg's `libx264` and AAC encoders. If
the runtime requirements are already present, use the checkout launcher at
`/path/to/studio/studio` in place of `cutctl` below. The installed `studio` alias
also runs the same CLI.

For source development, add `jsonschema` and run `./studio selftest` and
`./studio eval` from the checkout with its fixtures. The wheel includes guides,
schemas, fonts, Swift helper sources and generated bench briefs. The larger
media fixtures and example projects live in the source checkout.

Feature-specific dependencies include macOS and Swift for native perception,
whisper-cli and local weights for Whisper transcription, and the pinned ONNX
runtime and vision model from the [visual-search guide](visual-search.md) for
image retrieval. Use `cutctl doctor --json` to check the core requirements, and
use the feature guide to verify its optional path.

```sh
cutctl doctor --json
cutctl doctor --json --probe
cutctl capabilities
cutctl catalog
```

`doctor` returns 1 for missing/broken core requirements and suggests fixes without
installing. Optional features can be unavailable while core readiness is `ok`.
Availability is separate from inference/encoding health: `--probe` attempts bounded
Vision segmentation and VideoToolbox encoding on macOS. A healthy encode probe
does not prove hardware decode utilization. OCR is available only with macOS and
Swift; transcripts need local whisper-cli and a model. In confined mode place the
model under the workspace and set `STUDIO_WHISPER_MODEL` to it. Successful probe
results do not establish visual quality, readable type, pacing or audible mix.

## Connect an agent

<!-- BEGIN GENERATED: discovery-counts -->
cutctl has **67 top-level CLI commands** and **58 primary MCP tools** (**57** in a workspace). `cutctl mcp` lists the **14 core tools** by default; add `--pack NAME` or `--full` for the rest. Older `zoetro_*` and `studio_*` names still work when called but are not listed.
<!-- END GENERATED: discovery-counts -->

Create an existing project directory. Replace `/absolute/project` and the command
with real absolute paths. Explicit workspace selection avoids client cwd ambiguity.
The server uses stdio and opens no port. Call `cutctl_guide` first, then
`cutctl_doctor`, `cutctl_capabilities` and the relevant topic guide. The
`studio_*` MCP names are deprecated aliases for the 0.1.0 release.

Claude Code: merge into project `.mcp.json`:

```json
{"mcpServers":{"cutctl":{"type":"stdio","command":"/absolute/bin/cutctl","args":["mcp","--workspace","/absolute/project"]}}}
```

Codex: merge into `~/.codex/config.toml` (or a trusted project's
`.codex/config.toml`):

```toml
[mcp_servers.cutctl]
command = "/absolute/bin/cutctl"
args = ["mcp", "--workspace", "/absolute/project"]
```

Gemini CLI: merge into `.gemini/settings.json`:

```json
{"mcpServers":{"cutctl":{"command":"/absolute/bin/cutctl","args":["mcp","--workspace","/absolute/project"]}}}
```

Configuration shapes checked against the official [Claude Code MCP docs](https://code.claude.com/docs/en/mcp),
[OpenAI MCP docs](https://learn.chatgpt.com/docs/extend/mcp?surface=cli) and
[Gemini CLI MCP docs](https://geminicli.com/docs/tools/mcp-server/) on 2026-11-20.
Client-specific approval/trust settings still apply; no client configuration is
changed by Studio.

Long calls use `cutctl_job_start` with `command` = `render`, `critic`, `perceive`,
`deliver` or `bench_verify`, and `arguments` matching that command's tool schema
(`bench_verify`: `task`, `output`). Example MCP arguments:

```json
{"command":"render","arguments":{"edit":"first/task.edit.json","out":"first/export.mp4","draft":true}}
```

Save `job_id`. Poll `cutctl_job_status`; fetch `cutctl_job_result` when terminal.
`cutctl_job_cancel` requests cancellation; if it returns `cancelling`, continue
polling. `cancelled` means the worker terminated its child process group. Host
signal failures are reported, never silently marked cancelled. Jobs survive a
client/server exit and store complete logs and results in `.studio-jobs/<id>/`.
Results include artifacts with `path`, `kind`, `size_bytes`, `sha256`; results and
logs are not clipped. A client may impose its own display limit. Worker heartbeat
loss becomes `interrupted`, with possibly partial output; no persisted PID is
signalled after reconnect. There is no automatic cleanup, resume or retry.

## First edit using guarded operations

This is a small technical exercise with deterministic generated picture and tone,
not a creative delivery. Start in any directory, with `cutctl` on PATH. Use a new
workspace each time; `bench prepare` refuses to overwrite existing work.

```sh
WORK=$(mktemp -d /tmp/studio-agent-XXXXXX)
export STUDIO_WORKSPACE="$WORK"
export STUDIO_CACHE_DIR="$WORK/.studio-cache"
cd "$WORK"
cutctl doctor --json > doctor.json
cutctl bench prepare cue-gain first
cutctl ids first/task.edit.json
cutctl revision first/task.edit.json > revision.json
python3 - <<'PY'
import json
from pathlib import Path
revision = json.loads(Path('revision.json').read_text())['revision']
batch = {'schema':'oep.ops/0.1', 'base_revision':revision,
         'ops':[{'op':'gain','target':'cue_tone','gain_db':-12}]}
Path('gain.json').write_text(json.dumps(batch, indent=2))
PY
cutctl apply first/task.edit.json gain.json --dry-run
cutctl apply first/task.edit.json gain.json
cutctl check first/task.edit.json --json
cutctl render first/task.edit.json --stills 0,10 --out first/stills
```

Open **both stills** before rendering. The generated edit has stable IDs already;
`ids` previews identity migration for older edits, and a write requires a base
revision. Stale revisions refuse before publication; re-read and re-plan. Read
[the protocol guide](protocol.md) for guarded undo and recovery.

```sh
python3 - <<'PY'
import json
from pathlib import Path
Path('render.json').write_text(json.dumps({
    'edit':'first/task.edit.json', 'out':'first/export.mp4', 'draft':True}))
PY
cutctl jobs start render render.json > job.json
python3 - <<'PY'
import hashlib, json, subprocess, time
from pathlib import Path
job = json.loads(Path('job.json').read_text())['job_id']
while True:
    status = json.loads(subprocess.check_output(['studio','jobs','status',job]))
    if status['state'] in ('succeeded','failed','cancelled','interrupted'):
        break
    time.sleep(.25)
result = subprocess.run(['studio','jobs','result',job],capture_output=True,text=True)
Path('result.json').write_text(result.stdout)
assert status['state'] == 'succeeded', result.stdout
for artifact in json.loads(result.stdout)['artifacts']:
    path = Path(artifact['path'])
    assert path.stat().st_size == artifact['size_bytes']
    assert hashlib.sha256(path.read_bytes()).hexdigest() == artifact['sha256']
PY
cutctl critic first/export.mp4 --out first/critic --profile neutral --json > critic.json
cutctl bench verify cue-gain first > verification.json
```

Expect `verification.json` status `ok`. The critic writes `report.json`,
`shots.jpg` and `safe_zones.jpg`: open both sheets. This tiny neutral fixture can
warn about low resolution/short duration; it is a tool exercise. A real delivery
requires the planning sidecars, perception/contact sheets, critic fixes and human
eyes/ears described in AGENTS.md. There are no real model calls or model-quality
claims in this workflow.

## Workspace policy and limits

Local CLI confinement is opt-in with `--workspace DIR` or `STUDIO_WORKSPACE`.
`mcp` defaults to its cwd as workspace; only explicit `mcp --unrestricted` disables
it. Relative paths resolve from that root. Asset/output paths, nested JSON/OTIO
references and symlinks must resolve within the workspace, with read-only access
to cutctl package data and `~/.studio/sounds`. Interpreter/libraries and system
toolchain reads are also necessary. Cache, temporary files and jobs go inside the
workspace; `STUDIO_CACHE_DIR` must also be inside it. Bundled fonts and absolute
workspace font files work; arbitrary system font lookup is refused.

This is trusted-tool path confinement, **not an operating-system security sandbox**.
It does not protect against hostile Python code, native media exploits or a
malicious owner racing/replacing filesystem entries. Use OS isolation for hostile
inputs. External code/control adapters (`gfx`, `song`, `resolve`, review server),
development `eval`/`selftest`, unsupported media formats/protocols and parallel
render workers are refused under confinement. Render uses one worker. Copy needed
assets into the workspace first. Local unrestricted tools retain their existing
behavior. Supported media inputs are local ordinary media/image streams, not
network URLs or concat/HLS manifests. Confinement refusals are diagnostics; do not
silently retry without the workspace.

## Disk inventory

`cutctl doctor --json` includes `disk` (`studio.disk/1`); text doctor prints its
pass/warning summary. This inventory reads filesystem metadata, not cached media or
JSON contents. It creates/deletes nothing. Doctor's existing cache-writability
check still creates an anonymous temporary file, and `--probe` still performs its
explicit runtime checks; those are separate from inventory.

Known scope is the configured runtime cache; current workspace/cwd cache, temp and
job-evidence directories; source-checkout legacy cache/Swift build; immediate
`projects/<name>/.studio-cache`, `examples/.studio-cache` and canonical revision
archives next to JSON edits in those known directories; and `studio-*` / `.studio-*` entries in the active
temp directory. Confined doctor stays within its workspace/package read policy.
It does not scan the whole home, media libraries or arbitrary nested projects.
To inspect a specific project's local cache, run from that directory or select it
with `--workspace`. Matching temporary names are only candidates: ownership,
retention and deletion safety have not been established. Bench/job results remain
evidence. The inventory deletes nothing; explicit archive prune and owned selftest
scratch cleanup have separate policies below and in the review guide.

`by_kind` answers which categories use disk, with deduplication within a kind and
explicit completeness flags. Kinds can overlap, so their totals must not be added
together; use `totals` for the union. Archive classification is discovery, not
permission to delete.

The JSON reports each root, per-device volume space, counts and explicit scan
limits: at most 20,000 metadata entries, 64 roots, depth 32 and a cooperative
1-second traversal budget. A single filesystem call can exceed that time budget;
it is not a hard I/O deadline. Symlinks/special files are skipped, descendant mount
points are not crossed, and failures or bounds produce partial/lower-bound sizes
(`complete: false`, stop reasons and warnings). Missing roots are reported without
creating them. Duplicate roots and overlapping paths do not inflate totals.

`logical_bytes` sums regular-file lengths for each pathname; `unique_file_bytes`
counts each file inode once, while `allocated_bytes` uses its reported 512-byte
blocks once. Hard-link aliases are counted explicitly. Allocation is null if the
platform cannot report blocks, and directory metadata is excluded. APFS clones,
compression, snapshots and open files mean these numbers are **not a promise of
reclaimable bytes**. Per-device `free_bytes` is space available to this process
from `statvfs`, not Finder's purgeable-space estimate.

Below 5,000,000,000 available bytes (5 GB decimal), `disk.status` is `warning` and
`disk.low-free` appears. Partial scans and inaccessible volume metadata also warn.
These warnings do not turn healthy core dependencies into a doctor error or
change its exit code to 1; read both `checks` and `disk`. No model inference,
download, deletion or edit-operation capability is implied by a disk report.


### Selftest scratch and benchmark evidence

`./studio selftest` prints its owned scratch root on start. On success it stops any
still-running direct children it owns, then removes that root and the synthetic
bench controls. On failure or cleanup error it retains and prints the affected
paths. Unittest fixtures use the final result, including teardown failures; an
expected refusal control is a successful test. Standalone unittest fixtures use
the same ownership helper. Expiry of older ownership-marked scratch follows the strict policy below.

Only live owned Popen handles can be terminated. Detached jobs keep their existing
explicit cancellation contract; persisted PID files are never cleanup authority.
An uncatchable process kill can leave scratch behind; the initial printed path is
the recovery clue. Successful tests report their measurements in the command log;
keep that log outside scratch if you need evidence after cleanup.

User-selected `bench run` directories, logs and reports remain durable evidence,
including failed/timed-out attempts. This lifecycle policy applies to selftests and
fake/reference/negative controls, not those user runs or real project revisions.
Archive deletion is separately explicit: see `prune --help` and [review](review.md).

Selftest failure evidence is isolated by module group, with successful groups removed.
The remaining legacy core retains its root only on its own failure. Retained groups
are capped at 64 MiB logical regular-file bytes (largest media removed first, small
logs preferred), and print measured bytes/cap. Cleanup follows owned-child shutdown.
If child shutdown or bounded inventory cannot be verified, trimming is skipped and
reported; retention is then not guaranteed to fit the cap.

At startup only ownership-marked scratch older than 24 hours is eligible for expiry:
matching root device/inode, current uid, no unsafe-cleanup marker, no recent files,
and a nonblocking lifetime lease are required. Active, unmarked legacy, symlinked,
replaced, incomplete-scan and user evidence directories are left alone. There is no
prefix-only sweep. Unmarked old runs require a deliberate separate cleanup decision.
