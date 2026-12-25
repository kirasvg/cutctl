"""Generate the command map and validate agent documentation against the live interfaces."""
import argparse
from collections import defaultdict
import json
from pathlib import Path

from . import cli, mcp, runtime


WORKFLOWS = {
    "Start": "demo init",
    "Understand footage": (
        "perceive probe sheet transcribe matte visual-observe sound-events sound-events-score "
        "find search observation-index suggest teardown palette"
    ),
    "Edit": (
        "next check ids revision apply undo recover shorts multicam follow track-plane talk-edit talk-cleanup "
        "import-otio proxy interchange execute schema"
    ),
    "Finish picture and sound": (
        "plate key lut gfx blocks style overlay match-grade scopes translate-captions translation-probe "
        "upscale-probe flow-probe speech-cleanup-audition song fit-music upscale sounds render"
    ),
    "Review": "review live critic notes say verdict-evidence",
    "Hand off": "resolve",
    "Deliver": "deliver",
    "Agent runtime and tests": (
        "jobs prune doctor bench bench-apple bench-hard bench-evidence bench-horizon "
        "capabilities guide mcp assist bench-people eval catalog selftest"
    ),
}

EXPERIMENTAL = set((
    "bench-people bench-hard bench-evidence bench-horizon capabilities execute flow-probe import-otio "
    "follow interchange match-grade multicam observation-index proxy prune scopes find search shorts sound-events "
    "sound-events-score speech-cleanup-audition talk-cleanup talk-edit track-plane translate-captions upscale "
    "verdict-evidence visual-observe"
).split())
PROBE_ONLY = {"bench-apple", "probe", "translation-probe", "upscale-probe"}

# What `cutctl --help` shows: enough to go from raw clips to a finished video.
EVERYDAY = {
    "Start": {"init": "set up a project folder and connect your agent", "demo": "make and check an example video in about a minute"},
    "Look": {"perceive": "measure your clips and make contact sheets of them"},
    "Edit": {"assist": "change an edit in plain words, with a model on this computer or a server you name",
             "review": "open the edit in your browser: watch it, comment on frames, chat",
             "check": "find mistakes in an edit before rendering"},
    "Finish": {"render": "make the video", "critic": "measure the result and list what to fix",
               "deliver": "export for Reels, TikTok, Shorts, YouTube, WhatsApp", "resolve": "carry on in DaVinci Resolve"},
}


def tier(name):
    return "probe-only" if name in PROBE_ONLY else "experimental" if name in EXPERIMENTAL else "stable"


def everyday_help():
    rows = ["cutctl: tools that let any coding agent see, hear and judge video.", "", "usage: cutctl COMMAND [options]", ""]
    for group, names in EVERYDAY.items():
        rows += [group] + ["  %-10s %s" % row for row in names.items()] + [""]
    return "\n".join(rows + ["cutctl help WORDS     find a command by what it does, such as: cutctl help captions",
                             "cutctl help all       every command", "cutctl COMMAND -h     options of one command"])


def full_help(words=()):
    """Every command by job, or the ones whose name or description has all the words. Experimental ones come last."""
    about = command_help()
    hit = lambda n: all(w.lower().rstrip("s") in (n + " " + about[n] + " " + " ".join(v.get(n, "") for v in EVERYDAY.values())).lower() for w in words)
    rows, lab = [], [n for g in WORKFLOWS.values() for n in g.split() if tier(n) != "stable" and hit(n)]
    for group, names in WORKFLOWS.items():
        keep = [n for n in names.split() if tier(n) == "stable" and hit(n)]
        if keep:
            rows += [group] + ["  %-12s %s" % (n, about[n]) for n in keep] + [""]
    if lab:
        rows += ["Experimental: these work and are tested, but may change in any release"] + ["  %-24s %s" % (n, about[n]) for n in lab] + [""]
    return "\n".join(rows).rstrip()


