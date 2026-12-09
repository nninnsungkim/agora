"""Matched fictional-text browser replays for three coaching inputs."""
import argparse
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from threading import RLock
from unittest.mock import patch

from src.ede.contracts import empty_attentive_guidance
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.reasoner import ProviderError
from .authentic import metrics
from .delivery import transcript_schedule, trial
from .durable_guidance import FixtureProvider, audit_snapshot
from .review_evidence import DurableCapture, JournalProvider, durable_dump


CONDITIONS = ('current', 'clearer_context', 'prepared_investigations')
REQUEST_LIMIT = 7
GENERATION_LIMIT = 6
SCOPE_LIMIT = 7
MAX_GENERATION_LIMIT = 8
MAX_SCOPE_LIMIT = 10
DATA_DIR = Path(__file__).resolve().parent
CASES = DATA_DIR / 'fresh_conundrum_cases.json'
MATERIAL = DATA_DIR / 'investigation_material.json'
TRANSFER_CASES = DATA_DIR / 'transfer_investigation_cases.json'
TRANSFER_MATERIAL = DATA_DIR / 'transfer_investigation_material.json'
PAIRED_CASES = DATA_DIR / 'paired_inquiry_cases.json'
PAIRED_GENERATION_LIMIT = 3
PAIRED_SCOPE_LIMIT = 4
BASELINE_PROMPT = Path('reports/investigation-transfer-20261116/baseline-prompt.txt')
PIVOT_OPENERS = {
    'wet-towels-and-window-fog': 'Different question. ',
    'school-paper-fox-correction': 'Okay. Now imagine ',
}


def focus_context(packet):
    """Index evidence already available to the current call, without a new inference."""
    evidence = packet['session_evidence']
    child_turns = [turn['turn_id'] for turn in evidence if turn['speaker'] == 'CHILD']
    prior_summary = packet.get('interaction_context')
    previous_ids = set(prior_summary['evidence_turn_ids']) if prior_summary else set()
    summary_anchor = max((i for i, turn in enumerate(evidence) if turn['turn_id'] in previous_ids), default=-1)
    open_focus = {
        'how_to_use': ('Identify the live question, the child’s current position and what is already resolved '
                       'from the cited completed turns. The earlier coach summary is provisional. '
                       'Separate what the family explored from what the coach displayed.'),
        'recent_completed_turn_ids': [turn['turn_id'] for turn in evidence[-5:]],
        'latest_child_turn_ids': child_turns[-2:],
        'earlier_summary': deepcopy(prior_summary),
        'completed_turn_ids_after_summary_evidence': [turn['turn_id'] for turn in evidence[summary_anchor + 1:]],
        'previously_displayed_ids': [row['display_id'] for row in packet.get('guidance_history', [])
                                     if row.get('rendered_at_ms') is not None and not row.get('invalidated')],
        'opportunities_with_evidence_of_parent_use': [row['opportunity_id'] for row in packet.get('learning_history', [])
            if any(review.get('parent_uptake') == 'EVIDENCE_OF_USE' for review in row.get('reviews', []))],
    }
    return {'current_discussion_focus': open_focus, **packet}


class ComparisonReasoner(GuidedReasoner):
    def __init__(self, condition, investigations, **options):
        super().__init__(**options)
        self.condition = condition
        self.investigations = investigations

    def build_context(self, snapshot):
        packet = super().build_context(snapshot)
        if self.condition == 'current':
            return packet
        packet = focus_context(packet)
        if self.condition == 'prepared_investigations':
            packet['prepared_investigations'] = {
                'how_to_use': ('Optional hypothetical exploration material. Use or adapt only if the live evidence '
                               'makes it helpful. Compare with prior dialogue and displayed cards. An option is '
                               'neither a transcript fact nor a required conclusion. Cite actual turn IDs.'),
                'options': deepcopy(self.investigations),
            }
        return packet


