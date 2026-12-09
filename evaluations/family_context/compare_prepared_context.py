"""One before-answer preparation, then eight fresh current/prepared decisions.

Evaluation adapter only: the existing Reasoner selects from an optional pool;
all original source, consent, correction and Governor checks remain intact.
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
from unittest.mock import patch

from evaluations.family_context import compare_compiled_context as paired
from evaluations.family_context.session_preparation import (
    PREPARATION_PROMPT, PREPARATION_SCHEMA, build_preparation_input,
    material_from_output, normalized_common_snapshot,
)
from evaluations.speech_pilot.fixed_coach import dump, read
from evaluations.speech_pilot.run import secret
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.reasoner import OpenAIReasoner
import src.ede.reasoner as transport


COACH_ORDER = tuple('CURRENT' if arm == 'RAW' else 'PREPARED' for arm in paired.ORDER)
ORDER = ('PREPARATION', *COACH_ORDER)


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class PoolReasoner(GuidedReasoner):
    """Both arms use the existing prepared output contract; current pool is empty."""
    def __init__(self, pool, **options):
        super().__init__(**options)
        self.pool = deepcopy(pool)

    def build_context(self, snapshot):
        packet = super().build_context(snapshot)
        packet['prepared_investigations'] = dict(available=deepcopy(self.pool), already_offered=[])
        return packet


def run(out):
    out = Path(out)
    if (out/'result.json').exists():
        raise ValueError('Never overwrite a completed actual comparison')
    original = read(paired.SOURCE)
    base, provenance = normalized_common_snapshot(original)
    paired.state_from_snapshot(base)
    prep_input = build_preparation_input(base)
    if base['display_history'] or base['learning_history']:
        raise ValueError('Fresh empty coaching histories are required')
    hashes = {p.relative_to(paired.ROOT).as_posix(): sha256(p.read_bytes()).hexdigest()
              for p in (paired.ROOT/'src').rglob('*') if p.is_file() and p.suffix in ('.py', '.txt')}
    dump(out/'common-snapshot.json', base)
    dump(out/'common-setup-provenance.json', provenance)
    dump(out/'preparation-input.json', prep_input)
    protocol = dict(source=str(paired.SOURCE.relative_to(paired.ROOT)), order=ORDER,
        current_model='gpt-6.1-terra', coaching_effort='low', coaching_output_limit=2000,
        preparation_model='gpt-6.1-terra', preparation_effort='medium', preparation_output_limit=4000,
        common_setup_changes=provenance['changed_fields'],
        original_evidence_unchanged=base['session_evidence'] == original['session_evidence'],
        preparation_input_sha256=digest(prep_input),
        coaching_contract='SAME_EXISTING_PREPARED_GUIDED_SCHEMA_WITH_EMPTY_CURRENT_POOL',
        only_coaching_wire_difference='prepared_investigations.available',
        preparation_repetitions=1, samples_per_arm=4,
        selection='Existing LLM selector only; no new regex matcher or review.',
        assessment=['Adds a conceptual distinction or investigation beyond current evidence and prior generic advice.',
                    'Lets the learner investigate, invent or revise instead of following a script.',
                    'Prepared material stays hypothetical and is not cited as observed conversation evidence.',
                    'Valid useful server guidance count and model time, including upfront preparation cost.'],
        limits=['One fixed public adult classroom moment, not a family learning trial.',
                'Past session and current prefix reuse the same source recording.',
                'Actual educator opening is setup; no later learner answer is sent to preparation.',
                'Same existing low-confidence exclusion remains; no threshold or role edits.',
                'No ASR, continuous replay, browser paint, search, or API retry.',
                'Preparation is generated once and frozen; no response-driven rewriting or selection.'])
    dump(out/'protocol.json', protocol)
    pool = []
    frozen_pool_hash = None

    def normalize_wire(body, row):
        if row['arm'] == 'PREPARATION':
            if body['input'] != prep_input:
                raise ValueError('Preparation gained unapproved/current conversation input')
            return None
        bundle = body['input'].pop('prepared_investigations')
        expected = pool if row['arm'] == 'PREPARED' else []
        if bundle != dict(available=expected, already_offered=[]):
            raise ValueError('Unexpected or modified prepared pool')
        if digest(pool) != frozen_pool_hash:
            raise ValueError('Prepared material changed after freezing')
        return body

    calls = paired.Calls(out, approved_requests=9, order=ORDER,
        allowed_tasks=('PRESESSION_PREPARATION', 'COACHING'), normalize_wire=normalize_wire)
    calls.send = transport.urlopen
    os.environ['OPENAI_API_KEY'] = secret('OPENAI_API_KEY')
    os.environ['EDE_TIMEOUT_SECONDS'] = '90'
    result = dict(mode='ACTUAL_MODEL_PRESESSION_PREPARATION_COMPARISON', status='RUNNING',
                  responses=[], errors=[])
    samples = dict(CURRENT=0, PREPARED=0)
    try:
        with patch.object(transport, 'urlopen', calls.wire):
            provider = OpenAIReasoner(allow_paid_api=True, max_calls=1, model='gpt-6.1-terra',
                                     reasoning_effort='medium')
            calls.wrap(provider, 'PREPARATION', 0)
            raw = provider.request(prep_input, prompt=PREPARATION_PROMPT,
                output_schema=PREPARATION_SCHEMA, max_output_tokens=4000, task='PRESESSION_PREPARATION')
            pool = material_from_output(raw)
            frozen_pool_hash = digest(pool)
            dump(out/'frozen-preparation.json', dict(material=pool, sha256=frozen_pool_hash,
                source='FRESH_ACTUAL_MODEL_OUTPUT_REQUEST_1', input_sha256=digest(prep_input),
                frozen_before_all_coaching_requests=True))
            result['preparation'] = dict(model_request_ms=provider.telemetry[-1]['request_elapsed_ms'],
                material=pool, sha256=frozen_pool_hash, regenerated=False)
            for arm in COACH_ORDER:
                samples[arm] += 1
                reasoner = PoolReasoner(pool if arm == 'PREPARED' else [],
                    allow_paid_api=True, max_calls=1, model='gpt-6.1-terra', reasoning_effort='low',
                    context_enabled=True, enable_search=False, deep_nudges=False, evidence_review=False)
                item = paired.coaching_trial(deepcopy(base), reasoner, calls, out, arm, samples[arm])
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
        result['production_unchanged'] = all(sha256((paired.ROOT/p).read_bytes()).hexdigest() == old
                                             for p, old in hashes.items())
        dump(out/'result.json', result)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--allow-paid-api', action='store_true')
    args = parser.parse_args()
    if not args.allow_paid_api:
        parser.error('Explicit paid-call authorization is required')
    run(args.out)
