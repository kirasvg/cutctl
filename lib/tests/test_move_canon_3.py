"""Wave 3 tests assert known motion, matte registration and observed background recovery."""
from pathlib import Path
import copy
import json
import subprocess
import numpy as np
from PIL import Image
from .. import motion, plate, render, spec, recipes, fx
from ..ease import Ctx


def run(tmp,check):
    p=Path(tmp)/'wave3';p.mkdir(exist_ok=True)
    rng=np.random.RandomState(9)
    background=rng.randint(0,256,(80,120,3),dtype=np.uint8)
    moved=np.roll(background,(3,7),(0,1));delta,cf=motion.translation(background,moved)
    ok=check('wave3 phase correlation: known translation',np.max(abs(delta-[7,3]))<.15,'7 px right, 3 px down')
    frames=[];masks=[]
    for k in range(10):
        a=background.copy();m=np.zeros((80,120),np.uint8);m[25:45,10+k*5:30+k*5]=255;m[:8,:8]=255;a[m>0]=0;frames.append(a);masks.append(m)
    recovered,holes=plate.recover(np.asarray(frames),np.asarray(masks),dilate=0)
    expected=np.zeros((80,120),bool);expected[:8,:8]=True
    ok &= check('wave3 plate: exact observed pixels and exact holes',np.array_equal(holes,expected) and np.array_equal(recovered[~holes],background[~holes]),'median never uses masked samples')
    refused=False
    try:plate.recover(np.stack([np.roll(background,k*4,1) for k in range(5)]),np.zeros((5,80,120),np.uint8))
    except ValueError as e:refused='camera moves' in str(e)
    ok &= check('wave3 plate: camera pan refused',refused,'4 px per sample exceeds still-camera limit')
    c=Ctx(0,8,0,25,None,120,80,4);state={};outputs=[]
    for k in range(5):
        src=np.roll(background,k*4,1).astype(np.float32)/255
        outputs.append(motion.datamosh(src,dict(block=.067,amount=1),c.local(k,8),state))
    # Compare central pixels: newly exposed borders deliberately clamp, never wrap.
    target=np.roll(background,16,1).astype(np.float32)/255
    err=np.abs(outputs[-1][12:-12,32:-12]-target[12:-12,32:-12]).mean()
    ok &= check('wave3 datamosh: reference follows 4 px motion',err<.025,'central mean absolute error %.5f'%err)
    clean=np.roll(background,20,1).astype(np.float32)/255
    zero=motion.datamosh(clean,dict(amount=0),c.local(5,8),state)
    independent={};first=motion.datamosh(clean,dict(amount=1),c,independent)
    ok &= check('wave3 datamosh: dry equals clean, instances isolated',np.array_equal(zero,clean) and np.array_equal(first,clean),'per-instance feedback histories')
    square=rng.randint(100,255,(24,24,3),dtype=np.uint8);clip_frames=[]
    for k in range(12):
        a=np.zeros((100,160,3),np.uint8);a[35:59,10+k*8:34+k*8]=square;clip_frames.append(a)
        Image.fromarray(a).save(p/('%03d.png'%(k+1)))
        m=Image.new('L',(160,100));m.paste(255,(10+k*8,35,34+k*8,59));m.save(p/('mask%03d.png'%(k+1)))
    video=p/'square.mkv'
    subprocess.run(['ffmpeg','-v','error','-nostdin','-y','-f','rawvideo','-pix_fmt','rgb24','-s','160x100','-r','25','-i','-','-c:v','ffv1',str(video)],input=np.stack(clip_frames).tobytes(),check=True)
    cfg=dict(frames=16,speed=.5,interpolation='flow');one=list(render._decode(str(video),cfg,160,100,25));two=list(render._decode(str(video),cfg,160,100,25))
    def center(frame):
        weights=frame.mean(2);return float((weights.sum(0)*np.arange(160)).sum()/weights.sum())
    base=center(one[0]);actual=center(one[1])-base
    ok &= check('wave3 flow: half-frame motion and repeat bytes',abs(actual-4)<1 and all(np.array_equal(a,b) for a,b in zip(one,two)),'8 px per source frame becomes %.3f px'%actual)
    blend=list(render._decode(str(video),dict(cfg,interpolation='blend'),160,100,25))
    # Motion blur/control spreads the horizontal profile more than motion compensation.
    def spread(frame):
        weight=frame.mean(2).sum(0);x=np.arange(len(weight));mu=(x*weight).sum()/weight.sum();return float(((x-mu)**2*weight).sum()/weight.sum())
    ok &= check('wave3 flow: compact image versus blend control',spread(one[1])<spread(blend[1])-2,'flow variance %.2f, blend %.2f'%(spread(one[1]),spread(blend[1])))
    curve=dict(frames=12,speed={'from':.3,'to':.8},interpolation='flow')
    cu=list(render._decode(str(video),curve,160,100,25))
    ok &= check('wave3 flow: speed curve on 4x sampling grid',len(cu)==12 and 0<center(cu[3])-center(cu[2])<8,'no nearest-only curve path')
    a=clip_frames[0];b=np.zeros_like(a);b[35:59,30:54]=square
    morph=motion.morph_frames(a,b,5);again=motion.morph_frames(a,b,5)
    ok &= check('wave3 morph: single halfway image and repeat bytes',abs(center(morph[2])-(center(a)+10))<1 and spread(morph[2])<spread(a)*1.3 and np.array_equal(morph,again),'endpoint registration plus minterpolate residuals')
    shifts=rng.randint(-12,13,(48,2));tiny=rng.uniform(0,1,(120,160)).astype(np.float32)
    shaken=[np.roll(tiny,tuple(z[::-1]),(0,1)) for z in shifts]
    correction,confidence=motion.stabilize_path(shaken,31)
    path=shifts+correction;residual=np.linalg.norm(np.diff(path,axis=0),axis=1)
    ok &= check('wave3 stabilization: seeded jitter reduced below 1 px',float(residual.max())<1,'max residual %.3f px/frame'%residual.max())
    for k,frame in enumerate(clip_frames):Image.fromarray(frame).save(p/('%03d.png'%(k+1)))
    plate_image=np.zeros((100,160,3),np.uint8);plate_image[:,115:118]=[255,0,0];Image.fromarray(plate_image).save(p/'plate.png')
    data=dict(canvas=dict(width=160,height=100,fps=25),sources=dict(main=str(p/'%03d.png'),room=str(p/'plate.png'),video=str(video)),shots=[dict(name='plate',frames=6,source='main',cutout=True,background=dict(source='room'),matte=dict(file=str(p/'mask%03d.png'),cleanup=False),layers=[dict(type='clone',in_s=0,offset=[.5,0],matte=dict(file=str(p/'mask%03d.png'),cleanup=False))])])
    path=p/'test.edit.json';path.write_text(json.dumps(data));E=spec.load(str(path));errors,_,_=spec.check(E)
    ok &= check('wave3 public validator: plate and clone',not errors,str(errors[:2]))
    def shot_frames(edit,report=None):return list(render.shot_frames(edit['shots'][0],edit,160,100,0,str(p),report))
    rendered=shot_frames(E)
    ok &= check('wave3 clone: correct source frame and offset',np.array_equal(rendered[0][38:55,93:110],clip_frames[0][38:55,13:30]),'frozen copy from another source time')
    with_two=copy.deepcopy(E);with_two['shots'][0]['layers'].append(dict(type='clone',in_s=.08,offset=[.35,0],matte=dict(file=str(p/'mask%03d.png'),start=3,cleanup=False)))
    out=shot_frames(with_two)
    ok &= check('wave3 clones: two independent source times',not np.array_equal(out[0],rendered[0]),'separate decoders and mattes')
    stabilized=copy.deepcopy(E);stabilized['shots'][0]['layers']=[];stabilized['shots'][0]['stabilize']={'smooth':15,'crop':'auto'};stabilized['shots'][0]['matte']['source_aligned']=True
    rep={};out=shot_frames(stabilized,rep)
    ok &= check('wave3 stabilization: public render and source matte registration',len(out)==6 and bool(rep.get('stabilization')) and rep['stabilization'][0]['zoom']>=1,'same correction/crop applied to RGB and supplied mask')
    dolly=copy.deepcopy(E);dolly['shots'][0]['layers']=[];dolly['shots'][0]['recipe']='dolly_zoom';dolly['shots'][0]['recipe_params']={'plate':'room','amount':.25,'frames':5};recipes.expand(dolly['shots'][0],25,None)
    out=shot_frames(dolly)
    heights=[];landmarks=[]
    for f in (out[0],out[-1]):
        person=(f.mean(2)>50)&(np.indices(f.shape[:2])[0]>=35)&(np.indices(f.shape[:2])[0]<59)
        ys=np.where(person[:,:80])[0];heights.append(ys.max()-ys.min()+1)
        landmarks.append(float(np.where(f[10,:,0]>150)[0].mean()))
    ok &= check('wave3 dolly: person height holds, background zooms',heights[0]==heights[1] and abs((landmarks[1]-80)/(landmarks[0]-80)-1.25)<.08 and not spec.check(dolly)[0],'independent cutout does not need inverse shrink')
    parallax=copy.deepcopy(E);parallax['shots'][0]['layers']=[];parallax['shots'][0]['recipe']='parallax';parallax['shots'][0]['recipe_params']={'plate':'room','travel':[.1,0],'depth':.5};recipes.expand(parallax['shots'][0],25,None)
    out=shot_frames(parallax)
    bg_shift=np.where(out[-1][10,:,0]>150)[0].mean()-np.where(out[0][10,:,0]>150)[0].mean()
    ok &= check('wave3 parallax: background moves at depth fraction',abs(bg_shift-8)<1 and not spec.check(parallax)[0],'background 8 px vs planned person offset 16 px')
    ok &= integration(p,check,video,clip_frames,square)
    return ok


