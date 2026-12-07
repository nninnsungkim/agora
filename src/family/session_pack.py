"""Build bounded, citable child context once, at session start."""
from hashlib import sha256
import json

from ..ede.contracts import mentions_excluded
from .context_evidence import relevance, specific_terms, tag_terms


PROFILE_FIELDS = {
    'INTEREST_TOPIC': 'interests', 'INTEREST_ACTIVITY': 'interests',
    'REASONING_OBSERVATION': 'habits', 'THINKING_HABIT': 'habits', 'SUPPORT_PREFERENCE': 'support',
    'GRADE': 'grade', 'VOCABULARY': 'vocabulary', 'DO_NOT_RAISE': 'do_not_raise',
}


def attach_child_context(pack, items, eligible, *, age, language, topic, hidden_sources=()):
    """Private source excerpts stay in the slow packet; short IDs share its citation contract."""
    brief = {'language': language}
    if age is not None:
        brief['age'] = age
    topic_links = {'ideas': [], 'open_questions': []}
    manifest = pack['source_manifest']
    existing = {tuple(sorted((r['source_id'],r['revision']) for r in e['source_refs'])): e['context_source_id']
                for e in manifest}
    evidence = {e['id']:e for e in pack['evidence']}
    query = specific_terms(topic or '')
    skipped_topics = set()
    restrictions = []
    compact_ids = set()
    ranked = []
    for item in items:
        if not item.get('promotable') or not item['source_refs'] or any(
                r['source_id'] not in eligible or eligible[r['source_id']]['revision'] != r['revision']
                for r in item['source_refs']):
            continue
        terms = specific_terms(' '.join([item['text'], *item.get('topics', []), *item.get('aliases', [])]))
        overlap = relevance(query, terms | tag_terms(item))
        if item['kind'] == 'DO_NOT_RAISE':
            terms_to_avoid = [v.strip() for v in [item['text'], *item.get('aliases', [])] if v.strip()]
            skipped_topics.update(terms_to_avoid)
            restrictions.append(dict(terms=terms_to_avoid,source_refs=item['source_refs']))
        ranked.append((item['kind']=='DO_NOT_RAISE', overlap, item.get('occurred_at') or '', item))
    restriction_scope = {'excluded_topics': skipped_topics}
    if skipped_topics:
        withheld = {sid for sid,row in evidence.items() if mentions_excluded(row['text'],restriction_scope)}
        pack['records'] = [r for r in pack['records'] if not mentions_excluded(r['text'],restriction_scope)
                           and not any(ref['source_id'] in withheld for ref in r['source_refs'])]
        allowed = {r['record_id'] for r in pack['records']}
        manifest[:] = [r for r in manifest if r['context_source_id'] in allowed]
        existing = {k:v for k,v in existing.items() if v in allowed}
        kept_evidence = {r['source_id'] for entry in manifest for r in entry['source_refs']}
        evidence = {sid:row for sid,row in evidence.items() if sid in kept_evidence}
        if mentions_excluded(pack.get('project_context'), restriction_scope):
            pack.pop('project_context',None)
    for _, overlap, _, item in sorted(ranked, key=lambda entry:entry[:3], reverse=True):
        kind = item['kind']
        key = PROFILE_FIELDS.get(kind)
        if key=='habits' and item.get('session_count',0)<2:
            continue
        target = brief
        if not key and overlap and kind in ('IDEA', 'CHILD_IDEA', 'OPEN_QUESTION'):
            key = 'open_questions' if kind=='OPEN_QUESTION' else 'ideas'
            target = topic_links
        if not key or len(target.get(key, [])) >= (3 if key=='interests' else 2):
            continue
        if key != 'do_not_raise' and (mentions_excluded(item['text'],restriction_scope)
                or any(mentions_excluded(eligible[r['source_id']]['text'],restriction_scope) for r in item['source_refs'])):
            continue
        # Two independent sessions suffice to support an observation; the notebook
        # retains the complete history. Avoid copying unbounded provenance per turn.
        refs = [r for r in item['source_refs'] if r['source_id'] not in hidden_sources]
        if len(refs)!=len(item['source_refs']) and not (item.get('source_id') and item.get('attribution')=='PARENT'):
            continue
        if not refs:
            continue
        by_session = {}
        for ref in refs:
            session_id=eligible[ref['source_id']].get('session_id')
            if session_id:
                by_session.setdefault(session_id,ref)
        independent = list(by_session.values())[:2]
        refs = (independent+[r for r in refs if r not in independent])[:4]
        lineage = tuple(sorted((r['source_id'],r['revision']) for r in refs))
        cid = existing.get(lineage)
        entry = {'text':item['text'][:220], 'source_id':cid or 'mem:'+sha256(repr(lineage).encode()).hexdigest()[:16],
                 'basis':item['basis']}
        proposal = [*target.get(key, []), entry]
        if target is brief and len(json.dumps({**brief, key:proposal}, ensure_ascii=False)) > 1200:
            continue
        if cid is None:
            if len(manifest)>=24:
                victim=next((entry for entry in reversed(manifest)
                             if entry['context_source_id'] not in compact_ids),None)
                if not victim:
                    continue
                dropped=victim['context_source_id']
                manifest.remove(victim)
                existing={k:v for k,v in existing.items() if v!=dropped}
                pack['records']=[r for r in pack['records'] if r['record_id']!=dropped]
            cid = entry['source_id']
            existing[lineage] = cid
            manifest.append(dict(context_source_id=cid,source_refs=refs))
            if key!='do_not_raise':
                for ref in refs:
                    sid = ref['source_id']
                    if sid not in evidence and sid not in hidden_sources:
                        row = eligible[sid]
                        evidence[sid] = {k:row[k] for k in ('id','revision','kind','subject_id','occurred_at')}
                        evidence[sid]['text'] = row['text'][:260]
        compact_ids.add(cid)
        target[key] = proposal
    cited={ref['source_id'] for entry in manifest for ref in entry['source_refs']}
    pack.update(child_brief=brief,topic_links=topic_links,topic_restrictions=restrictions,
                evidence=[r for sid,r in evidence.items() if sid in cited])


