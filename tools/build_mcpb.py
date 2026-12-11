#!/usr/bin/env python3
"""Stage a Claude Desktop extension folder (MCP Bundle) for this machine's platform.

    python3 tools/build_mcpb.py build/mcpb
    npx @anthropic-ai/mcpb pack build/mcpb cutctl.mcpb

The folder holds mcpb/manifest.json, the cutctl runtime in server/ and NumPy and Pillow
in server/deps. NumPy and Pillow are platform wheels, so build on the platform the bundle
targets; the manifest declares macOS. Nothing is downloaded except those two packages.
"""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent.parent


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out", type=Path, help="new folder to stage the bundle in")
    args = parser.parse_args()
    out = args.out.resolve()
    if out.exists():
        raise SystemExit("%s already exists; choose a new folder" % out)
    sys.path.insert(0, str(ROOT))
    import build_backend
    with tempfile.TemporaryDirectory() as tmp:
        wheel = Path(tmp) / build_backend.build_wheel(tmp)
        with zipfile.ZipFile(wheel) as archive:
            archive.extractall(Path(tmp) / "wheel")
        shutil.copytree(Path(tmp) / "wheel" / "studio_runtime", out / "server")
    (out / "server" / "studio").chmod(0o755)
    subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--target", str(out / "server" / "deps"),
                    "numpy>=1.23", "Pillow>=9"], check=True)
    shutil.copyfile(ROOT / "mcpb" / "manifest.json", out / "manifest.json")
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md", "README.md"):
        if (ROOT / name).is_file():
            shutil.copyfile(ROOT / name, out / name)
    print("Staged %s. Validate and pack it with:\n  npx @anthropic-ai/mcpb validate %s\n  npx @anthropic-ai/mcpb pack %s cutctl.mcpb"
          % (out, out, out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
