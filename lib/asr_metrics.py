"""Independent text WER and explicitly indexed boundary truth; never auto-labels."""
import math
import unicodedata
import numpy as np


def tokens(text):
    text=unicodedata.normalize('NFKC',text).casefold()
    return ''.join(c if unicodedata.category(c)[0] in 'LMN' or c.isspace() else ' ' for c in text).split()


def distance(a,b):
    if len(a)>10000 or len(b)>10000:raise ValueError('WER input limit is 10000 normalized tokens')
    row=list(range(len(b)+1))
    for i,x in enumerate(a,1):
        nxt=[i]
        for j,y in enumerate(b,1):nxt.append(min(nxt[-1]+1,row[j]+1,row[j-1]+(x!=y)))
        row=nxt
    return row[-1]


def evaluate(report,truth):
    if truth.get('schema')!='studio.asr-truth/1':raise ValueError('Unknown truth schema')
    if truth.get('source_sha256')!=report.get('source',{}).get('sha256'):raise ValueError('Truth source hash differs')
    if truth.get('actor') not in ('person','tts-script','fixture') or not truth.get('reviewer'):raise ValueError('Independent truth needs actor/reviewer provenance')
    expected=tokens(truth['text'])
    if not expected:raise ValueError('Expected text must contain words')
    got=tokens(' '.join(s['text'] for s in report['segments']));edits=distance(expected,got)
    status=truth.get('word_boundaries_status','pending')
    timing={'status':'pending-independent-boundaries','median_ms':None,'p95_ms':None,'missing_or_mismatched':None}
    if status=='complete':
        if truth.get('time_base')!=report.get('time_base'):raise ValueError('Boundary truth time base differs')
        if truth['actor']=='tts-script':raise ValueError('A TTS script does not establish independently annotated word boundaries')
        rows=truth.get('word_boundaries',[])
        if not rows:raise ValueError('Completed boundary truth needs explicit indexed intervals')
        errors=[];missing=0;indices=set()
        for row in rows:
            i=row['segment_index'];a=row['start_s'];b=row['end_s']
            if type(i) is not int or i<0 or i in indices:raise ValueError('Boundary indices must be distinct nonnegative integers')
            if any(type(x) not in (int,float) or not math.isfinite(x) for x in (a,b)) or not 0<=a<b:raise ValueError('Invalid truth interval')
            if len(tokens(row['text']))!=1:raise ValueError('Boundary truth must identify one normalized word')
            if report.get('span') and b>report['span'][1]:raise ValueError('Boundary truth outside reported audio')
            indices.add(i)
            if i>=len(report['segments']) or tokens(report['segments'][i]['text'])!=tokens(row['text']):
                missing+=1;continue
            segment=report['segments'][i]
            for key,value in (('start_s',a),('end_s',b)):
                observed=segment[key]
                if type(observed) not in (int,float) or not math.isfinite(observed):raise ValueError('Invalid observed boundary')
                errors.append(abs(observed-value)*1000)
        timing={'status':'scored','median_ms':float(np.median(errors)) if errors else None,'p95_ms':float(np.percentile(errors,95)) if errors else None,
                'missing_or_mismatched':missing,'reviewed_intervals':len(rows),'matched_intervals':len(errors)//2}
    elif status!='pending':raise ValueError('Unknown boundary truth status')
    overlaps=sum(b['start_s']<a['end_s'] for a,b in zip(report['segments'],report['segments'][1:]))
    return {'schema':'studio.asr-score/1','evidence':truth['actor'],'reviewer':truth['reviewer'],
            'normalization':'Unicode NFKC + casefold; letters/marks/numbers preserved; punctuation becomes spaces; no number expansion',
            'expected_words':len(expected),'observed_words':len(got),'word_edits':edits,'wer':edits/len(expected),'boundaries':timing,
            'adjacent_overlaps':overlaps,'unverified':['WER text truth and boundary truth are separate. Indexed boundary subset does not certify unreviewed words.']}
