"""Numeric and pixel fixtures for move canon wave 2."""
import numpy as np
from .. import fx, layerfx, stylize
from ..ease import Ctx


def run(tmp,check):
    c=Ctx(0,30,0,25,None,100,100,7)
    def apply(kind,x,**p):
        return fx.FX[kind](x,dict(type=kind,**p),c,{})
    ramp=np.broadcast_to(np.linspace(0,1,101)[None,:,None],(10,101,3)).astype(np.float32)
    d=apply("duotone",ramp,stops=["#000000","#ff0000","#ffffff"])
    ok=check("wave2 duotone: three stops land exactly",np.array_equal(d[0,[0,50,100]],[[0,0,0],[1,0,0],[1,1,1]]),"ramp endpoints and midpoint")
    x=np.random.RandomState(1).uniform(0,1,(100,100,3)).astype(np.float32)
    q=apply("posterize",x,levels=2)
    ok &= check("wave2 posterize: two channel levels",set(np.unique(q))=={0.,1.},"binary channels")
    p=apply("pixelate",x,size=.1)
    ok &= check("wave2 pixelate: stationary uniform blocks",
                np.all(p[:10,:10]==p[0,0]) and np.array_equal(p,apply("pixelate",x,size=.1)),"10 px blocks")
    dark=apply("halftone",np.full_like(x,.15),colors=["#000000","#ffffff"],cell=.12)
    light=apply("halftone",np.full_like(x,.85),colors=["#000000","#ffffff"],cell=.12)
    ok &= check("wave2 halftone: dark tones print more ink",dark.mean()<light.mean()-.25,"analytic screen coverage")
    step=np.zeros_like(x);step[:,50:]=1
    sketch=apply("sketch",step,threshold=.1,color="#000000",paper="#ffffff")
    flat=apply("sketch",np.full_like(x,.5),threshold=.1,color="#000000",paper="#ffffff")
    ok &= check("wave2 sketch: line at a step, flat paper elsewhere",
                sketch[:,49:51].mean()<.1 and np.all(flat==1),"edge response")
    k=apply("kaleidoscope",x,segments=4)
    ok &= check("wave2 kaleidoscope: quarter-turn symmetry",np.allclose(k,np.rot90(k),atol=1e-5),"four sectors")
    a=np.array([.01,.7,.3,.5,.99,.4,.2,.8,.01],np.float32)
    src=np.repeat(a[None,:,None],3,axis=2)
    sorted_=apply("pixel_sort",src,threshold=[.1,.9])
    ok &= check("wave2 pixel sort: isolated runs sorted, excluded pixels unchanged",
                np.allclose(sorted_[0,:,0],[.01,.3,.5,.7,.99,.2,.4,.8,.01]),"two protected separators")
    state={}
    frames=[]
    for i in range(10):
        frames.append(stylize.slit_scan(np.full((10,10,3),i/255,np.float32),dict(depth=4),c,state)*255)
    want=np.array([9-round(4*r/10) for r in range(10)])
    ok &= check("wave2 slit scan: expected row time offsets",
                np.allclose(frames[-1][:,0,0],want),"frame 9 minus row delay")
    ok &= check("wave2 slit scan: history is bounded uint8",
                len(state["history"])<=48 and all(f.dtype==np.uint8 for f in state["history"]),"48 previous frames")
    from .. import transitions, footage, layers, typecraft, tracking, nested
    from PIL import Image
    a=np.zeros((100,100,3),np.float32);a[:,50:]=1
    b=np.full_like(a,.3)
    r=transitions.apply(dict(type="luma",map="a"),a,b,.25,c)
    ok &= check("wave2 luma: bright pixels switch first",np.allclose(r[:,75],.3) and np.all(r[:,25]==0),"dark half protected")
    r=transitions.apply(dict(type="luma",map={"radial":[.5,.5]}),np.zeros_like(a),np.ones_like(a),.25,c)
    ok &= check("wave2 radial: centre before corners",r[50,50,0]>.99 and r[0,0,0]<.01,"distance field")
    cfg=dict(type="ink",seed=3)
    r=transitions.apply(cfg,a,b,.4,c)
    ok &= check("wave2 ink: repeatable and seed-specific",np.array_equal(r,transitions.apply(cfg,a,b,.4,c)) and not np.array_equal(r,transitions.apply(dict(cfg,seed=4),a,b,.4,c)),"stable organic map")
    r=transitions.apply(dict(type="ink",at=[.4,.5]),a,b,.4,c)
    ok &= check("wave2 ink: implicit instances vary",not np.array_equal(r,transitions.apply(dict(type="ink",at=[.6,.5]),a,b,.4,c)),"instance-derived seed")
    mask=Image.new("L",(100,100));mask.paste(255,(35,25,65,75))
    r=transitions.apply(dict(type="subject"),np.zeros_like(a),np.ones_like(a),.15,c,mask)
    ok &= check("wave2 subject reveal: inside before outside",r[50,50,0]>.99 and r[0,0,0]<.01,"supplied matte")
    ok &= check("wave2 transitions: exact joins",all(np.array_equal(transitions.apply(dict(type=t),a,b,0,c,mask),a) and np.array_equal(transitions.apply(dict(type=t),a,b,1,c,mask),b) for t in ('luma','ink','burn','subject')),"no glow or map leaks at endpoints")
    selected=footage.selection(dict(frames=6,speed=1,step=2),25,0,None)
    curve=dict(frames=6,speed={"from":1,"to":3},step=2)
    raw=footage.selection({k:v for k,v in curve.items() if k!="step"},25,0,None)
    ok &= check("wave2 on twos: scalar and speed-curve samples",selected==[0,0,2,2,4,4] and footage.selection(curve,25,0,None)==[raw[k] for k in [0,0,2,2,4,4]],"sample timing before holds")
    animated=dict(frames=6,speed=1,step={"from":2,"to":1,"over":3})
    held=footage.selection(animated,25,0,None)
    groups=footage.groups(dict(frames=4,_source_frames=[[0,1],[2,3],[4,5],[6,7]],step=2))
    ok &= check("wave2 holds: step change and averaged groups",held[:2]==[0,0] and held[-2:]==[4,5] and groups==[[0,1],[0,1],[4,5],[4,5]],"mattes use the same selected indices")
    tc=Ctx(0,30,0,25,None,300,400,3)
    L=dict(type="text",text="DECODE",font="anton",size=.1,**{"in":{"type":"scramble","frames":12}})
    one=layers.DRAW['text'](L,tc)[0]
    again=layers.DRAW['text'](L,tc)[0]
    final=layers.DRAW['text'](L,tc.local(11,30))[0]
    plain=layers.DRAW['text']({k:v for k,v in L.items() if k!='in'},tc)[0]
    ok &= check("wave2 decode: deterministic, fixed box, exact settled glyphs",one.tobytes()==again.tobytes() and one.size==final.size and final.tobytes()==plain.tobytes(),"settles at frame 11")
    L=dict(type='counter',font='anton',**{'from':0,'to':12500,'over':20})
    first=layers.DRAW['counter'](L,tc)[0];last=layers.DRAW['counter'](L,tc.local(20,30))[0]
    ok &= check("wave2 counter: endpoints and fixed cells",first.size==last.size and first.tobytes()!=last.tobytes() and last.tobytes()==layers.DRAW['counter'](dict(L,**{'from':12500}),tc)[0].tobytes(),"0 to 12,500")
    plain=layers.DRAW['counter'](dict(L,format='{:.0f}'),tc.local(20,30))[0]
    ok &= check("wave2 counter: a separator is narrower than a digit cell",
                0<last.width-plain.width<plain.width/5,"12,500 vs 12500: %d px wider"%(last.width-plain.width))
    L=dict(type='text',font='anton',text='A',size=.12,path=dict(points=[[.2,.5],[.8,.5]]))
    horizontal=layers.DRAW['text'](L,tc)[0]
    vertical=layers.DRAW['text'](dict(L,path=dict(points=[[.5,.2],[.5,.8]])),tc)[0]
    hb=horizontal.getbbox();vb=vertical.getbbox()
    ok &= check("wave2 curved type: tangent rotates glyph",hb is not None and vb is not None and abs((hb[2]-hb[0])-(vb[3]-vb[1]))<=2 and abs((hb[3]-hb[1])-(vb[2]-vb[0]))<=2,"horizontal and vertical paths")
    L=dict(type='handwrite',font='sans',text='AAAA',trim=.5,size=.1)
    half=layers.DRAW['handwrite'](L,tc)[0];whole=layers.DRAW['handwrite'](dict(L,trim=1),tc)[0]
    ok &= check("wave2 handwriting: half length writes only early letters",half.getbbox()[2]<whole.width*.6 and whole.getbbox()[2]>whole.width*.85,"true centre-line glyphs")
    L=dict(type='caption',font='anton',chunks=[dict(start=0,end=30,words=[dict(w='BIG',s=0,e=10),dict(w='SMALL',s=12,e=20)])],emphasis={'scale':1.8,'color':'#ffe600'})
    emph=layers.DRAW['caption'](L,tc)[0]
    normal=layers.DRAW['caption']({k:v for k,v in L.items() if k!='emphasis'},tc)[0]
    ok &= check("wave2 caption: emphasis grows word and line height",emph.height>normal.height and emph.width>normal.width,"centred reflow")
    from .. import legibility
    black=np.zeros((tc.H,tc.W,3),np.float32)
    image=layers.draw(L,black.copy(),tc)
    alpha=legibility.coverage(dict(L,_fill_only=True),tc,tc.H,tc.W)
    contrast=legibility.edge_contrast(image,alpha)
    ok &= check("wave2 caption: exact fill coverage after reflow",contrast is not None and contrast[0]<.1,"stroke metrics preserved during measurement")
    overlay_alpha = np.zeros((48, 48), np.float32)
    overlay_alpha[8:40, 8:40] = 1
    overlay_alpha[1:7, 1:7] = .5
    overlay_frame = np.full((48, 48, 3), .8, np.float32)
    uniform = legibility.overlay_fill(overlay_frame, overlay_alpha)
    overlay_frame[13:35, 13:35] = .12
    split = legibility.overlay_fill(overlay_frame, overlay_alpha)
    expected_fill = np.zeros_like(overlay_alpha)
    expected_fill[13:35, 13:35] = 1
    ok &= check("wave2 overlay: uniform fill and distinct outline", np.array_equal(uniform, overlay_alpha)
                and np.array_equal(split, expected_fill), "single-colour alpha retained; inner fill selected for two groups")
    cfg=dict(type="text",text="INDEPENDENT",font="anton",**{"in":{"type":"scramble","frames":12}})
    left=typecraft.scramble(dict(cfg,_instance="left"),tc,cfg["text"])
    right=typecraft.scramble(dict(cfg,_instance="right"),tc,cfg["text"])
    explicit=dict(cfg,**{"in":{"type":"scramble","frames":12,"seed":4}})
    ok &= check("wave2 decode: independent instances, shared explicit seed",left!=right and typecraft.scramble(dict(explicit,_instance="left"),tc,cfg["text"])==typecraft.scramble(dict(explicit,_instance="right"),tc,cfg["text"]),"runtime identity salts implicit randomness")
    group=dict(type='group',rotate=90,layers=[dict(type='rect',size=[.1,.1],at=[.3,.5],color='#ff0000'),dict(type='rect',size=[.1,.1],at=[.7,.5],color='#00ff00')])
    gc=Ctx(0,10,0,25,None,100,100,3)
    image=layers.draw(group,np.zeros((100,100,3),np.float32),gc)
    ok &= check("wave2 group: children rotate together",image[70,50,0]>.9 and image[30,50,1]>.9,"90 degree parent rotation")
    stagger=dict(group,rotate=0,stagger=3)
    early=layers.draw(stagger,np.zeros_like(image),gc.local(2,10));late=layers.draw(stagger,np.zeros_like(image),gc.local(3,10))
    ok &= check("wave2 group: exact stagger onset",early[...,1].max()==0 and late[...,1].max()==1,"second child enters at frame 3")
    texture=np.random.RandomState(7).uniform(0,1,(15,15)).astype(np.float32)
    track_frames=[]
    for k in range(40):
        f=np.zeros((80,130),np.float32);xx=10+k*3
        if xx+15<130:f[30:45,xx:xx+15]=texture
        track_frames.append(f)
    path,confidence=tracking.follow(track_frames,dict(track=[17/130,37/80],size=14/130,smooth=3))
    error=max(np.linalg.norm(np.asarray(path[k])*[130,80]-[17+3*k,37]) for k in range(30))
    ok &= check("wave2 object track: subpixel motion and loss fallback",error<1 and confidence[-1]<.55 and np.allclose(path[-1],path[-2]),"max error %.3f px" % error)
    ok &= combinations(tmp,check)
    return ok


