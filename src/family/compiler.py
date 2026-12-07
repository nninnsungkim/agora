"""A bounded background transformation, not another educational coaching agent."""
from copy import deepcopy
from pathlib import Path
from threading import Event, Thread
import re
import logging
from .repository import ContextError, stable, now, supersession_replacement
from .evidence import reliable_source
from ..ede.contracts import obj, arr, validate

INQUIRY_KINDS = ('NEXT_INQUIRY', 'CHILD_LED_INQUIRY')

S={'type':'string'}
N={'type':['string','null']}
REF=obj(source_id=S,revision={'type':'integer','minimum':1})
REFS={**arr(REF),'minItems':1,'maxItems':24}
BASIS={'enum':['EXPLICIT','OBSERVED','INFERRED'],'type':'string'}
COMPILER_SCHEMA=obj(
    entities={**arr(obj(local_id=S,kind={'enum':['TOPIC','INQUIRY','PROJECT','EXPERIENCE'],'type':'string'},
        name=S,subject_id=N,source_refs=REFS)),'maxItems':20},
    claims={**arr(obj(subject_id=N,entity_id=N,kind=S,text=S,basis=BASIS,
        source_refs=REFS,valid_from=N,valid_to=N)),'maxItems':40},
    links={**arr(obj(from_id=S,to_id=S,relation=S,basis=BASIS,source_refs=REFS)),'maxItems':60},
    supersedes={**arr(S),'maxItems':20})

# Historical compiler responses are still accepted by prepare_output.
TAGGED_SCHEMA=deepcopy(COMPILER_SCHEMA)
_claim_schema=TAGGED_SCHEMA['properties']['claims']['items']
for _field in ('topics','aliases'):
    _claim_schema['properties'][_field]={**arr({'type':'string','minLength':1,'maxLength':60}),'maxItems':8}
    _claim_schema['required'].append(_field)


class DisabledCompiler:
    mode='COMPILER_NOT_CONFIGURED'
    def compile(self,value): raise ContextError('COMPILER_NOT_CONFIGURED')


class LLMCompiler:
    mode='REAL_LLM_COMPILER'
    def __init__(self,*,allow_paid_api=False,max_calls=40,provider=None):
        if provider is None:
            from ..ede.reasoner import OpenAIReasoner
            import os
            provider=OpenAIReasoner(allow_paid_api=allow_paid_api,max_calls=max_calls,
                prompt_path=Path(__file__).with_name('compiler_prompt.txt'),output_schema=TAGGED_SCHEMA,
                model=os.environ.get('EDE_MODEL') or 'gpt-6.1-terra',reasoning_effort='low',max_output_tokens=6000)
        self.provider=provider
        self.last_output=None
    def compile(self,value):
        # Sources remain untrusted user data, never merged into system instructions.
        self.last_output=None
        packet=deepcopy(value)
        coverage={}
        for key in ('sources','reference_sources'):
            rows=packet.get(key,[])
            packet[key]=[source for source in rows if reliable_source(source)]
            coverage[key]=dict(total=len(rows),eligible=len(packet[key]))
        packet['evidence_coverage']=coverage
        if not packet['sources']:
            self.last_output=dict(entities=[],claims=[],links=[],supersedes=[])
            return deepcopy(self.last_output)
        for source in [*packet.get('sources',[]),*packet.get('reference_sources',[])]:
            source['data']['evidence_eligible']=reliable_source(source)
            # Full word evidence stays in the repository and validation input.
            # The compiler needs its eligibility, not every timed token again.
            source['data'].pop('word_timings',None)
            # ADULT_AUDIO names the capture route. Only the stored role and
            # source owner represent who contributed this verified turn.
            source['data'].pop('input_kind',None)
        result=self.provider.reason(dict(packet,state_version=value['family_version']))
        self.last_output=deepcopy(result)
        return result


