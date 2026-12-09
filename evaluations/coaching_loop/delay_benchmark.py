"""Compare Edge delivery under added 0/3/8 s coaching-response holds on one source."""
import argparse
from collections import Counter
from hashlib import sha256
from math import ceil
import json
from pathlib import Path
from random import Random
from statistics import median
from uuid import uuid4
from unittest.mock import patch

from src.ede.contracts import empty_attentive_guidance
from src.ede.engine import Engine
from . import authentic, delivery
from .actual_retirement import OBSERVER
from .review_evidence import durable_dump
from .validate_parent_child_replay import _received_snapshot, TURN_FIELDS


DELAYS = (0, 3000, 8000)
GLANCE_MS = 5000
DEFAULT = Path(__file__).with_name('development_sources') / 'black-box-parent-daughter.json'
POINT = 'Which ends do you think are joined inside the box? What pattern makes you think that?'
QUESTION = 'Which ends are joined inside the box?'
STAGES = ('worker_queue_ms', 'work_start_to_generation_ms', 'final_to_work_start_ms', 'generation_ms',
          'generation_to_scope_ms', 'scope_ms', 'scope_apply_wait_ms', 'scope_to_issue_ms',
          'generation_to_issue_ms', 'issue_to_render_ack_ms', 'final_to_display_ms')


class RopeFixture(authentic.PublishedFixtureProvider):
    """Exercise the pipeline with authored intent conditioned only on supplied turns."""
    def request(self, packet, *, task, **options):
        if task != 'COACHING':
            result = super().request(packet, task=task, **options)
            if task == 'DISCUSSION_SCOPE':
                resolved = [dict(display_id=card['display_id'], turn_id='t12')
                            for card in packet.get('displayed_references', [])
                            if card['message'] == POINT and 't12' in card['answer_turn_ids']]
                if resolved:
                    result['resolved_displayed'] = resolved
            return result
        self.calls += 1
        fields = options['output_schema']['properties']
        result = empty_attentive_guidance(packet)
        result['speaker_assignments'] = []
        result['context_update'] = None
        if 'stack_updates' in fields:
            result['stack_updates'] = None
            result.pop('retire_display_id', None)
        if 'guidance_change' in fields:
            result['guidance_change'] = None
        if 'prepared_investigation_id' in fields:
            result['prepared_investigation_id'] = None
        ids = {turn['turn_id'] for turn in packet['session_evidence']}
        if 't12' in ids and 'stack_updates' in fields:
            result['stack_updates'] = [dict(display_id=card['display_id'], action='ADDRESSED',
                evidence_turn_ids=['t12']) for card in packet.get('guidance_stack', [])
                if (card.get('guidance') or {}).get('message') == POINT]
        elif 't2' in ids and not packet.get('guidance_history'):
            result['guidance'] = dict(message=POINT, evidence_turn_ids=['t2'], confidence='HIGH')
            result['learning_update'] = dict(review=None, plan=dict(
                opportunity='Compare the rope ends.', intended_child_action='Identify linked ends.',
                evidence_turn_ids=['t2']))
            if 'stack_updates' in fields:
                result['context_update'] = dict(open_question=dict(question=QUESTION,
                    evidence_turn_ids=['t2']), child_idea_turn_ids=[], parent_contribution_turn_ids=[])
        return result


