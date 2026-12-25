"""Core readiness and optional runtime health; no installation or model download."""
import importlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile

from . import bench_hard, bench_apple, vt_upscale, caption_translation, audio_edits, otio_import, grading, talk_cleanup, ci_preview, tempo_chords, tempo_score, tempo_words, tempo_profile, tempo, shot_match, qualifier, curves, picture_tracks, runtime, native, operation_registry


def availability():
    from . import caption_pixel_audit, multicam, observation_index, planar_track, sdr_transform, shorts, visual_gallery
    root=os.environ.get('STUDIO_WORKSPACE')
    model=os.environ.get('STUDIO_WHISPER_MODEL')
    candidates=[Path(model).expanduser()] if model else [Path.home()/'.cache/whisper'/n for n in ('ggml-small.bin','ggml-base.bin','ggml-medium.bin','ggml-large-v3-turbo.bin')]
    model=next((p for p in candidates if p.is_file()),None)
    if root and model and not model.resolve().is_relative_to(Path(root).resolve()):model=None
    vision=sys.platform=='darwin' and bool(shutil.which('swiftc'))
    try:
        from . import scopes, busfx, motion_exposure
        scope_health=scopes.health();bus_health=busfx.health();exposure_health=motion_exposure.health()
    except ImportError:scope_health={'status':'unavailable-core-dependencies'};bus_health={'status':'unavailable-core-dependencies'};exposure_health={'status':'unavailable-core-dependencies'}
    return {'independent_audio_edits':{'support':'partial','reason':'guarded absolute source-audio insert/edit/remove; integer joint frame/48k grid, PCM16 stereo, <=120 s, no links/ripple/retime; canonical OTIO 0.2 and independent pre-master witness','health':audio_edits.health()},
            'picture_tracks':{'support':'partial','reason':'two flat picture tracks and optional absolute PCM clips through check and render; mutations and interchange gated','health':picture_tracks.health()},
            'planar_track':{'support':'partial','reason':'five-marker source-bound rect or plain text placement; hide on loss, explicit re-anchor','health':planar_track.health()},
            'managed_sdr_grade':{'support':'partial','reason':'explicit opaque PNG sRGB/Display P3 ingress, first-shot FX, BT.709 output and clip policy','health':sdr_transform.health()},
            'caption_pixel_audit':{'support':'partial' if vision else 'unsupported','reason':'opt-in critic comparison with an explicitly paired render sidecar; advisory OCR only','health':caption_pixel_audit.health()},
            'shorts':{'support':'partial','reason':'source-bound transcript phrase shortlist and explicit selection into one contiguous 9:16 draft','health':shorts.health()},
            'multicam':{'support':'partial','reason':'three-window fixed offset and explicit two-camera cuts with continuous primary audio','health':multicam.health()},
            'observation_index':{'support':'partial','reason':'digest-bound sound, transcript, nominal shot and visual metadata search','health':observation_index.health()},
            'visual_gallery_cache':{'support':'partial','reason':'opt-in single local proxy gallery; pinned encoder/runtime required for searches','health':visual_gallery.health()},
            'caption_translation':{'support':'probe-only' if vision else 'unsupported','reason':'macOS 26.4 lowLatency pair availability / installed-only English greeting exercise; no caption mutation, auto-download or semantic acceptance','health':caption_translation.health()},
            'vt_upscale':{'support':'probe-only' if vision else 'unsupported','reason':'this row is a read-only configuration probe; `upscale` does the processing, for small clips','health':vt_upscale.health()},
            'compound_benchmark':{'support':'partial','reason':'separate frozen technical tasks, three fresh repeats, independent structure/source-clock/decoded export consistency and correct-KEEP refusal; no model or human score yet','health':bench_hard.health()},
            'apple_benchmark_adapter':{'support':'experimental' if vision else 'unavailable','reason':'compact dynamic guided schema; installed Foundation Models only, no asset install; actual inference Claude on host, distinct harness stratum','health':bench_apple.health()},
            'otio_import':{'support':'partial','reason':'strict flat cuts, timeline-offset PCM, or silent incoming-only SMPTE dissolve; new bundle and exact-grid model round trip; external app round trip unverified','health':otio_import.health()},
            'talking_head_cleanup':{'support':'partial','reason':'pinned acoustic quiet candidates, explicit accepted excise cuts/clip fades, audition and guarded undo; no semantic/filler decisions or feedback remapping','health':talk_cleanup.health()},
            'core_image_preview':{'support':'experimental' if vision else 'unavailable','reason':'opt-in opaque static exposure only, bounded persistent Metal helper; CPU fallback coverage/parity reported; no default/final promotion','health':ci_preview.health()},
            'composite_preview':{'support':'experimental' if vision else 'unavailable','reason':'standalone bounded AVFoundation/Core Image preview; host verification required before parity or speed claims','health':native.health('composite_preview')},
            'tempo_pad_chords':{'support':'partial','reason':'bounded canonical pad, bell and pluck progressions, cumulative sample spans; no pump/map operations','health':tempo_chords.health()},
            'tempo_drum_score':{'support':'partial','reason':'bounded mapped drum patterns, exact cumulative sample placement and reported tails; no bass/chords/pump/operations','health':tempo_score.health()},
            'tempo_word_cycles':{'support':'partial','reason':'bounded layer-start anchored ASCII Inter word cycles; per-appearance contrast-measured frames; no nested/post/score/operations','health':tempo_words.health()},
            'tempo_grade_pulses':{'support':'partial','reason':'one bounded grade exposure, global rounded map ticks; cuts/windows preserve phase; other beat consumers still gated','health':tempo_profile.pulse_health()},
            'tempo_map_plain_cuts':{'support':'partial','reason':'plain-cut cumulative beat/frame timing with muted sources and absolute music only; strict feature/handle gates; frame-timed documents outside the strict subset are accepted; no OEP mutations','health':tempo_profile.health()},
            'tempo_clock_foundation':{'support':'partial','reason':'exact rational clock reference; enabled document subset is reported separately under tempo_map_plain_cuts','health':tempo.health()},
            'shot_match_proposals':{'support':'partial','reason':'pinned opaque RGB PNG samples, conservative static tone-curve proposal only; no automatic apply or semantic matching','health':shot_match.health()},
            'hsl_colour_qualifier':{'support':'partial','reason':'static encoded colour-domain smooth selector, gray/hue policy, LGG/matte preview; no semantic/spatial/temporal keying or LUT export','health':qualifier.health()},
            'encoded_tone_curves':{'support':'partial','reason':'static monotone piecewise-linear master then RGB in encoded_rgb_v1; no CMS/HDR or temporal knots','health':grading.tone_health()},
            'encoded_lgg_grading':{'support':'partial','reason':'explicit unmanaged encoded_rgb_v1 LGG, CPU float reference; no CMS/HDR/automatic transfer or legacy grade change','health':grading.health()},
            'sparse_speed_edits':{'support':'partial','reason':'whole v1 local-frame linear/hold speed replacement, exact discrete integration plus renderer sampling parity; already-muted target, explicit duration/phase and source handles','health':operation_registry.retiming.sparse_health()},
            'constant_speed_edits':{'support':'partial','reason':'dyadic local-frame floor sampling, explicit duration, already-muted target and verified source handles; no scalar clock conversion or audio retime','health':operation_registry.retiming.health()},
            'slide_edits':{'support':'partial','reason':'plain middle shot, original outer-neighbour handles, stable three IDs; middle source/duration and total duration fixed; existing source-audio fades','health':operation_registry.editorial.slide_health()},
            'roll_edits':{'support':'partial','reason':'one plain-cut boundary, integer-CFR original handles, stable previous ID, pair duration fixed; existing source-audio fades','health':operation_registry.editorial.roll_health()},
            'dissolve_boundary_edits':{'support':'partial','reason':'incoming-only dissolve on verified plain original cuts; <=48 frames, source handles and bounded RGB tails; no audio crossfade','health':operation_registry.boundary_edits.health()},
            'semantic_visual_edits':{'support':'partial','reason':'registered scalar text/grade wrappers over J1; no curve replacement, geometry or timing','health':operation_registry.semantic_health()},
            'sparse_curves':{'support':'partial','reason':'version 1 scalar linear/hold local-frame values; registered unwindowed top-level grade key ops only; no procedural conversion','health':curves.health()},
            'motion_exposure':{'support':'partial' if shutil.which('ffmpeg') else 'unsupported','reason':'opt-in translation-cpu shutter only; strict tagged SDR/CFR/handles, heuristic cuts/occlusions guards; real motion unverified','health':exposure_health},
            'vt_flow':{'support':'partial' if vision else 'unsupported','reason':'explicit experimental flow_backend:vt; bounded tagged BT709 nominal CFR constant slow motion; processing/quality needs native validation','health':native.health('vt_flow')},
            'visual_observations':{'support':'partial' if vision else 'unsupported','reason':'opt-in sampled aesthetics/feature distances; macOS 14+ features / 15+ aesthetics; first run compiles; no quality verdict','health':native.health('visual_native')},
            'foreground_masks':{'support':'partial' if vision else 'unsupported','reason':'opt-in cutout subject:any; macOS 14+; revision 1 union; bounded generated profile; API presence is not semantic accuracy','health':native.health('foreground')},
            'bus_dsp':{'support':'partial' if shutil.which('ffmpeg') else 'unsupported','reason':'opt-in 48k stereo bus EQ/compressor/downward gate/de-ess/FFT denoise/sample-peak limiter; no final true-peak or listening certification','health':bus_health},
            'scopes':{'support':'partial' if shutil.which('ffmpeg') and shutil.which('ffprobe') else 'unsupported','reason':'sampled 8-bit BT.709 SDR signal observations; no HDR, skin inference or quality verdict','health':scope_health},
            'apple_asr':{'support':'partial' if vision else 'unsupported','reason':'SpeechTranscriber requires macOS 26+, explicit locale and installed assets; first run compiles; asset probe is not inference; explicit activation: ./studio transcribe --install-assets --language en-US; repeat after helper rebuild/cache-path change','health':native.health('speech_native')},
            'sound_events':{'support':'partial' if vision else 'unsupported','reason':'local SoundAnalysis observations; first run compiles a heavy Swift helper; real label accuracy pending person annotations','health':native.health('sound_events')},
            'cutouts':{'support':'partial' if vision else 'unsupported','reason':'requires successful Apple Vision inference; availability is not health' if vision else 'requires macOS and swiftc'},
            'ocr':{'support':'partial' if vision else 'unsupported','reason':'macOS Vision helper; probe/actual output required'},
            'transcripts':{'support':'partial' if shutil.which('whisper-cli') and model else 'unsupported','reason':'local whisper-cli and an allowed model required','model':str(model) if model else None},
            'videotoolbox':{'support':'partial' if sys.platform=='darwin' else 'unsupported','reason':'macOS only; successful probe does not establish decode utilization'}}