def protocols(path=CASES, *, implicit=False):
    cases = json.loads(path.read_text(encoding='utf-8'))['cases']
    for case in cases:
        if implicit:
            prefix = PIVOT_OPENERS[case['id']]
            pivot = case['continuation'][6 - len(case['opening'])]
            suffix = pivot[-1].removeprefix(prefix)
            if suffix == pivot[-1]:
                raise ValueError(f"Expected opening phrase in {case['id']} turn t7")
            pivot[-1] = suffix[0].upper() + suffix[1:]
            case['implicit_pivot_turn_id'] = 't7'
        case['context_note'] = 'The opening gives a hypothetical case. People named in it are scenario characters.'
    return [streamed_protocol(case) for case in cases]


def streamed_protocol(case):
    source = [*case['opening'], *case['continuation']]
    return dict(case, source_turns=[
        dict(turn_id=f't{i}', start_ms=start, end_ms=end, role=role, text=text)
        for i, (start, end, role, text) in enumerate(source, 1)
    ], source_duration_ms=source[-1][1], transport='STREAM_EVENT_QUEUE',
        console_progress=True, capture_sample_screenshots=True)


def paired_protocols():
    pairs = json.loads(PAIRED_CASES.read_text(encoding='utf-8'))['pairs']
    cases = []
    for pair in pairs:
        variant_index = int(pair['varies_at'][1:]) - 1
        if [i for i, turn in enumerate(pair['turns']) if turn[3] is None] != [variant_index]:
            raise ValueError(f'Expected exactly one replaceable turn in {pair["id"]}')
        for variant, text in pair['alternatives'].items():
            turns = deepcopy(pair['turns'])
            turns[variant_index][3] = text
            cases.append(streamed_protocol(dict(
                id=f'{pair["id"]}-{variant}', pair_id=pair['id'], variant=variant,
                variant_turn_id=pair['varies_at'], topic=pair['topic'],
                opening=turns[:3], continuation=turns[3:],
                screen_samples_ms=[23500, 36900, 39300, 44500, 49000],
                capture_visibility_screenshots=True, trial_window_ms=49500, capture_window_ms=70000,
                timeline_origin='dialogue start')))
    return cases


def validate_replay(row, case):
    expected = {v['turn_id']: v['text'] for v in case['source_turns']}
    finals = {v['turn_id']: v['text'] for v in row['final_transcript']}
    fed = {v['event']['event_id'] for v in row['feed']}
    arrived = {v['event_id'] for v in row['events'] if v.get('event_id') in fed}
    received_at = {v['turn_id']: v['received_at_ms'] for v in row['events']
                   if v.get('event_type') == 'TRANSCRIPT_FINAL' and 'received_at_ms' in v}
    checks = {
        'exact_final_text': finals == expected,
        'all_planned_events_received': len(fed) == len(arrived) == sum(len(t['text'].split()) + 1 for t in case['source_turns']),
        'no_future_transcript': all(received_at.get(t['turn_id'], float('inf')) <= q['started_at_ms']
                                    for q in row['requests'] for t in q['input'].get('session_evidence', [])),
        'all_acknowledged_cards_painted': all(c['dom_paint_observed'] for c in row['delivery_metrics']),
        'exact_evidence_quotes': all(c['exact_source_text'] for c in row.get('evidence_checks', [])),
        'no_preloaded_turns': row['preloaded_turn_count'] == 0,
    }
    if case.get('implicit_pivot_turn_id') or case.get('pair_id'):
        checks['no_future_scope_evidence'] = all(
            received_at.get(t['turn_id'], float('inf')) <= request['started_at_ms']
            for request in row['requests'] if request['task'] == 'DISCUSSION_SCOPE'
            for group in ('previous_turns', 'new_turns') for t in request['input'][group]
        )
    return checks


