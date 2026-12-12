"""Drive the three frozen requests through the actual Studio entry points."""
import json
import os
from pathlib import Path
import subprocess
import unittest

from .. import diagnostics, runtime, scratch


class HorizonTests(scratch.TestCase):
    def test_three_checkpoints_and_final_witness(self):
        with scratch.TemporaryDirectory(prefix='studio-horizon-') as folder:
            base = Path(folder)
            freeze, work = base/'freeze', base/'work'
            env = dict(os.environ, STUDIO_CACHE_DIR=str(base/'cache'))
            def cli(*args, good=True, data=None, confined=False):
                scope = ['--workspace',folder] if confined else []
                result = subprocess.run(runtime.command()+scope+list(map(str,args)), env=env, input=data,
                                        text=True,capture_output=True,timeout=90)
                self.assertEqual(result.returncode == 0, good, result.stdout+result.stderr)
                return json.loads(result.stdout)
            f = cli('bench-horizon','freeze','--out',freeze)
            self.assertEqual(cli('bench-horizon','prepare',freeze,'--out',work)['freeze_sha256'],f['freeze_sha256'])
            edit = work/'task.edit.json'
            requests = [('roll','shot_b','shot_a',5),('slip','shot_c',None,6),('roll','shot_c','shot_b',4)]
            for n,(kind,target,previous,delta) in enumerate(requests,1):
                raw = edit.read_bytes()
                if n == 1:
                    cli('bench-horizon','verify',freeze,work,'--checkpoint',n,good=False)
                operation = {'op':kind,'target':target,'delta':{'value':delta,'rate':{'num':25,'den':1}}}
                if previous is not None:
                    operation['previous'] = previous
                batch = base/'batch.json'
                batch.write_text(json.dumps({'schema':'oep.ops/0.2','base_revision':diagnostics.digest(raw),'ops':[operation]}))
                cli('apply',edit,batch,'--dry-run')
                self.assertEqual(edit.read_bytes(),raw)
                cli('apply',edit,batch)
                self.assertEqual(cli('bench-horizon','verify',freeze,work,'--checkpoint',n)['checkpoints'],n)
            request = {'jsonrpc':'2.0','id':1,'method':'tools/call','params':{
                'name':'studio_bench_horizon_verify','arguments':{'freeze':str(freeze),'work':str(work),'checkpoint':3}}}
            rpc = cli('mcp',data=json.dumps(request)+'\n',confined=True)['result']
            self.assertFalse(rpc['isError'],rpc)
            self.assertEqual(json.loads(rpc['content'][0]['text'])['checkpoints'],3)
            cli('bench-horizon','verify',freeze,work,good=False)
            self.assertEqual(cli('render',edit,'--draft','--workers',1,'--out',work/'export.mp4')['frames'],1500)
            result = cli('bench-horizon','verify',freeze,work)
            self.assertEqual(result['export_frames'],1500)
            self.assertLessEqual(result['max_code_error'],2)
            self.assertEqual(result['human_acceptance'],'unverified')
            print('H0 checkpoint content and frame witness:',result)
            (freeze/'brief.json').write_text('{}')
            refused = cli('bench-horizon','verify',freeze,work,'--checkpoint',3,good=False)
            self.assertIn('Frozen input changed',refused['message'])


def run(tmp, check):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(HorizonTests).run(result)
    return check('H0 frozen three-checkpoint 60-second editorial verification',
                 result.wasSuccessful(), '\n'.join(text for _,text in result.failures+result.errors))
