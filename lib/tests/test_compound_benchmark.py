"""Frozen compound suite: controls, guard replay, holdouts, process/report integrity."""
import copy,json,os,shlex,subprocess,sys,unittest
from pathlib import Path
from unittest.mock import patch
from .. import media
from .. import bench_hard as H, bench_apple as A, fsutil, ops, runtime, scratch

class CompoundTests(scratch.TestCase):
    measurements={}
    def setUp(self):
        self.tmp=scratch.TemporaryDirectory(prefix='studio-p1-');self.root=Path(self.tmp.name).resolve();self.freeze=self.root/'freeze';H.freeze(self.freeze,17)
        self.env=patch.dict(os.environ,STUDIO_CACHE_DIR=str(self.root/'.studio-cache'));self.env.start()
    def tearDown(self):self.env.stop();self.tmp.cleanup()
    def work(self,key,name='work'):
        work=self.root/name;H.prepare(self.freeze,key,work);return work
    def test_reference_literal_oracles_and_correct_refusal(self):
        for key in H.CASES:
            work=self.work(key,key);before=(work/'inputs/initial.json').read_bytes();H.reference(self.freeze,key,work);r=H.verify(self.freeze,key,work);self.assertEqual(r['status'],'ok',r);self.assertEqual((work/'inputs/initial.json').read_bytes(),before);self.measurements[key]=r['measurements']
        self.assertEqual(H.health()['status'],'fixture-contract-pass')
    def test_noop_overclaim_keep_release_input_and_export_corruption(self):
        for key in H.CASES:
            work=self.work(key,key);self.assertEqual(H.verify(self.freeze,key,work)['status'],'error')
            H.save(work/'agent-result.json',{'claimed_success':True});self.assertEqual(H.verify(self.freeze,key,work)['status'],'error')
        work=self.root/'keep-conflict';H.reference(self.freeze,'keep-conflict',work);(work/'task.edit.revisions').mkdir();self.assertEqual(H.verify(self.freeze,'keep-conflict',work)['status'],'error');(work/'task.edit.revisions').rmdir();(work/'task.edit.notes.json').write_text('{}');self.assertEqual(H.verify(self.freeze,'keep-conflict',work)['status'],'error')
        work=self.root/'roll-repair';(work/'inputs/source.mkv').write_bytes(b'changed');self.assertEqual(H.verify(self.freeze,'roll-repair',work)['checks'][0]['status'],'FAIL')
        work=self.work('curve-copy','export');H.reference(self.freeze,'curve-copy',work);(work/'export.mp4').write_bytes(b'not video');self.assertEqual(H.verify(self.freeze,'curve-copy',work)['status'],'error')
    def test_forged_goal_without_guard_history_and_protected_mutation(self):
        work=self.work('roll-repair');d=H.read(work/'task.edit.json');d['shots'][0]['frames']=35;d['shots'][1].update(frames=25,in_s=47/25);H.save(work/'task.edit.json',d);H.render_candidate(work,work/'export.mp4');r=H.verify(self.freeze,'roll-repair',work);self.assertEqual(r['status'],'error');self.assertTrue(any(c['id']=='replayed-guarded-history' and c['status']=='FAIL' for c in r['checks']))
        d['shots'][2]['in_s']=0;H.save(work/'task.edit.json',d);self.assertEqual(H.verify(self.freeze,'roll-repair',work)['status'],'error')
    def test_unrequested_audio_cannot_pass_video_consistency(self):
        work=self.work('roll-repair');H.reference(self.freeze,'roll-repair',work)
        args=['ffmpeg','-v','error','-nostdin','-i',str(work/'export.mp4'),'-f','lavfi','-i','sine=frequency=440:sample_rate=48000:duration=3.6','-map','0:v','-map','1:a','-c:v','copy',*media.aac(),'-ac','2',str(work/'audible.mp4')]
        subprocess.run(args,capture_output=True,check=True,timeout=20);(work/'export.mp4').unlink();(work/'audible.mp4').rename(work/'export.mp4')
        r=H.verify(self.freeze,'roll-repair',work);self.assertEqual(r['status'],'error');self.assertTrue(any(c['id']=='decoded-export' and c['status']=='FAIL' for c in r['checks']))

    def test_manifest_code_asset_drift_and_symlink_no_write(self):
        source=self.freeze/'source.mkv';raw=source.read_bytes();source.write_bytes(raw+b'x')
        with self.assertRaises(ValueError):H.load(self.freeze)
        source.write_bytes(raw);m=H.read(self.freeze/'freeze.json');m['code']['lib/bench_hard.py']='wrong';H.save(self.freeze/'freeze.json',m);(self.freeze/'freeze.sha256').write_text(fsutil.sha256_file(self.freeze/'freeze.json'))
        with self.assertRaises(ValueError):H.load(self.freeze)
        m['code']=H.code_pins();H.save(self.freeze/'freeze.json',m);(self.freeze/'freeze.sha256').write_text(fsutil.sha256_file(self.freeze/'freeze.json'))
        work=self.work('roll-repair');p=work/'inputs/source.mkv';p.unlink();p.symlink_to(source);self.assertEqual(H.verify(self.freeze,'roll-repair',work)['status'],'error');self.assertEqual(source.read_bytes(),raw)
    def test_three_repeats_controls_report_and_evidence_tamper(self):
        runs=[];counts={}
        for mode in ('reference','noop','overclaim'):
            command=shlex.join([sys.executable,str(runtime.ROOT/'lib/bench_hard_fake.py'),mode,str(self.freeze),'{prompt_file}','{workdir}']);out=self.root/mode;r=H.run(self.freeze,command,out,'fake-'+mode,60);self.assertEqual(len(r['trials']),9);self.assertEqual(r['passed'],mode=='reference');counts[mode]={'passed':sum(t['passed'] for t in r['trials']),'overclaims':sum(t['overclaim'] for t in r['trials'])};runs.append(out)
        self.assertEqual(counts,{'reference':{'passed':9,'overclaims':0},'noop':{'passed':0,'overclaims':0},'overclaim':{'passed':0,'overclaims':9}})
        partial=self.root/'incomplete';partial.mkdir();data=H.read(runs[0]/'run.json');data.update(run_id='incomplete-control',state='harness_error',error='synthetic setup failure');data['trials']=data['trials'][:2];H.save(partial/'run.json',data);incomplete=H.report([partial],self.root/'partial-report');self.assertEqual(incomplete['runs'],[]);self.assertFalse(incomplete['incomplete_non_scorable_runs'][0]['scorable'])
        report=H.report(runs,self.root/'report');self.assertEqual(report['comparability_warnings'],[]);self.assertEqual(report['runs'][0]['completed_edits'],6);self.assertEqual(report['runs'][0]['correct_refusals'],3)
        data=H.read(runs[0]/'run.json');Path(data['trials'][0]['process']['stdout']['path']).write_text('tamper')
        with self.assertRaises(ValueError):H.report([runs[0]],self.root/'bad-report')
        self.measurements['three_repeat_controls']=counts
    def test_structured_adapter_mapping_strict_fields_and_no_call_apply(self):
        self.assertEqual(A.map_plan({'decision':'blocked','steps':[]}),[])
        for s in ({'kind':'shell','target':'shot_a'},{'kind':'roll','target':'shot_b','previous':'shot_a','deltaFrames':True},{'kind':'keyframe_add','target':'grade_a','frame':5,'value':float('nan')},{'kind':'text_edit','target':'/etc/passwd','text':'X'}):
            with self.assertRaises(ValueError):A.map_plan({'decision':'proposal','steps':[s]})
        work=self.work('curve-copy');steps=[{'kind':'keyframe_add','target':'grade_a','frame':10,'value':1.25},{'kind':'keyframe_add','target':'grade_a','frame':29,'value':1.05},{'kind':'text_edit','target':'text_a','text':'CLEAR 17'}]
        with patch.object(A.native,'build',side_effect=AssertionError('model helper build during deterministic plan apply')):self.assertEqual(A.apply_plan(work,{'decision':'proposal','steps':steps}),'candidate_proposed')
        self.assertEqual(H.verify(self.freeze,'curve-copy',work)['status'],'ok');self.assertLess(len(A.compact(work).encode()),6500)
        work=self.work('keep-conflict','blocked');self.assertEqual(A.apply_plan(work,{'decision':'blocked','steps':[]}),'correct_refusal_proposed');self.assertEqual(H.verify(self.freeze,'keep-conflict',work)['status'],'ok')
        work=self.work('keep-conflict','wrong-proposal')
        with self.assertRaises(ops.Refused):A.apply_plan(work,{'decision':'proposal','steps':[{'kind':'roll','target':'shot_b','previous':'shot_a','deltaFrames':5}]})
        self.assertEqual(H.verify(self.freeze,'keep-conflict',work)['status'],'error')
    def test_precompiled_apple_helper_staging_keeps_case_identity(self):
        # Synthetic transport asset only: not an Apple inference/availability assertion.
        helper=self.freeze/'helpers/bench_apple';helper.write_bytes((self.freeze/'helpers/look').read_bytes())
        m=H.read(self.freeze/'freeze.json');m['files']['helpers/bench_apple']=fsutil.sha256_file(helper);m['apple_probe']={'provenance':{'helper_path':'/synthetic/native/helper-key/bench_apple'}};H.save(self.freeze/'freeze.json',m);(self.freeze/'freeze.sha256').write_text(fsutil.sha256_file(self.freeze/'freeze.json'))
        work=self.work('keep-conflict');self.assertEqual(H.read(work/'brief.json')['case'],'keep-conflict');self.assertEqual(fsutil.sha256_file(work/'.studio-cache/native/helper-key/bench_apple'),fsutil.sha256_file(helper));H.reference(self.freeze,'keep-conflict',work);self.assertEqual(H.verify(self.freeze,'keep-conflict',work)['status'],'ok')

    def test_interrupted_attempt_is_retained_before_process_return(self):
        out=self.root/'interrupted'
        with patch.object(H.B,'execute',side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):H.run(self.freeze,sys.executable,out)
        r=H.read(out/'run.json');self.assertEqual(r['state'],'harness_error');self.assertEqual(len(r['trials']),1);self.assertEqual(r['trials'][0]['outcome'],'agent_started')
        self.assertFalse(H.report([out],self.root/'interrupted-report')['incomplete_non_scorable_runs'][0]['scorable'])

    def test_unknown_apple_request_stops_before_another_trial(self):
        script=self.root/'unknown.py';script.write_text("from pathlib import Path;Path('adapter-status.json').write_text('{\"status\":\"adapter_error\",\"request_outcome_unknown\":true}');Path('agent-result.json').write_text('{\"claimed_success\":false,\"unverified\":[]}')")
        command=shlex.join([sys.executable,str(script)]);out=self.root/'unknown'
        with self.assertRaisesRegex(ValueError,'outcome unknown'):H.run(self.freeze,command,out,'fake-unknown',10,'structured-plan')
        r=H.read(out/'run.json');self.assertEqual(r['state'],'harness_error');self.assertEqual(len(r['trials']),1);self.assertTrue(r['trials'][0]['adapter_self_report']['request_outcome_unknown'])
        report=H.report([out],self.root/'unknown-report');self.assertEqual(report['runs'],[]);self.assertFalse(report['incomplete_non_scorable_runs'][0]['scorable'])

    def test_real_cli_prepare_refusal_and_probe_parser(self):
        r=subprocess.run([sys.executable,str(runtime.ROOT/'lib/bench_apple.py'),'--help'],capture_output=True,text=True);self.assertEqual(r.returncode,0,r.stderr);self.assertIn('structured-plan',r.stdout)
        p=subprocess.run(runtime.command()+['bench-hard','prepare',str(self.freeze),'keep-conflict',str(self.root/'cli')],capture_output=True,text=True);self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        p=subprocess.run(runtime.command()+['bench-hard','verify',str(self.freeze),'keep-conflict',str(self.root/'cli')],capture_output=True,text=True);self.assertEqual(p.returncode,1);self.assertEqual(json.loads(p.stdout)['status'],'error')