def integration(p,check,video,clip_frames,square):
    # Scene changes must stay cuts, and partial/still paths must retain their state semantics.
    cut=list(clip_frames)
    for k in range(6,12):cut[k]=np.full_like(cut[k],[0,0,255])
    scene=p/'scene.mkv'
    subprocess.run(['ffmpeg','-v','error','-nostdin','-y','-f','rawvideo','-pix_fmt','rgb24','-s','160x100','-r','25','-i','-','-c:v','ffv1',str(scene)],input=np.stack(cut).tobytes(),check=True)
    result=list(render._decode(str(scene),dict(frames=20,speed=.5,interpolation='flow'),160,100,25))
    # No blue light should bleed into pre-cut frames, or textured red content into the flat blue scene.
    blue_means=[float(f[...,2].mean()) for f in result]
    ok=check('wave3 flow: source scene cut stays a cut',not any(80<v<240 for v in blue_means),'scene-change detection prevents a full-frame dissolve')
    public=dict(canvas=dict(width=160,height=100,fps=25),sources={'s':str(video)},shots=[dict(name='a',frames=2,source='s'),dict(name='morph',frames=6,source='s',in_s=.16,transition=dict(type='morph',frames=3)),dict(name='mosh',frames=6,source='s',in_s=.04,transition=dict(type='mosh',frames=3)),dict(name='normal',frames=4,source='s',transition=dict(type='dissolve',frames=2))])
    path=p/'joins.edit.json';path.write_text(json.dumps(public));E=spec.load(str(path));errors,_,_=spec.check(E)
    ok &= check('wave3 morph/mosh: public validator',not errors,str(errors[:2]))
    def frames(ks):return [f for _,_,f in render.stream(copy.deepcopy(E),160,100,[0,2,8,14],ks,str(p),{})]
    a=frames([0,1,2,3]);b=frames([0,1,2,3]);partial=frames([2,3])
    ok &= check('wave3 transition joins: bytes and partial continuity',len(a)==18 and all(np.array_equal(x,y) for x,y in zip(a,b)) and all(np.array_equal(x,y) for x,y in zip(partial[3:],a[11:])),'morph then mosh then dissolve, held endpoints')
    cx=lambda f:float((f.mean(2).sum(0)*np.arange(160)).sum()/max(1,f.mean(2).sum()))
    expected=(cx(clip_frames[1])+cx(clip_frames[4]))/2
    ok &= check('wave3 morph: last outgoing endpoint, not moving tail',abs(cx(a[3])-expected)<1,'rendered midpoint %.2f, expected %.2f'%(cx(a[3]),expected))
    panel=dict(canvas=dict(width=160,height=100,fps=25),sources={'s':str(video)},shots=[dict(name='panel',frames=8,background={'color':'#151521'},layers=[dict(type='panel',source='s',box=[0,0,1,1],speed=.5,interpolation='flow',mask=dict(shape='circle',at=[.5,.5],radius=.45))])])
    path=p/'panel.edit.json';path.write_text(json.dumps(panel));PE=spec.load(str(path));errors,_,_=spec.check(PE)
    outputs=list(render.shot_frames(PE['shots'][0],PE,160,100,0,str(p))) if not errors else []
    ok &= check('wave3 flow panel: mask combination',not errors and len(outputs)==8,str(errors[:2]))
    # Exercise the public plate command, including sampling-number mapping and emitted hole metadata.
    plate_out=p/'cli-plate.png'
    # A uniformly black background cannot establish camera motion; use observable texture.
    bg=np.random.RandomState(91).randint(30,120,(100,160,3),dtype=np.uint8)
    textured=[]
    for k in range(12):
        frame=bg.copy();frame[35:59,10+k*8:34+k*8]=square;textured.append(frame)
    textured_video=p/'plate-source.mkv'
    subprocess.run(['ffmpeg','-v','error','-nostdin','-y','-f','rawvideo','-pix_fmt','rgb24','-s','160x100','-r','25','-i','-','-c:v','ffv1',str(textured_video)],input=np.stack(textured).tobytes(),check=True)
    proc=subprocess.run([str(Path(__file__).resolve().parents[2]/'studio'),'plate',str(textured_video),'--in','0','--out','.44','--out-file',str(plate_out),'--samples','8','--matte',str(p/'mask%03d.png')],capture_output=True,text=True)
    ok &= check('wave3 plate: normal CLI emits plate and hole map',proc.returncode==0 and plate_out.exists() and (p/'cli-plate.holes.png').exists(),proc.stderr[-160:])
    exact=np.asarray(Image.open(plate_out)) if plate_out.exists() else None
    ok &= check('wave3 plate CLI: exact source-frame/matte sampling',exact is not None and np.array_equal(exact,bg),'fractional sample times snap to unique native frame indices')
    stable=copy.deepcopy(E);stable['shots'][0]['stabilize']={'smooth':{'from':3,'to':31,'over':5},'crop':'auto'};stable['shots'][0]['speed']={'from':.5,'to':1,'over':5}
    stable['shots']=stable['shots'][:2];stable['shots'][0].update(frames=6,cutout=True,background={'color':'#000000'});stable['shots'][1]['transition']={'type':'dissolve','frames':3}
    stable['shots'][0]['matte']={'file':str(p/'mask%03d.png'),'source_aligned':True,'cleanup':False}
    # Use the sequence so the existing selection and source-matte number contract is exercised.
    stable['sources']['s']=str(p/'%03d.png')
    both=[f for _,_,f in render.stream(copy.deepcopy(stable),160,100,[0,6],[0,1],str(p),None)]
    single=[f for _,_,f in render.stream(copy.deepcopy(stable),160,100,[0,6],[0],str(p),None)]
    ok &= check('wave3 stabilize: speed ramp and partial continuity',all(np.array_equal(x,y) for x,y in zip(both[:6],single)),'nominal analysis excludes transition tails; selected mattes share the transform')
    photo=copy.deepcopy(stable);photo['sources']['s']=str(p/'001.png');photo['shots']=photo['shots'][:1];photo['shots'][0]['_recipe']='parallax'
    ok &= check('wave3 validation: sequences accepted, single-photo parallax refused',any('single-photo' in e for e in spec.check(photo)[0]),'observed video plate workflow stays distinct from inventing a hidden photo background')
    # Camera check with foreground masks: common mask edges must not pin estimated motion to zero.
    rng=np.random.RandomState(12);bg=rng.randint(0,256,(100,160,3),dtype=np.uint8)
    masks=np.zeros((5,100,160),np.uint8);masks[:,25:75,60:95]=255
    refused=False
    try:plate.recover(np.stack([np.roll(bg,k*4,1) for k in range(5)]),masks)
    except ValueError as exc:refused='camera moves' in str(exc)
    ok &= check('wave3 plate: moving camera with a foreground mask refused',refused,'no artificial zero-motion vote from mask edges')
    yy,xx=np.mgrid[:192,:108];ramp=np.stack([xx*2,yy,np.full_like(xx,90)],2).astype(np.uint8)
    gap=np.zeros((192,108),bool);gap[60:140,30:80]=True;blank=ramp.copy();blank[gap]=0
    filled=plate.diffuse(blank,gap).astype(int)
    steps=np.abs(np.diff(filled[60:140,30:80],axis=0)).max()
    ok &= check('wave3 plate: hole fill is smooth and leaves seen pixels exact',
                np.array_equal(filled[~gap],ramp[~gap]) and np.abs(filled[gap]-ramp[gap]).mean()<8 and steps<=6,
                'gradient hole: mean error %.1f, largest row step %d'%(np.abs(filled[gap]-ramp[gap]).mean(),steps))
    edge_edit={"canvas":{"width":108,"height":192,"fps":25},"seed":1,"sources":{},"shots":[{"name":"x","frames":4,"background":{},"layers":[]}]}
    notes=[]
    spec._warn_cut_edge({"scale":0.7,"pivot":[0.5,0.8]},Ctx(0,10,0,25,None,108,192,1),"a",notes.append)
    spec._warn_cut_edge({"scale":0.7,"pivot":[0.5,1.0]},Ctx(0,10,0,25,None,108,192,1),"b",notes.append)
    ok &= check('wave3 check: warn when a shrunken cut-out shows the frame edge',
                len(notes)==1 and notes[0].startswith('a'),'pivot 0.8 warns, pivot 1.0 does not')
    return ok
