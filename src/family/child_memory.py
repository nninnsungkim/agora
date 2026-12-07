"""Child-owned, source-backed material shared by the notebook and session packs."""
from collections import defaultdict
from hashlib import sha256
import json
import unicodedata

from .evidence import distinct_source_refs, reliable_source
from .repository import now, ref


PROFILE = {'INTEREST_TOPIC', 'INTEREST_ACTIVITY', 'CHILD_CONTEXT', 'GRADE', 'VOCABULARY',
           'SUPPORT_PREFERENCE', 'DO_NOT_RAISE', 'THINKING_HABIT'}
IDEAS = {'IDEA', 'CHILD_IDEA', 'PROJECT', 'EXPERIENCE'}
QUESTIONS = {'OPEN_QUESTION'}
GROWTH = {'REASONING_OBSERVATION', 'GROWTH_OBSERVATION', 'CHILD_REFLECTION', 'HIGHLIGHT', 'LEARNING_TOPIC'}
EDIT_KINDS = PROFILE | IDEAS | QUESTIONS | GROWTH
NOTE_NAMES = {'profile':'Child profile', 'ideas':'Ideas to try', 'questions':'Open questions',
              'growth':'Moments worth keeping', 'sessions':'Conversation summaries'}
KO_NAMES = {'profile':'아이 소개', 'ideas':'해 보고 싶은 일', 'questions':'남은 궁금증',
            'growth':'기억할 순간', 'sessions':'대화 요약'}
DESCRIPTIONS = {
    'en': ('What helps this child and what to leave out.', 'Ideas the child might want to try.',
           'Questions left open for another day.', 'Dated observations and the words behind them.',
           'What the family explored together.'),
    'ko': ('아이에게 도움이 되는 방식과 피하고 싶은 주제', '아이가 시도해 볼 만한 아이디어',
           '다음에 다시 꺼낼 궁금증', '기억해 둘 순간과 그때 나온 말', '함께 이야기하고 알아본 것'),
}


def normalized(text):
    return ' '.join(unicodedata.normalize('NFKC', text).casefold().strip(' .!?').split())


