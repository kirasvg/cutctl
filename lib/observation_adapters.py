"""Strict adapters for explicit source-bound producer reports."""
from pathlib import Path

from . import observation_index as index


def extract(path, raw, report):
    kind = report.get('schema')
    if kind == 'studio.footage/1':
        clips = report.get('clips')
        index.require(isinstance(clips,list) and len(clips)==1, 'Expected one source-bound clip; legacy footage is unsupported')
        clip = clips[0]
        source = {'path':clip.get('path'),'sha256':clip.get('source_sha256')}
        index.require(source['sha256'], 'legacy footage requires a source-bound producer report')
        video = clip['video']
        clock, label = 'nominal_clip_local', 'shot'
        limit = index.number(clip['probe']['duration'], .001, 3600)
        fps = index.number(video['analysis_fps'], .01, 240)
        frame_count = index.number(video['frames_analyzed'], 1, 864000)
        index.require(frame_count/fps <= limit+1/fps+.01, 'Analysis clock exceeds source duration')
        limit = max(limit, frame_count/fps)+.002
        entries = video['shots']
    elif kind == 'studio.visual-observations/1':
        sources = report.get('sources')
        index.require(isinstance(sources,list) and len(sources)==1, 'Expected one visual observation source')
        source = sources[0]
        clock, label = 'nominal_clip_local', 'visual'
        index.require(source.get('kind') in ('still','video')
                      and isinstance(report.get('provenance'),dict), 'Expected provenance and declared visual source kind')
        limit = index.number(source.get('duration_s',0), 0, 3600)
        entries = report['samples']
    else:
        index.require(report.get('backend') in ('apple','whisper') and not report.get('error')
                      and report.get('time_base')=='decoded_audio_local',
                      'Expected a supported source-bound sound, footage, transcript or visual report')
        source = report['source']
        clock, label, limit = 'decoded_audio_local', 'transcript', 3600
        entries = report['segments']
    index.require(isinstance(source,dict) and isinstance(source.get('path'),str)
                  and Path(source['path']).is_absolute(), 'Absolute source path required')
    index.require(isinstance(source.get('sha256'),str) and index.DIGEST.fullmatch(source['sha256']), 'Source digest required')
    index.require(isinstance(entries,list) and len(entries) <= (64 if label=='visual' else 10000),
                  'Observation count exceeds profile')
    origin = source.get('audio_start_s') if label=='transcript' else None
    if origin is not None:
        index.number(origin,-86400,86400)
    revision = index.digest(raw)
    rows = []
    for i, item in enumerate(entries):
        if label == 'visual':
            index.require(type(item.get('source_index')) is int and item['source_index']==0
                          and isinstance(item.get('proxy_sha256'),str) and index.DIGEST.fullmatch(item['proxy_sha256']),
                          'Invalid visual sample source or proxy identity')
            start = item['t_s']
            if source['kind']=='still':
                index.require(start is None, 'Still observations must be untimed')
            else:
                index.number(start,0,limit)
            end = start
            fields = {'feature_status':item['feature']['status'],'aesthetics_status':item['aesthetics']['status'],
                      'proxy_sha256':item['proxy_sha256']}
            index.require(all(fields[k] in ('observed','unavailable','not-attempted') for k in ('feature_status','aesthetics_status')),
                          'Unknown visual status')
        else:
            start = index.number(item['start_s'],0,limit)
            end = index.number(item['end_s'] if label=='transcript' else start+item['duration_s'],
                               start,limit)
            index.require(end>start, 'Expected nonempty observation interval')
            fields = {}
            if label=='transcript':
                text = item['text']
                index.require(isinstance(text,str) and 0<len(text)<=1000, 'Expected bounded transcript text')
                fields['text'] = text
        row_id = index.digest(index.raw_json([revision,i,label]))
        rows.append({'id':'obs_'+row_id[7:], 'report_sha256':revision, 'window':i,'label':label,
                     'start_s':start,'end_s':end,
                     'source_pts_range':[start+origin,end+origin] if origin is not None else None,
                     **fields})
    meta = {'path':str(path),'sha256':revision,'source_path':source['path'],'source_sha256':source['sha256'],
            'time_base':clock,'span':None,'uncovered_ranges':[],'labels':[label],'adapter':label}
    return meta,rows
