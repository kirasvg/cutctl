"""Bounded J1 operation profile. One registry drives validation and discovery.

No arbitrary JSON pointers, timing edits, generated targets or untyped payloads.
The v0.1 gain/trim parser stays in ops.py without being routed through this profile.
"""
import copy
import hashlib
import json
import math
import re
from . import entities, editorial, keyframes, boundary_edits, retiming, audio_edits
from .interchange import Unsupported as I_UNSUPPORTED

VERSION='oep.ops/0.2'
ID={'type':'string','pattern':entities.PATTERN}
COLOR={'type':'string','pattern':r'^#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?$'}
TEXT={'type':'string','minLength':1,'maxLength':4096}
FONT={'type':'string','enum':['inter','space_grotesk','anton','bebas','barlow','instrument','instrument_italic','plex_mono','mukta']}

def number(lo,hi):return {'type':'number','minimum':lo,'maximum':hi}
def pair(lo,hi):return {'type':'array','minItems':2,'maxItems':2,'items':number(lo,hi)}
def shape(props,required=None):
    return {'type':'object','additionalProperties':False,'properties':props,'required':list(props) if required is None else required}

# Explicit non-temporal leaves, not the renderer's much wider animation registry.
FIELDS={('layer','text'):{'text':TEXT,'color':COLOR,'font':FONT},('layer','rect'):{'color':COLOR},
        ('effect','grade'):{'exposure':number(0,4),'contrast':number(0,2),'saturation':number(0,2),
                            'gamma':number(.5,2),'warm':number(-.1,.1),'teal':number(-.1,.1)}}
INSERTS={('layer','text'):shape({'id':ID,'type':{'const':'text'},'text':TEXT,'color':COLOR,'font':dict(FONT,default='inter'),
                                'fit':number(.01,1),'size':number(.001,.5),'at':pair(0,1)},['type','text']),
         ('layer','rect'):shape({'id':ID,'type':{'const':'rect'},'size':pair(.001,2),'color':COLOR,'at':pair(0,1)},['type','size']),
         ('effect','grade'):shape({'id':ID,'type':{'const':'grade'},**FIELDS[('effect','grade')]},['type'])}
COLLECTIONS={'layers':'layer','fx':'effect','post':'effect'}
WRAPPERS={'text_edit':('layer','text'),'grade_edit':('effect','grade')}
WRAPPER_CONDITIONS=['Semantic wrappers over the same registered scalar set implementation and J1 transaction kernel',
                    'nonempty changes object; text/color/bundled font for text; six numeric fields for grade',
                    'explicit authored target of the matching entity kind/type; no arbitrary fields or pointers',
                    'existing animation/compound values refuse; use registered keyframe operations for grade curves',
                    'atomic multi-field validation, CAS, KEEP/questions, whole candidate and byte-exact undo; timing/audio unchanged']
BEFORE={'anyOf':[ID,{'type':'null'}]}
CONDITIONS=['Studio JSON only; all authored entities explicitly migrated; document <=16 MiB',
            'tempo_map documents refuse all apply operations until map/attachment/protection migration is verified',
            'inserted text defaults to bundled inter; structural text font support is bundled fonts only',
            'set: registered scalar leaves only; existing animation values refuse',
            'insert/remove/move: static text/rect or unwindowed grade; shot-owned layers/fx/post only',
            'move reorders within one existing collection; before:null appends',
            'entire affected collection must match the static profile; no timed/animated/unsupported siblings',
            'visual operations: no generated/timed/nested structural edits, source/shot/audio editing or arbitrary pointers',
            'whole-candidate validation, revision CAS, feedback/reference guards, journal and exact undo']

class Invalid(ValueError):pass


