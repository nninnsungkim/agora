"""Exercise the shipping parent screen, Engine and Governor with authored decisions.

No paid provider, audio, source retrieval, cadence simulation, or quality ratings.
"""
from contextlib import closing
import argparse
from hashlib import sha256
import json
from pathlib import Path
from threading import Thread
from time import monotonic
from unittest.mock import patch
from uuid import uuid4

from .glance_delivery import AuthoredCoach


class StackFixture(AuthoredCoach):
    supports_guidance_stack = True
    delivery_interval_ms = 20000
    stack_updates = None
    card_context = None
    alternative_directions = ()

def option_context(title, direction):
    return dict(title=title, direction=direction, why=None,
                useful_while='The family is deciding how to share the map.',
                retire_when='The family has explored this question.')


def run(viewport=(1440, 900), *, long_cards=False, require_stable=False, grouped_choices=False):
    from playwright.sync_api import expect, sync_playwright
    from src.coaching_cadence import CoachingCadence
    from src.coaching_jobs import CoachingJobs
    from src.family.repository import Repository
    from src.family.service import FamilyService
    from src.iphone_experiment import create_server

    class ControlledJobs(CoachingJobs):
        allow_paint = True

        def pump(self, now_ms):
            pass  # Decisions enter the real Engine at the authored checkpoints.

        def check_active_presentation(self, now_ms):
            return self.allow_paint and super().check_active_presentation(now_ms)

    coach = StackFixture()
    with closing(Repository('sqlite:///:memory:', initialize=True)) as repo:
        family = FamilyService(repo, 'stack-screen-test', reasoner=coach)
        family.onboard(dict(context_consent_active=True, parent_name='Parent', child_name='Child'))
        rehearsal = family.rehearsal
        key = uuid4().hex
        with create_server('127.0.0.1', 0, key, rehearsal) as server, sync_playwright() as p:
            Thread(target=server.serve_forever, daemon=True).start()
            browser = p.chromium.launch(channel='msedge', headless=True)
            try:
                page = browser.new_page(viewport=dict(zip(('width', 'height'), viewport)))
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(f'http://127.0.0.1:{server.server_port}/library#local-key={key}')
                page.get_by_role('button', name='Start a conversation', exact=True).click()
                page.locator('#topic').fill('Who should keep a restored map?')
                with patch('src.iphone_experiment.CoachingJobs', ControlledJobs):
                    page.get_by_role('button', name='Start text conversation', exact=True).click()
                    expect(page.locator('#live')).to_be_visible()
                engine = rehearsal.engine
                assert engine.state.stack_enabled
                assert page.locator('body.landscape-coach').count() == 1
                clock = [0]
                rehearsal.now = lambda: clock[0]
                engine.session_clock = rehearsal.now
                turns = []
                frames = []
                decisions = []
                probe = Path(__file__).with_name('stack_visibility.js').read_text(encoding='utf-8')
                cadence = CoachingCadence(opportunity_led=True)
                rows = page.locator('#coaching .stack-point')

                def capture(label):
                    page.evaluate('() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))')
                    sample = page.evaluate(probe)
                    frames.append(dict(label=label, fixture_time_ms=clock[0], cards=sample))
                    return sample

                def say(role, words):
                    clock[0] += 4000
                    tid = f't{len(turns) + 1}'
                    turn = dict(turn_id=tid, speaker=role, speaker_id=role.lower(), text=words,
                        event_type='TRANSCRIPT_FINAL', start_ms=clock[0]-2000, end_ms=clock[0]-10, received_at_ms=clock[0],
                        asr_confidence=1, speaker_confidence=1, source='STACK_UI_FIXTURE',
                        input_kind='SYNTHETIC_TEXT')
                    turns.append(turn)
                    engine.push(turn)
                    return tid

                def decide(role, words, message=None, operation=None, *, reversal=None, alternatives=()):
                    hold_refinement = operation and operation[1]=='REFINE'
                    if hold_refinement:
                        rehearsal.coaching_jobs.allow_paint=False
                    tid = say(role, words)
                    coach.message = message
                    coach.card_context = option_context('Try a shared map', 'FOLLOW') if alternatives else None
                    coach.alternative_directions = [
                        dict(guidance=dict(message=text, evidence_turn_ids=[tid], confidence='HIGH'),
                             card_context=option_context(title, direction), intended_child_action=action,
                             safeguards=dict(context_source_ids=[], requires_verified_knowledge=False,
                                             knowledge_source_ids=[]))
                        for title, direction, text, action in alternatives]
                    coach.stack_updates = [] if not operation else [dict(display_id=operation[0],
                        action=operation[1], evidence_turn_ids=[tid])]
                    snapshot = engine.state.snapshot(clock[0])
                    cadence.observe(snapshot['latest_turn'],snapshot['controls'],clock[0])
                    snapshot['delivery_policy'] = cadence.policy()
                    candidate = engine.prepare_snapshot(snapshot)
                    if reversal:
                        say('CHILD', reversal)
                    outcome = engine.commit(candidate,clock[0])
                    decisions.append(dict(work=candidate['work_timing'], final_turn_id=tid,
                        decision=outcome['decision'], reasons=outcome['reason_codes'],
                        display_id=outcome.get('display_id'), decided_at_ms=clock[0]))
                    if not message:
                        if operation and not reversal:
                            assert operation[0] not in {
                                row['display_id'] for row in engine.presentation(clock[0])['guidance_stack']
                            }, (outcome, engine.state.events[-1], engine.state.presentation_events[-2:])
                        return
                    assert outcome.get('issued'), outcome
                    display_id = outcome['display_id']
                    if hold_refinement:
                        open_evidence = rows.locator('.talking-point-evidence[open]')
                        if open_evidence.count():
                            # Wait through a poll with the old disclosure open.
                            # The browser should keep the parent on that wording
                            # until they close it themselves.
                            page.wait_for_event('response', predicate=lambda response:
                                response.url.endswith('/session/view') and response.ok)
                            expect(rows.get_by_text(message, exact=True)).to_have_count(0)
                            expect(open_evidence).to_have_count(1)
                            open_evidence.locator('summary').click()
                        page.wait_for_event('response', predicate=lambda response:
                            response.url.endswith('/session/view') and
                            (response.request.post_data_json or {}).get('verify_display_id')==display_id)
                        expect(rows.get_by_text(message, exact=True)).to_have_count(0)
                        expect(rows).to_have_count(1)
                        assert rows.locator('.talking-point').get_attribute('data-display-id')==operation[0]
                        rehearsal.coaching_jobs.allow_paint=True
                    expect(rows.get_by_text(message.split('\n\n')[0], exact=True)).to_be_visible()
                    deadline = monotonic() + 4
                    while monotonic() < deadline and not any(row['display_id']==display_id and
                            row.get('rendered_by')=='BROWSER' for row in engine.state.display_history):
                        page.wait_for_timeout(25)
                    assert any(row['display_id']==display_id and row.get('rendered_by')=='BROWSER'
                               for row in engine.state.display_history), display_id
                    return display_id

                decide('PARENT', 'The museum fixed the map. Who gets to keep it?')
                ownership_question = 'If a neighbor fixes your bike, who owns it?'
                access_question = 'Who should get to see the map if it goes home?'
                if long_cards:
                    ownership_question = (
                        'Imagine the map was left at your house. Your family repaired every torn corner '
                        'and built a frame. Should your family get to choose where it lives?'
                        '\n\nTry a borrowed bike. Your neighbor fixes its slipping wheel. '
                        'Let your child decide whether that changes who owns the bike, who pays '
                        'for the wheel, or neither.')
                    access_question = (
                        'What could a family offer a visitor who wants to study their fragile map '
                        'without giving that visitor the right to keep it? Consider one rainy afternoon, '
                        'when the visitor cannot reach the family who owns it. Who gets to decide what happens?')
                ownership = decide('CHILD', 'They fixed it, so it is theirs.', ownership_question)
                rows.locator('summary').click()
                page.evaluate("window.firstPoint=document.querySelector('.stack-point')")
                first = capture('reading_first_point')[0]
                # Positive control for the observer only, removed before the next turn.
                page.evaluate("""() => {
                    const rect = document.querySelector('.talking-point-lead').getBoundingClientRect();
                    const cover = document.createElement('div'); cover.id = 't8-probe-cover';
                    Object.assign(cover.style, {position:'fixed', top:rect.top+'px', left:rect.left+'px',
                        width:rect.width+'px', height:rect.height+'px', zIndex:'2147483647', background:'white'});
                    document.body.append(cover);
                }""")
                assert capture('observer_control_artificial_cover')[0]['lead_visibility'] == 'occluded'
                page.locator('#t8-probe-cover').evaluate('node => node.remove()')
                access = decide('CHILD', 'But people want to see it.',
                    access_question + '\n\nA museum can display a borrowed map.')
                expect(rows).to_have_count(2)
                assert page.evaluate("window.firstPoint===document.querySelector(`.stack-point[data-stack-id='${firstPoint.dataset.stackId}']`)"
                    " && firstPoint.querySelector('details').open && firstPoint.contains(document.activeElement)")
                both = capture('second_point_arrives')
                prior = next(card for card in both if card['display_id'] == ownership)
                shift_px = round(prior['top_px'] - first['top_px'], 2)
                folded = next(card for card in both if card['display_id'] == access)
                assert folded['detail_visibility'] == ['hidden'] and not folded['full_message_visible']
                if require_stable:
                    assert abs(shift_px) <= 1 and prior['disclosure_open'] and prior['focused'], prior
                    assert prior['expanded_detail_top_px'] == first['expanded_detail_top_px']
                    assert prior['full_message_visible']
                    expect(page.locator('#coach-heading')).to_have_text('Talking points (2)')
                    if not long_cards:
                        assert all(card['lead_visibility'] == 'visible' for card in both)
                # A parent can read the lead by scrolling the existing pane; only
                # the optional background and sources need disclosure. Never scroll
                # to prove the initial no-scroll measurement above.
                access_row = rows.locator(f'.talking-point[data-display-id="{access}"]').locator('..')
                access_row.locator('.talking-point-lead').scroll_into_view_if_needed()
                reachable = capture('access_lead_after_parent_scroll')
                assert next(c for c in reachable if c['display_id'] == access)['lead_visibility'] == 'visible'
                access_row.locator('summary').click()
                access_row.locator('.talking-point-detail').scroll_into_view_if_needed()
                expanded = capture('parent_opens_optional_access_context')
                assert next(c for c in expanded if c['display_id'] == access)['full_message_visible']
                decide('CHILD', 'The town can just keep it locked up.', operation=(access,'ADDRESSED'),
                       reversal='Wait. Forget that. Then nobody could see it.')
                expect(rows).to_have_count(2)
                assert {card['display_id'] for card in capture('answer_retracted_before_commit')} == {ownership, access}
                decide('CHILD', 'The town could lend it for the summer.', operation=(access,'ADDRESSED'))
                expect(rows).to_have_count(1)
                assert page.evaluate("firstPoint===document.querySelector('.stack-point') && firstPoint.querySelector('details').open")
                capture('addressed_only_one_removed')
                decide('CHILD', 'What if nobody gave them permission to fix it?',
                    'Would asking before the repair change what the museum can claim?', (ownership,'REFINE'))
                expect(rows).to_have_count(1)
                assert page.evaluate("firstPoint===document.querySelector('.stack-point')")
                capture('changed_premise_refined')
                say('PARENT', "Okay? Now, we're going to go to the role play.")
                expect(rows).to_have_count(0)
                assert engine.discussion_boundary['kind'] == 'EXPLICIT_TASK_CHANGE'
                assert not capture('topic_changed_without_successor')
                input_hash = sha256(json.dumps(turns,sort_keys=True).encode()).hexdigest()
                final_count = len(turns)
                source_retraction = None
                if require_stable:
                    # Isolate the retraction after all eight common comparison turns.
                    decide('CHILD', 'I will be the visitor. I would borrow the map for summer.',
                        'As the visitor, what would you promise before taking it home?')
                    rows.locator('summary').click()
                    withdrawn = turns[-1]
                    clock[0] += 1000
                    engine.push(dict(withdrawn, event_type='TRANSCRIPT_RETRACTED', received_at_ms=clock[0]))
                    expect(rows).to_have_count(0)
                    assert not capture('open_card_lost_its_cited_source')
                    source_retraction = dict(turn_id=withdrawn['turn_id'], at_ms=clock[0],
                                             active_cards=0, successor=None)
                group_evidence = None
                if grouped_choices:
                    lead = decide('CHILD', 'I am the visitor. Maybe they could lend me the map for a week.',
                        'What could you promise before borrowing it?', alternatives=[
                            ('Try without moving it', 'CHANGE', 'Could the map stay put and the visitors move?',
                             'Compare what could travel instead of the original map.'),
                            ('Test the rule', 'CHECK', 'Would your rule still work if the map could tear?',
                             'Test a lending rule with something fragile.')])
                    expected = engine.state.decisions[-1]['display_ids']
                    expect(rows).to_have_count(3)
                    first_frame = capture('three_directions_from_one_decision')
                    assert [row['display_id'] for row in first_frame] == expected
                    assert all(row['lead_visibility'] == 'visible' for row in first_frame), first_frame
                    deadline = monotonic() + 4
                    while monotonic() < deadline and sum(
                            row.get('rendered_by') == 'BROWSER' and row['display_id'] in expected
                            for row in engine.state.display_history) != 3:
                        page.wait_for_timeout(25)
                    rendered = [row for row in engine.state.display_history if row['display_id'] in expected]
                    assert all(row.get('rendered_by') == 'BROWSER' for row in rendered)
                    assert {row.get('automatic_set_id') for row in rendered} == {lead}
                    decide('CHILD', 'They can keep the map where it is. I can go there to see it.',
                           operation=(expected[1], 'ADDRESSED'))
                    expect(rows).to_have_count(2)
                    remaining = capture('addressed_sibling_leaves_two_other_directions')
                    assert [row['display_id'] for row in remaining] == [expected[0], expected[2]]
                    group_evidence = dict(initial=expected, remaining=[expected[0], expected[2]],
                        render_acks_ms=[row['rendered_at_ms'] for row in rendered], at_ms=clock[0])
                engine.controls(consent_active=False)
                expect(rows).to_have_count(0)
                assert not errors, errors
                count = sum(bool(item['display_id']) for item in decisions)
                print(f'PASS: real Edge paint and ACK for {count} authored offers; '
                      'append/keep, targeted removal and refinement. Provider calls: 0.')
                return dict(viewport=viewport, wording='long' if long_cards else 'original',
                    input_sha256=input_hash, final_count=final_count, source_retraction=source_retraction,
                    frames=frames, decisions=decisions, previous_point_shift_px=shift_px,
                    grouped_choices=group_evidence,
                    measurement='Fixed synthetic transcript and authored decisions; actual Edge geometry. No live ASR or model.')
            finally:
                browser.close()
                server.shutdown()
                family.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, help='Record two landscape viewport replays on identical finals.')
    parser.add_argument('--reading-check', choices=('before', 'after'), help='Also replay long wording and measure the expanded context.')
    parser.add_argument('--group-check', action='store_true', help='Also deliver three choices and retire one in Edge.')
    args = parser.parse_args()
    if args.out:
        runs = [run(size, long_cards=length, require_stable=args.reading_check == 'after',
                    grouped_choices=args.group_check)
                for length in ((False, True) if args.reading_check else (False,))
                for size in ((1440, 900), (1120, 800))]
        assert len({r['input_sha256'] for r in runs}) == 1
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(runs, indent=2), encoding='utf-8')
    else:
        run(grouped_choices=args.group_check)
