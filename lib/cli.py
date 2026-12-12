"""Tools that let any coding agent see, hear and judge video."""
import argparse
import json
import os
import subprocess
import sys

from . import activity, media, runtime
from .recipes import RecipeError

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def build_parser():
    ap = argparse.ArgumentParser(prog=runtime.NAME, description=__doc__)
    ap.add_argument("--workspace", help="resolved asset/output workspace (also STUDIO_WORKSPACE)")
    ap.add_argument("--unrestricted", action="store_true", help="explicitly disable MCP default workspace")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("jobs", help="durable allowlisted local work")
    j=p.add_subparsers(dest="job_action",required=True)
    q=j.add_parser("start");q.add_argument("command",choices=["render","critic","perceive","deliver","bench_verify"]);q.add_argument("request",help="JSON arguments object")
    for action in ("status","cancel","result"):
        j.add_parser(action).add_argument("job_id")

    p=sub.add_parser("prune",help="plan or explicitly execute/resume recorded archive pruning")
    p.add_argument("edit")
    p.add_argument("--keep-last",type=int,default=3)
    mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run",action="store_true",help="plan only")
    mode.add_argument("--execute",metavar="PLAN_FILE",help="revalidate and execute this saved plan")
    mode.add_argument("--resume",metavar="PLAN_ID",help="resume recorded execution")

    p = sub.add_parser("doctor", help="core readiness and optional runtime probes; no installs")
    p.add_argument("--json", action="store_true")
    p.add_argument("--probe", action="store_true")

    p = sub.add_parser("bench", help="generated tasks and an explicit agent-command harness")
    b = p.add_subparsers(dest="bench_cmd", required=True)
    b.add_parser("list", help="list trusted briefs and verification scopes")
    for command in ("prepare", "reference", "verify"):
        q = b.add_parser(command)
        q.add_argument("task")
        q.add_argument("output")
        if command == "reference": q.add_argument("--invalid-baseline", action="store_true")

    q=b.add_parser("run",help="run an explicitly supplied agent command; may invoke that agent's services")
    q.add_argument("--agent",required=True,help="shell-free argv template; {prompt_file}, {workdir}, {turn_limit}; prompt also on stdin")
    q.add_argument("--tasks",help="comma-separated task IDs (default: all)")
    q.add_argument("--out",help="fresh run directory")
    q.add_argument("--turn-limit",type=int,default=1,help="maximum agent invocations per task, not client internal turns")
    q.add_argument("--time-limit",type=float,default=300,help="cumulative agent wall seconds per task; setup/verify separately bounded")
    q.add_argument("--label",help="model plus harness label (does not select a model)")
    q=b.add_parser("report",help="compare recorded runs, preserving task selections and budgets")
    q.add_argument("runs",nargs="+");q.add_argument("--out",help="fresh report directory")
    q.add_argument("--json",action="store_true",help="print structured report instead of Markdown")

    p=sub.add_parser("bench-apple",help="P1a installed Foundation Models availability probe; no model request")
    p.add_argument("--probe",action="store_true",required=True)

    p=sub.add_parser("bench-hard",help="P1 frozen compound technical suite; explicit external agent runs")
    b=p.add_subparsers(dest="hard_cmd",required=True)
    q=b.add_parser("freeze");q.add_argument("--out",required=True);q.add_argument("--seed",type=int,default=73);q.add_argument("--apple",action="store_true",help="precompile/probe Apple helper before agent timers; no generation")
    for cmd in ("prepare","verify","reference"):
        q=b.add_parser(cmd);q.add_argument("freeze");q.add_argument("case",choices=("roll-repair","curve-copy","keep-conflict"));q.add_argument("work")
    q=b.add_parser("run");q.add_argument("freeze");q.add_argument("--agent",required=True);q.add_argument("--out",required=True);q.add_argument("--label",default="unlabelled");q.add_argument("--time-limit",type=float,default=900);q.add_argument("--interface",choices=["tool-agent","structured-plan"],default="tool-agent")
    q=b.add_parser("report");q.add_argument("runs",nargs="+");q.add_argument("--out",required=True)

    p = sub.add_parser("bench-evidence", help="collect frozen run evidence and optional separate review")
    p.add_argument("runs", nargs="+")
    p.add_argument("--review-edit")
    p.add_argument("--artifact")

    p = sub.add_parser("bench-horizon", help="freeze or verify the three-checkpoint editorial fixture")
    commands = p.add_subparsers(dest="horizon_command", required=True)
    q = commands.add_parser("freeze")
    q.add_argument("--out", required=True)
    q = commands.add_parser("prepare")
    q.add_argument("freeze")
    q.add_argument("--out", required=True)
    q = commands.add_parser("verify")
    q.add_argument("freeze")
    q.add_argument("work")
    q.add_argument("--checkpoint", type=int)

    p = sub.add_parser("proxy", help="explicit full-FOV preview proxy; originals for finals/eval")
    p.add_argument("file")
    p.add_argument("--max-side", type=int, required=True)
    p.add_argument("--cache")
    for command in ("interchange", "execute"):
        p = sub.add_parser(command, help="experimental source-linked OTIO " + command)
        p.add_argument("edit")
        p.add_argument("--out", required=True)

    p = sub.add_parser("import-otio", help="strict flat cut/PCM timeline-offset OTIO import into a new bundle")
    p.add_argument("file");p.add_argument("--out",required=True)
    for key in ("width","height","fps"):p.add_argument("--"+key,type=int,required=True)
    p.add_argument("--target-lufs",type=float)
    p.add_argument("--audio-policy",choices=["clip_fades"])

    sub.add_parser("capabilities", help="experimental operation support, distinct from runtime health")
    for command in ("ids", "apply", "undo", "recover", "revision"):
        p = sub.add_parser(command, help="experimental guarded OEP " + command)
        p.add_argument("edit")
        if command == "ids":
            p.add_argument("--write", action="store_true")
            p.add_argument("--base-revision")
        if command == "apply": p.add_argument("operations", help="oep.ops/0.1 or registered oep.ops/0.2 JSON file")
        if command in ("apply", "undo"): p.add_argument("--dry-run", action="store_true")
        if command == "undo": p.add_argument("--base-revision", required=True)
        if command == "recover": p.add_argument("--abandon", action="store_true",
                                                help="keep the document as it is now and close an interrupted transaction")

    p = sub.add_parser("talk-cleanup",help="acoustic quiet proposals; explicit audition/commit, guarded undo")
    p.add_argument("edit")
    p.add_argument("--out",help="new proposal JSON (never overwrites an existing file)")
    p.add_argument("--report",help="previous proposal JSON; freshness is rechecked")
    p.add_argument("--accept",action="append",default=[],help="explicit candidate ID; repeat to select")
    action=p.add_mutually_exclusive_group()
    action.add_argument("--audition",help="new derivative preview directory; original unchanged")
    action.add_argument("--commit",action="store_true",help="explicit accepted cuts through guarded OEP; undo available")
    p.add_argument("--threshold",type=float,default=-42.)
    p.add_argument("--minimum",type=float,default=.6)
    p.add_argument("--padding",type=float,default=.12)

    p = sub.add_parser("plate",help="recover an observed still-camera background and report holes")
    p.add_argument("file")
    p.add_argument("--in",dest="start",type=float,default=0)
    p.add_argument("--out",dest="end",type=float,required=True)
    p.add_argument("--out-file",required=True)
    p.add_argument("--samples",type=int,default=48)
    p.add_argument("--matte",help="source-aligned numbered PNG mattes, 1-based at source fps")

    p = sub.add_parser("probe", help="container facts for one file, as JSON")
    p.add_argument("file")

    p = sub.add_parser("perceive", help="analyse raw clips into footage.json + contact sheets")
    p.add_argument("files", nargs="+")
    p.add_argument("--out", required=True, help="project folder to write into")
    p.add_argument("--fps", type=float, default=12.0, help="analysis rate (default 12; 0 = native)")
    p.add_argument("--bpm", type=float, help="known tempo, if the clip is music")
    p.add_argument("--no-transcript", action="store_true", help="skip speech-to-text (whisper.cpp)")
    p.add_argument("--no-people", action="store_true", help="skip faces, attention and pose (Apple Vision)")
    p.add_argument("--visual-observations",action="store_true",help="opt-in bounded advisory aesthetics and feature-print sidecar; no ranking")
    p.add_argument("--pin-source",action="store_true",help="bind a single input's shot observations to source bytes")
    p.add_argument("--search-query",help="optional image-to-moment query for one short proxy")
    p.add_argument("--search-model",help="pinned model for --search-query")
    p.add_argument("--search-stride",type=int,default=12,help="sample every Nth frame for image search")
    p.add_argument("--asr",choices=["auto","apple","whisper"],default="whisper")
    p.add_argument("--language",default="auto")

    p = sub.add_parser("sheet", help="numbered contact sheet of part of a video")
    p.add_argument("file")
    p.add_argument("--out", required=True)
    p.add_argument("--start", type=float, default=0.0)
    p.add_argument("--end", type=float)
    p.add_argument("--step", type=float, help="seconds between frames (default: fit 64 tiles)")
    p.add_argument("--cols", type=int, default=8)
    p.add_argument("--width", type=int, default=180, help="tile width in px")

    p = sub.add_parser("critic", help="measure a rendered export against a profile")
    p.add_argument("file")
    p.add_argument("--out", required=True, help="folder for report.json, report.md and sheets")
    p.add_argument("--profile", help="override profile; default render evidence, else legacy hype")
    p.add_argument("--bpm", type=float, help="known tempo of the edit")
    p.add_argument("--json", action="store_true", help="opt-in OEP diagnostics summary")
    p.add_argument("--caption-pixel-audit", metavar="SIDECAR", help="compare sampled pixels with explicit caption sidecar (advisory)")
    p.add_argument("--platform", help="safe zones for tiktok, reels, shorts, any (or 4:5, 1:1, 16:9); "
                   "default: the edit's platform, else the profile's")

    p = sub.add_parser("gfx", help="render a raea .tsx composition with alpha and print a video layer for it")
    p.add_argument("tsx")
    p.add_argument("--out", required=True, help="output .mov (ProRes 4444)")
    p.add_argument("--edit", help="take size and frame rate from this edit.json, and make the layer path relative to it")
    p.add_argument("--fps", type=float)
    p.add_argument("--size", help="WxH, e.g. 1080x1920")
    p.add_argument("--frames", type=int)
    p.add_argument("--composition", help="composition id, when the file registers several")
    p.add_argument("--online", action="store_true", help="let raea fetch (Google Fonts, remote media)")

    p = sub.add_parser("guide", help="moves for turning a person's note into a change (guides/moves.md)")
    p.add_argument("move", nargs="?", help="one move, e.g. quieter, bolder, retime, typeset, refuse")

    p = sub.add_parser("matte", help="person mattes for still frames (macOS, Apple Vision)")
    p.add_argument("frames", nargs="+")
    p.add_argument("--out", required=True)

    p = sub.add_parser("check", help="validate an edit.json and print its timeline, without rendering")
    p.add_argument("edit")

    p.add_argument("--json", action="store_true", help="opt-in OEP diagnostics envelope")

    p = sub.add_parser("deliver", help="write platform encodes, SRT and cover")
    p.add_argument("file", help="finished video with its studio sidecar")
    p.add_argument("--out", required=True, help="delivery directory")
    p.add_argument("--preset", action="append", choices=["reels", "tiktok", "shorts", "youtube", "whatsapp", "master"])
    p.add_argument("--whatsapp-mb", type=int, default=16, help="portable size budget in MiB")
    p.add_argument("--cover-frame", type=int)

    p = sub.add_parser("song", help="measure song downbeats, sections, builds and drops locally")
    p.add_argument("file")
    p.add_argument("--out", required=True, help="song map JSON")
    p.add_argument("--bpm", type=float)
    p.add_argument("--anchor", type=float, help="measured first downbeat in seconds")
    p.add_argument("--beats-per-bar", type=int, default=4)
    p.add_argument("--local", action="store_true", help="use Studio's local backstop directly")

    p = sub.add_parser("next", help="show the next step and missing project files")
    p.add_argument("edit", default=".", nargs="?", help="edit JSON or project directory")

    p = sub.add_parser("render", help="render an edit.json to video with sound")
    p.add_argument("edit")
    p.add_argument("--out", required=True, help="output .mp4 (or a folder when using --stills)")
    p.add_argument("--scale", type=float, default=1.0, help="0.5 = fast half-size draft")
    p.add_argument("--shots", help="render only shots A-B (1-based), e.g. 3-5")
    p.add_argument("--stills", help="save these edit frames as JPGs instead, e.g. 30,80,125")
    p.add_argument("--workers", type=int, help="parallel render processes (default: as many as memory allows; 1 = none)")

    p.add_argument("--note", help="what changed in this revision")
    p.add_argument("--draft", action="store_true", help="preview render without a completed brief and concept")
    p.add_argument("--graph", action="store_true", help="opt-in CPU grade/transform/grain experiment; unsupported shots refuse")
    p.add_argument("--ci-preview", action="store_true", help="opt-in bounded Metal/Core Image exposure preview; draft/stills only, workers=1")
    p.add_argument("--preview-proxy", action="append", default=[], metavar="MANIFEST", help="explicit preview proxy manifest; requires --draft or --stills")

    p = sub.add_parser("overlay", help="pack RGBA PNG frames into a ProRes 4444 overlay")
    p.add_argument("pattern", help="frame sequence, e.g. frames/%%04d.png")
    p.add_argument("--out", required=True, help="output .mov")
    p.add_argument("--fps", type=int, default=24)
    p.add_argument("--start", type=int, default=1, help="first frame number")

    p = sub.add_parser("resolve", help="prepare an offline source-linked bundle or send a rendered edit as a new timeline")
    p.add_argument("edit")
    modes = p.add_mutually_exclusive_group(required=True)
    modes.add_argument("--video", help="the full render of this edit (its _stems folder is used too)")
    modes.add_argument("--otio-handoff", metavar="DIR", help="prepare a new source-linked bundle offline")
    p.add_argument("--name", help="timeline name (default: the edit's title)")
    p.add_argument("--no-bridge", action="store_true", help="only write per-shot clips and an EDL")

    p = sub.add_parser("speech-cleanup-audition", help="prepare a matched blind audition of production denoise")
    p.add_argument("file")
    p.add_argument("--out", required=True)

    p = sub.add_parser("shorts", help="search a pinned transcript and prepare an explicitly selected vertical draft")
    actions = p.add_subparsers(dest="shorts_action", required=True)
    for mode in ("propose", "select"):
        q = actions.add_parser(mode)
        q.add_argument("file")
        q.add_argument("--transcript", required=True)
        q.add_argument("--out", required=True)
        if mode == "propose":
            q.add_argument("--query", required=True)
        else:
            q.add_argument("--proposals", required=True)
            q.add_argument("--id", required=True)

    p = sub.add_parser("multicam", help="measure two-camera sync and build explicit picture cuts")
    actions = p.add_subparsers(dest="multicam_action", required=True)
    for mode in ("sync", "cut"):
        q = actions.add_parser(mode)
        q.add_argument("camera_a")
        q.add_argument("camera_b")
        q.add_argument("--out", required=True)
        if mode == "sync":
            q.add_argument("--start-frame", type=int, required=True)
            q.add_argument("--end-frame", type=int, required=True)
        else:
            q.add_argument("--sync-report", required=True)
            q.add_argument("--cuts", required=True)

    p=sub.add_parser("track-plane",help="track a short CFR source with five coloured planar markers")
    p.add_argument("file")
    p.add_argument("--reanchor", type=int, action="append", default=[])

    p=sub.add_parser("search",help="rank moments in a short proxy against a local image")
    p.add_argument("search_source");p.add_argument("search_query")
    p.add_argument("--model",required=True);p.add_argument("--stride",type=int,default=12)
    p.add_argument("--cache-embeddings",action="store_true",help="reuse the last proxy gallery in the local Studio cache")

    p=sub.add_parser("observation-index",help="build or query a private source-bound observation index")
    actions=p.add_subparsers(dest="observation_action",required=True)
    b=actions.add_parser("build");b.add_argument("--report",dest="observation_reports",action="append",required=True);b.add_argument("--out",dest="observation_output",required=True)
    q=actions.add_parser("query");q.add_argument("observation_file");q.add_argument("--revision",required=True);q.add_argument("--label");q.add_argument("--start",type=float,default=0)
    q.add_argument("--end",type=float);q.add_argument("--min-score",type=float,default=.5);q.add_argument("--limit",type=int,default=20)
    q.add_argument("--text", help="literal phrase within a transcript segment")

    p=sub.add_parser("verdict-evidence",help="read-only descriptive review counts with no private paths or IDs")
    p.add_argument("--notes",action="append",required=True,help="explicit notes store; repeat for more inputs")

    p=sub.add_parser("translate-captions",help="installed-only translation of Studio caption intervals to a separate JSON report")
    p.add_argument("file",help="Studio render sidecar")
    p.add_argument("--source",required=True)
    p.add_argument("--target",required=True)

    p=sub.add_parser("translation-probe",help="installed-only native language-pair state and optional fixed headless greeting; no downloads")
    p.add_argument("--source",default="en")
    p.add_argument("--target",default="es")
    p.add_argument("--exercise",action="store_true",help="translate fixed Hello. only when English source pair is installed")

    p=sub.add_parser("upscale-probe",help="read-only VT video super-resolution model/configuration state; no download or processing")
    p.add_argument("--width",type=int,default=540)
    p.add_argument("--height",type=int,default=960)
    p.add_argument("--factor",type=int,default=4)

    p=sub.add_parser("flow-probe",help="read-only VT FRC configuration probe; no processing")
    p.add_argument("--width",type=int,default=540);p.add_argument("--height",type=int,default=960)

    p=sub.add_parser("visual-observe",help="bounded advisory aesthetics/feature-print observations; no quality verdict")
    p.add_argument("files",nargs="*");p.add_argument("--out");p.add_argument("--probe",action="store_true")
    p.add_argument("--samples",type=int,default=4);p.add_argument("--top-k",type=int,default=3)

    p=sub.add_parser("scopes",help="sampled BT.709 SDR signal scopes; neutral observations")
    p.add_argument("file");p.add_argument("--out",required=True)
    p.add_argument("--start",type=float,default=0);p.add_argument("--duration",type=float,default=30)
    p.add_argument("--fps",type=float,default=1);p.add_argument("--max-side",type=int,default=640)
    p.add_argument("--assume-bt709",choices=["limited","full"])
    p.add_argument("--role",choices=["source","rendered","unknown"],default="unknown")

    p=sub.add_parser("sound-events",help="bounded local SoundAnalysis candidate windows; no downloads")
    p.add_argument("file",nargs="?");p.add_argument("--probe",action="store_true")
    p.add_argument("--start",type=float,default=0);p.add_argument("--duration",type=float,default=30)
    p.add_argument("--out");p.add_argument("--labels-template")
    p=sub.add_parser("sound-events-score",help="score reviewed temporal labels; no native analysis")
    p.add_argument("file");p.add_argument("--labels",required=True);p.add_argument("--out")

    p = sub.add_parser("transcribe", help="local Apple/Whisper speech; assets install only when explicitly requested")
    p.add_argument("file",nargs="?")
    p.add_argument("--asr",choices=["auto","apple","whisper"],default="auto")
    p.add_argument("--probe",action="store_true",help="installed-only Apple availability/locale probe")
    p.add_argument("--install-assets",action="store_true",help="explicit Apple asset activation/download for this cached helper; requires --language")
    p.add_argument("--words",action="store_true",help="request backend word/attributed-run times")
    p.add_argument("--language", default="auto", help="e.g. en, hi (default: detect)")

    p = sub.add_parser("teardown", help="measure videos you admire; optionally save their numbers as a profile")
    p.add_argument("files", nargs="+")
    p.add_argument("--out", required=True, help="folder; one subfolder per video")
    p.add_argument("--profile", help="also save a critic profile with this name, derived from all the files")
    p.add_argument("--motion", action="store_true", help="measure one marked-plane reference video")
    p.add_argument("--compare", help="a teardown.json for standard comparison, or candidate video with --motion")
    p.add_argument("--bpm", type=float, help="known tempo (applies to every file)")
    p.add_argument("--text-step", type=float, default=0.5, help="seconds between on-screen text reads")

    p = sub.add_parser("palette", help="main colours of a video or image, OKLCH harmonies and readable text colours")
    p.add_argument("file")
    p.add_argument("--at", type=float, default=None, help="seconds into a video (default: middle)")

    p = sub.add_parser("match-grade", help="pinned RGB PNG shot-match proposal; never applies an edit")
    p.add_argument("source")
    p.add_argument("reference")
    p.add_argument("--source-sha256", required=True)
    p.add_argument("--reference-sha256", required=True)
    p.add_argument("--domain", required=True, choices=["encoded_rgb_v1"])

    p = sub.add_parser("lut", help="bake a shot's colour effects into a .cube LUT (for Resolve or any grader)")
    p.add_argument("edit")
    p.add_argument("--shot", required=True, help="shot name")
    p.add_argument("--out", required=True, help="output .cube")
    p.add_argument("--size", type=int, default=33)

    p = sub.add_parser("suggest", help="cut-on-action points and match cuts between clips")
    p.add_argument("files", nargs="+")
    p.add_argument("--out", required=True)
    p.add_argument("--bpm", type=float, help="tempo of the music, to report how far each cut is from the beat")
    p.add_argument("--music", help="music file to read the beat grid from")

    p = sub.add_parser("key", help="musical key of a song or video soundtrack")
    p.add_argument("file")

    p = sub.add_parser("schema", help="print the JSON Schema for edit.json (generated from the registries)")
    p.add_argument("--kind", choices=("edit", "brief", "concept", "ops"), default="edit")
    p = sub.add_parser("mcp", help="run as an MCP server on stdio, so any agent can call studio as tools")
    p.add_argument("--full", action="store_true", help="list every tool instead of the core editing loop")
    p.add_argument("--pack", action="append", default=[], metavar="NAME",
                   help="add a tool pack (footage, search, shorts, multicam, resolve, finish, ops, bench); repeat or comma-separate")
    p = sub.add_parser("eval", help="regression check: re-render example frames and compare fingerprints")
    p.add_argument("--update", action="store_true", help="accept the current frames as the new golden set")
    p.add_argument("--frames-only", action="store_true", help="compare frame fingerprints without running the self-test")

    sub.add_parser("catalog", help="list every effect, layer, sound and key an edit.json can use")

    p = sub.add_parser("demo", help="render, critique and review a bundled example edit in about a minute")
    p.add_argument("--out", default="cutctl-demo", help="folder for the copied example and its render")
    p.add_argument("--port", type=int, default=7317)
    p.add_argument("--no-review", action="store_true", help="stop after the render and critic")
    p.add_argument("--no-open", action="store_true", help="start the review page without opening a browser")

    p = sub.add_parser("init", help="set up a project folder and print install and MCP registration steps")
    p.add_argument("path", nargs="?", default=".")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("review", help="open the editor-style review page: watch agents work, leave notes on frames")
    p.add_argument("paths", nargs="*", help="edit.json files or folders to review (default: this repo)")
    p.add_argument("--port", type=int, default=7317)
    p.add_argument("--open", action="store_true", help="open it in the default browser")

    p = sub.add_parser("notes", help="read and resolve review notes left on an edit")
    p.add_argument("edit")
    p.add_argument("--all", action="store_true", help="include resolved notes")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--json", action="store_true", help="legacy array with additive per-note todo context")
    mode.add_argument("--agent-json", action="store_true", help="versioned note envelope, questions and next command")
    mode.add_argument("--brief", action="store_true", help="bounded agent summary (at most 40 lines)")
    p.add_argument("--resolve", type=int, metavar="ID", help="mark a note resolved (in the latest revision)")
    p.add_argument("--wontfix", type=int, metavar="ID", help="mark a note as won't fix (say why with --reply)")
    p.add_argument("--reopen", type=int, metavar="ID")
    p.add_argument("--reply", help="reply on the note named by --resolve/--wontfix/--reopen/--on")
    p.add_argument("--on", type=int, metavar="ID", help="reply without changing the status")
    p.add_argument("--add", metavar="TEXT", help="add a note (with --frames A-B and optional --region x,y,w,h)")
    p.add_argument("--frames", help="frame or range for --add, e.g. 90 or 90-110")
    p.add_argument("--region", help="x,y,w,h fractions of the frame for --add")
    p.add_argument("--keep", action="store_true", help="with --add: a note asking that this range stays as it is")
    p.add_argument("--author", default="agent")

    p = sub.add_parser("say", help="tell the person watching the review page what you are doing")
    p.add_argument("edit", help="the edit.json you are working on")
    p.add_argument("text")
    p.add_argument("--ask", action="store_true", help="ask the person a question; their answer shows in `studio notes`")
    p.add_argument("--note", type=int, help="the note this is about; it is added to that note's thread")
    p.add_argument("--author", default="agent")

    p = sub.add_parser("sounds", help="browse the sound library (synthesised and sample packs); audition sounds")
    p.add_argument("query", nargs="?", help="filter by name, group or description")
    p.add_argument("--audition", metavar="OUT.wav", help="render the matching sounds back to back, with spectrograms")
    p.add_argument("--names", help="comma-separated sounds to audition instead of the query matches")
    p.add_argument("--key", help="tune tunable sounds to this key, e.g. 'E minor'")

    sub.add_parser("selftest", help="check the tools against generated videos with known answers")

    return ap