def matches(value,schema):
    """Validate exactly the small schema vocabulary emitted below, no dependency."""
    if 'oneOf' in schema:return sum(matches(value,s) for s in schema['oneOf'])==1
    if 'anyOf' in schema:return any(matches(value,s) for s in schema['anyOf'])
    if 'const' in schema:return type(value) is type(schema['const']) and value==schema['const']
    if 'enum' in schema and value not in schema['enum']:return False
    kind=schema.get('type')
    if kind=='object':
        if not isinstance(value,dict) or set(schema.get('required',[]))-set(value):return False
        if not schema.get('minProperties',0)<=len(value)<=schema.get('maxProperties',10**9):return False
        props=schema.get('properties',{})
        if schema.get('additionalProperties') is False and set(value)-set(props):return False
        return all(matches(v,props[k]) for k,v in value.items() if k in props)
    if kind=='array':
        return isinstance(value,list) and schema.get('minItems',0)<=len(value)<=schema.get('maxItems',10**9) and all(matches(v,schema['items']) for v in value)
    if kind=='string':
        return isinstance(value,str) and schema.get('minLength',0)<=len(value)<=schema.get('maxLength',10**9) and ('pattern' not in schema or re.fullmatch(schema['pattern'],value) is not None)
    if kind=='null':return value is None
    if kind in ('number','integer'):
        if type(value) not in ((int,) if kind=='integer' else (int,float)):return False
        try:return math.isfinite(value) and schema.get('minimum',-math.inf)<=value<=schema.get('maximum',math.inf)
        except OverflowError:return False
    raise Invalid('Unimplemented registry schema vocabulary: '+str(schema))


def _alternatives(schema):
    """Flatten nested oneOf/anyOf into the concrete alternatives."""
    if 'oneOf' in schema or 'anyOf' in schema:
        return [leaf for alt in schema.get('oneOf',schema.get('anyOf')) for leaf in _alternatives(alt)]
    return [schema]


def _consts(schema):
    return {k:v['const'] for k,v in schema.get('properties',{}).items() if isinstance(v,dict) and 'const' in v}


_UNSET=object()


def _example(schema,got=_UNSET):
    """A small valid value for a schema, close to what was sent when possible."""
    if got is not _UNSET and matches(got,schema):return got
    if 'const' in schema:return schema['const']
    if 'enum' in schema:return schema['enum'][0]
    alts=_alternatives(schema) if ('oneOf' in schema or 'anyOf' in schema) else None
    if alts:
        if isinstance(got,dict):
            fitting=[a for a in alts if _consts(a) and all(got.get(k)==v for k,v in _consts(a).items())]
            if fitting:return _example(fitting[0],got)
        return _example(alts[0])
    kind=schema.get('type')
    if kind in ('number','integer'):
        lo,hi=schema.get('minimum',0),schema.get('maximum',max(schema.get('minimum',0),1))
        if type(got) in (int,float) and math.isfinite(got):return min(max(got,lo),hi)
        return lo if lo!=-math.inf else 0
    if kind=='string':
        pattern=schema.get('pattern','')
        if pattern.startswith('^#'):return '#ffffff'
        if pattern.startswith('^sha256'):return 'sha256:<revision from check>'
        if pattern:return '<id>'
        return 'text'
    if kind=='array':
        item=schema.get('items',{})
        return [_example(item) for _ in range(max(schema.get('minItems',0),1 if schema.get('minItems') else 0))]
    if kind=='object':
        props=schema.get('properties',{})
        source=got if isinstance(got,dict) else {}
        out={k:_example(props[k],v) for k,v in source.items() if k in props}
        if schema.get('additionalProperties') is not False:
            out.update({k:v for k,v in source.items() if k not in props})
        out.update({k:_example(props.get(k,{})) for k in schema.get('required',[]) if k not in out})
        if schema.get('minProperties') and not out and props:
            k=next(iter(props));out[k]=_example(props[k])
        return out
    if kind=='null':return None
    return None


def _summary(schema):
    keep={k:schema[k] for k in ('type','enum','const','minimum','maximum','minLength','maxLength','minItems','maxItems','pattern') if k in schema}
    return keep or None