def _run(command,timeout=8):
    p=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
    try:
        stdout,stderr=p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid,signal.SIGKILL);stdout,stderr=p.communicate()
        return False,'probe timed out'
    return p.returncode==0,(stdout+stderr).decode(errors='replace')


def report(probe=False):
    rows=[]
    def add(name,status,message,fix=None):rows.append({'name':name,'status':status,'message':str(message),'fix':fix})
    add('python','pass' if sys.version_info>=(3,9) else 'error',sys.version.split()[0],'Use Python 3.9 or newer.')
    for module in ('numpy','PIL'):
        try:m=importlib.import_module(module);add(module,'pass',getattr(m,'__version__','loaded'))
        except Exception as exc:add(module,'error',exc,'Make NumPy and Pillow available to this interpreter; doctor does not install dependencies.')
    for tool in ('ffmpeg','ffprobe'):
        exe=shutil.which(tool)
        if not exe:add(tool,'error','not on PATH','Install FFmpeg with ffprobe through your platform package manager, then put both on PATH.')
        else:
            try:ok,text=_run([exe,'-version']);add(tool,'pass' if ok else 'error',text.splitlines()[0] if text else 'no version output')
            except OSError as exc:add(tool,'error',exc,'Repair the executable on PATH.')
    fonts=list((runtime.ROOT/'fonts').glob('*.ttf'))
    add('bundled_fonts','pass' if len(fonts)>=9 else 'error','%d bundled TTF files'%len(fonts),'Rebuild/reinstall from the complete package data.')
    cache=runtime.cache_dir()
    try:
        cache.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryFile(dir=cache) as f:f.write(b'studio doctor');f.flush()
        add('cache','pass',str(cache))
    except OSError as exc:add('cache','error',exc,'Set STUDIO_CACHE_DIR to a writable directory inside the workspace when confined.')
    caps=availability();health={'vision':'not-probed','videotoolbox':'not-probed'}
    for name,data in caps.items():add(name,'available' if data['support']=='partial' else 'unavailable',data['reason'])
    if probe and all(r['status']!='error' for r in rows):
        if sys.platform=='darwin':
            with tempfile.TemporaryDirectory(prefix='doctor-',dir=cache) as folder:
                from PIL import Image
                image=Path(folder)/'probe.png';Image.new('RGB',(32,48),'gray').save(image)
                ok,text=_run(runtime.command()+['matte',str(image),'--out',str(Path(folder)/'masks')],45)
                health['vision']='healthy' if ok else 'unavailable'
                add('vision_probe','pass' if ok else 'unavailable','readable output verified' if ok else text[-2000:])
                ffmpeg=shutil.which('ffmpeg');video=str(Path(folder)/'vt.mp4')
                ok,text=_run([ffmpeg,'-v','error','-nostdin','-y','-f','lavfi','-i','color=s=64x64:r=25','-frames:v','2','-c:v','h264_videotoolbox',video])
                health['videotoolbox']='healthy-encode-probe' if ok and Path(video).is_file() and Path(video).stat().st_size>0 else 'unavailable'
                add('videotoolbox_probe','pass' if health['videotoolbox']!='unavailable' else 'unavailable',health['videotoolbox'] if ok else text[-2000:])
    if probe and sys.platform=='darwin':
        try:
            from . import sound_events
            measured=sound_events.health_probe();health['sound_analysis']='healthy-inference';add('sound_analysis_probe','pass',json.dumps(measured))
        except (OSError,ValueError) as exc:
            health['sound_analysis']='unavailable';add('sound_analysis_probe','unavailable',str(exc))
    else:health['sound_analysis']=native.health('sound_events')['status']
    if probe and sys.platform=='darwin':
        from . import apple_asr
        speech=apple_asr.probe('en-US');health['apple_asr']='probe-ready' if speech['ready'] else 'unavailable'
        add('apple_asr_probe','available' if speech['ready'] else 'unavailable',json.dumps(speech))
    else:health['apple_asr']=native.health('speech_native')['status']
    from .disk import inventory
    disk=inventory()
    add('disk','warning' if disk['status']=='warning' else 'pass',
        ', '.join(disk['warnings']) if disk['warnings'] else 'Known cache/temp metadata scanned; available volumes above 5 GB',
        'Review disk.roots/volumes and partial-scan limits; no data is deleted.' if disk['status']=='warning' else None)
    return {'schema':'studio.doctor/1','product':runtime.PRODUCT,'version':runtime.VERSION,'status':'error' if any(r['status']=='error' for r in rows) else 'ok',
            'platform':sys.platform,'workspace':os.environ.get('STUDIO_WORKSPACE'),'checks':rows,'capabilities':caps,'runtime_health':health,'disk':disk,
            'unverified':['Unprobed feature availability is not successful inference or acceleration.','Human quality, pacing and audible mix are not checked.']}


def main(argv=None):
    import argparse
    parser=argparse.ArgumentParser(prog=runtime.NAME+' doctor',description=__doc__);parser.add_argument('--json',action='store_true');parser.add_argument('--probe',action='store_true');args=parser.parse_args(argv)
    result=report(args.probe)
    if args.json:print(json.dumps(result,indent=2))
    else:
        print(runtime.PRODUCT+' '+runtime.VERSION+' — '+result['status'])
        for row in result['checks']:
            print('%-12s %-20s %s'%(row['status'],row['name'],row['message']))
            if row.get('fix') and row['status']=='error':print('  fix: '+row['fix'])
    return 1 if result['status']=='error' else 0