def main(argv=None):
    a = build_parser().parse_args(argv)
    from . import workspace
    policy=workspace.active() or (workspace.activate(a.workspace or os.environ["STUDIO_WORKSPACE"]) if a.workspace or os.environ.get("STUDIO_WORKSPACE") else None)
    if policy:
        policy.namespace(a)
        policy.prepare()
    import time
    quiet = {"demo","init","multicam","shorts","bench-horizon","bench-evidence","speech-cleanup-audition","track-plane","search","observation-index","translate-captions","verdict-evidence","translation-probe","upscale-probe","bench-apple","bench-hard","import-otio","match-grade", "mcp", "schema", "catalog", "selftest", "eval", "guide", "review", "say", "sounds", "probe", "ids", "apply", "undo", "recover", "revision", "capabilities", "proxy", "interchange", "execute", "bench", "doctor", "jobs", "prune", "flow-probe", "visual-observe", "scopes", "sound-events", "sound-events-score"}
    offline_handoff = a.cmd == "resolve" and a.otio_handoff
    motion_teardown = a.cmd == "teardown" and a.motion
    activity.start(None if a.cmd in quiet or offline_handoff or motion_teardown or (a.cmd == "check" and a.json) else activity.folder_for(a), a.cmd,
                   sys.argv[1:] if argv is None else argv)
    t0, code = time.time(), 1
    try:
        code = _dispatch(a)
        return code
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
        raise
    finally:
        activity.finish(code, time.time() - t0)


