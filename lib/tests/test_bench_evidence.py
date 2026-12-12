"""Guard benchmark evidence reporting against accidental scoring and writes."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

from .. import bench_hard, scratch

ROOT = Path(__file__).resolve().parents[2]


class EvidenceTests(scratch.TestCase):
    def test_stopped_run_cli_mcp_and_refusal(self):
        with scratch.TemporaryDirectory(prefix='studio-bench-evidence-') as temp:
            root = Path(temp)
            attempt = root/'attempt'
            attempt.mkdir()
            manifest = attempt/'run.json'
            data = {'schema':bench_hard.VERSION,'state':'harness_error','run_id':'stopped-fixture',
                    'label':'stopped','limits':{},'freeze_sha256':'test-fixture','trials':[
                        {'repeat':1,'case':next(iter(bench_hard.CASES)),'outcome':'agent_started',
                         'process':{'exit_code':1},'passed':True},
                    ]}
            manifest.write_text(json.dumps(data))
            before = manifest.read_bytes()
            cli = [sys.executable,str(ROOT/'studio'),'--workspace',temp]
            env = dict(os.environ,STUDIO_CACHE_DIR=str(root/'cache'))
            argv = ['bench-evidence',str(attempt)]
            output = subprocess.check_output(cli+argv,env=env,timeout=25)
            result = json.loads(output)
            self.assertEqual(result['status'],'collected')
            row = result['runs'][0]
            self.assertFalse(row['scorable'])
            self.assertIsNone(row['trials'][0]['qualified_success'])
            self.assertEqual(row['trials'][0]['human_review'],'not-reviewed')
            self.assertEqual(row['trials'][0]['execution'],'failed')
            self.assertIsNone(result['separate_review'])
            self.assertNotIn(temp,output.decode())
            request = {'jsonrpc':'2.0','id':1,'method':'tools/call','params':{
                'name':'studio_bench_evidence','arguments':{'runs':[str(attempt)]}}}
            rpc = subprocess.run(cli+['mcp'],env=env,input=(json.dumps(request)+'\n').encode(),
                                 capture_output=True,timeout=25,check=True)
            reply = json.loads(rpc.stdout)['result']
            self.assertFalse(reply['isError'],reply)
            self.assertEqual(json.loads(reply['content'][0]['text']),result)
            refused = subprocess.run(cli+argv+['--review-edit',str(root/'edit.json')],
                                     env=env,capture_output=True,timeout=25)
            self.assertEqual(refused.returncode,1)
            self.assertIn('both',json.loads(refused.stdout)['message'])
            self.assertEqual(manifest.read_bytes(),before)


def run(tmp, check):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(EvidenceTests).run(result)
    return check('H0 frozen benchmark evidence CLI/MCP and non-scorable stopped runs',
                 result.wasSuccessful(), '\n'.join(text for _,text in result.failures+result.errors))