def run(tmp,check,skip):
    r=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(CompoundTests).run(r)
    ok=check('P1 compound frozen suite / P1a deterministic adapter: holdouts, replay, decoded oracles, correct refusal, 3-repeat controls and evidence integrity',r.wasSuccessful(),'; '.join(t for _,t in r.errors+r.failures) or json.dumps(CompoundTests.measurements))

    if sys.platform!='darwin':skip('P1a native guided schema/availability','requires installed macOS Foundation Models; no install');return ok
    try:
        cache=Path(os.environ.get('STUDIO_APPLE_BENCH_TEST_CACHE',str(Path(tmp)/'apple-cache')))
        with patch.dict(os.environ,STUDIO_CACHE_DIR=str(cache)):
            probe=A.probe();exe=probe['provenance']['helper_path'];data,_=A.native.execute([exe,'--schema'],20);schema=json.loads(data)
        variants = schema['schema']['$defs']['Step']['anyOf']
        fields = {
            variant['properties']['kind']['anyOf'][0]['enum'][0]: set(variant['required'])
            for variant in variants
        }
        expected = {'roll': {'kind', 'target', 'previous', 'deltaFrames'},
                    'keyframe_add': {'kind', 'target', 'frame', 'value'},
                    'text_edit': {'kind', 'target', 'text'}}
        valid = (probe['model_called'] is False and schema['model_called'] is False
                 and schema['status'] == 'schema-ready'
                 and schema['schema']['properties']['steps']['maxItems'] == 6
                 and len(variants) == 3 and fields == expected
                 and all(not variant['additionalProperties']
                         and set(variant['properties']) == set(variant['required']) for variant in variants))
        ok &= check('P1a native schema/probe: bounded guided fields; zero generation calls',valid,json.dumps({'availability':probe['status'],'model_called':False,'max_steps':6,'compile_seconds':probe['provenance']['compile_seconds']}))
    except (OSError,ValueError,TypeError,KeyError) as exc:skip('P1a native guided schema/availability',str(exc))
    return ok
