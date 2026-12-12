"""Tiny owned archive fixtures; never copy/prune real projects."""
from .. import scratch
import hashlib
import json
import os
from pathlib import Path
import subprocess
import select
import sys
import tempfile
import unittest
from unittest.mock import patch

from .. import notes, prune, revisions, runtime


def fixture(root,n=10):
    root.mkdir(parents=True,exist_ok=True);edit=root/'tiny.edit.json';edit.write_text('{}')
    archive=runtime.revision_dir(edit);archive.mkdir();rows=[]
    for version in range(1,n+1):
        folder=archive/('%04d'%version);folder.mkdir();video=folder/'render.mp4';video.write_bytes(b'tiny media '+str(version).encode())
        stems=folder/'render_stems';stems.mkdir()
        for name in prune.STEMS:(stems/name).write_bytes(b'wave fixture')
        (folder/'render.mp4.studio.json').write_text('{}');(folder/'still.jpg').write_bytes(b'keep still')
        (folder/'other.mp4').write_bytes(b'not allowlisted');(stems/'other.wav').write_bytes(b'not allowlisted')
        rows.append({'version':version,'draft':bool(version%2),'status':'complete','file':str(video),'requested':str(root/'requested.mp4'),'edit_digest':'a'*64})
    revisions._state(edit).write_text(json.dumps(rows))
    return edit,rows


def snapshot(root):
    return {str(p.relative_to(root)):p.read_bytes() for p in root.rglob('*') if p.is_file() and not p.name.endswith('.lock')}


