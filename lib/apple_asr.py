"""SpeechTranscriber adapter. Inference/probe never installs; activation is explicit."""
import json
import math
from pathlib import Path
import os
import tempfile
import wave
from . import native,fsutil


def probe(language='en-US'):
    try:
        raw,provenance=native.call('speech_native',['--probe',language],30)
        metadata=raw['metadata'];ready=metadata.get('ready') is True
        if language=='auto':reason='Apple requires an explicit supported locale; use --language en-US (or another supported locale).'
        elif not metadata.get('api_available'):reason='SpeechTranscriber is unavailable in this execution context (macOS 26+ and supported hardware required).'
        elif not metadata.get('resolved_locale'):reason='Requested locale is unsupported by SpeechTranscriber in this execution context.'
        elif not ready and metadata.get('asset_status')=='installed':reason='Installed module has no compatible mono PCM format; installation is not the remedy.'
        elif not ready:reason='Apple locale assets are not installed/ready: '+metadata.get('asset_status','unknown')
        else:reason=None
        result={'schema':'studio.asr-probe/1','status':'probe-only','backend':'apple','ready':ready,
                'reason':reason,'metadata':metadata,'provenance':provenance,'word_ready':ready and metadata.get('word_time_ranges',False)}
        native.save_health('speech_native','probe-ready' if ready else 'unavailable',metadata)
    except native.Busy as exc:
        result={'schema':'studio.asr-probe/1','status':'resource-busy','backend':'apple','ready':False,'reason':str(exc),'metadata':{},'provenance':{}}
    except (OSError,ValueError) as exc:
        result={'schema':'studio.asr-probe/1','status':'unavailable','backend':'apple','ready':False,'reason':str(exc),'metadata':{},'provenance':{}}
    result.setdefault('word_ready',False)
    result['person_action']=None if result['ready'] else (
        'Explicitly run ./studio transcribe --install-assets --language %s (guides/people.md). '
        'Activation is bound to this cached helper identity; repeat after rebuild/cache-path change. '
        'Probe/transcription never installs.'%language)
    if result['status']=='resource-busy':result['person_action']='Retry after the existing native heavy job finishes; do not start another engine.'
    elif language=='auto':result['person_action']='Choose --language en-US or another locale from ./studio transcribe --probe; use --asr auto for Whisper language detection.'
    elif not result['metadata'].get('resolved_locale'):
        result['person_action']='Rerun ./studio transcribe --probe --language %s on the host. No supported locale was resolved in this execution context; use Whisper here. Do not install assets for an unsupported locale.'%language
    if result['metadata'].get('asset_status')=='installed' and not result['ready']:result['person_action']='Use Whisper or inspect the native PCM format; no asset installation is indicated.'
    result['unverified']=['A ready asset probe is not inference health or transcription accuracy.','No assets were downloaded, reserved or installed.']
    return result


def install_assets(language):
    """Explicit Apple-managed activation/download, same helper used by inference.

    Apple may reserve a locale and retry downloads after the helper exits. No
    inference is performed and successful activation does not establish accuracy.
    """
    if not isinstance(language,str) or language=='auto' or not language.strip():
        return {'error':'Asset activation requires an explicit supported --language locale'}
    try:
        # Apple exposes no reliable pre-download byte count; keep a conservative
        # local reserve, record that uncertainty rather than invent a model size.
        directory=native.runtime.cache_dir();directory.mkdir(parents=True,exist_ok=True)
        space=os.statvfs(directory);free=space.f_bavail*(space.f_frsize or space.f_bsize)
        if free<5_000_000_000:raise ValueError('Asset activation requires 5 GB free disk reserve; model byte size is not exposed')
        raw,provenance=native.call('speech_native',['--install-assets',language],300)
        metadata=raw['metadata']
        success=metadata.get('ready') is True and metadata.get('selected_configuration')=='time-confidence' and not metadata.get('installation_error')
        report={'schema':'studio.asr-install/1','status':'activated' if success else 'not-activated',
                'metadata':metadata,'provenance':provenance,'free_bytes_before':free,
                'model':{'source':'Apple AssetInventory / macOS Speech','license':'Apple OS/SDK terms; not redistributable by Studio',
                         'size_bytes':None,'sha256':None,'unavailable_reason':'OS-managed asset bytes/version/hash not exposed by this API'},
                'unverified':['Activation is not inference/accuracy health.','Apple may reserve the locale and retry a failed download later; helper timeout does not cancel OS-managed work.',
                              'Peak helper RSS excludes system service/model memory; total fit in 8 GB remains unmeasured.']}
        if not success:report['error']=metadata.get('installation_error') or 'No ready time-confidence module for this helper identity; inspect before/after matrix and supported locale'
        native.save_health('speech_native','probe-ready' if success else 'unavailable',metadata)
        fsutil.atomic_write(directory/'speech-activation.json',(json.dumps(report,indent=2)+'\n').encode())
        return report
    except (OSError,ValueError) as exc:return {'schema':'studio.asr-install/1','status':'not-activated','error':str(exc)}


