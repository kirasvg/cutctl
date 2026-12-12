"""Production FFT audition through confined CLI and MCP."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

from .. import scratch, fsutil

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT/'protocol/fixtures/asr/librispeech-60s.wav'


class CleanupAuditionTest(scratch.TestCase):
    @unittest.skipUnless(FIXTURE.is_file(), 'checkout LibriSpeech fixture unavailable')
    def test_production_path_and_no_clobber(self):
        with scratch.TemporaryDirectory(prefix='studio-cleanup-audition-') as temp:
            root = Path(temp)
            output = root/'audition'
            env = dict(os.environ, STUDIO_CACHE_DIR=str(root/'cache'))
            studio = [sys.executable, str(ROOT/'studio'), '--workspace', temp]
            args = ['speech-cleanup-audition',str(FIXTURE),'--out',str(output)]
            proc = subprocess.run(studio+args, env=env, capture_output=True, timeout=45, check=True)
            result = json.loads(proc.stdout)
            self.assertEqual(result['source_sha256'], fsutil.sha256_file(FIXTURE))
            self.assertEqual((result['samples'],result['residual_lag_samples'],result['compensation_samples']),
                             (384000,0,1200))
            self.assertEqual(result,json.loads((output/'measurements.json').read_bytes()))
            self.assertAlmostEqual(result['si_sdr_db']['dry'],9,delta=.1)
            self.assertGreater(result['si_sdr_db']['wet'],result['si_sdr_db']['dry']+2)
            values = result['matched_auditions']
            self.assertAlmostEqual(values['A']['lufs'],values['B']['lufs'],delta=.15)
            self.assertTrue(all(value['dbtp']<=-1.9 for value in values.values()))
            hashes = {p.name:fsutil.sha256_file(p) for p in output.iterdir()}
            self.assertEqual(set(hashes), {'A.wav','B.wav','reveal.json','measurements.json'})
            refused = subprocess.run(studio+args,env=env,capture_output=True,timeout=10)
            self.assertEqual(refused.returncode,1)
            self.assertEqual(hashes,{p.name:fsutil.sha256_file(p) for p in output.iterdir()})
            request = {'jsonrpc':'2.0','id':1,'method':'tools/call','params':{
                'name':'studio_speech_cleanup_audition','arguments':{'file':str(FIXTURE),'out':str(root/'mcp')}}}
            rpc = subprocess.run(studio+['mcp'], env=env, input=(json.dumps(request)+'\n').encode(),
                                 capture_output=True,timeout=45,check=True)
            reply = json.loads(rpc.stdout)['result']
            self.assertFalse(reply['isError'],reply)
            received = json.loads(reply['content'][0]['text'])
            self.assertEqual(received['si_sdr_db'],result['si_sdr_db'])
            print('E1 production SI-SDR:', result['si_sdr_db'], 'LUFS/dBTP:', values)


def run(tmp, check, skip):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(CleanupAuditionTest).run(result)
    for _,reason in result.skipped:
        skip('E1 reference fixture',reason)
    return check('E1 production FFT blind audition through CLI and MCP',result.wasSuccessful(),
                 '\n'.join(text for _,text in result.failures+result.errors))
