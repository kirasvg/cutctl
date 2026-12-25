"""Resolved asset/output confinement for trusted Studio tools, not an OS sandbox.

Trusted interpreter/installed libraries and toolchain reads are necessary. Arbitrary
code adapters and unsafe media protocols/formats are refused in this mode. This does
not defend against malicious programs, media exploits or a hostile filesystem owner.
"""
import builtins
import json
import os
from pathlib import Path
import re
import site
import subprocess
import sys
import tempfile
import threading
from urllib.parse import unquote,urlparse

from . import runtime

_ACTIVE=None
_BUSY=threading.local()
_POPEN=subprocess.Popen
_JSON_LOADS=json.loads
_ALLOWED={'find','upscale','style','fit-music','follow','talk-edit','multicam','shorts','bench-horizon','bench-evidence','teardown','resolve','speech-cleanup-audition','track-plane','search','observation-index','translate-captions','verdict-evidence','translation-probe','upscale-probe','import-otio','talk-cleanup','match-grade','flow-probe','visual-observe','scopes','sound-events','sound-events-score','doctor','prune','catalog','schema','guide','capabilities','probe','check','render','critic','perceive','deliver','bench','ids','apply','undo','recover','revision','interchange','execute','proxy','notes','say','sounds','sheet','palette','key','transcribe','next','matte','plate','lut','overlay','mcp','jobs','_job_worker'}
_PATH_KEYS={'file','path','target_url','map','plate','matte','profile','font','index','requested','critic_report','delivery','edit'}
_FORMATS='mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,wav,mp3,flac,ogg,image2,image2pipe,png_pipe,jpeg_pipe,rawvideo,f32le,f64le,s16le,lavfi'


class Denied(PermissionError):
    code='workspace.escape'


def active():return _ACTIVE