# Most MCP tool names correspond to their CLI spelling with underscores.
TOOL_COMMANDS = {
    **{name: "assist" for name in mcp.PACKS["plain"]},
    "apply_batch": "apply",
    "bench_horizon_verify": "bench-horizon",
    "job_cancel": "jobs",
    "job_result": "jobs",
    "job_start": "jobs",
    "job_status": "jobs",
    "multicam_cut": "multicam",
    "multicam_sync": "multicam",
    "observation_query": "observation-index",
    "operation_schema": "schema",
    "prune_execute": "prune",
    "shorts_propose": "shorts",
    "talk_edit_build": "talk-edit",
    "talk_edit_propose": "talk-edit",
    "shorts_score": "shorts",
    "shorts_select": "shorts",
    "shorts_sentences": "shorts",
}

CANDIDATE_AGENTS = "collab/research/os2-candidate/AGENTS.md"
CANDIDATE_MANIFEST = "collab/research/os6-candidate/manifest.json"
QUICKSTART = "guides/agents-quickstart.md"


def command_help():
    # Argparse stores each registered subparser's one-line help as a choice action.
    action, = (item for item in cli.build_parser()._actions
               if isinstance(item, argparse._SubParsersAction))
    descriptions = {choice.dest: choice.help for choice in action._get_subactions()}
    if descriptions.keys() != action.choices.keys():
        raise ValueError("Every CLI command needs one-line help")
    return descriptions


def primary_tools(*, confined):
    return [row["name"] for row in mcp._listed_tools(confined=confined)
            if row["name"].startswith(mcp.PRIMARY_PREFIX)]


def inventory_summary(commands, unrestricted, confined):
    return (f"cutctl has **{len(commands)} top-level CLI commands** and "
            f"**{len(unrestricted)} primary MCP tools** "
            f"(**{len(confined)}** in a workspace). `cutctl mcp` lists the "
            f"**{len(mcp.CORE)} core tools** by default; add `--pack NAME` or `--full` for the rest. "
            "Older `zoetro_*` and `studio_*` names still work when called but are not listed.")


def cell(value):
    return " ".join(value.split()).replace("|", "\\|")


def command_map(commands, unrestricted, confined):
    classified = [name for group in WORKFLOWS.values() for name in group.split()]
    if len(classified) != len(set(classified)) or set(classified) != commands.keys():
        raise ValueError(f"CLI workflow coverage differs: {sorted(commands.keys() ^ set(classified))}")
    if (EXPERIMENTAL | PROBE_ONLY) - commands.keys() or EXPERIMENTAL & PROBE_ONLY:
        raise ValueError("Invalid CLI status classification")

    tools_by_command = defaultdict(list)
    for tool in unrestricted:
        suffix = tool.removeprefix(mcp.PRIMARY_PREFIX)
        command = TOOL_COMMANDS.get(suffix, suffix.replace("_", "-"))
        if command not in commands:
            raise ValueError(f"Map {tool} to a registered CLI command")
        tools_by_command[command].append(tool)

    rows = [inventory_summary(commands, unrestricted, confined), "",
            "Status describes the command's primary use. See its guide or `--help` for profile-specific limits.",
            "", "| Workflow | CLI | Status | One-line help | MCP |",
            "|---|---|---|---|---|"]
    for workflow, group in WORKFLOWS.items():
        for name in group.split():
            status = tier(name)
            tools = ", ".join(f"`{tool}`" for tool in sorted(tools_by_command[name])) or "—"
            rows.append(f"| {workflow} | `{name}` | {status} | {cell(commands[name])} | {tools} |")
    return "\n".join(rows)