def _dispatch(a):
    if a.cmd == "bench-horizon":
        from . import bench_horizon
        try:
            if a.horizon_command == "freeze":
                result = bench_horizon.freeze(a.out)
            elif a.horizon_command == "prepare":
                result = bench_horizon.prepare(a.freeze, a.out)
            else:
                result = bench_horizon.verify(a.freeze, a.work, a.checkpoint)
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
            result = {"status": "refused", "message": str(exc)[:500]}
        print(json.dumps(result, allow_nan=False))
        return int(result["status"] == "refused")
    if a.cmd == "bench-evidence":
        from . import bench_evidence
        result = bench_evidence.response(a.runs, a.review_edit, a.artifact)
        print(json.dumps(result, allow_nan=False))
        return int(result['status'] != 'collected')
    if a.cmd=="prune":
        from . import prune,diagnostics as D
        try:result=prune.plan(a.edit,a.keep_last) if a.dry_run else prune.execute(a.edit,a.execute,a.resume)
        except (OSError,ValueError,TypeError) as exc:
            result=D.envelope(a.edit,findings=[D.finding(getattr(exc,'code','prune.invalid'),str(exc))])
        print(json.dumps(result,indent=2));return 1 if result.get('status')=='error' else 0
    if a.cmd=="bench-apple":
        from . import bench_apple,diagnostics as D
        try:result=bench_apple.probe()
        except (OSError,ValueError,TypeError,KeyError) as exc:result={"status":"unavailable","message":str(exc),"model_called":False}
        print(json.dumps(result,indent=2));return 0
    if a.cmd=="bench-hard":
        from . import bench_hard as H,diagnostics as D
        try:
            if a.hard_cmd=="freeze":result=H.freeze(a.out,a.seed,a.apple)
            elif a.hard_cmd=="run":result=H.run(a.freeze,a.agent,a.out,a.label,a.time_limit,a.interface)
            elif a.hard_cmd=="report":result=H.report(a.runs,a.out)
            elif a.hard_cmd=="prepare":result=H.prepare(a.freeze,a.case,a.work)
            elif a.hard_cmd=="reference":H.reference(a.freeze,a.case,a.work);result={"status":"ok","control_only":True}
            else:result=H.verify(a.freeze,a.case,a.work)
        except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:result=D.envelope(".",findings=[D.finding("bench-hard.invalid",str(exc))])
        print(json.dumps(result,indent=2));return 1 if result.get("status")=="error" or result.get("passed") is False else 0
    if a.cmd=="import-otio":
        from . import otio_import as T,diagnostics as D
        try:result=T.import_file(a.file,a.out,a.width,a.height,a.fps,a.target_lufs,a.audio_policy)
        except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError) as exc:
            result=D.envelope(a.file,findings=[D.finding(getattr(exc,"code","import.invalid"),str(exc))])
            result.update(constructs=getattr(exc,"rows",[]),inventory_complete=False,output_published=False,incomplete_directory_exists=os.path.exists(a.out))
        print(json.dumps(result,indent=2));return 1 if result.get("status")=="error" else 0
    if a.cmd=="talk-cleanup":
        from . import talk_cleanup as T,ops,diagnostics as D
        try:
            if a.report:
                if a.out:raise ValueError("--out is only for proposal generation")
                batch=T.batch_from_report(a.edit,T.read_json(a.report),a.accept)
                result=T.audition(a.edit,batch,a.audition) if a.audition else ops.apply(a.edit,batch,not a.commit)
                if a.commit:result["undo_command"]=["studio","undo",a.edit,"--base-revision",result["document"]["revision"]]
            else:
                if not a.out or a.accept or a.commit or a.audition:raise ValueError("Propose with --out, then select --report and --accept IDs")
                result=T.propose(a.edit,a.threshold,a.minimum,a.padding)
                from pathlib import Path
                target=Path(a.out);target.parent.mkdir(parents=True,exist_ok=True)
                with target.open("x") as f:json.dump(result,f,indent=2);f.write("\n")
                result={"status":"blocked" if result["blocked"] else "proposals","report":str(target),"candidates":len(result["candidates"]),"blocked":result["blocked"],"semantic_acceptance":False}
        except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError) as exc:
            result=D.envelope(a.edit,findings=[D.finding(getattr(exc,"code","talk.invalid"),str(exc))])
        print(json.dumps(result,indent=2));return 1 if result.get("status")=="error" else 0
    if a.cmd == "doctor":
        from . import doctor
        return doctor.main((["--json"] if a.json else [])+(["--probe"] if a.probe else []))
    if a.cmd=="jobs":
        from . import jobs, diagnostics as D
        try:
            result=jobs.start(a.command,json.load(open(a.request))) if a.job_action=="start" else getattr(jobs,a.job_action)(a.job_id)
        except (OSError,ValueError,KeyError,TypeError) as exc:
            result=D.envelope(".",findings=[D.finding(getattr(exc,"code","job.invalid"),str(exc))])
        print(json.dumps(result,indent=2));return 1 if result.get("status")=="error" or result.get("state") in ("failed","interrupted") else 0
    media.need("ffmpeg", "ffprobe")

    if a.cmd == "bench":
        from . import bench, diagnostics as D
        from . import bench_runner
        try:
            if a.bench_cmd == "run":
                result=bench_runner.run(a.agent,a.tasks,a.out,a.turn_limit,a.time_limit,a.label)
                print(json.dumps(result,indent=1));return 0 if result['passed'] else 1
            elif a.bench_cmd == "report":
                result=bench_runner.report(a.runs,a.out)
                print(json.dumps(result,indent=1) if a.json else result['markdown']);return 0
            elif a.bench_cmd == "list": result = {"schema":"studio.bench/1","tasks":bench.tasks(),"model_calls":False}
            elif a.bench_cmd == "prepare": result = bench.prepare(a.task,a.output)
            elif a.bench_cmd == "reference": result = bench.reference(a.task,a.output,a.invalid_baseline)
            else: result = bench.verify(a.task,a.output)
        except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:
            result = D.envelope(getattr(a,"output","."),findings=[D.finding(getattr(exc,"code","bench.invalid"),str(exc))])
        print(json.dumps(result,indent=1))
        return 1 if result.get("status")=="error" else 0
    elif a.cmd in ("proxy", "interchange", "execute"):
        from . import proxy, interchange, executor, diagnostics as D
        try:
            if a.cmd == "proxy": result = proxy.build(a.file,a.max_side,a.cache)
            elif a.cmd == "interchange": result = interchange.export(a.edit,a.out)
            else: result = executor.execute(a.edit,a.out)
        except (OSError,ValueError,TypeError,KeyError) as exc:
            result = D.envelope(getattr(a,"edit",getattr(a,"file",".")),findings=[D.finding(getattr(exc,"code","execution.invalid"),str(exc))],losses=[str(exc)])
        print(json.dumps(result,indent=1))
        return 1 if result.get("status")=="error" else 0
    elif a.cmd in ("ids", "apply", "undo", "recover", "revision", "capabilities") or (a.cmd == "check" and a.json):
        from . import ops, diagnostics as D
        try:
            if a.cmd == "capabilities": result = ops.capabilities()
            elif a.cmd == "revision": result = {"revision": D.digest(open(a.edit,"rb").read())}
            elif a.cmd == "ids": result = ops.initialize(a.edit,a.write,a.base_revision)
            elif a.cmd == "apply": result = ops.apply(a.edit,json.load(open(a.operations)),a.dry_run)
            elif a.cmd == "undo": result = ops.undo(a.edit,a.base_revision,a.dry_run)
            elif a.cmd == "recover": result = ops.recover(a.edit, getattr(a, "abandon", False))
            else: result = D.check_document(a.edit)
        except (OSError,ValueError,TypeError,KeyError) as exc:
            finding = D.finding(getattr(exc,"code","document.invalid"),str(exc))
            if getattr(exc,"repair",None): finding["repair"] = exc.repair
            result = D.envelope(getattr(a,"edit","."),revision=getattr(exc,"revision",None),findings=[finding])
        print(json.dumps(result,indent=1,allow_nan=False))
        return 1 if result.get("status") == "error" else 0
    elif a.cmd=="plate":
        from . import plate
        try:print(json.dumps(plate.build(a.file,a.start,a.end,a.out_file,a.samples,a.matte),indent=1))
        except (ValueError,OSError,subprocess.CalledProcessError) as exc:sys.exit("studio plate: "+str(exc))
    elif a.cmd == "probe":
        print(json.dumps(media.probe(a.file), indent=1))
    elif a.cmd == "multicam":
        from . import multicam, shorts
        if a.multicam_action == "sync":
            result = shorts.response(multicam.sync, a.camera_a, a.camera_b, a.start_frame, a.end_frame, a.out)
        else:
            result = shorts.response(multicam.cut, a.camera_a, a.camera_b, a.sync_report, a.cuts, a.out)
        print(json.dumps(result, allow_nan=False))
        return int(result['status'] == 'refused')
    elif a.cmd == "shorts":
        from . import shorts
        if a.shorts_action == "propose":
            result = shorts.response(shorts.save_plan, a.file, a.transcript, a.query, a.out)
        else:
            result = shorts.response(shorts.select, a.file, a.transcript, a.proposals, a.id, a.out)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        return int(result['status'] == 'refused')
    elif a.cmd == "speech-cleanup-audition":
        from . import speech_cleanup_audition
        result = speech_cleanup_audition.response(a.file, a.out)
        print(json.dumps(result, allow_nan=False))
        return int(result['status'] != 'prepared')
    elif a.cmd == "track-plane":
        from . import planar_track
        result = planar_track.response(a.file, a.reanchor)
        print(json.dumps(result, allow_nan=False))
        return int(result['status'] != 'ok')
    elif a.cmd == "search":
        from . import visual_search
        result=visual_search.response(a.search_source,a.search_query,a.model,a.stride,a.cache_embeddings)
        print(json.dumps(result,allow_nan=False))
        return int(result['status']=='refused')
    elif a.cmd == "observation-index":
        from . import observation_index as obs
        result=obs.response(obs.build,a.observation_reports,a.observation_output) if a.observation_action=="build" else obs.response(
            obs.query,a.observation_file,a.revision,a.label,a.start,a.end,a.min_score,a.limit,a.text)
        print(json.dumps(result,allow_nan=False))
        return int(result['status']=='refused')
    elif a.cmd == "verdict-evidence":
        from . import verdict_evidence
        report=verdict_evidence.public_report(a.notes)
        print(json.dumps(report,indent=1,allow_nan=False))
        return int(report['status']=='refused')
    elif a.cmd == "translate-captions":
        from . import caption_translation
        try:
            report=caption_translation.translate_sidecar(a.file,a.source,a.target)
        except (OSError,ValueError,TypeError) as exc:
            report={'schema':'studio.caption-translation/1','status':'error','message':str(exc),
                    'request_outcome_unknown':bool(getattr(exc,'request_outcome_unknown',False))}
        print(json.dumps(report,indent=1,allow_nan=False))
        return int(report['status']!='generated-needs-review')
    elif a.cmd == "translation-probe":
        from . import caption_translation
        try:
            result=caption_translation.probe(a.source,a.target,a.exercise)
        except (OSError,ValueError,TypeError) as exc:
            unknown=bool(getattr(exc,'request_outcome_unknown',False))
            print(json.dumps({'schema':caption_translation.SCHEMA,'status':'error','message':str(exc),'translation_performed':None if unknown else False,'request_outcome_unknown':unknown,'downloads_requested':False}))
            return 1
        print(json.dumps(result,indent=1))
        return 1 if a.exercise and not result['translation_performed'] else 0
    elif a.cmd == "upscale-probe":
        from . import vt_upscale
        try:
            result=vt_upscale.probe(a.width,a.height,a.factor)
        except (OSError,ValueError,TypeError) as exc:
            print(json.dumps({'schema':vt_upscale.SCHEMA,'status':'error','message':str(exc),'native_processing':False,'downloads_requested':False}))
            return 1
        print(json.dumps(result,indent=1))
        return 0
    elif a.cmd == "flow-probe":
        from . import vt_flow
        result=vt_flow.probe(a.width,a.height);print(json.dumps(result,indent=2));return 1 if result.get("status")=="unavailable" else 0
    elif a.cmd == "visual-observe":
        from . import visual_observations as V
        try:
            if a.probe:
                if a.files or a.out:raise ValueError('--probe cannot combine with files/out')
                result=V.probe()
            else:
                if not a.files or not a.out:raise ValueError('Supply files and --out, or use --probe')
                result=V.summary(V.analyze(a.files,a.out,a.samples,a.top_k),a.out)
        except (OSError,ValueError,TypeError,KeyError) as exc:result={'schema':V.SCHEMA,'status':'error','message':str(exc)}
        print(json.dumps(result,indent=2,allow_nan=False));return 1 if result.get('status') in ('error','unavailable') else 0
    elif a.cmd == "perceive":
        from . import perceive
        search = None
        if a.search_query or a.search_model:
            if not (a.search_query and a.search_model and len(a.files)==1):
                sys.exit("studio perceive: search requires --search-query, --search-model and one short proxy")
            search = (a.search_query, a.search_model, a.search_stride)
        out, doc = perceive.run(
            a.files, a.out, a.fps, a.bpm, not a.no_transcript, not a.no_people,
            asr=a.asr, language=a.language, visual_observations=a.visual_observations, search=search, pin_source=a.pin_source,
        )
        for c in doc["clips"]:
            v = c.get("video", {})
            print("%s: %.1f s, %d shot(s)%s" % (os.path.basename(c["path"]), c["probe"]["duration"],
                                                 len(v.get("shots", [])),
                                                 "".join("\n  note: " + n for n in c["notes"])))
        print("wrote", out)
    elif a.cmd == "sheet":
        from . import sheets
        info = media.probe(a.file)
        if not info["video"]:
            sys.exit("studio: no video stream in " + a.file)
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        print("wrote", sheets.from_video(a.file, info, a.out, a.start, a.end, a.step, a.cols, a.width))
    elif a.cmd == "critic":
        from . import critic
        rep = critic.run(a.file, a.out, a.profile, a.bpm, a.platform, caption_sidecar=a.caption_pixel_audit)
        report_path = os.path.abspath(os.path.join(a.out, "report.json"))
        row = dict(verdict=rep["verdict"], video=os.path.abspath(a.file), report=report_path,
                   issues=[[c["status"], c["id"], c["message"][:200]] for c in rep.get("checks", [])
                           if c["status"] in ("FAIL", "WARN")][:20])
        activity.emit("critic", **row)
        try:  # a revision's critic also belongs in its edit's log
            with open(a.file + ".studio.json") as f:
                index = (json.load(f).get("revision") or {}).get("index")
            if index and os.path.dirname(index) != activity._state["dir"]:
                activity.emit("critic", folder=os.path.dirname(index), **row)
        except (OSError, ValueError):
            pass
        if a.json:
            from . import diagnostics
            print(json.dumps(diagnostics.critic_summary(rep), indent=1))
        else:
            with open(os.path.join(a.out, "report.md")) as f:
                print(f.read())
        return 1 if rep["verdict"] == "FAIL" else 0
    elif a.cmd == "gfx":
        from . import gfx
        try:
            size = tuple(int(x) for x in a.size.lower().split("x")) if a.size else None
        except ValueError:
            sys.exit("studio gfx: --size must be positive width and height (WxH)")
        res = gfx.run(a.tsx, a.out, a.edit, a.fps, size, a.frames, a.composition, online=a.online)
        print(json.dumps(res, indent=1))
        for w_ in res["warnings"]:
            sys.stderr.write("WARN  %s\n" % w_)
    elif a.cmd == "guide":
        from . import guide
        text = guide.get(a.move)
        if text is None:
            sys.exit("studio: no move '%s'; choose from %s" % (a.move, ", ".join(guide.moves())))
        print(text)
    elif a.cmd == "matte":
        exe = media.seg_exe()
        os.makedirs(a.out, exist_ok=True)
        from PIL import Image
        from . import matte
        import tempfile
        names = [os.path.splitext(os.path.basename(p))[0] + ".png" for p in a.frames]
        if len(set(names)) != len(names):
            sys.exit("studio matte: input frame basenames must be unique")
        try:
            with tempfile.TemporaryDirectory(prefix=".matte-stage-", dir=os.path.dirname(os.path.abspath(a.out))) as stage:
                result = subprocess.run([exe, stage] + a.frames, capture_output=True, text=True)
                if result.returncode:
                    raise matte.MatteError(result.stdout + result.stderr)
                for frame, name in zip(a.frames, names):
                    with Image.open(frame) as im:
                        size = im.size
                    try:
                        matte.read(os.path.join(stage, name), size)
                    except matte.MatteError as exc:
                        raise matte.MatteError(str(exc) + "; " + result.stdout[-1000:]) from exc
                for name in names:
                    os.replace(os.path.join(stage, name), os.path.join(a.out, name))
        except (OSError, ValueError) as exc:
            sys.exit("studio matte: " + str(exc))
        return 0
    elif a.cmd == "deliver":
        from . import delivery
        try:
            print(json.dumps(delivery.run(a.file, a.out, a.preset or delivery.PRESETS,
                                          a.whatsapp_mb, a.cover_frame), indent=1))
        except (OSError, ValueError) as exc:
            sys.exit("studio deliver: " + str(exc))
    elif a.cmd == "song":
        from . import song
        if a.beats_per_bar < 1 or (a.bpm is not None and not 0 < a.bpm < 1000) or (a.anchor is not None and not 0 <= a.anchor < float("inf")):
            sys.exit("studio song: invalid BPM, downbeat anchor or meter")
        try:
            report = song.analyze(a.file, a.bpm, a.anchor, a.beats_per_bar, not a.local)
        except (OSError, ValueError) as exc:
            sys.exit("studio song: " + str(exc))
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w") as f:
            json.dump(report, f, indent=1)
        print(json.dumps({"file": a.out, "engine": report["engine"], "bars": len(report["bars"]),
                          "downbeat_source": report["downbeat_source"], "raea_note": report["raea_note"]}, indent=1))
    elif a.cmd == "next":
        from . import project
        print(json.dumps(project.next_step(a.edit), indent=1))
    elif a.cmd in ("check", "render"):
        from . import render, spec
        try:
            if a.cmd=="render" and a.ci_preview and (not (a.draft or a.stills) or a.graph or getattr(a,"workers",None) not in (None,1)):
                raise ValueError("--ci-preview requires --draft or --stills, workers=1, and no --graph")
            E = spec.load(a.edit)
            if a.cmd == "render" and a.preview_proxy:
                if not (a.draft or a.stills): raise ValueError("--preview-proxy requires --draft or --stills")
        except (RecipeError, ValueError, OSError) as exc:
            sys.exit("ERROR " + str(exc))
        from . import project
        errors, warns, rows = spec.check(E)
        if not errors:
            full = a.cmd == "render" and not (a.stills or a.shots or a.draft)
            plan_errors, plan_notes, _ = project.check(a.edit, E, require=full)
            if a.cmd == "check" or full:
                errors += plan_errors
            else:
                warns += plan_errors
            warns += plan_notes
        fps = E["canvas"]["fps"]
        if a.cmd == "check" or errors:
            o_ = sys.stdout if a.cmd == "check" else sys.stderr
            for r in rows:
                print("%3d  f%-5d %6.2fs  %4d fr%s  %s" % (r["index"], r["start_frame"], r["start_s"], r["frames"],
                      "  %5.2f beats" % r["beats"] if r["beats"] is not None else "", r["name"]), file=o_)
            total = sum(r["frames"] for r in rows)
            print("total %d frames, %.2f s at %g fps%s" % (total, total / float(fps), fps,
                  ", %g frames per beat" % E["_beat"] if E["_beat"] else ""), file=o_)
        # For render, keep stdout clean JSON so agents can parse it; notes go to stderr.
        note = sys.stderr if a.cmd == "render" else sys.stdout
        for w in warns:
            print("WARN  " + w, file=note)
        for e in errors:
            print("ERROR " + e, file=note)
        if errors:
            activity.emit("check", errors=len(errors), warnings=len(warns), messages=(errors + warns)[:12])
            print("%d error(s). Fix them before rendering." % len(errors), file=sys.stdout if a.cmd == "check" else sys.stderr)
            return 1
        if a.cmd == "check":
            activity.emit("check", errors=len(errors), warnings=len(warns), messages=warns[:12])
            print("ok: %d warning(s)" % len(warns))
            return 0
        # Validate only the authored document. Proxy maps are internal execution state,
        # attached after check/planning so unknown authored keys still reject normally.
        if a.preview_proxy:
            from . import proxy
            try:
                E = proxy.attach(E,a.preview_proxy)
                E["_draft_preview"] = bool(a.draft)
            except (OSError,ValueError) as exc:
                sys.exit("ERROR " + str(exc))
        rng = None
        if a.shots:
            lo, _, hi = a.shots.partition("-")
            rng = (int(lo), int(hi or lo))
            if not 1 <= rng[0] <= rng[1] <= len(E["shots"]):
                sys.exit("studio: --shots must be within 1-%d" % len(E["shots"]))
        stills = [int(v) for v in a.stills.split(",")] if a.stills else None
        if a.ci_preview:
            if not (a.draft or stills) or a.graph or getattr(a,"workers",None) not in (None,1):
                sys.exit("ERROR --ci-preview requires --draft or --stills, workers=1, and no --graph")
            E["_ci_preview"]=True;E["_draft_preview"]=bool(a.draft);E["_ci_stills"]=bool(stills)
        if a.graph:
            from . import graph
            try:
                graph.check(E,range(rng[0]-1,rng[1]) if rng and not stills else None)
            except ValueError as exc:
                sys.exit("ERROR " + str(exc))
            E["_graph_enabled"] = True
        try:
            if stills:
                result = render.run(E, a.out, a.scale, rng, stills, workers=getattr(a, "workers", None))
            else:
                from . import revisions
                result = revisions.render_edit(E, a.edit, a.out, a.scale, rng, bool(a.draft or rng), a.note,
                                                getattr(a, "workers", None))
                activity.emit("revision", version=result.get("version"), file=result.get("file"),
                              note=a.note, frames=result.get("frames"), seconds=result.get("seconds"))
        except (ValueError,OSError) as exc:
            if a.ci_preview:sys.exit("ERROR Core Image preview: "+str(exc))
            raise
        print(json.dumps(result, indent=1))
    elif a.cmd == "overlay":
        from . import overlay
        try:
            print(json.dumps(overlay.pack(a.pattern, a.out, a.fps, a.start), indent=1))
        except (OSError, TypeError, ValueError, subprocess.CalledProcessError) as exc:
            sys.exit("studio: overlay failed: " + str(exc))
    elif a.cmd == "resolve":
        if a.otio_handoff:
            from . import resolve_cut_handoff
            if a.name is not None or a.no_bridge:
                result = {'status':'refused','message':'--name and --no-bridge apply only to the baked handoff'}
            else:
                result = resolve_cut_handoff.response(a.edit, a.otio_handoff)
            print(json.dumps(result, allow_nan=False))
            return int(result['status'] != 'prepared-offline')
        from . import resolve, spec
        try:
            E = spec.load(a.edit)
            if "_picture_tracks" in E:
                raise ValueError("Resolve handoff for authored picture tracks is unsupported")
        except (RecipeError, ValueError, OSError) as exc:
            sys.exit("ERROR " + str(exc))
        errors, _, _ = spec.check(E)
        if errors:
            print("\n".join("ERROR " + e for e in errors))
            return 1
        res = resolve.run(E, a.video, a.name, not a.no_bridge, edit=a.edit)
        print(json.dumps(res, indent=1))
        return 1 if "resolve_error" in res else 0
    elif a.cmd=="scopes":
        from . import scopes
        from pathlib import Path
        try:
            report=scopes.analyze(a.file,a.out,a.start,a.duration,a.fps,a.max_side,a.assume_bt709,a.role)
            result={'schema':'studio.scopes.summary/1','status':report['status'],'report':str(Path(a.out).resolve()/'report.json'),
                    'frames':report['statistics']['frames'],'pixels':report['statistics']['pixels'],
                    'fractions':report['statistics']['fractions'],'signal_range':report['signal']['range'],'exhaustive':False}
        except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:
            result={'schema':'studio.scopes.summary/1','status':'error','message':str(exc),'partial_output':str(a.out) if Path(a.out).exists() else None}
        print(json.dumps(result,indent=2,allow_nan=False));return 1 if result['status']=='error' else 0
    elif a.cmd in ("sound-events","sound-events-score"):
        from . import sound_events,fsutil
        from pathlib import Path
        try:
            if a.cmd=="sound-events":
                if a.probe:
                    if a.file or a.labels_template:raise ValueError('Probe does not accept a source/template')
                    result=sound_events.health_probe()
                else:
                    if not a.file:raise ValueError('A source file is required')
                    result=sound_events.analyze(a.file,a.start,a.duration)
            else:result=sound_events.score(json.loads(Path(a.file).read_text()),json.loads(Path(a.labels).read_text()))
            outputs=[]
            if a.out:outputs.append((Path(a.out),result))
            if a.cmd=="sound-events" and a.labels_template:outputs.append((Path(a.labels_template),sound_events.template(result)))
            destinations=[p.resolve() for p,_ in outputs]
            if len(set(destinations))!=len(destinations) or any(p.exists() for p in destinations):raise ValueError('Choose new, distinct report/template output paths')
            for path,data in outputs:
                path.parent.mkdir(parents=True,exist_ok=True);fsutil.atomic_write(path,(json.dumps(data,indent=2,allow_nan=False)+'\n').encode())
            if a.out and result.get('schema')==sound_events.SCHEMA:result=sound_events.summary(result,a.out)
        except (OSError,ValueError,KeyError,TypeError) as exc:
            result={'schema':'studio.sound-events/1','status':'error','message':str(exc),'unverified':['No label accuracy or native health is established by this error.']}
        print(json.dumps(result,indent=2,allow_nan=False));return 1 if result.get('status')=='error' else 0
    elif a.cmd == "transcribe":
        from . import transcribe
        if a.install_assets:
            from . import apple_asr
            t={'error':'--install-assets cannot combine with file, --probe, --words or --asr whisper'} if a.file or a.probe or a.words or a.asr=='whisper' else apple_asr.install_assets(a.language)
        elif a.probe:
            if a.file:return 1
            from . import apple_asr
            t=apple_asr.probe(a.language)
        elif not a.file:t={"error":"A source file is required, or use --probe"}
        else:t = transcribe.run(a.file, a.language, words=a.words, asr=a.asr)
        print(json.dumps(t, indent=1, ensure_ascii=False))
        return 1 if "error" in t else 0
    elif a.cmd == "teardown":
        if a.motion:
            from . import motion_teardown
            if len(a.files) != 1 or a.profile is not None or a.bpm is not None or a.text_step != .5:
                result = {'status':'refused','message':'Motion mode accepts one reference and optional candidate without profile, BPM or text sampling options'}
            else:
                result = motion_teardown.response(a.files[0], a.compare, a.out)
            print(json.dumps(result, allow_nan=False))
            return int(result['status'] != 'measured')
        from . import teardown
        import re as _re
        with open(os.path.join(HERE, "profiles", "hype.json")) as f:
            safe = json.load(f).get("safe_zones")
        Ts = []
        for f_ in a.files:
            sub_ = os.path.join(a.out, _re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.splitext(os.path.basename(f_))[0]))
            T = teardown.measure(f_, sub_, a.text_step, a.bpm, safe)
            Ts.append(T)
            print(teardown.report(T))
            print("wrote", sub_)
        if a.profile:
            if a.profile in ("hype", "neutral"):
                sys.exit("studio: choose a new profile name; hype and neutral are built in")
            path, _ = teardown.to_profile(Ts, a.profile)
            print("profile saved:", path, "(use: ./studio critic <export> --profile %s)" % a.profile)
        if a.compare:
            with open(a.compare) as f:
                mine = json.load(f)
            table = teardown.compare(mine, Ts)
            with open(os.path.join(a.out, "comparison.md"), "w") as f:
                f.write(table)
            print(table)
    elif a.cmd == "palette":
        import numpy as np
        from PIL import Image
        from . import palette
        if a.file.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff")):
            arr = np.asarray(Image.open(a.file).convert("RGB").resize((240, 240)), np.float32) / 255
        else:
            info = media.probe(a.file)
            v = info["video"]
            t = a.at if a.at is not None else info["duration"] / 2
            got = media.grab(a.file, v["fps_str"], [int(t * v["fps"])], (240, 240))
            arr = list(got.values())[0].astype(np.float32) / 255
        px = arr.reshape(-1, 3)
        dom = palette.dominant(px, 6)
        h = palette.accent_hue(px)
        out = {"main_colours": [{"hex": palette.hexc(c), "share": round(sh, 3),
                                 "oklch": [round(v, 3) for v in palette.rgb_to_oklch(c)]} for c, sh in dom],
               "accent_hue": None if h is None else round(h, 1),
               "harmonies": palette.harmonies(h) if h is not None else None,
               "text_on_main_colour": [dict(zip(("hex", "contrast", "kind"), palette.text_color(c, px)))
                                       for c, _ in dom[:3]]}
        print(json.dumps(out, indent=1))
    elif a.cmd == "match-grade":
        from . import shot_match
        try:
            result = shot_match.propose(a.source, a.reference, a.source_sha256, a.reference_sha256, a.domain)
        except (ValueError, OSError) as exc:
            print(json.dumps({'schema': 'studio.shot-match/1', 'status': 'error', 'message': str(exc)}))
            return 1
        print(json.dumps(result, indent=2, allow_nan=False))
        return 0 if result['status'] == 'needs-review' else 1
    elif a.cmd == "lut":
        from . import fx, spec
        E = spec.load(a.edit)
        s_ = next((s for s in E["shots"] if s["name"] == a.shot), None)
        if s_ is None:
            sys.exit("studio: no shot named %r" % a.shot)
        chain = [e for e in s_.get("fx", []) + s_.get("post", []) if e["type"] in fx.COLOR_ONLY]
        if not chain:
            sys.exit("studio: shot %r has no colour-only effects (%s)" % (a.shot, ", ".join(sorted(fx.COLOR_ONLY))))
        print("wrote", fx.write_cube(a.out, chain, a.size, a.shot), "from", [e["type"] for e in chain])
    elif a.cmd == "suggest":
        from . import suggest
        rep = suggest.run(a.files, a.out, a.bpm, a.music)
        for c_ in rep["clips"]:
            print(os.path.basename(c_["file"]), "cut on action at:",
                  ", ".join("%.2fs" % p_["t_s"] for p_ in c_["cut_on_action"]))
        for m in rep["match_cuts"][:8]:
            print("match cut: %s @%.2fs -> %s @%.2fs  score %.2f (shape %.2f, eye %.2f)"
                  % (m["from"], m["out_s"], m["to"], m["in_s"], m["score"], m["shape_match"], m["eye_trace"]))
        print("wrote", os.path.join(a.out, "suggest.json"), "and match_cuts.jpg")
    elif a.cmd == "key":
        from . import music
        x = media.audio(a.file, music.SR)
        if not len(x):
            sys.exit("studio: no audio in " + a.file)
        print(json.dumps(music.detect_key_full(x, music.SR)))
    elif a.cmd == "schema":
        from . import schema
        from . import operation_registry
        print(json.dumps(operation_registry.schema() if a.kind == "ops" else schema.build() if a.kind == "edit" else schema.planning(a.kind), indent=1))
    elif a.cmd == "mcp":
        from . import mcp
        packs = [name for item in a.pack for name in item.split(",") if name]
        mcp.serve(full=True if a.full else None, packs=packs or None)
    elif a.cmd == "eval":
        from . import evals
        res = evals.run(a.update, selftest=not a.frames_only)
        print(json.dumps({k: v for k, v in res.items() if k != "examples"}, indent=1))
        return 1 if (res["changed"] and not a.update) or res["selftest"] not in ("passed", "skipped") else 0
    elif a.cmd == "demo":
        from . import onboarding
        return onboarding.demo(a.out, review=not a.no_review, port=a.port, open_browser=not a.no_open)
    elif a.cmd == "init":
        from . import onboarding
        return onboarding.init(a.path, as_json=a.json)
    elif a.cmd == "review":
        from . import review
        review.serve(a.paths or [HERE], a.port, a.open)
    elif a.cmd == "say":
        if not os.path.exists(a.edit):
            sys.exit("studio: no such edit: " + a.edit)
        folder = os.path.dirname(os.path.abspath(a.edit)) if a.edit.endswith(".json") else os.path.abspath(a.edit)
        if a.ask:
            from . import notes
            q = notes.ask(a.edit, a.text, a.author, a.note)
            activity.emit("ask", folder=folder, id=q["id"], text=q["text"], note=a.note, author=a.author)
            print(json.dumps({"asked": q["id"], "read the answer with": "./studio notes %s" % a.edit}))
        else:
            if a.note is not None:  # on a note: it joins that note's conversation on the page
                from . import notes
                try:
                    notes.update(a.edit, a.note, reply=a.text, author=a.author)
                except ValueError as exc:
                    sys.exit("studio: " + str(exc))
            activity.emit("say", folder=folder, text=a.text, author=a.author, note=a.note)
            print("said")
    elif a.cmd == "notes":
        from . import notes
        try:
            for flag, status in (("resolve", "resolved"), ("wontfix", "wontfix"), ("reopen", "open"), ("on", None)):
                nid = getattr(a, flag)
                if nid is not None:
                    n = notes.update(a.edit, nid, status, a.reply, author=a.author)
                    activity.emit("note_update", id=n["id"], status=n["status"], reply=a.reply, author=a.author)
                    print(json.dumps({"id": n["id"], "status": n["status"], "resolved_in": n.get("resolved_in")}))
                    return 0
            if a.add:
                f0, _, f1 = (a.frames or "0").partition("-")
                region = [float(v) for v in a.region.split(",")] if a.region else None
                n = notes.add(a.edit, a.add, int(f0), int(f1 or f0), region, author=a.author, keep=a.keep)
                activity.emit("note", id=n["id"], text=n["text"], frames=n["frames"], author=a.author)
                print(json.dumps({"id": n["id"], "frames": n["frames"], "still": n["still"]}))
                return 0
        except ValueError as exc:
            sys.exit("studio: " + str(exc))
        rows = [n for n in notes.load(a.edit) if a.all or n["status"] == "open"]
        if a.json or a.agent_json:
            data = notes.agent_view(a.edit, rows)
            print(json.dumps(data["notes"] if a.json else data, indent=1))
        elif a.brief:
            print(notes.brief(a.edit, rows))
        else:
            print(notes.markdown(a.edit, rows))
    elif a.cmd == "sounds":
        from . import soundboard
        if a.audition:
            if a.names:
                names = [n.strip() for n in a.names.split(",") if n.strip()]
            else:
                found = soundboard.listing(a.query)
                names = [r["name"] for g in found["synth"].values() for r in g]
                names += [p_["pack"] + "/" + f for p_ in found["packs"] for f in p_["files"][:40]]
            print(json.dumps(soundboard.audition(names, a.audition, tune=a.key), indent=1))
        else:
            print(json.dumps(soundboard.listing(a.query), indent=1))
    elif a.cmd == "catalog":
        from . import spec
        print(json.dumps(spec.catalog(), indent=1))
    elif a.cmd == "selftest":
        from . import selftest
        return selftest.run()
    return 0