class Policy:
    def __init__(self,root):
        self.root=Path(root).expanduser().resolve()
        if not self.root.is_dir():raise Denied('Workspace must be an existing directory: '+str(self.root))
        self.data=[runtime.ROOT/p for p in ('fonts','guides','profiles','protocol','recipes','sounds','web','tools','bench')]
        self.data += list((runtime.ROOT/'schemas').glob('*.schema.json'))+[runtime.ROOT/'AGENTS.md',runtime.ROOT/'README.md',runtime.ROOT/'studio',runtime.ROOT/'lib',runtime.ROOT/'__init__.py']
        # Speech models by exact name, read only: without them a confined agent can't know what anyone says.
        self.data += [Path.home()/'.cache/whisper'/n for n in ('ggml-large-v3-turbo-q8_0.bin','ggml-large-v3-turbo.bin','ggml-small.bin','ggml-base.bin','ggml-medium.bin','ggml-silero-v5.1.2.bin')]
        self.sounds=Path.home()/'.studio/sounds'
        # Single media files the person linked to this project. The list is outside the project, so nothing confined can add to it.
        self.linked=set()
        try:
            from . import shelf
            self.linked={Path(p).resolve() for p in shelf.Shelf().linked(self.root/'edit') if shelf.kind(p)}
        except (OSError,ValueError,AttributeError,TypeError):pass
        self.system=[Path(sys.base_prefix),Path(sys.prefix)]+[Path(p) for p in site.getsitepackages()]+[Path(site.getusersitepackages())]
        self.system += [Path('/System/Library'),Path('/Library/Developer'),Path('/usr/lib'),Path('/usr/share/zoneinfo'),Path('/private/etc/localtime')]
        from . import cutout, soundfind
        self.system += [cutout.HOME,soundfind.HOME/'commit']    # read only: which add-ons are there
    @staticmethod
    def beneath(path,root):return path==root or root in path.parents
    def path(self,value,write=False,base=None):
        if isinstance(value,int):return value
        value=os.fsdecode(value)
        drive=os.name=='nt' and re.match(r'^[a-zA-Z]:([\\/]|$)',value)  # C:\... is a path, not a URI scheme
        if not drive and re.match(r'^[a-zA-Z][a-zA-Z0-9+.-]*:',value):
            uri=urlparse(value)
            if uri.scheme!='file' or uri.netloc not in ('','localhost'):raise Denied('Media/asset URI is outside workspace policy: '+value)
            value=unquote(uri.path)
        path=Path(value).expanduser()
        if not path.is_absolute():path=Path(base or Path.cwd())/path
        path=path.resolve()
        readonly=path in self.linked or any(self.beneath(path,p.resolve()) for p in self.data) or self.beneath(path,self.sounds.resolve())
        if write:
            if str(path)=='/dev/null':return path
            if not self.beneath(path,self.root) or readonly:raise Denied('Write outside workspace or into read-only package/sounds: '+str(path))
        elif not (self.beneath(path,self.root) or readonly or any(self.beneath(path,p.resolve()) for p in self.system) or str(path) in ('/dev/null','/dev/urandom')):
            raise Denied('Read outside workspace: '+str(path))
        return path
    def asset(self,value,base=None,write=False):
        # Unlike interpreter reads, user-directed assets never use runtime allowances.
        path=self.path(value,write=write,base=base)
        if not write and not (self.beneath(path,self.root) or path in self.linked or any(self.beneath(path,p.resolve()) for p in self.data) or self.beneath(path,self.sounds.resolve())):
            raise Denied('Asset outside workspace/package/sounds: '+str(path))
        if re.search(r'%0?\d*d',str(path)):
            pattern=re.sub(r'%0?\d*d','*',str(path))
            import glob
            for match in glob.glob(pattern):self.asset(match)
        return path
    def document(self,data,base):
        def walk(value,key=None):
            if isinstance(value,dict):
                for k,v in value.items():
                    if k=='sources' and isinstance(v,dict):
                        for source in v.values():
                            if isinstance(source,str):self.asset(source,base)
                    walk(v,k)
            elif isinstance(value,list):
                for v in value:walk(v,key)
            elif isinstance(value,str) and key in _PATH_KEYS:
                if key in ('font','profile') and '/' not in value and '\\' not in value:return
                self.asset(value,base)
        walk(data)
    def prepare(self):
        cache=self.path(runtime.cache_dir(),write=True);tmp=self.path(self.root/'.studio-tmp',write=True)
        cache.mkdir(parents=True,exist_ok=True);tmp.mkdir(parents=True,exist_ok=True)
        tempfile.tempdir=str(tmp);os.environ['TMPDIR']=str(tmp)
        os.environ['CLANG_MODULE_CACHE_PATH']=str(cache/'clang-modules')
        os.environ['SWIFT_MODULECACHE_PATH']=str(cache/'swift-modules')
    def namespace(self,args):
        if args.cmd not in _ALLOWED:raise Denied('Command is unavailable with workspace confinement: '+args.cmd+'; use a separate explicitly unrestricted local CLI if needed.')
        if args.cmd=='resolve' and not args.otio_handoff:
            raise Denied('Only --otio-handoff is available with workspace confinement')
        if args.cmd=='teardown' and not args.motion:
            raise Denied('Only --motion is available with workspace confinement')
        values=vars(args)
        if args.cmd=='render':
            if getattr(args,'workers',None) not in (None,1):raise Denied('Confined render currently supports one worker only')
            args.workers=1
        write_keys={'out','out_file','cache','audition','masks','preview'}
        path_keys=write_keys|{'edit','file','files','video','operations','tsx','pattern','matte','paths','preview_proxy','request','execute','report','plan','choices','transcript'}
        if args.cmd=='bench':
            if args.bench_cmd=='run':raise Denied('bench run launches arbitrary agent commands and requires an unrestricted local CLI')
            path_keys.update(('output','runs'));write_keys.add('output')
        if args.cmd=='match-grade':path_keys.update(('source','reference'))
        if args.cmd=='matte':path_keys.add('frames')
        for key in path_keys:
            val=values.get(key)
            if not val or isinstance(val,(bool,int,float)):continue
            for item in val if isinstance(val,list) else [val]:
                if not isinstance(item,str):continue
                path=self.asset(item,write=key in write_keys)
                if path.suffix in ('.json','.otio') and path.is_file():scan(path)
        profile=values.get('profile')
        if profile and ('/' in profile or Path(profile).is_file()):self.asset(profile)
    def child(self,args):
        if not isinstance(args,(list,tuple)) or not args:raise Denied('Shell/string subprocesses are not supported in workspace mode')
        argv=[os.fsdecode(x) for x in args];exe=Path(argv[0]);name=exe.name
        python=name.startswith('python') or exe.resolve()==Path(sys.executable).resolve()
        if len(argv)==4 and argv[1]=='-I' and Path(argv[2]).resolve()==runtime.ROOT/'tools/find_worker.py':
            # The search model's own Python: this one script, on a job file inside the workspace.
            from . import find
            if Path(argv[0])==find.python():
                self.asset(argv[3]);return argv
        if argv[1:5]==['-I','-m','earshot','make'] and len(argv)>7:
            # The sound add-on's own Python: words in, one sound file inside the workspace out.
            from . import soundfind
            if Path(argv[0])==soundfind.python() and argv.count('-o')==1 and argv[6]=='-o':
                self.asset(argv[7],write=True);return argv
        if python:
            if len(argv)<2 or Path(argv[1]).resolve()!=runtime.ROOT/'studio':raise Denied('Only the Studio launcher may run Python in workspace mode')
            # A connected tool's argv is data, not authorization to widen its root.
            for i,token in enumerate(argv[2:],2):
                if token=='--':break
                if token=='--unrestricted':raise Denied('A child tool cannot disable its inherited workspace')
                requested=argv[i+1] if token=='--workspace' and i+1<len(argv) else token.split('=',1)[1] if token.startswith('--workspace=') else None
                if requested is not None and Path(requested).expanduser().resolve()!=self.root:
                    raise Denied('A child tool cannot change its inherited workspace')
            return argv
        helper=name in ('seg','look','track','upscale','ocr','sound_events','speech_native','foreground','visual_native','vt_flow','vt_upscale','translation_native') and (self.beneath(exe.resolve(),runtime.cache_dir()) or self.beneath(exe.resolve(),runtime.ROOT/'tools/.build'))
        if name=='seg' and not helper:
            from . import cutout
            helper=exe==cutout.HOME/'seg'
        if name not in ('ffmpeg','ffprobe','swiftc','whisper-cli') and not helper:raise Denied('Unsupported child executable: '+name)
        if name in ('ffmpeg','ffprobe'):
            if any(flag in argv for flag in ('-version','-filters','-encoders','-formats','-hwaccels')):return argv
            if any(flag in argv for flag in ('-f','-protocol_whitelist','-format_whitelist')):
                for i,token in enumerate(argv[:-1]):
                    if token=='-f' and argv[i+1] not in _FORMATS.split(',')+['null','image2','wav','mp4','matroska','f32le','rawvideo']:
                        raise Denied('Unsupported media demuxer/output format: '+argv[i+1])
            out=[];input_format=None;i=0
            while i<len(argv):
                token=argv[i]
                if token=='-f' and i+1<len(argv):input_format=argv[i+1]
                if token in ('-vf','-af','-filter_complex') and i+1<len(argv):
                    if re.search(r'(?i)(?:a?movie|subtitles|ass|sendcmd|zmq)\s*=',argv[i+1]):raise Denied('File/code-opening media filters are unsupported')
                    out += argv[i:i+2];i+=2;continue
                if token=='-i' and i+1<len(argv):
                    source=argv[i+1]
                    if input_format=='lavfi':
                        if not re.match(r'^(color|testsrc2?|sine|anullsrc)(=|:|$)',source) or re.search(r'[/;\[\]]',source):raise Denied('Unsupported generated input filter')
                    elif source not in ('-','pipe:0'):
                        self.asset(source)
                    out += ['-protocol_whitelist','file,pipe,fd','-format_whitelist',_FORMATS,token,source];i+=2;input_format=None;continue
                # Child paths must be checked too; trusted generated filters were handled
                # above, and rational frame rates (25/1) are scalar options, not paths.
                if (i==len(argv)-1 and name=='ffmpeg' and token not in ('-','pipe:1') or token.startswith(('/','./','../','~/','file:')) or (not token.startswith('-') and Path(token).is_file())) and i>0:
                    self.asset(token,write=i==len(argv)-1 and name=='ffmpeg')
                out.append(token);i+=1
            if name=='ffprobe':out[1:1]=['-protocol_whitelist','file,pipe,fd','-format_whitelist',_FORMATS]
            return out
        for i,token in enumerate(argv[1:],1):
            if token.startswith(('/','./','../','~/')) or (not token.startswith('-') and Path(token).is_file()):self.asset(token,write=i>0 and argv[i-1]=='-o' or helper and name=='seg' and i==1)
        return argv


