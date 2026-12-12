"""O1 review-route tests with real media, without requiring sandbox socket bind."""
import concurrent.futures
import copy
import io
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
import unittest
from .. import scratch, review, verdicts, notes, revisions, project, diagnostics as D, ops, prune, runtime


class VerdictTests(scratch.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._scratch_failed=False;cls.temp=scratch.TemporaryDirectory(owner=cls,prefix='studio-verdict-media-');cls.shared=Path(cls.temp.name).resolve()
        cls.movie=cls.shared/'sample.mp4'
        subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','color=c=blue:s=96x64:r=25:d=0.8','-c:v','libx264','-pix_fmt','yuv420p',str(cls.movie)],check=True)
    @classmethod
    def tearDownClass(cls):cls.temp.cleanup()
    def setUp(self):
        self.temp=scratch.TemporaryDirectory(prefix='studio-verdict-test-',dir=self.shared);self.root=Path(self.temp.name);self.edit=self.root/'edit.json'
        self.edit.write_text(json.dumps({'canvas':{'width':96,'height':64,'fps':25},'profile':'neutral','shots':[{'id':'shot_a','name':'A','frames':10,'background':{'color':'#000000'}},{'id':'shot_b','name':'B','frames':10,'background':{'color':'#0000ff'}}]}))
        self.publish(1);self.state=review.State([str(self.edit)]);self.key=next(iter(self.state.edits))
    def tearDown(self):self.temp.cleanup()
    def publish(self,version):
        directory=runtime.revision_dir(self.edit)/('%04d'%version);directory.mkdir(parents=True)
        file=directory/'render.mp4';file.write_bytes(self.movie.read_bytes())
        Path(str(file)+'.studio.json').write_text(json.dumps({'shots':[{'id':'shot_a','name':'A','start':0,'frames':10},{'id':'shot_b','name':'B','start':10,'frames':10}]}))
        index=revisions._state(self.edit);rows=json.loads(index.read_text()) if index.exists() else []
        rows.append({'version':version,'file':str(file),'draft':False,'status':'complete','edit_digest':project.digest(self.edit)})
        index.write_text(json.dumps(rows));return file
    def payload(self,**kw):
        return dict(binding=self.state.review_verdicts(self.key)['binding'],decision='accept',scope='picture',shot_id=None,reason='Reviewed picture',**kw)
    def route(self,payload,header=True):
        handler=object.__new__(review.Handler);handler.server=SimpleNamespace(state=self.state);handler.path='/api/verdicts'
        raw=json.dumps(dict(edit=self.key,**payload)).encode();handler.rfile=io.BytesIO(raw)
        handler.headers={'Host':'127.0.0.1','Content-Type':'application/json','Content-Length':str(len(raw))}
        if header:handler.headers['X-Studio']='1'
        answer=[];handler._send=lambda code,body,*a,**k:answer.append((code,body))
        handler.do_POST();return answer[0]
    def test_route_append_reload_scope_and_schema(self):
        import jsonschema
        body=self.payload();body['shot_id']='shot_b';code,row=self.route(body)
        self.assertEqual(code,200,row);self.assertEqual(row['target']['frames'],[10,20]);self.assertEqual(row['target']['rate'],{'num':25,'den':1})
        self.assertEqual(row['actor'],'person');self.assertEqual(row['provenance']['session'],self.state.review_session);self.assertFalse(row['overrides_floor'])
        jsonschema.validate(row,json.loads((runtime.ROOT/'schemas'/'verdict.schema.json').read_text()))
        fresh=review.State([str(self.edit)]).review_verdicts(self.key);self.assertEqual(fresh['verdicts'][0]['state'],'current')
        second=dict(body,binding=self.state.review_verdicts(self.key)['binding'],decision='fix',reason='Changed judgment');self.assertEqual(self.route(second)[0],200)
        rows=self.state.review_verdicts(self.key)['verdicts'];self.assertEqual([r['state'] for r in rows],['superseded','current'])
        self.assertEqual({k:v for k,v in rows[0].items() if k!='state'},row)
        index=revisions._state(self.edit);metadata=json.loads(index.read_text());metadata[0]['critic_verdict']='FAIL';index.write_text(json.dumps(metadata))
        sound=dict(self.payload(),scope='sound',decision='fix');self.assertEqual(self.route(sound)[0],200)
        scoped=self.state.review_verdicts(self.key)['verdicts'];self.assertEqual([r['state'] for r in scoped],['superseded','current','current'])
        self.assertEqual(self.state.summary(self.key)['revisions'][0]['verdict'],'FAIL')
        self.assertEqual(D.check_document(self.edit)['acceptance'][0]['level'],'measured')
        agent=notes.agent_view(self.edit);jsonschema.validate(agent,json.loads((runtime.ROOT/'schemas'/'notes.schema.json').read_text()))
        self.assertEqual(agent['human_verdicts'][-1]['decision'],'fix')
    def test_stale_head_media_sidecar_and_new_revision_no_carry(self):
        original=self.edit.read_bytes();body=self.payload();self.edit.write_bytes(original+b' ')
        self.assertEqual(self.route(body)[0],400);self.assertFalse(notes.paths(self.edit)[0].exists())
        self.edit.write_bytes(original);self.assertEqual(self.route(body)[0],200)
        self.publish(2)
        self.assertEqual(self.route(body)[0],400)
        self.assertEqual(self.state.review_verdicts(self.key)['verdicts'][0]['state'],'stale')
        latest=self.payload();movie=Path(self.state.revision(self.key,2)['file']);movie.write_bytes(movie.read_bytes()+b'changed')
        self.assertEqual(self.route(latest)[0],400)
        latest=self.payload();side=Path(str(movie)+'.studio.json');side.write_bytes(side.read_bytes()+b' ')
        self.assertEqual(self.route(latest)[0],400)
    def test_fresh_historical_binding_refuses_without_recording(self):
        original=self.edit.read_bytes();self.edit.write_bytes(original+b' ')
        state=self.state.review_verdicts(self.key);self.assertTrue(state['historical'])
        code,data=self.route(dict(self.payload(),binding=state['binding']))
        self.assertEqual(code,400);self.assertIn('Historical',data['error']);self.assertFalse(notes.paths(self.edit)[0].exists())
        self.edit.write_bytes(original);self.publish(2)
        state=self.state.review_verdicts(self.key,1);self.assertTrue(state['historical'])
        self.assertEqual(self.route(dict(self.payload(),binding=state['binding']))[0],400)
        self.assertFalse(notes.paths(self.edit)[0].exists())
        self.assertEqual(self.route(self.payload())[0],200)
    def test_actor_scope_and_header_are_not_caller_authority(self):
        body=self.payload()
        self.assertEqual(self.route(dict(body,actor='person'))[0],400)
        self.assertEqual(self.route(dict(body,scope='everything'))[0],400)
        self.assertEqual(self.route(dict(body,shot_id='A'))[0],400)
        self.assertEqual(self.route(body,header=False)[0],403)
        self.assertFalse(notes.paths(self.edit)[0].exists())
        from .. import mcp
        self.assertEqual({name for name in mcp.TOOLS if 'verdict' in name}, {'studio_verdict_evidence'})
        bad=subprocess.run(runtime.command()+['notes',str(self.edit),'--verdict','accept'],capture_output=True,text=True)
        self.assertNotEqual(bad.returncode,0);self.assertFalse(notes.paths(self.edit)[0].exists())
        self.assertEqual(self.route(body)[0],200)
        store=notes.paths(self.edit)[0]
        original=store.read_bytes()
        command=runtime.command()+['mcp','--workspace',str(self.root)]
        args={'notes':[str(store)]}
        for extra, expected_error in (({},False),({'decision':'fix'},True)):
            request={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{
                'name':'studio_verdict_evidence','arguments':dict(args,**extra)}}
            wire=subprocess.run(command,input=json.dumps(request)+'\n',capture_output=True,text=True,check=True)
            self.assertEqual(json.loads(wire.stdout)['result']['isError'],expected_error)
            self.assertEqual(store.read_bytes(),original)
    def test_concurrent_note_and_verdict_preserve_both_and_retention(self):
        body=self.payload()
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            verdict=pool.submit(self.route,body)
            note=pool.submit(notes.add,self.edit,'Make this darker',1,3,version=1)
            self.assertEqual(verdict.result()[0],200);note.result()
        data=json.loads(notes.paths(self.edit)[0].read_text());self.assertEqual(len(data['notes']),1);self.assertEqual(len(data['verdicts']),1)
        for version in (2,3,4):
            document=json.loads(self.edit.read_text());document['title']='Revision '+str(version);self.edit.write_text(json.dumps(document));self.publish(version)
        retained=prune.plan(self.edit,0)['retained'];self.assertIn(1,[r['version'] for r in retained])
        self.assertIn('verdicts',next(r for r in retained if r['version']==1)['reasons'])
        self.assertEqual({c['version'] for c in prune.plan(self.edit,0)['candidates']},{2,3})
    def test_mcp_agent_history_is_complete_over_60kb(self):
        for _ in range(21):
            body=self.payload();body['reason']='Context '*490
            self.assertEqual(self.route(body)[0],200)
        request={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_notes','arguments':{'edit':str(self.edit),'agent_json':True}}}
        wire=subprocess.run(runtime.command()+['mcp','--workspace',str(self.root)],input=json.dumps(request)+'\n',capture_output=True,text=True)
        result=json.loads(wire.stdout)['result'];self.assertFalse(result['isError'],result)
        text=result['content'][0]['text'];self.assertGreater(len(text),60000)
        data=json.loads(text);self.assertEqual(len(data['human_verdicts']),21)
        self.assertEqual(data['human_verdicts'][-1]['state'],'current')
    def test_edit_undo_and_split_anchor_refusal(self):
        original=self.edit.read_bytes();self.assertEqual(self.route(self.payload())[0],200)
        ops.apply(self.edit,{'schema':'oep.ops/0.2','base_revision':D.digest(original),'ops':[{'op':'insert','parent':'shot_a','collection':'fx','before':None,'operation_id':'grade_change','entity':{'type':'grade','saturation':.5}}]})
        self.assertEqual(self.state.review_verdicts(self.key)['verdicts'][0]['state'],'stale')
        # Exact undo refers again to the same unchanged render, never a new revision.
        ops.undo(self.edit,D.digest(self.edit.read_bytes()));self.assertEqual(self.state.review_verdicts(self.key)['verdicts'][0]['state'],'current')
        from .. import editorial
        with self.assertRaisesRegex(ValueError,'feedback'):
            editorial.model(json.loads(original),self.edit,json.loads(notes.paths(self.edit)[0].read_text()))
        self.assertEqual(self.edit.read_bytes(),original)
        index=revisions._state(self.edit);rows=json.loads(index.read_text());rows[0]['media_state']='pruned';index.write_text(json.dumps(rows))
        self.assertIsNone(self.state.review_verdicts(self.key)['binding'])
        self.assertNotEqual(self.state.review_verdicts(self.key)['verdicts'][0]['state'],'current')


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(VerdictTests).run(result)
    return check('O1 scoped person verdicts: review-only provenance, stale bindings, concurrent notes and retention',result.wasSuccessful(),'; '.join(t for _,t in result.failures+result.errors) or '%d review-route tests passed'%result.testsRun)
