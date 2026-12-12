#!/usr/bin/env python3
"""Check the release tree or exact Git index without printing matched values."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess

LIMIT = 5_000_000
PRIVATE = re.compile(
    rb"\x73\x72\x69\x73\x74\x69|\x6a\x75\x73\x70\x61\x79|\x2f\x55sers\x2f|"
    rb"\b(?:DSCF|IMG_)[0-9]|\x6b\x61\x72\x74\x69\x6b|\x70\x61\x72\x73\x6f\x79\x61",
    re.I,
)
SECRETS = re.compile(
    rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----|\b(?:gh[pousr]_|github_pat_)[a-zA-Z0-9_]{20,}"
    rb"|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|\bsk-(?:proj-)?[a-zA-Z0-9_-]{24,}"
    rb"|\bxox[baprs]-[a-zA-Z0-9-]{12,}|\bAIza[A-Za-z0-9_-]{35}\b"
    rb"|https?://[^\s/'\x22]{1,128}:[^\s/'\x22]{5,128}@",
)
DIGEST = re.compile(rb"(?<![0-9a-fA-F])[0-9a-fA-F]{64}(?![0-9a-fA-F])")
EMAIL = re.compile(rb"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}")
CONTENT = {".mov", ".mp4", ".mkv", ".avi", ".wav", ".flac", ".m4a", ".mp3", ".ogg", ".aif", ".aiff",
           ".webm", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic", ".dng", ".tiff"}
EXCLUDED = {".git", "collab", "projects", "reports", ".studio-cache", ".studio-tmp",
            ".studio-jobs", "__pycache__", ".venv", "dist"}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def excluded(path):
    parts = PurePosixPath(path).parts
    return (any(part in EXCLUDED or part.endswith((".revisions", ".notes")) for part in parts)
            or parts[:2] in {("evals", "frames"), ("tools", ".build")}
            or parts[-1] in {".DS_Store", ".studio-activity.jsonl"}
            or parts[-1].startswith(".studio-live.jpg")
            or parts[-1].endswith((".lock", ".pyc", ".revisions.json")))


def worktree(root):
    for here, dirs, files in os.walk(root, followlinks=False):
        for name in dirs[:]:
            child = Path(here) / name
            key = child.relative_to(root).as_posix()
            if excluded(key):
                dirs.remove(name)
            elif child.is_symlink():
                dirs.remove(name)
                yield key, None, "symlink"
        for name in files:
            child = Path(here) / name
            key = child.relative_to(root).as_posix()
            if excluded(key):
                continue
            if child.is_symlink() or not child.is_file():
                yield key, None, "non-regular file"
            else:
                with child.open("rb") as stream:
                    yield key, stream.read(LIMIT + 1), None


def index(root):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(root), *args])
    for record in git("ls-files", "--stage", "-z").split(b"\0"):
        if not record:
            continue
        attributes, raw_path = record.split(b"\t", 1)
        mode, oid, stage = attributes.decode("ascii").split()
        path = os.fsdecode(raw_path)
        if mode not in ("100644", "100755") or stage != "0" or excluded(path):
            yield path, None, "unpublishable index entry"
            continue
        if int(git("cat-file", "-s", oid)) > LIMIT:
            yield path, None, "over 5 MB"
        else:
            yield path, git("cat-file", "blob", oid), None


def check(root, *, staged=False):
    policy_path = "tools/public-tree-policy.json"
    policy_data = (
        subprocess.check_output(["git", "-C", str(root), "show", f":{policy_path}"])
        if staged else (root / policy_path).read_bytes()
    )
    policy = json.loads(policy_data)
    denied = set(policy["private_digest_fingerprints"])
    allowed_media = policy["approved_media"]
    hits, count, paths = [], 0, set()
    for path, data, problem in index(root) if staged else worktree(root):
        count += 1
        paths.add(path)
        # Policy only carries re-hashed fingerprints, never raw private digests.
        location = "<redacted path>" if (PRIVATE.search(os.fsencode(path)) or EMAIL.search(os.fsencode(path))
                                             or SECRETS.search(os.fsencode(path))) else path
        def flag(reason):
            hits.append({"path": location, "reason": reason})
        if location != path:
            flag("personal filename")
        if problem:
            flag(problem)
            continue
        if len(data) > LIMIT:
            flag("over 5 MB")
            continue
        digest = sha(data)
        if sha(digest.encode()) in denied or any(sha(token.lower()) in denied for token in DIGEST.findall(data)):
            flag("private media fingerprint")
        if PRIVATE.search(data):
            flag("personal marker")
        if SECRETS.search(data):
            flag("secret pattern")
        if b"\0" not in data and any(not email.lower().endswith((b"@example.com", b"@example.org"))
                                     for email in EMAIL.findall(data)):
            flag("unapproved email")
        if Path(path).suffix.lower() in CONTENT and allowed_media.get(path) != digest:
            flag("media outside the release allowlist")
    for path in sorted({"LICENSE", "tools/public-tree-policy.json", "tools/check_public_tree.py"} - paths):
        hits.append({"path": path, "reason": "missing release gate input"})
    return {"checked": count, "hits": len(hits), "findings": hits}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staged", action="store_true")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    report = check(args.root.resolve(), staged=args.staged)
    print(json.dumps(report, indent=2))
    return int(bool(report["hits"]))


if __name__ == "__main__":
    raise SystemExit(main())