def memory_items(listing, child_id, at=None):
    if not child_id:
        return []
    at = at or now()
    sources = {s['id']:s for s in listing['sources'] if not s.get('deleted') and s['occurred_at'] <= at}
    owners = {p['id'] for p in listing['people'] if p['kind']=='CHILD'}
    if child_id not in owners:
        return []
    groups = {}
    rejected = set()
    job_scopes={job['id']:job['scope'] for job in listing.get('jobs',())}
    topic_entities={e['id'] for e in listing.get('entities',()) if e.get('subject_id') in (None,child_id)
                    and e['kind'] in ('TOPIC','ACTIVITY','INTEREST','INQUIRY') and e.get('active',True)}
    child_sessions={e['id'] for e in listing.get('entities',()) if e['kind']=='SESSION' and e.get('subject_id')==child_id}

    def offer(kind, text, basis, evidence, origin, topics=(), aliases=(), source_id=None, claim_id=None,entity=None):
        if not text.strip() or not evidence:
            return
        # The compiler may explicitly link differently worded observations to
        # an existing topic. A shared tag alone never establishes identity.
        key = (kind, normalized(text)) if not entity else (kind,'',entity)
        occurred=max(s['occurred_at'] for s in evidence)
        group = groups.setdefault(key, dict(kind=kind, text=text, basis=basis, attribution=origin,
            source_refs=[], sessions=set(), observations=set(), topics=set(), aliases=set(),
            occurred_at='', source_id=source_id,claim_ids=[],wordings=set()))
        group['wordings'].add((kind,normalized(text)))
        if entity and occurred>group['occurred_at']:
            group['text']=text
        if claim_id:
            group['claim_ids'].append(claim_id)
        group['source_refs'] = distinct_source_refs([*group['source_refs'], *(ref(s) for s in evidence)])
        group['sessions'].update(s['session_id'] for s in evidence if s.get('session_id'))
        group['occurred_at'] = max(group['occurred_at'], *(s['occurred_at'] for s in evidence))
        group['topics'].update(topics)
        group['aliases'].update(aliases)
        if origin != 'AI' and (group['attribution']=='AI' or source_id):
            group.update(basis=basis, attribution=origin, source_id=source_id)
        if origin=='CHILD' and any((s['kind']=='TRANSCRIPT' and s['data'].get('speaker')=='CHILD' and text==s['text'])
                or (s['kind']=='SESSION_DIGEST' and any(q.get('text')==text for q in s['data'].get('quotes',())))
                for s in evidence):
            group['verbatim']=True
        return group

    def valid(refs):
        rows = [sources.get(r['source_id']) for r in refs]
        if not rows or any(not s or s['revision']!=r['revision'] or not reliable_source(s)
                           or (s['subject_id'] in owners and s['subject_id']!=child_id)
                           for s,r in zip(rows,refs)):
            return []
        return rows

    for s in sources.values():
        if s['subject_id'] != child_id:
            continue
        meta=s['data']
        if meta.get('origin')!='FAMILY_NOTEBOOK':
            continue
        support=valid(meta['source_refs']) if meta.get('source_refs') else []
        if meta.get('source_refs') and not support:
            continue
        if meta.get('replaces'):
            rejected.add(tuple(meta['replaces']))
        if meta.get('decision')=='DISMISS':
            continue
        kind=meta.get('memory_kind')
        if kind in EDIT_KINDS:
            # An adult recording a child's words remains an attributed parent report.
            origin='CHILD' if kind=='HIGHLIGHT' and support and ((support[0]['kind']=='TRANSCRIPT'
                and support[0]['data'].get('speaker')=='CHILD' and s['text']==support[0]['text'])
                or (meta.get('retained_quote') and support[0]['kind']=='SESSION_DIGEST')) else 'PARENT'
            offer(kind,s['text'],'EXPLICIT',[s,*support],origin,source_id=s['id'])
    for c in listing['claims']:
        if not c.get('active',True) or (c.get('valid_to') and c['valid_to']<=at) or (c.get('valid_from') and c['valid_from']>at):
            continue
        kind=c['kind']
        if kind not in EDIT_KINDS | {'SESSION_SUMMARY'}:
            continue
        evidence=valid(c['source_refs'])
        session_ids={s['session_id'] for s in evidence if s.get('session_id')}
        owned_summary=(kind=='SESSION_SUMMARY' and c['subject_id'] is None and
                       (any(s['subject_id']==child_id for s in evidence) or (session_ids and session_ids<=child_sessions)))
        if not evidence or (c['subject_id']!=child_id and not owned_summary):
            continue
        if any(s['data'].get('decision')=='DISMISS' for s in evidence):
            continue
        if kind=='DO_NOT_RAISE' and not any(s['data'].get('memory_kind')=='DO_NOT_RAISE' for s in evidence):
            continue
        def retained(s,who):
            return s['kind']=='SESSION_DIGEST' and s['data'].get('claim_attribution',{}).get(c['id'])==who
        child_words=all((s['kind']=='TRANSCRIPT' and s['data'].get('speaker')=='CHILD') or retained(s,'CHILD') for s in evidence)
        parent_words=all(s['kind'] in ('PARENT_NOTE','PHILOSOPHY','VOICE_NOTE','GROWTH_OBSERVATION') or retained(s,'PARENT') for s in evidence)
        directly_sourced=c['basis']=='EXPLICIT' or (c['basis']=='OBSERVED' and any(
            normalized(c['text'])==normalized(s['text']) for s in evidence))
        origin='CHILD' if directly_sourced and child_words else 'PARENT' if directly_sourced and parent_words else 'AI'
        concept=c.get('entity_id') if origin=='AI' and kind in ('INTEREST_TOPIC','INTEREST_ACTIVITY') else None
        identity=(next(iter(session_ids)) if kind=='SESSION_SUMMARY' and len(session_ids)==1 else
                  concept if concept in topic_entities else None)
        group=offer(kind,c['text'],c['basis'],evidence,origin,c.get('topics',()),c.get('aliases',()),claim_id=c['id'],entity=identity)
        sessions=session_ids
        scope=job_scopes.get(c.get('origin_job'),'')
        if group and scope.startswith('session:') and scope[8:] in sessions:
            group['observations'].add(scope[8:])
        elif group and len(sessions)==1:
            group['observations'].update(sessions)

    # A dated change of interest can remain readable only while its older
    # evidence still exists. Never expose erased or corrected source revisions.
    claim_rows={c['id']:c for c in listing['claims']}
    previous_by_id=defaultdict(list)
    for link in listing.get('links',()):
        if link.get('relation')!='SUPERSEDES' or not link.get('active',True):
            continue
        old=claim_rows.get(link['to_id'])
        latest=claim_rows.get(link['from_id'])
        if not old or not latest or old['subject_id']!=child_id or latest['subject_id']!=child_id:
            continue
        if old['kind']!=latest['kind'] or not valid(old['source_refs']) or not valid(link['source_refs']):
            continue
        previous_by_id[latest['id']].append(dict(text=old['text'],as_of=old.get('valid_from'),
                                                  source_refs=old['source_refs']))
    results=[]
    for row in groups.values():
        if row.pop('wordings') & rejected and not row['source_id']:
            continue
        row['session_ids']=sorted(row.pop('sessions'))
        observations=row.pop('observations')
        row['session_count']=len(observations) if row['attribution']=='AI' else len(row['session_ids'])
        row['promotable']=row['attribution']!='AI' or row['session_count']>=2
        row['topics']=sorted(row['topics'])
        row['aliases']=sorted(row['aliases'])
        history=[old for cid in row['claim_ids'] for old in previous_by_id.get(cid,())]
        if history:
            row['previous']=max(history,key=lambda old:old['as_of'] or '')
        results.append(row)
    return sorted(results,key=lambda v:(v['occurred_at'],v['kind'],v['text']),reverse=True)


