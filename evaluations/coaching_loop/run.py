"""Bounded sequential replay. No audio, family storage, web search, or retries."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from src.ede.contracts import empty_feedback_guidance
from src.ede.context import coaching_context
from src.ede.engine import Engine
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.state import ConversationState
from .cases import CASES
from .review import write_review

MAX_CALLS = 24
BASELINE_PROMPT = Path(__file__).resolve().parents[2] / 'reports/coaching-loop-20261113/real/prompt.txt'


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


class Capture:
    """Keep provider input/output before parsing and Governor filtering."""
    def __init__(self, provider):
        self.provider = provider
        self.sent = self.received = None

    def reason(self, context):
        self.sent = deepcopy(context)
        self.received = None
        value = self.provider.reason(context)
        self.received = deepcopy(value)
        return value


class ScriptedFixture:
    """Authored expected-shape replies exercise plumbing, never AI judgment."""
    mode = 'SCRIPTED_FIXTURE_NOT_AI'
    contract = 'guidance.v1.4'

    def __init__(self):
        self.checkpoint = None
        self.turn_ids = []
        self.snapshots = []

    def reason(self, snapshot):
        self.snapshots.append(deepcopy(snapshot))
        checkpoint = self.checkpoint
        value = empty_feedback_guidance(snapshot)
        message = checkpoint['fixture_message']
        if message:
            value['guidance'] = dict(message=message, confidence='HIGH',
                                     evidence_turn_ids=list(self.turn_ids))
        plan = checkpoint['fixture_plan']
        if message and not plan:
            plan = (None, checkpoint['draft_reason'], None,
                    'Recognize a specific observed change without claiming a lasting ability or causal benefit.')
        if plan:
            plan = dict(zip(('goal', 'opportunity', 'intended_child_action', 'support'), plan))
            plan['evidence_turn_ids'] = list(self.turn_ids)
        review = None
        history = snapshot.get('learning_history', [])
        if checkpoint['fixture_review'] and history:
            record = history[-1]
            turns = {turn['turn_id']: turn for turn in snapshot['session_evidence']}
            delivered = any(card['display_id'] == record.get('display_id') and
                            card.get('rendered_at_ms') is not None and not card.get('invalidated')
                            for card in snapshot['display_history'])
            parent_use = [tid for tid in self.turn_ids if delivered and turns[tid]['speaker'] == 'PARENT']
            first_parent = min((turns[tid]['start_ms'] for tid in parent_use), default=None)
            review = dict(opportunity_id=record['opportunity_id'],
                parent_use_turn_ids=parent_use,
                # A checkpoint can start with independent child progress.
                # That earlier speech is not a response to its later parent move.
                child_response_turn_ids=[tid for tid in self.turn_ids if turns[tid]['speaker'] == 'CHILD'
                    and (first_parent is None or turns[tid]['start_ms'] >= first_parent)],
                observation=checkpoint['fixture_review'])
        if plan or review:
            value['learning_update'] = dict(plan=plan, review=review)
        return value


def result_status(candidate, decision):
    if candidate.get('error') or decision.get('error'):
        return 'ERROR'
    if decision.get('issued'):
        return 'CARD'
    if decision['decision'] == 'WAIT' and 'NO_ADDED_GUIDANCE_VALUE' in decision['reason_codes']:
        return 'DELIBERATE_WAIT'
    return 'WITHHELD'


def run(out, *, allow_paid_api=False, max_calls=MAX_CALLS, model=None, reasoning_effort=None,
        profile='v14', suite='original', prompt_path=None):
    """One shared provider budget across all cases; stop after two consecutive errors."""
    if not 1 <= max_calls <= MAX_CALLS:
        raise ValueError('max_calls must be between 1 and 24.')
    if profile not in ('v14', 'v15') or suite not in ('original', 'paired'):
        raise ValueError('Unsupported coaching profile or evaluation suite.')
    if profile == 'v15' and not allow_paid_api:
        raise ValueError('Authored offline fixtures use v1.4 only. Use engine regression tests for offline v1.5 validation.')
    if suite == 'paired':
        from .paired_cases import CASES as cases
    else:
        cases = CASES
    selected_prompt = Path(prompt_path) if prompt_path else BASELINE_PROMPT if profile == 'v14' else None
    if allow_paid_api and selected_prompt is not None and not selected_prompt.is_file():
        raise ValueError('The selected baseline prompt does not exist; supply --prompt-path explicitly.')
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    capture = None
    if allow_paid_api:
        reasoner = GuidedReasoner(allow_paid_api=True, max_calls=max_calls, model=model,
            reasoning_effort=reasoning_effort, enable_search=False, context_enabled=True,
            feedback_enabled=True, delivery_enabled=profile == 'v15', prompt_path=selected_prompt)
        capture = Capture(reasoner.provider)
        reasoner.provider = capture
        (out / 'prompt.txt').write_text(capture.provider.prompt, encoding='utf-8')
    else:
        reasoner = ScriptedFixture()
    audit = dict(schema_version='coaching.loop-evaluation.v1', run_id=uuid4().hex,
        profile=profile, suite=suite,
        mode='REAL_MODEL_FICTIONAL_REPLAY' if allow_paid_api else 'SCRIPTED_FIXTURE_NOT_AI',
        max_calls=max_calls, paid_attempts=0, checkpoints_executed=0,
        model=capture.provider.model if capture else None,
        reasoning_effort=capture.provider.reasoning_effort if capture else None,
        prompt_sha256=capture.provider.prompt_hash if capture else None,
        live_search=False, retries=0, audio=False, family_storage=False,
        delivery='SIMULATED_RENDER_ACK_NOT_ACTUAL_PARENT_USE',
        timing='AUTHORED_TEXT_REPLAY_PLUS_MEASURED_REQUEST_TIME_NOT_MICROPHONE_TO_CARD',
        quality_review='PENDING_HUMAN_REVIEW', timing_targets='DRAFT',
        child_benefit='NOT_MEASURED', stop_reason=None, cases=[])
    consecutive_errors = 0
    for case in cases:
        if audit['stop_reason']:
            break
        if audit['checkpoints_executed'] >= max_calls:
            audit['stop_reason'] = 'GLOBAL_CALL_BUDGET_REACHED'
            break
        state = ConversationState('coaching-loop-' + case['id'], topic=case['title'])
        state.app_user_speaker_id = 'adult-1'
        engine = Engine(state, reasoner, require_render_ack=True)
        engine.controls(consent_active=True, context_consent_active=True)
        case_result = dict(id=case['id'], title=case['title'], lens=case['lens'], checkpoints=[])
        if 'pair_id' in case:
            case_result.update(pair_id=case['pair_id'], branch=case['branch'])
        audit['cases'].append(case_result)
        clock = 0
        turn_number = 0
        try:
            for index, checkpoint in enumerate(case['checkpoints'], 1):
                if audit['checkpoints_executed'] >= max_calls:
                    audit['stop_reason'] = 'GLOBAL_CALL_BUDGET_REACHED'
                    break
                new_turns = []
                for role, words in checkpoint['turns']:
                    turn_number += 1
                    start = clock + 1200
                    clock = start + max(1200, len(words.split()) * 300)
                    event = dict(turn_id=f't{turn_number}', speaker=role, text=words,
                        speaker_id='adult-1' if role == 'PARENT' else 'child-1',
                        start_ms=start, end_ms=clock, source='TIMED_TEXT',
                        input_kind='TIMED_TEXT', timing_source='AUTHORED_REPLAY',
                        role_source='AUTHORED_FIXTURE', asr_confidence=1, speaker_confidence=1)
                    engine.push(event)
                    new_turns.append(event)
                request_at = clock + 600
                snapshot = state.snapshot(request_at)
                if capture:
                    capture.sent = capture.received = None
                    telemetry_start = len(capture.provider.telemetry)
                else:
                    reasoner.checkpoint = checkpoint
                    reasoner.turn_ids = [turn['turn_id'] for turn in new_turns]
                started = perf_counter()
                candidate = engine.prepare(request_at)
                measured_call_ms = round((perf_counter() - started) * 1000, 3)
                commit_at = request_at + round(candidate['reasoner_elapsed_ms'])
                decision = engine.commit(candidate, commit_at)
                ack = None
                card = engine.presentation(commit_at)['card']
                if decision.get('issued'):
                    ack = engine.acknowledge_render(decision['display_id'], commit_at + 50,
                                                    client_kind='UNSPECIFIED')
                    card = engine.presentation(commit_at + 50)['card']
                telemetry = deepcopy(capture.provider.telemetry[telemetry_start:]) if capture else []
                if capture and len(telemetry) != 1:
                    audit['stop_reason'] = 'PROVIDER_ATTEMPT_COUNT_MISMATCH'
                row = dict(checkpoint=index, new_turns=new_turns,
                    draft_target=checkpoint['draft_target'], draft_reason=checkpoint['draft_reason'],
                    quality_review='PENDING', timing_review='PENDING',
                    context=deepcopy(capture.sent) if capture else coaching_context(snapshot),
                    provider_output=deepcopy(capture.received) if capture else None,
                    fixture_output=deepcopy(candidate['reasoning']) if not capture else None,
                    candidate=deepcopy(candidate), decision=deepcopy(decision),
                    status=result_status(candidate, decision), visible_card=deepcopy(card),
                    synthetic_render_ack=ack, learning_history=deepcopy(state.learning_history),
                    telemetry=telemetry, request_elapsed_ms=measured_call_ms,
                    scripted_latest_turn_end_ms=clock, replay_request_at_ms=request_at,
                    replay_commit_at_ms=commit_at,
                    replay_end_to_synthetic_render_ms=(commit_at + 50 - clock) if ack else None)
                case_result['checkpoints'].append(row)
                audit['checkpoints_executed'] += 1
                audit['paid_attempts'] = capture.provider.calls if capture else 0
                consecutive_errors = consecutive_errors + 1 if row['status'] == 'ERROR' else 0
                if capture and consecutive_errors >= 2:
                    audit['stop_reason'] = 'TWO_CONSECUTIVE_ERRORS_NO_RETRY_OR_FALLBACK'
                dump(out / 'audit.json', audit)
                clock = commit_at + (50 if ack else 0)
                if audit['stop_reason']:
                    break
        finally:
            engine.close()
    if audit['stop_reason'] is None:
        audit['stop_reason'] = 'COMPLETED'
    dump(out / 'audit.json', audit)
    write_review(out / 'review.html', audit)
    return audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True, help='New output directory; existing runs are never overwritten.')
    parser.add_argument('--allow-paid-api', action='store_true', help='Explicitly enable real paid text-only model attempts.')
    parser.add_argument('--max-calls', type=int, default=MAX_CALLS)
    parser.add_argument('--model')
    parser.add_argument('--reasoning-effort')
    parser.add_argument('--profile', choices=('v14', 'v15'), default='v14')
    parser.add_argument('--suite', choices=('original', 'paired'), default='original')
    parser.add_argument('--prompt-path', type=Path, help='Explicit prompt override; v14 otherwise freezes the previous real-run prompt.')
    args = parser.parse_args()
    audit = run(args.out, allow_paid_api=args.allow_paid_api, max_calls=args.max_calls,
                model=args.model, reasoning_effort=args.reasoning_effort,
                profile=args.profile, suite=args.suite, prompt_path=args.prompt_path)
    print(json.dumps({key:audit[key] for key in ('mode', 'checkpoints_executed', 'paid_attempts', 'stop_reason')}))


if __name__ == '__main__':
    main()