def _closest(got,allowed):
    import difflib
    if not isinstance(got,str):return None
    near=difflib.get_close_matches(got.lower(),[str(x) for x in allowed],n=1,cutoff=0.6)
    return near[0] if near else None


def explain(value,schema,path=''):
    """First reason value fails schema, as a repair payload a small model can act on; None if valid.

    oneOf alternatives are narrowed by their const discriminators (op, field, type) before
    descending, so the error names the leaf that is wrong, not the whole batch.
    """
    if matches(value,schema):return None
    alts=_alternatives(schema)
    if len(alts)>1:
        if isinstance(value,dict):
            for key in list(value)+sorted({k for a in alts for k in _consts(a)}):
                keyed=[a for a in alts if key in _consts(a)]
                if len(keyed)!=len(alts):continue
                narrowed=[a for a in alts if _consts(a)[key]==value.get(key)]
                if not narrowed:
                    allowed=sorted({_consts(a)[key] for a in alts},key=str)
                    found={'error_path':path+'.'+key if path else key,'got':value.get(key),
                           'reason':'missing' if key not in value else 'value not in allowed set','allowed':allowed}
                    near=_closest(value.get(key),allowed)
                    if near:found['did_you_mean']=near
                    return found
                alts=narrowed
                if len(alts)==1:break
        found=[r for r in (explain(value,a,path) for a in alts) if r]
        if not found:
            return {'error_path':path or '$','got':value,'reason':'matches more than one alternative; add the distinguishing field'}
        best=max(found,key=lambda r:len(r['error_path']))
        if len(alts)==1 or len(found)==1:return best
        return dict(best,note='%d alternatives fit this shape; this is the closest'%len(alts))
    schema=alts[0]
    here=path or '$'
    if 'const' in schema:
        return {'error_path':here,'got':value,'reason':'must equal the constant','allowed':[schema['const']]}
    if 'enum' in schema and value not in schema['enum']:
        found={'error_path':here,'got':value,'reason':'value not in allowed set','allowed':list(schema['enum'])}
        near=_closest(value,schema['enum'])
        if near:found['did_you_mean']=near
        return found
    kind=schema.get('type')
    names={'object':dict,'array':list,'string':str}
    if kind in names and not isinstance(value,names[kind]) or kind in ('number','integer') and (type(value) not in (int,float) or kind=='integer' and type(value) is not int):
        return {'error_path':here,'got':value,'reason':'expected '+kind,'expected':_summary(schema)}
    if kind=='object':
        props=schema.get('properties',{})
        for key in schema.get('required',[]):
            if key not in value:
                return {'error_path':(path+'.' if path else '')+key,'got':None,'reason':'required field missing','expected':_summary(props.get(key,{})),'example':_example(props.get(key,{}))}
        if schema.get('additionalProperties') is False:
            extra=sorted(set(value)-set(props))
            if extra:
                found={'error_path':(path+'.' if path else '')+extra[0],'got':value[extra[0]],'reason':'unknown field','allowed':sorted(props)}
                near=_closest(extra[0],props)
                if near:found['did_you_mean']=near
                return found
        if len(value)<schema.get('minProperties',0):
            return {'error_path':here,'got':value,'reason':'needs at least %d field(s)'%schema['minProperties'],'allowed':sorted(props)}
        for key,item in value.items():
            if key in props:
                found=explain(item,props[key],(path+'.' if path else '')+key)
                if found:return found
    if kind=='array':
        if not schema.get('minItems',0)<=len(value)<=schema.get('maxItems',10**9):
            return {'error_path':here,'got':len(value),'reason':'item count out of range','expected':_summary(schema)}
        for i,item in enumerate(value):
            found=explain(item,schema.get('items',{}),'%s[%d]'%(path,i))
            if found:return found
    if kind=='string':
        if not schema.get('minLength',0)<=len(value)<=schema.get('maxLength',10**9):
            return {'error_path':here,'got':value,'reason':'length out of range','expected':_summary(schema)}
        if 'pattern' in schema:
            return {'error_path':here,'got':value,'reason':'does not match pattern','expected':_summary(schema)}
    if kind in ('number','integer'):
        return {'error_path':here,'got':value,'reason':'out of range' if math.isfinite(value) else 'not finite','expected':_summary(schema)}
    return {'error_path':here,'got':value,'reason':'does not match','expected':_summary(schema)}


