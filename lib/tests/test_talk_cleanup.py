"""Quiet proposals and explicit excisions: independent source-frame/PCM proofs."""
import copy,json,os,subprocess,unittest,wave
from pathlib import Path
import numpy as np
from .. import diagnostics as D, doctor, editorial, fsutil, mcp, notes, ops, operation_registry as R, render, runtime, scratch, sound, spec, talk_cleanup as T
from .test_operation_conformance import tree


def frame(i):
    x=np.full((64,96,3),80+i,np.uint8);x[8:24,4+(i%6)*12:16+(i%6)*12]=[92+i,90+i,88+i];return x


def fixture(root,frames=80,extra_quiet=False):
    t=np.arange(frames*1920)/48000.;tone=.1*np.sin(2*np.pi*(220*t+30*t*t));tone[20*1920:45*1920]=0;tone[-5760:]*=np.linspace(1,0,5760)
    if extra_quiet:tone[55*1920:75*1920]=0
    pcm=np.int16(tone*32767);wav=root/'voice.wav'
    with wave.open(str(wav),'wb') as f:f.setnchannels(2);f.setsampwidth(2);f.setframerate(48000);f.writeframes(np.repeat(pcm[:,None],2,axis=1).tobytes())
    source=root/'source.mov';r=subprocess.run(['ffmpeg','-v','error','-y','-f','rawvideo','-pix_fmt','rgb24','-s','96x64','-r','25','-i','-','-i',str(wav),'-c:v','libx264','-preset','ultrafast','-crf','0','-pix_fmt','yuv444p','-c:a','pcm_s16le','-shortest',str(source)],input=b''.join(frame(i).tobytes() for i in range(frames)),capture_output=True,check=True)
    doc={'canvas':{'width':96,'height':64,'fps':25},'profile':'neutral','sources':{'voice':'source.mov'},'shots':[{'id':'shot_talk','name':'talk','source':'voice','in_s':0,'frames':frames,'keep_audio':True}],'audio':{'target_lufs':-20}}
    path=root/'edit.json';path.write_text(json.dumps(doc,indent=2)+'\n');return path,source,np.repeat((pcm.astype(np.float32)/32768)[:,None],2,axis=1)