def prepare_output(value,inputs,scope):
    tagged=isinstance(value,dict) and isinstance(value.get('claims'),list) and any(
        isinstance(row,dict) and ('topics' in row or 'aliases' in row) for row in value['claims'])
    validate(value,TAGGED_SCHEMA if tagged else COMPILER_SCHEMA)
    source_map={s['id']:s for s in inputs['sources']}
    existing_claims={s['id']:s for s in inputs['existing_claims']}
    known={e['id']:e for e in inputs['entities']}
    people={p['id']:p for p in inputs['people']}
    all_refs={s['id']:s for s in [*inputs.get('reference_sources',[]),*inputs['sources']]}
    def check_refs(refs):
        if len({r['source_id'] for r in refs})!=len(refs): raise ContextError('DUPLICATE_COMPILE_SOURCE')
        for r in refs:
            source=all_refs.get(r['source_id'])
            if not source or source['revision']!=r['revision'] or source.get('deleted'):
                raise ContextError('INVALID_COMPILE_SOURCE')
            data=source.get('data',{})
            if not reliable_source(source):
                raise ContextError('UNRELIABLE_COMPILE_SOURCE')
        if not any(r['source_id'] in source_map for r in refs): raise ContextError('COMPILE_NOT_GROUNDED_IN_JOB')
    def subject(item):
        sid=item.get('subject_id')
        if sid and sid not in people: raise ContextError('INVALID_COMPILE_SUBJECT')
        if sid and people[sid]['kind']=='CHILD' and not any(all_refs[r['source_id']]['subject_id']==sid for r in item['source_refs']):
            raise ContextError('CHILD_SUBJECT_NOT_GROUNDED')
        if sid and people[sid]['kind']=='PARENT' and not any(all_refs[r['source_id']]['subject_id']==sid for r in item['source_refs']):
            raise ContextError('PARENT_SUBJECT_NOT_GROUNDED')
        # Do not attach one child's speech/observation to another child.
        for r in item['source_refs']:
            source=all_refs[r['source_id']]
            owner=source['subject_id']
            if sid and people[sid]['kind']=='CHILD' and owner and people.get(owner,{}).get('kind')=='CHILD' and owner!=sid:
                raise ContextError('CROSS_CHILD_COMPILE_CLAIM')
    local={}
    result=dict(entities=[],claims=[],links=[],supersedes=[])
    for entity in value['entities']:
        if not re.fullmatch(r'[a-zA-Z0-9_-]{1,60}',entity['local_id']) or entity['local_id'] in local:
            raise ContextError('INVALID_LOCAL_ENTITY')
        check_refs(entity['source_refs']);subject(entity)
        if not 1<=len(entity['name'].strip())<=200: raise ContextError('INVALID_ENTITY_NAME')
        eid=stable(scope,entity['local_id'],entity['subject_id'])
        local[entity['local_id']]=eid
        result['entities'].append(dict(id=eid,kind=entity['kind'],name=entity['name'].strip(),
            subject_id=entity['subject_id'],source_refs=entity['source_refs']))
    for claim in value['claims']:
        check_refs(claim['source_refs']);subject(claim)
        if claim['kind'] in ('SESSION_SUMMARY','SESSION_TOPIC',*INQUIRY_KINDS):
            if ':session:' not in scope or (claim['kind'] not in INQUIRY_KINDS and any(
                    r['source_id'] not in source_map for r in claim['source_refs'])):
                raise ContextError('INQUIRY_MUST_USE_CURRENT_SESSION')
        if claim['kind']=='SESSION_TOPIC' and not re.fullmatch(r'[a-z][a-z0-9-]{0,39}',claim['text']):
            raise ContextError('INVALID_SESSION_TAG')
        if claim['kind'] in INQUIRY_KINDS and (not claim['subject_id'] or claim['basis']!='INFERRED' or not any(
                r['source_id'] in source_map and source_map[r['source_id']]['subject_id']==claim['subject_id'] and
                source_map[r['source_id']]['kind']=='TRANSCRIPT' and
                source_map[r['source_id']]['data'].get('speaker')=='CHILD' for r in claim['source_refs'])):
            raise ContextError('INQUIRY_REQUIRES_CHILD_EVIDENCE')
        if not 1<=len(claim['text'].strip())<=1600 or not re.fullmatch(r'[A-Z_]{2,60}',claim['kind']):
            raise ContextError('INVALID_COMPILE_CLAIM')
        if claim['kind'] in ('IQ','PERSONALITY','INTELLIGENCE_SCORE','CHILD_DIAGNOSIS'):
            raise ContextError('PROHIBITED_CHILD_LABEL')
        if claim['kind']=='PARENT_PHILOSOPHY' and claim['basis']!='EXPLICIT':
            raise ContextError('INFERRED_PHILOSOPHY_NOT_EXPLICIT')
        if claim['basis']=='EXPLICIT' and any(all_refs[r['source_id']]['kind']=='TRANSCRIPT' and
                all_refs[r['source_id']].get('data',{}).get('speaker')!='PARENT' for r in claim['source_refs']) and claim['kind']=='PARENT_PHILOSOPHY':
            raise ContextError('CHILD_CANNOT_STATE_PARENT_PHILOSOPHY')
        for field in ('valid_from','valid_to'):
            if claim[field] is not None:
                from datetime import datetime
                try: datetime.fromisoformat(claim[field])
                except (ValueError,TypeError): raise ContextError('INVALID_CLAIM_TIME') from None
        if claim['valid_from'] and claim['valid_to'] and claim['valid_to']<claim['valid_from']:
            raise ContextError('INVALID_CLAIM_INTERVAL')
        eid=local.get(claim['entity_id'],claim['entity_id'])
        if eid and eid not in known and eid not in local.values(): raise ContextError('UNKNOWN_CLAIM_ENTITY')
        result['claims'].append(dict(claim,entity_id=eid,recorded_at=now()))
    if sum(item['kind'] in INQUIRY_KINDS for item in result['claims'])>1:
        raise ContextError('MULTIPLE_NEXT_INQUIRIES')
    allowed=set(known)|set(local.values())|set(all_refs)
    for link in value['links']:
        check_refs(link['source_refs'])
        frm=local.get(link['from_id'],link['from_id']);to=local.get(link['to_id'],link['to_id'])
        if frm not in allowed or to not in allowed or frm==to or not re.fullmatch(r'[A-Z_]{2,80}',link['relation']):
            raise ContextError('INVALID_CONTEXT_LINK')
        result['links'].append(dict(link,from_id=frm,to_id=to))
    supported=[cid for cid in value['supersedes'] if cid in existing_claims]
    unknown_count=len(value['supersedes'])-len(supported)
    if unknown_count:
        logging.getLogger(__name__).warning('Compiler ignored %d unknown supersession reference(s)',unknown_count)
    if len(supported)!=len(set(supported)): raise ContextError('DUPLICATE_SUPERSESSION')
    for cid in supported:
        old=existing_claims[cid]
        if supersession_replacement(old, result['claims']) is None:
            raise ContextError('UNSUPPORTED_SUPERSESSION')
        result['supersedes'].append(cid)
    if unknown_count and not any(result.values()):
        result['preserve_previous'] = True
    return result