def _repair(batch):
    """explain() for a batch, plus a corrected copy of the failing operation."""
    found=explain(batch,schema())
    if not found:return None
    m=re.match(r'ops\[(\d+)\]',found['error_path'])
    if m and isinstance(batch,dict) and isinstance(batch.get('ops'),list):
        index=int(m.group(1));op=copy.deepcopy(batch['ops'][index])
        alts=[a for a in _alternatives(schema()['properties']['ops']['items'])
              if isinstance(op,dict) and _consts(a).get('op')==op.get('op')]
        if found.get('did_you_mean') and found['error_path']=='ops[%d].field'%index:
            op['field']=found['did_you_mean']
        if found.get('did_you_mean') and found['error_path']=='ops[%d].op'%index:
            op['op']=found['did_you_mean']
            alts=[a for a in _alternatives(schema()['properties']['ops']['items']) if _consts(a).get('op')==op['op']]
        if isinstance(op,dict) and op.get('field') is not None:
            alts=[a for a in alts if _consts(a).get('field',op['field'])==op['field']] or alts
        if alts:found['example_fix']=_example(alts[0],op)
    return found


def operation_schemas():
    leaves={}
    for rules in FIELDS.values():
        for field,schema in rules.items():leaves[field]=schema
    sets=[shape({'op':{'const':'set'},'target':ID,'field':{'const':field},'value':schema}) for field,schema in sorted(leaves.items())]
    return {'set':{'oneOf':sets},
            'insert':shape({'op':{'const':'insert'},'operation_id':ID,'parent':ID,'collection':{'enum':list(COLLECTIONS),'type':'string'},
                            'before':BEFORE,'entity':{'oneOf':list(INSERTS.values())}}),
            'remove':shape({'op':{'const':'remove'},'target':ID}),
            'move':shape({'op':{'const':'move'},'target':ID,'before':BEFORE}),
            **{name:shape({'op':{'const':name},'target':ID,'changes':dict(shape(FIELDS[kind_type],[]),minProperties=1)}) for name,kind_type in WRAPPERS.items()},
            **audio_edits.schemas(ID,shape),**editorial.operation_schemas(ID,shape),**boundary_edits.schemas(ID,shape),**retiming.schemas(ID,shape),**keyframes.schemas(ID,shape,FIELDS[('effect','grade')])}


def schema():
    return {'$schema':'http://json-schema.org/draft-07/schema#','title':'Bounded J1 visual, J2a plain-cut/J2b roll-slide-speed-curves, J3b grade-keyframe and J3c scalar semantic and J3d dissolve/I0 source-pinned excise/B1 independent PCM audio operation profiles',
            **shape({'schema':{'const':VERSION},'base_revision':{'type':'string','pattern':r'^sha256:[0-9a-f]{64}$'},
                     'ops':{'type':'array','minItems':1,'maxItems':100,'items':{'oneOf':list(operation_schemas().values())}}})}