def transcribe(path,preflight,words=False):
    source=Path(path).expanduser().resolve()
    if not source.is_file():raise ValueError('Source must exist')
    metadata=preflight['metadata']
    if not preflight['ready']:raise ValueError(preflight['reason'])
    if words and metadata.get('word_time_ranges') is not True:raise ValueError('Installed Apple configuration is phrase-only; use phrase mode. For word times, explicitly run transcribe --install-assets --language LOCALE (guides/people.md); no install/reserve requested.')
    sr=metadata.get('sample_rate');channels=metadata.get('channels')
    if type(sr) not in (int,float) or not math.isfinite(sr) or int(sr)!=sr or not 8000<=sr<=192000 or channels!=1:
        raise ValueError('Unsupported native PCM format; requires mono integer sample rate')
    sr=int(sr);digest=fsutil.sha256_file(source)
    raw,_=native.execute(['ffprobe','-v','error','-show_streams','-show_format','-of','json',str(source)],15)
    info=json.loads(raw);audio=next((s for s in info['streams'] if s.get('codec_type')=='audio'),None)
    if audio is None:raise ValueError('Source has no audio')
    origin=audio.get('start_time');origin=float(origin) if origin not in (None,'N/A') else (0. if info.get('format',{}).get('format_name')=='wav' else None)
    if origin is not None and not math.isfinite(origin):origin=None
    with tempfile.TemporaryDirectory(prefix='studio-apple-asr-') as tmp:
        st=os.statvfs(tmp)
        if st.f_bavail*(st.f_frsize or st.f_bsize)<301*sr*2+50_000_000:raise ValueError('Insufficient scratch space for bounded native speech PCM')
        wav=Path(tmp)/'audio.wav'
        native.execute(['ffmpeg','-v','error','-nostdin','-y','-i',str(source),'-map','0:a:0','-vn','-sn','-af','asetpts=PTS-STARTPTS',
                        '-t','301','-ac','1','-ar',str(sr),'-c:a','pcm_s16le',str(wav)],90)
        with wave.open(str(wav),'rb') as file:frames=file.getnframes()
        seconds=frames/sr
        if not 0<seconds<=300:raise ValueError('Apple speech profile requires 0 < audio <=300 seconds; split explicitly, no silent truncation')
        args=[wav,metadata['resolved_locale']]+(['--words'] if words else [])
        if metadata.get('selected_configuration'):args+=['--configuration',metadata['selected_configuration']]
        raw,provenance=native.call('speech_native',args,120)
    if metadata.get('selected_configuration') and raw['metadata'].get('selected_configuration')!=metadata['selected_configuration']:raise ValueError('Native configuration changed after preflight; discard observation')
    if fsutil.sha256_file(source)!=digest:raise ValueError('Source changed during ASR; discard the observation')
    segments=[]
    for row in raw['segments']:
        def rational(value):
            if type(value.get('value')) is not int or type(value.get('timescale')) is not int or value['timescale']<=0:raise ValueError('Invalid native speech clock')
            return value['value']/value['timescale']
        start=rational(row['start']);end=start+rational(row['duration'])
        if not math.isfinite(start+end) or not 0<=start<end<=seconds+1/sr:raise ValueError('Native speech interval outside decoded audio')
        conf=row.get('native_confidence')
        if conf is not None and (type(conf) not in (int,float) or not math.isfinite(conf) or not 0<=conf<=1):raise ValueError('Invalid native confidence')
        text=row['text']
        if not isinstance(text,str) or not text.strip():continue
        segments.append({'start_s':start,'end_s':min(end,seconds),'text':text,'confidence':None,'native_confidence':conf,
                         'alignment':row['alignment'],'native_range':{'start':row['start'],'duration':row['duration']}})
    first=preflight['provenance']
    provenance=dict(provenance,preflight=first,helper_compiled=bool(first.get('helper_compiled') or provenance.get('helper_compiled')),
                    compile_seconds=first.get('compile_seconds',0)+provenance.get('compile_seconds',0),source_sha256=digest)
    native.save_health('speech_native','healthy-inference',{'segments':len(segments),'peak_rss_bytes':raw['metadata'].get('peak_rss_bytes')})
    return {'language':metadata['resolved_locale'],'model':'Apple SpeechTranscriber','vad':None,'segments':segments,
            'source':{'path':str(source),'sha256':digest,'audio_start_s':origin},'time_base':'decoded_audio_local','span':[0,seconds],
            'processing':{'sample_rate':sr,'channels':1,'encoding':'pcm_s16le','normalization':'none'},
            'native':{k:v for k,v in raw['metadata'].items() if k not in ('supported_locales','installed_locales')},'provenance':provenance,
            'validation':{'text_wer':None,'word_boundary_median_ms':None,'word_boundary_p95_ms':None,'status':'pending-independent-truth'},
            'notes':['Machine-generated text needs human review. Native confidence is uncalibrated and separate from Whisper confidence.',
                     'Native attributed runs are not guaranteed linguistic words; no energy snapping or cross-engine alignment was applied.',
                     'OS/model assets may update; native regeneration is not promised deterministic.',
                     'Helper peak RSS excludes compiler/Python/FFmpeg/system allocations. Retention release requested, actual system release unmeasured.']}
