"""First-run commands: `demo` shows a finished edit in under a minute, `init` sets up a project.

Neither command installs anything or edits another application's settings. `init` prints
the exact install and MCP registration commands for what it finds on this machine.
"""
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys

from . import runtime

EXAMPLE = ("first-cut.edit.json", "first-cut.brief.json", "first-cut.concept.json")


def _install_hint(tool):
    system = platform.system()
    if system == "Darwin":
        return "brew install ffmpeg"
    if system == "Windows":
        return "winget install Gyan.FFmpeg"
    if shutil.which("apt-get"):
        return "sudo apt-get install ffmpeg"
    if shutil.which("dnf"):
        return "sudo dnf install ffmpeg"
    return "install ffmpeg (it provides %s) from https://ffmpeg.org/download.html" % tool


def missing_tools():
    return [(tool, _install_hint(tool)) for tool in ("ffmpeg", "ffprobe") if not shutil.which(tool)]


def _run(args, label):
    print("· " + label, flush=True)
    result = subprocess.run(runtime.command() + args, capture_output=True, text=True)
    if result.returncode != 0 and not (args[0] == "critic" and result.stdout):
        sys.stderr.write(result.stdout[-2000:] + result.stderr[-2000:])
        raise SystemExit("%s failed (exit %d)" % (args[0], result.returncode))
    return result


def demo(out="cutctl-demo", review=True, port=7317, open_browser=True):
    """Copy the bundled first-cut example, check, render and critique it, then open the review page."""
    gaps = missing_tools()
    if gaps:
        for tool, hint in gaps:
            print("%s is missing. Install it with: %s" % (tool, hint))
        return 1
    folder = Path(out).expanduser().resolve()
    folder.mkdir(parents=True, exist_ok=True)
    for name in EXAMPLE:
        source = runtime.ROOT / "examples" / name
        if not source.is_file():
            print("The bundled example %s is missing from this install." % name)
            return 1
        target = folder / name
        if not target.exists():
            shutil.copyfile(source, target)
    edit, video, review_dir = folder / EXAMPLE[0], folder / "first-cut.mp4", folder / "review"
    _run(["check", str(edit)], "checking the edit")
    _run(["render", str(edit), "--out", str(video), "--workers", "1"], "rendering 3 seconds of 720x720 video")
    _run(["critic", str(video), "--profile", "neutral", "--out", str(review_dir)], "running the critic")
    try:
        report = json.loads((review_dir / "report.json").read_text())
        counts = {}
        for check in report.get("checks", []):
            counts[check["status"]] = counts.get(check["status"], 0) + 1
        verdict = "%s (%s)" % (report.get("verdict"), ", ".join("%d %s" % (n, s) for s, n in sorted(counts.items())))
        if any(c["id"] == "loudness" and c["status"] != "PASS" for c in report.get("checks", [])):
            verdict += "; the example is silent, so the loudness WARN is expected"
    except (OSError, ValueError, KeyError):
        verdict = ""
    print("\nDone. Files in %s:" % folder)
    print("  first-cut.edit.json   the edit (plain JSON: change a colour or word and re-run)")
    print("  first-cut.mp4         the render, with its stems beside it")
    print("  review/               critic report, shots.jpg and safe_zones.jpg")
    if verdict:
        print("  critic: " + verdict.strip())
    if not review:
        return 0
    print("\nOpening the review page on http://localhost:%d (Ctrl+C to stop)." % port)
    args = ["review", str(edit), "--port", str(port)] + (["--open"] if open_browser else [])
    return subprocess.call(runtime.command() + args)


def _server_command(workspace):
    """How an MCP client should start this install: uvx once published, this checkout otherwise."""
    installed = shutil.which(runtime.NAME)
    if installed:
        base = [installed]
    elif (runtime.ROOT / ".git").exists() or (runtime.ROOT / "pyproject.toml").exists():
        base = [sys.executable, str(runtime.ROOT / "studio")]
    else:
        base = ["uvx", runtime.NAME]
    return base + ["mcp", "--workspace", str(workspace)]


def clients():
    """MCP clients found on this machine, by command or settings folder. Read-only."""
    home = Path.home()
    support = home / "Library" / "Application Support" if sys.platform == "darwin" else \
        Path(os.environ.get("APPDATA", home / "AppData" / "Roaming")) if os.name == "nt" else home / ".config"
    found = []
    if shutil.which("claude"):
        found.append("claude-code")
    if (support / "Claude").is_dir():
        found.append("claude-desktop")
    if shutil.which("gemini") or (home / ".gemini").is_dir():
        found.append("gemini-cli")
    if shutil.which("codex") or (home / ".codex").is_dir():
        found.append("codex")
    if (home / ".cursor").is_dir():
        found.append("cursor")
    if (home / ".codeium" / "windsurf").is_dir():
        found.append("windsurf")
    return found, support


def registration(client, command, support):
    name = runtime.NAME
    quoted = " ".join('"%s"' % part if " " in part else part for part in command)
    server = {"mcpServers": {name: {"command": command[0], "args": command[1:]}}}
    if client == "claude-code":
        return "claude mcp add %s -- %s" % (name, quoted)
    if client == "gemini-cli":
        return "gemini mcp add %s %s" % (name, quoted)
    if client == "codex":
        return "codex mcp add %s -- %s" % (name, quoted)
    path = {"claude-desktop": support / "Claude" / "claude_desktop_config.json",
            "cursor": Path.home() / ".cursor" / "mcp.json",
            "windsurf": Path.home() / ".codeium" / "windsurf" / "mcp_config.json"}[client]
    return "Add this to %s (merge with any servers already there):\n%s" % (path, json.dumps(server, indent=2))


def init(path=".", as_json=False):
    """Create a project folder layout and print setup steps. Writes only inside `path`."""
    root = Path(path).expanduser().resolve()
    for name in ("footage", "renders", "delivery"):
        (root / name).mkdir(parents=True, exist_ok=True)
    gaps = missing_tools()
    found, support = clients()
    command = _server_command(root)
    report = {"workspace": str(root), "missing": [{"tool": t, "install": h} for t, h in gaps],
              "clients": {c: registration(c, command, support) for c in found},
              "server_command": command}
    if as_json:
        print(json.dumps(report, indent=1))
        return 1 if gaps else 0
    print("Project folder: %s" % root)
    print("  footage/   put original clips here (cutctl never modifies them)")
    print("  renders/   renders and critic reports")
    print("  delivery/  platform encodes from `%s deliver`" % runtime.NAME)
    print()
    if gaps:
        print("Missing tools:")
        for tool, hint in gaps:
            print("  %s: %s" % (tool, hint))
    else:
        print("ffmpeg and ffprobe: found")
    print()
    if found:
        print("Register the MCP server with the agents found on this machine:")
        for client, text in report["clients"].items():
            print("\n[%s]\n%s" % (client, text))
    else:
        print("No MCP client found. Any client can start the server with:\n  " + " ".join(command))
    print("\nThe default server lists the 14 core editing tools. Add --pack NAME or --full for more.")
    print("Then ask your agent: \"Read the cutctl guide, perceive footage/ and make a 20-second cut.\"")
    return 1 if gaps else 0