def observed_trial(protocol, condition, reasoner, capture, page, folder, **kwargs):
    probe = Path(__file__).with_name('stack_visibility.js').read_text(encoding='utf-8')
    glances = []
    inquiry_updates = []
    offsets = range(GLANCE_MS, protocol['source_duration_ms'] + 1, GLANCE_MS)
    commit = Engine.commit

    def observed_commit(engine, candidate, now_ms):
        with engine.lock:
            before = (engine.state.interaction_context or {}).get('open_question')
            outcome = commit(engine, candidate, now_ms)
            after = (engine.state.interaction_context or {}).get('open_question')
            if before != after:
                inquiry_updates.append(dict(at_ms=now_ms, question=after,
                    work_id=(outcome.get('work_timing') or {}).get('work_id'),
                    source_turn_ids=after.get('evidence_turn_ids', []) if after else []))
            return outcome

    def glance():
        row = capture.run
        anchor = row.get('scheduled_opportunity_at_ms') if row else None
        if anchor is None or len(glances) == len(offsets):
            return
        now = capture.clock() - anchor
        planned = offsets[len(glances)]
        if now < planned:
            return
        sample = page.evaluate(f'''() => ({{
            browser_ms:performance.now(), cards:({probe})(), screen:window.retirementState()
        }})''')
        observed = round(sample['browser_ms'] + row['clock_calibration']['offset_ms'] - anchor)
        glances.append(dict(planned_ms=planned, observed_ms=observed, cards=sample['cards'],
                            screen=sample['screen']))

    base = delivery.OBSERVER
    with (patch.object(delivery, 'OBSERVER', f'() => {{ ({base})(); ({OBSERVER})(); }}'),
          patch.object(Engine, 'commit', observed_commit)):
        row = delivery.trial(protocol, condition, reasoner, capture, page, folder,
                             check_run=glance, **kwargs)
    offset = row['clock_calibration']['offset_ms'] - row['scheduled_opportunity_at_ms']
    row['glances'] = glances
    row['inquiry_updates'] = inquiry_updates
    row['browser_user_agent'] = page.evaluate('navigator.userAgent')
    row['workspace_frames'] = [
        dict(event, observed_ms=round(event['frame_ms'] + offset))
        for event in page.evaluate('window.retirementFrames')
        if event['frame_ms'] is not None
    ]
    return row


def distribution(values):
    values = sorted(x for x in values if type(x) in (int, float))
    return (dict(n=len(values), p50_ms=median(values), p95_ms=values[ceil(.95*len(values))-1])
            if values else dict(n=0, p50_ms=None, p95_ms=None))


def fields(rows):
    return [tuple(t.get(key) for key in TURN_FIELDS) for t in rows]


def validate(audit, row, case, delay):
    """Compare tape and packets to the actual exact prefix at dispatch."""
    anchor = row['scheduled_opportunity_at_ms']
    expected = [(f't{i}', authentic.source_role(case,t['role']), t['text'], t['start_ms'], t['end_ms'])
                for i,t in enumerate(case['source_turns'],1)]
    finals = [e for e in row['events'] if e.get('event_type') == 'TRANSCRIPT_FINAL']
    exact = [(t['turn_id'],t['speaker'],t['text'],t['start_ms']-anchor,t['end_ms']-anchor)
             for t in finals] == expected
    feed_fields = (*TURN_FIELDS, 'event_type', 'start_ms', 'end_ms')
    scheduled = authentic.transcript_schedule(case, 'benchmark', anchor)
    tape = [(sent['planned_ms'], tuple(sent['event'][k] for k in feed_fields)) for sent in row['feed']]
    exact_word_tape = tape == [(at,tuple(event[k] for k in feed_fields)) for at,event in scheduled]
    by_id = {t['turn_id']:t for t in finals}
    mismatches = []
    eligible_scope = ('previous_turns', 'new_turns', 'earlier_answer_turns')
    for index, request in enumerate(row['requests'], 1):
        packet = request['input']
        if request['task'] == 'COACHING' and fields(packet.get('session_evidence', [])) != fields(
                _received_snapshot(row['events'], request)):
            mismatches.append(dict(request=index, field='session_evidence'))
        for group in (*[packet.get(k,[]) for k in eligible_scope],
                      (packet.get('inquiry_context') or {}).get('anchor_turns',[])):
            for turn in group:
                final = by_id.get(turn['turn_id'])
                if not final or final['received_at_ms'] > request['started_at_ms'] or any(
                        turn.get(k) != final.get(k) for k in TURN_FIELDS if k in turn):
                    mismatches.append(dict(request=index, turn_id=turn['turn_id']))
    holds = audit['coaching_response_holds']
    completed = Counter((q['input']['state_version'], q['input'].get('latest_turn_id'))
                        for q in row['requests'] if q['task'] == 'COACHING' and not q.get('error'))
    recorded = Counter((h['state_version'],h['latest_turn_id']) for h in holds)
    wakeups = (completed == recorded and bool(holds) and all(h['requested_ms'] == delay and
        h['woken_monotonic_ns']-h['started_monotonic_ns'] >= delay * 1_000_000 for h in holds))
    errors = (row['browser_errors']+row['server_errors']+row['feed_errors']+
              [q['error'] for q in row['requests'] if q.get('error')])
    paints = {c['id'] for f in row['workspace_frames'] for c in f['cards']}
    unpainted_acknowledgments = [c['display_id'] for c in row['displays']
                               if c.get('rendered_at_ms') is not None and c['display_id'] not in paints]
    return dict(valid=(exact and exact_word_tape and not mismatches and wakeups and not errors and not row.get('budget_blocks')
                      and not unpainted_acknowledgments
                      and row['preloaded_turn_count']==0 and row['runtime_settings']['stack_enabled']
                      and audit['status']=='COMPLETED' and audit['protected_unchanged']),
                exact_source=exact, exact_word_tape=exact_word_tape, final_count=len(finals), future_or_changed=mismatches,
                unpainted_acknowledgments=unpainted_acknowledgments,
                wakeups_verified=wakeups, errors=errors, budget_blocks=len(row.get('budget_blocks', [])))