def validate_implicit_fixture(row, pivot_id):
    slots = {slot['slot_id']: slot for slot in row['delivery_slots']}
    painted = {card['display_id']: card for card in row['delivery_metrics'] if card['dom_paint_observed']}
    pivot_slot = next((slot for slot in slots.values()
                       if (slot.get('superseded_draft') or {}).get('turn_id') == pivot_id), {})
    previous = slots.get(pivot_slot.get('slot_id', 0) - 1, {})
    blocked_attempt = next((request for request in row['requests'] if request['task'] == 'COACHING' and
                           (request['input'].get('delivery_policy') or {}).get('slot_id') == pivot_slot.get('slot_id')), None)
    blocked_message = ((blocked_attempt or {}).get('output') or {}).get('guidance') or {}
    replacement = painted.get(pivot_slot.get('display_id'), {})
    return dict(
        fixture_ordinary_card_survives_same_question=any(
            slot['slot_id'] < pivot_slot.get('slot_id', 0) and slot.get('display_id') in painted and
            any(check.get('status') == 'SAME' for check in slot.get('scope_checks', []))
            for slot in slots.values()),
        fixture_pivot_clears_prior_card=bool(previous.get('display_id') in painted and any(
            item['action'] == 'CLEAR' and item['reason'] == 'DISCUSSION_CHANGED' and
            item['display_id'] == previous['display_id'] for item in row['presentation_events'])),
        fixture_earlier_draft_never_paints=bool(blocked_message and all(
            card['message'] != blocked_message['message'] for card in painted.values())),
        fixture_refreshed_card_uses_pivot=bool(replacement.get('source_snapshot_latest_turn') == pivot_id),
    )


class ScopeCapture(DurableCapture):
    """Keep scope traffic from consuming a replay's generation allowance."""
    def __init__(self, provider, audit, save, generation_limit, scope_limit):
        super().__init__(provider, audit, save, generation_limit + scope_limit)
        self.limits = dict(COACHING=generation_limit, DISCUSSION_SCOPE=scope_limit)
        self.reserved = Counter()
        self.reservation_lock = RLock()

    def request(self, value, **options):
        task = options.get('task', 'COACHING')
        budget = 'DISCUSSION_SCOPE' if task == 'DISCUSSION_SCOPE' else 'COACHING'
        with self.reservation_lock:
            if self.reserved[budget] >= self.limits[budget]:
                self.run.setdefault('budget_blocks', []).append(dict(at_ms=self.clock(), task=task))
                self.save()
                raise ProviderError('CALL_BUDGET_EXHAUSTED')
            self.reserved[budget] += 1
        return super().request(value, **options)


def source_hashes():
    return {p.as_posix(): sha256(p.read_bytes()).hexdigest() for p in Path('src').rglob('*')
            if p.is_file() and p.suffix in ('.py', '.js', '.txt', '.html')}


class ScopeCompatibleFixtureProvider(FixtureProvider):
    def request(self, value, *, task, **options):
        if task == 'DISCUSSION_SCOPE':
            self.calls += 1
            return dict(state_version=value['state_version'], changed_at_turn_id=None, recap_turn_id=None)
        return super().request(value, task=task, **options)


class TransferFixtureProvider(ScopeCompatibleFixtureProvider):
    def request(self, value, *, task, **options):
        output = super().request(value, task=task, **options)
        schema = options.get('output_schema') or self.output_schema
        if 'prepared_investigation_id' in schema['properties']:
            pool = value['prepared_investigations']['available']
            output['prepared_investigation_id'] = pool[0]['id'] if output.get('guidance') and pool else None
        return output


class ImplicitScopeFixtureProvider(TransferFixtureProvider):
    """Authored judgments exercise both a continuation and the known pivot."""
    def request(self, value, *, task, **options):
        if task == 'DISCUSSION_SCOPE':
            self.calls += 1
            pivot = next((turn['turn_id'] for turn in value['new_turns'] if turn['turn_id'] == 't7'), None)
            return dict(state_version=value['state_version'], changed_at_turn_id=pivot, recap_turn_id=None)
        if task != 'COACHING':
            return super().request(value, task=task, **options)
        self.calls += 1
        output = empty_attentive_guidance(value)
        latest = value['latest_turn_id']
        slot = value['delivery_policy']['slot_id']
        scope = 'new question' if value.get('latest_discussion_change') else 'earlier question'
        actions = {
            1: 'Ask what would change their mind.',
            2: 'Let them make a prediction before trying it.',
            3: 'Ask them to explain why the new detail matters.',
            4: 'Consider whether the same idea would work in a different situation.',
            5: 'Ask which evidence would help someone who missed the first discussion.',
            6: 'Let them choose the next question.',
        }
        text = f'{actions[slot]} Authored fixture for the {scope}.'
        output['speaker_assignments'] = []
        output['guidance'] = dict(message=text, evidence_turn_ids=[latest], confidence='HIGH')
        output['learning_update'] = dict(plan=dict(opportunity=f'Authored approach for slot {slot}.',
            intended_child_action='Compare explanations.', evidence_turn_ids=[latest]), review=None)
        output['guidance_change'] = None
        if value.get('active_display_id'):
            output['retire_display_id'] = value['active_display_id']
            output['guidance_change'] = dict(relation='ALTERNATIVE', evidence_turn_ids=[latest],
                contribution='Authored lifecycle test.', advantage='Distinct authored comparison.')
        if 'prepared_investigation_id' in options['output_schema']['properties']:
            output['prepared_investigation_id'] = None
        return output


