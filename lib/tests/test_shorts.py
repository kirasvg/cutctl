"""Transcript evidence, explicit selection and real vertical draft rendering."""
import json
import os
from pathlib import Path
import subprocess
import unittest

from .. import media
from .. import fsutil, runtime, scratch


class ShortsTests(scratch.TestCase):
    def test_explicit_derived_short_and_stale_source(self):
        with scratch.TemporaryDirectory(prefix='studio-shorts-') as temp:
            root = Path(temp)
            source, transcript, report = (root/name for name in ('source.mp4','transcript.json','shortlist.json'))
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=size=160x96:rate=25:duration=8',
                            '-f','lavfi','-i','sine=frequency=600:sample_rate=48000:duration=8',
                            '-c:v','libx264','-pix_fmt','yuv420p',*media.aac(),'-shortest',str(source)],
                           timeout=30,check=True)
            source_hash = fsutil.sha256_file(source)
            transcript_doc = {'time_base':'decoded_audio_local','source':{'sha256':source_hash,'audio_start_s':None},
                              'segments':[{'start_s':.5,'end_s':1.1,'text':'Earlier context'},
                                          {'start_s':2.1,'end_s':4.14,'text':'Find the RED, door!'},
                                          {'start_s':5,'end_s':6,'text':'Another thought'}]}
            transcript.write_text(json.dumps(transcript_doc))
            env = dict(os.environ,STUDIO_CACHE_DIR=str(root/'cache'))
            studio = runtime.command()+['--workspace',temp]
            def cli(*args, success=True, data=None):
                got = subprocess.run(studio+list(map(str,args)),env=env,text=True,capture_output=True,
                                     timeout=60,input=data)
                self.assertEqual(got.returncode==0,success,got.stdout+got.stderr)
                return json.loads(got.stdout)
            args = ['shorts','propose',source,'--transcript',transcript,'--query','red door','--out',report]
            result = cli(*args)
            candidate = result['candidates'][0]
            self.assertEqual(candidate['source_frames'],[27,129])
            self.assertEqual(candidate['matched_frames'],[52,104])
            self.assertEqual(result['total_matches'],1)
            self.assertTrue(candidate['needs_review'])
            cli(*args,success=False)
            planned = {'jsonrpc':'2.0','id':1,'method':'tools/call','params':{
                'name':'studio_shorts_propose','arguments':{'file':str(source),
                'transcript':str(transcript),'query':'red door','out':str(root/'mcp-plan.json')}}}
            rpc = cli('mcp',data=json.dumps(planned)+'\n')['result']
            self.assertFalse(rpc['isError'],rpc)
            self.assertEqual(json.loads(rpc['content'][0]['text']),result)
            bundle = root/'bundle'
            request = {'jsonrpc':'2.0','id':1,'method':'tools/call','params':{
              'name':'studio_shorts_select','arguments':{'file':str(source),'transcript':str(transcript),
                'proposals':str(report),'id':candidate['id'],'out':str(bundle)}}}
            result = cli('mcp',data=json.dumps(request)+'\n')['result']
            self.assertFalse(result['isError'],result)
            prepared = json.loads(result['content'][0]['text'])
            self.assertEqual(prepared['candidate'],candidate)
            path = bundle/'short.edit.json'
            edit = json.loads(path.read_bytes())
            self.assertEqual(edit['shots'][0]['in_s'],27/25)
            self.assertTrue(edit['shots'][0]['keep_audio'])
            self.assertFalse('captions' in edit)
            self.assertEqual(cli('check',path,'--json')['status'],'ok')
            movie = root/'draft.mp4'
            draft = cli('render',path,'--draft','--workers','1','--scale','.5','--out',movie)
            self.assertEqual((draft['frames'],draft['size']),(102,[270,480]))
            self.assertTrue((root/'draft_stems/location.wav').is_file())
            self.assertEqual(fsutil.sha256_file(source),source_hash)
            refused = root/'refused'
            transcript_doc['segments'][1]['text'] = 'Find the blue door.'
            transcript.write_text(json.dumps(transcript_doc))
            caught = cli('shorts','select',source,'--transcript',transcript,'--proposals',report,
                         '--id',candidate['id'],'--out',refused,success=False)
            self.assertIn('changed',caught['message'])
            self.assertFalse(refused.exists())
            transcript_doc['source']['sha256']='sha256:'+'0'*64
            transcript.write_text(json.dumps(transcript_doc))
            cli('shorts','propose',source,'--transcript',transcript,'--query','door',
                '--out',root/'stale.json',success=False)
            self.assertFalse((root/'stale.json').exists())
            print('D1 shorts fixture:',candidate['source_frames'],draft['frames'],draft['size'])


def run(tmp, check):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(ShortsTests).run(result)
    return check('D1 transcript shorts: exact phrase, stale checks, explicit selection and vertical render',
                 result.wasSuccessful(), '\n'.join(text for _,text in result.failures+result.errors))
