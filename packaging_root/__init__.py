"""Shared installed runtime for the cutctl, zoetro and studio commands."""
__version__ = '0.2.2'


def main():
    import os
    from pathlib import Path
    import sys
    script=Path(__file__).resolve().parent/'studio'
    argv=[sys.executable,str(script)]+sys.argv[1:]
    if os.name=='nt':
        # Windows execv starts a new process and exits this one, which drops piped stdin (MCP).
        import subprocess
        sys.exit(subprocess.call(argv))
    os.execv(sys.executable,argv)