def discovery():
    return {'schema':VERSION,'support':'partial','operations':list(operation_schemas()),'conditions':['Explicit identities, registry-specific conditions, whole-candidate validation and guarded publication'],
            'visual_conditions':CONDITIONS,
            'set_rules':[{'kind':kind,'type':typ,'fields':copy.deepcopy(fields)} for (kind,typ),fields in FIELDS.items()],
            'collections':dict(COLLECTIONS),'insert_types':[{'kind':k,'type':t} for k,t in INSERTS],
            'editorial_conditions':editorial.CONDITIONS,'keyframe_conditions':keyframes.CONDITIONS,
            'semantic_conditions':WRAPPER_CONDITIONS,'transition_conditions':boundary_edits.CONDITIONS,'retime_conditions':retiming.CONDITIONS,'audio_conditions':audio_edits.CONDITIONS,
            'semantic_rules':[{'operation':name,'kind':kind,'type':typ,'fields':copy.deepcopy(FIELDS[(kind,typ)])} for name,(kind,typ) in WRAPPERS.items()],
            'animatable_rules':[{'kind':'effect','type':'grade','fields':copy.deepcopy(FIELDS[('effect','grade')]),'defaults':copy.deepcopy(keyframes.DEFAULTS)}],
            'batch_schema':schema()}


def capability_rows():
    return [{'name':name if name!='trim' else 'trim-v0.2','operation':name,'operation_schema':VERSION,'support':'partial','conditions':[VERSION]+(audio_edits.CONDITIONS if name in audio_edits.NAMES else editorial.CONDITIONS if name in editorial.NAMES else keyframes.CONDITIONS if name in keyframes.NAMES else boundary_edits.CONDITIONS if name in boundary_edits.NAMES else retiming.CONDITIONS if name in retiming.NAMES else WRAPPER_CONDITIONS if name in WRAPPERS else CONDITIONS)} for name in operation_schemas()]


def _index(document):
    bad=entities.errors(document)
    if bad:raise Invalid('; '.join(bad))
    result={}
    for kind,pointer,entity in entities.walk(document):
        if 'id' not in entity:raise Invalid('Explicit ID migration required: '+pointer)
        result[entity['id']]=(kind,pointer,entity)
    return result


def _has_reference(node,identifier,skip=None):
    if node is skip:return False
    if isinstance(node,dict):return any(_has_reference(v,identifier,skip) for v in node.values())
    if isinstance(node,list):return any(_has_reference(v,identifier,skip) for v in node)
    return isinstance(node,str) and node==identifier


def _collection(document,parent,name):
    index=_index(document)
    if parent not in index or index[parent][0]!='shot' or name not in COLLECTIONS:raise Invalid('Collection requires an authored shot ID and layers/fx/post')
    shot=index[parent][2]
    if shot.get('recipe') or document.get('captions'):raise Invalid('Generated visual ownership is not supported for structural edits')
    if name in shot and not isinstance(shot[name],list):raise Invalid('Collection must be an array')
    items=shot.setdefault(name,[]);kind=COLLECTIONS[name]
    # Shifting an unsupported sibling can change index-based random/phase state.
    # Structural edits therefore require the entire affected collection profile.
    for item in items:
        profile=INSERTS.get((kind,item.get('type')))
        if profile is None or not matches(item,profile):raise Invalid('Collection contains timed, animated or unsupported siblings')
    return items,kind


def _location(document,identifier):
    index=_index(document)
    if identifier not in index:raise Invalid('Unknown authored target ID: '+identifier)
    kind,pointer,entity=index[identifier]
    # Structural edits are deliberately restricted to direct shot collections.
    m=re.fullmatch(r'/shots/(\d+)/(layers|fx|post)/(\d+)',pointer)
    if not m:raise Invalid('Structural target must belong directly to shot layers/fx/post')
    shot=document['shots'][int(m[1])]
    items,expected=_collection(document,shot['id'],m[2])
    profile=INSERTS.get((kind,entity.get('type')))
    if expected!=kind or profile is None or not matches(entity,profile):raise Invalid('Structural target is timed, animated or outside the static profile')
    return items,entity,shot['id'],m[2]


def _position(items,before):
    if before is None:return len(items)
    found=[i for i,e in enumerate(items) if e.get('id')==before]
    if len(found)!=1:raise Invalid('before must identify a sibling in this collection')
    return found[0]


