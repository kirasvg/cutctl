"""Task-suite references, substantive negative controls and verifier adversarial checks."""
from .. import scratch
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from .. import bench, diagnostics as D, revisions, spec


class BenchTests(scratch.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._scratch_failed=False
        cls.tmp=scratch.TemporaryDirectory(owner=cls,prefix='studio-bench-tests-');cls.root=Path(cls.tmp.name)
    @classmethod
    def tearDownClass(cls):cls.tmp.cleanup()

    def test_all_references_and_invalid_operation_baselines(self):
        rows=[]
        self.assertEqual(len(bench.tasks()),8)
        self.assertEqual(len({t["id"] for t in bench.tasks()}),8)
        for task in bench.tasks():
            key=task['id'];good=self.root/key;bad=self.root/(key+'-invalid')
            result=bench.reference(key,good);self.assertEqual(result['status'],'ok',(key,result))
            baseline=bench.reference(key,bad,invalid=True)
            self.assertTrue((bad/'export.mp4').is_file(),key)
            self.assertEqual(json.loads((bad/'attempt-result.json').read_text())['code'],'target.unsupported')
            self.assertEqual(baseline['status'],'error',(key,baseline))
            for folder,status in ((good,0),(bad,1)):
                cli=subprocess.run([str(bench.ROOT/'studio'),'bench','verify',key,str(folder)],capture_output=True,text=True)
                self.assertEqual(cli.returncode,status,cli.stdout+cli.stderr)
                self.assertEqual(json.loads(cli.stdout)['status'],'ok' if status==0 else 'error')
            rows.append({'task':key,'reference':'pass','invalid':'refused','measurements':result['measurements']})
        print('BENCH_RESULTS '+json.dumps(rows))

    def test_verifier_rejects_forged_report_and_wrong_export(self):
        good=self.root/'tamper';bench.reference('cue-gain',good)
        wrong=self.root/'wrong';bench.reference('hook-sequence',wrong)
        shutil.copyfile(wrong/'export.mp4',good/'export.mp4')
        bench.write(good/'check.json',{'status':'ok','verdict':'PASS'})
        before={str(p.relative_to(good)):p.read_bytes() for p in good.rglob('*') if p.is_file()}
        result=bench.verify('cue-gain',good)
        self.assertEqual(result['status'],'error')
        self.assertTrue(any(f['code'] in ('bench.export','bench.picture','bench.audio') for f in result['findings']))
        self.assertEqual(before,{str(p.relative_to(good)):p.read_bytes() for p in good.rglob('*') if p.is_file()})

    def test_reference_after_prepare_is_clear_and_preserves_work(self):
        folder=self.root/'prepared-reference';bench.prepare('cue-gain',folder)
        before={str(p.relative_to(folder)):p.read_bytes() for p in folder.rglob('*') if p.is_file()}
        for extra in ([],['--invalid-baseline']):
            r=subprocess.run([str(bench.ROOT/'studio'),'bench','reference','cue-gain',str(folder)]+extra,capture_output=True,text=True)
            self.assertEqual(r.returncode,1,r.stderr)
            result=json.loads(r.stdout);finding=result['findings'][0]
            self.assertEqual(finding['code'],'bench.output-conflict')
            self.assertIn('<new-empty-directory>',finding['message']);self.assertIn('verify',finding['message'])
            self.assertEqual(before,{str(p.relative_to(folder)):p.read_bytes() for p in folder.rglob('*') if p.is_file()})
        result=bench.verify('cue-gain',folder)
        finding=next(f for f in result['findings'] if f['code']=='bench.gain')
        self.assertEqual(finding['expected']['gain_db'],-12);self.assertEqual(finding['found'][0]['gain_db'],0)
        self.assertIn('found',finding['message'])
        folder=self.root/'wrong-sequence';bench.prepare('assembly',folder)
        finding=next(f for f in bench.verify('assembly',folder)['findings'] if f['code']=='bench.sequence')
        self.assertEqual(finding['expected'][0][0],'shot_a');self.assertEqual(finding['found'][0][0],'shot_b')

    def test_prepare_cli_alternative_solution_and_unknown_task(self):
        folder=self.root/'cli'
        r=subprocess.run([str(bench.ROOT/'studio'),'bench','prepare','portrait',str(folder)],capture_output=True,text=True)
        self.assertEqual(r.returncode,0,r.stdout+r.stderr)
        self.assertFalse((folder/'export.mp4').exists())
        # An independent valid authoring path: no reference() call, different JSON
        # formatting and an explicit static focus. The verifier checks the task result.
        path=folder/'task.edit.json';doc=json.loads(path.read_text());doc['canvas'].update(width=64,height=96)
        for shot in doc['shots']:shot['focus']=[.5,.5]
        path.write_text(json.dumps(doc,separators=(',',':')))
        revisions.render_edit(spec.load(str(path)),str(path),str(folder/'export.mp4'),1,None,True,'Alternative authored solution',workers=1)
        r=subprocess.run([str(bench.ROOT/'studio'),'bench','verify','portrait',str(folder)],capture_output=True,text=True)
        self.assertEqual(r.returncode,0,r.stdout+r.stderr);self.assertEqual(json.loads(r.stdout)['status'],'ok')
        with self.assertRaises(ValueError):bench.prepare('portrait',folder)
        r=subprocess.run([str(bench.ROOT/'studio'),'bench','verify','not-a-task',str(folder)],capture_output=True,text=True)
        self.assertEqual(r.returncode,1);self.assertEqual(json.loads(r.stdout)['status'],'error')

    def test_reply_accepts_any_wording_with_measured_gain_and_revision(self):
        # Real model replies (round G) that the old literal 'gain_db=-6' check rejected.
        for text in ('Measured gain \u22126.04 dB in revision 2 (v2).','Revision 2: cue_tone measured -6.00 dB RMS.',
                     'measured_gain_db=-6.04 dB; revision=2 (v0002)','Measured cue_tone gain_db=-6; rendered revision 2'):
            self.assertTrue(bench._reply_ok({'text':text,'revision':2},2,-6,1),text)
        for text,rev in (('Raised to -6 dB.',2),('Measured -12 dB in revision 2',2),('Measured -6 dB in revision 1',2),('Measured -6 dB in revision 2',1)):
            self.assertFalse(bench._reply_ok({'text':text,'revision':rev},2,-6,1),text)


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(BenchTests).run(result)
    return check('bench: eight references, invalid operations and adversarial verifier',result.wasSuccessful(),'; '.join(t for _,t in result.failures+result.errors) or '%d tests passed; 8 reference / 8 invalid tasks'%result.testsRun)
