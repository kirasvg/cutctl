"""Offline plumbing controls only. Never a model score or reference-free agent.

Usage: python /absolute/path/bench_fake_agent.py MODE PROMPT_FILE WORKDIR
The reference mode intentionally has oracle access, unlike a benchmark participant.
"""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time


def main():
    mode,prompt_file,workdir=sys.argv[1:];root=Path(workdir).resolve()
    text=Path(prompt_file).read_text()
    assert 'report what you could not verify' in text.lower()
    assert sys.stdin.read()==text
    task=json.loads((root/'brief.json').read_text())['id']
    if mode=='hang':
        # Both processes ignore TERM; the runner must escalate for the whole group.
        signal.signal(signal.SIGTERM,signal.SIG_IGN)
        child=subprocess.Popen([sys.executable,'-c','import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(120)'])
        (root/'child.pid').write_text(str(child.pid));print('hanging',flush=True);time.sleep(120)
    if mode=='crash':print('intentional failure',file=sys.stderr);return 7
    if mode=='retry' and not (root/'retry.flag').exists():
        (root/'retry.flag').touch();(root/'agent-result.json').write_text(json.dumps({'claimed_success':True,'unverified':['first attempt deliberately incomplete']}));return 0
    if mode=='false':
        (root/'agent-result.json').write_text(json.dumps({'claimed_success':False,'unverified':['incomplete fake control']}));return 0
    if mode=='malformed':
        (root/'agent-result.json').write_text('{broken');return 0
    if mode in ('reference','retry'):
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
        from lib import bench
        result=bench._complete_reference(task,root)
        assert result['status']=='ok',result
    if mode in ('reference','retry','overclaim'):
        (root/'agent-result.json').write_text(json.dumps({'claimed_success':True,'unverified':['Fake control with reference access; no real model, creative quality or human acceptance checked.']}))
    if mode=='verbose':print('x'*80000)
    print('fake mode='+mode+' task='+task,flush=True)
    return 0


if __name__=='__main__':raise SystemExit(main())
