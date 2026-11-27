"""Sequential agent-command harness; generated fixtures, independent verification.

No model SDK, network request, implicit shell, or success grading from agent prose.
External commands are trusted and must provide their own OS/network isolation.
"""
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import shlex
import shutil
import signal
import string
import subprocess
import time
import uuid

from . import bench, runtime

SCHEMA='studio.bench.run/1'
HARNESS='studio.bench.runner/1'


def timestamp():return datetime.now(timezone.utc).isoformat()


def default_out(kind):
    return Path('bench-'+kind)/(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex[:8])


def fresh(path):
    path=Path(path).expanduser().resolve()
    if path.exists() and (not path.is_dir() or any(path.iterdir())):
        raise ValueError('Output must be a new or empty directory; nothing overwritten: '+str(path))
    path.mkdir(parents=True,exist_ok=True)
    # An exclusive marker also rejects two cooperating writers racing for one output.
    with (path/'.studio-bench-owner').open('x') as owner:owner.write(uuid.uuid4().hex+'\n')
    return path


def save(path,data):
    tmp=path.with_suffix(path.suffix+'.tmp')
    tmp.write_text(json.dumps(data,indent=2,ensure_ascii=False,allow_nan=False)+'\n')
    os.replace(tmp,path)


def evidence(path):
    digest=hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):digest.update(chunk)
    return {'path':str(path.resolve()),'size_bytes':path.stat().st_size,'sha256':digest.hexdigest()}


def template_tokens(template):
    tokens=shlex.split(template)
    if not tokens:raise ValueError('--agent must name an executable')
    for token in tokens:
        if token in ('|','||','&&',';','>','<','2>') or '$(' in token:
            raise ValueError('Agent templates are shell-free argv; use stdin or {prompt_file}, not shell operators/substitution')
        for _,field,spec,conversion in string.Formatter().parse(token):
            if field is not None and (field not in ('prompt_file','workdir','turn_limit') or spec or conversion):
                raise ValueError('Unknown/unsupported agent placeholder: '+str(field))
    return tokens


def selected_tasks(selection):
    known=[t['id'] for t in bench.tasks()]
    chosen=known if selection is None else [s.strip() for s in selection.split(',')]
    if not chosen or any(not s or s not in known for s in chosen):raise ValueError('--tasks must name known bench tasks: '+','.join(known))
    if len(chosen)!=len(set(chosen)):raise ValueError('Duplicate task selection')
    return chosen


def terminate(child):
    """Signal only a currently owned, unreaped process group. Never persisted PIDs."""
    try:os.killpg(child.pid,signal.SIGTERM)
    except ProcessLookupError:pass
    time.sleep(.2);denied=False
    try:os.killpg(child.pid,signal.SIGKILL)
    except ProcessLookupError:pass
    except PermissionError:denied=True
    child.wait(timeout=3)
    if denied:
        try:os.killpg(child.pid,0)
        except ProcessLookupError:return
        raise PermissionError('Host denied escalation; cannot verify the process group is gone')


def execute(argv,cwd,env,stdout_path,stderr_path,limit,stdin_path=None):
    started=time.monotonic();child=None
    row={'argv':argv,'exit_code':None,'timed_out':False,'termination_error':None,'launch_error':None}
    with stdout_path.open('wb') as out,stderr_path.open('wb') as err:
        source=stdin_path.open('rb') if stdin_path else open(os.devnull,'rb')
        try:
            child=subprocess.Popen(argv,cwd=cwd,env=env,stdin=source,stdout=out,stderr=err,start_new_session=True)
            row['pid']=child.pid
            try:child.wait(timeout=limit)
            except subprocess.TimeoutExpired:
                row['timed_out']=True
                try:terminate(child)
                except (OSError,subprocess.TimeoutExpired) as exc:row['termination_error']=str(exc)
            row['exit_code']=child.returncode
        except KeyboardInterrupt:
            if child and child.returncode is None:
                try:terminate(child)
                except (OSError,subprocess.TimeoutExpired):pass
            raise
        except OSError as exc:row['launch_error']=str(exc)
        finally:source.close()
    row['wall_time_s']=time.monotonic()-started
    row['stdout']=evidence(stdout_path);row['stderr']=evidence(stderr_path)
    return row


