"""K4a DSP contracts independently measured before loudness mastering."""
import copy
import json
import math
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
import numpy as np
from .. import busfx as B, scratch, runtime, sound, media, fsutil


METRICS={}


def buses(x):
    return {'score':np.column_stack([x,x]).astype(np.float32),'sfx':np.zeros((len(x),2),np.float32),'location':np.zeros((len(x),2),np.float32)}


class BusTests(scratch.TestCase):
    def setUp(self):
        self.temp=scratch.TemporaryDirectory(prefix='studio-busfx-test-');self.root=Path(self.temp.name).resolve()
        self.env=patch.dict(os.environ,STUDIO_CACHE_DIR=str(self.root/'.studio-cache'));self.env.start()
    def tearDown(self):self.env.stop();self.temp.cleanup()
    def test_strict_config_and_noop_identity(self):
        x=buses(np.zeros(480));before=x['score'].tobytes()
        with patch.object(B.native,'execute',side_effect=AssertionError('No-op ran FFmpeg')):
            self.assertIs(B.apply(x,None),x);self.assertIs(B.apply(x,{}),x);self.assertIs(B.apply(x,{'score':[]}),x)
        self.assertEqual(x['score'].tobytes(),before)
        for config in ([],None,{'other':[]},{'score':{}},{'score':[{'type':'unknown'}]},
                       {'score':[{'type':'eq','gain_db':True}]},{'score':[{'type':'eq','q':float('nan')}]},
                       {'score':[{'type':'compressor','ratio':21}]},{'score':[{'type':'limiter','lookahead_ms':0}]},
                       {'score':[{'type':'eq','gain_db':{'from':0,'to':1}}]}):
            with self.assertRaises((ValueError,TypeError)):B.normalize(config)
        with self.assertRaises(ValueError):B.normalize({'score':[{'type':'eq'}]},301)
        with self.assertRaises(ValueError):B.apply(x,{'score':[{'type':'eq'}]},block_frames=240001)
    def test_eq_response_silence_and_channel_safety(self):
        t=np.arange(48000)/48000;x=.1*np.sin(2*np.pi*1000*t);st=buses(x);other=st['sfx']
        result=B.apply(st,{'score':[{'type':'eq','gain_db':6}]})
        gain=20*np.log10(np.sqrt(np.mean(result['score'][12000:,0]**2))/np.sqrt(np.mean(x[12000:]**2)))
        METRICS['eq_1khz_gain_db']=float(gain)
        self.assertAlmostEqual(gain,6,delta=.01);self.assertIs(result['sfx'],other)
        np.testing.assert_array_equal(result['score'][:,0],result['score'][:,1])
        silence=B.apply(buses(np.zeros(5000)),{'score':[{'type':'eq','gain_db':12},{'type':'compressor'},{'type':'limiter'}]})
        self.assertEqual(float(np.abs(silence['score']).max()),0)
        anti=buses(x);anti['score'][:,1]*=-1
        anti=B.apply(anti,{'score':[{'type':'compressor'},{'type':'limiter'}]})
        self.assertLessEqual(float(np.abs(anti['score'].sum(axis=1)).max()),1e-7)

    def test_deesser_band_selectivity_and_fft_timing(self):
        t=np.arange(48000)/48000
        gains=[]
        for frequency in (400,7000):
            tone=.1*np.sin(2*np.pi*frequency*t)
            result=B.apply(buses(tone),{'score':[{'type':'deesser','intensity':1}]})['score']
            gains.append(float(20*np.log10(np.linalg.norm(result[12000:,0])/np.linalg.norm(tone[12000:]))))
        self.assertGreater(gains[0],-.2)
        self.assertLess(gains[1],-6)
        impulse=np.zeros(18000,np.float32);impulse[2000]=impulse[-100]=.5
        cfg={'score':[{'type':'denoise'}]}
        a=B.apply(buses(impulse),cfg,block_frames=257)
        b=B.apply(buses(impulse),cfg,block_frames=8192)
        np.testing.assert_array_equal(a['score'],b['score'])
        self.assertEqual(len(a['score']),len(impulse))
        self.assertEqual(int(np.argmax(a['score'][:15000,0])),2000)
        self.assertEqual(int(np.argmax(a['score'][15000:,0]))+15000,17900)
        self.assertEqual(a.dsp_report['buses']['score']['fft_compensated_samples'],1200)
        for chain in ([{'type':'denoise'}]*2,[{'type':'denoise','smoothing_bins':.5}],
                      [{'type':'deesser','intensity':True}]):
            with self.assertRaises(ValueError):B.normalize({'location':chain})
        st=buses(impulse)
        with patch.object(B,'FFT_DELAY',1199),self.assertRaisesRegex(ValueError,'FFT timing probe'):
            B.apply(st,cfg)
        np.testing.assert_array_equal(st['score'][:,0],impulse)
        METRICS['cleanup']={'gain_400hz_db':gains[0],'gain_7khz_db':gains[1],
                            'fft_delay_samples':1200,'length_and_impulse_timing_preserved':True}
    def test_gate_transfer_stereo_envelope_alignment_partition_and_refusal(self):
        effect={'type':'gate','threshold_db':-30,'range_db':-24,'ratio':4,'knee_db':0,'attack_ms':10,'release_ms':100}
        config={'score':[effect]};x=np.r_[np.full(48000,.001),np.full(48000,.1),np.full(48000,.001)].astype(np.float32)
        a=B.apply(buses(x),config,block_frames=257)['score'];b=B.apply(buses(x),config,block_frames=48000)['score'];self.assertEqual(a.tobytes(),b.tobytes())
        low=float(a[24000:48000,0].mean());high=float(a[72000:96000,0].mean());tail=float(a[120000:144000,0].mean())
        self.assertAlmostEqual(20*np.log10(low/.001),-24,delta=.01);self.assertAlmostEqual(high,.1,delta=.00001);self.assertAlmostEqual(tail,low,delta=.0000001)
        gain=a[:,0]/x;self.assertLess(gain[48000],.1);self.assertGreater(gain[52800],.999);self.assertGreater(gain[96000],.99);self.assertLess(gain[120000],.064)
        # The loudest channel controls BOTH channels: a quiet right channel must remain audible.
        st=buses(np.full(48000,.1,np.float32));st['score'][:,1]=.001;linked=B.apply(st,config)['score']
        self.assertAlmostEqual(float(linked[24000:,1].mean()),.001,delta=1e-7)
        impulse=np.zeros(9600,np.float32);impulse[2400]=.1;out=B.apply(buses(impulse),config)['score'][:,0]
        self.assertEqual(np.flatnonzero(out).tolist(),[2400]);self.assertEqual(len(out),9600)
        silent=B.apply(buses(np.zeros(4800,np.float32)),config)['score'];self.assertFalse(np.any(silent))
        for key,value in (('range_db',1),('threshold_db',-81),('attack_ms',0),('ratio',21),('knee_db',19),('release_ms',float('nan'))):
            with self.assertRaises(ValueError):B.normalize({'location':[dict(effect,**{key:value})]})
        with self.assertRaises(ValueError):B.normalize({'location':[dict(effect,sidechain='score')]})
        graph=B.filters(B.normalize(config)['score']);self.assertIn('detection=peak:link=maximum',graph);self.assertIn('makeup=1',graph)
        METRICS['gate']={'floor_gain_db':float(20*np.log10(low/.001)),'above_threshold_gain_db':float(20*np.log10(high/.1)),'after_release_gain_db':float(20*np.log10(tail/.001)),'no_sample_shift':True,'partition_byte_exact':True,'maximum_stereo_link':True}

    def test_resource_nonfinite_and_bad_output_refuse_without_bus_publication(self):
        from types import SimpleNamespace
        st=buses(np.ones(480)*.1);original=st['score'].tobytes();config={'score':[{'type':'eq','gain_db':6}]}
        with patch.object(B.os,'statvfs',return_value=SimpleNamespace(f_bavail=1,f_frsize=1,f_bsize=1)):
            with self.assertRaisesRegex(ValueError,'scratch space'):B.apply(st,config)
        self.assertEqual(st['score'].tobytes(),original)
        def incomplete(argv,timeout):
            if '-version' in argv:return b'fixture FFmpeg',0
            Path(argv[-1]).write_bytes(b'bad');return b'',0
        with patch.object(B.native,'execute',side_effect=incomplete):
            with self.assertRaisesRegex(ValueError,'sample count'):B.apply(st,config)
        self.assertEqual(st['score'].tobytes(),original);self.assertEqual(B.health()['status'],'not-probed')
        st['score'][0,0]=np.nan;original=st['score'].tobytes()
        with self.assertRaisesRegex(ValueError,'Nonfinite input'):B.apply(st,config)
        self.assertEqual(st['score'].tobytes(),original)
    def test_compressor_steady_transfer_and_attack(self):
        # DC avoids detector/crest-factor ambiguity; no master normalization here.
        for db in (-30,-10):
            amp=10**(db/20);st=buses(np.full(48000,amp))
            out=B.apply(st,{'score':[{'type':'compressor','threshold_db':-20,'ratio':4,'attack_ms':5,'release_ms':100}]})['score'][:,0]
            observed=20*np.log10(float(np.mean(out[24000:])))
            expected=db if db<=-20 else -20+(db+20)/4
            METRICS['compressor_'+str(db)+'_db']=float(observed)
            self.assertAlmostEqual(observed,expected,delta=.03)
            if db>-20:self.assertGreater(out[0],out[-1]) # attack is not an instantaneous ceiling
    def test_limiter_latency_linking_and_block_partition(self):
        x=np.zeros(60000,np.float32);x[500:10000]=.9;x[30000]=1;x[-1]=1
        first=buses(x);first['score'][:,1]*=.1
        config={'score':[{'type':'limiter','ceiling_db':-6,'lookahead_ms':5,'release_ms':50}]}
        a=B.apply(copy.deepcopy(first),config,block_frames=11999)['score']
        b=B.apply(copy.deepcopy(first),config,block_frames=240000)['score']
        np.testing.assert_array_equal(a,b);self.assertEqual(a.shape,first['score'].shape)
        self.assertLessEqual(float(np.abs(a).max()),10**(-6/20)+1e-6)
        np.testing.assert_allclose(a[:,1],a[:,0]*.1,atol=1e-7)
        impulse=buses(np.r_[np.zeros(1000),1.,np.zeros(5000)])
        out=B.apply(impulse,config)['score'][:,0]
        self.assertEqual(int(np.argmax(np.abs(out))),1000)
        self.assertGreater(abs(a[-1,0]),.1) # final input sample was not discarded by lookahead
    def test_true_peak_is_measured_not_promised_sample_ceiling(self):
        t=np.arange(48000)/48000;x=.9*np.sin(2*np.pi*12000*t+np.pi/4)
        result=B.apply(buses(x),{'score':[{'type':'limiter','ceiling_db':-6}]})
        file=self.root/'limited.wav';sound.write_wav(str(file),result['score'])
        measured=media.loudness(str(file))
        self.assertLessEqual(float(np.abs(result['score']).max()),10**(-6/20)+1e-6)
        METRICS['sample_limiter_true_peak_db']=measured['true_peak_db']
        self.assertGreater(measured['true_peak_db'],-5) # an honest regression against claiming -6 dBTP
    def test_default_build_and_real_cli_schema_stems(self):
        from .. import spec, schema, interchange
        import jsonschema
        tone=.1*np.sin(2*np.pi*1000*np.arange(48000)/48000)
        file=self.root/'tone.wav';sound.write_wav(str(file),buses(tone)['score'])
        doc={'canvas':{'width':64,'height':64,'fps':25},'profile':'neutral','sources':{},
             'shots':[{'name':'test','frames':5,'background':{'color':'#243548'}},
                      {'name':'second','frames':5,'background':{'color':'#344558'}}],
             'audio':{'music':{'file':str(file)},'target_lufs':-14}}
        legacy=sound.build(copy.deepcopy(doc),doc['shots']);empty=copy.deepcopy(doc);empty['audio']['bus_fx']={}
        identical=sound.build(empty,empty['shots'])
        for name in B.BUSES:self.assertEqual(legacy[name].tobytes(),identical[name].tobytes())
        self.assertFalse(hasattr(identical,'dsp_report'))
        effect=copy.deepcopy(doc);effect['audio']['bus_fx']={'score':[{'type':'eq','gain_db':6},{'type':'compressor'},{'type':'gate'},{'type':'limiter'}]}
        jsonschema.validate(effect['audio']['bus_fx'],B.schema())
        self.assertEqual(schema.build(shared=False)['properties']['audio']['properties']['bus_fx'],B.schema())
        bad=copy.deepcopy(effect);bad['audio']['bus_fx']['score'][0]['gain_db']=100
        invalid=self.root/'bad.edit.json';invalid.write_text(json.dumps(bad))
        checked=subprocess.run(runtime.command()+['check',str(invalid)],capture_output=True,text=True)
        self.assertEqual(checked.returncode,1);self.assertIn('bus_fx',checked.stdout+checked.stderr)
        edit=self.root/'test.edit.json';edit.write_text(json.dumps(effect));out=self.root/'out.mp4'
        p=subprocess.run(runtime.command()+['render',str(edit),'--draft','--out',str(out)],capture_output=True,text=True)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        meta=json.loads((self.root/'out_stems/bus-dsp.json').read_text())
        self.assertIn('gate',[p['type'] for p in meta['buses']['score']['effects']]);self.assertEqual(meta['stage'],'post-source-duck / pre-master');self.assertEqual(meta['frames'],19200)
        self.assertEqual(meta['master_target_lufs'],-14);self.assertTrue(out.is_file())
        self.assertLessEqual(media.loudness(str(self.root/'out_stems/mix.wav'))['true_peak_db'],-1)
        self.assertLessEqual(media.loudness(str(out))['true_peak_db'],-1)
        p=subprocess.run(runtime.command()+['render',str(edit),'--draft','--shots','2-2','--out',str(self.root/'partial.mp4')],capture_output=True,text=True)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        partial=json.loads((self.root/'partial_stems/bus-dsp.json').read_text())
        self.assertEqual(partial['frames'],19200);self.assertEqual(partial['rendered_sample_range'],[9600,19200])
        edit.write_text(json.dumps(doc))
        p=subprocess.run(runtime.command()+['render',str(edit),'--draft','--out',str(out)],capture_output=True,text=True)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertFalse((self.root/'out_stems/bus-dsp.json').exists(),'stale DSP metadata survived a bypass render')
        # The source-linked executor must not silently drop newly declared processing.
        unsupported=copy.deepcopy(effect);unsupported['audio']={'bus_fx':effect['audio']['bus_fx']}
        with self.assertRaisesRegex(interchange.Unsupported,'Unsupported audio bus'):interchange.studio_model(unsupported,self.root)
        (self.root/'measurements.json').write_text(json.dumps(meta,indent=2))


def run(tmp,check):
    result=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(BusTests).run(result)
    return check('K4a/K4b bus DSP: gate/transfer/latency/linking/partition/true-peak and CLI/default contracts',result.wasSuccessful(),
                 '; '.join(t for _,t in result.failures+result.errors) or '%d fixture tests passed; '%result.testsRun+json.dumps(METRICS,sort_keys=True))
