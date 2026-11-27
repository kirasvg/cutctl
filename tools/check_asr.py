#!/usr/bin/env python3
"""Score a saved routed transcript against an independently supplied truth JSON."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from lib.asr_metrics import evaluate

p=argparse.ArgumentParser(description=__doc__)
p.add_argument('report');p.add_argument('truth');a=p.parse_args()
try:print(json.dumps(evaluate(json.loads(Path(a.report).read_text()),json.loads(Path(a.truth).read_text())),indent=2,allow_nan=False))
except (OSError,ValueError,KeyError,TypeError) as exc:p.exit(1,str(exc)+'\n')