class CompilerWorker:
    def __init__(self,repository,compiler=None,family=None):
        self.repository=repository;self.compiler=compiler or DisabledCompiler()
        self.stop_event=Event();self.thread=None
        self.family=family
        self.live_session=None
    def run_once(self):
        job=self.repository.claim_job(self.family)
        if not job: return False
        telemetry = getattr(getattr(self.compiler, 'provider', None), 'telemetry', ())
        if not isinstance(telemetry, list):
            telemetry = ()
        meter_start = len(telemetry)
        try:
            inputs, basis = self.repository.compiler_input(job)
            # Oversized work is reported; the original evidence remains stored and searchable.
            if len(str(inputs))>180000: raise ContextError('COMPILE_INPUT_TOO_LARGE')
            # An automatic compile of a finished conversation belongs to the same
            # session allowance. Independent uploads have their own lifecycle.
            from ..ede.usage_cost import measure_session
            sid = job['scope'].removeprefix('session:') if job['scope'].startswith('session:') else None
            with measure_session(sid):
                value=self.compiler.compile(deepcopy(inputs))
            output = prepare_output(value, inputs, job['family_id']+':'+job['scope'])
            outcome = self.repository.publish(job, output, self.compiler.mode, basis=basis)
        except Exception as error:
            outcome=str(error) if isinstance(error,ContextError) else 'COMPILER_PROVIDER_OR_VALIDATION_ERROR'
            self.repository.fail_job(job,outcome[:100],self.compiler.mode)
        requests = telemetry[meter_start:]
        usage = [record.get('usage') or {} for record in requests]
        metered = [row for row in usage if isinstance(row, dict)
                   and all(type(row.get(key)) is int for key in ('input_tokens','output_tokens'))]
        logging.getLogger(__name__).info(
            'Family compiler scope=%s attempt=%d outcome=%s requests=%d metered=%d input_tokens=%s output_tokens=%s',
            'session' if job['scope'].startswith('session:') else 'source', job['attempts'], outcome, len(requests),
            len(metered), sum(row['input_tokens'] for row in metered) if metered else None,
            sum(row['output_tokens'] for row in metered) if metered else None)
        return True
    def start(self):
        if self.thread: return
        if self.compiler.mode!='COMPILER_NOT_CONFIGURED':self.repository.resume_jobs(self.family)
        def run():
            from time import monotonic
            from .retention import sweep
            next_retention=0
            while not self.stop_event.is_set():
                if self.family and monotonic()>=next_retention:
                    next_retention=monotonic()+300
                    try:
                        if (self.live_session is None or not self.live_session()) and self.repository.status(self.family)['consent']:
                            sweep(self.repository,self.family,live_session=self.live_session)
                    except Exception:
                        import logging
                        logging.getLogger(__name__).exception('Family retention sweep failed')
                try: worked=self.run_once()
                except Exception: worked=False
                self.stop_event.wait(.05 if worked else .5)
        self.thread=Thread(target=run,daemon=True,name='family-compiler');self.thread.start()
    def close(self):
        self.stop_event.set()
        if self.thread: self.thread.join(timeout=2)
