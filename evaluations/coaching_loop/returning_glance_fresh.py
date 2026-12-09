"""Bounded, prefix-only production judgments for the returning-glance timing study."""
import argparse
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
from time import perf_counter, time

from . import returning_glance_book, returning_glance_inquiry, returning_glance_lunch
from .review_evidence import durable_dump
from src.ede.engine import Engine
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.state import ConversationState
from src.inquiry_routes import with_inquiry_routes


ROOT = Path(__file__).resolve().parents[2]
LOCAL = ROOT / '.local/returning-glance-20261126/fresh-model'
PUBLIC = ROOT / 'reports/returning-glance-20261126/fresh-checkpoints.json'
SPECS = (
    (returning_glance_lunch, 'School lunch time', [('t1','t14'),('t83','t96'),('t140','t151'),('t175','t183')]),
    (returning_glance_inquiry, 'How trees grow', [('t1','t7'),('t12','t18'),('t17','t24'),('t21','t27')]),
    (returning_glance_book, 'Reading a book about trees', [('b1','b3'),('b1','b6')]),
)


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def prefix(case, begin, end):
    ids = [t['id'] for t in case['turns']]
    return case['turns'][ids.index(begin):ids.index(end)+1]


def checkpoint(coach, topic, rows, case_id):
    state = ConversationState('glance-'+case_id+'-'+rows[-1]['id'], topic)
    state.session_brief = with_inquiry_routes(dict(title=topic, language='en'))
    engine = Engine(state, coach, stack_enabled=True)
    engine.controls(consent_active=True, context_consent_active=True)
    for turn in rows:
        at = turn['at_ms']
        engine.push(dict(turn_id=turn['id'], speaker=turn['role'], speaker_id=turn['role'].lower(),
            text=turn['text'], event_type='TRANSCRIPT_FINAL',
            start_ms=turn.get('start_ms',at), end_ms=turn.get('speech_end_ms',at),
            received_at_ms=at, source='PUBLISHED_TEXT_REPLAY', input_kind='SYNTHETIC_TEXT',
            role_source='MANUAL_INPUT', asr_confidence=None, speaker_confidence=None))
    at = rows[-1]['at_ms']
    snap = state.snapshot(at)
    snap['delivery_policy'] = dict(mode='SCHEDULED_TALKING_POINT', fresh_contribution_required=True,
        interval_ms=20_000, slot_id=1, due_at_ms=at, cadence_is_target=True)
    return engine, snap


def load_cases():
    cases = [(loader.load_case(), title, limits) for loader, title, limits in SPECS]
    science = cases[1][0]
    run, = returning_glance_inquiry._read('audit.json')['runs']
    events = {e['turn_id']:e for e in run['events'] if e.get('event_type')=='TRANSCRIPT_FINAL'}
    for turn in science['turns']:
        event = events[turn['id']]
        turn.update(start_ms=event['start_ms']-run['scheduled_opportunity_at_ms'],
                    speech_end_ms=event['end_ms']-run['scheduled_opportunity_at_ms'])
    return cases


