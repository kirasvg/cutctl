#!/usr/bin/env python3
"""Check spec traceability, not semantic conformance or the truth of normative prose."""
import argparse
import ast
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]


def check(path=None):
    path=Path(path or ROOT/'protocol/OEP.md').resolve()
    errors=[];requirements=[]
    names=subprocess.run([sys.executable,'-c','from lib import agent_docs;print("\\n".join(agent_docs.command_help()))'],capture_output=True,text=True,check=True,cwd=ROOT).stdout
    choices=set(names.split())
    for line in path.read_text().splitlines():
        if not re.search(r'\b(?:MUST|SHOULD)(?: NOT)?\b',line):continue
        if not re.match(r'^\| N\d+ \|',line):
            errors.append('Untraced normative statement: '+line);continue
        parts=[p.strip() for p in line.split('|')[1:-1]]
        if len(parts)!=5:errors.append('Malformed requirement row: '+line);continue
        key,statement,schema,command,test=parts;requirements.append(key)
        for label,cell in [('schema',schema),('test',test)]:
            links=re.findall(r'\]\(([^)]+)\)',cell)
            if not links:errors.append(key+': missing '+label+' link');continue
            for link in links:
                file,_,fragment=link.partition('#');file=(path.parent/file).resolve()
                if not file.is_file():errors.append(key+': missing '+str(file));continue
                if label=='schema':
                    try:
                        data=json.loads(file.read_text())
                        if '$schema' not in data:raise ValueError('not a schema')
                        if fragment:
                            for part in fragment.lstrip('/').split('/'):
                                part=part.replace('~1','/').replace('~0','~')
                                data=data[int(part)] if isinstance(data,list) else data[part]
                    except (ValueError,KeyError,IndexError,TypeError):errors.append(key+': invalid schema pointer')
                else:
                    try:
                        cls,method=fragment.split('.')
                        tree=ast.parse(file.read_text());node=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name==cls)
                        if not any(isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name==method for n in node.body):raise ValueError('missing method')
                    except (ValueError,StopIteration):errors.append(key+': missing test method '+fragment)
        cmd=re.fullmatch(r'`studio ([a-z]+)(?: [^`]+)?`',command)
        if not cmd or cmd[1] not in choices:errors.append(key+': missing CLI command')
        elif '--' in command:
            detail=subprocess.run([str(ROOT/'studio'),cmd[1],'--help'],capture_output=True,text=True,check=True).stdout
            for flag in re.findall(r'--[a-z-]+',command):
                if flag not in detail:errors.append(key+': missing CLI flag '+flag)
    if len(requirements)!=len(set(requirements)):errors.append('Duplicate requirement IDs')
    if not requirements:errors.append('No requirements found')
    return {'requirements':len(requirements),'errors':errors,'scope':'traceability only; does not execute cited tests'}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('spec',nargs='?');args=parser.parse_args()
    result=check(args.spec);print(json.dumps(result,indent=2));raise SystemExit(bool(result['errors']))
