"""Two fresh late-story calls after five explicitly archived responses.

Reuses the unchanged continuing-dialogue/browser harness. Earlier responses are
replayed, not new model samples. No desired answer or quality rubric enters the
model. The durable journal counts only the two potentially paid requests.
"""
import argparse
from copy import deepcopy
import json
from pathlib import Path
from time import sleep
from unittest.mock import patch

from src.ede.contracts import empty_attentive_guidance
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.reasoner import ProviderError
from .delivery import trial, analyze
from .review_evidence import JournalProvider, DurableCapture, durable_dump

ARCHIVE = Path('reports/metadata-isolation-20261115/real/audit.json')
CASES = Path(__file__).with_name('conundrum_glance_cases.json')
PREFIX_COUNT = 5
FRESH_LIMIT = 2


def replay_response(request, value):
    """Only IDs/version are rebound; the archived words/evidence stay exact."""
    def evidence(packet):
        return [(t['turn_id'], t['speaker_id'], t['speaker'], t['text'])
                for t in packet['session_evidence']]
    if evidence(request['input']) != evidence(value):
        raise ValueError('ARCHIVED_PREFIX_CONTEXT_MISMATCH')
    old_history = request['input'].get('guidance_history', [])
    new_history = value.get('guidance_history', [])
    if [h['guidance'] for h in old_history] != [h['guidance'] for h in new_history]:
        raise ValueError('ARCHIVED_PREFIX_GUIDANCE_MISMATCH')
    result = deepcopy(request['output'])
    result['state_version'] = value['state_version']
    retire = result['retire_display_id']
    if retire:
        mapping = {old['display_id']: new['display_id']
                   for old, new in zip(old_history, new_history)}
        result['retire_display_id'] = mapping[retire]
    if (result.get('learning_update') or {}).get('review'):
        raise ValueError('ARCHIVED_REVIEW_REPLAY_NOT_SUPPORTED')
    return result


class PrefixReplay:
    def __init__(self, journal, archived, *, fixture=False):
        self.journal = journal
        self.archived = archived
        self.fixture = fixture
        self.capture = None

    def __getattr__(self, name):
        return getattr(self.journal, name)

    def request(self, value, **options):
        index = len(self.capture.run['requests']) - 1
        record = self.capture.run['requests'][index]
        if options.get('task') != 'COACHING':
            raise ProviderError('UNEXPECTED_TASK_NO_EXTRA_CALL_AUTHORIZED')
        if index < PREFIX_COUNT:
            record.update(response_origin='ARCHIVED_RESPONSE_REPLAY', archive_request_index=index)
            result = replay_response(self.archived[index], value)
            elapsed = self.archived[index]['completed_at_ms'] - self.archived[index]['started_at_ms']
            sleep(.12 if self.fixture else elapsed / 1000)
            return result
        record['response_origin'] = 'AUTHORED_FIXTURE' if self.fixture else 'FRESH_PAID_MODEL_RESPONSE'
        return self.journal.request(value, **options)


class LateFixture:
    """Authored replacement/retention mechanics only; no pedagogical answer."""
    def __init__(self, **options):
        self.calls = 0
        self.telemetry = []
        self.max_output_tokens = 2000
        self.model = 'AUTHORED_FIXTURE_NOT_AI'
        self.prompt = Path(options['prompt_path']).read_text(encoding='utf-8')
        self.output_schema = options['output_schema']

    def request(self, value, **options):
        self.calls += 1
        sleep(.12)
        result = empty_attentive_guidance(value)
        result['speaker_assignments'] = []
        if self.calls == 1:
            result['guidance'] = dict(message='Fixture late-session direction. This is a delivery check, not coaching.',
                evidence_turn_ids=[value['latest_turn_id']], confidence='HIGH')
            result['learning_update'] = dict(plan=dict(opportunity='Fixture replacement.',
                intended_child_action='Fixture action.', evidence_turn_ids=[value['latest_turn_id']]), review=None)
            result['retire_display_id'] = value['active_display_id']
        return result


