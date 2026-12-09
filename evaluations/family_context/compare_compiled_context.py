"""Eight fresh responses: identical source excerpts, with/without Compile text.

This is a fixed-snapshot comparison of one public adult classroom moment.
It measures neither streaming delivery nor actual family learning effects.
"""
import argparse
from copy import deepcopy
from dataclasses import fields
from hashlib import sha256
import json
import os
from pathlib import Path
from threading import Lock
from time import monotonic
from unittest.mock import patch

from evaluations.speech_pilot.fixed_coach import dump, read
from evaluations.speech_pilot.run import secret
from src.ede.engine import Engine
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.references import pack_turn_references, restore_turn_references
from src.ede.reasoner import ProviderError
from src.ede.state import ConversationState
import src.ede.reasoner as transport


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT/'reports/context-input-audit-20261121/2-original-coaching-snapshot.json'
ORDER = ('RAW', 'COMPILED', 'COMPILED', 'RAW', 'COMPILED', 'RAW', 'RAW', 'COMPILED')


def condition(base, arm):
    value = deepcopy(base)
    if arm == 'RAW':
        value['family_context'] = []
    elif arm != 'COMPILED':
        raise ValueError('Unknown experimental condition')
    return value


def state_from_snapshot(snapshot):
    """Restore the captured evidence without borrowing any previous output."""
    state = ConversationState(snapshot['session_id'], topic=snapshot['active_topic'],
                              version=snapshot['state_version'])
    for field in fields(state):
        if field.name in snapshot:
            setattr(state, field.name, deepcopy(snapshot[field.name]))
    state.turns = {row['turn_id']: deepcopy(row) for row in snapshot['recent_turns']}
    state.active_card = deepcopy(snapshot['active_guidance'])
    if state.snapshot(snapshot['now_ms']) != snapshot:
        raise ValueError('Snapshot hydration changed the controlled input')
    return state


def assert_single_difference(left, right):
    differences = [key for key in set(left) | set(right) if left.get(key) != right.get(key)]
    if differences != ['family_context']:
        raise ValueError('Comparison differs outside family_context: '+str(differences))


class Calls:
    def __init__(self, out, *, approved_requests=8, order=ORDER,
                 allowed_tasks=('COACHING',), normalize_wire=None):
        self.out, self.lock = Path(out), Lock()
        self.path = self.out/'request-budget.json'
        self.value = read(self.path)
        if (self.value['approved_requests'] != approved_requests or self.value['attempts']
                or len(order) != approved_requests):
            raise ValueError('A fresh ledger for the exact authorized experiment is required')
        self.limit, self.order = approved_requests, tuple(order)
        self.allowed_tasks, self.normalize_wire = allowed_tasks, normalize_wire
        self.current = None
        self.sent = []

    def wrap(self, provider, arm, sample):
        original = provider.request

        def request(packet, **options):
            with self.lock:
                if len(self.value['attempts']) >= self.limit:
                    raise ProviderError('COMPARISON_CALL_LIMIT')
                if options.get('task', 'COACHING') not in self.allowed_tasks:
                    raise ValueError('No role, search, or review requests in this comparison')
                number = len(self.value['attempts'])+1
                if arm != self.order[number-1]:
                    raise ValueError('Unexpected experimental order')
                row = dict(attempt=number, arm=arm, sample=sample,
                           status='RESERVED_BEFORE_TRANSPORT')
                self.value['attempts'].append(row)
                dump(self.path, self.value)
                self.current = dict(row=row, packet=deepcopy(packet))
                dump(self.out/f'request-{number}-input.json', dict(
                    arm=arm, sample=sample, input=packet, options=options))
            started = monotonic()
            try:
                result = original(packet, **options)
                row['status'] = 'COMPLETED'
                dump(self.out/f'request-{number}-output.json', dict(
                    output=result, telemetry=provider.telemetry[-1]))
                return result
            except Exception as error:
                row.update(status='FAILED_COUNTS_AGAINST_LIMIT', error=str(error))
                raise
            finally:
                row['elapsed_ms'] = round((monotonic()-started)*1000, 3)
                with self.lock:
                    dump(self.path, self.value)
        provider.request = request

    def wire(self, request, **options):
        if request.full_url != 'https://api.openai.com/v1/responses':
            raise ValueError('Unexpected network target')
        current = self.current
        row, expected = current['row'], current['packet']
        if row['attempt'] != len(self.sent)+1 or row['status'] != 'RESERVED_BEFORE_TRANSPORT':
            raise ValueError('No unique pre-transport reservation')
        body = json.loads(request.data)
        wire = json.loads(body['input'])
        _, decoder = pack_turn_references(expected)
        if restore_turn_references(wire, decoder) != expected or body.get('store') is not False:
            raise ValueError('Actual wire differs from captured source input')
        normalized = deepcopy(body)
        normalized['input'] = deepcopy(wire)
        if self.normalize_wire:
            normalized = self.normalize_wire(normalized, row)
        else:
            normalized['input'].pop('family_context')
        references = [item['normalized'] for item in self.sent if item['normalized'] is not None]
        if normalized is not None and references and normalized != references[0]:
            raise ValueError('Wire differs outside compiled context (including prompt/schema/settings)')
        # Headers and credentials are deliberately excluded.
        dump(self.out/f'request-{row["attempt"]}-wire.json', body)
        self.sent.append(dict(arm=row['arm'], normalized=normalized))
        print(json.dumps(dict(attempt=row['attempt'], arm=row['arm'], input_verified=True)), flush=True)
        return self.send(request, **options)


