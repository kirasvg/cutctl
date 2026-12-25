"""H2 routing/truth/installed-only tests; no model download or human labels."""
import copy
import json
import os
import platform
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
import time
from unittest.mock import patch
from .. import scratch, transcribe as T, apple_asr as A, asr_metrics as M, native, runtime, fsutil
from .test_sound_events import wav


class H2Tests(scratch.TestCase):
    def setUp(self):
        self.temp=scratch.TemporaryDirectory(prefix='studio-h2-test-');self.root=Path(self.temp.name).resolve()
        self.source=self.root/'known.wav';wav(self.source)
        self.legacy={'language':'en','segments':[{'start_s':0,'end_s':1,'text':'hello','confidence':.9}],'notes':[]}
    def tearDown(self):self.temp.cleanup()
    def test_legacy_whisper_and_auto_language_policy(self):
        with patch.object(T,'_whisper',return_value=self.legacy) as whisper,patch.object(A,'probe') as probe:
            self.assertIs(T.run(self.source),self.legacy)
            result=T.run(self.source,asr='auto');self.assertEqual(result['backend'],'whisper');self.assertIn('explicit locale',result['fallback_reason'])
            self.assertIn('sha256',result['source']);self.assertEqual(result['time_base'],'decoded_audio_local');probe.assert_not_called()
            result=T.run(self.source,asr='apple');self.assertIn('error',result);self.assertEqual(result['backend'],'apple')
            self.assertEqual(whisper.call_count,2) # explicit Apple never silently falls back
    def test_installed_selection_and_no_midfile_fallback(self):
        ready={'status':'probe-only','ready':True,'metadata':{'resolved_locale':'en-US'}}
        missing={'status':'probe-only','ready':False,'reason':'supported-not-installed','person_action':'Person installs explicitly'}
        with patch.object(A,'probe',return_value=missing),patch.object(T,'_whisper',return_value=self.legacy) as whisper:
            result=T.run(self.source,'en-US',asr='auto');self.assertEqual(result['fallback_reason'],'supported-not-installed')
            self.assertEqual(result['whisper_language'],'en');whisper.assert_called_with(self.source,'en',False,False,())
            result=T.run(self.source,'en-US',asr='apple');self.assertEqual(result['person_action'],missing['person_action'])
            self.assertEqual(whisper.call_count,1)
        with patch.object(A,'probe',return_value=dict(missing,status='resource-busy')),patch.object(T,'_whisper') as whisper:
            self.assertIn('error',T.run(self.source,'en-US',asr='auto'));whisper.assert_not_called()
        with patch.object(A,'probe',return_value=ready),patch.object(A,'transcribe',return_value=self.legacy),patch.object(T,'_whisper') as whisper:
            self.assertEqual(T.run(self.source,'en-US',asr='auto')['backend'],'apple');whisper.assert_not_called()
        with patch.object(A,'probe',return_value=ready),patch.object(A,'transcribe',side_effect=native.Unavailable('native failed')),patch.object(T,'_whisper') as whisper:
            result=T.run(self.source,'en-US',asr='auto');self.assertEqual(result['backend'],'apple');self.assertIn('error',result);whisper.assert_not_called()
    def test_probe_never_installs_and_is_not_inference(self):
        metadata={'api_available':True,'ready':False,'resolved_locale':'en-US','asset_status':'supported-not-installed'}
        with patch.object(native,'call',return_value=({'metadata':metadata},{})) as call,patch.object(native,'save_health') as health:
            report=A.probe('en-US')
        call.assert_called_once_with('speech_native',['--probe','en-US'],30)
        self.assertEqual(report['status'],'probe-only');self.assertFalse(report['ready']);self.assertIn('guides/people.md',report['person_action'])
        self.assertEqual(health.call_args.args[1],'unavailable')
        source=(runtime.ROOT/'tools/speech_native.swift').read_text()
        for forbidden in ('AssetInventory.reserve','requestAuthorization','requestRecordPermission'):
            self.assertNotIn(forbidden,source)
        self.assertEqual(source.count('assetInstallationRequest('),1)
        self.assertIn('if args[0] == "--install-assets" {',source)
        self.assertIn('analyzer.analyzeSequence(from:file)',source);self.assertNotIn('AnalyzerInput(',source);self.assertNotIn('AsyncStream',source)
    def test_explicit_activation_reporting_and_routing(self):
        from .. import mcp
        self.assertEqual(mcp._args('studio_transcribe',{'install_assets':True,'language':'en-US'}),['transcribe','--language','en-US','--install-assets'])
        with self.assertRaises(ValueError):mcp._args('studio_transcribe',{'file':'x','install_assets':True})
        with patch.object(native,'call') as call:
            self.assertIn('error',A.install_assets('auto'));call.assert_not_called()
        metadata={'ready':True,'selected_configuration':'time-confidence','installation_seconds':1.7,
                  'executable_identity':'fixture/helper','before_configurations':[{'asset_status':'supported-not-installed'}],
                  'configurations':[{'asset_status':'installed'}]}
        with patch.object(native,'call',return_value=({'metadata':metadata},{'helper_binary_sha256':'fixture'})) as call,patch.object(native,'save_health'),patch.object(native.runtime,'cache_dir',return_value=self.root):
            result=A.install_assets('en-US')
        call.assert_called_once_with('speech_native',['--install-assets','en-US'],300)
        self.assertEqual(result['status'],'activated');self.assertEqual(result['metadata']['installation_seconds'],1.7)
        self.assertIsNone(result['model']['sha256']);self.assertTrue((self.root/'speech-activation.json').exists())

    def test_crash_signal_is_named(self):
        import signal
        from types import SimpleNamespace
        child=SimpleNamespace(returncode=-signal.SIGTRAP,communicate=lambda **kwargs:(b'',b''))
        with patch.object(native.subprocess,'Popen',return_value=child):
            with self.assertRaisesRegex(native.Unavailable,'crashed \(SIGTRAP\)'):native.execute(['fixture'],1)

    def test_corpus_runner_does_not_confuse_denied_time_wrapper_with_backend(self):
        from tools import compare_asr
        import contextlib,io
        from types import SimpleNamespace
        truth=json.loads((runtime.ROOT/'protocol/fixtures/asr/truth.json').read_text())
        report={'source':{'sha256':'sha256:'+truth['source_sha256']},'segments':[{'text':truth['text'],'start_s':0,'end_s':50}],'time_base':'decoded_audio_local','span':[0,60]}
        child=SimpleNamespace(returncode=0,communicate=lambda **kw:(json.dumps(report),''))
        out=self.root/'comparison'
        with patch.object(sys,'argv',['compare_asr','--out',str(out),'--backend','whisper']),patch.object(compare_asr.sys,'platform','darwin'),patch.object(compare_asr.subprocess,'run',return_value=SimpleNamespace(returncode=1,stderr='sysctl: Operation not permitted')),patch.object(compare_asr.subprocess,'Popen',return_value=child) as popen,contextlib.redirect_stdout(io.StringIO()):
            compare_asr.main()
        rows=json.loads((out/'comparison.json').read_text())['rows'];self.assertEqual(len(rows),3)
        for row in rows:
            self.assertEqual(row['exit_code'],0);self.assertEqual(row['score']['wer'],0)
            self.assertIsNone(row['max_process_rss_bytes']);self.assertIn('Operation not permitted',row['rss_unavailable_reason'])
        for call in popen.call_args_list:
            self.assertNotIn('/usr/bin/time',call.args[0]);self.assertNotIn('--install-assets',call.args[0])

    def test_native_mapping_confidence_and_limits(self):
        metadata={'ready':True,'metadata':{'sample_rate':16000,'channels':1,'resolved_locale':'en-US','word_time_ranges':True,'selected_configuration':'time'},'provenance':{'helper_compiled':True,'compile_seconds':2}}
        row={'start':{'value':1600,'timescale':16000},'duration':{'value':3200,'timescale':16000},'text':'hello','native_confidence':.7,'alignment':'native-attributed-run'}
        result={'metadata':{'peak_rss_bytes':42,'selected_configuration':'time','missing_attributes':['transcriptionConfidence']},'segments':[row]}
        with patch.object(native,'call',return_value=(result,{'helper_compiled':False,'compile_seconds':0})) as call,patch.object(native,'save_health'):
            report=A.transcribe(self.source,metadata,True)
            self.assertAlmostEqual(report['segments'][0]['start_s'],.1);self.assertAlmostEqual(report['segments'][0]['end_s'],.3)
            self.assertIsNone(report['segments'][0]['confidence']);self.assertEqual(report['segments'][0]['native_confidence'],.7)
            self.assertEqual(report['validation']['status'],'pending-independent-truth');self.assertTrue(report['provenance']['helper_compiled'])
            self.assertEqual(report['provenance']['compile_seconds'],2)
            self.assertEqual(call.call_args.args[1][-2:],['--configuration','time'])
            self.assertEqual(report['native']['missing_attributes'],['transcriptionConfidence'])
            with patch.object(native,'call',return_value=(dict(result,metadata={'selected_configuration':'plain'}),{})):
                with self.assertRaisesRegex(ValueError,'configuration changed'):A.transcribe(self.source,metadata,True)
            with patch.object(A.wave,'open') as wave:
                wave.return_value.__enter__.return_value.getnframes.return_value=16000*301
                with self.assertRaisesRegex(ValueError,'no silent truncation'):A.transcribe(self.source,metadata)
    def test_configuration_matrix_fallback_and_phrase_only_refusal(self):
        matrix=[{'configuration':name,'asset_status':'installed' if name=='time' else 'supported-not-installed'} for name in ('plain','time','confidence','time-confidence')]
        metadata={'api_available':True,'ready':True,'word_time_ranges':True,'resolved_locale':'en_US','installed_locales':['en_US'],
                  'selected_configuration':'time','asset_status':'installed','missing_attributes':['transcriptionConfidence'],'configurations':matrix}
        with patch.object(native,'call',return_value=({'metadata':metadata},{})),patch.object(native,'save_health'):
            report=A.probe('en-US')
        self.assertTrue(report['ready']);self.assertTrue(report['word_ready']);self.assertIsNone(report['person_action'])
        self.assertEqual(len(report['metadata']['configurations']),4)
        plain=dict(metadata,selected_configuration='plain',word_time_ranges=False,missing_attributes=['audioTimeRange','transcriptionConfidence'])
        with patch.object(native,'call',return_value=({'metadata':plain},{})),patch.object(native,'save_health'):
            report=A.probe('en-US')
        self.assertTrue(report['ready']);self.assertFalse(report['word_ready']);self.assertIsNone(report['person_action'])
        with patch.object(native,'execute') as execute:
            with self.assertRaisesRegex(ValueError,'phrase-only'):A.transcribe(self.source,report,True)
            execute.assert_not_called()
        missing=dict(metadata,ready=False,word_time_ranges=False,selected_configuration=None,asset_status='no-installed-configuration')
        with patch.object(native,'call',return_value=({'metadata':missing},{})),patch.object(native,'save_health'):
            self.assertIn('guides/people.md',A.probe('en-US')['person_action'])

    def test_metrics_known_text_and_independent_boundaries(self):
        report={'source':{'sha256':'fixture'},'time_base':'decoded_audio_local','span':[0,2],
                'segments':[{'text':'Hello','start_s':.1,'end_s':.4},{'text':'there','start_s':.5,'end_s':.8}]}
        truth={'schema':'studio.asr-truth/1','source_sha256':'fixture','actor':'tts-script','reviewer':'known generated script','text':'hello world',
               'word_boundaries_status':'pending'}
        result=M.evaluate(report,truth);self.assertEqual(result['wer'],.5);self.assertIsNone(result['boundaries']['p95_ms'])
        truth.update(actor='fixture',time_base='decoded_audio_local',word_boundaries_status='complete',word_boundaries=[{'segment_index':0,'text':'hello','start_s':.2,'end_s':.5},{'segment_index':1,'text':'world','start_s':.5,'end_s':.8}])
        result=M.evaluate(report,truth);self.assertAlmostEqual(result['boundaries']['median_ms'],100);self.assertAlmostEqual(result['boundaries']['p95_ms'],100)
        self.assertEqual(result['boundaries']['missing_or_mismatched'],1)
        saved=self.root/'report.json';reference=self.root/'truth.json';saved.write_text(json.dumps(report));reference.write_text(json.dumps(truth))
        p=subprocess.run([sys.executable,str(runtime.ROOT/'tools/check_asr.py'),str(saved),str(reference)],capture_output=True,text=True)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr);self.assertEqual(json.loads(p.stdout)['wer'],.5)
        self.assertEqual(M.tokens('नमस्ते, WORLD!'),['नमस्ते','world'])
        for change in ({'source_sha256':'other'},{'actor':'tts-script'}):
            with self.assertRaises(ValueError):M.evaluate(report,dict(truth,**change))
    def test_cli_confined_mcp_and_perceive_routing(self):
        args=['transcribe',str(self.source),'--asr','apple','--language','auto']
        p=subprocess.run(runtime.command()+args,capture_output=True,text=True);self.assertEqual(p.returncode,1,p.stdout+p.stderr)
        self.assertEqual(json.loads(p.stdout)['backend'],'apple')
        request={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_transcribe','arguments':{'file':str(self.source),'asr':'apple','language':'auto'}}}
        env=dict(os.environ,STUDIO_CACHE_DIR=str(self.root/'.studio-cache'))
        p=subprocess.run(runtime.command()+['mcp','--workspace',str(self.root)],input=json.dumps(request)+'\n',capture_output=True,text=True,env=env)
        answer=json.loads(p.stdout)['result'];self.assertTrue(answer['isError']);self.assertIn('explicit locale',answer['content'][0]['text'])
        from .. import mcp, perceive
        argv=mcp._args('studio_perceive',{'files':[str(self.source)],'out':str(self.root/'out'),'asr':'apple','language':'en-US'})
        self.assertIn('--asr',argv);self.assertIn('--language',argv)
        with patch.object(perceive,'clip',return_value={}) as clip:
            perceive.run([str(self.source)],str(self.root/'perceive'),asr='apple',language='en-US')
        self.assertEqual(clip.call_args.args[-2:],('apple','en-US'))

    def test_native_sigterm_stops_owned_helper_before_parent_exits(self):
        marker=self.root/'heartbeat'
        helper="import signal,time;from pathlib import Path;signal.signal(signal.SIGTERM,signal.SIG_IGN);p=Path(%r)\nfor i in range(100):\n p.write_text(str(i));time.sleep(.03)"%str(marker)
        parent="from lib import native;native.execute(%r,10)"%[sys.executable,'-c',helper]
        p=subprocess.Popen([sys.executable,'-c',parent],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        try:
            until=time.monotonic()+3
            while not marker.exists() and time.monotonic()<until:time.sleep(.01)
            self.assertTrue(marker.exists(),'helper failed to start')
            p.terminate();out,err=p.communicate(timeout=5)
            self.assertEqual(p.returncode,143,(out,err))
            stopped=marker.read_text();time.sleep(.2);self.assertEqual(marker.read_text(),stopped,'owned helper continued after parent termination')
        finally:
            if p.poll() is None:p.kill();p.wait()


def run(tmp,check,skip):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(H2Tests).run(result)
    ok=check('H2 installed-only routing, native clock/confidence and independent ASR metrics',result.wasSuccessful(),
             '; '.join(t for _,t in result.failures+result.errors) or '%d fixture tests passed'%result.testsRun)
    if sys.platform!='darwin' or not shutil.which('swiftc') or int((platform.mac_ver()[0] or '0').split('.')[0])<26:
        skip('H2 native ASR integration','requires existing macOS 26+/swiftc; nothing installed');return ok
    with patch.dict(os.environ,STUDIO_CACHE_DIR=os.environ.get('STUDIO_SPEECH_TEST_CACHE',str(runtime.cache_dir()))):
        p=A.probe('en-US')
        policy,_=native.call('speech_native',['--selftest-selection'],15)
        ok &= check('R11 compiled configuration policy: all installed subsets and pinned selection',policy.get('status')=='fixture-policy' and policy.get('cases')==18,json.dumps(policy))
        ok &= check('H2 actual installed-only Apple probe (not inference)',p['status']=='probe-only',json.dumps(p))
        # Never silently turn an unavailable model into a passed inference test.
        if not p['ready']:
            skip('H2 native speech accuracy/latency','Apple en-US not ready here: '+str(p['reason'])+'; no asset installation requested')
        else:
            source=Path(tmp)/'native-known-speech.wav'
            native.execute(['ffmpeg','-v','error','-f','lavfi','-i','sine=frequency=440:sample_rate=16000:duration=1','-ac','1',str(source)],10)
            fixture=runtime.ROOT/'protocol/fixtures/asr/librispeech-60s.wav'
            if fixture.is_file():source=fixture
            # Inference proves file transport; published corpus WER is separate. Dataset
            # WER is scored separately; invented TTS/time alignment is not truth.
            try:
                actual=A.transcribe(source,p,p['word_ready'])
                ok &= check('R17 actual ready Apple file inference (not accuracy)',actual['native'].get('transport')=='SpeechAnalyzer.analyzeSequence(from: AVAudioFile)',json.dumps({'segments':len(actual['segments']),'native':actual['native']}))
            except (OSError,ValueError) as exc:
                ok &= check('R17 actual ready Apple file inference (not accuracy)',False,str(exc))
            skip('H2 native speech accuracy/latency','labelled corpus comparison is a separate explicit benchmark')
    return ok
