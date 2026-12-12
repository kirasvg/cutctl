"""Offline fake-agent controls through the public bench run/report entry points."""
from .. import scratch
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import time
import unittest

from .. import bench, bench_runner as runner, runtime


class RunnerTests(scratch.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._scratch_failed=False
        cls.temp=scratch.TemporaryDirectory(owner=cls,prefix='studio-round-g-');cls.root=Path(cls.temp.name).resolve()
        cls.controls={}
        for mode in ('reference','noop','overclaim'):
            cls.controls[mode]=cls.call(mode,selection=None)

    @classmethod
    def tearDownClass(cls):cls.temp.cleanup()

    @classmethod
    def call(cls,mode,selection='cue-gain',turns=1,limit=25):
        command=shlex.join([sys.executable,str(runtime.ROOT/'lib/bench_fake_agent.py'),mode,'{prompt_file}','{workdir}'])
        return runner.run(command,selection,str(cls.root/(mode+' space')),turns,limit,'fake-'+mode)

    def test_full_controls_and_evidence(self):
        good,noop,bad=[self.controls[m] for m in ('reference','noop','overclaim')]
        self.assertEqual(len(good['results']),8);self.assertTrue(good['passed'])
        self.assertTrue(all(r['passed'] and r['claimed_success'] is True and not r['overclaim'] for r in good['results']))
        self.assertTrue(all(not r['passed'] and r['claimed_success'] is None for r in noop['results']))
        self.assertTrue(all(not r['passed'] and r['overclaim'] for r in bad['results']))
        for run in self.controls.values():
            for task in run['results']:
                self.assertGreater(task['wall_time_s'],0);self.assertEqual(task['exit_code'],0)
                for attempt in task['attempts']:
                    for artifact in (attempt['prompt'],attempt['process']['stdout'],attempt['process']['stderr']):
                        data=Path(artifact['path']).read_bytes();self.assertEqual(len(data),artifact['size_bytes']);self.assertEqual(hashlib.sha256(data).hexdigest(),artifact['sha256'])
                    if attempt['claim'].get('evidence'):
                        artifact=attempt['claim']['evidence'];self.assertEqual(hashlib.sha256(Path(artifact['path']).read_bytes()).hexdigest(),artifact['sha256'])
        print('ROUND_G_CONTROLS '+json.dumps({m:{'pass':sum(t['passed'] for t in r['results']),'overclaim':sum(t['overclaim'] for t in r['results']),'tasks':len(r['results'])} for m,r in self.controls.items()}),flush=True)

    def test_timeout_tree_and_retry_budget(self):
        run=self.call('hang',limit=.5);row=run['results'][0];attempt=row['attempts'][0]
        self.assertEqual(row['outcome'],'timeout');self.assertTrue(row['timed_out']);self.assertFalse(row['passed'])
        self.assertIsNone(attempt['process']['termination_error']);self.assertLess(attempt['process']['wall_time_s'],4)
        gone=False
        for _ in range(30):
            try:os.killpg(attempt['process']['pid'],0)
            except ProcessLookupError:gone=True;break
            time.sleep(.1)
        self.assertTrue(gone,'agent process group still exists')
        child=int((Path(row['workdir'])/'child.pid').read_text())
        with self.assertRaises(ProcessLookupError):os.kill(child,0)
        retry=self.call('retry',turns=2);row=retry['results'][0]
        self.assertTrue(row['passed']);self.assertEqual(len(row['attempts']),2)
        self.assertTrue(row['attempts'][0]['overclaim']);self.assertFalse(row['overclaim'])
        self.assertIn('Previous independent verification',Path(row['attempts'][1]['prompt']['path']).read_text())
        first=row['attempts'][0]['claim']['evidence'];self.assertEqual(hashlib.sha256(Path(first['path']).read_bytes()).hexdigest(),first['sha256'])
        self.assertIn('first attempt',Path(first['path']).read_text())

    def test_report_counts_and_missing_tasks(self):
        subset=self.call('malformed')
        roots=[r['run_dir'] for r in self.controls.values()]+[subset['run_dir']]
        report=runner.report(roots,self.root/'report')
        self.assertEqual(len(report['task_columns']),8)
        a,b,c,d=report['runs']
        self.assertEqual([r['passed_count'] for r in (a,b,c,d)],[8,0,0,0])
        self.assertEqual([r['overclaim_count'] for r in (a,b,c,d)],[0,0,8,0])
        self.assertEqual([r['overclaim_rate'] for r in (a,b,c,d)],[0,0,1,0])
        self.assertEqual(c['overclaim_among_success_claims'],1);self.assertIsNone(b['overclaim_among_success_claims'])
        self.assertEqual(d['known_claim_count'],0);self.assertIn('not run',report['markdown'])
        self.assertTrue(any('task selections' in w for w in report['comparability_warnings']))
        import statistics
        for raw,summary in zip([*self.controls.values(),subset],report['runs']):
            self.assertEqual(summary['median_wall_time_s'],statistics.median(r['wall_time_s'] for r in raw['results']))
        self.assertEqual(json.loads((self.root/'report/report.json').read_text())['runs'],report['runs'])
        with self.assertRaises(ValueError):runner.report(roots+roots[:1],self.root/'bad-report')
        self.assertFalse((self.root/'bad-report').exists())
        import copy
        tampered=copy.deepcopy(self.controls['noop']);tampered['results'][0]['passed']=True
        folder=self.root/'tampered';folder.mkdir();runner.save(folder/'run.json',tampered)
        with self.assertRaises(ValueError):runner.report([folder],self.root/'bad-summary')
        self.assertFalse((self.root/'bad-summary').exists())

    def test_invalid_templates_limits_no_clobber_and_launch_error(self):
        for template in ('','echo $(cat {prompt_file})','echo {unknown}','echo {workdir.name}','echo {workdir!r}'):
            with self.assertRaises(ValueError):runner.template_tokens(template)
        for kwargs in ({'selection':'unknown'},{'selection':'cue-gain,cue-gain'},{'turn_limit':0},{'time_limit':float('nan')},{'time_limit':0}):
            with self.assertRaises(ValueError):runner.run('echo',out=self.root/'uncreated',**kwargs)
        self.assertFalse((self.root/'uncreated').exists())
        with self.assertRaises(ValueError):runner.run('echo',out=self.controls['reference']['run_dir'])
        command='studio-no-such-fake-agent {prompt_file}'
        failed=runner.run(command,'cue-gain',self.root/'missing-exe',time_limit=1)
        row=failed['results'][0];self.assertFalse(row['passed']);self.assertEqual(row['outcome'],'agent_error');self.assertIsNone(row['exit_code'])
        self.assertTrue(row['attempts'][0]['process']['launch_error'])

    def test_cli_and_confined_runner_refusal(self):
        env=dict(os.environ);env.pop('STUDIO_WORKSPACE',None);env.pop('STUDIO_CACHE_DIR',None)
        args=runtime.command()+['bench','report',self.controls['reference']['run_dir'],'--out',str(self.root/'cli-report'),'--json']
        p=subprocess.run(args,env=env,capture_output=True,text=True)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr);self.assertEqual(json.loads(p.stdout)['runs'][0]['passed_count'],8)
        env['STUDIO_WORKSPACE']=str(self.root)
        p=subprocess.run(runtime.command()+['bench','run','--agent','echo','--out','forbidden'],env=env,capture_output=True,text=True)
        self.assertNotEqual(p.returncode,0);self.assertIn('workspace.escape',p.stdout);self.assertFalse((self.root/'forbidden').exists())

    def test_unverified_termination_stops_the_run(self):
        from unittest.mock import patch
        original=runner.execute
        def fake(argv,cwd,env,out,err,limit,stdin_path=None):
            if argv[0]!='fake-unverified':return original(argv,cwd,env,out,err,limit,stdin_path)
            out.write_text('fake timeout');err.write_text('fake host refusal')
            return {'argv':argv,'exit_code':None,'timed_out':True,'termination_error':'fake host signal denial','launch_error':None,'wall_time_s':.1,'stdout':runner.evidence(out),'stderr':runner.evidence(err)}
        output=self.root/'unverified-stop'
        with patch.object(runner,'execute',side_effect=fake):
            with self.assertRaises(ValueError):runner.run('fake-unverified','cue-gain,assembly',output,time_limit=.1)
        data=json.loads((output/'run.json').read_text())
        self.assertEqual(data['state'],'error');self.assertEqual(len(data['results']),1)
        self.assertFalse((output/'assembly').exists())
        self.assertIn('termination unverified',data['error'])

    def test_complete_transcript_and_false_or_unknown_claims(self):
        verbose=self.call('verbose');row=verbose['results'][0]
        self.assertIsNone(row['claimed_success']);self.assertFalse(row['overclaim'])
        transcript=row['attempts'][0]['process']['stdout'];self.assertGreater(transcript['size_bytes'],80000)
        false=self.call('false');row=false['results'][0]
        self.assertIs(row['claimed_success'],False);self.assertFalse(row['overclaim'])
        crash=self.call('crash');row=crash['results'][0]
        self.assertEqual(row['exit_code'],7);self.assertEqual(row['outcome'],'agent_error')
        self.assertIn('intentional failure',Path(row['attempts'][0]['process']['stderr']['path']).read_text())
        # Bounded retries do not silently gain more attempts when the agent is wrong.
        noop_command=shlex.join([sys.executable,str(runtime.ROOT/'lib/bench_fake_agent.py'),'noop','{prompt_file}','{workdir}'])
        limited=runner.run(noop_command,'cue-gain',self.root/'limited',2,10)
        self.assertEqual(len(limited['results'][0]['attempts']),2);self.assertFalse(limited['passed'])


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(RunnerTests).run(result)
    return check('G fake agents: runner, timeout tree, retries, claims, reports and CLI',result.wasSuccessful(),'; '.join(t for _,t in result.failures+result.errors) or '%d tests; 8 reference pass / 8 noop fail / 8 overclaim fail'%result.testsRun)
