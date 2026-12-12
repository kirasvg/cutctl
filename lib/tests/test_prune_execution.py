"""Execution/recovery against tiny owned archives only."""
from .. import scratch
import json
import os
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from .. import prune, notes, revisions, runtime
from .test_prune import fixture,snapshot


class ExecutionTests(scratch.TestCase):
    def setUp(self):
        self.temp=scratch.TemporaryDirectory(prefix='studio-prune-exec-');self.root=Path(self.temp.name).resolve()
        self.edit,self.rows=fixture(self.root/'project',6)
        self.saved=prune.plan(self.edit,1);self.file=self.root/'plan.json';self.file.write_text(json.dumps(self.saved))
    def tearDown(self):self.temp.cleanup()
    def test_execute_preserves_every_non_candidate_and_marks_history(self):
        before=snapshot(self.edit.parent);result=prune.execute(self.edit,self.file)
        self.assertEqual(result['state'],'complete');self.assertEqual(result['files_processed'],20)
        paths={str(Path(c['path']).relative_to(self.edit.parent)) for c in self.saved['candidates']}
        after=snapshot(self.edit.parent)
        for path,raw in before.items():
            if path in paths:self.assertNotIn(path,after)
            elif path!=str(revisions._state(self.edit).relative_to(self.edit.parent)):self.assertEqual(after[path],raw)
        unavailable=[r for r in notes.revisions(self.edit,True) if not r['media_available']]
        self.assertEqual([r['version'] for r in unavailable],[1,2,3,4]);self.assertTrue(all(r['media_state']=='pruned' for r in unavailable))
        self.assertEqual([r['version'] for r in notes.revisions(self.edit)],[5,6])
        self.assertEqual(prune.execute(self.edit,resume_id=self.saved['plan_id']),result)
        self.assertEqual(notes.agent_view(self.edit)['unavailable_revisions'][0]['media_state'],'pruned')
    def test_faults_after_intent_unlink_and_index_write_resume(self):
        for stage in ('before_unlink','after_unlink','after_index_write'):
            folder=self.root/stage;edit,rows=fixture(folder,6)
            one=Path(rows[0]['file']);two=Path(rows[1]['file']);two.unlink();os.link(one,two)
            saved=prune.plan(edit,1);file=folder/'plan.json';file.write_text(json.dumps(saved))
            fired=[]
            def crash(s,index=None):
                if s==stage and not fired:fired.append(True);raise RuntimeError('simulated interruption')
            with patch.object(prune,'_checkpoint',side_effect=crash):
                with self.assertRaises(RuntimeError):prune.execute(edit,file)
            self.assertTrue(fired)
            result=prune.execute(edit,resume_id=saved['plan_id']);self.assertEqual(result['state'],'complete')
            self.assertEqual(result['files_processed'],20)
            self.assertEqual(result['recovered_missing_intents'],1 if stage=='after_unlink' else 0)
    def test_stale_plan_foreign_feedback_and_changed_candidate_refuse(self):
        notes.paths(self.edit)[0].write_text(json.dumps({'notes':[{'revision':1}]}))
        with self.assertRaises(prune.Refused):prune.execute(self.edit,self.file)
        self.assertTrue(all(Path(c['path']).exists() for c in self.saved['candidates']))
        notes.paths(self.edit)[0].unlink()
        def crash(stage,index=None):
            if stage=='before_unlink':raise RuntimeError('stop')
        with patch.object(prune,'_checkpoint',side_effect=crash):
            with self.assertRaises(RuntimeError):prune.execute(self.edit,self.file)
        first=Path(self.saved['candidates'][0]['path']);first.write_bytes(b'changed')
        with self.assertRaises(prune.Refused):prune.execute(self.edit,resume_id=self.saved['plan_id'])
        self.assertTrue(first.exists())
    def test_render_skips_unavailable_predecessor_and_review_history_exists(self):
        prune.execute(self.edit,self.file)
        data,_=prune.read_metadata(revisions._state(self.edit),[])
        self.assertTrue(all(r.get('media_state')=='pruned' for r in data[:4]))
        from .. import review, render
        state=review.State([str(self.edit)]);key=next(iter(state.edits))
        self.assertEqual(state.revision(key,1)['media_state'],'pruned')
        self.assertEqual(state.summary(key)['revisions'][0]['media_available'],False)
        with patch.object(review.subprocess,'run',side_effect=AssertionError('must not decode unavailable media')):
            with self.assertRaises(KeyError):state.peaks(key,1)
            with self.assertRaises(KeyError):state.filmstrip(key,1,24)
        # Even an existing file explicitly tagged pruned cannot be a predecessor.
        for row in data:row['notes']='fixture'
        data[-1]['media_state']='pruned'
        revisions._state(self.edit).write_text(json.dumps(data))
        def fake_render(E,out,*args,**kwargs):
            Path(out).write_bytes(b'new fixture')
            stems=Path(out).with_name('render_stems');stems.mkdir()
            return {'checks':{},'frames':1,'stems':str(stems)}
        with patch.object(render,'run',side_effect=fake_render),patch.object(revisions.media,'probe',side_effect=AssertionError('pruned predecessor selected')):
            result=revisions.render_edit({},self.edit,str(self.root/'out.mp4'),1,None,False,None)
        self.assertIsNone(result['previous'])

    def test_hardlinks_and_cli_mcp_execution(self):
        one=Path(self.rows[0]['file']);two=Path(self.rows[1]['file']);two.unlink();os.link(one,two)
        alias=self.root/'alias.mp4';os.link(one,alias);raw=alias.read_bytes()
        saved=prune.plan(self.edit,1);self.file.write_text(json.dumps(saved))
        p=subprocess.run(runtime.command()+['prune',str(self.edit),'--execute',str(self.file)],capture_output=True,text=True)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr);self.assertEqual(json.loads(p.stdout)['files_processed'],20)
        self.assertEqual(alias.read_bytes(),raw);self.assertEqual(alias.stat().st_nlink,1)
        request={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_prune_execute','arguments':{'edit':str(self.edit),'resume_id':saved['plan_id']}}}
        p=subprocess.run(runtime.command()+['mcp','--workspace',str(self.root)],input=json.dumps(request)+'\n',capture_output=True,text=True)
        result=json.loads(p.stdout)['result'];self.assertFalse(result['isError'],result)
        self.assertEqual(json.loads(result['content'][0]['text'])['state'],'complete')



def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(ExecutionTests).run(result)
    return check('N1c prune execution: intent recovery, retained data and unavailable history',result.wasSuccessful(),'; '.join(t for _,t in result.failures+result.errors) or '%d tiny execution tests passed'%result.testsRun)
