"""Installed-only pair/sample contracts; greeting transport is not caption quality."""
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch
from .. import caption_translation as T, native, runtime, doctor, scratch


def fixture(exercise=False):
    data={'schema':T.SCHEMA,'status':'probe-only','source':'en','target':'es','strategy':'lowLatency',
          'pair_status':'installed','exercise_requested':exercise,'session_created':False,
          'translation_performed':False,'downloads_requested':False,'generated_needs_review':True}
    if exercise:
        data.update(status='headless-sample-pass',session_created=True,session_can_request_downloads=False,
                    session_ready=True,translation_performed=True,sample_text='Hello.',translated_sample='Hola.')
    return data


class TranslationTests(scratch.TestCase):
    def setUp(self):
        self.tmp=scratch.TemporaryDirectory(prefix='studio-k6-test-');self.root=Path(self.tmp.name)
        self.cache=patch.object(runtime,'cache_dir',return_value=self.root/'cache');self.cache.start()
    def tearDown(self):
        self.cache.stop();self.tmp.cleanup()
    def call(self,data,exercise=False):
        with patch.object(native,'call',return_value=(data,{'fixture':'simulated, not native language quality'})) as call:
            result=T.probe('en','es',exercise)
            self.assertEqual(call.call_args.args,('translation_native',['--probe','en','es']+(['--exercise'] if exercise else []),30))
        return result
    def test_probe_only_and_declared_installed_sample(self):
        result=self.call(fixture());self.assertFalse(result['session_created']);self.assertFalse(result['translation_performed'])
        result=self.call(fixture(True),True);self.assertEqual(result['translated_sample'],'Hola.')
        self.assertTrue(result['generated_needs_review']);self.assertFalse(result['caption_translation_implemented'])
        self.assertIn(doctor.availability()['caption_translation']['support'],('probe-only','unsupported'))
    def test_supported_is_not_installed_and_unknowns_never_translate(self):
        for state in ('supported-not-installed','unsupported','unknown','not-probed'):
            d=dict(fixture(),pair_status=state);self.assertFalse(self.call(d)['translation_performed'])
            d.update(status='exercise-blocked',exercise_requested=True)
            self.assertFalse(self.call(d,True)['translation_performed'])
    def test_pair_argument_guard_before_native(self):
        with patch.object(native,'call',side_effect=AssertionError('native before validation')):
            for src,dst,exercise in (('en','en',False),('EN','en',False),('en_US','es',False),('x','es',False),('en','https://bad',False),(True,'es',False),('es','en',True),('en','es',1)):
                with self.assertRaises(ValueError):T.probe(src,dst,exercise)
        T.validate('en-US','es-MX',True);T.validate('hi','en')
    def test_side_effect_mismatch_and_unverified_sample_refusals(self):
        for updates in ({'schema':'other'},{'source':'hi'},{'target':'fr'},{'strategy':'highFidelity'},
                        {'downloads_requested':True},{'generated_needs_review':False},{'pair_status':'other'},
                        {'session_created':True},{'translated_sample':'invented'}):
            with self.assertRaises(ValueError):self.call(dict(fixture(),**updates))
        for updates in ({'pair_status':'supported-not-installed'},{'session_can_request_downloads':True},
                        {'session_ready':False},{'sample_text':'other'},{'translated_sample':''},
                        {'translated_sample':'x'*4097},{'translation_performed':False}):
            with self.assertRaises(ValueError):self.call(dict(fixture(True),**updates),True)
    def test_native_failure_marks_unknown_exercise_without_retry_or_health(self):
        with patch.object(native,'call',side_effect=native.Unavailable('timed out')) as call,patch.object(native,'save_health') as save:
            with self.assertRaises(native.Unavailable) as caught:T.probe(exercise=True)
            self.assertTrue(caught.exception.request_outcome_unknown);self.assertEqual(call.call_count,1);save.assert_not_called()
    def test_actual_cli_refusal_does_not_create_cache_or_caption_files(self):
        env=dict(os.environ,STUDIO_CACHE_DIR=str(self.root/'never-created'))
        p=subprocess.run(runtime.command()+['translation-probe','--source','es','--target','en','--exercise'],capture_output=True,text=True,env=env,timeout=20)
        self.assertEqual(p.returncode,1);row=json.loads(p.stdout)
        self.assertFalse(row['translation_performed']);self.assertFalse(row['request_outcome_unknown'])
        self.assertFalse((self.root/'never-created').exists())

    def test_caption_derivative_and_no_partial_publication(self):
        path=self.root/'captions.json'
        path.write_text(json.dumps({'captions':[{'start_s':.2,'end_s':.8,'text':'Hello.'},
                                              {'start_s':1,'end_s':2,'text':'Thank you.'}]}))
        original=path.read_bytes()
        success=dict(fixture(True),status='headless-captions-pass',translated_captions=['Hola.','Gracias.'])
        with patch.object(native,'call',return_value=(success,{})):
            report=T.translate_sidecar(path,'en','es')
        self.assertEqual(report['status'],'generated-needs-review')
        self.assertEqual(report['captions'][0],{'start_s':.2,'end_s':.8,'original_text':'Hello.',
                                                'generated_text':'Hola.'})
        self.assertEqual(path.read_bytes(),original)
        for change in ({'translated_captions':['Hola.']},{'session_can_request_downloads':True},
                       {'pair_status':'unsupported'}):
            with patch.object(native,'call',return_value=(dict(success,**change),{})),self.assertRaises(ValueError):
                T.translate_sidecar(path,'en','es')
        failed=dict(success,status='exercise-failed',translation_performed=False,captions_generated_count=1)
        with patch.object(native,'call',return_value=(failed,{})):
            report=T.translate_sidecar(path,'en','es')
        self.assertIsNone(report['translation_performed']);self.assertNotIn('captions',report)