def main(paid):
    cases = load_cases()
    protocol = dict(topics={c['id']: title for c,title,_ in cases},
        checkpoints={c['id']: limits for c,_,limits in cases}, requested_model='gpt-6.1-terra', effort='low',
        max_total=12, max_per_case=4, planned_calls=10, search=False, retries=False,
        protected_sha256={p:sha256((ROOT/p).read_bytes()).hexdigest() for p in
            ('src/ede/governor.py','src/ede/guided_reasoner.py','src/ede/paced_coaching_prompt.txt','src/soniox_live.py')},
        source_sha256={c['id']:digest(c['turns']) for c,_,_ in cases})
    if paid:
        LOCAL.mkdir(exist_ok=False, parents=True)
        PUBLIC.parent.mkdir(exist_ok=True, parents=True)
        durable_dump(LOCAL/'protocol.json', protocol)
    else:
        os.environ['OPENAI_API_KEY']='OFFLINE_FIXTURE'
    coach = GuidedReasoner(allow_paid_api=True, max_calls=12, enable_search=False,
        model='gpt-6.1-terra', reasoning_effort='low')
    send = coach.provider.request
    attempts = []
    results = dict(mode='FRESH_INDEPENDENT_PRODUCTION_PREFIX_CHECKPOINTS', protocol=protocol,
        timing='Source final receipt + actual prepare/commit wall time. Server issue only. No role inference, new ASR, scheduling or live-browser network delay.',
        parent_use=None, parent_ratings=None, cases=[])
    for case, topic, limits in cases:
        target = dict(id=case['id'], end_ms=case['end_ms'], cards=[], decisions=[])
        results['cases'].append(target)
        for begin, end in limits:
            rows = prefix(case, begin, end)
            engine,snap=checkpoint(coach, topic, rows, case['id'])
            rowids = [t['id'] for t in rows]
            cutoff=rows[-1]['at_ms']
            sent_before=len(attempts)
            def dispatch(packet, **options):
                if (len(attempts)>=12 or Counter(a['case'] for a in attempts)[case['id']]>=4
                        or len(attempts)!=sent_before or options.get('task')!='COACHING'
                        or options.get('photo') is not None or not packet.get('inquiry_routes')):
                    raise RuntimeError('Unexpected request outside fixed study')
                submitted = packet['session_evidence']
                if [(t['turn_id'],t['text'],t['speaker']) for t in submitted] != [
                        (t['id'],t['text'],t['role']) for t in rows]:
                    raise RuntimeError('Packet does not match predeclared source window')
                record = dict(attempt=len(attempts)+1,case=case['id'],cutoff=end,submitted_ids=rowids,
                    input_sha256=digest(packet),prompt_sha256=sha256(options['prompt'].encode()).hexdigest(),
                    schema_sha256=digest(options['output_schema']),status='RESERVED', reserved_at=time())
                attempts.append(record)
                if not paid:
                    raise ValueError('OFFLINE_INPUT_VERIFIED')
                durable_dump(LOCAL/'ledger.json',attempts)
                durable_dump(LOCAL/f"{case['id']}-{end}-input.json",packet)
                try:
                    output=send(packet,**options)
                    record['status']='RESPONSE'
                    durable_dump(LOCAL/f"{case['id']}-{end}-response.json",output)
                    return output
                except Exception as exc:
                    record.update(status='ERROR_NO_RETRY',error=str(exc)[:120])
                    raise
                finally:
                    record['completed_at']=time()
                    durable_dump(LOCAL/'ledger.json',attempts)
            coach.provider.request=dispatch
            start=perf_counter()
            candidate=engine.prepare_snapshot(snap)
            issue_at=cutoff+round(1000*(perf_counter()-start))
            decision=engine.commit(candidate,issue_at)
            available=cutoff+round(1000*(perf_counter()-start))
            if len(attempts)!=sent_before+1:
                raise RuntimeError(f"Checkpoint {case['id']}/{end} did not dispatch its validated request: {candidate.get('error')}")
            row=dict(cutoff_id=end, input_ids=rowids, cutoff_ms=cutoff,
                elapsed_ms=available-cutoff, available_ms=available, within_excerpt=available<=case['end_ms'],
                decision=decision['decision'], reasons=decision.get('reason_codes',[]),
                error=candidate.get('error'), validation_error=candidate.get('validation_error'),
                output_text=(candidate.get('reasoning',{}).get('guidance') or {}).get('message'),
                source_status='ARCHIVED_CONFIRMED_TEXT', actual_edge_ms=None)
            target['decisions'].append(row)
            for card in engine.state.display_history:
                guide=card['guidance']
                target['cards'].append(dict(id=card['display_id'], text=guide['message'],
                    at_ms=available, available_ms=available, end_ms=None, evidence_ids=guide['evidence_turn_ids'],
                    trigger_id=end, within_excerpt=available<=case['end_ms'], actual_edge_ms=None))
            results['requests_reserved']=len(attempts)
            if paid:
                durable_dump(PUBLIC,results)
                print(case['id'],end,row['decision'],row['elapsed_ms'],flush=True)
                if attempts[-1]['status']!='RESPONSE':
                    raise RuntimeError('Provider error; stopped without retry.')
    print(f"{'Fresh' if paid else 'Offline contract only'}: {len(attempts)} checkpoints.")


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--allow-paid-api',action='store_true')
    main(parser.parse_args().allow_paid_api)
