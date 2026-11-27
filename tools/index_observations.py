#!/usr/bin/env python3
"""Private bounded index over source-bound observations."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from lib.observation_index import build, query, response

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest='command',required=True)
    b=sub.add_parser('build');b.add_argument('--report',action='append',required=True);b.add_argument('--out',required=True)
    q=sub.add_parser('query');q.add_argument('index');q.add_argument('--revision',required=True);q.add_argument('--label');q.add_argument('--start',type=float,default=0);q.add_argument('--end',type=float);q.add_argument('--min-score',type=float,default=.5);q.add_argument('--limit',type=int,default=20)
    q.add_argument('--text')
    a=p.parse_args(argv)
    result = (response(build,a.report,a.out) if a.command=='build' else
              response(query,a.index,a.revision,a.label,a.start,a.end,a.min_score,a.limit,a.text))
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))
    return int(result['status']=='refused')

if __name__=='__main__':raise SystemExit(main())
