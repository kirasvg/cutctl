"""Decoded camera alignment, explicit switching and continuous primary audio."""
import json
import os
from pathlib import Path
import subprocess
import unittest
import wave

import numpy as np

from .. import fsutil, multicam, runtime, scratch


class MulticamTests(scratch.TestCase):
    def test_ambiguous_periodic_audio_refuses(self):
        tone = np.sin(np.arange(multicam.WINDOW+2*multicam.SEARCH)*2*np.pi/80)
        with self.assertRaisesRegex(ValueError, 'Ambiguous'):
            multicam.correlate(tone[:multicam.WINDOW],tone)

    def test_two_camera_draft(self):
        with scratch.TemporaryDirectory(prefix='studio-multicam-') as tmp:
            root = Path(tmp)
            rng = np.random.default_rng(61)
            samples = np.clip(rng.normal(0,2600,48000*12),-10000,10000).astype('<i2')
            def camera(name, sound, tint):
                wav = root/f'{name}.wav'
                with wave.open(str(wav),'wb') as file:
                    file.setparams((1,2,48000,0,'NONE',''))
                    file.writeframes(sound.tobytes())
                video = root/f'{name}.mov'
                levels = np.array([[i%120+40,*tint] for i in range(300)],np.uint8)
                raw = np.broadcast_to(levels[:,None,None,:],(300,64,96,3)).tobytes()
                subprocess.run(['ffmpeg','-v','error','-f','rawvideo','-pix_fmt','rgb24','-s','96x64',
                                '-r','25','-i','-','-i',str(wav),'-c:v','libx264','-pix_fmt','yuv420p',
                                '-c:a','pcm_s16le','-shortest',str(video)],input=raw,check=True,timeout=30)
                return video
            a = camera('a',samples,[100,40])
            b_audio = np.concatenate([np.zeros(19200,dtype='<i2'),samples[:-19200]])
            b = camera('b',b_audio,[40,150])
            hashes = [fsutil.sha256_file(p) for p in (a,b)]
            env = dict(os.environ,STUDIO_CACHE_DIR=str(root/'cache'))
            studio = runtime.command()+['--workspace',tmp]
            def cli(*args, okay=True, data=None):
                proc = subprocess.run(studio+list(map(str,args)),env=env,input=data,text=True,
                                      capture_output=True,timeout=65)
                self.assertEqual(proc.returncode==0,okay,proc.stdout+proc.stderr)
                return json.loads(proc.stdout)
            sync = root/'sync.json'
            result = cli('multicam','sync',a,b,'--start-frame',0,'--end-frame',250,'--out',sync)
            self.assertEqual(result['b_minus_a_frames'],10)
            self.assertEqual([x['b_minus_a_samples'] for x in result['windows']],[3200,3200,3200])
            request = {'jsonrpc':'2.0','id':1,'method':'tools/call','params':{
                'name':'studio_multicam_sync','arguments':dict(camera_a=str(a),camera_b=str(b),
                        start_frame=0,end_frame=250,out=str(root/'mcp-sync.json'))}}
            sync_rpc = cli('mcp',data=json.dumps(request)+'\n')['result']
            self.assertFalse(sync_rpc['isError'],sync_rpc)
            self.assertEqual(json.loads(sync_rpc['content'][0]['text']), result)
            cuts = root/'cuts.json'
            cuts.write_text(json.dumps([{'camera':'a','at_frame':0},{'camera':'b','at_frame':75},
                                        {'camera':'a','at_frame':165}]))
            bundle = root/'bundle'
            request = {'jsonrpc':'2.0','id':1,'method':'tools/call','params':{
                'name':'studio_multicam_cut','arguments':dict(camera_a=str(a),camera_b=str(b),
                        sync_report=str(sync),cuts=str(cuts),out=str(bundle))}}
            rpc = cli('mcp',data=json.dumps(request)+'\n')['result']
            self.assertFalse(rpc['isError'],rpc)
            edit = bundle/'multicam.edit.json'
            document = json.loads(edit.read_bytes())
            self.assertEqual([(row['source'],round(row['in_s']*25),row['frames']) for row in document['shots']],
                             [('a',0,75),('b',85,90),('a',165,85)])
            self.assertEqual(len(document['audio']['clips']),1)
            self.assertEqual(cli('check',edit,'--json')['status'],'ok')
            movie = root/'draft.mp4'
            draft = cli('render',edit,'--draft','--workers',1,'--scale','.25','--out',movie)
            self.assertEqual(draft['frames'],250)
            video = subprocess.check_output(['ffmpeg','-v','error','-i',str(movie),'-f','rawvideo',
                                            '-pix_fmt','rgb24','-'],timeout=25)
            check = np.frombuffer(video,np.uint8).reshape(250,draft['size'][1],draft['size'][0],3)
            expected = np.array([[114,100,40],[125,40,150],[94,40,150],[85,100,40]])
            error = np.abs(check[[74,75,164,165],20,20].astype(int)-expected).max()
            self.assertLessEqual(error,5)
            with wave.open(str(root/'draft_stems/location.wav'),'rb') as stem:
                self.assertEqual(stem.getnframes(),480000)
                audio = np.frombuffer(stem.readframes(480000),'<i2').reshape(-1,2)
            correlation = np.corrcoef(audio[1000:-1000,0],samples[1000:479000])[0,1]
            self.assertGreater(correlation,.95)
            self.assertEqual(hashes,[fsutil.sha256_file(p) for p in (a,b)])
            stale = json.loads(sync.read_bytes())
            stale['b_minus_a_frames'] = 11
            sync.write_text(json.dumps(stale))
            refuse = cli('multicam','cut',a,b,'--sync-report',sync,'--cuts',cuts,
                         '--out',root/'refused',okay=False)
            self.assertIn('changed',refuse['message'])
            self.assertFalse((root/'refused').exists())
            drifted = b_audio.copy()
            drifted[6*48000:] = b_audio[6*48000-1920:-1920]
            drift = camera('drift',drifted,[130,70])
            rejection = cli('multicam','sync',a,drift,'--start-frame',0,'--end-frame',250,
                            '--out',root/'drift.json',okay=False)
            self.assertIn('drift',rejection['message'])
            self.assertFalse((root/'drift.json').exists())
            print('D1 multicam evidence:',result['windows'],'picture max code error',error,
                  'location samples',len(audio),'primary correlation',correlation)


def run(tmp, check):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(MulticamTests).run(result)
    return check('D1 multicam sync and rendered explicit cuts with continuous primary audio',
                 result.wasSuccessful(),'\n'.join(text for _,text in result.failures+result.errors))
