"""Existing-coach attribution test. Authored continuations, not family outcomes.

--prepare saves reviewable contexts without API access. --paid needs a fresh
explicit cost authorization; no retries, search, ASR or extra review model.
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
from time import perf_counter

from src.ede.context import coaching_request_context
from src.ede.engine import Engine
from src.ede.state import ConversationState
from .feedback_cases import CASES

BASE = Path('reports/session-preparation-20261121')


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def save(path, value):
    temporary = Path(path).with_suffix('.tmp')
    with temporary.open('w', encoding='utf-8') as file:
        json.dump(value, file, ensure_ascii=False, indent=2)
        file.flush()
        os.fsync(file.fileno())
    temporary.replace(path)


class SeedCard:
    mode = 'ARCHIVED_CARD_FIXTURE_NOT_NEW_AI'
    contract = 'guidance.v1.5'
    durable_guidance = reference_delivery = replacement_enabled = True

    def __init__(self, output):
        self.output = output

    def reason(self, snapshot):
        value = deepcopy(self.output)
        value['state_version'] = snapshot['state_version']
        return {key:item for key,item in value.items()
                if key not in ('speaker_assignments','guidance_change','prepared_investigation_id')}


def seed(case):
    protocol = read(BASE/'preview-cases/tree-origins-parent-child.json')
    audit = read(BASE/'preview-tree-origins/audit.json')
    output = next(q['output'] for q in audit['runs'][0]['requests']
                  if q['task']=='COACHING' and q['output'].get('guidance'))
    engine = Engine(ConversationState('feedback-case', topic=protocol['topic']), SeedCard(output),
                    require_render_ack=True, preparation_enabled=False)
    engine.controls(consent_active=True)
    def turn(tid, role, text, start, end):
        engine.push(dict(turn_id=tid, speaker=role, speaker_id=role.lower(),
            text=text, start_ms=start, end_ms=end, event_type='TRANSCRIPT_FINAL',
            asr_confidence=1, speaker_confidence=1, input_kind='SYNTHETIC_TEXT',
            source='CONTROLLED_FEEDBACK_ATTRIBUTION_TEXT_NOT_AUDIO'))
    shift = 1000 if case.get('before') else 0
    if case.get('before'):
        turn('p0', 'PARENT', case['before'], 0, 900)
    for index, original in enumerate(protocol['source_turns'][:3], 1):
        turn(f't{index}', protocol['role_mapping'][original['role']], original['text'],
             original['start_ms']+shift, original['end_ms']+shift)
    decision = engine.decide(14000)
    if not decision.get('issued'):
        raise RuntimeError('ARCHIVED_CARD_FIXTURE_FAILED: '+str(decision))
    if case['rendered']:
        engine.acknowledge_render(decision['display_id'], 14500, client_kind='BROWSER')
    for tid, role, start, end, text in case['followup']:
        turn(tid, role, text, start, end)
    engine.presentation(26000)  # Expire the unrendered control through the normal path.
    return engine


def prepare(out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    save(out/'protocol.json', dict(
        mode='CONTROLLED_AUTHORED_ATTRIBUTION_NOT_AUTHENTIC_FAMILY_USE', cases=CASES,
        source_opening='Hohenstein & Tenenbaum (2023), Table 9 left, first three original turns.',
        seed_card='Archived actual apple-seed output; not newly generated. Render metadata is controlled.',
        assessment='Existing full coaching task; no instruction to force a learning review.',
        repetitions=2, max_paid_requests=12, audio=False, search=False, retries=False,
        causal_effect_measured=False, display_delay_measured=False))
    for case in CASES:
        engine = seed(case)
        try:
            packet = coaching_request_context(engine.state.snapshot(26000), compact=True)
            # Expectations stay in the evaluator, never in the model packet.
            assert not {'expected_parent','expected_child','interpretation','case_id'}.intersection(packet)
            save(out/(case['id']+'-prepared-input.json'), packet)
        finally:
            engine.close()
    return out


class Journal:
    def __init__(self, provider, out, cap):
        self.provider, self.out = provider, out
        self.path = out/'request-budget.json'
        if self.path.exists():
            raise RuntimeError('EXISTING_LEDGER_NO_AUTOMATIC_REPEAT')
        self.ledger = dict(approved_limit=cap, attempts=[], remaining=cap, retries=0)
        save(self.path, self.ledger)

    def __getattr__(self, name):
        return getattr(self.provider, name)

    def reason(self, packet):
        return self.request(packet, task='COACHING', prompt=self.provider.prompt,
                            output_schema=self.provider.output_schema,
                            max_output_tokens=self.provider.max_output_tokens)

    def request(self, packet, **kwargs):
        if self.ledger['remaining'] <= 0:
            raise RuntimeError('REQUEST_LIMIT_NO_RETRY')
        number = len(self.ledger['attempts'])+1
        record = dict(number=number, status='RESERVED_BEFORE_SEND', task=kwargs.get('task'))
        self.ledger['attempts'].append(record)
        self.ledger['remaining'] -= 1
        save(self.path, self.ledger)
        save(self.out/f'request-{number}-input.json', packet)
        started = perf_counter()
        try:
            output = self.provider.request(packet, **kwargs)
            save(self.out/f'request-{number}-output.json', output)
            record['status'] = 'COMPLETED'
            return output
        except BaseException as error:
            record.update(status='FAILED_NO_RETRY', error=type(error).__name__)
            raise
        finally:
            record['request_ms'] = round((perf_counter()-started)*1000)
            save(self.path, self.ledger)


def run_paid(out, cap):
    if cap != 12:
        raise ValueError('This prepared experiment requires exactly a 12-request ceiling.')
    out = prepare(out)
    from evaluations.speech_pilot.run import secret
    from src.ede.guided_reasoner import GuidedReasoner
    os.environ['OPENAI_API_KEY'] = secret('OPENAI_API_KEY')
    reasoner = GuidedReasoner(allow_paid_api=True, max_calls=cap,
                             enable_search=False, context_enabled=True, deep_nudges=False)
    journal = Journal(reasoner.provider, out, cap)
    reasoner.provider = journal
    (out/'generation-prompt.txt').write_text(reasoner.provider.prompt, encoding='utf-8')
    protected = {str(p):sha256(p.read_bytes()).hexdigest() for p in Path('src').rglob('*')
                 if p.is_file() and p.suffix in ('.py','.txt','.json')}
    result = dict(mode='REAL_EXISTING_MODEL_AUTHORED_ATTRIBUTION_CASES', rows=[],
                  human_outcomes=False, paid_requests=0, protected_hashes=protected)
    save(out/'result.json', result)
    for repetition in (1,2):
        order = CASES if repetition==1 else list(reversed(CASES))
        for case in order:
            engine = seed(case)
            engine.reasoner = reasoner
            before = len(journal.ledger['attempts'])
            try:
                snapshot = engine.state.snapshot(26000)
                save(out/f"{case['id']}-{repetition}-snapshot.json", snapshot)
                started = perf_counter()
                candidate = engine.prepare_snapshot(snapshot)
                elapsed = round((perf_counter()-started)*1000)
                decision = engine.commit(candidate, 26000+elapsed)
                save(out/f"{case['id']}-{repetition}-candidate.json", candidate)
                save(out/f"{case['id']}-{repetition}-decision.json", decision)
                requests = len(journal.ledger['attempts'])-before
                raw = (candidate.get('original_reasoning') or candidate.get('reasoning') or {})
                raw_review = ((raw.get('learning_update') or {}).get('review'))
                stored = deepcopy(engine.state.learning_history[0]['reviews'])
                row = dict(case=case['id'], repetition=repetition, requests=requests,
                    request_number=len(journal.ledger['attempts']), raw_review=raw_review,
                    stored_reviews=stored, metadata_issues=decision.get('metadata_issues',[]),
                    decision=decision['decision'], error=decision.get('error'),
                    validation_error=decision.get('validation_error'),
                    expected_parent=case['expected_parent'], expected_child=case['expected_child'],
                    assessment='NOT_REVIEWED' if not stored else 'REVIEW_COMMITTED',
                    model_elapsed_ms=elapsed)
                result['rows'].append(row)
                result['paid_requests'] = len(journal.ledger['attempts'])
                save(out/'result.json', result)
                print(json.dumps(row), flush=True)
                if requests != 1 or (journal.ledger['attempts'][-1]['status']!='COMPLETED'):
                    raise RuntimeError('INCOMPLETE_REQUEST_STOP_NO_RETRY')
            finally:
                # Do not close the shared provider between cases.
                engine.reasoner = SeedCard({})
                engine.close()
    result['protected_unchanged'] = all(sha256(Path(p).read_bytes()).hexdigest()==h for p,h in protected.items())
    save(out/'result.json', result)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--paid', action='store_true')
    parser.add_argument('--max-requests', type=int, default=12)
    args = parser.parse_args()
    if args.paid:
        run_paid(args.out, args.max_requests)
    else:
        prepare(args.out)
        print('PREPARED_WITHOUT_API_CALLS')