def coaching_trial(snapshot, reasoner, calls, out, arm, sample):
    """One fresh validated server decision, without claiming browser delivery."""
    state = state_from_snapshot(snapshot)
    calls.wrap(reasoner.provider, arm, sample)
    engine = Engine(state, reasoner, require_render_ack=True)
    started = monotonic()
    try:
        # Engine owns broker initialization. Refuse to spend on a snapshot
        # captured before that initialization, rather than falsely labeling all
        # subsequent replies stale. This is an evaluation preflight, not a
        # relaxation of runtime source/correction dependency checks.
        if state.snapshot(snapshot['now_ms']) != snapshot:
            raise ValueError('Engine initialization changed the captured evaluation input before dispatch')
        candidate = engine.prepare_snapshot(deepcopy(snapshot))
        decision = engine.commit(candidate, snapshot['now_ms']+round((monotonic()-started)*1000))
        if reasoner.provider.calls != 1:
            raise ValueError('Expected exactly one new coaching request')
        number = len(calls.value['attempts'])
        dump(out/f'request-{number}-candidate.json', candidate)
        dump(out/f'request-{number}-decision.json', decision)
        output_path = out/f'request-{number}-output.json'
        received = read(output_path)['output'] if output_path.exists() else None
        telemetry = reasoner.provider.telemetry[-1]
        dump(out/f'request-{number}-telemetry.json', telemetry)
        item = dict(attempt=number, arm=arm, sample=sample,
            model_response_received=received is not None,
            raw_guidance=received.get('guidance') if received else None,
            validated_guidance=candidate['reasoning'].get('guidance'),
            decision=decision['decision'], issued_guidance=decision.get('guidance'),
            reasons=decision['reason_codes'], error=candidate.get('error'),
            validation_error=candidate.get('validation_error'),
            context_source_ids=candidate['reasoning']['safeguards'].get('context_source_ids', []),
            prepared_investigation_id=candidate.get('prepared_investigation_id'),
            provider_error=telemetry.get('error'), request_ms=telemetry['request_elapsed_ms'],
            prepare_and_commit_ms=round((monotonic()-started)*1000, 3))
        print(json.dumps(item), flush=True)
        return item
    finally:
        engine.close()


