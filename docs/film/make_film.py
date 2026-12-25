"""The film on the project page. The cuts follow the words of NASA's launch commentary."""
import json
T0=5.7                                          # where the film starts in the recording
CUTS=[0,37,67,108,140,165,186,210,233,268,296,359,405,441,501,561,621,720]
z=lambda a,b,x=0,y=0:{"type":"transform","zoom":{"from":a,"to":b,"ease":"linear"},"x":x,"y":y}
g=lambda e=1.0,s=1.1,c=1.06:{"type":"grade","exposure":e,"saturation":s,"contrast":c}
crop=lambda a,b:z(a,b,0,-0.15)
def num(t,x=.2,y=.5,**k): return dict({"type":"text","text":t,"font":"anton","size":0.5,"at":[x,y],"color":"#f6f1e7","read":False,"in":{"type":"pop","frames":3}},**k)
S=[("seven","pad",8,[g(),z(1.0,1.03)],[num("7",start=9)]),
 ("six","arm",3,[g(1.2),crop(1.44,1.5)],[num("6")]),
 ("five","core",0.6,[g(1.15),crop(1.44,1.5)],[num("5")]),
 ("engines","mlp",1.7,[g(1.15),crop(1.44,1.5)],[]),
 ("smoke","mlp",4.4,[g(1.1),crop(1.7,1.8)],[]),
 ("three","liftoff",0.9,[g(1.05),z(1.03,1.06)],[num("3")]),
 ("two","tower",2.9,[g(1.2),crop(1.44,1.4)],[num("2")]),
 ("one","arm",7.2,[g(1.0),crop(1.44,1.4)],[num("1")]),
 ("boosters","core",4.75,[g(.85),crop(1.44,1.6)],[]),
 ("ignition","steam",0.9,[g(.85,1.1,.85),crop(1.44,1.5)],[]),
 ("liftoff","liftoff",3.2,[g(),z(1.0,1.08)],[{"type":"text","text":"LIFTOFF","font":"anton","fit":0.3,"at":[0.78,0.44],"color":"#fff6e6","shadow":{"color":"#1a0a04","opacity":0.7,"blur":0.012,"offset":[0,0.003]},"start":7,"end":56,"in":{"type":"slam","frames":4},"out":{"type":"fade","frames":8}}]),
 ("we rise","tower",5.7,[g(1.0),crop(1.44,1.4)],[]),
 ("the moon","rocketcam",9,[g(1.15),z(1.08,1.02)],[]),
 ("beyond","embers",11.6,[g(1.05),z(1.0,1.06)],[]),
 ("steam","steam",5.5,[g(.8),crop(1.5,1.44)],[]),
 ("the ground","rocketcam",14,[g(1.15),z(1.0,1.05)],[]),
 ("last light","embers",25,[g(1.05),z(1.3,1.1)],[])]
NOTES="Stillness, and one number|The arm still holds on|Looking down as the engines light|Red, then orange, on 'stage engines start'|Smoke rolls out from under the deck|The whole rocket, waiting|The tower glows|Metal, very close|Fire breaks out below|White heat, held still|The one word the film needs|Sparks around the tower|The ground falls away|Sparks in the lens|Weight: the cloud fills the frame|From above, the pad is a small glow|One point of light, then nothing".split("|")
shots=[]
for i,(n,src,t,fx,L) in enumerate(S):
    d={"name":n,"note":NOTES[i],"frames":CUTS[i+1]-CUTS[i],"source":src,"in_s":t,"fx":fx}
    if L:d["layers"]=L
    if n in("boosters","ignition","steam"):d["repair"]={"deflicker":True}
    if n=="last light":d["post"]=[{"type":"grade","exposure":{"from":1,"to":0.0,"ease":"in_quad","over":30,"delay":66}}]
    shots.append(d)
edit={"canvas":{"width":1920,"height":1080,"fps":30},"seed":11,"profile":"hype","platform":"16:9",
 "sources":{n:f"footage/{n}.mp4" for n in "pad arm core mlp tower liftoff steam rocketcam embers".split()},
 "shots":shots,"audio":{"music":{"file":"footage/voice.wav","in_s":T0,"start_s":0,"fade_in_s":.1,"fade_out_s":2.5},"target_lufs":-14}}
if __name__=="__main__":
    W=lambda k,d:json.dump(d,open(f"launch.{k}.json","w"),indent=1)
    W("edit",edit)
    W("brief",{"purpose":"Show on the project page what an edit made with cutctl looks like","audience":"Editors and developers seeing cutctl for the first time","platform":"16:9","tone":"quiet, then enormous","length_s":CUTS[-1]/30,"must_include":[],"never_include":["AI-generated video"],"names":["Artemis"]})
    W("concept",{"spine":"A countdown in the dark, then night turns to day and the rocket shrinks to one point of light.","feeling":"quiet, then enormous","ideas":NOTES,"shots":[{"name":s["name"],"ideas":[s["note"]]} for s in shots]})
