"""Run one pre-registered live lunch arm using only the bounded public excerpt."""
import argparse
from copy import deepcopy
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
from time import time
from unittest.mock import patch

from src.ede.engine import Engine
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.state import ConversationState

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'reports/grounding-lunch-20261125'
ARCHIVE = ROOT / '.local/school-lunch-continuous-20261123/audit.json.gz'


def source_engine(reasoner):
    with gzip.open(ARCHIVE, 'rt', encoding='utf-8') as file:
        run = json.load(file)['run']
    events = [e for e in run['events'] if e.get('event_type') == 'TRANSCRIPT_FINAL'
              and e['turn_id'] in {f't{i}' for i in range(75, 88)}]
    assert [e['turn_id'] for e in events] == [f't{i}' for i in range(75, 88)]
    clock = events[-1]['received_at_ms']
    state = ConversationState(events[0]['session_id'], 'School lunch time')
    engine = Engine(state, reasoner, stack_enabled=True)
    engine.controls(consent_active=True)
    for event in events:
        engine.push({k: v for k,v in event.items() if k not in ('state_version','received_at_monotonic_ns')})
    snapshot = state.snapshot(clock)
    snapshot['delivery_policy'] = dict(mode='SCHEDULED_TALKING_POINT', fresh_contribution_required=True,
                                       interval_ms=20000, slot_id=1, due_at_ms=clock, cadence_is_target=True)
    return engine, snapshot


def run_arm(arm):
    coach = GuidedReasoner(allow_paid_api=True, max_calls=1, enable_search=False)
    engine, snapshot = source_engine(coach)
    provider = coach.provider
    send = provider.request
    def dispatch(packet, **options):
        assert options.get('task') == 'COACHING'
        assert [t['turn_id'] for t in packet['session_evidence']] == [f't{i}' for i in range(75,88)]
        digest = lambda value: sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        reservation = dict(arm=arm, attempt=1, task='COACHING', model=provider.model,
            reasoning_effort=provider.reasoning_effort, input_hash=digest(packet),
            schema_hash=digest(options['output_schema']), prompt_hash=sha256(options['prompt'].encode()).hexdigest(),
            prepared_at=time())
        with (OUT/f'{arm}-reservation.json').open('x',encoding='utf-8') as file:
            json.dump(reservation,file,indent=2); file.flush(); os.fsync(file.fileno())
        output = send(packet, **options)
        (OUT/f'{arm}-output.json').write_text(json.dumps(output,indent=2),encoding='utf-8')
        return output
    provider.request = dispatch
    candidate = engine.prepare_snapshot(deepcopy(snapshot))
    decision = engine.commit(candidate, snapshot['now_ms'])
    result = dict(mode='FRESH_REAL_MODEL_PUBLIC_EXCERPT', arm=arm, requests=provider.calls,
                  telemetry=provider.telemetry, decision=decision['decision'],
                  validation=candidate.get('validation_error'), error=candidate.get('error'),
                  guidance=candidate['reasoning'].get('guidance'), issued=[r['guidance']['message']
                    for r in engine.state.display_history if r.get('guidance')],
                  browser_verified=False, observed_family_use=False)
    (OUT/f'{arm}-result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps({k:result[k] for k in ('arm','requests','decision','error','guidance')},ensure_ascii=True))


def recheck_final():
    from .planned_session_trace import check_archived_grounding
    results = {'archived_card_10':check_archived_grounding(ARCHIVE)}
    for arm in ('before','after'):
        raw = json.loads((OUT/f'{arm}-output.json').read_text(encoding='utf-8'))
        with patch.dict(os.environ, {'OPENAI_API_KEY':'offline-replay'}):
            coach = GuidedReasoner(allow_paid_api=True, max_calls=1, enable_search=False)
        engine, snapshot = source_engine(coach)
        with patch.object(coach.provider, 'request', return_value=deepcopy(raw)):
            candidate = engine.prepare_snapshot(snapshot)
            decision = engine.commit(candidate, snapshot['now_ms'])
        assert coach.provider.calls == 0
        results[arm] = dict(decision=decision['decision'], validation_error=candidate['validation_error'],
                            guidance=decision.get('guidance'))
    results['new_paid_requests'] = 0
    (OUT/'current-replay.json').write_text(json.dumps(results,indent=2),encoding='utf-8')
    return results


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('arm',choices=('before','after','recheck'))
    parser.add_argument('--allow-paid-api',action='store_true')
    args = parser.parse_args()
    if args.arm == 'recheck':
        print(json.dumps(recheck_final()))
    elif args.allow_paid_api:
        run_arm(args.arm)
    else:
        parser.error('A new run requires --allow-paid-api and authorization for that arm.')
