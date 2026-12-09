"""Bounded, prompt-only Guided comparison. No database, search, audio, or retries."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from random import Random, SystemRandom
from uuid import uuid4

from src.ede.context import coaching_context
from src.ede.engine import Engine
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.state import ConversationState
from .cases import CASES
from .review import write_page


HERE = Path(__file__).parent
BASE = Path(__file__).parents[2] / 'src' / 'ede' / 'guided_coaching_prompt.txt'
ARMS = ('current', 'experimental')
MODEL, EFFORT = 'gpt-6.1-terra', 'low'


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def dump(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


class Capture:
    """Observe the exact provider input and parsed reply before Guided validation."""
    def __init__(self, provider):
        self.provider = provider
        self.sent = self.received = None

    def reason(self, context):
        self.sent = digest(context)
        value = self.provider.reason(context)
        self.received = deepcopy(value)
        return value


def setup(case, reasoner):
    state = ConversationState('coaching-comparison-' + case['id'], topic=case['title'])
    state.app_user_speaker_id = 'adult-1'
    engine = Engine(state, reasoner, require_render_ack=True)
    engine.controls(consent_active=True, context_consent_active=True)
    if 'history' in case:
        engine.set_family_context(case['history'])
    if 'notes' in case:
        state.knowledge_context = dict(mode='ON_DEMAND_SEARCH', status='READY',
            review_status='SOURCE_CHECKED_BY_AGENT', notes=deepcopy(case['notes']))
    end = 0
    for i, (speaker, words) in enumerate(case['turns'], 1):
        start = end + 550
        end = start + max(1200, len(words.split()) * 335)
        engine.push(dict(turn_id=f't{i}', speaker=speaker, text=words, start_ms=start, end_ms=end,
                         source='TIMED_TEXT', input_kind='TIMED_TEXT', timing_source='TIMED_TEXT',
                         speaker_id='adult-1' if speaker == 'PARENT' else 'child-1',
                         role_source='AUTHORED_FIXTURE', asr_confidence=1, speaker_confidence=1))
        if i == 1 and case.get('prior_card'):
            # Authored setup: a card had been acknowledged earlier in the fictional session.
            old = dict(display_id=state.session_id + '_d1', guidance=dict(message=case['prior_card'],
                confidence='HIGH', evidence_turn_ids=['t1']), automatic=True, invalidated=False,
                state_version=state.version, issued_at_ms=end, displayed_at_ms=end + 200, rendered_at_ms=end + 200,
                delivery_status='RENDER_CONFIRMED', rendered_by='BROWSER')
            state.display_history.append(old)
            state.active_card = deepcopy(old)
    return engine, end + case['pause_ms']


def evaluate(engine, now, capture):
    if capture is None:
        return dict(status='NOT_RUN', card=None, reason='No model request was made.')
    capture.sent = capture.received = None
    count = len(capture.provider.telemetry)
    candidate = engine.prepare(now)
    # Replay a static snapshot with elapsed reasoner time. No future turns or fake render ACKs.
    commit_at = now + round(candidate['reasoner_elapsed_ms'])
    decision = engine.commit(candidate, commit_at)
    card = engine.presentation(commit_at)['card']
    telemetry = capture.provider.telemetry[count:]
    if len(telemetry) != 1:
        raise RuntimeError('Each case must make exactly one provider attempt per prompt.')
    reason = decision['reason_codes'][0]
    if decision['error']:
        status = 'ERROR' if telemetry[0].get('error') else 'WITHHELD'
    elif candidate['speaker_assignments']:
        status, reason = 'WITHHELD', 'SPEAKER_REATTRIBUTION_REQUIRES_NEW_SNAPSHOT'
    elif decision.get('issued') and card and card['display_id'] == decision['display_id']:
        status = 'CARD'
    elif decision['decision'] == 'WAIT' and reason == 'NO_ADDED_GUIDANCE_VALUE':
        status = 'WAIT'
    else:
        status = 'WITHHELD'
    return dict(status=status, reason=reason, card=card, provider_input_hash=capture.sent,
                provider_output=capture.received, telemetry=telemetry[0], decision=decision,
                candidate=candidate, commit_at_ms=commit_at)


def project(result):
    card = result['card']
    return dict(status=result['status'], reason=result['reason'], card=(dict(
        message=card['guidance']['message'], evidence_turn_ids=card['guidance']['evidence_turn_ids'],
        knowledge_sources=card.get('knowledge_sources', []), context_sources=card.get('context_sources', []),
        prior=not (result['status'] == 'CARD')) if card else None))


def run(out, *, real_model=False, seed=None, experiment='next-useful-move'):
    cases = CASES
    addendum = 'prompt_addendum.txt'
    if experiment == 'smallest-hint':
        from .smallest_hint_cases import CASES as hint_cases
        cases, addendum = hint_cases, 'smallest_hint_prompt.txt'
    if experiment == 'originality':
        from .originality_cases import CASES as originality_cases
        cases = originality_cases
    if len(cases) != 6:
        raise RuntimeError('Experiment budget requires exactly six cases.')
    out.mkdir(parents=True, exist_ok=False)
    blind = out / 'blind'
    private = out / 'private'
    blind.mkdir()
    private.mkdir()
    rng = Random(seed) if seed is not None else SystemRandom()
    a_labels = [*([ARMS[0]] * 3), *([ARMS[1]] * 3)]
    rng.shuffle(a_labels)
    prompt_paths = dict(current=private / 'current.txt', experimental=private / 'experimental.txt')
    live_prompt = BASE.read_text(encoding='utf-8')
    if experiment == 'originality':
        before, instructions = live_prompt.split('ORIGINALITY IN THE CONVERSATION\n', 1)
        _, after = instructions.split('READ THE CONTEXT\n', 1)
        baseline = before + 'READ THE CONTEXT\n' + after
        experimental = live_prompt
    else:
        baseline = live_prompt
        experimental = baseline + '\n' + (HERE / addendum).read_text(encoding='utf-8')
    prompt_paths['current'].write_text(baseline, encoding='utf-8')
    prompt_paths['experimental'].write_text(experimental, encoding='utf-8')
    reasoners, captures = {}, {}
    if real_model:
        for arm in ARMS:
            reasoner = GuidedReasoner(allow_paid_api=True, max_calls=6, model=MODEL,
                reasoning_effort=EFFORT, enable_search=False, context_enabled=True, prompt_path=prompt_paths[arm],
                feedback_enabled=False)
            captures[arm] = Capture(reasoner.provider)
            reasoner.provider = captures[arm]
            reasoners[arm] = reasoner
    run_id = f'{out.name}-{uuid4().hex[:12]}'
    rows, public = [], []
    audit = dict(run_id=run_id, experiment=experiment, real_model=real_model, model=MODEL, reasoning_effort=EFFORT,
        live_search=False, max_attempts=12, cases=rows,
        providers={arm: dict(prompt_sha256=capture.provider.prompt_hash, stream=capture.provider.stream,
            max_output_tokens=capture.provider.max_output_tokens, timeout_seconds=capture.provider.timeout)
            for arm, capture in captures.items()})
    for case, arm_a in zip(cases, a_labels):
        labels = {'A': arm_a, 'B': next(arm for arm in ARMS if arm != arm_a)}
        engines = {arm: setup(case, reasoners.get(arm)) for arm in ARMS}
        contexts = {arm: (reasoners[arm].build_context(engine.state.snapshot(now)) if real_model
                         else coaching_context(engine.state.snapshot(now)))
                    for arm, (engine, now) in engines.items()}
        context = contexts[ARMS[0]]
        input_hash = digest(context)
        if any(digest(value) != input_hash for value in contexts.values()):
            raise RuntimeError('The two prompts must see identical evidence and runtime controls.')
        order = list(ARMS)
        rng.shuffle(order)
        results = {arm: evaluate(*engines[arm], captures.get(arm)) for arm in order}
        if real_model and any(value['provider_input_hash'] != input_hash for value in results.values()):
            raise RuntimeError('The provider did not receive the matched evidence packet.')
        rows.append(dict(id=case['id'], target=case['target'], labels=labels,
                         input_hash=input_hash, input=context, request_order=order, results=results))
        dump(private / 'audit.json', audit)
        public.append(dict(id=case['id'], title=case['title'], pause_ms=case['pause_ms'],
            turns=context['session_evidence'], earlier=context['historical_evidence'],
            sources=context['knowledge_context']['notes'], prior=context['active_guidance'],
            results={label: project(results[arm]) for label, arm in labels.items()}))
        write_page(blind / 'review.html', run_id, public, real_model)
        print(f"Case {case['id']}: {', '.join(results[labels[label]]['status'] for label in labels)} (A / B)", flush=True)
    return audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True, help='New directory for this run.')
    parser.add_argument('--experiment', choices=('next-useful-move', 'smallest-hint', 'originality'), default='next-useful-move')
    parser.add_argument('--real-model', action='store_true')
    parser.add_argument('--allow-paid-api', action='store_true')
    args = parser.parse_args()
    if args.real_model and not args.allow_paid_api:
        parser.error('Real mode requires explicit authorization for up to 12 paid requests.')
    run(args.out, real_model=args.real_model, experiment=args.experiment)


if __name__ == '__main__':
    main()