def combinations(tmp,check):
    import copy,json
    from pathlib import Path
    from PIL import Image
    from .. import render, spec
    p=Path(tmp)/"wave2-combinations";p.mkdir(exist_ok=True)
    for k in range(1,33):
        a=np.empty((60,60,3),np.uint8);a[:]=[k*6,80,130]
        Image.fromarray(a).save(p/("%03d.png"%k))
        m=Image.new("L",(60,60));m.paste(255,(20,10,40,50));m.save(p/("m%03d.png"%k))
    data=dict(canvas=dict(width=60,height=60,fps=25),seed=3,sources={"s":str(p/"%03d.png")},shots=[
        dict(name="a",frames=6,source="s",matte=dict(file=str(p/"m%03d.png"),cleanup=False),layers=[dict(type="group",layers=[dict(type="text",text="A",font="anton",size=.2,fx=[dict(type="blur",radius=.005)],mask=dict(shape="subject"))])]),
        dict(name="b",frames=6,source="s",transition=dict(type="subject",frames=3,**{"from":"a"}),layers=[dict(type="group",stagger=1,layers=[dict(type="panel",source="s",box=[.1,.1,.4,.4],step=2),dict(type="text",text="B",font="anton",size=.2)])]),
        dict(name="c",frames=6,source="s",transition=dict(type="ink",frames=3),layers=[dict(type="text",text="C",font="anton",size=.2,mask=dict(shape="circle",at=[.5,.5],radius=.4))])])
    path=p/"combo.edit.json";path.write_text(json.dumps(data));E=spec.load(str(path))
    errors,_,_=spec.check(E)
    ok=check("wave2 combinations: public validator",not errors,str(errors[:2]))
    if errors:return False
    def stream(ks,report=None):return [fr for _,_,fr in render.stream(copy.deepcopy(E),60,60,[0,6,12],ks,str(p),report)]
    a=stream([0,1,2]);b=stream([0,1,2]);partial=stream([1,2])
    ok &= check("wave2 combinations: byte-repeat and partial continuity",len(a)==18 and all(np.array_equal(x,y) for x,y in zip(a,b)) and all(np.array_equal(x,y) for x,y in zip(partial[3:],a[9:])),"nested panel + mask + blur + subject/ink joins")
    E['shots'][1]['transition']['from']='b';E['shots'][1]['matte']=E['shots'][0]['matte']
    got=stream([0,1,2])
    ok &= check("wave2 combinations: incoming subject matte with a group",len(got)==18,"copying runtime group state preserves matte handoff")
    E['shots'][1].pop('transition');E['shots'][1].pop('matte')
    rep={};stream([1],rep)
    ok &= check("wave2 group: nested text measured",bool(rep.get('_text')),"contrast and reading metadata survive nesting")
    E['shots'][1]['layers']=[dict(type='circle',radius=.1,color='#ff438b',at=dict(track=[.5,.5],frame=0,size=.1,smooth=3)),dict(type='rect',size=[.2,.2],color='#ffffff',mask=dict(shape='circle',track=[.5,.5],frame=0,size=.1,radius=.2))]
    rep={};got=stream([1],rep)
    ok &= check("wave2 tracking: public render and confidence report",len(got)==6 and len(rep.get('tracking',[]))==2 and all(len(t['confidence'])==6 for t in rep['tracking']),"disk-spooled proxy history and tracked mask")
    cases=[('slit_scan',dict(depth=49)),('duotone',dict(stops=['red'])),('pixel_sort',dict(threshold=[.8,.2]))]
    failures=[]
    for kind,params in cases:
        x=copy.deepcopy(E);x['shots'][0]['fx']=[dict(type=kind,**params)]
        failures.append(bool(spec.check(x)[0]))
    x=copy.deepcopy(E);x['shots'][0]['layers']=[dict(type='group',layers=[dict(type='rect',size=[.2,.2],bogus=1)])]
    failures.append(bool(spec.check(x)[0]))
    ok &= check("wave2 validation: invalid ranges and nested keys rejected",all(failures),"depth, colour stops, sort range, child keys")
    return ok
