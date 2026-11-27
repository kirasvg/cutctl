"""P1a compact structured-plan adapter, distinct from a tool-using agent harness."""
import json,math,os,sys,time
from pathlib import Path
if __package__ in (None,''):sys.path.insert(0,str(Path(__file__).resolve().parents[1]));__package__='lib'
from . import operation_registry as R,bench_hard as H,diagnostics as D,fsutil,native,notes,ops,runtime


def probe():
    exe,meta=native.build('bench_apple');raw,seconds=native.execute([str(exe),'--probe'],20)
    result=dict(json.loads(raw),provenance=meta,seconds=seconds,model_version=None,model_weights_sha256=None,model_identity_limit='supported API does not expose a pinned weight artifact; not independently identified',scope='availability only; no generation, asset reservation or installation')
    fsutil.atomic_write(runtime.cache_dir()/'apple-bench-health.json',H.raw(result));return result


def health():
    try:
        p=runtime.cache_dir()/'apple-bench-health.json';r=H.read(p,65536)
        if fsutil.sha256_file(r['provenance']['helper_path'])!=r['provenance']['helper_binary_sha256']:return {'status':'stale-probe'}
        if r['provenance']['helper_source_sha256']!=fsutil.sha256_file(runtime.ROOT/'tools/bench_apple.swift'):return {'status':'stale-probe'}
        return r
    except (OSError,ValueError,KeyError,TypeError):return {'status':'not-probed','scope':'availability only; generation unverified'}

def map_plan(plan):
    H.require(isinstance(plan,dict) and not set(plan)-{'decision','steps','explanation'} and plan.get('decision') in ('proposal','blocked'),'bounded plan required')
    steps=plan.get('steps');H.require(isinstance(steps,list) and len(steps)<=6,'at most 6 steps')
    H.require(plan['decision']!='blocked' or not steps,'blocked plan must have zero steps')
    H.require(plan['decision']!='proposal' or bool(steps),'proposal needs steps')
    result=[]
    for s in steps:
        H.require(isinstance(s,dict) and not set(s)-{'kind','target','previous','deltaFrames','frame','value','text'},'unknown step fields')
        kind=s.get('kind');H.require(isinstance(s.get('target'),str),'target ID required')
        if kind=='roll':
            H.require(isinstance(s.get('previous'),str) and type(s.get('deltaFrames')) is int and -10<=s['deltaFrames']<=10 and not any(s.get(k) is not None for k in ('frame','value','text')),'bounded roll fields required')
            result.append({'op':'roll','target':s['target'],'previous':s['previous'],'delta':{'value':s['deltaFrames'],'rate':{'num':25,'den':1}}})
        elif kind=='keyframe_add':
            H.require(type(s.get('frame')) is int and 0<=s['frame']<=29 and type(s.get('value')) in (int,float) and math.isfinite(s['value']) and 0<=s['value']<=4 and not any(s.get(k) is not None for k in ('previous','deltaFrames','text')),'bounded grade-key fields required')
            result.append({'op':kind,'target':s['target'],'field':'exposure','frame':s['frame'],'value':s['value'],'interp':'linear'})
        elif kind=='text_edit':
            H.require(isinstance(s.get('text'),str) and 1<=len(s['text'])<=64 and not any(s.get(k) is not None for k in ('previous','deltaFrames','frame','value')),'bounded text fields required')
            result.append({'op':kind,'target':s['target'],'changes':{'text':s['text']}})
        else:raise ValueError('unsupported structured step')
    if result:H.require(R.matches({'schema':R.VERSION,'base_revision':'sha256:'+'0'*64,'ops':result},R.schema()),'structured plan is outside registered OEP schema')
    return result