def run(out):
    out = Path(out)
    if (out/'result.json').exists():
        raise ValueError('Never overwrite a completed experiment')
    base = read(SOURCE)
    if base['display_history'] or base['learning_history'] or base['active_guidance'] is not None:
        raise ValueError('The original empty coaching history is required')
    assert_single_difference(condition(base, 'RAW'), condition(base, 'COMPILED'))
    if not base['historical_evidence'] or not base['context_source_manifest']:
        raise ValueError('Both arms require identical citable historical originals')
    state_from_snapshot(base)
    hashes = {p.relative_to(ROOT).as_posix(): sha256(p.read_bytes()).hexdigest()
              for p in (ROOT/'src').rglob('*') if p.is_file() and p.suffix in ('.py', '.txt')}
    protocol = dict(source=str(SOURCE.relative_to(ROOT)), source_sha256=sha256(SOURCE.read_bytes()).hexdigest(),
        arms=dict(RAW='Same historical originals and provenance manifest; no Compile summary.',
                  COMPILED='Same originals and manifest plus the existing Compile summary.'),
        order=ORDER, samples_per_arm=4, only_input_difference='family_context',
        model='gpt-6.1-terra', reasoning_effort='low', max_output_tokens=2000,
        original_current_turns=len(base['session_evidence']),
        historical_originals=len(base['historical_evidence']),
        context_citation_ability='SAME_MANIFEST_AND_VALIDATORS_BOTH_ARMS',
        assessment=['Adds a distinction, knowledge, or investigation beyond the existing exchange.',
                    'Offers value specifically supported by the historical originals.',
                    'Shows an advantage beyond the other arm and ordinary sample variation.',
                    'Preserves source validity, participation and child thinking.'],
        limitations=['One fixed public adult classroom moment, not independent family examples.',
                     'Historical session and current prefix replay the same source recording.',
                     'Low-confidence learner explanation remains inadmissible under existing policy.',
                     'No current future turns, old cards, reference answer, search or retries.',
                     'No browser display or child learning effect measurement.'])
    dump(out/'protocol.json', protocol)
    calls = Calls(out)
    calls.send = transport.urlopen
    os.environ['OPENAI_API_KEY'] = secret('OPENAI_API_KEY')
    os.environ['EDE_TIMEOUT_SECONDS'] = '90'
    result = dict(status='RUNNING', mode='ACTUAL_MODEL_COMPILED_CONTEXT_ABLATION', responses=[], errors=[])
    samples = dict(RAW=0, COMPILED=0)
    try:
        with patch.object(transport, 'urlopen', calls.wire):
            for arm in ORDER:
                samples[arm] += 1
                snapshot = condition(base, arm)
                reasoner = GuidedReasoner(allow_paid_api=True, max_calls=1, model=protocol['model'],
                    reasoning_effort='low', context_enabled=True, enable_search=False,
                    deep_nudges=False, evidence_review=False)
                item = coaching_trial(snapshot, reasoner, calls, out, arm, samples[arm])
                result['responses'].append(item)
                dump(out/'progress.json', result)
                if not item['model_response_received'] or item['provider_error']:
                    raise ValueError('Stop on provider/budget failure; no retries')
        result['status'] = 'COMPLETED'
    except Exception as error:
        result['status'] = 'FAILED'
        result['errors'].append(type(error).__name__+': '+str(error))
        raise
    finally:
        result['attempts'] = len(calls.value['attempts'])
        result['wire_requests'] = len(calls.sent)
        result['production_unchanged'] = all(sha256((ROOT/p).read_bytes()).hexdigest() == digest
                                             for p, digest in hashes.items())
        dump(out/'result.json', result)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--allow-paid-api', action='store_true')
    args = parser.parse_args()
    if not args.allow_paid_api:
        parser.error('Explicit paid-call authorization is required')
    run(args.out)
