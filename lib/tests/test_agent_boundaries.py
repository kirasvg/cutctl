"""Agent product boundaries through the real CLI and independent MCP sessions."""
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from unittest.mock import patch
from .. import doctor, runtime


def run(tmp,check,skip=None):
    root=Path(tmp)/'round-f';root.mkdir(exist_ok=True);root=root.resolve();ok=True
    env=dict(os.environ,STUDIO_WORKSPACE=str(root),STUDIO_CACHE_DIR=str(root/'.studio-cache'))
    def cli(*args):return subprocess.run(runtime.command()+list(args),env=env,capture_output=True,text=True)
    def mcp(name,args):
        msg={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':name,'arguments':args}}
        p=subprocess.run(runtime.command()+['mcp'],input=json.dumps(msg)+'\n',env=env,capture_output=True,text=True)
        response=json.loads(p.stdout)['result'];return json.loads(response['content'][0]['text'])
    p=cli('doctor','--json');data=json.loads(p.stdout)
    import jsonschema
    jsonschema.validate(data,json.loads((runtime.ROOT/'schemas'/'doctor.schema.json').read_text()))
    caps=json.loads(cli('capabilities').stdout)
    ok &= check('F doctor: schema and shared capabilities',p.returncode==0 and data['product']=='cutctl' and caps['engine']=='cutctl'
                and data['capabilities']==caps['runtime_capabilities'],data['status'])
    original=doctor.shutil.which
    with patch.object(doctor.shutil,'which',side_effect=lambda x:None if x=='ffmpeg' else original(x)),patch.dict(os.environ,STUDIO_CACHE_DIR=str(root/'.studio-cache')):
        missing=doctor.report()
    with patch.object(doctor.sys,'platform','linux'):other=doctor.availability()
    ok &= check('F doctor: missing core tool and nonmac capabilities',missing['status']=='error' and any(r['name']=='ffmpeg' and r['fix'] for r in missing['checks']) and other['cutouts']['support']=='unsupported','missing ffmpeg has fix; Linux cutouts unsupported')
    outside=root.parent/'outside-f.json';outside.write_text('{}')
    (root/'escape.json').symlink_to(outside)
    probes=[('probe',str(outside)),('probe','../outside-f.json'),('probe','escape.json'),('sheet','inside.mp4','--out',str(root.parent/'outside-f.jpg'))]
    refused=[cli(*args) for args in probes]
    edit={'canvas':{'width':96,'height':64,'fps':25},'profile':'neutral','sources':{'main':str(outside)},'shots':[{'source':'main','frames':5}]}
    (root/'nested.json').write_text(json.dumps(edit));refused.append(cli('check','nested.json','--json'))
    otio={'media_reference':{'target_url':outside.as_uri()}};(root/'nested.otio').write_text(json.dumps(otio));refused.append(cli('execute','nested.otio','--out','bad.mp4'))
    # OTIO is JSON despite its suffix: preflight must inspect it before any output.
    ok &= check('F workspace: parent/absolute/symlink/output/nested/OTIO escapes',all(p.returncode!=0 and 'workspace.escape' in p.stdout for p in refused) and not (root/'bad.mp4').exists(),'6 real CLI refusals; no escaped output')
    readonly=cli('sheet','inside.mp4','--out',str(runtime.ROOT/'fonts/refused.jpg'))
    from ..workspace import Policy,Denied
    policy=Policy(root);blocked=0
    for argv in (['ffmpeg','-i','https://example.invalid/input.mp4','out.mp4'],['ffmpeg','-f','concat','-i','manifest.txt','out.mp4'],['ffmpeg','-i','inside.mp4','-vf','movie=/outside.png','out.mp4']):
        try:policy.child(argv)
        except Denied:blocked+=1
    ok &= check('F workspace: package writes and unsafe decoder inputs refused',readonly.returncode!=0 and 'workspace.escape' in readonly.stdout and blocked==3,'readonly package, URL, concat, movie filter')
    font_edit={'canvas':{'width':160,'height':90,'fps':25},'profile':'neutral','shots':[{'frames':5,'background':{'color':'#222222'},'layers':[{'type':'text','text':'OK','font':'inter','fit':.5,'read':False}]}]}
    (root/'font.json').write_text(json.dumps(font_edit));p=cli('render','font.json','--stills','0','--out','font-stills')
    ok &= check('F workspace: bundled font renders normally',p.returncode==0 and (root/'font-stills/frame_00000.jpg').is_file(),p.stderr[-200:])
    (root/'prepared').mkdir();p=cli('bench','prepare','cue-gain','prepared')
    ok &= check('F workspace: generated inputs and edit stay inside',p.returncode==0,p.stdout[-200:])
    job=mcp('studio_job_start',{'command':'render','arguments':{'edit':'prepared/task.edit.json','out':'prepared/export.mp4','draft':True}});job_id=job['job_id']
    deadline=time.monotonic()+45
    while time.monotonic()<deadline:
        state=mcp('studio_job_status',{'job_id':job_id})
        if state['state'] in ('succeeded','failed','interrupted'):break
        time.sleep(.1)
    result=mcp('studio_job_result',{'job_id':job_id})
    valid=all(Path(a['path']).stat().st_size==a['size_bytes'] and hashlib.sha256(Path(a['path']).read_bytes()).hexdigest()==a['sha256'] for a in result.get('artifacts',[]))
    ok &= check('F MCP jobs: detached render, reconnect, real artifact hashes',result['state']=='succeeded' and valid and any(a['kind']=='mp4' for a in result['artifacts']),str(result.get('state'))+'; '+str(len(result.get('artifacts',[])))+' artifacts')
    large=dict(result,payload={'large':'x'*80000});(root/'.studio-jobs'/job_id/'result.json').write_text(json.dumps(large))
    wire=mcp('studio_job_result',{'job_id':job_id})
    ok &= check('F MCP jobs: results are not clipped',len(wire['payload']['large'])==80000,'80000 byte payload returned intact')
    long={'canvas':{'width':384,'height':640,'fps':25},'profile':'neutral','shots':[{'frames':20000,'background':{'color':'#345678'}}]}
    (root/'long.json').write_text(json.dumps(long))
    job=mcp('studio_job_start',{'command':'render','arguments':{'edit':'long.json','out':'long.mp4','draft':True}})
    deadline=time.monotonic()+10;state={}
    while time.monotonic()<deadline:
        state=mcp('studio_job_status',{'job_id':job['job_id']})
        if state.get('child_pid'):break
        time.sleep(.1)
    time.sleep(.5);cancel=mcp('studio_job_cancel',{'job_id':job['job_id']});gone=False
    for _ in range(30):
        try:os.killpg(state['child_pid'],0)
        except ProcessLookupError:gone=True;break
        time.sleep(.1)
    for _ in range(30):
        if cancel['state'] in ('cancelled','failed','interrupted'):break
        time.sleep(.1);cancel=mcp('studio_job_status',{'job_id':job['job_id']})
    ok &= check('F MCP jobs: cancellation kills the child process group',cancel['state']=='cancelled' and gone,str(cancel['state'])+'; group gone='+str(gone))
    denied=cli('gfx','bad.tsx','--out','bad.mov')
    ok &= check('F workspace: external code adapter refused',denied.returncode!=0 and 'workspace.escape' in denied.stdout,'gfx unavailable in confined mode')
    # Default-on MCP independent of STUDIO_WORKSPACE. A top-level outside path
    # is refused in the CLI subprocess even with no explicit workspace flag.
    noenv=dict(env);noenv.pop('STUDIO_WORKSPACE')
    def request(mid, method, **params):
        return {'jsonrpc':'2.0','id':mid,'method':method,'params':params}

    messages = [request(1,'initialize',protocolVersion='2024-11-05',capabilities={},
                        clientInfo={'name':'cutctl-selftest','version':'1'}),
                {'jsonrpc':'2.0','method':'notifications/initialized'},
                request(2,'tools/list')]
    for prefix in ('cutctl_', 'studio_'):
        messages.append(request(len(messages),'tools/call',name=prefix+'check',
                                arguments={'edit':str(outside),'json':True}))
        messages.append(request(len(messages),'tools/call',name=prefix+'operation_schema',arguments={}))
    discovery=[]
    for flags in (['--full'],['--unrestricted','--full']):
        listed=subprocess.run(runtime.command()+['mcp']+flags,cwd=root,env=noenv,
                              input=''.join(json.dumps(m)+'\n' for m in (messages[:3] if '--unrestricted' in flags else messages)),
                              capture_output=True,text=True,check=True)
        replies={row['id']:row['result'] for row in map(json.loads,listed.stdout.splitlines())}
        tools={item['name']:item for item in replies[2]['tools']}
        discovery.append(tuple(name in tools for name in ('cutctl_gfx',)))
        if flags==['--full']:
            canonical = [name for name in tools if name.startswith('cutctl_')]
            listed_old = [name for name in tools if not name.startswith('cutctl_')]
            ok &= check('F MCP: cutctl lists one prefix and still runs the old one',
                        replies[1]['serverInfo']=={'name':'cutctl','version':runtime.VERSION} and canonical and not listed_old
                        and replies[4]==replies[6] and not replies[4]['isError'], '%d tools listed'%len(canonical))
            ok &= check('F MCP: confinement defaults to server cwd',
                        all(r['isError'] and 'workspace.escape' in r['content'][0]['text']
                            for r in (replies[3],replies[5])), 'Both prefixes refuse an outside edit')
    ok &= check('F MCP: external adapter discovery requires an unrestricted server',
                discovery==[(False,),(True,)],str(discovery))
    core=subprocess.run(runtime.command()+['mcp'],cwd=root,env=noenv,input=json.dumps(request(1,'tools/list'))+'\n',
                        capture_output=True,text=True,check=True)
    names=[t['name'] for t in json.loads(core.stdout)['result']['tools']]
    from .. import mcp
    ok &= check('F MCP: the default list is the core editing loop',
                names==[mcp.PRIMARY_PREFIX+n for n in mcp.CORE],'%d core tools'%len(names))
    return ok
