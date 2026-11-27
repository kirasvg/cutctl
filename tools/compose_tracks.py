#!/usr/bin/env python3
"""Compile two explicit picture tracks into a new Studio edit."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.picture_tracks import compile_edit, require


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tracks', type=Path)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    try:
        path = args.tracks.resolve()
        require(path.is_file() and path.stat().st_size <= 128 * 1024, 'Expected a two-track JSON file up to 128 KiB')
        edit, report = compile_edit(json.loads(path.read_bytes()), path.parent)
        data = (json.dumps(edit, indent=2, allow_nan=False) + '\n').encode()
        with tempfile.TemporaryDirectory(dir=args.out.parent, prefix='.studio-b2-') as tmp:
            stage = Path(tmp) / 'edit.json'
            stage.write_bytes(data)
            os.link(stage, args.out)
        print(json.dumps(report, indent=2))
    except (OSError, ValueError) as exc:
        parser.exit(1, 'Track compile refused: %s\n' % exc)


if __name__ == '__main__':
    main()
