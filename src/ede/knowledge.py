"""Resolve declared citations against server-owned retrieval results.

Source presence is a contract check, not independent factual verification.
"""


def cited_sources(snapshot, safeguards):
    refs = safeguards.get('knowledge_source_ids', [])
    if len(set(refs)) != len(refs):
        raise ValueError('DUPLICATE_KNOWLEDGE_SOURCE')
    if refs and not safeguards['requires_verified_knowledge']:
        raise ValueError('INCONSISTENT_KNOWLEDGE_USAGE')
    context = snapshot.get('knowledge_context') or {}
    available = {n['source_id']:n for n in context.get('notes', [])}
    if refs and (context.get('review_status') not in ('SOURCE_CHECKED_BY_AGENT','PROVIDER_CITED_SOURCE') or any(r not in available for r in refs)):
        raise ValueError('INVALID_KNOWLEDGE_SOURCE_REFERENCE')
    return [{k:available[r][k] for k in ('source_id','publisher','title','url','reviewed_on')} for r in refs]