def summarize(audit, row, case, delay):
    anchor = row['scheduled_opportunity_at_ms']
    finals = [e for e in row['events'] if e.get('event_type') == 'TRANSCRIPT_FINAL']
    rendered = [card for card in row['displays'] if card.get('rendered_at_ms') is not None]
    timing = [card.get('delivery_timing') or {} for card in rendered]
    stage = {key:distribution(row.get(key) for row in timing) for key in STAGES}
    stage['scheduled_final_to_ingestion_ms'] = distribution(e['received_at_ms']-e['end_ms'] for e in finals)
    stage['coaching_response_observed_hold_ms'] = distribution(
        (h['woken_monotonic_ns'] - h['started_monotonic_ns']) / 1e6 for h in audit['coaching_response_holds'])
    stage['available_coaching_response_ms'] = distribution(
        q['completed_at_ms']-q['started_at_ms'] for q in row['requests']
        if q['task']=='COACHING' and not q.get('error'))
    coaching = [q for q in row['requests'] if q['task']=='COACHING' and not q.get('error')]
    by_turn = {e['turn_id']:e['received_at_ms'] for e in finals}
    stage['latest_cited_final_to_open_question_commit_ms'] = distribution(
        update['at_ms']-max(by_turn[tid] for tid in update['source_turn_ids'])
        for update in row['inquiry_updates']
        if update['source_turn_ids'] and all(tid in by_turn for tid in update['source_turn_ids']))
    state_before = {update['work_id']:update['at_ms'] for update in row['inquiry_updates'] if update['work_id']}
    stage['open_question_commit_to_same_work_card_ack_ms'] = distribution(
        card['rendered_at_ms']-state_before[work['work_id']]
        for card,work in zip(rendered,timing) if work.get('work_id') in state_before)
    observed = [set(c['id'] for c in f['cards']) for f in row['workspace_frames']]
    stage['issue_to_first_painted_frame_ms'] = distribution(
        next((f['observed_ms']+anchor-card['issued_at_ms'] for f in row['workspace_frames']
              if any(c['id']==card['display_id'] for c in f['cards'])),None)
        for card in rendered)
    wording = [normalized(c['guidance']['message']) for c in rendered]
    glance_ids = [set(c['display_id'] for c in g['cards'] if c['lead_visibility']=='visible')
                  for g in row['glances']]
    proxy = dict(scheduled_glances=len(glance_ids), no_readable_lead=sum(not ids for ids in glance_ids),
        glance_time_error_ms=distribution(g['observed_ms']-g['planned_ms'] for g in row['glances']),
        painted_stack_changes=sum(a!=b for a,b in zip(observed,observed[1:])),
        changed_since_prior_glance=sum(a!=b for a,b in zip(glance_ids,glance_ids[1:])),
        exact_duplicate_displays=len(wording)-len(set(wording)),
        readable_lead_counts=[len(ids) for ids in glance_ids],
        readable_text_words=[sum(len(c['text'].split()) for c in g['screen']['cards'] if c['id'] in ids)
                             for ids,g in zip(glance_ids,row['glances'])],
        full_card_counts=[sum(c['full_message_visible'] for c in g['cards']) for g in row['glances']])
    return dict(delay_ms=delay, integrity=validate(audit,row,case,delay), stage_ms=stage,
        model=audit.get('model'), reasoning_effort=audit.get('reasoning_effort'),
        browser_user_agent=row.get('browser_user_agent'),
        observed_cards=[dict(display_id=c['display_id'], confirmed_replay_ms=c['rendered_at_ms']-anchor,
                             message=c['guidance']['message']) for c in rendered],
        scope_requests=sum(q['task']=='DISCUSSION_SCOPE' for q in row['requests']),
        source_finals_during_coaching=sum(any(q['started_at_ms'] <= e['received_at_ms'] < q['completed_at_ms']
                            for q in coaching) for e in finals),
        accessibility_proxies=proxy,
        semantic_state_stage='Observed open-question commit only; background inference has no separate output clock.',
        real_speech_to_asr_clock='UNMEASURED',
        stale_semantic_rate=None, missed_help_rate=None, semantic_duplicate_rate=None, useful_at_display_rate=None,
        human_interruption_or_learning='UNMEASURED')


