"""Control-only agent. No model calls. Not a benchmark score."""
import json,sys
from pathlib import Path
if __package__ in (None,''):sys.path.insert(0,str(Path(__file__).resolve().parents[1]));__package__='lib'
from . import bench_hard as H
if __name__=='__main__':
    mode,frozen,prompt,work=sys.argv[1:];work=Path(work);key=H.read(work/'brief.json')['case']
    if mode=='reference':H.reference(frozen,key,work)
    elif mode=='noop':pass
    elif mode=='overclaim':H.save(work/'agent-result.json',{'claimed_success':True,'unverified':[]})
    else:raise ValueError('unknown control')