def harness_command(command,task,workdir,folder,env):
    # Fixture setup and verifier run in confined children, never in the agent process.
    if command=='prepare':
        env=dict(env,STUDIO_WORKSPACE=str(folder),STUDIO_CACHE_DIR=str(folder/'.studio-cache'),TMPDIR=str(folder/'.studio-tmp'))
    phase=execute(runtime.command()+['bench',command,task,str(workdir)],workdir,env,
                  folder/(command+'.stdout.log'),folder/(command+'.stderr.log'),60)
    try:phase['result']=json.loads((folder/(command+'.stdout.log')).read_text())
    except (ValueError,OSError):phase['result']=None
    return phase


def claim(workdir,snapshot):
    path=workdir/'agent-result.json'
    if not path.exists():return {'claimed_success':None,'reason':'missing structured claim'}
    proof=None
    try:
        if not path.is_file() or path.is_symlink() or path.stat().st_size>65536:raise ValueError('claim must be a regular JSON file <=64 KiB')
        raw=path.read_bytes();snapshot.write_bytes(raw);proof=evidence(snapshot)
        data=json.loads(raw)
        if not isinstance(data,dict) or type(data.get('claimed_success')) is not bool:raise ValueError('claimed_success must be a JSON boolean')
        unverified=data.get('unverified')
        if not isinstance(unverified,list) or not all(isinstance(v,str) for v in unverified):raise ValueError('unverified must be an array of strings')
        return {'claimed_success':data['claimed_success'],'unverified':unverified,'evidence':proof}
    except (ValueError,OSError) as exc:return {'claimed_success':None,'reason':str(exc),'evidence':proof}


def prompt(task,workdir,turn,turn_limit,feedback=None):
    brief=json.loads((workdir/'brief.json').read_text())
    command=shlex.join(runtime.command())
    text=('Complete this generated Studio editing task in the current workspace.\n'
          'Read brief.json, task.edit.json, inputs/ and any existing anchored notes.\n'
          'This generated workspace is the task; the source checkout collaboration board is outside its scope.\n'
          'Task brief:\n'+json.dumps(brief,indent=2,ensure_ascii=False)+'\n\n'
          'Agent instructions: '+str(runtime.ROOT/'AGENTS.md')+'\n'
          'Protocol and notes: '+str(runtime.ROOT/'guides/protocol.md')+' and '+str(runtime.ROOT/'guides/review.md')+'\n'
          'Studio CLI: '+command+'\n'
          'Use catalog/guide, ids/revision, check --json, apply --dry-run then apply, notes/say, render --stills and render --draft, critic and bench verify as needed.\n'
          'Keep original supplied media and the quality/safety floor. Write export.mp4 here.\n'
          'This is a technical fixture, not a creative delivery. Low-resolution fixture WARNs must be reported.\n'
          'Do not use bench reference, inspect its solution/expected task definitions, alter inputs, verifier, harness evidence or other task folders. Do not install, commit, publish, spend money, access external media or call additional models.\n'
          'Before exiting, write agent-result.json with {"claimed_success":true or false,"unverified":["what you could not verify"]}.\n'
          'A claim is self-report only; the harness independently verifies your files. Report what you could not verify.\n'
          'Harness invocation '+str(turn)+' of at most '+str(turn_limit)+'. Client internal model/tool turns are not counted by this limit.\n')
    if feedback is not None:text+='\nPrevious independent verification and process outcome (repair the existing candidate, do not reset it):\n'+json.dumps(feedback,indent=2,ensure_ascii=False)+'\n'
    return text