class CleanupTests(scratch.TestCase):
    measurements={}
    def setUp(self):
        self.tmp=scratch.TemporaryDirectory(prefix='studio-i0-');self.root=Path(self.tmp.name).resolve();self.path,self.source,self.pcm=fixture(self.root)
    def tearDown(self):self.tmp.cleanup()
    def cli(self,*args):
        r=subprocess.run(runtime.command()+list(args),capture_output=True,text=True);self.assertEqual(r.returncode,0,r.stdout+r.stderr);return json.loads(r.stdout)
    def selected(self):
        report=T.propose(self.path);self.assertEqual(len(report['candidates']),1);return report,[report['candidates'][0]['id']]

    def test_literal_rms_padding_stereo_and_deterministic_no_write(self):
        before=tree(self.root);r=T.propose(self.path);self.assertEqual(tree(self.root),before);self.assertEqual(r,T.propose(self.path))
        q=r['candidates'][0];self.assertEqual((q['quiet_run'],q['start_frame'],q['end_frame']),([20,45],23,42));self.assertEqual(q['timeline_frames'],[23,42]);self.assertFalse(r['semantic_acceptance'])
        # Opposite channels must not cancel into a false quiet decision.
        stereo=np.tile(np.array([.1,-.1],np.float32),(96000,1));self.assertEqual(T.quiet_ranges(stereo,25,T.parameters()),[])
        whisper=np.full((96000,1),.01,np.float32);self.assertEqual(T.quiet_ranges(whisper,25,T.parameters()),[])
        params=T.parameters(padding=.28);self.assertEqual(T.quiet_ranges(self.pcm,25,params)[0]['start_frame'],27)
        for values in ((float('nan'),.6,.12),(-42,.1,.12),(-42,.6,0)):
            with self.assertRaises(ValueError):T.parameters(*values)
        self.measurements.update(quiet_run=[20,45],proposed_removal=[23,42],removed_frames=19,max_channel_quiet_dbfs=q['max_channel_rms_dbfs'])

    def test_excise_exact_raw_frames_pcm_and_guarded_undo(self):
        report,ids=self.selected();batch=T.batch_from_report(self.path,report,ids);before=self.path.read_bytes();snapshot=tree(self.root)
        preview=ops.apply(self.path,batch,True);self.assertEqual(tree(self.root),snapshot);self.assertEqual(self.path.read_bytes(),before)
        self.assertEqual([s['frames'] for s in preview['document_preview']['shots']],[23,38])
        result=ops.apply(self.path,batch);e=spec.load(str(self.path));actual=[];g=0
        for s in e['shots']:actual.extend(render.shot_frames(s,e,96,64,g,str(self.root),{}));g+=s['frames']
        raw=subprocess.run(['ffmpeg','-v','error','-i',str(self.source),'-pix_fmt','rgb24','-f','rawvideo','-'],capture_output=True,check=True).stdout
        decoded=np.frombuffer(raw,np.uint8).reshape(-1,64,96,3);expected=np.concatenate([decoded[:23],decoded[42:]])
        self.assertEqual(len(actual),61);pixel_error=int(np.max(np.abs(np.stack(actual).astype(int)-expected.astype(int))));self.assertLessEqual(pixel_error,1)
        # Independent selected PCM + declared 12 ms per-fragment fades.
        pieces=[]
        for a,b in ((0,23),(42,80)):
            part=self.pcm[a*1920:b*1920].copy();n=min(576,len(part)//2);ramp=np.linspace(0,1,n,dtype=np.float32)[:,None];part[:n]*=ramp;part[-n:]*=ramp[::-1];pieces.append(part)
        oracle=np.concatenate(pieces);bus=sound.build(e,e['shots'])['location'];self.assertEqual(bus.tobytes(),oracle.tobytes())
        undo=ops.undo(self.path,D.digest(self.path.read_bytes()));self.assertEqual(self.path.read_bytes(),before)
        self.measurements.update(raw_output_frames=61,raw_pixel_max_error=pixel_error,raw_location_samples=len(bus),raw_pcm_byte_exact=True,exact_undo=True)

    def test_report_tampering_revision_source_feedback_and_no_write(self):
        report,ids=self.selected()
        for mutate in ('range','pins','parameters'):
            bad=copy.deepcopy(report)
            if mutate=='range':bad['candidates'][0]['end_frame']+=1
            elif mutate=='pins':bad['source_proofs'][str(self.source)]='sha256:'+'0'*64
            else:bad['parameters']['padding_s']=.2
            before=tree(self.root)
            with self.assertRaises(ValueError):T.batch_from_report(self.path,bad,ids)
            self.assertEqual(tree(self.root),before)
        for accepted in ([],ids*2,['unknown']):
            with self.assertRaises(ValueError):T.batch_from_report(self.path,report,accepted)
        source_bytes=self.source.read_bytes()
        try:
            self.source.write_bytes(source_bytes+b'changed-source')
            with self.assertRaises((ValueError,subprocess.SubprocessError)):T.batch_from_report(self.path,report,ids)
        finally:self.source.write_bytes(source_bytes)
        before=self.path.read_bytes();self.path.write_bytes(before+b' ')
        with self.assertRaises(ValueError):T.batch_from_report(self.path,report,ids)
        self.path.write_bytes(before)
        batch=T.batch_from_report(self.path,report,ids);batch['ops'][0]['source_sha256']='sha256:'+'0'*64
        with self.assertRaises(ValueError):ops.apply(self.path,batch,True)
        store,_=notes.paths(self.path);store.write_text(json.dumps({'schema':'studio.notes/1','notes':[{'id':1,'intent':'keep','status':'open','start_frame':0,'end_frame':2}],'asks':[]}))
        blocked=T.propose(self.path);self.assertTrue(blocked['blocked']);self.assertEqual(blocked['candidates'][0]['state'],'blocked')
        with self.assertRaises(ValueError):T.batch_from_report(self.path,blocked,ids)
        good=copy.deepcopy(batch);good['ops'][0]['source_sha256']=report['candidates'][0]['source_sha256']
        with self.assertRaises(ValueError):ops.apply(self.path,good)
        self.assertEqual(self.path.read_bytes(),before)

    def test_multiple_descending_ranges_and_operation_gates(self):
        report,ids=self.selected();one=T.batch_from_report(self.path,report,ids)['ops'][0]
        # Explicit operations need not originate in the heuristic, but must pin their source and audio policy.
        earlier=dict(one,operation_id='earlier',start={'value':10,'rate':{'num':25,'den':1}},end={'value':15,'rate':{'num':25,'den':1}})
        batch={'schema':'oep.ops/0.2','base_revision':D.digest(self.path.read_bytes()),'ops':[one,earlier]};r=ops.apply(self.path,batch,True)
        self.assertEqual([s['frames'] for s in r['document_preview']['shots']],[10,8,38]);self.assertTrue(r['temporal_effect']['duration_changed'])
        for field,value in (('start',{'value':0,'rate':{'num':25,'den':1}}),('end',{'value':80,'rate':{'num':25,'den':1}}),('audio_join','crossfade')):
            bad=copy.deepcopy(batch);bad['ops']= [dict(one,**{field:value})]
            with self.assertRaises(ValueError):ops.apply(self.path,bad,True)
        self.assertIn('excise',R.operation_schemas());self.assertEqual(R.schema(),json.loads((runtime.ROOT/'schemas'/'ops-v0.2.schema.json').read_text()))
        self.assertEqual(doctor.availability()['talking_head_cleanup']['health']['status'],'fixture-range-pass')
        # Actual multi-candidate selection: operation-attempt suffixes must not collide in visible names.
        fixture(self.root,extra_quiet=True);report=T.propose(self.path);self.assertEqual(len(report['candidates']),2)
        selected=[r['id'] for r in report['candidates']];batch=T.batch_from_report(self.path,report,selected)
        staged=ops.apply(self.path,batch,True)['document_preview']['shots']
        self.assertEqual([s['frames'] for s in staged],[23,16,8]);self.assertEqual(len({s['name'] for s in staged}),3)

    def test_real_cli_mcp_audition_commit_and_undo(self):
        original=self.path.read_bytes();out=self.root/'proposals.json';summary=self.cli('talk-cleanup',str(self.path),'--out',str(out));self.assertEqual(summary['candidates'],1)
        refused=subprocess.run(runtime.command()+['talk-cleanup',str(self.path),'--out',str(self.path)],capture_output=True,text=True);self.assertNotEqual(refused.returncode,0);self.assertEqual(self.path.read_bytes(),original)
        report=json.loads(out.read_text());identity=report['candidates'][0]['id'];args=['talk-cleanup',str(self.path),'--report',str(out),'--accept',identity]
        preview=self.cli(*args);self.assertTrue(preview['dry_run']);self.assertEqual(self.path.read_bytes(),original)
        audition=self.cli(*args,'--audition',str(self.root/'audition'));self.assertTrue(audition['original_unchanged']);self.assertEqual(self.path.read_bytes(),original)
        side=json.loads(Path(audition['video']+'.studio.json').read_text());self.assertEqual(sum(s['frames'] for s in side['shots']),61)
        with wave.open(str(self.root/'audition/audition_stems/location.wav'),'rb') as f:self.assertEqual(f.getnframes(),61*1920)
        committed=self.cli(*args,'--commit');self.assertEqual(committed['status'],'ok');self.assertNotEqual(self.path.read_bytes(),original)
        self.cli('undo',str(self.path),'--base-revision',D.digest(self.path.read_bytes()));self.assertEqual(self.path.read_bytes(),original)
        # Reapplying after undo needs new lineage IDs, not reuse of retired IDs.
        again=self.cli(*args,'--commit');self.assertEqual(again['status'],'ok')
        self.cli('undo',str(self.path),'--base-revision',D.digest(self.path.read_bytes()));self.assertEqual(self.path.read_bytes(),original)
        # Real confined MCP call: selection-free proposal generation cannot mutate the edit.
        msg={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'studio_talk_cleanup','arguments':{'edit':str(self.path),'out':str(self.root/'mcp-proposals.json')}}}
        r=subprocess.run(runtime.command()+['--workspace',str(self.root),'mcp'],input=json.dumps(msg)+'\n',capture_output=True,text=True);data=json.loads(r.stdout)['result'];self.assertFalse(data['isError'],data);self.assertEqual(json.loads(data['content'][0]['text'])['candidates'],1);self.assertEqual(self.path.read_bytes(),original)
        self.measurements.update(real_cli_audition_frames=61,real_cli_commit_undo=True,confined_mcp=True)


def run(tmp,check):
    r=unittest.TestResult();unittest.defaultTestLoader.loadTestsFromTestCase(CleanupTests).run(r)
    return check('I0 acoustic quiet proposals/excise: pinned ranges, max-channel PCM, KEEP/no-write, audition, CLI/MCP and exact undo',r.wasSuccessful(),'; '.join(t for _,t in r.errors+r.failures) or json.dumps(CleanupTests.measurements))
