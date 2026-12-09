"""Continue two archived missing-review states; never freeze speech for a model.

Only --paid permits new model requests. --fixture uses authored transport replies
and may accelerate the logical clock. Neither mode exercises ASR, UI or learning
effects. The restored initial decisions are archived outputs, not new AI results.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from threading import Condition, Lock, RLock
from time import monotonic, sleep
from unittest.mock import patch

from src.ede.context import coaching_request_context
from src.ede.contracts import empty_attentive_guidance
from src.ede.reasoner import ProviderError
from .feedback_audit import read, save as atomic_save, seed
from .feedback_cases import CASES as INITIAL_CASES
from .feedback_continuations import CASES, CHECKPOINTS


ARCHIVE = Path('reports/feedback-loop-20261121')
START_MS = 32000
MAX_REQUESTS = 8
CASE_CAP = 4


def save(path, value):
    """Retry only transient Windows file replacement, never a model request."""
    for attempt in range(6):
        try:
            atomic_save(path, value)
            return
        except PermissionError:
            if attempt == 5:
                raise
            sleep(.01)


def restore(case):
    """Commit exactly the saved initial result; fail if reproduction diverges."""
    original = next(row for row in INITIAL_CASES if row['id'] == case['id'])
    engine = seed(original)
    prefix = f"{case['id']}-{case['saved_repetition']}"
    candidate_path = ARCHIVE/(prefix+'-candidate.json')
    decision_path = ARCHIVE/(prefix+'-decision.json')
    candidate, archived = read(candidate_path), read(decision_path)
    # Restore the execution label too, so the exact original decision can be
    # verified. Protocol provenance explicitly marks this as archived, not AI.
    engine.reasoner.mode = archived['engine_mode']
    restored = engine.commit(deepcopy(candidate), archived['decided_at_ms'])
    if restored != archived:
        engine.close()
        changed = sorted(key for key in set(restored) | set(archived)
                         if restored.get(key) != archived.get(key))
        raise RuntimeError('ARCHIVED_INITIAL_DECISION_MISMATCH: '+','.join(changed))
    target = engine.state.learning_history[0]
    if target['reviews'] or target['opportunity_id'] != 'feedback-case_learning_1':
        engine.close()
        raise RuntimeError('ARCHIVED_INITIAL_REVIEW_STATE_MISMATCH')
    return engine, dict(
        provenance='ARCHIVED_INITIAL_COMMIT_NOT_NEW_AI', candidate_path=str(candidate_path),
        decision_path=str(decision_path), exact_decision_match=True,
        archived_decision=deepcopy(archived), target_opportunity_id=target['opportunity_id'],
        original_missing_child_turn_id='c1', synthetic_new_render_ack=False)


def word_schedule(case):
    """Literal prefixes with explicit authored times; finals retain the text."""
    actions = []
    previous_end = START_MS
    for tid, role, start, end, text in case['turns']:
        if start < previous_end or not start < end or role not in ('PARENT', 'CHILD') or not text.strip():
            raise ValueError('INVALID_CONTINUATION_SOURCE')
        previous_end = end
        words = list(re.finditer(r'\S+', text))
        prefixes = [(start+round((end-start)*index/(len(words)+1)), text[:word.end()])
                    for index, word in enumerate(words, 1)]
        for revision, (at, prefix) in enumerate([*prefixes, (end, text)], 1):
            partial = revision <= len(prefixes)
            payload = dict(turn_id=tid, speaker=role, speaker_id=role.lower(), text=prefix,
                start_ms=start, end_ms=at, transcript_version=revision,
                event_type='TRANSCRIPT_PARTIAL' if partial else 'TRANSCRIPT_FINAL',
                source='AUTHORED_FEEDBACK_CONTINUATION_WORDSTREAM', input_kind='SYNTHETIC_TEXT',
                role_source='AUTHORED_FIXTURE', timing_source='AUTHORED_REPLAY',
                asr_confidence=1, speaker_confidence=1,
                confidence_interpretation='SYNTHETIC_LABEL_NOT_ASR_ACCURACY')
            actions.append((at, 0, payload))
    actions.extend((at, 1, None) for at in CHECKPOINTS)
    return sorted(actions, key=lambda value: (value[0], value[1]))


def select_cases(selected_cases=None):
    """Select existing unmodified cases; selection never rewrites dialogue."""
    if selected_cases is None:
        return list(CASES)
    if isinstance(selected_cases, str):
        selected_cases = [selected_cases]
    if not selected_cases:
        raise ValueError('Select at least one existing continuation case.')
    result, seen = [], set()
    for selection in selected_cases:
        case_id = selection.get('id') if isinstance(selection, dict) else selection
        case = next((case for case in CASES if case['id']==case_id), None)
        if case is None or case_id in seen or (isinstance(selection, dict) and selection != case):
            raise ValueError('Choose distinct, unchanged existing continuation cases.')
        seen.add(case_id)
        result.append(case)
    return result


def _source_hashes(selected_cases=None):
    files = [Path(__file__).with_name('feedback_continuations.py'),
             Path(__file__).with_name('feedback_cases.py')]
    for case in select_cases(selected_cases):
        prefix = f"{case['id']}-{case['saved_repetition']}"
        files.extend(ARCHIVE/(prefix+suffix) for suffix in ('-candidate.json', '-decision.json'))
    return {str(path): sha256(path.read_bytes()).hexdigest() for path in files}


def prepare(out, *, stage='baseline', selected_cases=None):
    if stage not in ('baseline', 'fixed'):
        raise ValueError('Choose baseline or fixed.')
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    cases = select_cases(selected_cases)
    protocol = dict(
        mode='AUTHORED_CONTINUATIONS_AFTER_ARCHIVED_ACTUAL_RESULTS', stage=stage,
        cases=cases, selected_case_ids=[case['id'] for case in cases],
        checkpoints_ms=list(CHECKPOINTS), logical_start_ms=START_MS,
        max_stage_requests=len(cases)*CASE_CAP, max_case_requests=CASE_CAP,
        source_hashes=_source_hashes(cases), initial_results='ARCHIVED_NOT_NEW_AI',
        subsequent_results='FRESH_PROVIDER_OUTPUTS_ONLY_NO_CARD_REPLAY',
        scheduling='CHECKPOINT_EVALUATION_NOT_PRODUCTION_SCHEDULER',
        streaming='Main replay loop continues literal word events while one model worker runs.',
        snapshot_policy='Apply same-time finals first; freeze at checkpoint; never refresh a stale snapshot.',
        busy_checkpoint='NOT_EVALUATED_PREVIOUS_REQUEST_BUSY_NO_QUEUED_RETRY',
        new_render_ack=False, ui=False, audio=False, asr=False, search=False, retries=False,
        outcome='Tracking any target review separately from delayed inclusion of original c1; no causal benefit claim.')
    protocol = json.loads(json.dumps(protocol))  # Stable tuple/list representation on repeated preparation.
    protocol_path = out/'continuation-protocol.json'
    if protocol_path.exists():
        if read(protocol_path) != protocol:
            raise RuntimeError('PREPARED_PROTOCOL_CHANGED_NO_OVERWRITE')
        return out
    paths = [out/(case['id']+suffix) for case in cases
             for suffix in ('-restored-initial-state.json', '-archive-provenance.json')]
    if any(path.exists() for path in paths):
        raise FileExistsError('PREPARED_ARTIFACT_ALREADY_EXISTS')
    for case in cases:
        engine, provenance = restore(case)
        try:
            save(out/(case['id']+'-restored-initial-state.json'), engine.state.snapshot(START_MS))
            save(out/(case['id']+'-archive-provenance.json'), provenance)
        finally:
            engine.close()
    save(protocol_path, protocol)
    return out


class ContinuingJournal:
    """Global and per-case reservations precede each provider dispatch."""
    def __init__(self, provider, out, cap, *, fixture=False):
        self.provider, self.out = provider, Path(out)
        self.path = self.out/'request-budget.json'
        if self.path.exists():
            raise RuntimeError('EXISTING_LEDGER_NO_AUTOMATIC_REPEAT')
        self.lock, self.context = Lock(), None
        self.stop_reason = None
        self.ledger = dict(approved_limit=cap, per_case_limit=CASE_CAP,
            attempts=[], blocked_before_send=[], remaining=cap, retries=0, fixture=fixture)
        save(self.path, self.ledger)

    def __getattr__(self, name):
        return getattr(self.provider, name)

    def available(self, case_id):
        with self.lock:
            return self.ledger['remaining'] > 0 and sum(
                row['case_id'] == case_id for row in self.ledger['attempts']) < CASE_CAP

    def reason(self, packet):
        return self.request(packet, task='COACHING', prompt=self.provider.prompt,
            output_schema=self.provider.output_schema, max_output_tokens=self.provider.max_output_tokens)

    def request(self, packet, **options):
        if options.get('task') != 'COACHING' or self.context is None:
            self.stop_reason = 'UNEXPECTED_MODEL_TASK_BLOCKED_BEFORE_SEND'
            with self.lock:
                self.ledger['blocked_before_send'].append(dict(
                    **(self.context or {}), task=options.get('task'), reason=self.stop_reason))
                save(self.path, self.ledger)
            raise ProviderError('UNEXPECTED_CONTINUATION_MODEL_TASK')
        context = deepcopy(self.context)
        with self.lock:
            if not self.available_unlocked(context['case_id']):
                raise ProviderError('CONTINUATION_REQUEST_LIMIT_NO_RETRY')
            number = len(self.ledger['attempts'])+1
            record = dict(number=number, **context, task='COACHING', status='RESERVED_BEFORE_SEND')
            self.ledger['attempts'].append(record)
            self.ledger['remaining'] -= 1
            save(self.path, self.ledger)
            save(self.out/f'request-{number}-input.json', packet)
        started = monotonic()
        telemetry_start = len(getattr(self.provider, 'telemetry', []))
        try:
            output = self.provider.request(packet, **options)
            save(self.out/f'request-{number}-output.json', output)
            record['status'] = 'COMPLETED'
            return output
        except BaseException as error:
            record.update(status='FAILED_NO_RETRY', error=type(error).__name__)
            self.stop_reason = 'PROVIDER_REQUEST_FAILED_NO_RETRY'
            raise
        finally:
            record['request_elapsed_ms'] = round((monotonic()-started)*1000, 3)
            record['telemetry'] = deepcopy(getattr(self.provider, 'telemetry', [])[telemetry_start:])
            save(self.out/f'request-{number}-telemetry.json', record['telemetry'])
            with self.lock:
                save(self.path, self.ledger)

    def available_unlocked(self, case_id):
        return self.stop_reason is None and self.ledger['remaining'] > 0 and sum(
            row['case_id'] == case_id for row in self.ledger['attempts']) < CASE_CAP


class FixtureClock:
    """Advance authored audio and mocked transport on one clock, independent of file I/O."""
    def __init__(self, start):
        self.now = start
        self.condition = Condition()
        self.deadlines = []
        self.source_signal = None

    def __call__(self):
        return self.now

    def transport_delay(self, milliseconds):
        with self.condition:
            deadline = self.now + milliseconds
            self.deadlines.append(deadline)
            self.condition.notify_all()
            try:
                if not self.condition.wait_for(lambda: self.now >= deadline, timeout=20):
                    raise TimeoutError('FIXTURE_AUDIO_CLOCK_STALLED')
            finally:
                self.deadlines.remove(deadline)
                self.condition.notify_all()

    def wait_for_source(self, signal, timeout):
        """Let an explicitly held test dispatch see the next actual source event."""
        with self.condition:
            self.source_signal = signal
            self.condition.notify_all()
        try:
            return signal.wait(timeout)
        finally:
            with self.condition:
                self.source_signal = None
                self.condition.notify_all()

    def advance(self, next_time, futures):
        # A real executor is used. Wait for it to reach the mock transport or
        # finish its bookkeeping before advancing logical time past this step.
        limit = monotonic() + 20
        with self.condition:
            while (any(f is not None and not f.done() for f in futures)
                   and not any(t > self.now for t in self.deadlines)
                   and (self.source_signal is None or self.source_signal.is_set())):
                if monotonic() >= limit:
                    raise TimeoutError('FIXTURE_DISPATCH_STALLED')
                self.condition.wait(.003)
            self.now = min(next_time, *(t for t in self.deadlines if t > self.now), self.now + 200)
            self.condition.notify_all()


class FixtureProvider:
    """Authored valid delayed review; controlled sleep is not model latency."""
    model = 'AUTHORED_CONTINUING_FIXTURE_NOT_AI'
    supports_role_attribution = False

    def __init__(self, original, time_scale):
        self.prompt, self.output_schema = original.prompt, original.output_schema
        self.max_output_tokens = original.max_output_tokens
        self.reasoning_effort = original.reasoning_effort
        self.calls, self.telemetry, self.time_scale = 0, [], time_scale
        self.clock = None
        self.response_seconds = 6

    def delay(self, seconds):
        if self.clock is None:
            sleep(seconds * self.time_scale)
        else:
            self.clock.transport_delay(round(1000 * seconds))

    def request(self, packet, **options):
        self.calls += 1
        self.delay(self.response_seconds)
        target = next(row for row in packet['learning_history']
                      if row['opportunity_id'] == 'feedback-case_learning_1')
        value = dict(empty_attentive_guidance(packet), speaker_assignments=[], guidance_change=None)
        if 'prepared_investigation_id' in options['output_schema']['properties']:
            value['prepared_investigation_id'] = None
        value['learning_update'] = dict(plan=None, review=dict(
            opportunity_id=target['opportunity_id'], parent_use_turn_ids=[],
            child_response_turn_ids=['c1'],
            observation='Authored original-response observation; no demonstrated understanding or causal benefit claim.'))
        return value


def _target_state(engine, target_id):
    target = next((row for row in engine.state.learning_history
                   if row['opportunity_id'] == target_id and not row.get('invalidated')), None)
    reviews = deepcopy(target['reviews']) if target else []
    return dict(target_exists=target is not None, target_reviews=reviews,
        target_any_review=bool(reviews), original_c1_recorded=any(
            'c1' in row.get('child_response_turn_ids', []) for row in reviews))


def replay_case(case, reasoner, journal, out, *, time_scale=1.0):
    engine, provenance = restore(case)
    engine.reasoner = reasoner
    engine.max_candidate_age_ms = reasoner.candidate_lifetime_ms
    engine.durable_guidance = reasoner.durable_guidance
    engine.reference_delivery = reasoner.reference_delivery
    engine.replacement_enabled = reasoner.replacement_enabled
    engine.deep_nudges = reasoner.deep_nudges
    engine.relevance_enabled = (os.environ.get('EDE_RELEVANCE_CHECK','1')=='1'
                               and hasattr(reasoner, 'check_relevance') and reasoner.contract=='guidance.v1.5')
    if not hasattr(reasoner, '_execution_lock'):
        reasoner._execution_lock = RLock()
    engine.reasoner_lock = reasoner._execution_lock
    target_id = provenance['target_opportunity_id']
    folder = Path(out)/case['id']
    folder.mkdir(exist_ok=False)
    result = dict(case_id=case['id'], provenance=provenance, rows=[], events=[],
        target_timeline=[], checkpoints_expected=list(CHECKPOINTS),
        human_outcomes=False, new_render_ack=False, timing_scale=time_scale)
    actions = word_schedule(case)
    started, index, pending = monotonic(), 0, None
    clock = lambda: START_MS + round((monotonic()-started)*1000/time_scale)
    simulated = journal.ledger['fixture'] and time_scale < 1
    if simulated:
        clock = journal.provider.clock = FixtureClock(START_MS)
        result['clock'] = 'AUTHORED_LOGICAL_MILLISECONDS'

    def finish_pending():
        nonlocal pending
        if pending is None or not pending['future'].done():
            return
        item, pending = pending, None
        now = clock()
        row = item['row']
        try:
            candidate = item['future'].result()
            decision = engine.commit(candidate, now)
            save(folder/f"checkpoint-{row['checkpoint_ms']}-candidate.json", candidate)
            save(folder/f"checkpoint-{row['checkpoint_ms']}-decision.json", decision)
            attempts = journal.ledger['attempts'][item['attempts_before']:]
            raw = candidate.get('original_reasoning') or candidate.get('reasoning') or {}
            actual_input = None
            if len(attempts) == 1:
                number = attempts[0]['number']
                output_path = journal.out/f'request-{number}-output.json'
                actual_input = read(journal.out/f'request-{number}-input.json')
                if output_path.exists():
                    raw = read(output_path)
            raw_update = raw.get('learning_update') or {}
            row.update(candidate_error=candidate.get('error'), decision=decision['decision'],
                decision_error=decision.get('error'), reason_codes=decision['reason_codes'],
                validation_error=decision.get('validation_error'),
                metadata_issues=decision.get('metadata_issues', []), raw_review=raw_update.get('review'),
                raw_guidance_change_contribution=(raw.get('guidance_change') or {}).get('contribution'),
                actual_input_paths=[str(journal.out/f"request-{entry['number']}-input.json") for entry in attempts],
                actual_input_target_present=(any(record['opportunity_id']==target_id
                    for record in actual_input.get('learning_history', [])) if actual_input else None),
                actual_input_last_six=(deepcopy(actual_input['session_evidence'][-6:]) if actual_input else None),
                actual_input_future_evidence_count=(sum(turn['end_ms']>row['checkpoint_ms']
                    for turn in actual_input['session_evidence']) if actual_input else None),
                effective_stored_learning_ids=[record['opportunity_id'] for record in engine.state.learning_history],
                effective_stored_reviews={record['opportunity_id']:deepcopy(record['reviews'])
                    for record in engine.state.learning_history if not record.get('invalidated')},
                model_elapsed_ms=candidate.get('reasoner_elapsed_ms'), committed_at_ms=now,
                model_requests=len(attempts), request_numbers=[record['number'] for record in attempts],
                new_finals_during_request=[event['turn_id'] for event in result['events'][item['events_before']:]
                    if event['event_type']=='TRANSCRIPT_FINAL'],
                **_target_state(engine, target_id))
            row['status'] = ('NOT_EVALUATED_NO_MODEL_DISPATCH' if not attempts else
                'ERROR' if candidate.get('error') or decision.get('error') else
                'COMPLETED' if len(attempts)==1 and attempts[0]['status']=='COMPLETED' else
                'ERROR_UNEXPECTED_REQUEST_COUNT')
        except BaseException as error:
            row.update(status='ERROR_HARNESS_EXECUTION', error=type(error).__name__, committed_at_ms=now)
        result['target_timeline'].append(dict(at_ms=now, checkpoint_ms=row['checkpoint_ms'],
                                              **_target_state(engine, target_id)))
        engine.presentation(now)  # Ordinary expiry only; never fabricate render ACK.
        save(folder/'result.json', result)

    try:
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix='feedback-continuation') as pool:
            while index < len(actions) or pending is not None:
                finish_pending()
                now = clock()
                engine.presentation(now)
                if index < len(actions) and actions[index][0] <= now:
                    at, kind, payload = actions[index]
                    index += 1
                    if kind == 0:
                        value = dict(payload, received_at_ms=now)
                        engine.controls(child_is_speaking=value['speaker']=='CHILD' and
                                        value['event_type']=='TRANSCRIPT_PARTIAL')
                        engine.push(value)
                        result['events'].append(deepcopy(value))
                        continue
                    snapshot = engine.state.snapshot(at)
                    packet = reasoner.build_context(snapshot)
                    row = dict(checkpoint_ms=at, captured_at_ms=now,
                        model_requests=0, raw_review=None, raw_guidance_change_contribution=None,
                        capture_lateness_ms=max(0, now-at), snapshot_version=snapshot['state_version'],
                        learning_revision=snapshot['learning_revision'],
                        future_evidence_count=sum(turn['end_ms']>at for turn in snapshot['session_evidence']),
                        latest_turn_id=(snapshot.get('latest_turn') or {}).get('turn_id'),
                        current_context_last_six=deepcopy(packet['session_evidence'][-6:]),
                        target_present_in_model_packet=any(record['opportunity_id']==target_id
                            for record in packet.get('learning_history', [])),
                        **_target_state(engine, target_id))
                    result['rows'].append(row)
                    if row['future_evidence_count']:
                        row['status']='ERROR_FUTURE_EVIDENCE'
                    elif pending is not None:
                        row['status']='NOT_EVALUATED_PREVIOUS_REQUEST_BUSY'
                    elif journal.stop_reason:
                        row.update(status='NOT_EVALUATED_AFTER_STOP', stop_reason=journal.stop_reason)
                    elif not journal.available(case['id']):
                        row['status']='NOT_EVALUATED_REQUEST_BUDGET'
                    else:
                        journal.context=dict(case_id=case['id'], checkpoint_ms=at,
                                             target_opportunity_id=target_id)
                        row['status']='IN_FLIGHT'
                        pending=dict(row=row, attempts_before=len(journal.ledger['attempts']),
                                     events_before=len(result['events']),
                                     future=pool.submit(engine.prepare_snapshot, snapshot))
                    # Dispatch before filesystem I/O. A delayed queued snapshot
                    # must not lose its source version merely to write an audit.
                    save(folder/f'checkpoint-{at}-snapshot.json', snapshot)
                    save(folder/f'checkpoint-{at}-expected-input.json', packet)
                    continue
                if simulated:
                    clock.advance(actions[index][0] if index < len(actions) else now + 200,
                                  [pending['future']] if pending else [])
                else:
                    sleep(min(.005, max(.0002, (actions[index][0]-now)*time_scale/1000))
                          if index < len(actions) else .005)
            finish_pending()
        final_at = clock()
        engine.presentation(final_at)
        result.update(final_at_ms=final_at, **_target_state(engine, target_id),
            final_learning_history=deepcopy(engine.state.learning_history),
            final_display_history=deepcopy(engine.state.display_history),
            final_presentation=engine.presentation(final_at),
            final_transcript=[deepcopy(engine.state.turns[tid]) for tid, *_ in case['turns']])
        result['status'] = 'COMPLETED' if len(result['rows'])==CASE_CAP and all(
            row['status']=='COMPLETED' for row in result['rows']) else 'INCOMPLETE_OR_FAILED_EVALUATION'
        save(folder/'result.json', result)
        return result
    finally:
        engine.close()


def run(out, *, stage='baseline', paid=False, fixture=False, max_requests=8, time_scale=1.0,
        selected_cases=None):
    if paid == fixture:
        raise ValueError('Choose exactly one of --paid or --fixture.')
    if not 1 <= max_requests <= MAX_REQUESTS:
        raise ValueError('A stage permits at most eight requests.')
    if time_scale <= 0 or (paid and time_scale != 1.0):
        raise ValueError('Paid replays must run on the real-time 1.0 clock.')
    cases = select_cases(selected_cases)
    max_requests = min(max_requests, len(cases)*CASE_CAP)
    out = prepare(out, stage=stage, selected_cases=cases)
    if (out/'request-budget.json').exists() or (out/'result.json').exists():
        raise RuntimeError('EXISTING_RUN_NO_AUTOMATIC_REPEAT')
    from src.ede.guided_reasoner import GuidedReasoner
    if paid:
        from evaluations.speech_pilot.run import secret
        os.environ['OPENAI_API_KEY'] = secret('OPENAI_API_KEY')
        reasoner = GuidedReasoner(allow_paid_api=True, max_calls=max_requests,
            enable_search=False, context_enabled=True, deep_nudges=False)
    else:
        with patch.dict('os.environ', {'OPENAI_API_KEY':'OFFLINE_NOT_A_KEY', 'EDE_MODEL':'OFFLINE'}):
            reasoner = GuidedReasoner(allow_paid_api=True, max_calls=max_requests,
                enable_search=False, context_enabled=True, deep_nudges=False)
        reasoner.provider = FixtureProvider(reasoner.provider, time_scale)
    journal = ContinuingJournal(reasoner.provider, out, max_requests, fixture=fixture)
    reasoner.provider = journal
    (out/'generation-prompt.txt').write_text(journal.prompt, encoding='utf-8')
    hashes = {str(path):sha256(path.read_bytes()).hexdigest() for path in Path('src').rglob('*')
              if path.is_file() and path.suffix in ('.py','.txt','.json')}
    result = dict(mode='AUTHORED_FIXTURE_NOT_MODEL_QUALITY' if fixture else 'REAL_MODEL_AUTHORED_CONTINUING_TEXT',
        stage=stage, rows=[], paid_requests=0, fixture_requests=0, max_requests=max_requests,
        selected_case_ids=[case['id'] for case in cases], expected_checkpoint_count=len(cases)*CASE_CAP,
        configuration=dict(requested_model=journal.model, reasoning_effort=journal.reasoning_effort,
            prompt_sha256=sha256(journal.prompt.encode('utf-8')).hexdigest(),
            output_schema_sha256=sha256(json.dumps(reasoner.output_schema,sort_keys=True,
                                                   ensure_ascii=False).encode('utf-8')).hexdigest()),
        protected_hashes=hashes, archived_initials_are_new_model_calls=False,
        ui=False, audio=False, search=False, retries=False, render_ack=False, human_outcomes=False)
    save(out/'result.json', result)
    try:
        for case in cases:
            row = replay_case(case, reasoner, journal, out, time_scale=time_scale)
            result['rows'].append(row)
            result['fixture_requests' if fixture else 'paid_requests'] = len(journal.ledger['attempts'])
            result['stop_reason'] = journal.stop_reason
            save(out/'result.json', result)
        result['status'] = 'COMPLETED' if all(row['status']=='COMPLETED' for row in result['rows']) else 'INCOMPLETE_OR_FAILED_EVALUATION'
    finally:
        result['protected_unchanged'] = all(sha256(Path(path).read_bytes()).hexdigest()==value
                                          for path, value in hashes.items())
        save(out/'result.json', result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--stage', choices=('baseline','fixed'), default='baseline')
    parser.add_argument('--case-id', choices=[case['id'] for case in CASES],
                        help='Run only this unchanged existing case; its stage cap is four requests.')
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--prepare', action='store_true')
    modes.add_argument('--fixture', action='store_true')
    modes.add_argument('--paid', action='store_true')
    parser.add_argument('--max-requests', type=int, default=MAX_REQUESTS)
    parser.add_argument('--time-scale', type=float, default=1.0)
    args = parser.parse_args()
    selected_cases = [args.case_id] if args.case_id else None
    if args.prepare:
        prepare(args.out, stage=args.stage, selected_cases=selected_cases)
        print('PREPARED_WITHOUT_NEW_API_CALLS')
    else:
        result = run(args.out, stage=args.stage, paid=args.paid, fixture=args.fixture,
                     max_requests=args.max_requests, time_scale=args.time_scale, selected_cases=selected_cases)
        print(json.dumps({key:result[key] for key in ('mode','stage','status','paid_requests','fixture_requests')}))


if __name__ == '__main__':
    main()