def prune_idle_checkpoints(connection, family, expired_ids):
    """Retire historical words from resumable sessions without losing their own turns or exposure counts."""
    from sqlalchemy import and_,select,update
    from .models import entities,sessions,sources
    ids=set(expired_ids)
    def affected(refs):
        return any(ref.get('source_id') in ids for ref in refs)
    # A highlighted quotation can be a separate parent note which will also be rewritten or expired.
    notes=connection.execute(select(sources.c.id,sources.c.data).where(sources.c.family_id==family,
        sources.c.deleted.is_(False),sources.c.data['origin'].as_string()=='FAMILY_NOTEBOOK'))
    ids.update(sid for sid,data in notes if affected(data.get('source_refs',())))
    selection=select(sessions.c.id,sessions.c.checkpoint,entities.c.source_refs).outerjoin(
        entities,and_(entities.c.id==sessions.c.id,entities.c.family_id==family,entities.c.kind=='SESSION')
        ).where(sessions.c.family_id==family,sessions.c.status=='LIVE')
    for sid,checkpoint,starting_refs in connection.execute(selection).all():
        if not checkpoint:
            continue
        pack=checkpoint.get('pinned_pack')
        legacy=pack is None
        lost_start=affected(starting_refs or ())
        displays=checkpoint.get('display_history',[])
        keys={entry['context_source_id'] for entry in (pack or {}).get('source_manifest',())
              if affected(entry['source_refs'])}
        old_restrictions=(pack or {}).get('topic_restrictions',[])
        restrictions=[entry for entry in old_restrictions if not affected(entry['source_refs'])]
        if not (legacy or keys or lost_start or len(restrictions)!=len(old_restrictions)
                or any(affected(row.get('context_sources',())) for row in displays)):
            continue
        if pack:
            pack['records']=[r for r in pack['records'] if r['record_id'] not in keys]
            pack['source_manifest']=[entry for entry in pack['source_manifest'] if entry['context_source_id'] not in keys]
            kept={r['source_id'] for entry in pack['source_manifest'] for r in entry['source_refs']}
            pack['evidence']=[r for r in pack['evidence'] if r['id'] in kept]
            pack['project_context']=None
            pack['topic_restrictions']=restrictions
            for field in ('child_brief','topic_links'):
                for key, rows in pack.get(field,{}).items():
                    if isinstance(rows,list):
                        pack[field][key]=[r for r in rows if r['source_id'] not in keys]
            pack['version']=sha256(json.dumps({k:v for k,v in pack.items() if k!='version'},
                                              sort_keys=True).encode()).hexdigest()
        # Earlier model output may have copied historical words even with an empty citation.
        # Preserve the ledger's timestamps for rate/ACK accounting across restart.
        for row in displays:
            row['invalidated']=True
            row['stack_active']=False
            for key in list(row):
                if key not in {'display_id','rendered_at_ms','displayed_at_ms','issued_at_ms','automatic',
                               'state_version','automatic_set_id','delivery_status','stack_active','invalidated'}:
                    del row[key]
        checkpoint.update(active_card=None,observations=[],decisions=[],invalidations=[],learning_history=[],
            presentation_events=[],route_progress={},interaction_context=None,
            knowledge_context=dict(mode='ON_DEMAND_SEARCH',status='NOT_CONFIGURED',review_status='NOT_VERIFIED',notes=[]),
            research_status={'status':'IDLE'},context_note='')
        checkpoint['learning_revision']=checkpoint.get('learning_revision',0)+1
        checkpoint['presentation_revision']=checkpoint.get('presentation_revision',0)+1
        values={'checkpoint':checkpoint}
        if lost_start or legacy:
            checkpoint.update(topic='Conversation',session_brief=None)
            values['topic']='Conversation'
        elif isinstance(checkpoint.get('session_brief'),dict):
            checkpoint['session_brief'].pop('session_preparation',None)
        connection.execute(update(sessions).where(sessions.c.family_id==family,sessions.c.id==sid)
                           .values(**values))
