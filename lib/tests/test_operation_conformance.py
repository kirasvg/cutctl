"""J1 conformance: literal fixture postconditions plus independent failure controls."""
import concurrent.futures
import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import random
import select
import subprocess
import sys
import time
import unittest
from unittest.mock import patch
from PIL import Image
from .. import scratch, ops, notes, diagnostics as D, runtime

FIXTURE=runtime.ROOT/'protocol/fixtures/j1-visual.json'


def fixture():return json.loads(FIXTURE.read_text())
def put(document,changes):
    result=copy.deepcopy(document)
    for pointer,value in changes.items():
        keys=pointer.strip('/').split('/');node=result
        for key in keys[:-1]:node=node[int(key)] if isinstance(node,list) else node[key]
        if isinstance(node,list):node[int(keys[-1])]=copy.deepcopy(value)
        else:node[keys[-1]]=copy.deepcopy(value)
    return result

def tree(root):return {str(p.relative_to(root)):p.read_bytes() for p in root.rglob('*') if p.is_file()}
def batch(path,items):return {'schema':'oep.ops/0.2','base_revision':'sha256:'+hashlib.sha256(path.read_bytes()).hexdigest(),'ops':items}


class ConformanceTests(scratch.TestCase):
    fixture_results=[]
    def setUp(self):
        self.temp=scratch.TemporaryDirectory(prefix='studio-j4a-');self.root=Path(self.temp.name).resolve();self.path=self.root/'edit.json'
        self.path.write_text(json.dumps(fixture()['document'],indent=3)+'  \n');self.raw=self.path.read_bytes()
    def tearDown(self):self.temp.cleanup()
    def edit_batch(self,text='CHANGED'):
        return batch(self.path,[{'op':'set','target':'title','field':'text','value':text}])
    def test_literal_fixtures_dry_run_commit_and_exact_undo(self):
        type(self).fixture_results=[]
        for case in fixture()['cases']:
            for dry in (True,False):
                with self.subTest(case=case['id'],dry_run=dry):
                    with scratch.Scope() as scope:
                        directory=scratch.TemporaryDirectory(prefix='studio-j4a-case-');root=Path(directory.name);path=root/'edit.json'
                        original=put(fixture()['document'],case.get('base_patch',{}));path.write_text(json.dumps(original,indent=3)+' \n')
                        raw=path.read_bytes()
                        store,_=notes.paths(path)
                        if 'feedback' in case:store.write_text(json.dumps(case['feedback']))
                        if not dry:
                            # Existing coordination files: commit refusals may create these only.
                            Path(str(path)+'.lock').touch();Path(str(store)+'.lock').touch()
                        before=tree(root);request=batch(path,case['ops'])
                        if case['expected'] is None:
                            with self.assertRaises(ValueError):ops.apply(path,request,dry)
                            self.assertEqual(tree(root),before)
                        else:
                            expected=put(original,case['expected']);result=ops.apply(path,request,dry)
                            self.assertEqual(result['document_preview'],expected)
                            self.assertEqual(result['temporal_effect'],{'duration_changed':False,'source_maps_changed':False,'audio_changed':False})
                            if dry:self.assertEqual(tree(root),before)
                            else:
                                self.assertEqual(json.loads(path.read_bytes()),expected)
                                self.assertEqual(result['document']['revision'],'sha256:'+hashlib.sha256(path.read_bytes()).hexdigest())
                                ops.undo(path,D.digest(path.read_bytes()));self.assertEqual(path.read_bytes(),raw)
                        type(self).fixture_results.append({'id':case['id'],'dry_run':dry,'status':'passed'})
                        scope.mark(True)
    def test_atomic_crash_recovery_before_after_and_commit(self):
        for boundary in ('before_replace','after_replace','commit'):
            with self.subTest(boundary=boundary):
                path=self.root/(boundary+'.json');path.write_bytes(self.raw)
                request=batch(path,[{'op':'set','target':'title','field':'text','value':'AFTER'}])
                atomic=ops._atomic;append=ops._append
                def replacing(*args,**kw):
                    if boundary=='before_replace':raise OSError('injected before replace')
                    atomic(*args,**kw)
                    if boundary=='after_replace':raise OSError('injected after replace')
                def writing(p,row):
                    if boundary=='commit' and row.get('event')=='commit':raise OSError('injected commit')
                    append(p,row)
                with patch.object(ops,'_atomic',side_effect=replacing),patch.object(ops,'_append',side_effect=writing):
                    with self.assertRaises(OSError):ops.apply(path,request)
                expected=copy.deepcopy(fixture()['document']);expected['shots'][0]['layers'][0]['text']='AFTER'
                self.assertEqual(json.loads(path.read_bytes()),json.loads(self.raw) if boundary=='before_replace' else expected)
                with self.assertRaisesRegex(ValueError,'Interrupted'):ops.apply(path,batch(path,request['ops']),True)
                ops.recover(path)
                self.assertEqual(ops._rows(path)[-1]['event'],'abort' if boundary=='before_replace' else 'commit')
                if boundary!='before_replace':ops.undo(path,D.digest(path.read_bytes()))
                self.assertEqual(path.read_bytes(),self.raw)
    def test_real_concurrent_cli_writers_and_stale_refusal(self):
        request=self.root/'batch.json';request.write_text(json.dumps(self.edit_batch()))
        def writer(_):return subprocess.run(runtime.command()+['apply',str(self.path),str(request)],capture_output=True,text=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(writer,range(2)))
        self.assertEqual(sorted(p.returncode for p in results),[0,1],[(p.stdout,p.stderr) for p in results])
        self.assertEqual(json.loads(self.path.read_bytes())['shots'][0]['layers'][0]['text'],'CHANGED')
        self.assertEqual(sum(r.get('event')=='commit' for r in ops._rows(self.path)),1)
        before=tree(self.root)
        with self.assertRaisesRegex(ValueError,'base_revision'):ops.apply(self.path,json.loads(request.read_text()),True)
        self.assertEqual(before,tree(self.root))
    def test_foreign_head_and_corrupt_snapshot_refuse(self):
        ops.apply(self.path,self.edit_batch());self.path.write_bytes(self.path.read_bytes()+b' ');foreign=self.path.read_bytes()
        with self.assertRaises(ValueError):ops.undo(self.path,D.digest(foreign),True)
        self.assertEqual(self.path.read_bytes(),foreign)
        # Unknown head after a prepared publication is retained until explicit abandon.
        path=self.root/'pending.json';path.write_bytes(self.raw)
        with patch.object(ops,'_atomic',side_effect=OSError('stop before replace')):
            with self.assertRaises(OSError):ops.apply(path,batch(path,[{'op':'set','target':'title','field':'text','value':'NEXT'}]))
        path.write_bytes(self.raw+b' \n');external=path.read_bytes()
        with self.assertRaises(ValueError):ops.recover(path)
        self.assertEqual(path.read_bytes(),external);ops.recover(path,abandon=True);self.assertEqual(path.read_bytes(),external)
        # Undo never trusts a substituted snapshot merely because its name matches.
        clean=self.root/'snapshot.json';clean.write_bytes(self.raw)
        ops.apply(clean,batch(clean,[{'op':'set','target':'title','field':'text','value':'NEW'}]))
        snapshot=Path(str(clean)+'.history')/(hashlib.sha256(self.raw).hexdigest()+'.json');snapshot.write_bytes(b'corrupt')
        before=clean.read_bytes()
        with self.assertRaisesRegex(ValueError,'digest'):ops.undo(clean,D.digest(before))
        self.assertEqual(clean.read_bytes(),before)
    def test_feedback_writer_serializes_before_creative_publication(self):
        store,_=notes.paths(self.path);lock=Path(str(store)+'.lock')
        code="import fcntl,json,sys;from pathlib import Path;f=open(sys.argv[1],'a');fcntl.flock(f,fcntl.LOCK_EX);print('ready',flush=True);sys.stdin.readline();Path(sys.argv[2]).write_text(json.dumps({'notes':[{'status':'open','intent':'keep'}]}));fcntl.flock(f,fcntl.LOCK_UN)"
        holder=subprocess.Popen([sys.executable,'-c',code,str(lock),str(store)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        self.assertTrue(select.select([holder.stdout],[],[],5)[0]);self.assertEqual(holder.stdout.readline().strip(),'ready')
        request=self.root/'request.json';request.write_text(json.dumps(self.edit_batch()))
        child=subprocess.Popen(runtime.command()+['apply',str(self.path),str(request)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        # Observe that the CLI owns the document lock while the feedback writer
        # still owns its lock. A startup-delay-only check could falsely pass.
        blocked=False;deadline=time.monotonic()+5
        with Path(str(self.path)+'.lock').open('a') as observer:
            while time.monotonic()<deadline and child.poll() is None:
                try:fcntl.flock(observer,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:blocked=True;break
                else:fcntl.flock(observer,fcntl.LOCK_UN)
                time.sleep(.01)
        self.assertTrue(blocked,'CLI never observed holding the document lock')
        self.assertEqual(self.path.read_bytes(),self.raw)
        self.assertFalse(select.select([child.stdout],[],[],.05)[0])
        holder.communicate('release\n',timeout=5);out,err=child.communicate(timeout=10)
        self.assertEqual(child.returncode,1,out+err);self.assertIn('feedback.keep',out);self.assertEqual(self.path.read_bytes(),self.raw)
        self.assertFalse(Path(str(self.path)+'.history.jsonl').exists())
    def test_seeded_sequences_have_independent_postconditions(self):
        rng=random.Random(27)
        for n in range(10):
            expected=copy.deepcopy(fixture()['document']);items=[]
            for _ in range(4):
                if rng.randrange(2):
                    value='WORD_'+str(rng.randrange(10000));items.append({'op':'set','target':'title','field':'text','value':value});expected['shots'][0]['layers'][0 if expected['shots'][0]['layers'][0]['id']=='title' else 1]['text']=value
                else:
                    ids=[e['id'] for e in expected['shots'][0]['layers']];target=rng.choice(ids);other=next(i for i in ids if i!=target);before=rng.choice([other,None])
                    items.append({'op':'move','target':target,'before':before})
                    rows=expected['shots'][0]['layers'];moving=next(e for e in rows if e['id']==target);remaining=[e for e in rows if e['id']!=target]
                    expected['shots'][0]['layers']=(remaining+[moving]) if before is None else ([moving]+remaining)
            ops.apply(self.path,batch(self.path,items));self.assertEqual(json.loads(self.path.read_bytes()),expected)
            ops.undo(self.path,D.digest(self.path.read_bytes()));self.assertEqual(self.path.read_bytes(),self.raw)
    def test_real_cli_pixel_postcondition_and_mcp_refusals_complete_results(self):
        # One independently predictable green plate on black, no text/font ambiguity.
        doc={'canvas':{'width':96,'height':64,'fps':25},'profile':'neutral','shots':[{'id':'shot','name':'plate','frames':25,'background':{'color':'#000000'},'layers':[{'id':'rect','type':'rect','size':[.5,.5],'color':'#ff0000'}]}]}
        self.path.write_text(json.dumps(doc));request=self.root/'request.json';request.write_text(json.dumps(batch(self.path,[{'op':'set','target':'rect','field':'color','value':'#00ff00'}])))
        for args in (['apply',str(self.path),str(request)],['render',str(self.path),'--stills','0','--out',str(self.root/'stills')]):
            process=subprocess.run(runtime.command()+args,capture_output=True,text=True);self.assertEqual(process.returncode,0,process.stdout+process.stderr)
        with Image.open(self.root/'stills/frame_00000.jpg') as image:
            self.assertEqual(image.size,(96,64));center=image.getpixel((48,32));outside=image.getpixel((2,2))
            self.assertTrue(max(abs(center[i]-[0,255,0][i]) for i in range(3))<=3,center);self.assertLessEqual(max(outside),3)
        # Add long inert shot note to force complete file-MCP preview over 60 KB.
        doc['shots'][0]['note']='evidence '*10000;self.path.write_text(json.dumps(doc))
        request.write_text(json.dumps(batch(self.path,[{'op':'set','target':'rect','field':'color','value':'#00ff00'}])))
        before=tree(self.root)
        calls=[{'name':'studio_apply','arguments':{'edit':str(self.path),'operations':str(request),'dry_run':True}},
               {'name':'studio_apply_batch','arguments':{'edit':str(self.path),'batch':dict(batch(self.path,[{'op':'remove','target':'rect'}]),schema='oep.ops/future'),'dry_run':True}},
               {'name':'studio_apply_batch','arguments':{'edit':str(runtime.ROOT/'examples/demo.edit.json'),'batch':batch(self.path,[{'op':'remove','target':'rect'}]),'dry_run':True}}]
        messages=[{'jsonrpc':'2.0','id':i+1,'method':'tools/call','params':p} for i,p in enumerate(calls)]
        result=subprocess.run(runtime.command()+['mcp','--workspace',str(self.root)],input='\n'.join(map(json.dumps,messages))+'\n',capture_output=True,text=True)
        replies=[json.loads(line) for line in result.stdout.splitlines()];self.assertEqual(len(replies),3,result.stderr)
        first=replies[0]['result'];self.assertFalse(first['isError'],first);text=first['content'][0]['text'];self.assertGreater(len(text),60000);self.assertEqual(json.loads(text)['status'],'ok')
        for refused in replies[1:]:self.assertTrue('error' in refused or refused['result']['isError'],refused)
        self.assertEqual(tree(self.root),before)


def report():
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(ConformanceTests);result=unittest.TestResult();suite.run(result)
    return {'schema':'studio.j1.conformance/1','fixture_sha256':hashlib.sha256(FIXTURE.read_bytes()).hexdigest(),
            'tests_run':result.testsRun,'passed':result.wasSuccessful(),'fixture_cases':ConformanceTests.fixture_results,
            'failures':[{'test':str(t),'detail':detail} for t,detail in result.failures+result.errors],
            'unverified':['Host-only Vision/browser integration','Cross-engine v0.2 interoperability','Creative/person acceptance']}


def run(tmp,check):
    result=report()
    return check('J4a conformance: fixtures, no-write, concurrent/protected atomicity, recovery and pixels',result['passed'],json.dumps(result))