def run(out, *, paid=False, fixture=False):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    previous = json.loads(ARCHIVE.read_text(encoding='utf-8'))
    archived = next(r for r in previous['runs'] if r['case_id'] == 'ai-story-prize')['requests']
    protocol = json.loads(CASES.read_text(encoding='utf-8'))
    case = deepcopy(protocol['cases'][0])
    durable_dump(out / 'protocol.json', dict(**protocol, selected_case='ai-story-prize',
        archive=str(ARCHIVE), archived_prefix_responses=PREFIX_COUNT, maximum_new_calls=FRESH_LIMIT))
    if not (paid or fixture):
        return
    from playwright.sync_api import sync_playwright
    options = dict(allow_paid_api=True, max_calls=FRESH_LIMIT, model='gpt-6.1-terra', reasoning_effort='low',
        enable_search=False, context_enabled=True, deep_nudges=False,
        review_interval_ms=1500 if fixture else 15000)
    if fixture:
        with patch('src.ede.guided_reasoner.OpenAIReasoner', LateFixture):
            reasoner = GuidedReasoner(**options)
    else:
        reasoner = GuidedReasoner(**options)
    original_provider = reasoner.provider
    audit = dict(mode='AUTHORED_FIXTURE_WITH_ARCHIVED_PREFIX' if fixture else 'MIXED_ARCHIVED_PREFIX_AND_REAL_MODEL_FICTIONAL_TEXT_BROWSER',
        status='RUNNING', model=original_provider.model, reasoning_effort='low', max_requests=FRESH_LIMIT,
        paid_calls=0, request_log=[], runs=[], audio=False, search=False, retries=0, human_ratings=0,
        scope_note='The first five responses are replayed from the previous real run. Only requests 6 and 7 are new. Earlier display timing is simulated; fresh final-receipt-to-render timing is measured.',
        archived_prefix_responses=PREFIX_COUNT, archive=str(ARCHIVE),
        parent_reading='NOT_MEASURED', child_outcomes='NOT_MEASURED')
    (out / 'generation-prompt.txt').write_text(original_provider.prompt, encoding='utf-8')

    def save():
        audit['paid_calls'] = 0 if fixture else len(audit['request_log'])
        durable_dump(out / 'audit.json', audit)

    journal = JournalProvider(original_provider, audit, save, FRESH_LIMIT)
    journal.context = dict(case_id=case['id'], artifact_folder=case['id'])
    mixed = PrefixReplay(journal, archived, fixture=fixture)
    capture = DurableCapture(mixed, audit, save, PREFIX_COUNT + FRESH_LIMIT)
    mixed.capture = capture
    reasoner.provider = capture
    if fixture:
        case['continuation'] = [[round(a/10), round(b/10), r, t] for a, b, r, t in case['continuation']]
        for key in ('trial_window_ms', 'capture_window_ms'):
            case[key] = round(case[key]/10)
        case['capture_window_ms'] += 6000
        case['screen_samples_ms'] = [round(t/10) for t in case['screen_samples_ms']]
    folder = out / case['id']
    folder.mkdir()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='msedge', headless=True)
        page = browser.new_page(viewport={'width': 1440, 'height': 1050})
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        try:
            row = trial(case, 'durable_guidance', reasoner, capture, page, folder)
            analyze(row)
            row['browser_errors'] = errors
            row['retained'] = sum(e['action'] == 'RETAIN' for e in row['presentation_events'])
            row['changes'] = [e for e in row['presentation_events'] if e['action'] in ('REPLACE', 'CLEAR')]
            for metric in row['delivery_metrics']:
                source = next(q for q in row['requests'] if ((q.get('output') or {}).get('guidance') or {}).get('message') == metric['message'])
                metric['response_origin'] = source['response_origin']
            assert len(row['requests']) == PREFIX_COUNT + FRESH_LIMIT
            assert [q['input']['latest_turn_id'] for q in row['requests'][-2:]] == ['t13', 't15']
            assert len(audit['request_log']) == FRESH_LIMIT
            audit['provider_telemetry'] = deepcopy(original_provider.telemetry)
            audit['status'] = 'COMPLETED'
            print(json.dumps(dict(status=audit['status'], paid_calls=0 if fixture else FRESH_LIMIT,
                archived_prefix=PREFIX_COUNT, total_rendered=len(row['displays']),
                fresh_rendered=sum(m['response_origin'] == 'FRESH_PAID_MODEL_RESPONSE' for m in row['delivery_metrics']))), flush=True)
        except BaseException:
            audit['status'] = 'FAILED_OR_INTERRUPTED_NO_RETRY'
            raise
        finally:
            save()
            browser.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', required=True, type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--allow-paid-api', action='store_true')
    mode.add_argument('--fixture', action='store_true')
    args = parser.parse_args()
    run(args.out, paid=args.allow_paid_api, fixture=args.fixture)