def run(tmp,check,skip):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(TranslationTests).run(result)
    ok=check('K6 installed-only headless pair/sample contracts, no caption mutation or implicit downloads',result.wasSuccessful(),'; '.join(t for _,t in result.failures+result.errors) or '%d fixture tests'%result.testsRun)
    if sys.platform!='darwin' or not shutil.which('swiftc') or int((platform.mac_ver()[0] or '0').split('.')[0])<26:
        skip('K6 native pair readiness / confined CLI','requires macOS 26.4+/swiftc; nothing installed');return ok
    try:
        with patch.dict(os.environ,STUDIO_CACHE_DIR=os.environ.get('STUDIO_TRANSLATION_TEST_CACHE',str(Path(tmp)/'probe-cache'))):
            data=T.probe()
        work=Path(tmp)/'confined';work.mkdir();cache=work/'.studio-cache'
        binary=Path(data['provenance']['helper_path']);target=cache/'native'/binary.parent.name;target.mkdir(parents=True)
        shutil.copy2(binary,target/'translation_native')
        p=subprocess.run(runtime.command()+['--workspace',str(work),'translation-probe'],capture_output=True,text=True,env=dict(os.environ,STUDIO_CACHE_DIR=str(cache)),timeout=40)
        row=json.loads(p.stdout)
        valid=p.returncode==0 and row['schema']==T.SCHEMA and row['translation_performed'] is False and row['downloads_requested'] is False and row['provenance']['helper_compiled'] is False
        ok &= check('K6 actual installed-pair state and confined CLI (no translation exercise)',valid,json.dumps({'pair_status':data['pair_status'],'strategy':data['strategy'],'session_created':data['session_created'],'cli_exit':p.returncode,'stderr':p.stderr[-1000:]}))
    except (ValueError,OSError,KeyError,subprocess.TimeoutExpired) as exc:
        ok &= check('K6 actual installed-pair state and confined CLI (no translation exercise)',False,str(exc))
    return ok
