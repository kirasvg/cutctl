"""H1 synthetic clock/scorer controls; never substitute agent labels for a person."""
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch
import wave
import io
from contextlib import redirect_stdout
import numpy as np
from .. import scratch, sound_events as S, native, runtime


def example():
    return {'schema':S.SCHEMA,'source':{'sha256':'sha256:'+'1'*64},'time_base':'decoded_audio_local','span':[0,4],
            'curated_labels':['speech','music'],'threshold':.5,'windows':[
                {'start_s':0,'end_s':2,'scores':[{'label':'speech','score':.8}]},
                {'start_s':1,'end_s':3,'scores':[{'label':'speech','score':.8}]}]}

def labels(report):
    return dict(S.template(report),status='complete',actor='fixture',reviewer='synthetic-reference',reviewed_labels=['speech'],reviewed_spans=[[0,4]],events=[{'label':'speech','start_s':1,'end_s':4}])


def wav(path,seconds=6):
    x=np.zeros(48000*seconds,np.int16);x[48000:96000]=np.random.RandomState(7).randint(-8000,8000,48000)
    with wave.open(str(path),'wb') as f:f.setnchannels(1);f.setsampwidth(2);f.setframerate(48000);f.writeframes(x.tobytes())


class SoundEventTests(scratch.TestCase):
    def setUp(self):self.temp=scratch.TemporaryDirectory(prefix='studio-sound-event-test-');self.root=Path(self.temp.name).resolve()
    def tearDown(self):self.temp.cleanup()
    def test_pending_is_not_empty_negative_truth_and_schema(self):
        import jsonschema
        report=example();template=S.template(report);self.assertIsNone(template['actor']);self.assertIsNone(S.score(report,template)['metrics'])
        jsonschema.validate(template,json.loads((runtime.ROOT/'schemas'/'sound-labels.schema.json').read_text()))
        truth=labels(report);truth['reviewed_spans']=[]
        with self.assertRaises(ValueError):S.score(report,truth)
    def test_temporal_precision_recall_unions_and_reviewed_coverage(self):
        report=example();truth=labels(report);result=S.score(report,truth);metrics=result['metrics']['speech']
        self.assertEqual([metrics[k] for k in ('tp_seconds','fp_seconds','fn_seconds')],[2,1,1]);self.assertAlmostEqual(metrics['temporal_precision'],2/3);self.assertAlmostEqual(metrics['temporal_recall'],2/3)
        self.assertEqual(result['evidence'],'fixture');self.assertEqual(result['unscored_labels'],['music'])
        truth['reviewed_spans']=[[1,2],[1.5,3]];result=S.score(report,truth)
        self.assertEqual(result['reviewed_seconds'],2);self.assertEqual(result['metrics']['speech']['temporal_precision'],1)
    def test_bad_source_clock_labels_ranges_and_scores_refuse(self):
        report=example();truth=labels(report)
        for key,value in [('source_sha256','different'),('time_base','video'),('reviewed_labels',['unknown']),('reviewed_spans',[[-1,2]]),('actor',None)]:
            with self.assertRaises(ValueError):S.score(report,dict(truth,**{key:value}))
        report['windows'][0]['scores'][0]['score']=float('nan')
        with self.assertRaises(ValueError):S.score(report,truth)
    def test_energy_clock_and_explicit_uncovered_unknown(self):
        path=self.root/'known.wav';wav(path)
        energy=S.energy(path,0);self.assertEqual(energy['silent_ranges'],[[0,1],[2,6]])
        data={'metadata':{'window_s':3,'overlap':.5,'curated_labels':['speech']},'windows':[
            {'start':{'value':0,'timescale':48000},'duration':{'value':144000,'timescale':48000},'scores':[{'label':'speech','score':.01}],'top':[{'label':'water','score':.8}]}]}
        with patch.object(native,'call',return_value=(data,{'synthetic_fixture':True})),patch.object(native,'save_health'):
            report=S.analyze(path,duration=4)
        self.assertEqual(report['status'],'partial');self.assertEqual(report['uncovered_ranges'],[[3,4]])
        self.assertTrue(report['windows'][0]['unknown']);self.assertEqual(report['windows'][0]['candidates'],[])
        self.assertIsNone(report['label_validation']['precision']);self.assertEqual(report['source']['audio_start_s'],0)
        with patch.object(native,'call',return_value=(data,{'synthetic_fixture':True})),patch.object(native,'save_health'):
            shifted=S.analyze(path,start=1.5,duration=4)
        self.assertEqual(shifted['span'],[1.5,5.5]);self.assertEqual(shifted['uncovered_ranges'],[[4.5,5.5]])
        self.assertEqual([shifted['windows'][0][k] for k in ('start_s','end_s')],[1.5,4.5])
        self.assertEqual(shifted['windows'][0]['native_range']['start']['value'],0) # offset is applied exactly once
    def test_cli_and_confined_mcp_scorer(self):
        report=example();truth=labels(report);a=self.root/'report.json';b=self.root/'labels.json';a.write_text(json.dumps(report));b.write_text(json.dumps(truth))
        command=runtime.command()+['sound-events-score',str(a),'--labels',str(b)]
        p=subprocess.run(command,capture_output=True,text=True);self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertAlmostEqual(json.loads(p.stdout)['metrics']['speech']['temporal_recall'],2/3)
        request={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_sound_events_score','arguments':{'file':str(a),'labels':str(b)}}}
        p=subprocess.run(runtime.command()+['mcp','--workspace',str(self.root)],input=json.dumps(request)+'\n',capture_output=True,text=True,env=dict(os.environ,STUDIO_CACHE_DIR=str(self.root/'.studio-cache')))
        answer=json.loads(p.stdout);self.assertIn('result',answer,p.stdout+p.stderr)
        result=answer['result'];self.assertFalse(result['isError'],result);self.assertEqual(json.loads(result['content'][0]['text'])['evidence'],'fixture')

    def test_saved_report_summary_and_tail_clock(self):
        from .. import cli
        path=self.root/'known.wav';wav(path)
        row={'start':{'value':0,'timescale':48000},'duration':{'value':144000,'timescale':48000},'scores':[{'label':'speech','score':.8}],'top':[]}
        data={'metadata':{'window_s':3,'overlap':.5,'curated_labels':['speech'],'labels':['unused']*300},'windows':[row,dict(row,input_start_frame=48000,alignment='span_end',overlapping=True)]}
        with patch.object(native,'call',return_value=(data,{'helper_compiled':False,'compile_seconds':0})),patch.object(native,'save_health'):
            report=S.analyze(path,start=.5,duration=4)
        self.assertEqual(report['uncovered_ranges'],[]);self.assertNotIn('labels',report['native'])
        tail=report['windows'][-1];self.assertEqual([tail['start_s'],tail['end_s']],[1.5,4.5]);self.assertTrue(tail['overlapping'])
        self.assertEqual(tail['native_range']['input_start_frame'],48000)
        out=self.root/'events.json';stream=io.StringIO()
        with patch.object(S,'analyze',return_value=report),redirect_stdout(stream):
            code=cli.main(['sound-events',str(path),'--out',str(out)])
        self.assertEqual(code,0);brief=json.loads(stream.getvalue());self.assertEqual(brief['windows'],2)
        self.assertEqual(brief['candidate_windows'],{'speech':2});self.assertEqual(brief['path'],str(out))
        self.assertNotIn('native',brief);self.assertLess(len(stream.getvalue()),1000)
        self.assertEqual(json.loads(out.read_text()),report) # saved data remains complete

    def test_compile_telemetry_cache_hit_and_heavy_lease(self):
        tools=self.root/'tools';tools.mkdir();(tools/'sound_events.swift').write_text('// fixture')
        def execute(argv,timeout):
            if '--version' in argv:return b'fixture compiler',.01
            Path(argv[-1]).write_bytes(b'fixture binary');return b'',12.25
        with patch.dict(os.environ,STUDIO_CACHE_DIR=str(self.root/'cache')),patch.object(runtime,'ROOT',self.root),patch.object(native.sys,'platform','darwin'),patch.object(native.shutil,'which',return_value='/fixture/swiftc'),patch.object(native,'execute',side_effect=execute):
            _,cold=native.build('sound_events');_,warm=native.build('sound_events')
            self.assertTrue(cold['helper_compiled']);self.assertEqual(cold['compile_seconds'],12.25)
            self.assertFalse(warm['helper_compiled']);self.assertEqual(warm['compile_seconds'],0)
            with native.heavy_job():
                with self.assertRaisesRegex(native.Unavailable,'heavy job already running'):native.build('sound_events')
            self.assertFalse(native.build('sound_events')[1]['helper_compiled']) # released


def integration(tmp,check,skip=None):
    if sys.platform!='darwin' or not shutil.which('swiftc'):
        if skip:skip('SoundAnalysis native integration','requires existing macOS/swiftc; no install attempted')
        return True
    # Reuse an explicitly configured runtime compiler cache; other data is owned scratch.
    with patch.dict(os.environ,STUDIO_CACHE_DIR=os.environ.get('STUDIO_NATIVE_TEST_CACHE',str(Path(tmp)/'native-cache'))):
        try:
            result=S.health_probe()
            return check('SoundAnalysis native integration: synthetic sample/window clock',True,json.dumps(result))
        except (OSError,ValueError) as exc:
            return check('SoundAnalysis native integration: synthetic sample/window clock',False,str(exc))


def run(tmp,check,skip=None):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(SoundEventTests).run(result)
    ok=check('H1 sound events: pending person labels, exact temporal scoring and bounded observations',result.wasSuccessful(),'; '.join(t for _,t in result.failures+result.errors) or '%d synthetic tests passed; real P/R pending'%result.testsRun)
    return integration(tmp,check,skip) and ok