class PairedFixtureProvider(ScopeCompatibleFixtureProvider):
    """Check the browser path with known authored decisions, before calling a model."""
    def request(self, value, *, task, **options):
        if task not in ('COACHING', 'DISCUSSION_SCOPE'):
            return super().request(value, task=task, **options)
        self.calls += 1
        if task == 'DISCUSSION_SCOPE':
            pivot = next((turn['turn_id'] for turn in value['new_turns']
                          if 'big window in the lunch room' in turn['text']), None)
            return dict(state_version=value['state_version'], changed_at_turn_id=pivot, recap_turn_id=None)
        output = empty_attentive_guidance(value)
        output.update(speaker_assignments=[], guidance_change=None)
        if value.get('active_display_id') or value.get('latest_discussion_change'):
            return output
        turn_id = value['latest_turn_id']
        text = ('Try a line that starts with yesterday’s last person. Who would still miss out?'
                if 'swing' in value['session_evidence'][0]['text']
                else 'Ask what note they predict before tapping. Then compare the prediction with what they hear.')
        output['guidance'] = dict(message=text, evidence_turn_ids=[turn_id], confidence='HIGH')
        output['learning_update'] = dict(plan=dict(opportunity='Authored paired browser probe.',
            intended_child_action='Test a prediction.', evidence_turn_ids=[turn_id]), review=None)
        return output


def validate_paired_fixture(row, case):
    cards = row['delivery_metrics']
    visibility = [event for event in row['guidance_visibility'] if event['server_frame_ms'] is not None]
    boundary = row.get('discussion_boundary')
    if case['variant'] == 'topic-change':
        return dict(card_painted_before_pivot=len(cards) == 1 and cards[0]['at_s'] < 37.82,
                    pivot_detected=bool(boundary and boundary['turn_id'] == case['variant_turn_id']),
                    retired_without_successor=bool(visibility and not visibility[-1]['visible']))
    return dict(card_painted=len(cards) == 1, no_false_boundary=not boundary,
                retained_through_followup=bool(visibility and visibility[-1]['visible']))


