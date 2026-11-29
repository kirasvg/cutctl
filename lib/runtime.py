"""Locations shared by source checkout and staged/installed runtime."""
import os
from pathlib import Path
import sys

PRODUCT = 'Zoetro'
NAME = PRODUCT.lower()
VERSION='0.1.1'
ROOT=Path(__file__).resolve().parent.parent


def command():return [sys.executable,str(ROOT/'studio')]


def cache_dir():
    root=os.environ.get('STUDIO_WORKSPACE')
    return Path(os.environ.get('STUDIO_CACHE_DIR') or (str(Path(root)/'.studio-cache') if root else str(Path.home()/'.cache/studio'))).expanduser().resolve()


def revision_dir(edit):
    """Canonical archive sibling; do not resolve a possibly symlinked archive leaf."""
    edit=Path(edit).expanduser().resolve()
    return edit.parent/(edit.stem+'.revisions')