def notebook_files(listing, child_id, language='en'):
    """Build bounded Markdown projections. Stable paths and hashes apply in the app and ZIP."""
    names=KO_NAMES if language=='ko' else NOTE_NAMES
    sections=defaultdict(list)
    for row in memory_items(listing,child_id):
        kind=row['kind']
        if kind=='SESSION_SUMMARY' and row['session_ids']:
            path='sessions/'+row['occurred_at'][:10]+'-'+row['session_ids'][0]
        elif (kind in PROFILE or kind=='REASONING_OBSERVATION') and row['promotable']:
            path='profile'
        elif kind in IDEAS:
            path='ideas'
        elif kind in QUESTIONS:
            path='questions'
        else:
            path='growth'
        sections[path].append(row)
    summarized={sid for rows in sections.values() for row in rows if row['kind']=='SESSION_SUMMARY'
                for sid in row['session_ids']}
    for digest in listing['sources']:
        if (digest['kind']!='SESSION_DIGEST' or digest.get('deleted') or digest.get('subject_id')!=child_id or
                not digest.get('session_id') or digest['session_id'] in summarized or not digest['text'].strip()):
            continue
        key='sessions/'+digest['occurred_at'][:10]+'-'+digest['session_id']
        sections[key].append(dict(kind='SESSION_SUMMARY',text=digest['text'],source_refs=[ref(digest)],
            attribution='RECORD',basis='RETAINED_RECORD',occurred_at=digest['occurred_at'],aliases=[],topics=[],
            session_ids=[digest['session_id']],session_count=1,source_id=None,claim_ids=[],promotable=False))
    files=[]
    for path in ['profile','ideas','questions','growth',*sorted(k for k in sections if k.startswith('sessions/'))]:
        category=path.split('/')[0]
        entries=[]
        lines=[]
        for row in sections[path]:
            who=({'CHILD':'아이 말','PARENT':'부모 메모','AI':'AI 관찰','RECORD':'대화 기록'} if language=='ko' else
                 {'CHILD':"Child's words",'PARENT':'Parent note','AI':'AI observation','RECORD':'Session record'})[row['attribution']]
            if row['attribution']=='CHILD' and not row.get('verbatim'):
                who='아이가 이야기한 내용' if language=='ko' else 'From the child’s account'
            if row['attribution']=='AI':
                who+=' · '+str(row['session_count'])+('회 대화' if language=='ko' else ' sessions')
            # Use the row editor for changes. Markdown-escape parent-supplied brackets and line breaks.
            safe=' '.join(row['text'].split()).replace('[','\\[').replace(']','\\]')
            if category=='sessions' and len(safe)>1650:
                safe=safe[:1649].rstrip()+'…'
            r=row['source_refs'][0]
            line=f"- [{who}] {safe} [[Sources/{r['source_id']}|{row['occurred_at'][:10]}]]"
            if row.get('previous'):
                old=row['previous']
                old_text=' '.join(old['text'].split()).replace('[','\\[').replace(']','\\]')
                label='이전 기록' if language=='ko' else 'Earlier'
                earlier=f" ({label}: {old_text} [[Sources/{old['source_refs'][0]['source_id']}|{(old['as_of'] or '')[:10] or label}]])"
                # Keep the current claim when an earlier account would fill the note.
                if len(earlier)<=300 and (path!='profile' or len((line+earlier).split())<=150):
                    line+=earlier
            candidate='\n'.join([*lines,line])
            if len(candidate)>2000 or (path=='profile' and len(candidate.split())>150):
                continue
            lines.append(line)
            entries.append(row)
        descriptions=dict(zip(NOTE_NAMES,DESCRIPTIONS.get(language,DESCRIPTIONS['en'])))
        attrs=dict(name=names[category],description=descriptions[category],aliases=sorted({v for r in entries for v in r['aliases']})[:8],
                   updated=max((r['occurred_at'] for r in entries),default='')[:10])
        body='\n'.join(lines)
        markdown='---\n'+'\n'.join(f'{k}: {json.dumps(v,ensure_ascii=False)}' for k,v in attrs.items())+'\n---\n\n'+body+'\n'
        identity=json.dumps([markdown,[r['source_refs'] for r in entries]],ensure_ascii=False,sort_keys=True)
        files.append(dict(path=f'Children/{child_id}/{path}.md',section=path,frontmatter=attrs,body=body,
                          markdown=markdown,version=sha256(identity.encode()).hexdigest()[:20],entries=entries))
    return files