def scan(path):
    if not _ACTIVE or getattr(_BUSY,'value',False):return
    _BUSY.value=True
    try:
        with builtins.open(path,'r') as f:data=_JSON_LOADS(f.read())
        _ACTIVE.document(data,Path(path).parent)
    except (json.JSONDecodeError,UnicodeError):pass
    finally:_BUSY.value=False


def _audit(event,args):
    if not _ACTIVE or getattr(_BUSY,'value',False):return
    if event=='open':
        value,mode,flags=args
        if isinstance(value,int):return
        write=bool(flags & (os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_TRUNC|os.O_APPEND))
        path=_ACTIVE.path(value,write)
        if not write and str(path).endswith(('.json','.otio')) and path.is_file():scan(path)
    elif event in ('os.remove','os.rmdir','os.mkdir','os.chmod','os.truncate','os.utime'):
        _ACTIVE.path(args[0],write=True)
    elif event in ('os.rename','os.link','os.symlink'):
        _ACTIVE.path(args[0],write=event=='os.rename');_ACTIVE.path(args[1],write=True)
    elif event in ('os.listdir','os.scandir'):
        _ACTIVE.path(args[0] if args and args[0] is not None else os.getcwd())
    elif event in ('os.system','os.exec','os.posix_spawn'):
        raise Denied('Direct shell/exec is unavailable after workspace activation')
    elif event=='subprocess.Popen':_ACTIVE.child(args[1])


