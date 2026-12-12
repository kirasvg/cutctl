"""Synthetic producer-report fixtures; no native label accuracy or real-footage truth."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[2]
from .. import scratch
from .. import observation_index as I


class Tests(scratch.TestCase):
    def setUp(self):
        self.tmp=scratch.TemporaryDirectory(prefix='studio-a0-test-');self.root=Path(self.tmp.name).resolve()
        self.source=self.root/'source.bin';self.source.write_bytes(b'deterministic synthetic source bytes\n')
        self.report=self.root/'events.json'
        self.data={'schema':'studio.sound-events/1','status':'ok','time_base':'decoded_audio_local',
                   'source':{'path':str(self.source),'sha256':I.digest(self.source.read_bytes()),'audio_start_s':1.25},
                   'span':[0,6],'threshold':.5,'curated_labels':['speech','laughter'],'uncovered_ranges':[],
                   'native':{'fixture':True},'provenance':{'fixture':'not actual SoundAnalysis inference'},
                   'windows':[{'start_s':a,'end_s':b,'scores':[{'label':'speech','score':x},{'label':'laughter','score':y}]}
                              for a,b,x,y in ((0,3,.8,.2),(3,6,.3,.9),(2,5,.6,.4))]}
        self.save()
    def tearDown(self):self.tmp.cleanup()
    def save(self):self.report.write_text(json.dumps(self.data))
    def built(self,name='out'):
        result=I.build([self.report],self.root/name)
        return Path(result['path']),result['revision']
    def test_literal_filters_halfopen_time_clock_and_limit(self):
        path,rev=self.built();r=I.query(path,rev,'speech',3,6)
        self.assertEqual(r['total_matches'],1);hit=r['matches'][0]
        self.assertEqual((hit['start_s'],hit['end_s'],hit['model_score']),(2,5,.6))
        self.assertEqual(hit['source_pts_range'],[3.25,6.25]);self.assertEqual(hit['time_base'],'decoded_audio_local')
        self.assertEqual(hit['source_sha256'],I.digest(self.source.read_bytes()))
        self.assertTrue(hit['id'].startswith('obs_'));self.assertEqual(len(hit['id']),68)
        limited=I.query(path,rev,limit=1);self.assertEqual(limited['total_matches'],3);self.assertTrue(limited['truncated'])
        self.assertEqual(I.query(path,rev,'speech',5,6)['total_matches'],0)
        self.assertEqual(path.stat().st_mode & 0o777,0o600)
    def test_deterministic_copy_duplicate_and_unknown_origin(self):
        a,revision=self.built('a');b,other=self.built('b');self.assertEqual(a.read_bytes(),b.read_bytes());self.assertEqual(revision,other)
        alias=self.root/'copy.json';alias.write_bytes(self.report.read_bytes())
        value=I.create([self.report,alias]);self.assertEqual(len(value['reports']),1);self.assertEqual(len(value['rows']),6)
        self.data['source']['audio_start_s']=None;self.data['uncovered_ranges']=[[5.5,6]];self.save()
        p,rev=self.built('c');r=I.query(p,rev)
        self.assertTrue(all(x['source_pts_range'] is None for x in r['matches']))
        self.assertEqual(r['uncovered_ranges_by_report'][0]['ranges'],[[5.5,6]])
    def test_source_report_and_index_stale_no_write(self):
        path,rev=self.built();before=path.read_bytes();original=self.source.read_bytes()
        self.source.write_bytes(original+b'new')
        with self.assertRaisesRegex(ValueError,'stale source'):I.query(path,rev)
        self.source.write_bytes(original);self.data['provenance']['new']='changed';self.save()
        with self.assertRaisesRegex(ValueError,'report revision'):I.query(path,rev)
        self.assertEqual(path.read_bytes(),before)
        with self.assertRaisesRegex(ValueError,'revision conflict'):I.query(path,'sha256:'+'0'*64)
    def test_forged_rows_even_with_new_expected_revision_refuse(self):
        path,rev=self.built();d=json.loads(path.read_bytes());d['rows'][0]['model_score']=1;path.write_bytes(I.raw_json(d))
        with self.assertRaisesRegex(ValueError,'contents differ'):I.query(path,I.digest(path.read_bytes()))
    def test_legacy_malformed_rows_queries_and_no_clobber(self):
        path,rev=self.built();before=path.read_bytes()
        for kwargs in ({'label':'red shirt'},{'limit':True},{'limit':101},{'start':float('nan')},{'start':2,'end':2},{'min_score':2}):
            with self.assertRaises(ValueError):I.query(path,rev,**kwargs)
        with self.assertRaises(FileExistsError):I.build([self.report],path.parent)
        self.assertEqual(path.read_bytes(),before)
        self.report.write_text('{"schema":"studio.footage/1","clips":[]}')
        with self.assertRaisesRegex(ValueError,'legacy footage'):I.build([self.report],self.root/'no-output')
        self.assertFalse((self.root/'no-output').exists())
    def test_invalid_json_scores_symlinks_and_resource_limits(self):
        with patch.object(I,'MAX_ROWS',1):
            with self.assertRaises(ValueError):I.build([self.report],self.root/'rows')
        with self.assertRaises(ValueError):I.create([self.report]*17)
        self.data['windows'][0]['scores'][0]['score']=True;self.save()
        with self.assertRaises(ValueError):I.create([self.report])
        for raw in ('{"x":NaN}','{"x":1e999}','{"x":0,"x":1}'):
            with self.assertRaises(ValueError):I.parse(raw)
        link=self.root/'linked.json';link.symlink_to(self.report)
        with self.assertRaises(OSError):I.regular_bytes(link)
        with patch.object(I,'MAX_MEDIA',1):
            self.data['windows'][0]['scores'][0]['score']=.8;self.save()
            with self.assertRaises(ValueError):I.create([self.report])
    @unittest.skipUnless((ROOT/'tools/index_observations.py').is_file(), 'standalone wrapper is checkout-only')
    def test_actual_cli_build_query_and_refusal_preserve_inputs(self):
        out=self.root/'cli';before=(self.source.read_bytes(),self.report.read_bytes())
        command=[sys.executable,str(ROOT/'tools/index_observations.py')]
        p=subprocess.run(command+['build','--report',str(self.report),'--out',str(out)],capture_output=True,text=True,timeout=20)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr);build=json.loads(p.stdout)
        p=subprocess.run(command+['query',build['path'],'--revision',build['revision'],'--label','laughter'],capture_output=True,text=True,timeout=20)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr);r=json.loads(p.stdout)
        self.assertEqual([(x['start_s'],x['end_s']) for x in r['matches']],[(3,6)])
        p=subprocess.run(command+['query',build['path'],'--revision','sha256:'+'0'*64],capture_output=True,text=True,timeout=20)
        self.assertEqual(p.returncode,1);self.assertEqual(json.loads(p.stdout)['matches'],[])
        self.assertEqual(before,(self.source.read_bytes(),self.report.read_bytes()))

    def test_confined_studio_build_query_and_transitive_source_refusal(self):
        command=[sys.executable,str(ROOT/'studio'),'--workspace',str(self.root)]
        env=dict(os.environ,STUDIO_CACHE_DIR=str(self.root/'cache'))
        result=subprocess.run(command+['observation-index','build','--report',str(self.report),
                              '--out',str(self.root/'bundle')],env=env,capture_output=True,text=True,check=True,timeout=20)
        manifest=json.loads(result.stdout)
        queried=subprocess.run(command+['observation-index','query',manifest['path'],'--revision',
                               manifest['revision'],'--label','laughter'],
                               env=env,capture_output=True,text=True,check=True,timeout=20)
        def mcp(index,revision):
            request={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{
                'name':'studio_observation_query','arguments':{'index':str(index),'revision':revision,'label':'laughter'}}}
            r=subprocess.run(command+['mcp'],input=json.dumps(request)+'\n',env=env,
                             capture_output=True,text=True,check=True,timeout=20)
            reply=json.loads(r.stdout)['result']
            return reply['isError'],json.loads(reply['content'][0]['text'])
        failed,answer=mcp(manifest['path'],manifest['revision'])
        self.assertFalse(failed,answer)
        self.assertEqual(answer,json.loads(queried.stdout))
        self.assertEqual(answer,I.query(manifest['path'],manifest['revision'],'laughter'))
        subroot=self.root/'subroot';subroot.mkdir()
        child_env=dict(env,STUDIO_CACHE_DIR=str(subroot/'cache'))
        child=[sys.executable,str(ROOT/'studio'),'--workspace',str(subroot)]
        report=subroot/'report.json';report.write_bytes(self.report.read_bytes())
        blocked=subprocess.run(child+['observation-index','build','--report',str(report),
                               '--out',str(subroot/'new')],env=child_env,capture_output=True,text=True,timeout=20)
        self.assertEqual(blocked.returncode,1)
        self.assertEqual(json.loads(blocked.stdout)['code'],'workspace.escape')
        self.assertNotIn(str(self.source),blocked.stdout)
        self.assertFalse((subroot/'new').exists())

    def test_mixed_sources_producer_clock_and_literal_mcp_query(self):
        root = self.root
        video = root/'clip.mp4'
        subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=size=96x64:rate=25',
                        '-t','2','-c:v','libx264','-pix_fmt','yuv420p',str(video)],
                       check=True,timeout=20)
        studio = [sys.executable,str(ROOT/'studio')]
        perception = root/'perception'
        subprocess.run(studio+['perceive',str(video),'--out',str(perception),'--pin-source',
                              '--no-people','--no-transcript'],capture_output=True,check=True,timeout=30)
        source = {'path':str(video),'sha256':I.digest(video.read_bytes()),'audio_start_s':1.25}
        transcript = root/'transcript.json'
        transcript.write_text(json.dumps({'backend':'whisper','time_base':'decoded_audio_local',
            'source':source,'segments':[{'start_s':.25,'end_s':.5,'text':'The Red, DOOR'}]}))
        visual = root/'visual.json'
        visual.write_text(json.dumps({'schema':'studio.visual-observations/1','provenance':{},
            'sources':[dict(source,kind='video',duration_s=2)],
            'samples':[{'source_index':0,'t_s':.25,'proxy_sha256':I.digest(b'proxy'),
                        'feature':{'status':'unavailable'},'aesthetics':{'status':'not-attempted'}}]}))
        receipt = I.build([perception/'footage.json',transcript,visual,self.report],root/'mixed')
        path, revision = receipt['path'],receipt['revision']
        value = json.loads(Path(path).read_bytes())
        self.assertEqual(value['profile'],'source-observations-v1')
        shot = I.query(path,revision,label='shot')['matches'][0]
        self.assertEqual(shot['time_base'],'nominal_clip_local')
        self.assertIsNone(shot['source_pts_range'])
        self.assertEqual(I.query(path,revision,label='visual',start=.25,end=.5)['matches'][0]['feature_status'],
                         'unavailable')
        self.assertEqual(I.query(path,revision,label='visual',end=.25)['matches'],[])
        result = I.query(path,revision,text='red door')
        self.assertEqual(result['matches'][0]['source_pts_range'],[1.5,1.75])
        self.assertEqual(result['matches'][0]['text'],'The Red, DOOR')
        command = studio+['--workspace',str(root)]
        env = dict(os.environ,STUDIO_CACHE_DIR=str(root/'cache'))
        cli = subprocess.check_output(command+['observation-index','query',path,'--revision',revision,
                                               '--text','red door'],env=env,timeout=20)
        self.assertEqual(json.loads(cli),result)
        request = {'jsonrpc':'2.0','id':1,'method':'tools/call','params':{
            'name':'studio_observation_query','arguments':{'index':path,'revision':revision,'text':'red door'}}}
        child = subprocess.run(command+['mcp'],input=json.dumps(request)+'\n',text=True,env=env,
                               capture_output=True,check=True,timeout=20)
        reply = json.loads(child.stdout)['result']
        self.assertFalse(reply['isError'],reply)
        self.assertEqual(json.loads(reply['content'][0]['text']),result)
        doc = json.loads(visual.read_text())
        doc['sources'][0]['kind'] = 'still'
        doc['samples'][0]['t_s'] = None
        visual.write_text(json.dumps(doc))
        still = I.build([visual],root/'still')
        self.assertEqual(I.query(still['path'],still['revision'])['total_matches'],1)
        self.assertEqual(I.query(still['path'],still['revision'],end=.1)['total_matches'],0)
        with self.assertRaisesRegex(ValueError,'producer report revision'):
            I.query(path,revision)
        video.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'stale source'):
            I.query(still['path'],still['revision'])


def run(tmp, check):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(Tests).run(result)
    return check('A0 private index with sound, transcript, shot and visual observations',
                 result.wasSuccessful(), '\n'.join(text for _,text in result.failures+result.errors))