def short_map(commands, unrestricted, confined):
    """For AGENTS.md, which every session reads: the everyday commands, then names only."""
    command_map(commands, unrestricted, confined)
    everyday = [n for g in EVERYDAY.values() for n in g]
    rows = [inventory_summary(commands, unrestricted, confined), "", "| Everyday | What it does |", "|---|---|"]
    rows += [f"| `{n}` | {cell(d)} |" for g in EVERYDAY.values() for n, d in g.items()] + [""]
    for workflow, group in WORKFLOWS.items():
        names = [n for n in group.split() if n not in everyday and tier(n) == "stable"]
        if names:
            rows.append(f"- **{workflow}:** " + ", ".join(f"`{n}`" for n in names))
    lab = [n for g in WORKFLOWS.values() for n in g.split() if tier(n) != "stable" and n not in everyday]
    rows += [f"- **Experimental:** " + ", ".join(f"`{n}`" for n in lab), "",
             "`cutctl help WORDS` finds a command by what it does. `guides/commands.md` has every command with its status and MCP tools."]
    return "\n".join(rows)


def guide_table(guides):
    rows = ["| Guide | Topic |", "|---|---|"]
    for path, guide in sorted(guides):
        title = next((line[2:] for line in guide.read_text().splitlines() if line.startswith("# ")), None)
        if not title:
            raise ValueError(f"Guide needs a title: {guide.name}")
        rows.append(f"| `{path}` | {cell(title)} |")
    return "\n".join(rows)


def stability_lists(commands):
    """The STABILITY.md command lists, by tier, from the same sets as the AGENTS map."""
    tiers = (("Stable", lambda c: c not in EXPERIMENTAL and c not in PROBE_ONLY),
             ("Experimental", lambda c: c in EXPERIMENTAL),
             ("Probe-only", lambda c: c in PROBE_ONLY))
    rows = []
    for title, keep in tiers:
        names = sorted(c for c in commands if keep(c))
        rows.append(f"**{title} ({len(names)}):** " + ", ".join(f"`{n}`" for n in names))
    return "\n\n".join(rows)


def blocks(root):
    commands = command_help()
    unrestricted = primary_tools(confined=False)
    confined = primary_tools(confined=True)
    command_rows = command_map(commands, unrestricted, confined)
    guides = [(p.relative_to(root).as_posix(), p) for p in (root / "guides").glob("*.md")]
    result = {
        "AGENTS.md": {"command-and-tool-map": short_map(commands, unrestricted, confined), "topic-guide-table": guide_table(guides)},
        "guides/commands.md": {"command-and-tool-map": command_rows},
        QUICKSTART: {"discovery-counts": inventory_summary(commands, unrestricted, confined)},
    }
    if (root / "STABILITY.md").is_file():
        result["STABILITY.md"] = {"command-tiers": stability_lists(commands)}
    if (root / CANDIDATE_AGENTS).is_file():
        manifest = json.loads((root / CANDIDATE_MANIFEST).read_text())
        staged_guides = [(row["path"], root / row.get("source", row["path"]))
                         for row in manifest["files"]
                         if row["path"].startswith("guides/") and row["path"].endswith(".md")]
        result[CANDIDATE_AGENTS] = {"command-and-tool-map": command_rows,
                                   "topic-guide-table": guide_table(staged_guides)}
    return result


def sync(root=runtime.ROOT, *, write=False):
    changed = []
    for rel, sections in blocks(root).items():
        path = root / rel
        original = updated = path.read_text()
        for name, body in sections.items():
            begin, end = f"<!-- BEGIN GENERATED: {name} -->", f"<!-- END GENERATED: {name} -->"
            if updated.count(begin) != 1 or updated.count(end) != 1:
                raise ValueError(f"{rel} needs one pair of {name} generation markers")
            start = updated.index(begin) + len(begin)
            finish = updated.index(end)
            if finish < start:
                raise ValueError(f"{rel} generation markers out of order: {name}")
            updated = updated[:start] + "\n" + body + "\n" + updated[finish:]
        if original != updated:
            changed.append(rel)
            if write:
                path.write_text(updated)
    return changed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="refresh generated sections")
    args = parser.parse_args()
    changes = sync(write=args.write)
    if changes:
        print(("Updated " if args.write else "Stale generated sections in ") + ", ".join(changes))
    else:
        print("Agent documentation matches live commands, MCP tools and guides")
    return int(bool(changes) and not args.write)


if __name__ == "__main__":
    raise SystemExit(main())