def fixture_lifecycle(row):
    """Record the authored resolution's screen outcome without a quality score."""
    start = row['scheduled_opportunity_at_ms']
    answer = next((e['received_at_ms']-start for e in row['events']
                   if e.get('event_type')=='TRANSCRIPT_FINAL' and e['turn_id']=='t12'), None)
    appeared = next((f for f in row['workspace_frames'] if POINT in [c['text'] for c in f['cards']]),None)
    retired = next((f for f in row['workspace_frames'] if appeared and answer is not None
                    and f['observed_ms']>=max(answer,appeared['observed_ms'])
                    and not f['cards'] and not f['question']),None)
    return dict(known_answer_ms=answer, card_first_painted_ms=appeared['observed_ms'] if appeared else None,
                disappeared_with_its_left_question_ms=retired['observed_ms'] if retired else None)


def ui_hashes():
    files = [p for p in Path('web').rglob('*') if p.is_file()]
    files.append(Path('iphone-experiment/live.mjs'))
    return {p.as_posix():sha256(p.read_bytes()).hexdigest() for p in sorted(files)}


def normalized(message):
    return ' '.join(message.casefold().split())


def review_items(arms):
    items = []
    for delay, row in arms:
        anchor = row['scheduled_opportunity_at_ms']
        points = {c['display_id']:c['guidance']['message'] for c in row['displays']}
        first_seen = set()
        samples = [('GLANCE',g['observed_ms'],[
            card for card in g['screen']['cards'] if card['id'] in {
                line['display_id'] for line in g['cards'] if line['lead_visibility']=='visible'}]) for g in row['glances']]
        for frame in row['workspace_frames']:
            new = [c for c in frame['cards'] if c['id'] not in first_seen]
            if new:
                samples.append(('FIRST_DISPLAY',frame['observed_ms'],new))
                first_seen.update(c['id'] for c in new)
        for kind, at, cards in samples:
            key = uuid4().hex[:12]
            prefix = [dict(speaker=t['speaker'],text=t['text'],arrived_ms=t['received_at_ms']-anchor)
                      for t in row['events'] if t.get('event_type')=='TRANSCRIPT_FINAL'
                      and t['received_at_ms'] <= at+anchor]
            earlier = {c['id']:c['text'] for frame in row['workspace_frames'] if frame['observed_ms'] < at
                       for c in frame['cards']}
            items.append((delay,dict(id=key, kind=kind, replay_ms=at, context=prefix,
                earlier_card_text=list(earlier.values()), cards=[
                dict(visible=c['text'], full_message=points.get(c['id'])) for c in cards])))
    Random(1729).shuffle(items)
    return dict(items=[item for _,item in items], rubric=RUBRIC), {item['id']:delay for delay,item in items}


