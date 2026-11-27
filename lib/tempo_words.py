"""Bounded mapped word cycles and exact visible/contrast-measured appearances."""
from fractions import Fraction
import re
from PIL import Image, ImageDraw, ImageFont
from . import tempo

KEYS = {'type','id','words','every','start','end','at','font','size','color','read'}
CONTRACT = {'profile':'cuts-words-v1','origin':'actual visible layer start frame, inverse-mapped to beat',
            'boundaries':'origin beat + k*every; cumulative half-even frames, half-open visible window',
            'reading':'one appearance per interval; every visible frame measured for contrast; partial final words retained',
            'scope':'one opaque static Inter ASCII word layer per shot; no post effects/nesting/entrances'}


def validate(shot, length, clock, canvas):
    def require(ok, message):
        if not ok:raise ValueError('tempo_map words: '+message)
    if 'layers' not in shot:return False
    require('post' not in shot, 'post effects require final-picture legibility migration; unsupported')
    chain=shot['layers'];require(isinstance(chain,list) and len(chain)==1 and isinstance(chain[0],dict),'exactly one word layer required')
    layer=chain[0];require(not set(layer)-KEYS and layer.get('type')=='text','only the static text word profile is enabled')
    words=layer.get('words');require(isinstance(words,list) and 1<=len(words)<=16 and
        all(isinstance(w,str) and re.fullmatch(r'[!-~]{1,16}',w) for w in words),'1..16 printable ASCII tokens of 1..16 chars required')
    require(layer.get('font')=='inter' and layer.get('read',True) is True,'explicit bundled inter and read:true required')
    require(isinstance(layer.get('color'),str) and re.fullmatch('#[0-9a-fA-F]{6}',layer['color']) is not None,'opaque #rrggbb color required')
    size=layer.get('size');require(type(size) in (int,float) and .032<=size<=.2,'explicit finite size in .032..0.2 required')
    at=layer.get('at',[.5,.5]);require(isinstance(at,list) and len(at)==2 and
        all(type(v) in (int,float) and 0<=v<=1 for v in at),'at must be a static [x,y] within [0,1]')
    start,end=layer.get('start',0),layer.get('end',length)
    require(type(start) is int and type(end) is int and 0<=start<end<=length,'layer window must be nonempty and inside shot')
    every=layer.get('every');require(type(every) in (int,float) and .25<=every<=64,'explicit finite every .25..64 required')
    for bpm in clock._bpms:
        seconds=tempo.number(every,'every',positive=True)*60/bpm
        require(seconds>=Fraction(1,2) and seconds*canvas['fps']>=2,'every segment needs >=.5 s and >=2 frames per word interval')
    W,H=canvas.get('width'),canvas.get('height')
    require(type(W) is int and type(H) is int and 16<=W<=1920 and 16<=H<=1920,'word profile requires canvas sides in 16..1920')
    from . import layers
    px=int(size*H);require(px*1080/W>=60,'word font must measure at least 60 px at 1080 wide')
    font=ImageFont.truetype(layers.font_path('inter'),px)
    draw=ImageDraw.Draw(Image.new('L',(8,8)))
    for word in words:
        b=draw.multiline_textbbox((0,0),word,font=font,spacing=px*.12,align='center')
        w,h=b[2]-b[0]+4,b[3]-b[1]+4
        require(at[0]*W-w/2>=0 and at[0]*W+w/2<=W and at[1]*H-h/2>=0 and at[1]*H+h/2<=H,
                'every word glyph must fit fully inside the canvas')
    return True


def index(layer, context):
    return context.tempo_clock.tick_at_frame(context.g,context.fps,layer['every'],origin_frame=context.g-context.i)


def intervals(layer, clock, fps, shot_start, length):
    origin=shot_start+layer.get('start',0);stop=shot_start+layer.get('end',length)
    beat=clock.beat_at_frame(origin,fps);every=tempo.number(layer['every'],'every',positive=True)
    result=[];k=0;start=origin
    while start<stop:
        end=min(stop,clock.frame_at_beat(beat+(k+1)*every,fps))
        if end<=start:raise ValueError('word interval collapsed; reload a validated word profile')
        result.append({'index':k,'text':layer['words'][k%len(layer['words'])],'start_frame':start,'end_frame':end,
                       's':(end-start)/float(fps),'measured_frames':0,'readable_frames':0,
                       'readable_start':False,'readable_end':False})
        k+=1;start=end
    return result


def layer_schema():
    return {'type':'object','required':['type','words','every','font','size','color'],'additionalProperties':False,
            'properties':{'type':{'const':'text'},'id':{'type':'string'},'words':{'type':'array','minItems':1,'maxItems':16,'items':{'type':'string','pattern':r'^[!-~]{1,16}$'}},
            'every':{'type':'number','minimum':.25,'maximum':64},'font':{'const':'inter'},'size':{'type':'number','minimum':.032,'maximum':.2},
            'color':{'type':'string','pattern':'^#[0-9a-fA-F]{6}$'},'read':{'const':True},
            'start':{'type':'integer','minimum':0},'end':{'type':'integer','minimum':1},
            'at':{'type':'array','minItems':2,'maxItems':2,'items':{'type':'number','minimum':0,'maximum':1}}}}


def health():
    clock=tempo.TempoMap([{'beat':0,'bpm':120},{'beat':2,'bpm':60}])
    rows=intervals({'words':['A','B'],'every':1,'start':5,'end':50},clock,25,0,50)
    spans=[(r['start_frame'],r['end_frame']) for r in rows]
    return {'status':'fixture-word-timing-pass' if spans==[(5,18),(18,35),(35,50)] else 'fixture-word-timing-fail',
            'intervals':spans,'scope':'word timing arithmetic only; no glyph/reading/critic or human acceptance claim'}