def activate(root):
    global _ACTIVE
    if _ACTIVE:
        if _ACTIVE.root!=Path(root).resolve():raise Denied('Workspace is immutable for this process')
        return _ACTIVE
    policy=Policy(root);os.environ['STUDIO_WORKSPACE']=str(policy.root);os.chdir(policy.root);_ACTIVE=policy
    sys.addaudithook(_audit)
    def popen(args,*a,**kw):
        if kw.get('shell'):raise Denied('Shell execution is unavailable')
        if kw.get('cwd'):policy.path(kw['cwd'])
        return _POPEN(policy.child(args),*a,**kw)
    subprocess.Popen=popen
    # FreeType opens fonts in native code, beyond Python open audit events.
    try:
        from PIL import ImageFont
        original=ImageFont.truetype
        def font(path,*a,**kw):
            if isinstance(path,(str,bytes,os.PathLike)):
                p=policy.asset(path)
                if not p.is_file():raise Denied('Use an existing workspace or bundled font path: '+str(path))
            return original(path,*a,**kw)
        ImageFont.truetype=font
    except ImportError:pass
    return policy


def options(argv):
    argv=list(argv);root=os.environ.get('STUDIO_WORKSPACE');clean=[];unrestricted=False;i=0
    while i<len(argv):
        token=argv[i]
        if token=='--':
            clean.extend(argv[i:]);break
        if token=='--workspace':
            if i+1>=len(argv):raise Denied('--workspace requires a directory')
            root=str(Path(argv[i+1]).expanduser().resolve());i+=2;continue
        if token.startswith('--workspace='):root=str(Path(token.split('=',1)[1]).expanduser().resolve());i+=1;continue
        if token=='--unrestricted':unrestricted=True;i+=1;continue
        clean.append(token);i+=1
    if unrestricted:
        if not clean or clean[0]!='mcp':raise Denied('--unrestricted is an explicit MCP-server option only')
        root=None;os.environ.pop('STUDIO_WORKSPACE',None)
    elif clean and clean[0]=='mcp' and not root:root=str(Path.cwd())
    return clean,root


def entry(argv):
    root=None
    try:
        argv,root=options(argv)
        if root:activate(root)
        if argv and argv[0]=='doctor':
            if _ACTIVE:_ACTIVE.prepare()
            from . import doctor
            return doctor.main(argv[1:])
        if argv and argv[0]=='_job_worker':
            from . import jobs
            return jobs.worker(argv[1])
        from . import cli
        return cli.main(argv)
    except Denied as exc:
        from . import diagnostics as D
        print(json.dumps(D.envelope(root or '.',findings=[D.finding(exc.code,str(exc))]),indent=1));return 1
