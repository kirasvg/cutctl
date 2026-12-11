"""Shared installed runtime for the cutctl, zoetro and studio commands."""
__version__ = '0.2.0'


def main():
    import os
    from pathlib import Path
    import sys
    script=Path(__file__).resolve().parent/'studio'
    os.execv(sys.executable,[sys.executable,str(script)]+sys.argv[1:])