class PruneTests(scratch.TestCase):
    def setUp(self):
        self.temp=scratch.TemporaryDirectory(prefix='studio-prune-test-');self.root=Path(self.temp.name).resolve()
        self.edit,self.rows=fixture(self.root/'project')
    def tearDown(self):self.temp.cleanup()
    def feedback(self,data):notes.paths(self.edit)[0].write_text(json.dumps(data))
    def index(self):revisions._state(self.edit).write_text(json.dumps(self.rows))
    def test_actual_generated_note_store_is_retained(self):
        from .. import bench
        folder=self.root/'actual-note'
        bench.prepare('answer-note',folder)
        edit=folder/'task.edit.json';before=snapshot(folder)
        plan=prune.plan(edit,0)
        self.assertEqual(plan['candidates'],[])
        self.assertIn('notes',plan['retained'][0]['reasons'])
        self.assertEqual(before,snapshot(folder))

    def test_retention_all_references_pins_and_unchanged_data(self):
        self.rows[0]['pinned']=True;self.index()
        self.feedback({'notes':[{'revision':2,'status':'resolved'},{'revision':3,'intent':'keep'},{'revision':4,'thread':[{'revision':5}]}],
                       'verdicts':[{'revision':6,'actor':'person','verdict':'reject'}]})
        before=snapshot(self.edit.parent);plan=prune.plan(self.edit,keep_last=0)
        self.assertEqual({r['version'] for r in plan['retained']},{1,2,3,4,5,6,9,10})
        self.assertEqual({c['version'] for c in plan['candidates']},{7,8})
        self.assertEqual(len(plan['candidates']),10)
        self.assertTrue(all(Path(c['path']).name in ('render.mp4',)+prune.STEMS for c in plan['candidates']))
        self.assertTrue(plan['execution_supported']);self.assertTrue(plan['dry_run'])
        import jsonschema
        jsonschema.validate(plan,json.loads((runtime.ROOT/'schemas'/'prune.schema.json').read_text()))
        self.assertEqual(before,snapshot(self.edit.parent));self.assertEqual(plan['plan_id'],prune.plan(self.edit,0)['plan_id'])
        self.assertEqual({r['version'] for r in prune.plan(self.edit,3)['retained']},{1,2,3,4,5,6,8,9,10})
    def test_missing_latest_and_incomplete_rows_remain_safe(self):
        Path(self.rows[-1]['file']).unlink()
        self.rows[-2]['status']='failed';self.rows[0]['status']='rendering';self.index()
        plan=prune.plan(self.edit,1);kept={r['version'] for r in plan['retained']}
        self.assertTrue({1,7,8,10}<=kept)
        self.assertFalse(any(c['version'] in kept for c in plan['candidates']))
    def test_symlinks_noncanonical_paths_and_malformed_metadata_refuse(self):
        path=Path(self.rows[0]['file']);saved=path.read_bytes();path.unlink();path.symlink_to(self.edit)
        with self.assertRaises(prune.Refused):prune.plan(self.edit,0)
        path.unlink();path.write_bytes(saved)
        self.rows[0]['file']=str(self.root/'outside.mp4');self.index()
        with self.assertRaises(prune.Refused):prune.plan(self.edit)
        self.rows[0]['file']=str(path);self.index()
        stems=path.parent/'render_stems';target=self.root/'stems';stems.rename(target);stems.symlink_to(target,target_is_directory=True)
        with self.assertRaises(prune.Refused):prune.plan(self.edit,0)
        stems.unlink();target.rename(stems)
        self.feedback({'notes':[{'revision':999}]})
        with self.assertRaises(prune.Refused):prune.plan(self.edit)
        self.feedback({'notes':[{'revision':{'unknown':'encoding'}}]})
        with self.assertRaises(prune.Refused):prune.plan(self.edit)
        notes.paths(self.edit)[0].write_text('{broken')
        with self.assertRaises(prune.Refused):prune.plan(self.edit)
        notes.paths(self.edit)[0].unlink();revisions._state(self.edit).write_text('[]'*100)
        with self.assertRaises(prune.Refused):prune.plan(self.edit)
    def test_hardlinks_outside_plan_and_clone_limit_are_explicit(self):
        one=Path(self.rows[0]['file']);two=Path(self.rows[1]['file']);two.unlink();os.link(one,two)
        alias=self.root/'requested.mp4';os.link(one,alias)
        before=snapshot(self.edit.parent);plan=prune.plan(self.edit,0)
        self.assertEqual(plan['totals']['inodes_with_remaining_links'],1)
        self.assertGreater(plan['totals']['logical_bytes'],plan['totals']['unique_file_bytes'])
        self.assertTrue(any('APFS' in s for s in plan['unverified']))
        self.assertEqual(before,snapshot(self.edit.parent));self.assertTrue(alias.exists())
        selected=[c for c in plan['candidates'] if c['inode']==one.stat().st_ino]
        self.assertEqual(len(selected),2);self.assertTrue(all(c['link_count']==3 for c in selected))
        self.assertEqual(plan['totals']['fully_unlinked_block_upper_bound_bytes'],plan['totals']['allocated_bytes']-one.stat().st_blocks*512)
        alias.unlink();unlinked=prune.plan(self.edit,0)
        self.assertEqual(unlinked['totals']['fully_unlinked_block_upper_bound_bytes'],unlinked['totals']['allocated_bytes'])
    def test_lifetime_lock_process_contention_and_release(self):
        code='from lib import revisions;import sys,time\nwith revisions.lifetime(sys.argv[1]):\n print("locked",flush=True);sys.stdin.readline()\n'
        child=subprocess.Popen([sys.executable,'-c',code,str(self.edit)],cwd=runtime.ROOT,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(),'locked')
            with self.assertRaises(prune.Refused) as caught:prune.plan(self.edit)
            self.assertEqual(caught.exception.code,'prune.busy')
        finally:
            child.communicate(input='done\n',timeout=5)
        self.assertTrue(prune.plan(self.edit)['dry_run'])
        child=None
        try:
            with revisions.lifetime(self.edit,exclusive=True):
                child=subprocess.Popen([sys.executable,'-c',code,str(self.edit)],cwd=runtime.ROOT,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
                self.assertFalse(select.select([child.stdout],[],[],.15)[0],'shared render lock should wait for planner')
            self.assertEqual(child.stdout.readline().strip(),'locked')
        finally:
            if child:child.communicate(input='done\n',timeout=5)
        # The render entry holds its shared lifetime lock around the complete body.
        def body(*args,**kwargs):
            with self.assertRaises(prune.Refused):prune.plan(self.edit)
            raise ValueError('fixture render failure')
        with patch.object(revisions,'_render_edit',side_effect=body):
            with self.assertRaises(ValueError):revisions.render_edit({},str(self.edit),'unused',1,None,True,None)
        self.assertTrue(prune.plan(self.edit)['dry_run'])
        with revisions.file_lock(revisions._state(self.edit).with_suffix('.lock')):
            with self.assertRaises(prune.Refused):prune.plan(self.edit)
        with revisions.file_lock(Path(str(notes.paths(self.edit)[0])+'.lock')):
            with self.assertRaises(prune.Refused):prune.plan(self.edit)
    def test_complete_large_mcp_plan_and_metadata_bounds(self):
        edit,rows=fixture(self.root/'larger',35)
        request={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_prune','arguments':{'edit':str(edit),'dry_run':True,'keep_last':0}}}
        p=subprocess.run(runtime.command()+['mcp','--workspace',str(edit.parent)],input=json.dumps(request)+'\n',capture_output=True,text=True)
        result=json.loads(p.stdout)['result'];self.assertFalse(result['isError'],result)
        text=result['content'][0]['text'];self.assertGreater(len(text),60000)
        self.assertEqual(len(json.loads(text)['candidates']),165)
        with revisions._state(self.edit).open('wb') as f:f.truncate(prune.MAX_METADATA+1)
        with self.assertRaises(prune.Refused):prune.plan(self.edit)
        with self.assertRaises(prune.Refused):prune.plan(self.edit.parent/'absent.json')
        self.assertFalse((self.edit.parent/'.absent.json.revisions.lifetime.lock').exists())
        self.index();lock=revisions._state(self.edit).with_suffix('.lifetime.lock')
        lock.unlink(missing_ok=True);lock.symlink_to(self.edit)
        with self.assertRaises(prune.Refused):prune.plan(self.edit)
        lock.unlink();os.link(self.edit,lock)
        with self.assertRaises(prune.Refused):prune.plan(self.edit)

    def test_cli_mcp_workspace_and_no_execution(self):
        args=runtime.command()+['prune',str(self.edit),'--dry-run','--keep-last','0']
        p=subprocess.run(args,capture_output=True,text=True);self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        plan=json.loads(p.stdout);self.assertEqual(plan['schema'],'studio.prune.plan/1')
        before=snapshot(self.edit.parent)
        p=subprocess.run(runtime.command()+['prune',str(self.edit)],capture_output=True,text=True)
        self.assertNotEqual(p.returncode,0);self.assertEqual(before,snapshot(self.edit.parent))
        request={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_prune','arguments':{'edit':str(self.edit),'dry_run':True,'keep_last':0}}}
        p=subprocess.run(runtime.command()+['mcp','--workspace',str(self.edit.parent)],input=json.dumps(request)+'\n',capture_output=True,text=True)
        response=json.loads(p.stdout)['result'];self.assertFalse(response['isError'],response)
        self.assertEqual(json.loads(response['content'][0]['text'])['schema'],'studio.prune.plan/1')
        from .. import mcp
        with self.assertRaises(ValueError):mcp._args('studio_prune',{'edit':str(self.edit),'dry_run':False})
        argv=mcp._args('studio_prune',{'edit':'--help','dry_run':True})
        p=subprocess.run(runtime.command()+argv,capture_output=True,text=True)
        self.assertEqual(p.returncode,1);self.assertEqual(json.loads(p.stdout)['status'],'error')
        with self.assertRaises(ValueError):mcp._args('studio_prune',{'edit':7,'dry_run':True})
        from .. import workspace
        clean,root=workspace.options(['prune','--dry-run','--','--workspace=/not-this-project'])
        self.assertEqual(clean,['prune','--dry-run','--','--workspace=/not-this-project'])
        self.assertEqual(root,os.environ.get('STUDIO_WORKSPACE'))
        policy=workspace.Policy(self.edit.parent)
        for flags in (['--workspace=/not-this-project'],['--workspace','/not-this-project'],['--unrestricted']):
            with self.assertRaises(workspace.Denied):policy.child(runtime.command()+['perceive']+flags+[str(self.edit)])
        self.assertEqual(before,snapshot(self.edit.parent))


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(PruneTests).run(result)
    return check('N1b prune plans: retention, safe paths, hardlinks, lifetime locks, CLI/MCP',result.wasSuccessful(),'; '.join(t for _,t in result.failures+result.errors) or '%d tiny-fixture tests passed'%result.testsRun)
