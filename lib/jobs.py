"""Durable, allowlisted local jobs. Cancellation belongs to the live worker.

The worker owns its child session until it has killed descendants and reaped its
leader; persisted PIDs are never used to signal processes after reconnect.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import time
import threading
import uuid

from . import runtime

TERMINAL={'succeeded','failed','cancelled','interrupted'}

def write(path,data):
    tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(data,indent=2)+'\n');os.replace(tmp,path)

def directory(job_id):
    if not isinstance(job_id,str) or not re.fullmatch('[0-9a-f]{32}',job_id):raise ValueError('Invalid job id')
    path=Path(os.environ.get('STUDIO_WORKSPACE',os.getcwd())).resolve()/'.studio-jobs'/job_id
    from . import workspace
    if workspace.active():workspace.active().asset(path,write=True)
    return path

def validate(schema,value,label):
    types={'string':str,'object':dict,'array':list,'boolean':bool,'integer':int,'number':(int,float)}
    kind=schema.get('type')
    if kind and (not isinstance(value,types[kind]) or kind in ('number','integer') and isinstance(value,bool)):raise ValueError(label+' must be '+kind)
    if 'enum' in schema and value not in schema['enum']:raise ValueError(label+' is not an allowed value')
    if kind=='string' and ('\x00' in value):raise ValueError(label+' contains NUL')
    if kind=='array':
        for v in value:validate(schema.get('items',{}),v,label+'[]')
    if kind=='object':
        props=schema.get('properties',{})
        if set(value)-set(props):raise ValueError('Unknown '+label+' fields: '+str(sorted(set(value)-set(props))))
        for key in schema.get('required',[]):
            if key not in value:raise ValueError('Missing '+label+'.'+key)
        for key,v in value.items():validate(props[key],v,label+'.'+key)

def command(kind,args):
    from . import mcp
    if kind=='bench_verify':
        validate({'type':'object','properties':{'task':{'type':'string'},'output':{'type':'string'}},'required':['task','output']},args,'arguments')
        argv=['bench','verify',args['task'],args['output']]
    elif kind in ('render','critic','perceive','deliver'):
        _,props,required=mcp.TOOLS['studio_'+kind]
        validate({'type':'object','properties':props,'required':required},args,'arguments')
        argv=mcp._args('studio_'+kind,args)
    else:raise ValueError('Job command must be render, critic, perceive, deliver or bench_verify')
    # Reject flag injection in positional paths; these become CLI argv, never shell.
    for key in ('edit','file','out','output'):
        if key in args and args[key].startswith('-'):raise ValueError(key+' must be a path, not an option')
    if any(p.startswith('-') for p in args.get('files',[])):raise ValueError('files must contain paths')
    return argv

def start(kind,args):
    argv=command(kind,args)
    from . import workspace
    policy=workspace.active()
    if policy:
        for key in ('edit','file','files','out','output','preview_proxies'):
            value=args.get(key)
            if value:
                for p in value if isinstance(value,list) else [value]:
                    path=policy.asset(p,write=key=='out')
                    if path.suffix=='.json' and path.is_file():workspace.scan(path)
    job_id=uuid.uuid4().hex;folder=directory(job_id);folder.mkdir(parents=True)
    request={'command':kind,'arguments':args,'argv':argv,'workspace':os.environ.get('STUDIO_WORKSPACE',os.getcwd())}
    write(folder/'request.json',request)
    write(folder/'status.json',{'schema':'studio.job/1','job_id':job_id,'state':'queued','created_at':time.time(),'heartbeat':time.time()})
    with open(os.devnull,'wb') as sink,(folder/'worker.log').open('wb') as log:
        subprocess.Popen(runtime.command()+['_job_worker',str(folder)],stdout=sink,stderr=log,start_new_session=True)
    return status(job_id)

def status(job_id):
    folder=directory(job_id);data=json.loads((folder/'status.json').read_text())
    # An abandoned worker is explicit, never inferred successful from output files.
    lease=(folder/'heartbeat')
    seen=max(data['heartbeat'],lease.stat().st_mtime if lease.exists() else 0)
    if data['state'] not in TERMINAL and time.time()-seen>15:
        data=dict(data,state='interrupted',diagnostics=[{'code':'job.worker-lost','message':'Worker heartbeat expired; output may be partial. No persisted PID was signalled.'}])
    return data

def cancel(job_id):
    folder=directory(job_id);data=status(job_id)
    if data['state'] in TERMINAL:return data
    (folder/'cancel.request').touch()
    until=time.monotonic()+3
    while time.monotonic()<until:
        data=status(job_id)
        if data['state'] in TERMINAL:return data
        time.sleep(.05)
    return dict(data,state='cancelling')

def result(job_id):
    folder=directory(job_id);data=status(job_id)
    if data['state'] not in TERMINAL:return dict(data,ready=False)
    if (folder/'result.json').is_file():return json.loads((folder/'result.json').read_text())
    return dict(data,ready=True,artifacts=[],diagnostics=data.get('diagnostics',[{'code':'job.result-missing','message':'Worker did not publish a terminal result; logs may be partial.'}]))

def candidates(request):
    args=request['arguments'];kind=request['command'];value=args.get('out')
    paths=[]
    if value:
        out=Path(value).resolve()
        if kind=='render' and not args.get('stills'):
            paths.extend(out.parent.glob(out.stem+'*'))
            edit=Path(args['edit']).resolve()
            paths.extend([edit.parent/(edit.stem+'.revisions'),edit.parent/('.'+edit.name+'.revisions.json')])
        else:paths.append(out)
    found=set()
    for path in paths:
        if path.is_dir():found.update(p for p in path.rglob('*') if p.is_file())
        elif path.is_file():found.add(path)
    from . import workspace
    policy=workspace.active()
    if policy:
        for path in found:policy.asset(path)
    return found

def fingerprint(path):
    stat=path.stat();return (stat.st_size,stat.st_mtime_ns)

def artifact(path,kind=None):
    digest=hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''):digest.update(chunk)
    return {'path':str(path.resolve()),'kind':kind or path.suffix.lstrip('.') or 'file','size_bytes':path.stat().st_size,'sha256':digest.hexdigest()}

def worker(folder):
    folder=Path(folder).resolve();job_id=folder.name
    if directory(job_id)!=folder:raise ValueError('Worker directory is outside job store')
    from . import workspace
    if workspace.active():workspace.active().prepare()
    stop=threading.Event()
    def heartbeat():
        while not stop.is_set():
            (folder/'heartbeat').touch();stop.wait(1)
    threading.Thread(target=heartbeat,daemon=True).start()
    request=json.loads((folder/'request.json').read_text());argv=command(request['command'],request['arguments'])
    data=json.loads((folder/'status.json').read_text());data.update(state='running',started_at=time.time(),worker_pid=os.getpid())
    before={p:fingerprint(p) for p in candidates(request)};child=None;cancelled=False;diagnostics=[];exit_code=None
    try:
        with (folder/'stdout.log').open('wb') as stdout,(folder/'stderr.log').open('wb') as stderr:
            child=subprocess.Popen(runtime.command()+argv,stdout=stdout,stderr=stderr,start_new_session=True)
            data['child_pid']=child.pid
            while True:
                data['heartbeat']=time.time();write(folder/'status.json',data)
                if (folder/'cancel.request').exists():
                    data['state']='cancelling';write(folder/'status.json',data)
                    # Do not reap/poll between TERM and KILL: group leader's PID
                    # cannot be reused, even if it exits before its descendants.
                    try:os.killpg(child.pid,signal.SIGTERM)
                    except ProcessLookupError:pass
                    time.sleep(.2);kill_denied=False
                    try:os.killpg(child.pid,signal.SIGKILL)
                    except ProcessLookupError:pass
                    except PermissionError:kill_denied=True
                    exit_code=child.wait(timeout=3)
                    if kill_denied:
                        # Some host sandboxes deny a second signal after TERM.
                        # A read-only group existence check may still prove it gone.
                        try:os.killpg(child.pid,0)
                        except ProcessLookupError:pass
                        else:raise PermissionError('Cannot verify the child group is gone after denied SIGKILL')
                    cancelled=True;break
                exit_code=child.poll()
                if exit_code is not None:break
                time.sleep(.1)
        state='cancelled' if cancelled else 'succeeded' if exit_code==0 else 'failed'
    except Exception as exc:
        if child and child.returncode is None:
            try:os.killpg(child.pid,signal.SIGKILL)
            except (ProcessLookupError,PermissionError):pass
            try:child.wait(timeout=3)
            except subprocess.TimeoutExpired:diagnostics.append({'code':'job.cancel-unverified','message':'Host denied termination; child may still be running.'})
        state='failed';diagnostics.append({'code':'job.worker-error','message':str(exc)})
    artifacts=[]
    try:
        artifacts=[artifact(p) for p in sorted(candidates(request)) if p not in before or fingerprint(p)!=before[p]]
        for name in ('stdout.log','stderr.log','worker.log'):
            path=folder/name
            if path.exists():artifacts.append(artifact(path,'log'))
    except Exception as exc:diagnostics.append({'code':'job.artifact-error','message':str(exc)});state='failed' if state=='succeeded' else state
    payload=None
    try:
        if (folder/'stdout.log').stat().st_size<=4*1024*1024:payload=json.loads((folder/'stdout.log').read_text())
        else:diagnostics.append({'code':'job.stdout-log','message':'Large stdout retained completely as a hashed log artifact; not duplicated in payload.'})
    except (ValueError,OSError):pass
    if state=='failed':diagnostics.append({'code':'job.command-failed','message':'Command failed; inspect complete stdout/stderr artifacts.'})
    if state=='cancelled':diagnostics.append({'code':'job.cancelled','message':'Child process group terminated before the worker reaped its leader; artifacts may be partial.'})
    data.update(state=state,finished_at=time.time(),heartbeat=time.time(),exit_code=exit_code)
    write(folder/'result.json',dict(data,ready=True,artifacts=artifacts,diagnostics=diagnostics,payload=payload))
    write(folder/'status.json',data)
    stop.set()
    return 0
