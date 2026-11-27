#!/usr/bin/env python3
"""Sequential ASR corpus comparison; no implicit activation or model downloads."""
import argparse,json,os,re,signal,subprocess,sys,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from lib import asr_metrics,fsutil,runtime

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--out',required=True);p.add_argument('--backend',choices=('both','apple','whisper'),default='both');p.add_argument('--whisper-cpu',action='store_true');a=p.parse_args()
    out=Path(a.out).expanduser().resolve()
    if out.exists():p.error('Output exists; choose a fresh evidence directory')
    fixture=runtime.ROOT/'protocol/fixtures/asr';truth=json.loads((fixture/'truth.json').read_text());source=fixture/'librispeech-60s.wav'
    if fsutil.sha256_file(source).split(':')[-1]!=truth['source_sha256'].split(':')[-1]:p.error('Fixture bytes changed')
    out.mkdir(parents=True);env=dict(os.environ)
    if a.whisper_cpu:env['STUDIO_WHISPER_CPU']='1'
    time_available=False;rss_reason='Darwin time -l not available'
    if sys.platform=='darwin':
        trial=subprocess.run(['/usr/bin/time','-l','/usr/bin/true'],capture_output=True,text=True,timeout=5)
        time_available=trial.returncode==0 and bool(re.search(r'(\d+)\s+maximum resident set size',trial.stderr))
        if not time_available:rss_reason='time -l probe failed: '+trial.stderr[-500:]
    rows=[]
    for backend in (('apple','whisper') if a.backend=='both' else (a.backend,)):
        for i in range(3):
            stem=out/('%s-%d'%(backend,i+1));argv=runtime.command()+['transcribe',str(source),'--asr',backend,'--language','en-US']
            if time_available:argv=['/usr/bin/time','-l']+argv
            started=time.monotonic()
            child=subprocess.Popen(argv,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=env,start_new_session=True)
            try:stdout,stderr=child.communicate(timeout=240);code=child.returncode
            except BaseException:
                if child.returncode is None:
                    try:os.killpg(child.pid,signal.SIGKILL)
                    except ProcessLookupError:pass
                child.communicate();raise
            wall=time.monotonic()-started;stem.with_suffix('.stdout.json').write_text(stdout);stem.with_suffix('.stderr.log').write_text(stderr)
            report=json.loads(stdout) if stdout.strip() else {'error':'No JSON output'}
            match=re.search(r'(\d+)\s+maximum resident set size',stderr)
            row={'backend':backend,'iteration':i+1,'process_run':'first' if i==0 else 'repeat','exit_code':code,'wall_seconds':wall,'max_process_rss_bytes':int(match[1]) if match else None,'rss_unavailable_reason':None if match else rss_reason,'report':stem.with_suffix('.stdout.json').name}
            if code==0 and not report.get('error'):
                # CLI hashes use sha256: prefix; fixture records raw digest.
                reference=dict(truth,source_sha256=report['source']['sha256'])
                if reference['source_sha256'].split(':')[-1]!=truth['source_sha256'].split(':')[-1]:raise ValueError('Report source differs from corpus')
                row['score']=asr_metrics.evaluate(report,reference)
            else:row['error']=report.get('error') or report.get('reason') or 'Backend refused; see evidence'
            rows.append(row)
            (out/'comparison.json').write_text(json.dumps({'rows':rows,'whisper_cpu_requested':a.whisper_cpu,'limitations':['First/repeat are separate processes; OS/model caches not reset.','RSS is per-process maximum, not summed process family/system services.','Single clean-English chapter; independently labelled word boundaries unavailable.']},indent=2)+'\n')
            print(json.dumps(row),flush=True)
            if code:break
if __name__=='__main__':main()