def run(out, *, paid=False, fixture=False, transfer=False, timing_retest=False, implicit_retest=False,
        paired=False, case_id=None, generation_limit=GENERATION_LIMIT, scope_limit=SCOPE_LIMIT):
    if paid == fixture:
        raise ValueError('Choose an explicitly authorized paid run or the offline fixture.')
    if paired:
        if transfer or timing_retest or implicit_retest or (generation_limit, scope_limit) != (GENERATION_LIMIT, SCOPE_LIMIT):
            raise ValueError('Paired mode uses its own fixed cases and request caps.')
        generation_limit, scope_limit = PAIRED_GENERATION_LIMIT, PAIRED_SCOPE_LIMIT
    if not (1 <= generation_limit <= MAX_GENERATION_LIMIT and 0 <= scope_limit <= MAX_SCOPE_LIMIT):
        raise ValueError(f'Use at most {MAX_GENERATION_LIMIT} generation and {MAX_SCOPE_LIMIT} scope '
                         'requests per implicit replay.')
    if not (implicit_retest or paired) and (generation_limit != GENERATION_LIMIT or scope_limit != SCOPE_LIMIT):
        raise ValueError('Separate budgets require --implicit-retest.')
    timing_retest = timing_retest or implicit_retest
    transfer = transfer or timing_retest
    cases = paired_protocols() if paired else protocols(TRANSFER_CASES if transfer else CASES, implicit=implicit_retest)
    if case_id:
        if not (timing_retest or paired):
            raise ValueError('Selecting a single case requires --timing-retest.')
        cases = [case for case in cases if case['id'] == case_id]
        if not cases:
            raise ValueError(f'Unknown replay case: {case_id}')
    material = {} if paired else json.loads((TRANSFER_MATERIAL if transfer else MATERIAL).read_text(encoding='utf-8'))
    conditions = ('paired_inquiry',) if paired else ('current', 'prepared_investigations') if transfer else CONDITIONS
    if timing_retest:
        conditions = ('prepared_investigations',)
    separate_budgets = implicit_retest or paired
    request_limit = (generation_limit + scope_limit if separate_budgets else
                     6 if transfer and (not timing_retest or case_id) else REQUEST_LIMIT)
    if fixture and not separate_budgets:
        # Exercise the three model-packet boundaries through the real browser.
        for case in cases:
            case['continuation'] = []
            case['source_turns'] = case['source_turns'][:3]
            case['source_duration_ms'] = case['source_turns'][-1]['end_ms']
            case['trial_window_ms'] = max(30500, case['source_duration_ms'] + 2000)
            case['capture_window_ms'] = case['trial_window_ms'] + 10000
            case['screen_samples_ms'] = [24000]
        cases = cases[:1]
    # Reverse the condition order for the second topic to reduce systematic order bias.
    plan = [(case, condition) for i, case in enumerate(cases)
            for condition in (conditions if i % 2 == 0 else reversed(conditions))]
    max_requests = len(plan) * request_limit
    out.mkdir(parents=True, exist_ok=False)
    audit = dict(mode='AUTHORED_OUTPUT_FIXTURE' if fixture else 'REAL_MODEL_FICTIONAL_TEXT_BROWSER',
                 status='RUNNING', max_requests=max_requests if paid else 0,
                 paid_calls=0, request_log=[], runs=[], protected_hashes=source_hashes(),
                 model='gpt-6.1-terra' if paid else 'AUTHORED_FIXTURE_NOT_AI',
                 reasoning_effort='low', interval_ms=20000, audio=False, search=False, retries=0,
                 human_ratings=0, learning_effect='NOT_MEASURED', provider_telemetry=[])
    protocol = dict(cases=cases, conditions=conditions, material=material,
                    order=[(case['id'], condition) for case, condition in plan], cap_per_run=request_limit)
    if separate_budgets:
        separate_caps = dict(implicit_retest=implicit_retest, paired=paired, task_caps_per_replay=dict(
            COACHING=generation_limit, DISCUSSION_SCOPE=scope_limit))
        audit.update(separate_caps)
        protocol.update(separate_caps)
    durable_dump(out / 'protocol.json', protocol)
    save_lock = RLock()

    def save():
        with save_lock:
            audit['paid_calls'] = len(audit['request_log']) if paid else 0
            if separate_budgets:
                audit['request_counts'] = dict(Counter(entry['task'] for entry in audit['request_log']))
            durable_dump(out / 'audit.json', audit_snapshot(audit))

    from playwright.sync_api import sync_playwright
    save()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel='msedge', headless=True)
            try:
                for case, condition in plan:
                    options = dict(allow_paid_api=paid, max_calls=request_limit, model='gpt-6.1-terra',
                                   reasoning_effort='low', enable_search=False, context_enabled=True,
                                   deep_nudges=False, delivery_interval_ms=20000)
                    case = deepcopy(case)
                    if transfer and condition == 'current':
                        options.update(prompt_path=BASELINE_PROMPT, track_investigations=False)
                    elif transfer:
                        case['session_brief'] = {'prepared_investigations': material[case['id']]}
                    def make_reasoner():
                        if transfer or paired:
                            return GuidedReasoner(**options)
                        return ComparisonReasoner(condition, material[case['id']], **options)
                    if fixture:
                        provider = (PairedFixtureProvider if paired else ImplicitScopeFixtureProvider if implicit_retest else
                                    TransferFixtureProvider if transfer else ScopeCompatibleFixtureProvider)
                        with patch('src.ede.guided_reasoner.OpenAIReasoner', provider):
                            reasoner = make_reasoner()
                    else:
                        reasoner = make_reasoner()
                    journal = JournalProvider(reasoner.provider, audit, save, max_requests)
                    name = f'{case["id"]}/{condition}'
                    folder = out / name
                    folder.mkdir(parents=True)
                    journal.context = dict(case_id=case['id'], condition=condition, artifact_folder=name)
                    capture = (ScopeCapture(journal, audit, save, generation_limit, scope_limit) if separate_budgets
                               else DurableCapture(journal, audit, save, request_limit))
                    reasoner.provider = capture
                    page = browser.new_page(viewport={'width': 1440, 'height': 1050})
                    errors = []
                    page.on('pageerror', lambda error: errors.append(str(error)))
                    print(json.dumps(dict(case=case['id'], condition=condition, event='START')), flush=True)
                    try:
                        row = trial(case, condition, reasoner, capture, page, folder, scheduler=transcript_schedule)
                        row['browser_errors'] = errors
                        metrics(row)
                        row['checks'] = validate_replay(row, case)
                        if implicit_retest and fixture:
                            row['checks'].update(validate_implicit_fixture(row, case['implicit_pivot_turn_id']))
                        if paired and fixture:
                            row['checks'].update(validate_paired_fixture(row, case))
                    finally:
                        if capture.run is not None:
                            capture.run['protocol'] = case
                            capture.run['browser_errors'] = errors
                            if separate_budgets:
                                capture.run['request_counts'] = dict(Counter(
                                    entry['task'] for entry in capture.run['requests']))
                        audit['provider_telemetry'].extend(journal.provider.telemetry)
                        page.close()
                        save()
                    print(json.dumps(dict(case=case['id'], condition=condition, event='DONE',
                          requests=len(row['requests']), cards=len(row['delivery_metrics']),
                          checks=row['checks'])), flush=True)
            finally:
                browser.close()
        audit['status'] = 'COMPLETED' if all(all(row['checks'].values()) and not any(row[k] for k in
            ('feed_errors', 'browser_errors', 'server_errors')) for row in audit['runs']) else 'COMPLETED_WITH_ERRORS'
    except BaseException:
        audit['status'] = 'FAILED_OR_INTERRUPTED_NO_RETRY'
        raise
    finally:
        audit['protected_unchanged'] = source_hashes() == audit['protected_hashes']
        save()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--transfer', action='store_true', help='Run the two new conversations with the repetition fix.')
    parser.add_argument('--timing-retest', action='store_true', help='Replay both transfer conversations with the fixed preparation path.')
    parser.add_argument('--implicit-retest', action='store_true',
                        help='Replay the two prepared conditions with explicit t7 openers removed.')
    parser.add_argument('--paired', action='store_true',
                        help='Replay four matched inquiry variants with fixed per-variant request caps.')
    parser.add_argument('--case', help='Select one existing case in a timing retest.')
    parser.add_argument('--generation-limit', type=int, default=GENERATION_LIMIT,
                        choices=range(1, MAX_GENERATION_LIMIT + 1), help='Per replay in implicit mode; default: %(default)s.')
    parser.add_argument('--scope-limit', type=int, default=SCOPE_LIMIT,
                        choices=range(MAX_SCOPE_LIMIT + 1), help='Per replay in implicit mode; default: %(default)s.')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--allow-paid-api', action='store_true')
    mode.add_argument('--fixture', action='store_true')
    args = parser.parse_args()
    run(args.out, paid=args.allow_paid_api, fixture=args.fixture, transfer=args.transfer,
        timing_retest=args.timing_retest, implicit_retest=args.implicit_retest, paired=args.paired, case_id=args.case,
        generation_limit=args.generation_limit, scope_limit=args.scope_limit)
