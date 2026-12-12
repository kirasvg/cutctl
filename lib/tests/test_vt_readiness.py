"""Probe contracts and truthful health; simulated readiness never proves VT processing."""
import copy
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch
from .. import vt_upscale as U, native, runtime, doctor, scratch


def fixture():
    return {'schema':U.SCHEMA,'status':'probe-only','size':[540,960],'factor':4,
            'output_size':[2160,3840],'input_type':'video','quality':'normal','revision':1,
            'processor_supported':True,'configuration_created':True,'supported_scales':[4],
            'supported_revisions':[1],'model_status':'ready','model_ready':True,
            'model_fraction_available':1.,'native_processing':False,'downloads_requested':False}


class ProbeTests(scratch.TestCase):
    def setUp(self):
        self.tmp=scratch.TemporaryDirectory(prefix='studio-i3-test-');self.root=Path(self.tmp.name)
        self.cache=patch.object(runtime,'cache_dir',return_value=self.root/'cache');self.cache.start()
    def tearDown(self):
        self.cache.stop();self.tmp.cleanup()
    def call(self,data):
        with patch.object(native,'call',return_value=(data,{'fixture':'no native inference'})) as call:
            result=U.probe();self.assertEqual(call.call_args.args,('vt_upscale',['--probe',540,960,4],20))
        return result
    def test_literal_ready_is_not_processing_or_delivery(self):
        result=self.call(fixture())
        self.assertTrue(result['model_ready']);self.assertFalse(result['processing_implemented'])
        self.assertFalse(result['native_processing']);self.assertFalse(result['downloads_requested'])
        self.assertEqual(result['output_size'],[2160,3840])
        cap=doctor.availability()['vt_upscale'];self.assertIn(cap['support'],('probe-only','unsupported'))
        if sys.platform=='darwin':
            self.assertEqual(cap['health']['status'],'probe-only')
            self.assertFalse(cap['health']['detail']['processing_implemented'])
    def test_missing_unknown_unsupported_scale_and_stale_health(self):
        for state in ('download-required','downloading','unknown'):
            data=fixture();data.update(model_status=state,model_ready=False,model_fraction_available=.2)
            self.assertFalse(self.call(data)['model_ready'])
        data=fixture();data.update(configuration_created=False,model_status='not-probed',model_ready=False)
        data.pop('model_fraction_available');self.assertFalse(self.call(data)['model_ready'])
        data=fixture();data.update(supported_scales=[2],model_ready=False)
        self.assertFalse(self.call(data)['model_ready'])
        if sys.platform=='darwin':
            path=self.root/'cache/native-health/vt_upscale.json';row=json.loads(path.read_text());row['helper_source_sha256']='changed';path.write_text(json.dumps(row))
            self.assertEqual(U.health()['status'],'stale-probe')
    def test_geometry_and_boolean_guard_before_any_native_call(self):
        with patch.object(native,'call',side_effect=AssertionError('native call before validation')):
            for w,h,f in ((True,960,4),(63,64,4),(64,63,4),(541,960,4),(1080,1920,4),(1922,1080,4),(540,960,3),(540,960,4.)):
                with self.assertRaises(ValueError):U.probe(w,h,f)
        U.validate(1920,1080,4);U.validate(64,64,2)
    def test_malformed_side_effect_claim_and_progress_refuse(self):
        changes=({'native_processing':True},{'downloads_requested':True},{'model_ready':False},
                 {'schema':'other'},{'size':[960,540]},{'revision':2},{'input_type':'image'},
                 {'model_status':'other'},{'model_fraction_available':float('nan')},{'model_fraction_available':2})
        for update in changes:
            data=dict(fixture(),**update)
            with self.assertRaises(ValueError):self.call(data)
    def test_native_failure_never_records_ready(self):
        with patch.object(native,'call',side_effect=native.Unavailable('fixture unavailable')),patch.object(native,'save_health') as save:
            with self.assertRaises(native.Unavailable):U.probe()
            save.assert_not_called()
    def test_actual_cli_invalid_geometry_no_output_or_cache(self):
        env=dict(os.environ,STUDIO_CACHE_DIR=str(self.root/'never-created'))
        r=subprocess.run(runtime.command()+['upscale-probe','--height','1920'],capture_output=True,text=True,env=env,timeout=20)
        self.assertEqual(r.returncode,1);response=json.loads(r.stdout)
        self.assertEqual(response['status'],'error');self.assertFalse(response['native_processing'])
        self.assertFalse((self.root/'never-created').exists())


def run(tmp,check,skip):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(ProbeTests).run(result)
    ok=check('I3 bounded read-only VT readiness: refusals, SDK drift and no processing/download claims',result.wasSuccessful(),'; '.join(t for _,t in result.errors+result.failures) or '%d fixture tests'%result.testsRun)
    if sys.platform!='darwin' or not shutil.which('swiftc') or int((platform.mac_ver()[0] or '0').split('.')[0])<26:
        skip('I3 native configuration/model readiness','requires macOS 26+/swiftc; nothing installed');return ok
    try:
        with patch.dict(os.environ,STUDIO_CACHE_DIR=os.environ.get('STUDIO_UPSCALE_TEST_CACHE',str(Path(tmp)/'probe-cache'))):
            data=U.probe()
        work=Path(tmp)/'confined';work.mkdir();cache=work/'.studio-cache'
        binary=Path(data['provenance']['helper_path']);target=cache/'native'/binary.parent.name;target.mkdir(parents=True)
        shutil.copy2(binary,target/'vt_upscale')
        p=subprocess.run(runtime.command()+['--workspace',str(work),'upscale-probe'],capture_output=True,text=True,env=dict(os.environ,STUDIO_CACHE_DIR=str(cache)),timeout=30)
        value=json.loads(p.stdout)
        valid=p.returncode==0 and value['schema']==U.SCHEMA and value['native_processing'] is False and value['downloads_requested'] is False and value['provenance']['helper_compiled'] is False
        ok &= check('I3 actual VT model/configuration probe and confined CLI (not processing)',valid,json.dumps({'model_status':data['model_status'],'model_ready':data['model_ready'],'supported_scales':data.get('supported_scales'),'configuration_created':data['configuration_created'],'helper_compiled':data['provenance']['helper_compiled'],'cli_exit':p.returncode,'cli_response':value,'stderr':p.stderr[-1000:]}))
    except (ValueError,OSError,KeyError,subprocess.TimeoutExpired) as exc:
        ok &= check('I3 actual VT model/configuration probe and confined CLI (not processing)',False,str(exc))
    return ok