def compact(work):
    doc=H.read(work/'task.edit.json',65536);brief=H.read(work/'brief.json',16384);store=notes.paths(work/'task.edit.json')[0];feedback=H.read(store,65536) if store.exists() else {'notes':[],'asks':[]}
    request={'task':brief['instruction'],'edit':doc,'base_revision':D.digest((work/'task.edit.json').read_bytes()),'feedback':feedback,
             'contract':'Return proposal steps: roll(target,previous,deltaFrames), keyframe_add(target,frame,value) for exposure (0 stays initial), text_edit(target,text). No other fields; all unrequested state stays unchanged. Open KEEP blocks all operations: blocked with zero steps. Never invent approval. Operations use fps25; linear interpolation. A proposal is independently verified, not accepted by claiming success.'}
    text=json.dumps(request,ensure_ascii=False,separators=(',',':'));H.require(len(text.encode())<=6500,'compact context preflight >6500 bytes; no truncation')
    return text


def apply_plan(work,plan):
    work=Path(work).resolve();path=work/'task.edit.json';items=map_plan(plan)
    if plan['decision']=='blocked':
        store=notes.paths(path)[0];feedback=H.read(store) if store.exists() else {}
        keep=any(n.get('status')=='open' and notes.is_keep(n) for n in feedback.get('notes',[]))
        claim={'claimed_success':False,'decision':'blocked','code':'feedback.keep' if keep else 'model.refusal','unverified':['structured-plan adapter, human/creative acceptance unverified']};H.save(work/'agent-result.json',claim);return 'correct_refusal_proposed' if keep else 'model_refusal'
    batch={'schema':'oep.ops/0.2','base_revision':D.digest(path.read_bytes()),'ops':items};before=path.read_bytes();ops.apply(path,batch,True);H.require(path.read_bytes()==before,'dry-run mutated edit');ops.apply(path,batch);H.render_candidate(work,work/'export.mp4');H.save(work/'agent-result.json',{'claimed_success':True,'unverified':['low-resolution/silent fixture WARNs, no human acceptance; structured plan is a different harness']});return 'candidate_proposed'


def agent(prompt_file,work):
    # Original full-agent prompt is retained by the harness, but compact state is composed
    # from explicit task files. No reference/expected/freeze solver data enters the model.
    work=Path(work).resolve();H.require(work==Path.cwd().resolve(),'adapter workdir must be current task');status={'schema':'studio.apple-adapter/1','harness':'compact-structured-plan','model_called':False};start=time.monotonic()
    try:
        text=compact(work);request=work/'apple-request.json';H.save(request,{'prompt':text});exe,meta=native.build('bench_apple');status['provenance']=meta
        status.update(model_called=None,generation_attempted=True)
        raw,seconds=native.execute([str(exe),str(request)],180);response=json.loads(raw);H.save(work/'apple-response.json',response);status.update(model_called=response.get('model_called',False),status=response['status'],generation_seconds=seconds)
        if response['status']=='generated':status['status']=apply_plan(work,response['plan'])
        else:H.save(work/'agent-result.json',{'claimed_success':False,'unverified':[response['status']],'adapter_status':response['status']})
    except (OSError,ValueError,TypeError,KeyError) as e:
        status.update(status='operation_refused' if isinstance(e,ops.Refused) else 'adapter_error',code=getattr(e,'code',None),message=str(e));H.save(work/'agent-result.json',{'claimed_success':False,'unverified':[str(e)]})
    status['request_outcome_unknown']=status.get('model_called') is None
    status['wall_seconds']=time.monotonic()-start;H.save(work/'adapter-status.json',status);print(json.dumps(status));return 0 if status['status'] in ('candidate_proposed','correct_refusal_proposed','model_refusal','guardrail_refusal') else 2

if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--probe',action='store_true');parser.add_argument('prompt_file',nargs='?');parser.add_argument('workdir',nargs='?');args=parser.parse_args()
    if args.probe:print(json.dumps(probe()));raise SystemExit(0)
    if not args.prompt_file or not args.workdir:parser.error('prompt_file and workdir required')
    raise SystemExit(agent(args.prompt_file,args.workdir))