def store_notebook_files(c,family,child,files):
    from sqlalchemy import delete, select
    from .models import memory_documents as docs
    scope=(docs.c.family_id==family,docs.c.child_id==child)
    stored=dict(c.execute(select(docs.c.path,docs.c.version).where(*scope)).all())
    for f in files:
        if stored.pop(f['path'],None)==f['version']:
            continue
        c.execute(delete(docs).where(*scope,docs.c.path==f['path']))
        c.execute(docs.insert().values(family_id=family,child_id=child,
            **{k:f[k] for k in ('path','frontmatter','body','version')}))
    if stored:
        c.execute(delete(docs).where(*scope,docs.c.path.in_(stored)))


class ChildNotebook:
    def __init__(self, service):
        self.service=service
        self.repo=service.repo
        self.family=service.family_id

    def _files(self, child):
        self.repo.person(self.family,child,'CHILD')
        return notebook_files(self.repo.listing(self.family,limit=10000), child, self.service.language)

    def read(self, payload):
        child=payload.get('child_id')
        with self.repo.plan_transaction() as c:
            files=self._files(child)
            store_notebook_files(c,self.family,child,files)
            return dict(files=files)

    def save(self, payload):
        from .repository import ContextError
        from uuid import UUID
        child=payload.get('child_id')
        mode=payload.get('mode','add')
        event=payload.get('event_id')
        try:
            UUID(event)
        except (TypeError,ValueError,AttributeError):
            raise ContextError('INVALID_EVENT_ID') from None
        removed=set()
        with self.repo.plan_transaction():
            self.repo.person(self.family,child,'CHILD')
            kind=payload.get('kind')
            text=payload.get('text','')
            data=dict(origin='FAMILY_NOTEBOOK',basis='PARENT_REPORTED',memory_kind=kind)
            if mode in ('edit','dismiss','confirm'):
                files=self._files(child)
                current=next((f for f in files if f['section']==payload.get('section') and f['version']==payload.get('version')),None)
                if current is None:
                    raise ContextError('NOTEBOOK_VERSION_CHANGED')
                index=payload.get('entry')
                if type(index) is not int or not 0<=index<len(current['entries']):
                    raise ContextError('NOTEBOOK_ENTRY_NOT_FOUND')
                old=current['entries'][index]
                kind=old['kind']
                if kind not in EDIT_KINDS:
                    raise ContextError('EDIT_ORIGINAL_SOURCE')
                data.update(memory_kind=kind,source_refs=old['source_refs'],replaces=[kind,normalized(old['text'])])
                if mode=='dismiss':
                    data['decision']='DISMISS'
                    text='Dismissed'
                elif mode=='confirm':
                    text=old['text']
                if old.get('source_id'):
                    record=self.repo.source(self.family,old['source_id'])
                    data['source_refs']=[r for r in old['source_refs'] if r['source_id']!=record['id']]
                    data['replaces']=record['data'].get('replaces',data['replaces'])
                    if record['data'].get('date_unknown'):
                        data['date_unknown']=True
                else:
                    record=None
                removed.update(r['source_id'] for r in old['source_refs'])
                result=self.write(child,text,data,event,previous=record,invalidated=removed)
            elif mode!='add' or kind not in EDIT_KINDS or kind=='HIGHLIGHT':
                raise ContextError('INVALID_NOTEBOOK_ACTION')
            else:
                result=self.write(child,text,data,event)
        if removed and mode in ('edit','dismiss'):
            self.service.invalidate_preparation(removed)
            self.service.rehearsal.invalidate_review()
            self.service.rehearsal.forget_sources(removed)
        return result

    def write(self, child, text, data, event, *, previous=None, invalidated=None):
        from .repository import ContextError
        if not isinstance(text,str) or not 1<=len(text.strip())<=500:
            raise ContextError('INVALID_NOTEBOOK_TEXT')
        return self.repo.put_source(self.family,external_key=previous['external_key'] if previous else 'memory:'+event,
            text_value=text,kind='PARENT_NOTE',subject_id=child,data=data,event_id=event,
            expected_revision=previous['revision'] if previous else None,
            invalidated=invalidated,
            occurred_at=previous['occurred_at'] if previous else None,
            queue=data.get('decision')!='DISMISS' and data['memory_kind'] not in ('DO_NOT_RAISE','HIGHLIGHT'))