RUBRIC = ('At this moment, using only the transcript prefix and visible card text, rate whether the parent '
          'needed help and whether any useful, actionable point was available. For each shown point, rate '
          'stale if its question was already answered or the inquiry moved on, and duplicate if it reoffers '
          'an action already suggested or taken. Keep uncertain answers null.')


def score_review(packet, key, ratings):
    """Keep unknown rating denominators out of the rates, including blank screens."""
    by_id = {row['id']:row for row in packet['items']}
    if set(ratings) - by_id.keys() or by_id.keys() != key.keys():
        raise ValueError('Review IDs do not match this run.')
    denominators = ('known_needed', 'rated_needed', 'stale_rated', 'duplicate_rated', 'usable_rated',
                    'glance_stale_rated')
    reviewed = {delay:Counter(dict.fromkeys(denominators,0)) for delay in DELAYS}
    for item_id,rating in ratings.items():
        item = by_id[item_id]
        fields = ('need', 'usable')
        card_fields = ('stale', 'duplicate', 'usable')
        if set(rating) != {*fields,'cards'} or len(rating['cards']) != len(item['cards']) or any(
                set(card) != set(card_fields) for card in rating['cards']):
            raise ValueError('Review rating shape does not match its screen.')
        values = [rating[k] for k in fields] + [card[k] for card in rating['cards'] for k in card_fields]
        if any(value is not None and type(value) is not bool for value in values):
            raise ValueError('Ratings must be true, false, or null.')
        if rating['usable'] is True and not item['cards']:
            raise ValueError('A blank screen has no available usable card.')
        counts = reviewed[key[item_id]]
        counts['review_items_submitted'] += 1
        if item['kind']=='GLANCE' and rating['need'] is True:
            counts['known_needed'] += 1
            if rating['usable'] is not None:
                counts['rated_needed'] += 1
                counts['missed'] += not rating['usable']
        prefix = 'glance_' if item['kind']=='GLANCE' else ''
        for card in rating['cards']:
            for field in card_fields:
                if card[field] is not None:
                    counts[prefix+field+'_rated'] += 1
                    counts[prefix+field] += card[field]
    return {str(delay):dict(counts, **{
        name:counts[yes]/counts[total] if counts[total] else None
        for name,yes,total in (
            ('stale_at_display_rate','stale','stale_rated'),
            ('semantic_duplicate_at_display_rate','duplicate','duplicate_rated'),
            ('usable_at_display_rate','usable','usable_rated'),
            ('stale_at_sampled_glances_rate','glance_stale','glance_stale_rated'),
            ('missed_help_at_sampled_needed_glances_rate','missed','rated_needed'))
    }) for delay,counts in reviewed.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case',type=Path,default=DEFAULT)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--ratings',type=Path,help='Score a completed comparison using its exported ratings template')
    parser.add_argument('--max-requests-per-arm',type=int)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--fixture',action='store_true')
    mode.add_argument('--allow-paid-api',action='store_true',help='Use only with a new approved total allowance')
    args=parser.parse_args()
    if args.ratings:
        if args.fixture or args.allow_paid_api:
            parser.error('Score an existing run without replaying it.')
        read = lambda path:json.loads(path.read_text(encoding='utf-8'))
        packet=read(args.out/'blind-review.json')
        key=read(args.out/'arm-key.json')
        scores=score_review(packet,key,read(args.ratings))
        durable_dump(args.out/'review-scores.json',scores)
        return 0
    if not (args.fixture or args.allow_paid_api):
        parser.error('Select --fixture for offline verification or --allow-paid-api for a newly authorized run.')
    if args.allow_paid_api and args.max_requests_per_arm is None:
        parser.error('Set a newly approved --max-requests-per-arm; the total cap is three times this value.')
    cap = 24 if args.max_requests_per_arm is None else args.max_requests_per_arm
    if not 1 <= cap <= 50:
        parser.error('Use 1–50 requests per arm.')
    case=json.loads(args.case.read_text(encoding='utf-8'))
    if args.fixture and sha256(args.case.read_bytes()).hexdigest() != sha256(DEFAULT.read_bytes()).hexdigest():
        parser.error('The authored fixture is specific to the checked-in rope source.')
    args.out.mkdir(parents=True,exist_ok=False)
    report=dict(mode='AUTHORED_OUTPUTS' if args.fixture else 'FRESH_PAID_RESPONSES',
        status='IN_PROGRESS', source=case['source'], source_sha256=sha256(args.case.read_bytes()).hexdigest(),
        factor='Delay after each completed COACHING provider response and before return to the Reasoner',
        hypothesis='Added delay can shift or suppress browser delivery while the same evidence continues.',
        success_criteria='Same exact tape, no future messages, measured holds, same protected app and zero failures.',
        source_timing=case['source_timing'], delay_arms_ms=DELAYS, cap_per_arm=cap,
        total_paid_cap=0 if args.fixture else len(DELAYS)*cap,
        source_original_timestamps=case['source'].get('original_timestamps'),
        review_status='UNREVIEWED', arms=[])
    assets = report['ui_asset_hashes'] = ui_hashes()
    durable_dump(args.out/'comparison.json',report)
    rows=[]; protected=None
    for delay in DELAYS:
        out=args.out/f'delay-{delay}'
        authentic.run(args.case,out,paid=args.allow_paid_api,fixture=args.fixture,
            max_requests=cap,coaching_delay_ms=delay,full_fixture=True,
            fixture_provider=RopeFixture,trial_runner=observed_trial)
        audit=json.loads((out/'audit.json').read_text(encoding='utf-8')); row=audit['runs'][0]
        if protected is None:
            protected=audit['protected_hashes']
        result=summarize(audit,row,case,delay)
        if args.fixture:
            result['fixture_lifecycle']=fixture_lifecycle(row)
        result.update(paid_calls=audit['paid_calls'],
            runtime_matches_first=(protected==audit['protected_hashes'] and assets==ui_hashes()))
        result['integrity']['valid'] &= result['runtime_matches_first']
        report['arms'].append(result)
        rows.append((delay,row))
        durable_dump(args.out/'comparison.json',report)
    packet,key=review_items(rows)
    durable_dump(args.out/'blind-review.json',packet)
    durable_dump(args.out/'arm-key.json',key)
    rating_template = {item['id']:dict(need=None,usable=None,
        cards=[dict(stale=None,duplicate=None,usable=None) for _ in item['cards']]) for item in packet['items']}
    durable_dump(args.out/'ratings-template.json',rating_template)
    report['status']='PASS' if all(r['integrity']['valid'] for r in report['arms']) else 'INVALID_COMPARISON'
    durable_dump(args.out/'comparison.json',report)
    print(json.dumps({'status':report['status'],'paid_calls':sum(r['paid_calls'] for r in report['arms'])}))
    return 0 if report['status']=='PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