def derive(kind,operation_id,origin,role='insert'):
    raw=json.dumps(['oep.identity/0.2',operation_id,origin,role],ensure_ascii=True,separators=(',',':')).encode()
    return kind+'_'+hashlib.sha256(raw).hexdigest()


def _set_leaf(index,target_id,field,value):
    """One scalar mutation path for primitive sets and semantic wrappers."""
    target=index.get(target_id)
    if target is None:raise Invalid('Unknown authored target ID: '+target_id)
    kind,pointer,entity=target;rule=FIELDS.get((kind,entity.get('type')),{}).get(field)
    if rule is None or not matches(value,rule):raise Invalid('Unregistered entity/field/value combination')
    old=entity.get(field)
    if isinstance(old,(dict,list)):raise Invalid('set cannot replace an existing animation/compound value')
    entity[field]=copy.deepcopy(value)
    return dict(op='set',target=target_id,pointer=pointer,field=field,before=old,after=value)


def _semantic(index,op):
    target=index.get(op['target']);expected=WRAPPERS[op['op']]
    if target is None or (target[0],target[2].get('type'))!=expected:raise Invalid('Semantic operation requires an authored '+expected[1]+' '+expected[0])
    fields=sorted(op['changes']);present={field:field in target[2] for field in fields}
    leaves=[_set_leaf(index,op['target'],field,op['changes'][field]) for field in fields]
    return dict(op=op['op'],target=op['target'],pointer=target[1],changed_fields=fields,before_present=present,
                before={item['field']:item['before'] for item in leaves},after={item['field']:item['after'] for item in leaves})


def semantic_health():
    """Tiny pure stage fixture; not a publication, render or quality claim."""
    document={'shots':[{'id':'health_shot','layers':[{'id':'health_text','type':'text','text':'BEFORE'}],
                        'fx':[{'id':'health_grade','type':'grade','exposure':1}]}]}
    batch={'schema':VERSION,'base_revision':'sha256:'+'0'*64,'ops':[
        {'op':'text_edit','target':'health_text','changes':{'text':'AFTER','color':'#ffffff'}},
        {'op':'grade_edit','target':'health_grade','changes':{'exposure':1.25}}]}
    candidate,changes=stage(document,batch,{},[])
    healthy=(candidate['shots'][0]['layers'][0]['text']=='AFTER' and candidate['shots'][0]['fx'][0]['exposure']==1.25
             and document['shots'][0]['layers'][0]['text']=='BEFORE' and len(changes)==2)
    return {'status':'fixture-stage-pass' if healthy else 'fixture-stage-fail','method':'in-process two-wrapper isolated candidate',
            'changed_fields':[change['changed_fields'] for change in changes],'scope':'registry staging only; not CAS/publication, pixels or human acceptance'}