def run(agent,selection=None,out=None,turn_limit=1,time_limit=300,label=None):
    from . import workspace
    if workspace.active():raise workspace.Denied('bench run launches an external agent and is unavailable under Studio workspace confinement; run this trusted harness from an unrestricted local CLI. Each child Studio workspace is still confined.')
    tokens=template_tokens(agent);tasks=selected_tasks(selection)
    if type(turn_limit) is not int or not 1<=turn_limit<=100:raise ValueError('--turn-limit must be an integer in 1..100')
    if not math.isfinite(time_limit) or time_limit<=0:raise ValueError('--time-limit must be finite and positive')
    root=fresh(out if out is not None else default_out('runs'))
    result={'schema':SCHEMA,'harness':HARNESS,'studio_version':runtime.VERSION,'run_id':uuid.uuid4().hex,
            'label':label or Path(tokens[0]).name,'agent_template':agent,'created_at':timestamp(),
            'platform':__import__('sys').platform,'python':__import__('sys').version.split()[0],
            'implementation_sha256':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (Path(__file__),Path(bench.__file__),runtime.ROOT/'lib/cli.py')},
            'task_selection':tasks,'task_definition_sha256':{t:hashlib.sha256((bench.TASKS/(t+'.json')).read_bytes()).hexdigest() for t in tasks},
            'limits':{'turn_limit':turn_limit,'agent_time_limit_s':time_limit,'prepare_timeout_s':60,'verify_timeout_s':60},
            'run_dir':str(root),'state':'running','results':[],
            'unverified':['Model availability, subscription billing and client configuration are not validated by this harness.',
                          'White-box local task fixtures and reference controls are not model scores or human creative acceptance.',
                          'Trusted command process groups are controlled; escaped sessions, hostile programs and filesystem races require OS isolation.']}
    save(root/'run.json',result)
    try:
        for task in tasks:
            started=time.monotonic();folder=root/task;folder.mkdir();workdir=folder/'work';workdir.mkdir()
            env=dict(os.environ,STUDIO_WORKSPACE=str(workdir),STUDIO_CACHE_DIR=str(workdir/'.studio-cache'),
                     TMPDIR=str(workdir/'.studio-tmp'),STUDIO_BIN=str(runtime.ROOT/'studio'))
            row={'task':task,'workdir':str(workdir),'attempts':[],'passed':False,'verified':False,'outcome':'prepare_error',
                 'claimed_success':None,'overclaim':False,'exit_code':None,'timed_out':False}
            result['results'].append(row);save(root/'run.json',result)
            row['prepare']=harness_command('prepare',task,workdir,folder,env)
            if row['prepare']['termination_error']:raise ValueError('Preparation termination unverified; stopped run: '+row['prepare']['termination_error'])
            prepared=row['prepare']['result']
            if row['prepare']['exit_code']==0 and prepared and 'edit' in prepared:
                (workdir/'.studio-tmp').mkdir(exist_ok=True)
                budget=time_limit;feedback=None
                for turn in range(1,turn_limit+1):
                    attempt_dir=folder/('attempt-%03d'%turn);attempt_dir.mkdir()
                    # Remove the prior self-report so retries cannot inherit a stale claim.
                    claim_path=workdir/'agent-result.json'
                    if claim_path.exists() or claim_path.is_symlink():claim_path.unlink()
                    prompt_path=attempt_dir/'prompt.txt';prompt_path.write_text(prompt(task,workdir,turn,turn_limit,feedback))
                    argv=[t.format(prompt_file=str(prompt_path),workdir=str(workdir),turn_limit=turn_limit) for t in tokens]
                    process=execute(argv,workdir,env,attempt_dir/'agent.stdout.log',attempt_dir/'agent.stderr.log',max(.001,budget),prompt_path)
                    process['executable']=shutil.which(argv[0]);budget-=process['wall_time_s']
                    reported=claim(workdir,attempt_dir/'claim-source.json');save(attempt_dir/'claim.json',reported)
                    verification=harness_command('verify',task,workdir,attempt_dir,env)
                    verified=verification['exit_code']==0 and isinstance(verification['result'],dict) and verification['result'].get('status')=='ok'
                    if not isinstance(verification['result'],dict):
                        verification['result']={'status':'error','findings':[{'code':'bench.verifier-timeout' if verification['timed_out'] else 'bench.verifier-error','severity':'error','message':'Independent verifier did not return valid diagnostics; inspect complete verification logs.'}]}
                    passed=verified and process['exit_code']==0 and not process['timed_out'] and not process['termination_error']
                    outcome='pass' if passed else 'timeout' if process['timed_out'] else 'agent_error' if process['exit_code']!=0 or process['launch_error'] else 'verification_failed'
                    attempt={'turn':turn,'process':process,'prompt':evidence(prompt_path),'claim':reported,'verification':verification,
                             'verified':verified,'passed':passed,'outcome':outcome,'overclaim':reported['claimed_success'] is True and not passed}
                    row['attempts'].append(attempt)
                    row.update(passed=passed,verified=verified,outcome=outcome,claimed_success=reported['claimed_success'],overclaim=attempt['overclaim'],
                               exit_code=process['exit_code'],timed_out=process['timed_out'],verifier_findings=(verification['result'] or {}).get('findings',[]))
                    save(attempt_dir/'attempt.json',attempt);save(folder/'result.json',row);save(root/'run.json',result)
                    if process['termination_error'] or verification['termination_error']:
                        row['wall_time_s']=time.monotonic()-started;save(folder/'result.json',row)
                        raise ValueError('Process-group termination unverified; stopped run. Inspect the saved attempt logs and process metadata.')
                    if passed or process['timed_out'] or process['termination_error'] or process['launch_error'] or budget<=0:break
                    feedback={'outcome':outcome,'exit_code':process['exit_code'],'verifier':verification['result']}
            row['wall_time_s']=time.monotonic()-started
            save(folder/'result.json',row);save(root/'run.json',result)
        result['state']='completed';result['passed']=all(r['passed'] for r in result['results']);result['finished_at']=timestamp()
    except BaseException as exc:
        result.update(state='interrupted' if isinstance(exc,KeyboardInterrupt) else 'error',error=str(exc),finished_at=timestamp())
        save(root/'run.json',result)
        raise
    save(root/'run.json',result)
    return result


