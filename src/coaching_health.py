"""Text-free pipeline counters: silence, blocked input and errors stay distinct."""
from collections import Counter
from copy import deepcopy
from math import isfinite
from statistics import median


_METRICS = frozenset(('rendered_valid', 'no_eligible_parent_turn_in_full_window', 'parent_turn_without_match',
    'incomplete_unmatched_windows', 'reviewed_use_within_15s', 'verbatim_only_within_15s',
    'next_child_turn_eligible', 'next_child_reason_or_new_idea_observed', 'child_audio_to_paint_samples',
    'child_audio_to_paint_median_ms', 'text_requests', 'priced_text_responses', 'estimated_text_cost_usd'))


def retained_metrics(payload):
    values = payload.get('beta_metrics') if isinstance(payload, dict) else None
    if not isinstance(values, dict):
        return {}
    clean = {key: value for key, value in values.items() if key in _METRICS
             and (value is None or type(value) in (float, int) and isfinite(value) and value >= 0)}
    return {'beta_metrics': clean} if clean else {}


def session_metrics(app, now_ms):
    """One numeric-only beta sample at close. Count evidence of use, with explicit missingness."""
    from .ede.contracts import reliable_turn
    from .ede.state import normalize
    state = app.engine.state
    native = state.controls.get('soniox_native_confidence_trial', False)
    turns = sorted((t for t in state.turns.values() if t['transcript_status'] in ('FINAL', 'CORRECTED')),
                   key=lambda t: t['start_ms'])
    eligible = {t['turn_id']: t for t in turns if reliable_turn(t, soniox_trial=native)}
    parents = [t for t in eligible.values() if t['speaker'] == 'PARENT']
    observed = {move['turn_id'] for decision in state.decisions for move in decision.get('child_move_evidence', ())
                if move['kind'] in ('CLAIM_WITH_REASON', 'NEW_IDEA') and move['turn_id'] in eligible
                and eligible[move['turn_id']]['speaker'] == 'CHILD'
                and eligible[move['turn_id']]['transcript_version'] == move['transcript_version']}
    attributed = {}
    for opportunity in state.learning_history:
        if not opportunity.get('invalidated') and opportunity.get('display_id'):
            for review in opportunity.get('reviews', ()):
                attributed.setdefault(opportunity['display_id'], set()).update(review['parent_use_turn_ids'])
    cards = [r for r in state.display_history if not r.get('invalidated') and r.get('rendered_at_ms') is not None]
    stats = dict(rendered_valid=len(cards), no_eligible_parent_turn_in_full_window=0, parent_turn_without_match=0,
                 incomplete_unmatched_windows=0, reviewed_use_within_15s=0, verbatim_only_within_15s=0,
                 next_child_turn_eligible=0, next_child_reason_or_new_idea_observed=0)
    assigned = set()
    delays = []
    # Prevent one spoken question from crediting two similar cards. Newest render wins.
    for card in sorted(cards, key=lambda r: r['rendered_at_ms'], reverse=True):
        timing = card.get('delivery_timing') or {}
        sample = timing.get('estimated_child_audio_end_to_paint_ms')
        audio = timing.get('cited_child_audio') or {}
        anchored = eligible.get(audio.get('turn_id'))
        if type(sample) is int and anchored and anchored['speaker'] == 'CHILD':
            delays.append(sample)
        at = card['rendered_at_ms']
        in_window = [t for t in parents if at <= t['start_ms'] <= at+15000]
        cited = attributed.get(card['display_id'], set())
        wording = normalize((card.get('guidance') or {}).get('message', ''))
        # Very short interjections, and questions already spoken before display, are ambiguous.
        exact = len(wording) >= 8 and not any(t['start_ms'] < at and normalize(t['text']) == wording for t in parents)
        matches = [t for t in in_window if t['turn_id'] not in assigned and
                   (t['turn_id'] in cited or exact and normalize(t['text']) == wording)]
        if not matches:
            if now_ms < at+15000:
                stats['incomplete_unmatched_windows'] += 1
            elif in_window:
                stats['parent_turn_without_match'] += 1
            else:
                stats['no_eligible_parent_turn_in_full_window'] += 1
            continue
        parent = next((t for t in matches if t['turn_id'] in cited), matches[0])
        assigned.add(parent['turn_id'])
        stats['reviewed_use_within_15s' if parent['turn_id'] in cited else 'verbatim_only_within_15s'] += 1
        # An unknown voice or low-confidence first answer cannot be skipped to credit a later one.
        after = next((t for t in turns if t['speaker'] != 'PARENT' and
                      (t['start_ms'] >= parent['start_ms'] or t['end_ms'] > parent['start_ms'])), None)
        if (after and after['turn_id'] in eligible and after['speaker'] == 'CHILD'
                and after['start_ms'] >= parent['end_ms']):
            stats['next_child_turn_eligible'] += 1
            if after['turn_id'] in observed:
                stats['next_child_reason_or_new_idea_observed'] += 1

    provider = getattr(app.engine.reasoner, 'provider', None)
    meter = getattr(type(provider), 'session_accounting', None)
    calls, telemetry = meter(provider, state.session_id) if callable(meter) else (0, ())
    priced = [r['estimated_cost_usd'] for r in telemetry if type(r.get('estimated_cost_usd')) in (int, float)
              and isfinite(r['estimated_cost_usd']) and r['estimated_cost_usd'] >= 0]
    incomplete_cost = getattr(app, '_restored_metrics_incomplete', False) or provider is not None and not callable(meter)
    jobs = getattr(app, 'coaching_jobs', None)
    busy = bool(jobs and (jobs.view_futures() or jobs.ledger_future and not jobs.ledger_future.done()
                          or jobs.partial_draft.busy or any(not f.done() for f in jobs.draining))
                or getattr(getattr(app, 'parent_chat', None), 'pending', False))
    stats.update(child_audio_to_paint_samples=len(delays), child_audio_to_paint_median_ms=median(delays) if delays else None,
                 text_requests=None if incomplete_cost else calls, priced_text_responses=len(priced),
                 estimated_text_cost_usd=round(sum(priced), 8) if len(priced)==calls and not incomplete_cost and not busy else None)
    return stats