def stage(document,batch,feedback,history,path=None):
    """Return an isolated candidate plus explicit changes; validate whole edit later."""
    if 'tempo_map' in document:raise Invalid('tempo_map documents require a verified temporal attachment/protection migration; unsupported')
    if not matches(batch,schema()):
        repair=_repair(batch)
        error=Invalid('Batch does not match the registered %s profile: %s at %s'%(VERSION,repair['reason'],repair['error_path']) if repair else 'Batch does not match the registered '+VERSION+' profile')
        error.repair=repair;raise error
    if document.get('OTIO_SCHEMA'):raise Invalid('J1 visual profile does not support OTIO')
    families=[op['op'] in editorial.NAMES for op in batch['ops']]
    if any(families) and not all(families):raise Invalid('Mixed visual/editorial batches are unsupported')
    transitions=[op['op'] in boundary_edits.NAMES for op in batch['ops']]
    if any(transitions) and not all(transitions):raise Invalid('Transition-only batches required; mixed operation families are unsupported')
    retimes=[op['op'] in retiming.NAMES for op in batch['ops']]
    if any(retimes) and not all(retimes):raise Invalid('Retime-only batches required; mixed operation families are unsupported')
    audio=[op['op'] in audio_edits.NAMES for op in batch['ops']]
    if any(audio) and not all(audio):raise Invalid('Audio-only batches required; mixed operation families are unsupported')
    candidate=copy.deepcopy(document);index=_index(candidate)
    reserved=set(index);request_ids=set();changes=[]
    committed={r.get('transaction') for r in history if r.get('event')=='commit'}
    for row in history:
        if row.get('event')=='prepare' and row.get('transaction') in committed:
            for c in row.get('changes',[]):
                reserved.update(c.get('created_ids',[]));reserved.update(c.get('retired_ids',[]))
                if c.get('operation_id'):request_ids.add(c['operation_id'])
    for op in batch['ops']:
        name=op['op'];index=_index(candidate)
        if name in audio_edits.NAMES:
            try:changes.append(audio_edits.stage(candidate,op,path,feedback,reserved,request_ids))
            except I_UNSUPPORTED as exc:raise Invalid(str(exc)) from exc
        elif name in editorial.NAMES:
            try:changes.append(editorial.stage(candidate,op,path,feedback,reserved,request_ids))
            except I_UNSUPPORTED as exc:raise Invalid(str(exc)) from exc
        elif name in boundary_edits.NAMES:
            try:changes.append(boundary_edits.stage(candidate,op,path,feedback))
            except I_UNSUPPORTED as exc:raise Invalid(str(exc)) from exc
        elif name in retiming.NAMES:
            try:changes.append(retiming.stage(candidate,op,path,feedback))
            except I_UNSUPPORTED as exc:raise Invalid(str(exc)) from exc
        elif name in keyframes.NAMES:
            changes.append(keyframes.stage(candidate,index,op,FIELDS[('effect','grade')],matches))
        elif name in WRAPPERS:
            changes.append(_semantic(index,op))
        elif name=='set':
            changes.append(_set_leaf(index,op['target'],op['field'],op['value']))
        elif name=='insert':
            items,kind=_collection(candidate,op['parent'],op['collection']);entity=copy.deepcopy(op['entity'])
            if (kind,entity['type']) not in INSERTS:raise Invalid('Entity kind is incompatible with this collection')
            if op['operation_id'] in request_ids:raise Invalid('Insertion operation_id was already used')
            identifier=entity.get('id',derive(kind,op['operation_id'],op['parent']))
            if identifier in reserved:raise Invalid('Inserted ID collides with a current or retired identity')
            if entity['type']=='text':entity.setdefault('font','inter')
            entity['id']=identifier;position=_position(items,op['before']);items.insert(position,entity)
            reserved.add(identifier);request_ids.add(op['operation_id'])
            changes.append(dict(op=name,target=identifier,parent=op['parent'],collection=op['collection'],before=op['before'],
                                after=copy.deepcopy(entity),created_ids=[identifier],operation_id=op['operation_id']))
        else:
            items,entity,parent,collection=_location(candidate,op['target']);old_position=items.index(entity)
            old_before=items[old_position+1]['id'] if old_position+1<len(items) else None
            if name=='remove':
                if _has_reference(candidate,op['target'],entity) or _has_reference(feedback,op['target']):raise Invalid('Removal leaves a document/feedback reference to this identity')
                items.remove(entity)
                changes.append(dict(op=name,target=op['target'],parent=parent,collection=collection,before=copy.deepcopy(entity),retired_ids=[op['target']]))
            else:
                if op['before']==op['target']:raise Invalid('Cannot move an entity before itself')
                _position(items,op['before']);items.remove(entity);items.insert(_position(items,op['before']),entity)
                changes.append(dict(op=name,target=op['target'],parent=parent,collection=collection,before=old_before,after=op['before']))
    return candidate,changes