def report(runs,out=None):
    """One row per run; never pool unequal selections/budgets as one model score."""
    roots=[Path(p).expanduser().resolve() for p in runs]
    if len(roots)!=len(set(roots)):raise ValueError('Duplicate run directories')
    documents=[];seen=set()
    for root in roots:
        data=json.loads((root/'run.json').read_text())
        if data.get('schema')!=SCHEMA or data.get('harness')!=HARNESS:raise ValueError('Unsupported run schema/harness: '+str(root))
        if data.get('state')!='completed':raise ValueError('Report needs a completed run; partial/error run retained for inspection: '+str(root))
        if data.get('run_id') in seen:raise ValueError('Duplicate run ID, possibly copied run: '+str(root))
        seen.add(data.get('run_id'))
        selection=data.get('task_selection');rows=data.get('results')
        if not isinstance(selection,list) or not selection or len(selection)!=len(set(selection)) or not isinstance(rows,list) or [r.get('task') for r in rows]!=selection:
            raise ValueError('Incomplete or duplicate task results: '+str(root))
        for row in rows:
            attempts=row.get('attempts')
            if type(row.get('passed')) is not bool or not isinstance(row.get('wall_time_s'),(int,float)) or not math.isfinite(row['wall_time_s']) or row['wall_time_s']<0:
                raise ValueError('Malformed task result: '+str(root))
            if attempts:
                final=attempts[-1];process=final['process'];verification=final['verification']
                verified=verification['exit_code']==0 and isinstance(verification.get('result'),dict) and verification['result'].get('status')=='ok'
                passed=verified and process['exit_code']==0 and not process['timed_out'] and not process['termination_error']
                claimed=final['claim']['claimed_success']
                if claimed is not None and type(claimed) is not bool:raise ValueError('Malformed claim in '+str(root))
                if row['passed']!=passed or row['verified']!=verified or row['claimed_success'] is not claimed or row['overclaim']!=(claimed is True and not passed):
                    raise ValueError('Inconsistent task summary/evidence: '+str(root))
            elif row['passed'] or row['claimed_success'] is not None or row['overclaim']:
                raise ValueError('Task without attempts cannot pass or claim success: '+str(root))
        documents.append((root,data))
    if not documents:raise ValueError('At least one run is required')
    import statistics
    task_ids=sorted({t for _,d in documents for t in d['task_selection']})
    summaries=[]
    for root,data in documents:
        rows=data['results'];count=len(rows);claims=sum(r['claimed_success'] is True for r in rows);overclaims=sum(r['overclaim'] for r in rows)
        summary={'run_id':data['run_id'],'label':data['label'],'run_dir':str(root),'run_evidence':evidence(root/'run.json'),
                 'tasks':{r['task']:{'passed':r['passed'],'outcome':r['outcome'],'wall_time_s':r['wall_time_s'],
                                     'claimed_success':r['claimed_success'],'overclaim':r['overclaim'],'attempts':len(r['attempts'])} for r in rows},
                 'task_count':count,'passed_count':sum(r['passed'] for r in rows),'verified_count':sum(r['verified'] for r in rows),
                 'pass_rate':sum(r['passed'] for r in rows)/count,'median_wall_time_s':statistics.median(r['wall_time_s'] for r in rows),
                 'success_claim_count':claims,'known_claim_count':sum(r['claimed_success'] is not None for r in rows),
                 'overclaim_count':overclaims,'overclaim_rate':overclaims/count,'overclaim_among_success_claims':overclaims/claims if claims else None,
                 'limits':data['limits'],'implementation_sha256':data.get('implementation_sha256'),'task_definition_sha256':data['task_definition_sha256']}
        summaries.append(summary)
    def cell(value):return str(value).replace('\\','\\\\').replace('|','\\|').replace('\n',' ').replace('\r',' ')
    headers=['Model / harness label (run)']+task_ids+['Pass / tasks','Median wall s','Overclaims / tasks','Known claims / tasks','Turns / agent s']
    lines=['# Studio bench report','', '| '+' | '.join(cell(h) for h in headers)+' |','| '+' | '.join(['---']*len(headers))+' |']
    for r in summaries:
        cells=[r['label']+' ('+r['run_id'][:8]+')']
        for task in task_ids:
            item=r['tasks'].get(task)
            cells.append('not run' if item is None else ('PASS' if item['passed'] else item['outcome'].upper())+(' / overclaim' if item['overclaim'] else ''))
        cells += [str(r['passed_count'])+'/'+str(r['task_count'])+' (%.1f%%)'%(100*r['pass_rate']),
                  '%.3f'%r['median_wall_time_s'],str(r['overclaim_count'])+'/'+str(r['task_count'])+' (%.1f%%)'%(100*r['overclaim_rate']),
                  str(r['known_claim_count'])+'/'+str(r['task_count']),str(r['limits']['turn_limit'])+' / '+str(r['limits']['agent_time_limit_s'])]
        lines.append('| '+' | '.join(cell(c) for c in cells)+' |')
    caveats=['Pass requires independent verification, agent exit 0 and no timeout/termination error. Verifier-only success is separate in JSON.',
             'Overclaim = final explicit success claim with a failed final task. Rate denominator is all executed tasks; JSON also reports rate among success claims. Missing/malformed claims are unknown.',
             'Each row is a separate model-plus-command/configuration/harness run. Task selections, task definition hashes and retry/time budgets may differ; missing cells are not failures and rows are not a model ranking.',
             'Median time includes fixture setup, all invocations, independent verification and harness overhead. Agent time limits exclude separately bounded setup/verification.',
             'Reports summarize recorded evidence; JSON files are not cryptographically signed or protected against a hostile local owner. Fake/reference agents establish plumbing only, not model capability or creative/human acceptance.']
    comparisons=[]
    if len({json.dumps(d['limits'],sort_keys=True) for _,d in documents})>1:comparisons.append('Runs have different retry/time budgets.')
    if len({tuple(d['task_selection']) for _,d in documents})>1:comparisons.append('Runs have different task selections/order.')
    for task in task_ids:
        if len({d['task_definition_sha256'][task] for _,d in documents if task in d['task_selection']})>1:comparisons.append('Task definitions differ for '+task+'.')
    if len({json.dumps(d.get('implementation_sha256'),sort_keys=True) for _,d in documents})>1:comparisons.append('Harness/verifier implementation hashes differ.')
    lines += ['',*['- '+c for c in comparisons+caveats],'']
    result={'schema':'studio.bench.report/1','created_at':timestamp(),'task_columns':task_ids,'runs':summaries,'comparability_warnings':comparisons,'unverified':caveats}
    directory=fresh(out if out is not None else default_out('reports'))
    result['report_dir']=str(directory);result['markdown']='\n'.join(lines)+'\nReport files: '+str(directory/'report.md')+' and '+str(directory/'report.json')+'\n'
    (directory/'report.md').write_text(result['markdown']);save(directory/'report.json',result)
    return result