def summary(app):
    engine=app.engine
    if engine is None:
        previous=getattr(app,'last_coaching_health',None)
        return dict(deepcopy(previous),previous_session=True) if previous else dict(stage='NOT_STARTED',model_requests=0,cards_displayed=0)
    provider=getattr(engine.reasoner,'provider',None)
    meter=getattr(type(provider),'session_accounting',None)
    if callable(meter):
        model_requests,records=meter(provider,engine.state.session_id)
    else:
        records=getattr(provider,'telemetry',[])[getattr(app,'_telemetry_start',0):]
        model_requests=max(0,getattr(provider,'calls',len(records))-getattr(app,'_provider_calls_start',0))
    records=[r for r in records if r.get('task','COACHING') in (
        'COACHING','LIVE_CARD','LIVE_LEDGER','RELEVANCE_CHECK','NUDGE_REVIEW','SPEAKER_ATTRIBUTION','DISCUSSION_SCOPE','PRESESSION_PREPARATION')]
    turns=[t for t in engine.state.turns.values() if t['transcript_status'] in ('FINAL','CORRECTED')]
    latest=engine.state.latest_turn()
    evidence=app.turn_evidence(latest) if latest else None
    last=engine.state.decisions[-1] if engine.state.decisions else {}
    error=last.get('error')
    pending=bool(app.coaching_jobs and (app.coaching_jobs.future or app.coaching_jobs.pending))
    card=engine.state.active_card
    if engine.reasoner.mode!='REAL_LLM':stage='TRANSCRIPTION_ONLY'
    elif error and (error.startswith('PROVIDER_') or error in ('CALL_BUDGET_EXHAUSTED','INVALID_REASONER_OUTPUT','INVALID_RELEVANCE_CHECK','REASONER_JOB_FAILED')) and not pending:stage='ERROR'
    elif pending:stage='WORKING'
    elif card:stage='DISPLAYED' if card.get('rendered_at_ms') is not None else 'AWAITING_DISPLAY'
    elif not latest or latest['transcript_status'] not in ('FINAL','CORRECTED'):stage='LISTENING'
    elif not evidence['eligible']:stage='TRANSCRIPT_BLOCKED'
    elif latest['speaker'] not in ('PARENT','CHILD'):stage='ROLES_PENDING'
    elif last.get('decision')=='WAIT':stage='WAIT'
    else:stage='WITHHELD'
    return dict(stage=stage,previous_session=False,
        model_requests=model_requests,
        model_responses=sum(r.get('status')=='completed' for r in records),
        model_errors=sum(bool(r.get('error')) for r in records),
        final_turns=len(turns),eligible_turns=sum(
            (evidence if t is latest else app.turn_evidence(t))['eligible'] for t in turns),
        turns_with_roles=sum(t['speaker'] in ('PARENT','CHILD') for t in turns),
        cards_issued=len(engine.state.display_history),
        cards_displayed=sum(c.get('rendered_at_ms') is not None for c in engine.state.display_history),
        displayed_card_kinds=dict(Counter(c['kind'] for c in engine.state.display_history
            if c.get('kind') and c.get('rendered_at_ms') is not None)),
        last_error=error,last_reason_codes=last.get('reason_codes',[]),
        transcript_gate=evidence['reason'] if evidence else None,
        decision_reasons=dict(Counter(r for d in engine.state.decisions for r in d.get('reason_codes',[]))))
